-- alter_2026_12_22_correcting_journals.sql
-- Brings an EXISTING EstateHub database up to the 22 Dec 2026 changes. Safe to run more than once.
--   1. fn_apply_advance_credit now posts Dr income / Cr Sundry Debtors when an advance credit pays a bill.
--   2. Correcting journals: Treasurer prepares, another Core member approves (tables + fn_cj_* functions).
-- Run:   python3 database/alter_database.py --file database/alter_2026_12_22_correcting_journals.sql --dry-run
--        python3 database/alter_database.py --file database/alter_2026_12_22_correcting_journals.sql
--        python3 database/app_role.py --apply          (grants on the new tables / functions)
-- Take a pg_dump first. One transaction: any error rolls everything back.
-- Afterwards: Admin Portal > Managing Committee > Correcting journals > "Prepare advance-credit correction" fixes the
-- advance credits used before step 1 (the President or Secretary then approves it).

-- 1. Advance credit drawdown relieves Sundry Debtors
CREATE OR REPLACE FUNCTION fn_apply_advance_credit(
    p_entity_id INT,
    p_role      VARCHAR
)
RETURNS VOID LANGUAGE plpgsql AS $$
DECLARE
    credit_rec  RECORD;
    due_rec     RECORD;
    v_credit_left NUMERIC(15,2);
    v_take        NUMERIC(15,2);
    v_row_residual NUMERIC(15,2);
    v_row_int      NUMERIC(15,2);
    v_row_prin     NUMERIC(15,2);
    v_pay_int      NUMERIC(15,2);
    v_pay_prin     NUMERIC(15,2);
    v_sdr_acc_id   INT;
    v_journal_id   INT;
BEGIN
    FOR credit_rec IN
        SELECT id, society_id, acc_id, amount, paid_amount
        FROM receivables
        WHERE entity_id = p_entity_id AND role = p_role AND status = 'credit'
          AND amount > paid_amount
        ORDER BY created_at ASC, id ASC
        FOR UPDATE
    LOOP
        v_credit_left := credit_rec.amount - credit_rec.paid_amount;
        EXIT WHEN v_credit_left <= 0;

        FOR due_rec IN
            SELECT id, amount, paid_amount, paid_principal, base_amount,
                   interest_amount
            FROM receivables
            WHERE entity_id = p_entity_id AND role = p_role
              AND status IN ('pending','partial')
            ORDER BY due_date ASC NULLS LAST, id ASC
            FOR UPDATE
        LOOP
            EXIT WHEN v_credit_left <= 0;
            v_row_residual := due_rec.amount - due_rec.paid_amount;
            v_row_int      := LEAST(
                due_rec.interest_amount - GREATEST(due_rec.paid_amount - due_rec.paid_principal, 0),
                v_row_residual);
            v_row_int      := GREATEST(v_row_int, 0);
            v_row_prin     := v_row_residual - v_row_int;

            -- Apply advance credit interest-first (bye-law allocation order).
            v_pay_int  := LEAST(v_credit_left, v_row_int);
            v_pay_prin := LEAST(v_credit_left - v_pay_int, v_row_prin);
            v_take     := v_pay_int + v_pay_prin;
            IF v_take <= 0 THEN CONTINUE; END IF;

            UPDATE receivables
                 SET paid_amount   = due_rec.paid_amount + v_take,
                     paid_principal = due_rec.paid_principal + v_pay_prin,
                     status        = CASE WHEN due_rec.paid_amount + v_take >= due_rec.amount
                                          THEN 'paid' ELSE 'partial' END
                 WHERE id = due_rec.id;

            -- The overpayment was banked as maintenance INCOME (see fn_pay_apartment_dues_fifo) and this bill was
            -- accrued as income too, so using the advance would count the money twice and leave Sundry Debtors
            -- higher than what the member owes. Reverse the first recognition: Dr that income account, Cr Sundry
            -- Debtors. Same control account and 'journal' mode as fn_post_receivable_accrual.
            SELECT id INTO v_sdr_acc_id FROM accounts
             WHERE society_id = credit_rec.society_id AND name ILIKE 'Sundry Debtors' LIMIT 1;
            IF v_sdr_acc_id IS NOT NULL AND credit_rec.acc_id IS NOT NULL THEN
                v_journal_id := NEXTVAL('seq_transaction_number');
                INSERT INTO transactions(
                    society_id, entry_side, trx_date, acc_id, entity_id, role, acc_particulars,
                    amount, mode, status, created_by, created_at, source_table, source_id, journal_id
                ) VALUES (
                    credit_rec.society_id, 'Dr', CURRENT_DATE, credit_rec.acc_id, p_entity_id, p_role,
                    'Advance credit applied to bill', v_take, 'journal', 'paid', NULL, NOW(),
                    'receivables', due_rec.id, v_journal_id);
                INSERT INTO transactions(
                    society_id, entry_side, trx_date, acc_id, entity_id, role, acc_particulars,
                    amount, mode, status, created_by, created_at, source_table, source_id, journal_id
                ) VALUES (
                    credit_rec.society_id, 'Cr', CURRENT_DATE, v_sdr_acc_id, p_entity_id, p_role,
                    'Advance credit applied to bill', v_take, 'journal', 'paid', NULL, NOW(),
                    'receivables', due_rec.id, v_journal_id);
            END IF;

            v_credit_left := v_credit_left - v_take;
        END LOOP;

        UPDATE receivables
             SET paid_amount = credit_rec.amount - v_credit_left,
                 status      = CASE WHEN v_credit_left <= 0 THEN 'paid' ELSE 'credit' END
             WHERE id = credit_rec.id;
    END LOOP;
END;
$$;

-- 2. Correcting journals
-- ════════════════════════════════════════════════════════════════════════════════════════════════════
-- Correcting journals: the Treasurer PREPARES, another Core member APPROVES (maker / checker).
--
-- The ledger is append-only (hash chain, immutability triggers, FY locks), so an error is corrected by a NEW,
-- dated, explained journal, never by editing or deleting the old line. Rules enforced here, in the database:
--   * only a serving Treasurer may prepare one;
--   * the approver is a different serving President / Secretary / Treasurer (a deputy standing in counts), and
--     nobody approves a journal that touches their own flat or that was prepared from their own flat;
--   * a written reason of at least 20 characters is mandatory and is copied into the ledger particulars;
--   * no line may touch a Bank or Cash-in-hand account (money movements need a receipt, expense or bank transfer);
--   * a line on a Sundry Debtors account must name the flat it is for;
--   * the date cannot be in the future, and the FY lock refuses a locked year (post it in the open period).
-- Nothing reaches the ledger until the approver approves; approval posts every line in ONE journal.
-- ════════════════════════════════════════════════════════════════════════════════════════════════════
CREATE TABLE IF NOT EXISTS correcting_journals (
    id            SERIAL PRIMARY KEY,
    society_id    INT  NOT NULL REFERENCES societies (id),
    kind          TEXT NOT NULL DEFAULT 'manual' CHECK (kind IN ('manual', 'advance_credit_drawdown')),
    status        TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'posted', 'rejected')),
    trx_date      DATE NOT NULL,
    reason        TEXT NOT NULL CHECK (char_length(btrim(reason)) >= 20),
    reference     TEXT,
    prepared_by   INT  NOT NULL REFERENCES users (id),
    prepared_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    decided_by    INT  REFERENCES users (id),
    decided_at    TIMESTAMPTZ,
    decision_note TEXT,
    journal_id    INT,
    CONSTRAINT ck_cj_rejection_note CHECK (status <> 'rejected' OR char_length(btrim(COALESCE(decision_note, ''))) >= 5)
);
CREATE TABLE IF NOT EXISTS correcting_journal_lines (
    id         SERIAL PRIMARY KEY,
    cj_id      INT NOT NULL REFERENCES correcting_journals (id) ON DELETE CASCADE,
    line_no    INT NOT NULL,
    entry_side VARCHAR(2) NOT NULL CHECK (entry_side IN ('Dr', 'Cr')),
    acc_id     INT NOT NULL,          -- accounts are keyed (society, id); the society match is checked in fn_cj_prepare
    entity_id  INT,
    amount     NUMERIC(15,2) NOT NULL CHECK (amount > 0),
    UNIQUE (cj_id, line_no)
);
CREATE INDEX IF NOT EXISTS idx_cj_society_status ON correcting_journals (society_id, status);
COMMENT ON TABLE correcting_journals IS 'Maker (Treasurer) / checker (another Core member) correction of the ledger by a new journal. Posted and rejected rows are final.';

CREATE OR REPLACE FUNCTION trg_cj_final() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_status TEXT;
BEGIN
    IF TG_TABLE_NAME = 'correcting_journals' THEN
        IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'A correcting journal is never deleted (reject it instead).';
        END IF;
        IF OLD.status <> 'pending' THEN
            RAISE EXCEPTION 'Correcting journal #% is % and can no longer be changed.', OLD.id, OLD.status;
        END IF;
        RETURN NEW;
    END IF;
    SELECT status INTO v_status FROM correcting_journals WHERE id = COALESCE(OLD.cj_id, NEW.cj_id);
    IF v_status IS NOT NULL AND v_status <> 'pending' THEN
        RAISE EXCEPTION 'Lines of a % correcting journal can no longer be changed.', v_status;
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$;
DROP TRIGGER IF EXISTS trg_cj_final ON correcting_journals;
CREATE TRIGGER trg_cj_final BEFORE UPDATE OR DELETE ON correcting_journals FOR EACH ROW EXECUTE FUNCTION trg_cj_final();
DROP TRIGGER IF EXISTS trg_cj_lines_final ON correcting_journal_lines;
CREATE TRIGGER trg_cj_lines_final BEFORE UPDATE OR DELETE ON correcting_journal_lines FOR EACH ROW EXECUTE FUNCTION trg_cj_final();

-- True when the account is, or sits under, "Bank Accounts" or "Cash-in-hand".
CREATE OR REPLACE FUNCTION fn_is_cash_or_bank_account(p_society_id INT, p_acc_id INT) RETURNS BOOLEAN
LANGUAGE sql STABLE AS $$
    WITH RECURSIVE up AS (
        SELECT id, name, parent_account_id FROM accounts WHERE id = p_acc_id AND society_id = p_society_id
        UNION ALL
        SELECT a.id, a.name, a.parent_account_id FROM accounts a JOIN up ON a.id = up.parent_account_id
         WHERE a.society_id = p_society_id)
    SELECT EXISTS (SELECT 1 FROM up WHERE name ILIKE 'Bank Accounts' OR name ILIKE 'Cash-in-hand' OR name ILIKE 'Cash in hand');
$$;

-- True when the account is, or sits under, "Sundry Debtors".
CREATE OR REPLACE FUNCTION fn_is_debtor_account(p_society_id INT, p_acc_id INT) RETURNS BOOLEAN
LANGUAGE sql STABLE AS $$
    WITH RECURSIVE up AS (
        SELECT id, name, parent_account_id FROM accounts WHERE id = p_acc_id AND society_id = p_society_id
        UNION ALL
        SELECT a.id, a.name, a.parent_account_id FROM accounts a JOIN up ON a.id = up.parent_account_id
         WHERE a.society_id = p_society_id)
    SELECT EXISTS (SELECT 1 FROM up WHERE name ILIKE 'Sundry Debtors');
$$;

-- Offices this login may act under today (deputies included), restricted to the three Core seats.
CREATE OR REPLACE FUNCTION fn_cj_core_offices(p_society_id INT, p_user_id INT) RETURNS TEXT[]
LANGUAGE sql STABLE AS $$
    SELECT COALESCE(array_agg(o), ARRAY[]::TEXT[])
      FROM unnest(fn_mc_effective_offices(p_society_id, p_user_id)) AS o
     WHERE o IN ('president', 'secretary', 'treasurer');
$$;

-- p_lines: [{"acc_id":1,"side":"Dr","amount":100.00,"entity_id":3}, ...]
CREATE OR REPLACE FUNCTION fn_cj_prepare(p_society_id INT, p_maker INT, p_date DATE, p_reason TEXT, p_reference TEXT,
                                         p_lines JSONB, p_kind TEXT DEFAULT 'manual')
RETURNS INT LANGUAGE plpgsql AS $$
DECLARE
    v_id INT; v_line JSONB; v_n INT := 0; v_dr NUMERIC := 0; v_cr NUMERIC := 0;
    v_acc INT; v_amt NUMERIC; v_side TEXT; v_ent INT; v_msg TEXT;
BEGIN
    IF NOT ('treasurer' = ANY (fn_cj_core_offices(p_society_id, p_maker))) THEN
        RAISE EXCEPTION 'Only the serving Treasurer may prepare a correcting journal.';
    END IF;
    IF char_length(btrim(COALESCE(p_reason, ''))) < 20 THEN
        RAISE EXCEPTION 'Give the reason for the correction (at least 20 characters): what was wrong and why this fixes it.';
    END IF;
    IF p_date IS NULL OR p_date > fn_today_ist() THEN
        RAISE EXCEPTION 'The journal date cannot be in the future.';
    END IF;
    v_msg := fn_check_fy_lock(p_society_id, p_date);
    IF v_msg IS NOT NULL THEN RAISE EXCEPTION '%', v_msg; END IF;
    IF p_lines IS NULL OR jsonb_typeof(p_lines) <> 'array' OR jsonb_array_length(p_lines) < 2 THEN
        RAISE EXCEPTION 'A journal needs at least two lines.';
    END IF;
    IF p_kind = 'advance_credit_drawdown' AND EXISTS (
           SELECT 1 FROM correcting_journals WHERE society_id = p_society_id AND kind = p_kind AND status = 'pending') THEN
        RAISE EXCEPTION 'An advance-credit correction is already waiting for approval.';
    END IF;

    INSERT INTO correcting_journals (society_id, kind, trx_date, reason, reference, prepared_by)
    VALUES (p_society_id, p_kind, p_date, btrim(p_reason), NULLIF(btrim(COALESCE(p_reference, '')), ''), p_maker)
    RETURNING id INTO v_id;

    FOR v_line IN SELECT * FROM jsonb_array_elements(p_lines) LOOP
        v_n := v_n + 1;
        v_acc  := (v_line ->> 'acc_id')::INT;
        v_side := v_line ->> 'side';
        v_amt  := round((v_line ->> 'amount')::NUMERIC, 2);
        v_ent  := NULLIF(v_line ->> 'entity_id', '')::INT;
        IF v_side NOT IN ('Dr', 'Cr') THEN RAISE EXCEPTION 'Line %: side must be Dr or Cr.', v_n; END IF;
        IF v_amt IS NULL OR v_amt <= 0 THEN RAISE EXCEPTION 'Line %: amount must be more than zero.', v_n; END IF;
        IF NOT EXISTS (SELECT 1 FROM accounts WHERE id = v_acc AND society_id = p_society_id AND is_active) THEN
            RAISE EXCEPTION 'Line %: that account is not an active account of this society.', v_n;
        END IF;
        IF fn_is_cash_or_bank_account(p_society_id, v_acc) THEN
            RAISE EXCEPTION 'Line %: a correcting journal cannot touch a Bank or Cash account. Use a receipt, an expense or a bank transfer.', v_n;
        END IF;
        IF fn_is_debtor_account(p_society_id, v_acc) AND v_ent IS NULL THEN
            RAISE EXCEPTION 'Line %: a Sundry Debtors line must name the flat it is for.', v_n;
        END IF;
        IF v_ent IS NOT NULL AND NOT EXISTS (SELECT 1 FROM apartments WHERE id = v_ent AND society_id = p_society_id) THEN
            RAISE EXCEPTION 'Line %: that flat does not belong to this society.', v_n;
        END IF;
        IF v_side = 'Dr' THEN v_dr := v_dr + v_amt; ELSE v_cr := v_cr + v_amt; END IF;
        INSERT INTO correcting_journal_lines (cj_id, line_no, entry_side, acc_id, entity_id, amount)
        VALUES (v_id, v_n, v_side, v_acc, v_ent, v_amt);
    END LOOP;
    IF v_dr <> v_cr THEN
        RAISE EXCEPTION 'The journal does not balance: Dr % against Cr %.', v_dr, v_cr;
    END IF;
    RETURN v_id;
END;
$$;

-- Approve (posts) or reject. Returns the ledger journal_id when posted.
CREATE OR REPLACE FUNCTION fn_cj_decide(p_society_id INT, p_id INT, p_actor INT, p_approve BOOLEAN, p_note TEXT DEFAULT NULL)
RETURNS INT LANGUAGE plpgsql AS $$
DECLARE
    q correcting_journals%ROWTYPE; l RECORD; v_journal INT; v_msg TEXT; v_part TEXT; v_actor_flat INT; v_maker_flat INT;
BEGIN
    SELECT * INTO q FROM correcting_journals WHERE id = p_id AND society_id = p_society_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Correcting journal not found.'; END IF;
    IF q.status <> 'pending' THEN RAISE EXCEPTION 'This journal has already been %.', q.status; END IF;
    IF cardinality(fn_cj_core_offices(p_society_id, p_actor)) = 0 THEN
        RAISE EXCEPTION 'Only a serving President, Secretary or Treasurer may decide a correcting journal.';
    END IF;
    IF p_actor = q.prepared_by THEN
        RAISE EXCEPTION 'You prepared this journal, so someone else must decide it.';
    END IF;
    v_actor_flat := fn_mc_user_apartment(p_society_id, p_actor);
    v_maker_flat := fn_mc_user_apartment(p_society_id, q.prepared_by);
    IF v_actor_flat IS NOT NULL AND (v_actor_flat = v_maker_flat
        OR EXISTS (SELECT 1 FROM correcting_journal_lines WHERE cj_id = q.id AND entity_id = v_actor_flat)) THEN
        RAISE EXCEPTION 'You cannot decide a journal from your own flat or one that touches your own flat.';
    END IF;

    IF NOT p_approve THEN
        IF char_length(btrim(COALESCE(p_note, ''))) < 5 THEN RAISE EXCEPTION 'Say why you are rejecting it.'; END IF;
        UPDATE correcting_journals SET status = 'rejected', decided_by = p_actor, decided_at = NOW(), decision_note = btrim(p_note)
         WHERE id = q.id;
        RETURN NULL;
    END IF;

    v_msg := fn_check_fy_lock(p_society_id, q.trx_date);
    IF v_msg IS NOT NULL THEN RAISE EXCEPTION '%', v_msg; END IF;
    v_journal := NEXTVAL('seq_transaction_number');
    v_part := left(CASE WHEN q.kind = 'advance_credit_drawdown'
                        THEN 'Advance credit applied to bill (correction #' || q.id || '): '
                        ELSE 'Correction #' || q.id || ': ' END || q.reason, 200);
    FOR l IN SELECT * FROM correcting_journal_lines WHERE cj_id = q.id ORDER BY line_no LOOP
        INSERT INTO transactions (society_id, entry_side, trx_date, acc_id, entity_id, role, acc_particulars, amount, mode,
                                  status, created_by, created_at, source_table, source_id, journal_id)
        VALUES (p_society_id, l.entry_side, q.trx_date, l.acc_id, l.entity_id,
                CASE WHEN l.entity_id IS NULL THEN NULL ELSE 'apartment' END, v_part, l.amount, 'journal',
                'paid', q.prepared_by, NOW(), 'correcting_journals', q.id, v_journal);
    END LOOP;
    UPDATE correcting_journals SET status = 'posted', decided_by = p_actor, decided_at = NOW(),
           decision_note = NULLIF(btrim(COALESCE(p_note, '')), ''), journal_id = v_journal WHERE id = q.id;
    RETURN v_journal;
END;
$$;

-- One-off: advance credits that were used against bills BEFORE fn_apply_advance_credit posted its own journal.
-- Per flat: what the used advance credits add up to, less what has been journalled for them since. Positive = still
-- overstated in Sundry Debtors (the money had been booked as income once at receipt and again when the bill accrued).
CREATE OR REPLACE FUNCTION fn_cj_advance_credit_gap(p_society_id INT)
RETURNS TABLE (entity_id INT, acc_id INT, amount NUMERIC) LANGUAGE sql STABLE AS $$
    WITH drawn AS (
        SELECT r.entity_id, r.acc_id, SUM(r.paid_amount) AS amt
          FROM receivables r
         WHERE r.society_id = p_society_id AND r.role = 'apartment' AND r.description ILIKE 'Advance Credit%'
           AND r.status IN ('paid', 'credit') AND r.paid_amount > 0 AND r.acc_id IS NOT NULL
         GROUP BY r.entity_id, r.acc_id),
    per_flat AS (
        SELECT d.entity_id, SUM(d.amt) AS drawn,
               (array_agg(d.acc_id ORDER BY d.amt DESC, d.acc_id))[1] AS main_acc
          FROM drawn d GROUP BY d.entity_id),
    done AS (
        SELECT t.entity_id, SUM(t.amount) AS amt
          FROM transactions t
         WHERE t.society_id = p_society_id AND t.role = 'apartment' AND t.entry_side = 'Cr'
           AND t.acc_particulars LIKE 'Advance credit applied%' AND fn_is_debtor_account(p_society_id, t.acc_id)
         GROUP BY t.entity_id)
    SELECT p.entity_id, p.main_acc, p.drawn - COALESCE(x.amt, 0)
      FROM per_flat p LEFT JOIN done x ON x.entity_id = p.entity_id
     WHERE p.drawn - COALESCE(x.amt, 0) > 0
     ORDER BY p.entity_id;
$$;

CREATE OR REPLACE FUNCTION fn_cj_prepare_advance_credit_fix(p_society_id INT, p_maker INT) RETURNS INT
LANGUAGE plpgsql AS $$
DECLARE v_sdr INT; v_lines JSONB; v_id INT;
BEGIN
    SELECT id INTO v_sdr FROM accounts WHERE society_id = p_society_id AND name ILIKE 'Sundry Debtors' LIMIT 1;
    IF v_sdr IS NULL THEN RAISE EXCEPTION 'This society has no Sundry Debtors account.'; END IF;
    SELECT jsonb_agg(x ORDER BY ord) INTO v_lines FROM (
        SELECT g.entity_id * 2 AS ord, jsonb_build_object('acc_id', g.acc_id, 'side', 'Dr', 'amount', g.amount, 'entity_id', g.entity_id) AS x
          FROM fn_cj_advance_credit_gap(p_society_id) g
        UNION ALL
        SELECT g.entity_id * 2 + 1, jsonb_build_object('acc_id', v_sdr, 'side', 'Cr', 'amount', g.amount, 'entity_id', g.entity_id)
          FROM fn_cj_advance_credit_gap(p_society_id) g) s;
    IF v_lines IS NULL THEN RAISE EXCEPTION 'No advance credit needs correcting.'; END IF;
    v_id := fn_cj_prepare(p_society_id, p_maker, fn_today_ist(),
        'Advance credit used against bills reduced those bills but was never taken off Sundry Debtors, and the same money '
        || 'had been booked as income twice (at receipt and when the bill accrued). Reverses the double count for each '
        || 'flat: Dr the income account, Cr Sundry Debtors.',
        'Fix to fn_apply_advance_credit (commit 60cc43b); amounts from fn_cj_advance_credit_gap',
        v_lines, 'advance_credit_drawdown');
    RETURN v_id;
END;
$$;
