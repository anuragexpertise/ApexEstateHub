-- alter_001_asset_deposit_hardening.sql
-- Upgrade an EXISTING database to the hardened asset / deposit purchase and disposal functions.
-- Fresh installs get all of this from estatehub.sql; run this ONLY on a database installed before it:
--
--     python3 database/alter_database.py --file database/alter_001_asset_deposit_hardening.sql
--
-- Generated from estatehub.sql (do not edit by hand). The whole file runs as one transaction.
--
-- What changes
--   * fn_dispose_asset / fn_dispose_deposit take p_society_id and refuse another society's row (cross-tenant fix).
--   * fn_buy_asset / fn_buy_deposit validate the account class, mode, dates and ITC; a repeat submission is refused.
--   * fn_dispose_deposit relieves the investment at COST and books interest/gain (Cr) or loss (Dr). Before, the
--     investment account was credited the whole proceeds and the interest never reached income.
--   * fn_dispose_asset posts the GST liability on disposal: it looked for account tab 'GSTDisp' (the chart has 'GSTD').
--   * CGST + SGST on disposal now always add up to the liability to the paisa.
--   * trg_source_doc_guard: asset / deposit purchase expenses and disposal receipts can no longer be edited, deleted or
--     cancelled directly; use fn_reverse_asset_disposal / fn_reverse_deposit_disposal.
--   * new: fn_account_in_branch, fn_reverse_asset_disposal, fn_reverse_deposit_disposal, deposits.maturity_date and
--     deposits.interest_rate.
--
-- Existing data is NOT rewritten (posted ledger lines are immutable). A deposit disposed under the old function carries the
-- old (credited-at-proceeds) journal: correct it with  SELECT fn_reverse_deposit_disposal(<id>, <society>, <user>,
-- 'recompute at cost'); and then dispose again with fn_dispose_deposit(...).

ALTER TABLE deposits ADD COLUMN IF NOT EXISTS maturity_date DATE;
ALTER TABLE deposits ADD COLUMN IF NOT EXISTS interest_rate NUMERIC(6, 3);

-- The old signatures would otherwise stay behind as overloads that bypass the new checks.
DROP FUNCTION IF EXISTS fn_buy_deposit(INT, VARCHAR, VARCHAR, NUMERIC, INT, DATE, VARCHAR, INT, TEXT);
DROP FUNCTION IF EXISTS fn_dispose_deposit(INT, NUMERIC, VARCHAR, INT, DATE, TEXT, INT, NUMERIC);
DROP FUNCTION IF EXISTS fn_buy_asset(INT, VARCHAR, VARCHAR, VARCHAR, NUMERIC, INT, DATE, DATE, VARCHAR, INT, TEXT, NUMERIC);
DROP FUNCTION IF EXISTS fn_dispose_asset(INT, NUMERIC, VARCHAR, INT, DATE, TEXT, INT, NUMERIC);

-- fn_account_in_branch: is p_acc_id (of this society) one of, or under, the accounts whose tab_name is in
-- p_root_tabs? Used to refuse a purchase posted to the wrong class of account (an income or expense account would
-- otherwise be debited as if it were a fixed asset or an investment).
CREATE OR REPLACE FUNCTION fn_account_in_branch(p_society_id INT, p_acc_id INT, p_root_tabs TEXT[])
RETURNS BOOLEAN LANGUAGE sql STABLE AS $$
    WITH RECURSIVE up AS (
        SELECT a.id, a.parent_account_id, a.tab_name, 0 AS depth
          FROM accounts a WHERE a.society_id = p_society_id AND a.id = p_acc_id
        UNION ALL
        SELECT a.id, a.parent_account_id, a.tab_name, up.depth + 1
          FROM accounts a JOIN up ON a.society_id = p_society_id AND a.id = up.parent_account_id
         WHERE up.depth < 20
    )
    SELECT EXISTS (SELECT 1 FROM up WHERE tab_name = ANY (p_root_tabs));
$$;

-- fn_buy_deposit: create a new intangible investment (FD, bond, MF unit, etc.)
-- Mirrors fn_buy_asset but for the `deposits` table; posts Dr investment account, Cr bank, and an expense row
-- (the expense row is the purchase document; the assurance checks pair it with the Dr leg by role).
-- Hardening (security review): the account must be an investment-class account of THIS society, the purchase must be
-- paid through a bank-type mode (an FD/bond/MF unit is not bought in cash), the date may not be in the future, and a
-- repeat submission of the same purchase within a minute is refused.
CREATE OR REPLACE FUNCTION fn_buy_deposit(
    p_society_id        INT,
    p_deposit_name      VARCHAR,
    p_isin              VARCHAR,
    p_purchase_value    NUMERIC,
    p_acc_id            INT,
    p_purchase_date     DATE    DEFAULT CURRENT_DATE,
    p_mode              VARCHAR DEFAULT 'bank',
    p_created_by        INT     DEFAULT NULL,
    p_particulars       TEXT    DEFAULT NULL,
    p_institution_type  VARCHAR DEFAULT NULL,
    p_maturity_date     DATE    DEFAULT NULL,
    p_interest_rate     NUMERIC DEFAULT NULL
)
RETURNS TABLE(deposit_id INT, expense_id INT, transaction_id INT, journal_id INT)
LANGUAGE plpgsql AS $$
DECLARE
    v_deposit_id INT;
    v_expense_id INT;
    v_trx_id     INT;
    v_journal_id INT;
    v_bank_acc   INT;
    v_desc       TEXT;
BEGIN
    IF NULLIF(BTRIM(p_deposit_name), '') IS NULL THEN
        RAISE EXCEPTION 'deposit_name is required';
    END IF;
    IF p_acc_id IS NULL THEN
        RAISE EXCEPTION 'acc_id (investment class account) is required';
    END IF;
    IF NOT fn_account_in_branch(p_society_id, p_acc_id, ARRAY['Inv', 'Dp']) THEN
        RAISE EXCEPTION 'Account % is not an investment account of this society (Non-Current Investments / Deposits)', p_acc_id;
    END IF;
    IF p_purchase_value IS NULL OR p_purchase_value <= 0 THEN
        RAISE EXCEPTION 'purchase_value must be > 0';
    END IF;
    IF p_purchase_date IS NULL OR p_purchase_date > CURRENT_DATE THEN
        RAISE EXCEPTION 'purchase_date is required and cannot be in the future';
    END IF;
    IF p_maturity_date IS NOT NULL AND p_maturity_date < p_purchase_date THEN
        RAISE EXCEPTION 'maturity_date cannot be before purchase_date';
    END IF;
    IF p_interest_rate IS NOT NULL AND (p_interest_rate < 0 OR p_interest_rate > 100) THEN
        RAISE EXCEPTION 'interest_rate must be between 0 and 100';
    END IF;
    IF COALESCE(p_mode, 'bank') NOT IN ('cheque', 'upi', 'card', 'bank') THEN
        RAISE EXCEPTION 'An investment cannot be bought in % mode: pay it through a bank account (bank, cheque, upi or card)', p_mode;
    END IF;
    IF EXISTS (SELECT 1 FROM deposits d
                WHERE d.society_id = p_society_id AND d.deposit_name = p_deposit_name
                  AND COALESCE(d.isin, '') = COALESCE(p_isin, '') AND d.purchase_value = p_purchase_value
                  AND d.purchase_date = p_purchase_date AND d.created_at > NOW() - INTERVAL '60 seconds') THEN
        RAISE EXCEPTION 'This deposit was just recorded: refusing a duplicate submission';
    END IF;

    INSERT INTO deposits(
        society_id, deposit_name, isin, purchase_date, purchase_value,
        acc_id, institution_type, maturity_date, interest_rate, created_at
    ) VALUES (
        p_society_id, BTRIM(p_deposit_name), p_isin, p_purchase_date, p_purchase_value,
        p_acc_id, p_institution_type, p_maturity_date, p_interest_rate, NOW()
    ) RETURNING id INTO v_deposit_id;

    v_desc := COALESCE(p_particulars, 'Deposit Purchase - ' || p_deposit_name);
    v_bank_acc := fn_resolve_bank_leg(p_society_id, p_mode);
    v_journal_id := NEXTVAL('seq_transaction_number');

    -- Dr: investment class account
    INSERT INTO transactions(
        society_id, entry_side, trx_date, acc_id, entity_id, role, acc_particulars,
        amount, mode, status, created_by, created_at, source_table, source_id, journal_id
    ) VALUES (
        p_society_id, 'Dr', p_purchase_date, p_acc_id, v_deposit_id, 'deposits', v_desc,
        p_purchase_value, p_mode, 'paid', p_created_by, NOW(), 'deposits', v_deposit_id, v_journal_id
    ) RETURNING id INTO v_trx_id;

    -- Cr: bank paired side
    IF v_bank_acc IS NOT NULL THEN
        INSERT INTO transactions(
            society_id, entry_side, trx_date, acc_id, entity_id, role, acc_particulars,
            amount, mode, status, created_by, created_at, source_table, source_id, journal_id
        ) VALUES (
            p_society_id, 'Cr', p_purchase_date, v_bank_acc, v_deposit_id, 'deposits',
            'Cash paid - ' || v_desc,
            p_purchase_value, p_mode, 'paid', p_created_by, NOW(), 'deposits', v_deposit_id, v_journal_id
        );
    END IF;

    INSERT INTO expenses(
        society_id, user_id, entity_id, role,
        expense_date, acc_id, particulars, amount, mode,
        status, confirmed_by, confirmed_at, source_reference, created_at
    ) VALUES (
        p_society_id, p_created_by, v_deposit_id, 'deposits',
        p_purchase_date, p_acc_id, v_desc, p_purchase_value, p_mode,
        'confirmed', p_created_by, NOW(), NULL, NOW()
    ) RETURNING id INTO v_expense_id;

    RETURN QUERY SELECT v_deposit_id, v_expense_id, v_trx_id, v_journal_id;
END;
$$;

-- fn_dispose_deposit: dispose/mature an intangible investment (FD maturity, bond sale, MF redemption).
-- Posts Dr bank (net of TDS), Dr TDS receivable, Cr the investment account AT COST, and the difference between the
-- proceeds and the cost as income (Cr, interest / gain) or loss (Dr). Previously the investment account was credited the
-- WHOLE proceeds, so an FD that matured with interest drove the investment account below its cost and the interest never
-- reached the income and expenditure statement. A deposit is not a depreciable block of assets: there is no block
-- reduction to model here.
-- p_society_id: when supplied (the application always supplies it) a deposit of another society is reported as
-- not found. p_income_acc_id: the Cr income account for a gain (default: tab 'IntFD', FD Interest).
CREATE OR REPLACE FUNCTION fn_dispose_deposit(
    p_deposit_id    INT,
    p_sale_value    NUMERIC,
    p_mode          VARCHAR DEFAULT 'bank',
    p_created_by    INT     DEFAULT NULL,
    p_sale_date     DATE    DEFAULT CURRENT_DATE,
    p_particulars   TEXT    DEFAULT NULL,
    p_acc_id        INT     DEFAULT NULL,
    p_tds_amount    NUMERIC DEFAULT 0,
    p_society_id    INT     DEFAULT NULL,
    p_income_acc_id INT     DEFAULT NULL
)
RETURNS TABLE(receipt_id INT, transaction_id INT, journal_id INT)
LANGUAGE plpgsql AS $$
DECLARE
    v_deposit     deposits%ROWTYPE;
    v_acc_id      INT;
    v_bank_acc    INT;
    v_receipt_id  INT;
    v_trx_id      INT;
    v_journal_id  INT;
    v_desc        TEXT;
    v_net_sale    NUMERIC(15,2);
    v_tds_rec_acc INT;
    v_cost        NUMERIC(15,2);
    v_gain        NUMERIC(15,2);
    v_pl_acc      INT;
BEGIN
    SELECT * INTO v_deposit FROM deposits WHERE id = p_deposit_id FOR UPDATE;
    IF NOT FOUND OR (p_society_id IS NOT NULL AND v_deposit.society_id <> p_society_id) THEN
        RAISE EXCEPTION 'Deposit not found';
    END IF;
    IF v_deposit.disposed THEN RAISE EXCEPTION 'Deposit already disposed'; END IF;
    IF p_sale_value IS NULL OR p_sale_value <= 0 THEN
        RAISE EXCEPTION 'sale_value must be > 0';
    END IF;
    IF p_sale_date IS NULL OR p_sale_date > CURRENT_DATE THEN
        RAISE EXCEPTION 'sale_date is required and cannot be in the future';
    END IF;
    IF v_deposit.purchase_date IS NOT NULL AND p_sale_date < v_deposit.purchase_date THEN
        RAISE EXCEPTION 'sale_date cannot be before the purchase date (%)', v_deposit.purchase_date;
    END IF;
    IF COALESCE(p_tds_amount, 0) < 0 THEN RAISE EXCEPTION 'TDS amount cannot be negative'; END IF;

    -- The receipt's account: the one named by the caller, else the deposit's own investment account (a balance-sheet
    -- account, which a receipt of role 'deposits' may carry).
    v_acc_id := COALESCE(p_acc_id, v_deposit.sale_acc_id, v_deposit.acc_id);
    IF NOT EXISTS (SELECT 1 FROM accounts WHERE society_id = v_deposit.society_id AND id = v_acc_id) THEN
        RAISE EXCEPTION 'Account % does not belong to this society', v_acc_id;
    END IF;

    v_desc := COALESCE(p_particulars, 'Deposit Sale/Maturity - ' || v_deposit.deposit_name);
    v_bank_acc := fn_resolve_bank_leg(v_deposit.society_id, p_mode);
    v_journal_id := NEXTVAL('seq_transaction_number');

    v_net_sale := p_sale_value - COALESCE(p_tds_amount, 0);
    IF v_net_sale < 0 THEN RAISE EXCEPTION 'TDS amount cannot exceed sale value'; END IF;

    v_cost := COALESCE(v_deposit.purchase_value, 0);
    v_gain := p_sale_value - v_cost;

    -- Dr: TDS Receivable
    IF COALESCE(p_tds_amount, 0) > 0 THEN
        SELECT id INTO v_tds_rec_acc FROM accounts
        WHERE society_id = v_deposit.society_id AND tab_name = 'TAR'   -- 1350 TDS and Advance Tax Receivable
        LIMIT 1;

        IF v_tds_rec_acc IS NULL THEN
            RAISE EXCEPTION 'Cannot apply TDS: No TDS Receivable account configured for this society.';
        END IF;

        INSERT INTO transactions(
            society_id, entry_side, trx_date, acc_id, entity_id, role, acc_particulars,
            amount, mode, status, created_by, created_at, source_table, source_id, journal_id
        ) VALUES (
            v_deposit.society_id, 'Dr', p_sale_date, v_tds_rec_acc, p_deposit_id, 'deposits',
            'TDS Deducted on Deposit Sale/Maturity - ' || v_deposit.deposit_name,
            -- Carry the voucher's own mode, not 'journal': an all-cash voucher has no Cash-in-Hand leg and is only
            -- accepted by trg_transactions_balance when EVERY leg is mode 'cash'.
            p_tds_amount, p_mode, 'paid', p_created_by, NOW(), 'deposits', p_deposit_id, v_journal_id
        );
    END IF;

    -- Dr: cash / bank (sale proceeds) — non-cash mode only
    IF v_bank_acc IS NOT NULL AND v_net_sale > 0 THEN
        INSERT INTO transactions(
            society_id, entry_side, trx_date, acc_id, entity_id, role, acc_particulars,
            amount, mode, status, created_by, created_at, source_table, source_id, journal_id
        ) VALUES (
            v_deposit.society_id, 'Dr', p_sale_date, v_bank_acc, p_deposit_id, 'deposits',
            'Cash received - ' || v_desc,
            v_net_sale, p_mode, 'paid', p_created_by, NOW(), 'deposits', p_deposit_id, v_journal_id
        );
    END IF;

    -- Cr: the investment account, relieved at COST.
    INSERT INTO transactions(
        society_id, entry_side, trx_date, acc_id, entity_id, role, acc_particulars,
        amount, mode, status, created_by, created_at, source_table, source_id, journal_id
    ) VALUES (
        v_deposit.society_id, 'Cr', p_sale_date, v_deposit.acc_id, p_deposit_id, 'deposits',
        'Deposit disposed (cost relieved) - ' || v_deposit.deposit_name,
        v_cost, p_mode, 'paid', p_created_by, NOW(), 'deposits', p_deposit_id, v_journal_id
    ) RETURNING id INTO v_trx_id;

    -- Interest / gain (Cr income) or loss (Dr), so the voucher balances and the income statement is right.
    IF v_gain > 0 THEN
        IF p_income_acc_id IS NOT NULL THEN
            SELECT id INTO v_pl_acc FROM accounts
             WHERE society_id = v_deposit.society_id AND id = p_income_acc_id AND drcr_account = 'Cr';
            IF v_pl_acc IS NULL THEN
                RAISE EXCEPTION 'Income account % is not a credit-natured account of this society', p_income_acc_id;
            END IF;
        ELSE
            SELECT id INTO v_pl_acc FROM accounts
             WHERE society_id = v_deposit.society_id AND tab_name = 'IntFD' LIMIT 1;     -- 4113 FD Interest
            IF v_pl_acc IS NULL THEN
                RAISE EXCEPTION 'No FD Interest income account (tab IntFD) configured for this society; pass income_acc_id';
            END IF;
        END IF;
        INSERT INTO transactions(
            society_id, entry_side, trx_date, acc_id, entity_id, role, acc_particulars,
            amount, mode, status, created_by, created_at, source_table, source_id, journal_id
        ) VALUES (
            v_deposit.society_id, 'Cr', p_sale_date, v_pl_acc, p_deposit_id, 'deposits',
            'Interest / gain on deposit - ' || v_deposit.deposit_name,
            v_gain, p_mode, 'paid', p_created_by, NOW(), 'deposits', p_deposit_id, v_journal_id
        );
    ELSIF v_gain < 0 THEN
        SELECT id INTO v_pl_acc FROM accounts
         WHERE society_id = v_deposit.society_id AND tab_name = 'Loss' LIMIT 1;           -- 5123 Loss on Sale of Assets
        IF v_pl_acc IS NULL THEN
            RAISE EXCEPTION 'No Loss on Sale account (tab Loss) configured for this society';
        END IF;
        INSERT INTO transactions(
            society_id, entry_side, trx_date, acc_id, entity_id, role, acc_particulars,
            amount, mode, status, created_by, created_at, source_table, source_id, journal_id
        ) VALUES (
            v_deposit.society_id, 'Dr', p_sale_date, v_pl_acc, p_deposit_id, 'deposits',
            'Loss on deposit - ' || v_deposit.deposit_name,
            -v_gain, p_mode, 'paid', p_created_by, NOW(), 'deposits', p_deposit_id, v_journal_id
        );
    END IF;

    -- Receipt for the proceeds. Its ledger lines are filed under source_table 'deposits', so trg_source_doc_guard
    -- refuses to cancel it directly: use fn_reverse_deposit_disposal.
    INSERT INTO receipts(
        society_id, user_id, entity_id, role,
        receipt_date, acc_id, particulars, amount, mode,
        status, confirmed_by, confirmed_at, source_reference, created_at, created_by
    ) VALUES (
        v_deposit.society_id, p_created_by, p_deposit_id, 'deposits',
        p_sale_date, v_acc_id, v_desc, p_sale_value, p_mode,
        'confirmed', p_created_by, NOW(), NULL, NOW(), p_created_by
    ) RETURNING id INTO v_receipt_id;

    UPDATE deposits
    SET disposed    = TRUE,
        sale_date   = p_sale_date,
        sale_value  = p_sale_value,
        sale_acc_id = v_acc_id,
        disposed_by = p_created_by,
        updated_at  = NOW()
    WHERE id = p_deposit_id;

    RETURN QUERY SELECT v_receipt_id, v_trx_id, v_journal_id;
END;
$$;

-- fn_reverse_deposit_disposal: the supported way to undo a mistaken disposal. Posts a mirror-image journal through
-- fn_post_reversal_journal, cancels the disposal receipt (allowed only here, via the estatehub.asset_doc_reversal
-- flag read by trg_source_doc_guard) and re-opens the deposit.
CREATE OR REPLACE FUNCTION fn_reverse_deposit_disposal(
    p_deposit_id    INT,
    p_society_id    INT,
    p_reversed_by   INT,
    p_reason        TEXT,
    p_reversal_date DATE DEFAULT CURRENT_DATE
) RETURNS INT LANGUAGE plpgsql AS $$
DECLARE
    v_deposit deposits%ROWTYPE;
    v_jid     INT;
    v_rev     INT;
BEGIN
    IF p_society_id IS NULL THEN RAISE EXCEPTION 'society_id is required'; END IF;
    SELECT * INTO v_deposit FROM deposits WHERE id = p_deposit_id AND society_id = p_society_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Deposit not found'; END IF;
    IF NOT v_deposit.disposed THEN RAISE EXCEPTION 'Deposit is not disposed'; END IF;

    SELECT t.journal_id INTO v_jid FROM transactions t
     WHERE t.society_id = p_society_id AND t.source_table = 'deposits' AND t.source_id = p_deposit_id
       AND t.entry_side = 'Cr' AND t.acc_id = v_deposit.acc_id AND NOT t.is_reversal
       AND NOT EXISTS (SELECT 1 FROM transactions r WHERE r.reverses_id = t.id)
     ORDER BY t.id DESC LIMIT 1;
    IF v_jid IS NULL THEN RAISE EXCEPTION 'No un-reversed disposal journal found for deposit %', p_deposit_id; END IF;

    PERFORM set_config('estatehub.asset_doc_reversal', 'on', TRUE);
    v_rev := fn_post_reversal_journal(p_society_id, v_jid, p_reason, p_reversed_by, p_reversal_date);
    UPDATE receipts SET status = 'cancelled'
     WHERE society_id = p_society_id AND role = 'deposits' AND entity_id = p_deposit_id AND status = 'confirmed';
    PERFORM set_config('estatehub.asset_doc_reversal', 'off', TRUE);

    UPDATE deposits SET disposed = FALSE, sale_date = NULL, sale_value = NULL, sale_acc_id = NULL,
                        disposed_by = NULL, updated_at = NOW()
     WHERE id = p_deposit_id;
    RETURN v_rev;
END;
$$;

CREATE OR REPLACE FUNCTION fn_buy_asset(
    p_society_id        INT,
    p_company_name      VARCHAR,
    p_asset_name        VARCHAR,
    p_asset_sno         VARCHAR,
    p_purchase_value    NUMERIC,
    p_acc_id            INT,
    p_purchase_date     DATE    DEFAULT CURRENT_DATE,
    p_installation_date DATE    DEFAULT NULL,
    p_mode              VARCHAR DEFAULT 'cash',
    p_created_by        INT     DEFAULT NULL,
    p_particulars       TEXT    DEFAULT NULL,
    p_itc_claimed       NUMERIC DEFAULT 0, -- ITC claimed on this purchase, if any (sec. 16 CGST Act) — leave 0 unless a GST tax invoice's ITC was actually claimed
    p_depreciation_rate NUMERIC DEFAULT NULL -- override of the account's rate; NULL keeps the account's own rate
)
RETURNS TABLE(asset_id INT, expense_id INT, transaction_id INT, journal_id INT)
LANGUAGE plpgsql AS $$
DECLARE
    v_asset_id   INT;
    v_expense_id INT;
    v_trx_id     INT;
    v_journal_id INT;
    v_bank_acc   INT;
    v_dep_rate   NUMERIC(5,2);
    v_desc       TEXT;
    v_itc        NUMERIC(12,2);
BEGIN
    IF NULLIF(BTRIM(p_asset_name), '') IS NULL THEN
        RAISE EXCEPTION 'asset_name is required';
    END IF;
    IF p_acc_id IS NULL THEN
        RAISE EXCEPTION 'acc_id (asset class account) is required';
    END IF;
    -- The account must be a fixed-asset class account of THIS society (not an income/expense account, not the
    -- Accumulated Depreciation contra account, not the Fixed Assets header).
    IF NOT fn_account_in_branch(p_society_id, p_acc_id, ARRAY['FA'])
       OR EXISTS (SELECT 1 FROM accounts WHERE society_id = p_society_id AND id = p_acc_id AND tab_name IN ('FA', 'Adp')) THEN
        RAISE EXCEPTION 'Account % is not a fixed-asset class account of this society', p_acc_id;
    END IF;
    IF p_purchase_value IS NULL OR p_purchase_value <= 0 THEN
        RAISE EXCEPTION 'purchase_value must be > 0';
    END IF;
    IF COALESCE(p_mode, 'cash') NOT IN ('cash', 'cheque', 'upi', 'card', 'bank') THEN
        RAISE EXCEPTION 'A purchase cannot be paid in % mode (use cash, cheque, upi, card or bank)', p_mode;
    END IF;
    IF p_purchase_date IS NULL OR p_purchase_date > CURRENT_DATE THEN
        RAISE EXCEPTION 'purchase_date is required and cannot be in the future';
    END IF;
    IF p_installation_date IS NOT NULL AND p_installation_date < p_purchase_date THEN
        RAISE EXCEPTION 'installation_date cannot be before purchase_date';
    END IF;
    v_itc := COALESCE(p_itc_claimed, 0);
    IF v_itc < 0 OR v_itc > p_purchase_value THEN
        RAISE EXCEPTION 'itc_claimed must be between 0 and the purchase value';
    END IF;
    IF p_depreciation_rate IS NOT NULL AND (p_depreciation_rate < 0 OR p_depreciation_rate > 100) THEN
        RAISE EXCEPTION 'depreciation_rate must be between 0 and 100';
    END IF;
    IF EXISTS (SELECT 1 FROM assets a
                WHERE a.society_id = p_society_id AND a.asset_name = BTRIM(p_asset_name)
                  AND COALESCE(a.asset_sno, '') = COALESCE(p_asset_sno, '') AND a.purchase_value = p_purchase_value
                  AND a.purchase_date = p_purchase_date AND a.created_at > NOW() - INTERVAL '60 seconds') THEN
        RAISE EXCEPTION 'This asset was just recorded: refusing a duplicate submission';
    END IF;

    SELECT depreciation_percent INTO v_dep_rate FROM accounts WHERE id = p_acc_id AND society_id = p_society_id;
    v_dep_rate := COALESCE(p_depreciation_rate, v_dep_rate);

    INSERT INTO assets(
        society_id, company_name, asset_name, asset_SNo, purchase_date, installation_date, purchase_value,
        acc_id, depreciation_rate, created_at, itc_claimed
    ) VALUES (
        p_society_id, p_company_name, BTRIM(p_asset_name), p_asset_sno, p_purchase_date, p_installation_date, p_purchase_value,
        p_acc_id, v_dep_rate, NOW(), v_itc
    ) RETURNING id INTO v_asset_id;

    v_desc := COALESCE(p_particulars, 'Asset Purchase - ' || p_asset_name);
    v_bank_acc := fn_resolve_bank_leg(p_society_id, p_mode);
    v_journal_id := NEXTVAL('seq_transaction_number');

    -- Dr: asset class account
    INSERT INTO transactions(
        society_id, entry_side, trx_date, acc_id, entity_id, role, acc_particulars,
        amount, mode, status, created_by, created_at, source_table, source_id, journal_id
    ) VALUES (
        p_society_id, 'Dr', p_purchase_date, p_acc_id, v_asset_id, 'assets', v_desc,
        p_purchase_value, p_mode, 'paid', p_created_by, NOW(), 'assets', v_asset_id, v_journal_id
    ) RETURNING id INTO v_trx_id;

    -- Cr: cash / bank paired side
    IF v_bank_acc IS NOT NULL THEN
        INSERT INTO transactions(
            society_id, entry_side, trx_date, acc_id, entity_id, role, acc_particulars,
            amount, mode, status, created_by, created_at, source_table, source_id, journal_id
        ) VALUES (
            p_society_id, 'Cr', p_purchase_date, v_bank_acc, v_asset_id, 'assets',
            'Cash paid - ' || v_desc,
            p_purchase_value, p_mode, 'paid', p_created_by, NOW(), 'assets', v_asset_id, v_journal_id
        );
    END IF;

    INSERT INTO expenses(
        society_id, user_id, entity_id, role,
        expense_date, acc_id, particulars, amount, mode,
        status, confirmed_by, confirmed_at, source_reference, created_at
    ) VALUES (
        p_society_id, p_created_by, v_asset_id, 'assets',
        p_purchase_date, p_acc_id, v_desc, p_purchase_value, p_mode,
        'confirmed', p_created_by, NOW(), NULL, NOW()
    ) RETURNING id INTO v_expense_id;

    RETURN QUERY SELECT v_asset_id, v_expense_id, v_trx_id, v_journal_id;
END;
$$;

-- fn_asset_gst_disposal_liability (2026-09, CA compliance pass)
-- ==============================================
-- Sec. 18(6) CGST Act / Rule 44(6): when capital goods on which ITC was
-- claimed are supplied (sold/disposed), the registered person must pay an
-- amount equal to the HIGHER of:
--   (a) ITC taken on the goods, reduced by 5% per quarter (or part
--       thereof) of use since the date of the invoice, or
--   (b) tax on the transaction value of the supply (sec. 15).
-- This is a separate GST output-tax liability — it does NOT reduce the
-- Income-tax block WDV (that's still just the sale value, per
-- fn_dispose_asset / fn_account_depreciation), and it only applies at
-- all if ITC was actually claimed on the asset (assets.itc_claimed > 0);
-- the vast majority of RWA capital purchases never claim ITC, so this is
-- 0 for them and the disposal is unaffected.
--
-- Quarter count: (days elapsed + 1) / 91, rounded up — any part-quarter
-- counts as a full quarter per the statute's "or part thereof" wording.

CREATE OR REPLACE FUNCTION fn_asset_gst_disposal_liability(
    p_asset_id   INT,
    p_sale_value NUMERIC,
    p_sale_date  DATE
) RETURNS TABLE (liability NUMERIC(15,2), cgst_amount NUMERIC(15,2), sgst_amount NUMERIC(15,2))
LANGUAGE plpgsql STABLE AS $$
DECLARE
    v_asset         assets%ROWTYPE;
    v_itc_reversal  NUMERIC(15,2);
    v_tax_on_value  NUMERIC(15,2);
    v_quarters      INT;
    v_cgst_rate     NUMERIC(5,2);
    v_sgst_rate     NUMERIC(5,2);
    v_liability     NUMERIC(15,2);
BEGIN
    SELECT * INTO v_asset FROM assets WHERE id = p_asset_id;
    IF NOT FOUND OR COALESCE(v_asset.itc_claimed, 0) <= 0 THEN
        RETURN QUERY SELECT 0::NUMERIC(15,2), 0::NUMERIC(15,2), 0::NUMERIC(15,2);
        RETURN;
    END IF;

    v_quarters := GREATEST(CEIL((p_sale_date - v_asset.purchase_date + 1) / 91.0), 1);
    v_itc_reversal := GREATEST(v_asset.itc_claimed * (1 - 0.05 * v_quarters), 0);

    SELECT cgst_rate_pct, sgst_rate_pct INTO v_cgst_rate, v_sgst_rate
      FROM gst_rates
     WHERE society_id = v_asset.society_id
       AND effective_from <= p_sale_date
       AND (effective_to IS NULL OR effective_to >= p_sale_date)
     ORDER BY effective_from DESC LIMIT 1;
    IF v_cgst_rate IS NULL AND v_sgst_rate IS NULL THEN
        RAISE EXCEPTION 'No active GST rate found for society % on %: the rate is pending CA confirmation (Settings > TDS & GST Rates)', v_asset.society_id, p_sale_date;
    END IF;
    v_cgst_rate := COALESCE(v_cgst_rate, 0);
    v_sgst_rate := COALESCE(v_sgst_rate, 0);
    IF v_cgst_rate = 0 AND v_sgst_rate = 0 THEN
        RAISE EXCEPTION 'No active GST rate found for society % on %: the rate is pending CA confirmation (Settings > TDS & GST Rates)', v_asset.society_id, p_sale_date;
    END IF;
    v_tax_on_value := ROUND(p_sale_value * (v_cgst_rate + v_sgst_rate) / 100.0, 2);

    v_liability := GREATEST(v_itc_reversal, v_tax_on_value);

    -- Split the liability CGST:SGST in the same ratio as the current
    -- rates (normally 1:1); if no rate is configured for this society,
    -- the whole liability (from the ITC-reversal branch) still needs
    -- somewhere to go — fall back to a straight 50:50 split rather than
    -- silently dropping half of it.
    IF v_cgst_rate + v_sgst_rate > 0 THEN
        RETURN QUERY SELECT
            v_liability,
            ROUND(v_liability * v_cgst_rate / (v_cgst_rate + v_sgst_rate), 2)::NUMERIC(15,2),
            -- SGST is the remainder, so CGST + SGST always equals the liability to the paisa (two independently
            -- rounded halves of an odd paisa amount exceed it by 0.01 and unbalance the journal).
            (v_liability - ROUND(v_liability * v_cgst_rate / (v_cgst_rate + v_sgst_rate), 2))::NUMERIC(15,2);
    ELSE
        RETURN QUERY SELECT
            v_liability,
            ROUND(v_liability / 2, 2)::NUMERIC(15,2),
            (v_liability - ROUND(v_liability / 2, 2))::NUMERIC(15,2);
    END IF;
END;
$$;

CREATE OR REPLACE FUNCTION fn_dispose_asset(
    p_asset_id    INT,
    p_sale_value  NUMERIC,
    p_mode        VARCHAR DEFAULT 'cash',
    p_created_by  INT     DEFAULT NULL,
    p_sale_date   DATE    DEFAULT CURRENT_DATE,
    p_particulars TEXT    DEFAULT NULL,
    p_acc_id      INT     DEFAULT NULL,
    p_tds_amount  NUMERIC DEFAULT 0,
    p_society_id  INT     DEFAULT NULL  -- when supplied (the application always supplies it), another society's asset is "not found"
)
RETURNS TABLE(receipt_id INT, transaction_id INT, journal_id INT)
LANGUAGE plpgsql AS $$
DECLARE
    v_asset      assets%ROWTYPE;
    v_acc_id     INT;
    v_bank_acc   INT;
    v_receipt_id INT;
    v_trx_id     INT;
    v_journal_id INT;
    v_desc       TEXT;
    v_gst         RECORD;
    v_gst_exp_acc INT;
    v_cgst_acc    INT;
    v_sgst_acc    INT;
    v_tds_rec_acc INT;
    v_net_sale    NUMERIC(15,2);
BEGIN
    SELECT * INTO v_asset FROM assets WHERE id = p_asset_id FOR UPDATE;
    IF NOT FOUND OR (p_society_id IS NOT NULL AND v_asset.society_id <> p_society_id) THEN
        RAISE EXCEPTION 'Asset not found';
    END IF;
    IF v_asset.disposed THEN RAISE EXCEPTION 'Asset already disposed'; END IF;
    IF p_sale_value IS NULL OR p_sale_value <= 0 THEN
        RAISE EXCEPTION 'sale_value must be > 0';
    END IF;
    IF p_sale_date IS NULL OR p_sale_date > CURRENT_DATE THEN
        RAISE EXCEPTION 'sale_date is required and cannot be in the future';
    END IF;
    IF v_asset.purchase_date IS NOT NULL AND p_sale_date < v_asset.purchase_date THEN
        RAISE EXCEPTION 'sale_date cannot be before the purchase date (%)', v_asset.purchase_date;
    END IF;
    IF COALESCE(p_tds_amount, 0) < 0 THEN RAISE EXCEPTION 'TDS amount cannot be negative'; END IF;

    v_acc_id := COALESCE(p_acc_id, v_asset.sale_acc_id);
    IF v_acc_id IS NULL THEN
        SELECT id INTO v_acc_id FROM accounts
        WHERE society_id = v_asset.society_id AND tab_name = 'SellAs'
        LIMIT 1;
    END IF;
    IF v_acc_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM accounts WHERE society_id = v_asset.society_id AND id = v_acc_id) THEN
        RAISE EXCEPTION 'Account % does not belong to this society', v_acc_id;
    END IF;

    -- Block-of-assets method (sec. 43(6)(c) Income-tax Act): a disposal reduces the BLOCK by the actual moneys payable
    -- (sale value); there is no per-asset gain/loss to recognise at the time of sale. Any excess of deductions over the
    -- block's WDV becomes sec. 50 short-term capital gain, computed at block/FY level (fn_account_depreciation,
    -- fn_fixed_asset_register_fy), not per transaction here.
    v_desc := COALESCE(p_particulars, 'Asset Sale - ' || v_asset.asset_name);
    v_bank_acc := fn_resolve_bank_leg(v_asset.society_id, p_mode);
    v_journal_id := NEXTVAL('seq_transaction_number');

    v_net_sale := p_sale_value - COALESCE(p_tds_amount, 0);
    IF v_net_sale < 0 THEN RAISE EXCEPTION 'TDS amount cannot exceed sale value'; END IF;

    -- Dr: TDS Receivable
    IF COALESCE(p_tds_amount, 0) > 0 THEN
        SELECT id INTO v_tds_rec_acc FROM accounts
        WHERE society_id = v_asset.society_id AND tab_name = 'TAR'   -- 1350 TDS and Advance Tax Receivable
        LIMIT 1;

        IF v_tds_rec_acc IS NULL THEN
            RAISE EXCEPTION 'Cannot apply TDS: No TDS Receivable account configured for this society. Please set one in Settings > Accounts.';
        END IF;

        INSERT INTO transactions(
            society_id, entry_side, trx_date, acc_id, entity_id, role, acc_particulars,
            amount, mode, status, created_by, created_at, source_table, source_id, journal_id
        ) VALUES (
            v_asset.society_id, 'Dr', p_sale_date, v_tds_rec_acc, p_asset_id, 'assets',
            'TDS Deducted on Asset Sale - ' || v_asset.asset_name,
            -- Voucher's own mode (see fn_dispose_deposit): a 'journal' leg stops an all-cash voucher being all-cash.
            p_tds_amount, p_mode, 'paid', p_created_by, NOW(), 'assets', p_asset_id, v_journal_id
        );
    END IF;

    -- Dr: cash / bank (sale proceeds) — non-cash mode only (a cash voucher has no Cash-in-Hand leg).
    IF v_bank_acc IS NOT NULL AND v_net_sale > 0 THEN
        INSERT INTO transactions(
            society_id, entry_side, trx_date, acc_id, entity_id, role, acc_particulars,
            amount, mode, status, created_by, created_at, source_table, source_id, journal_id
        ) VALUES (
            v_asset.society_id, 'Dr', p_sale_date, v_bank_acc, p_asset_id, 'assets',
            'Cash received - ' || v_desc,
            v_net_sale, p_mode, 'paid', p_created_by, NOW(), 'assets', p_asset_id, v_journal_id
        );
    END IF;

    -- Cr: asset class (block) account, for the FULL sale value — the "deductions" leg fn_account_depreciation /
    -- fn_fixed_asset_register_fy read back as moneys payable reducing the block, per sec. 43(6)(c).
    INSERT INTO transactions(
        society_id, entry_side, trx_date, acc_id, entity_id, role, acc_particulars,
        amount, mode, status, created_by, created_at, source_table, source_id, journal_id
    ) VALUES (
        v_asset.society_id, 'Cr', p_sale_date, v_asset.acc_id, p_asset_id, 'assets',
        'Asset disposed (moneys payable) - ' || v_asset.asset_name,
        p_sale_value, p_mode, 'paid', p_created_by, NOW(), 'assets', p_asset_id, v_journal_id
    ) RETURNING id INTO v_trx_id;

    -- sec. 18(6) CGST Act / Rule 44(6): if ITC was ever claimed on this asset, disposal triggers a separate GST
    -- output-tax liability (the higher of ITC-reversal or tax on transaction value — fn_asset_gst_disposal_liability).
    -- Booked as Dr the disposal's GST cost, Cr CGST/SGST Payable.
    -- Fixed (security review): the cost account was looked up as tab 'GSTDisp', which no chart contains (the chart's tab
    -- is 'GSTD'), so the liability was never posted; and a missing account only raised a WARNING, silently leaving the
    -- liability off the ledger. All three accounts are now required whenever there is a liability.
    SELECT * INTO v_gst FROM fn_asset_gst_disposal_liability(p_asset_id, p_sale_value, p_sale_date);
    IF v_gst.liability > 0 THEN
        SELECT id INTO v_gst_exp_acc FROM accounts WHERE society_id = v_asset.society_id AND tab_name = 'GSTD' LIMIT 1;
        SELECT id INTO v_cgst_acc    FROM accounts WHERE society_id = v_asset.society_id AND tab_name = 'CGST' LIMIT 1;
        SELECT id INTO v_sgst_acc    FROM accounts WHERE society_id = v_asset.society_id AND tab_name = 'SGST' LIMIT 1;
        IF v_gst_exp_acc IS NULL OR v_cgst_acc IS NULL OR v_sgst_acc IS NULL THEN
            RAISE EXCEPTION 'Asset % carries a GST liability of % on disposal (sec 18(6)/Rule 44(6)), but society % lacks the "GST on Asset Disposal" (GSTD), CGST or SGST account needed to post it. Add the account(s) and retry.',
                p_asset_id, v_gst.liability, v_asset.society_id;
        END IF;

        INSERT INTO transactions(
            society_id, entry_side, trx_date, acc_id, entity_id, role, acc_particulars,
            amount, mode, status, created_by, created_at, source_table, source_id, journal_id
        ) VALUES (
            v_asset.society_id, 'Dr', p_sale_date, v_gst_exp_acc, p_asset_id, 'assets',
            'GST on disposal (sec 18(6)/Rule 44(6)) - ' || v_asset.asset_name,
            v_gst.liability, p_mode, 'paid', p_created_by, NOW(), 'assets', p_asset_id, v_journal_id
        );
        IF v_gst.cgst_amount > 0 THEN
            INSERT INTO transactions(
                society_id, entry_side, trx_date, acc_id, entity_id, role, acc_particulars,
                amount, mode, status, created_by, created_at, source_table, source_id, journal_id
            ) VALUES (
                v_asset.society_id, 'Cr', p_sale_date, v_cgst_acc, p_asset_id, 'assets',
                'CGST on disposal - ' || v_asset.asset_name,
                v_gst.cgst_amount, p_mode, 'paid', p_created_by, NOW(), 'assets', p_asset_id, v_journal_id
            );
        END IF;
        IF v_gst.sgst_amount > 0 THEN
            INSERT INTO transactions(
                society_id, entry_side, trx_date, acc_id, entity_id, role, acc_particulars,
                amount, mode, status, created_by, created_at, source_table, source_id, journal_id
            ) VALUES (
                v_asset.society_id, 'Cr', p_sale_date, v_sgst_acc, p_asset_id, 'assets',
                'SGST on disposal - ' || v_asset.asset_name,
                v_gst.sgst_amount, p_mode, 'paid', p_created_by, NOW(), 'assets', p_asset_id, v_journal_id
            );
        END IF;
    END IF;

    -- Receipt for the asset sale proceeds. Its ledger lines are filed under source_table 'assets', so
    -- trg_source_doc_guard refuses to cancel it directly: use fn_reverse_asset_disposal.
    INSERT INTO receipts(
        society_id, user_id, entity_id, role,
        receipt_date, acc_id, particulars, amount, mode,
        status, confirmed_by, confirmed_at, source_reference, created_at, created_by
    ) VALUES (
        v_asset.society_id, p_created_by, p_asset_id, 'assets',
        p_sale_date, v_acc_id, v_desc, p_sale_value, p_mode,
        'confirmed', p_created_by, NOW(), NULL, NOW(), p_created_by
    ) RETURNING id INTO v_receipt_id;

    UPDATE assets
    SET disposed    = TRUE,
        disposed_at = p_sale_date,
        sale_value  = p_sale_value,
        sale_acc_id = v_acc_id,
        disposed_by = p_created_by,
        gst_disposal_liability = v_gst.liability
    WHERE id = p_asset_id;

    RETURN QUERY SELECT v_receipt_id, v_trx_id, v_journal_id;
END;
$$;

-- fn_reverse_asset_disposal: the supported way to undo a mistaken disposal (see fn_reverse_deposit_disposal).
CREATE OR REPLACE FUNCTION fn_reverse_asset_disposal(
    p_asset_id      INT,
    p_society_id    INT,
    p_reversed_by   INT,
    p_reason        TEXT,
    p_reversal_date DATE DEFAULT CURRENT_DATE
) RETURNS INT LANGUAGE plpgsql AS $$
DECLARE
    v_asset assets%ROWTYPE;
    v_jid   INT;
    v_rev   INT;
BEGIN
    IF p_society_id IS NULL THEN RAISE EXCEPTION 'society_id is required'; END IF;
    SELECT * INTO v_asset FROM assets WHERE id = p_asset_id AND society_id = p_society_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Asset not found'; END IF;
    IF NOT v_asset.disposed THEN RAISE EXCEPTION 'Asset is not disposed'; END IF;

    SELECT t.journal_id INTO v_jid FROM transactions t
     WHERE t.society_id = p_society_id AND t.source_table = 'assets' AND t.source_id = p_asset_id
       AND t.entry_side = 'Cr' AND t.acc_id = v_asset.acc_id AND NOT t.is_reversal
       AND NOT EXISTS (SELECT 1 FROM transactions r WHERE r.reverses_id = t.id)
     ORDER BY t.id DESC LIMIT 1;
    IF v_jid IS NULL THEN RAISE EXCEPTION 'No un-reversed disposal journal found for asset %', p_asset_id; END IF;

    PERFORM set_config('estatehub.asset_doc_reversal', 'on', TRUE);
    v_rev := fn_post_reversal_journal(p_society_id, v_jid, p_reason, p_reversed_by, p_reversal_date);
    UPDATE receipts SET status = 'cancelled'
     WHERE society_id = p_society_id AND role = 'assets' AND entity_id = p_asset_id AND status = 'confirmed';
    PERFORM set_config('estatehub.asset_doc_reversal', 'off', TRUE);

    UPDATE assets SET disposed = FALSE, disposed_at = NULL, sale_value = NULL, sale_acc_id = NULL,
                      disposed_by = NULL, gst_disposal_liability = NULL
     WHERE id = p_asset_id;
    RETURN v_rev;
END;
$$;

CREATE OR REPLACE FUNCTION trg_source_doc_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_frozen TEXT[];
    v_jid    INT;
    v_linked BOOLEAN := FALSE;
BEGIN
    -- Asset and deposit documents (the purchase expense, the disposal receipt) are posted under the ASSET or DEPOSIT
    -- (source_table 'assets' / 'deposits', source_id = the asset), not under their own id. Without this they looked
    -- "never posted": they could be deleted, edited or cancelled while the ledger kept the journal.
    IF OLD.role IN ('assets', 'deposits') AND OLD.entity_id IS NOT NULL THEN
        v_linked := EXISTS (SELECT 1 FROM transactions
                             WHERE society_id = OLD.society_id AND source_table = OLD.role AND source_id = OLD.entity_id);
    END IF;

    IF NOT v_linked AND NOT EXISTS (SELECT 1 FROM transactions
                    WHERE source_table = TG_TABLE_NAME AND source_id = OLD.id) THEN
        RETURN CASE TG_OP WHEN 'DELETE' THEN OLD ELSE NEW END;     -- never posted
    END IF;

    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION '% id=% has ledger postings and cannot be deleted; cancel it instead '
                        '(which posts a reversal).', TG_TABLE_NAME, OLD.id
            USING ERRCODE = 'restrict_violation';
    END IF;

    v_frozen := ARRAY['amount', 'acc_id', 'society_id', 'entity_id', 'role',
                      CASE TG_TABLE_NAME WHEN 'receipts' THEN 'receipt_date' ELSE 'expense_date' END];
    IF (SELECT jsonb_object_agg(k, to_jsonb(NEW) -> k) FROM unnest(v_frozen) AS k)
       IS DISTINCT FROM
       (SELECT jsonb_object_agg(k, to_jsonb(OLD) -> k) FROM unnest(v_frozen) AS k) THEN
        RAISE EXCEPTION '% id=% is posted to the ledger; % are frozen. Cancel it (posts a reversal) '
                        'and enter a corrected one.', TG_TABLE_NAME, OLD.id, v_frozen
            USING ERRCODE = 'restrict_violation';
    END IF;

    IF NEW.status = 'cancelled' AND OLD.status IS DISTINCT FROM 'cancelled' THEN
        IF v_linked THEN
            -- The journal is not under this document's own id, so cancelling it here would leave the ledger (and the
            -- asset's disposed flag) untouched. Only fn_reverse_asset_disposal / fn_reverse_deposit_disposal, which
            -- post the reversal first, may cancel it.
            IF COALESCE(current_setting('estatehub.asset_doc_reversal', TRUE), '') = 'on' THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION '% id=% belongs to an asset/deposit transaction; reverse that with '
                            'fn_reverse_asset_disposal / fn_reverse_deposit_disposal instead of cancelling it.',
                TG_TABLE_NAME, OLD.id USING ERRCODE = 'restrict_violation';
        END IF;
        FOR v_jid IN
            SELECT DISTINCT t.journal_id FROM transactions t
             WHERE t.source_table = TG_TABLE_NAME AND t.source_id = OLD.id
               AND NOT t.is_reversal
               AND NOT EXISTS (SELECT 1 FROM transactions r WHERE r.reverses_id = t.id)
        LOOP
            PERFORM fn_post_reversal_journal(
                OLD.society_id, v_jid,
                format('%s #%s cancelled', TG_TABLE_NAME, OLD.id), NULL);
        END LOOP;
    ELSIF OLD.status = 'confirmed' AND NEW.status IS DISTINCT FROM 'confirmed' THEN
        RAISE EXCEPTION '% id=% is confirmed and posted; it can only move to cancelled.',
            TG_TABLE_NAME, OLD.id USING ERRCODE = 'restrict_violation';
    END IF;
    RETURN NEW;
END;
$$;

