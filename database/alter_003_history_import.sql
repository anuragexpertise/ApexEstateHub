-- alter_003_history_import.sql
-- Historical Upload (pre-activation import): stage bank/cash statement history during onboarding,
-- gate Annex C sealing on coverage + tie-out, and post the reviewed lines as journals inside
-- fn_activate_society. Idempotent: safe to re-run. Apply with:
--   python3 database/alter_database.py --file database/alter_003_history_import.sql --yes
-- (Fresh installs already carry all of this in estatehub.sql; --upsert also covers it.)

ALTER TABLE bank_statement_lines ADD COLUMN IF NOT EXISTS counter_acc_id INT;
ALTER TABLE bank_statement_lines ADD COLUMN IF NOT EXISTS review_status VARCHAR(20) NOT NULL DEFAULT 'pending';
ALTER TABLE bank_statement_lines ADD COLUMN IF NOT EXISTS source VARCHAR(10) NOT NULL DEFAULT 'bank';
ALTER TABLE bank_statement_lines ADD COLUMN IF NOT EXISTS onboarding_history BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE bank_statement_lines ADD COLUMN IF NOT EXISTS entry_type VARCHAR(10) NOT NULL DEFAULT 'journal';
ALTER TABLE bank_statement_lines ADD COLUMN IF NOT EXISTS entity_role VARCHAR(10);
ALTER TABLE bank_statement_lines ADD COLUMN IF NOT EXISTS entity_id INT;
ALTER TABLE bank_statement_lines ADD COLUMN IF NOT EXISTS entity_ref VARCHAR(100);
ALTER TABLE bank_statement_lines ADD COLUMN IF NOT EXISTS line_hash VARCHAR(64);
ALTER TABLE bank_statement_lines ADD COLUMN IF NOT EXISTS posted_journal_id INT;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_bank_lines_counter') THEN
        ALTER TABLE bank_statement_lines ADD CONSTRAINT fk_bank_lines_counter
            FOREIGN KEY (society_id, counter_acc_id) REFERENCES accounts (society_id, id) ON DELETE SET NULL;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_bank_lines_review_status') THEN
        ALTER TABLE bank_statement_lines ADD CONSTRAINT ck_bank_lines_review_status
            CHECK (review_status IN ('pending', 'auto_matched', 'fuzzy_candidate', 'accepted', 'assigned', 'rejected'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_bank_lines_source') THEN
        ALTER TABLE bank_statement_lines ADD CONSTRAINT ck_bank_lines_source
            CHECK (source IN ('bank', 'cash'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_bank_lines_entry_type') THEN
        ALTER TABLE bank_statement_lines ADD CONSTRAINT ck_bank_lines_entry_type
            CHECK (entry_type IN ('journal', 'receipt', 'expense'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_bank_lines_entity_role') THEN
        ALTER TABLE bank_statement_lines ADD CONSTRAINT ck_bank_lines_entity_role
            CHECK (entity_role IN ('apartment', 'vendor', 'security', 'assets', 'deposits', 'other'));
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS onboarding_history_batches (
    id SERIAL PRIMARY KEY,
    society_id INT NOT NULL REFERENCES societies (id) ON DELETE CASCADE,
    batch_id UUID NOT NULL UNIQUE,
    bank_acc_id INT NOT NULL,
    source VARCHAR(10) NOT NULL DEFAULT 'bank' CHECK (source IN ('bank', 'cash')),
    period_from DATE NOT NULL,
    period_to DATE NOT NULL,
    opening_balance NUMERIC(14, 2) NOT NULL,
    closing_balance NUMERIC(14, 2) NOT NULL,
    row_count INT NOT NULL DEFAULT 0,
    file_sha256 VARCHAR(64),
    evidence_id INT,
    status VARCHAR(20) NOT NULL DEFAULT 'staged' CHECK (status IN ('staged', 'reviewed', 'posted', 'superseded', 'rejected')),
    uploaded_by INT REFERENCES users (id),
    uploaded_at TIMESTAMP NOT NULL DEFAULT NOW(),
    CONSTRAINT fk_history_batch_account FOREIGN KEY (society_id, bank_acc_id) REFERENCES accounts (society_id, id) ON DELETE CASCADE,
    CONSTRAINT ck_history_batch_period CHECK (period_to >= period_from)
);

CREATE INDEX IF NOT EXISTS idx_history_batches_society ON onboarding_history_batches (society_id, bank_acc_id, period_from);
CREATE INDEX IF NOT EXISTS idx_bank_lines_history ON bank_statement_lines (society_id, onboarding_history, review_status) WHERE onboarding_history;

CREATE OR REPLACE FUNCTION fn_history_tie_out(p_society_id INT)
RETURNS TABLE(bank_acc_id INT, opening NUMERIC, movements NUMERIC, closing NUMERIC, difference NUMERIC)
LANGUAGE sql STABLE AS $$
    WITH active AS (
        SELECT DISTINCT ON (b.bank_acc_id) b.bank_acc_id, b.opening_balance AS first_opening
          FROM onboarding_history_batches b
         WHERE b.society_id = p_society_id AND b.status IN ('staged', 'reviewed', 'posted')
         ORDER BY b.bank_acc_id, b.period_from, b.id
    ), lastb AS (
        SELECT DISTINCT ON (b.bank_acc_id) b.bank_acc_id, b.closing_balance AS last_closing
          FROM onboarding_history_batches b
         WHERE b.society_id = p_society_id AND b.status IN ('staged', 'reviewed', 'posted')
         ORDER BY b.bank_acc_id, b.period_from DESC, b.id DESC
    ), mv AS (
        SELECT l.bank_acc_id,
               COALESCE(SUM(COALESCE(l.credit, 0) - COALESCE(l.debit, 0)), 0) AS net
          FROM bank_statement_lines l
          JOIN onboarding_history_batches b
            ON b.batch_id = l.batch_id AND b.society_id = l.society_id
         WHERE l.society_id = p_society_id AND l.onboarding_history
           AND b.status IN ('staged', 'reviewed', 'posted')
           AND l.review_status <> 'rejected'
         GROUP BY l.bank_acc_id
    )
    SELECT a.bank_acc_id, a.first_opening, COALESCE(m.net, 0), l.last_closing,
           a.first_opening + COALESCE(m.net, 0) - l.last_closing AS difference
      FROM active a
      JOIN lastb l ON l.bank_acc_id = a.bank_acc_id
      LEFT JOIN mv m ON m.bank_acc_id = a.bank_acc_id;
$$;

CREATE OR REPLACE FUNCTION fn_history_gap_clear(p_society_id INT, p_from DATE, p_to DATE)
RETURNS BOOLEAN LANGUAGE plpgsql STABLE AS $$
DECLARE
    r       RECORD;
    v_fy    INT := EXTRACT(YEAR FROM p_from)::INT - CASE WHEN EXTRACT(MONTH FROM p_from) < 4 THEN 1 ELSE 0 END;
    v_cur   DATE;
    v_batch RECORD;
    v_open  NUMERIC;
    v_net   NUMERIC;
BEGIN
    IF p_to <= p_from THEN RETURN TRUE; END IF;
    FOR r IN
        SELECT DISTINCT acc.id AS acc_id
          FROM accounts acc
          LEFT JOIN brought_forward bf
            ON bf.society_id = acc.society_id AND bf.acc_id = acc.id AND bf.financial_year = v_fy
         WHERE acc.society_id = p_society_id
           AND (acc.tab_name IN ('BkAc', 'SBI', 'ICICI', 'CiH')
                OR acc.id = (SELECT primary_bank_account_id FROM societies WHERE id = p_society_id))
           AND (COALESCE(bf.bf_amount, 0) > 0
                OR acc.id = (SELECT primary_bank_account_id FROM societies WHERE id = p_society_id)
                OR EXISTS (SELECT 1 FROM onboarding_history_batches b
                            WHERE b.society_id = p_society_id AND b.bank_acc_id = acc.id
                              AND b.status IN ('staged', 'reviewed', 'posted')))
    LOOP
        -- Unreviewed or counter-less live lines block the gate.
        IF EXISTS (SELECT 1 FROM bank_statement_lines l
                    JOIN onboarding_history_batches b ON b.batch_id = l.batch_id AND b.society_id = l.society_id
                   WHERE l.society_id = p_society_id AND l.onboarding_history
                     AND b.status IN ('staged', 'reviewed')
                     AND l.bank_acc_id = r.acc_id
                     AND (l.review_status IN ('pending', 'fuzzy_candidate')
                          OR (l.counter_acc_id IS NULL AND l.review_status <> 'rejected'))) THEN
            RETURN FALSE;
        END IF;
        -- Batch periods must chain without holes from p_from to p_to - 1.
        v_cur := p_from;
        FOR v_batch IN
            SELECT * FROM onboarding_history_batches
             WHERE society_id = p_society_id AND bank_acc_id = r.acc_id
               AND status IN ('staged', 'reviewed', 'posted')
             ORDER BY period_from, id
        LOOP
            IF v_batch.period_from > v_cur THEN RETURN FALSE; END IF;
            IF v_batch.period_to >= v_cur THEN v_cur := v_batch.period_to + 1; END IF;
        END LOOP;
        IF v_cur < p_to THEN RETURN FALSE; END IF;
    END LOOP;
    -- Exact tie-out per account (Python bf_controls enforces the same rule at Annex C).
    FOR r IN SELECT * FROM fn_history_tie_out(p_society_id) LOOP
        IF r.difference <> 0 THEN RETURN FALSE; END IF;
    END LOOP;
    RETURN TRUE;
END;
$$;

CREATE OR REPLACE FUNCTION fn_post_historical_journals(p_society_id INT, p_actor_id INT)
RETURNS INT LANGUAGE plpgsql AS $$
DECLARE
    v_line  RECORD;
    v_jid   INT;
    v_mode  VARCHAR(10);
    v_amt   NUMERIC;
    v_count INT := 0;
BEGIN
    FOR v_line IN
        SELECT l.id, l.txn_date, l.description, l.debit, l.credit, l.bank_acc_id,
               l.counter_acc_id, l.source, l.entity_role, l.entity_id
          FROM bank_statement_lines l
          JOIN onboarding_history_batches b ON b.batch_id = l.batch_id AND b.society_id = l.society_id
         WHERE l.society_id = p_society_id AND l.onboarding_history
           AND b.status IN ('staged', 'reviewed')
           AND l.review_status IN ('accepted', 'assigned', 'auto_matched')
           AND l.posted_journal_id IS NULL
         ORDER BY l.txn_date, l.id
           FOR UPDATE OF l
    LOOP
        IF v_line.counter_acc_id IS NULL OR v_line.bank_acc_id IS NULL THEN
            RAISE EXCEPTION 'Historical line % has no counter account assigned; activation rolled back.', v_line.id
                USING ERRCODE = 'check_violation';
        END IF;
        v_jid  := NEXTVAL('seq_transaction_number');
        v_mode := CASE WHEN v_line.source = 'cash' THEN 'cash' ELSE 'bank' END;
        v_amt  := COALESCE(v_line.debit, v_line.credit);
        IF v_line.credit IS NOT NULL THEN
            -- Money in: Dr bank/cash, Cr counter.
            INSERT INTO transactions (society_id, entry_side, trx_date, acc_id, entity_id, role,
                                      acc_particulars, amount, mode, status, created_by,
                                      bank_reconciled, bank_line_id, source_table, source_id, journal_id)
            VALUES (p_society_id, 'Dr', v_line.txn_date, v_line.bank_acc_id, NULL, 'other',
                    LEFT(COALESCE(v_line.description, 'Historical import'), 200), v_amt, v_mode, 'paid', p_actor_id,
                    FALSE, v_line.id, 'bank_statement_lines', v_line.id, v_jid),
                   (p_society_id, 'Cr', v_line.txn_date, v_line.counter_acc_id, v_line.entity_id,
                    COALESCE(v_line.entity_role, 'other'),
                    LEFT(COALESCE(v_line.description, 'Historical import'), 200), v_amt, v_mode, 'paid', p_actor_id,
                    FALSE, v_line.id, 'bank_statement_lines', v_line.id, v_jid);
        ELSE
            -- Money out: Dr counter, Cr bank/cash.
            INSERT INTO transactions (society_id, entry_side, trx_date, acc_id, entity_id, role,
                                      acc_particulars, amount, mode, status, created_by,
                                      bank_reconciled, bank_line_id, source_table, source_id, journal_id)
            VALUES (p_society_id, 'Dr', v_line.txn_date, v_line.counter_acc_id, v_line.entity_id,
                    COALESCE(v_line.entity_role, 'other'),
                    LEFT(COALESCE(v_line.description, 'Historical import'), 200), v_amt, v_mode, 'paid', p_actor_id,
                    FALSE, v_line.id, 'bank_statement_lines', v_line.id, v_jid),
                   (p_society_id, 'Cr', v_line.txn_date, v_line.bank_acc_id, NULL, 'other',
                    LEFT(COALESCE(v_line.description, 'Historical import'), 200), v_amt, v_mode, 'paid', p_actor_id,
                    FALSE, v_line.id, 'bank_statement_lines', v_line.id, v_jid);
        END IF;
        UPDATE bank_statement_lines SET posted_journal_id = v_jid WHERE id = v_line.id;
        v_count := v_count + 1;
    END LOOP;
    UPDATE onboarding_history_batches SET status = 'posted'
     WHERE society_id = p_society_id AND status IN ('staged', 'reviewed');
    RETURN v_count;
END;
$$;

CREATE OR REPLACE FUNCTION fn_activate_society(p_society_id INT, p_actor_id INT)
RETURNS TEXT LANGUAGE plpgsql AS $$
    DECLARE
    v_state        VARCHAR(20);
    v_agreement_id INT;
    v_required     TEXT[] := ARRAY['president','secretary','treasurer','platform'];
    v_signed       TEXT[];
    v_annex        RECORD;
    v_annex_c      JSONB;
    v_fy           INT;
    v_as_at        DATE;
    v_dr           NUMERIC := 0;
    v_cr           NUMERIC := 0;
    v_rows         INT := 0;
    v_arrears_days INT;
    v_msg          TEXT := '';
    v_rec_acc      INT;
    v_apt_id       INT;
    v_calc_start   DATE;
    v_control_date DATE;
    v_hist_posted  INT := 0;
    v_seed_fy      INT;
    v_seed_last_fy INT;
    v_seed_surplus NUMERIC;
    v_acs_close    NUMERIC;
    v_acs_id       INT;
    v_acs_side     VARCHAR(2);
    r              RECORD;
    b              RECORD;
    ob             RECORD;
    hb             RECORD;
BEGIN
    -- 1) The society must exist and be in 'setup draft' (the wizard draft is saved, nothing is posted yet).
    SELECT onboarding_state INTO v_state FROM societies WHERE id = p_society_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Society % not found', p_society_id;
    END IF;
    IF v_state = 'active' THEN
        RETURN 'ALREADY_ACTIVE';
    END IF;
    IF v_state <> 'setup draft' THEN
        RAISE EXCEPTION 'Society % is not in setup draft state (current: %). Activation requires a submitted Setup Wizard draft.', p_society_id, v_state
            USING ERRCODE = 'check_violation';
    END IF;

    -- 2) The Agreement must be sealed with all four signatures: President, Secretary, Treasurer and the platform.
    SELECT sr.subject_id INTO v_agreement_id
      FROM signed_records sr
     WHERE sr.society_id = p_society_id AND sr.subject_kind = 'agreement' AND sr.status = 'valid'
     LIMIT 1;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'The Agreement is not sealed. All four signatures (President, Secretary, Treasurer, platform) are required before activation.'
            USING ERRCODE = 'check_violation';
    END IF;
    SELECT COALESCE(array_agg(DISTINCT ds.office_code), ARRAY[]::TEXT[]) INTO v_signed
      FROM document_signatures ds
     WHERE ds.society_id = p_society_id AND ds.subject_kind = 'agreement'
       AND ds.subject_id = v_agreement_id AND ds.action IN ('sign', 'approve');
    IF NOT (v_required <@ v_signed) THEN
        RAISE EXCEPTION 'The Agreement is missing required signatures. Missing: %',
            array_to_string(ARRAY(SELECT x FROM unnest(v_required) x WHERE x <> ALL (v_signed)), ', ')
            USING ERRCODE = 'check_violation';
    END IF;

    -- 3) Annexes A, B, C, D and E must be sealed, and none may still be blocked by a failing control.
    FOR v_annex IN SELECT c AS code FROM unnest(ARRAY['A','B','C','D','E']) c LOOP
        IF NOT EXISTS (SELECT 1 FROM onboarding_annexes
                        WHERE society_id = p_society_id AND annex_code = v_annex.code
                          AND status = 'sealed' AND NOT blocking) THEN
            RAISE EXCEPTION 'Annex % is not sealed. Annexes A, B, C, D and E must be sealed before activation.', v_annex.code
                USING ERRCODE = 'check_violation';
        END IF;
    END LOOP;
    SELECT content INTO v_annex_c
      FROM onboarding_annexes
     WHERE society_id = p_society_id AND annex_code = 'C' AND status = 'sealed';
    v_fy    := COALESCE((v_annex_c->>'financial_year')::INT, EXTRACT(YEAR FROM CURRENT_DATE)::INT);
    v_as_at := COALESCE(NULLIF(v_annex_c->>'as_at_date', '')::DATE, CURRENT_DATE);

    -- 3.5) Historical Upload re-check (defence in depth; the Annex C controls already gate sealing):
    -- when Annex C declares a control date after calc_start_date, the staged batches must cover
    -- [calc_start_date, control_date) and tie out exactly, or activation is refused here.
    SELECT calc_start_date INTO v_calc_start FROM societies WHERE id = p_society_id;
    v_control_date := NULLIF(v_annex_c->'history'->>'control_date', '')::DATE;
    IF v_control_date IS NOT NULL AND v_calc_start IS NOT NULL AND v_control_date > v_calc_start
       AND NOT fn_history_gap_clear(p_society_id, v_calc_start, v_control_date) THEN
        RAISE EXCEPTION 'Historical import is incomplete for % to %: every bank/cash account needs staged batches covering the full period, all lines reviewed with a counter account, and an exact tie-out. Activation rolled back.',
            v_calc_start, v_control_date USING ERRCODE = 'check_violation';
    END IF;

    -- 4) Bye-law 7 re-check: none of the three office-bearers may be in arrears, whether on receivables already on the
    --    books or on the arrears declared in Annex C (receivables do not exist yet at this point).
    v_arrears_days := COALESCE(fn_regime_param_num(p_society_id, 'arrears_disqualify_days', v_as_at)::INT, 60);
    FOR b IN
        SELECT co.office_code, co.apartment_id
          FROM committee_offices co
         WHERE co.society_id = p_society_id AND co.status = 'active'
           AND co.office_code IN ('president', 'secretary', 'treasurer')
           AND co.term_start <= (NOW() AT TIME ZONE 'Asia/Kolkata')::date AND (co.term_end IS NULL OR co.term_end >= (NOW() AT TIME ZONE 'Asia/Kolkata')::date)
    LOOP
        SELECT * INTO ob FROM fn_get_standing(p_society_id, b.apartment_id, v_as_at) LIMIT 1;
        IF FOUND AND COALESCE(ob.arrears_bye_law7, 0) > 0 THEN
            v_msg := v_msg || b.office_code || ' (flat id ' || b.apartment_id || ') has arrears of Rs ' || ob.arrears_bye_law7 || '; ';
        END IF;
        FOR r IN
            SELECT (j->>'amount')::NUMERIC AS amount, NULLIF(j->>'overdue_days', '')::INT AS overdue_days
              FROM jsonb_array_elements(COALESCE(v_annex_c->'arrears_by_flat', '[]'::jsonb)) j
              JOIN apartments ap ON ap.id = b.apartment_id AND ap.society_id = p_society_id
             WHERE j->>'flat_number' = ap.flat_number
        LOOP
            IF r.amount > 0 AND (r.overdue_days IS NULL OR r.overdue_days > v_arrears_days) THEN
                v_msg := v_msg || b.office_code || ' (flat id ' || b.apartment_id || ') declares opening arrears of Rs ' || r.amount || '; ';
            END IF;
        END LOOP;
    END LOOP;
    IF v_msg <> '' THEN
        RAISE EXCEPTION 'Bye-law 7 re-check failed: % Activation is blocked until the office-bearers'' arrears are cleared.', v_msg
            USING ERRCODE = 'check_violation';
    END IF;

    -- 5) The opening position goes in through brought_forward, which is what every statement reads as the opening
    --    balance (a journal posted as ordinary movement would be missed by Cash-in-Hand and counted twice by the rest).
    --    Debits must equal credits, by the account's own side, exactly as in the Setup Wizard.
    FOR r IN
        SELECT (j->>'acc_id')::INT AS acc_id, (j->>'amount')::NUMERIC AS amount, j->>'remarks' AS remarks,
               a.drcr_account AS drcr
          FROM jsonb_array_elements(COALESCE(v_annex_c->'opening_balances', '[]'::jsonb)) j
          LEFT JOIN accounts a ON a.id = (j->>'acc_id')::INT AND a.society_id = p_society_id
         WHERE (j->>'amount')::NUMERIC > 0
    LOOP
        IF r.drcr IS NULL THEN
            RAISE EXCEPTION 'Annex C names account % which is not in this society', r.acc_id USING ERRCODE = 'check_violation';
        END IF;
        IF r.drcr = 'Dr' THEN v_dr := v_dr + r.amount; ELSE v_cr := v_cr + r.amount; END IF;
        INSERT INTO brought_forward (society_id, financial_year, acc_id, drcr_bf, bf_amount, remarks, is_auto_calculated)
        VALUES (p_society_id, v_fy, r.acc_id, r.drcr, r.amount, r.remarks, FALSE)
        ON CONFLICT (society_id, financial_year, acc_id)
        DO UPDATE SET drcr_bf = EXCLUDED.drcr_bf, bf_amount = EXCLUDED.bf_amount, remarks = EXCLUDED.remarks,
                      updated_at = NOW(), is_auto_calculated = FALSE;
        v_rows := v_rows + 1;
    END LOOP;
    IF v_dr <> v_cr THEN
        RAISE EXCEPTION 'Annex C does not balance: debits Rs % and credits Rs %. Activation rolled back.', v_dr, v_cr
            USING ERRCODE = 'check_violation';
    END IF;

    -- 5.5) Turn Annex C arrears into opening_receivables_pending, one per flat.
    -- If the flat already exists as an apartment, create the receivable now and mark linked;
    -- otherwise leave pending_link so Stage 5 enrolment can link it later (fixes F6).
    FOR r IN
        SELECT (j->>'flat_number')::TEXT AS flat_number,
               (j->>'amount')::NUMERIC AS amount,
               COALESCE(NULLIF(j->>'overdue_days', '')::INT, 0) AS overdue_days,
               j->>'remarks' AS remarks
          FROM jsonb_array_elements(COALESCE(v_annex_c->'arrears_by_flat', '[]'::jsonb)) j
         WHERE (j->>'amount')::NUMERIC > 0
    LOOP
        -- Upsert the pending row (idempotent).
        INSERT INTO opening_receivables_pending (society_id, flat_number, amount, overdue_days, remarks, status)
        VALUES (p_society_id, r.flat_number, r.amount, r.overdue_days, r.remarks, 'pending_link')
        ON CONFLICT (society_id, flat_number) DO UPDATE
          SET amount = EXCLUDED.amount, overdue_days = EXCLUDED.overdue_days,
              remarks = EXCLUDED.remarks, status = 'pending_link',
              apartment_id = NULL, receivable_id = NULL, linked_at = NULL;
        -- If the flat is already enrolled, create the receivable and mark linked.
        SELECT ap.id INTO v_apt_id
          FROM apartments ap
         WHERE ap.society_id = p_society_id AND ap.flat_number = r.flat_number
          LIMIT 1;
        IF v_apt_id IS NOT NULL THEN
            SELECT id INTO v_rec_acc
              FROM accounts
             WHERE society_id = p_society_id AND tab_name = 'SDr'
             LIMIT 1;
            IF v_rec_acc IS NULL THEN
                RAISE EXCEPTION 'Cannot post opening dues: no Sundry Debtors (SDr) account exists for this society. Add one in Setup Wizard > Accounts before activating.'
                    USING ERRCODE = 'check_violation';
            END IF;
            INSERT INTO receivables (society_id, entity_id, role, acc_id, description, period_month,
                                     base_amount, interest_amount, interest_months_applied, amount,
                                     paid_amount, paid_principal, due_date, status)
            VALUES (p_society_id, v_apt_id, 'apartment', v_rec_acc,
                    'Opening dues - Annex C arrears', v_as_at, r.amount, 0, 0, r.amount, 0, 0, v_as_at, 'pending')
            RETURNING id INTO v_rec_acc;
            UPDATE opening_receivables_pending
               SET status = 'linked', apartment_id = v_apt_id, receivable_id = v_rec_acc, linked_at = NOW()
             WHERE society_id = p_society_id AND flat_number = r.flat_number;
        END IF;
    END LOOP;

    -- 6) Activate. One transaction: any failure above leaves the society exactly as it was.
    -- The society lands on Stage 5 (Enrollment) in the SAME transaction, so a failure after commit can never leave an
    -- active society with no phase (which the app reads as "onboarding complete" and skips Stages 5 to 7).
    UPDATE societies SET onboarding_state = 'active',
                         onboarding_phase = COALESCE(onboarding_phase, 'enrollment')
     WHERE id = p_society_id;
    UPDATE onboarding_declarations SET status = 'posted' WHERE society_id = p_society_id;

    -- 6.5) Historical Upload posting: the state is now 'active' inside this same transaction, so
    -- the ledger guard passes. Post every reviewed staged line as a balanced journal in
    -- chronological order, then seed brought_forward for each fully-covered later FY
    -- (closing of FYn becomes the opening of FYn+1), and assert the ledger bank/cash balance
    -- at the control date equals the signed statement closing per account. Any failure here
    -- raises and rolls the WHOLE activation back.
    IF v_control_date IS NOT NULL AND v_calc_start IS NOT NULL AND v_control_date > v_calc_start THEN
        v_hist_posted := fn_post_historical_journals(p_society_id, p_actor_id);
        v_seed_last_fy := EXTRACT(YEAR FROM (v_control_date - 1))::INT
                          - CASE WHEN EXTRACT(MONTH FROM (v_control_date - 1))::INT < 4 THEN 1 ELSE 0 END
                          + CASE WHEN EXTRACT(MONTH FROM v_control_date) = 4
                                  AND EXTRACT(DAY FROM v_control_date) = 1 THEN 1 ELSE 0 END;
        SELECT a.id, a.drcr_account INTO v_acs_id, v_acs_side
          FROM accounts a WHERE a.society_id = p_society_id AND a.tab_name = 'ACS' ORDER BY a.id LIMIT 1;
        FOR v_seed_fy IN SELECT gs FROM generate_series(v_fy + 1, v_seed_last_fy) gs LOOP
            -- Closing position of every account for FY v_seed_fy - 1, in each account's own direction.
            -- Income and expense accounts (everything under the Inc / Exp roots) are NOT carried
            -- forward: their net result for the year closes into Accumulated Surplus (ACS) so the new
            -- year's income statement starts at nil and the opening position still balances.
            v_seed_surplus := 0;
            v_acs_close := 0;
            FOR r IN
                WITH RECURSIVE nom AS (
                    SELECT n.id FROM accounts n WHERE n.society_id = p_society_id AND n.tab_name IN ('Inc', 'Exp')
                    UNION
                    SELECT c.id FROM accounts c JOIN nom ON c.parent_account_id = nom.id WHERE c.society_id = p_society_id
                )
                SELECT a.id AS acc_id, a.drcr_account AS side,
                       (a.id IN (SELECT nom.id FROM nom)) AS is_nominal,
                       COALESCE((SELECT CASE WHEN bf.drcr_bf = a.drcr_account THEN bf.bf_amount
                                             ELSE -bf.bf_amount END
                                   FROM brought_forward bf
                                  WHERE bf.society_id = p_society_id AND bf.acc_id = a.id
                                    AND bf.financial_year = v_seed_fy - 1), 0)
                     + COALESCE((SELECT CASE WHEN a.drcr_account = 'Cr'
                                             THEN SUM(CASE WHEN t.entry_side = 'Cr' THEN t.amount ELSE -t.amount END)
                                             ELSE SUM(CASE WHEN t.entry_side = 'Dr' THEN t.amount ELSE -t.amount END) END
                                   FROM transactions t
                                  WHERE t.society_id = p_society_id AND t.acc_id = a.id AND t.status = 'paid'
                                    AND t.trx_date >= make_date(v_seed_fy - 1, 4, 1)
                                    AND t.trx_date <= make_date(v_seed_fy, 3, 31)), 0) AS closing
                  FROM accounts a
                 WHERE a.society_id = p_society_id
            LOOP
                IF r.is_nominal THEN
                    v_seed_surplus := v_seed_surplus + CASE WHEN r.side = 'Cr' THEN r.closing ELSE -r.closing END;
                ELSIF r.acc_id = v_acs_id THEN
                    v_acs_close := r.closing;   -- posted after the loop, with the year's surplus added
                ELSIF r.closing <> 0 THEN
                    INSERT INTO brought_forward (society_id, financial_year, acc_id, drcr_bf, bf_amount, remarks, is_auto_calculated)
                    VALUES (p_society_id, v_seed_fy, r.acc_id,
                            CASE WHEN r.closing >= 0 THEN r.side ELSE CASE r.side WHEN 'Dr' THEN 'Cr' ELSE 'Dr' END END,
                            ABS(r.closing), 'Seeded at activation from historical import', FALSE)
                    ON CONFLICT (society_id, financial_year, acc_id)
                    DO UPDATE SET drcr_bf = EXCLUDED.drcr_bf, bf_amount = EXCLUDED.bf_amount,
                                  remarks = EXCLUDED.remarks, updated_at = NOW(), is_auto_calculated = FALSE;
                END IF;
            END LOOP;
            IF v_acs_id IS NULL THEN
                IF v_seed_surplus <> 0 THEN
                    RAISE EXCEPTION 'Cannot carry the year result forward: this society has no Accumulated Surplus (ACS) account. Activation rolled back.'
                        USING ERRCODE = 'check_violation';
                END IF;
            ELSE
                v_acs_close := v_acs_close + v_seed_surplus;
                IF v_acs_close <> 0 THEN
                    INSERT INTO brought_forward (society_id, financial_year, acc_id, drcr_bf, bf_amount, remarks, is_auto_calculated)
                    VALUES (p_society_id, v_seed_fy, v_acs_id,
                            CASE WHEN v_acs_close >= 0 THEN v_acs_side ELSE CASE v_acs_side WHEN 'Dr' THEN 'Cr' ELSE 'Dr' END END,
                            ABS(v_acs_close), 'Seeded at activation from historical import (includes the year result)', FALSE)
                    ON CONFLICT (society_id, financial_year, acc_id)
                    DO UPDATE SET drcr_bf = EXCLUDED.drcr_bf, bf_amount = EXCLUDED.bf_amount,
                                  remarks = EXCLUDED.remarks, updated_at = NOW(), is_auto_calculated = FALSE;
                END IF;
            END IF;
        END LOOP;
        FOR hb IN SELECT * FROM fn_history_tie_out(p_society_id) LOOP
            -- Ledger balance = seeded BF opening at v_fy (in the account's own direction)
            -- plus the posted history movements before the control date; it must equal the
            -- last batch's statement closing exactly.
            IF COALESCE((SELECT CASE WHEN bf.drcr_bf = a.drcr_account THEN bf.bf_amount ELSE -bf.bf_amount END
                           FROM brought_forward bf
                           JOIN accounts a ON a.id = bf.acc_id AND a.society_id = bf.society_id
                          WHERE bf.society_id = p_society_id AND bf.acc_id = hb.bank_acc_id
                            AND bf.financial_year = v_fy), 0)
               + COALESCE((SELECT SUM(CASE WHEN t.entry_side = a.drcr_account THEN t.amount ELSE -t.amount END)
                             FROM transactions t
                             JOIN accounts a ON a.id = t.acc_id AND a.society_id = t.society_id
                            WHERE t.society_id = p_society_id AND t.acc_id = hb.bank_acc_id
                              AND t.status = 'paid' AND t.source_table = 'bank_statement_lines'
                              AND t.trx_date < v_control_date), 0) <> hb.closing THEN
                RAISE EXCEPTION 'Historical tie-out failed at activation for bank account %: ledger balance at % does not equal the statement closing Rs %. Activation rolled back.',
                    hb.bank_acc_id, v_control_date, hb.closing USING ERRCODE = 'check_violation';
            END IF;
        END LOOP;
    END IF;

    INSERT INTO audit_events (society_id, actor_id, action, resource_type, resource_id, after_value, source)
    VALUES (p_society_id, p_actor_id, 'SOCIETY_ACTIVATED', 'society', p_society_id::TEXT,
            jsonb_build_object('agreement_id', v_agreement_id, 'opening_rows', v_rows,
                               'historical_journals', v_hist_posted,
                               'opening_total', v_dr, 'as_at', v_as_at, 'financial_year', v_fy), 'app');

    -- 7) First ledger anchor, taken at activation when the chain already has lines.
    --    An anchor needs at least one row, so a society that opens with no postings
    --    is anchored by the scheduled job after its first entry. The anchor is
    --    inserted unsigned here; the platform signs it (app/services/ledger_anchor.py)
    --    right after activation succeeds.
    IF EXISTS (SELECT 1 FROM transactions WHERE society_id = p_society_id AND ledger_seq IS NOT NULL) THEN
        PERFORM fn_anchor_ledger_chain(p_society_id, p_actor_id, 'manual');
    END IF;

    RETURN 'OK';
END;
$$;
