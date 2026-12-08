-- alter_002_receipt_payment_hardening.sql
-- Upgrade an EXISTING database to the hardened receipt / owner-payment functions.
-- Fresh installs get all of this from estatehub.sql; run this ONLY on a database installed before it:
--
--     python3 database/alter_database.py --file database/alter_002_receipt_payment_hardening.sql
--
-- Generated from estatehub.sql (do not edit by hand). The whole file runs as one transaction.
--
-- What changes
--   * Guard receipts: a guard may record a payer that is an apartment, a vendor or a visitor (against the flat visited);
--     the payer, society and creator are validated in SQL; the society ceiling, payment mode and payer role are enforced in SQL.
--   * Cash ceiling (s.186 / s.269ST): the day's total is kept per payer NAME when a receipt has no entity (visitors), rejected
--     receipts no longer count, and confirming a re-moded receipt re-tests it. fn_check_cash_receipt_limit gains p_source_reference.
--   * Every receipt gets a provisional serial (PR-YYMM-nnnnnn) at creation; every receipt insert / status change is audited in SQL.
--   * Owner self-report: a non-cash payment needs a UTR / cheque number, a bank reference can be used once
--     (uq_receipts_txn_ref), selective reports check ownership by role and society and that every bill is the flat's own open bill.
--   * Confirm / reject of an owner report now check the verifier (role, society, separation of duties); reject needs a reason for
--     a penalty and caps it at the amount claimed (fn_reject_apartment_self_payment gains p_reason).
--   * An admin or office-bearer paying their OWN flat's dues raises a pending receipt that the treasurer / secretary / joint
--     secretary verifies (receipts.verifier_policy = 'officer'); a treasurer's own flat goes to the secretary or joint secretary.
--   * new: cash_handovers (+ fn_guard_cash_handover_submit / _accept), v_pending_receipts_aged, societies.upi_vpa / upi_payee_name,
--     fn_set_society_upi.
--
-- Existing data is NOT rewritten. uq_receipts_txn_ref is created only if the data has no duplicate references.

DROP FUNCTION IF EXISTS fn_check_cash_receipt_limit(INT, NUMERIC, VARCHAR, INT, VARCHAR, DATE, INT);
DROP FUNCTION IF EXISTS fn_reject_apartment_self_payment(VARCHAR, TEXT, INT, NUMERIC);
DROP FUNCTION IF EXISTS fn_receipts_list(INT, TEXT, INT, TEXT);

-- ── Receipt / payment hardening: schema objects ─────────────────────────────────────────────
-- (G3) provisional serial for every receipt, issued the moment it is created
CREATE SEQUENCE IF NOT EXISTS seq_receipt_provisional;

-- (O4) who may verify: 'standard' = admin / accountant; 'officer' = treasurer / secretary / joint secretary
ALTER TABLE receipts ADD COLUMN IF NOT EXISTS verifier_policy VARCHAR(10) NOT NULL DEFAULT 'standard';
ALTER TABLE receipts ADD COLUMN IF NOT EXISTS provisional_no  VARCHAR(30);
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_receipts_verifier_policy') THEN
        ALTER TABLE receipts ADD CONSTRAINT ck_receipts_verifier_policy CHECK (verifier_policy IN ('standard', 'officer'));
    END IF;
END $$;

-- (O1) the society's UPI handle, shown to owners as a QR on the Pay Dues screen
ALTER TABLE societies ADD COLUMN IF NOT EXISTS upi_vpa        VARCHAR(100);
ALTER TABLE societies ADD COLUMN IF NOT EXISTS upi_payee_name VARCHAR(100);
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_societies_upi_vpa') THEN
        ALTER TABLE societies ADD CONSTRAINT ck_societies_upi_vpa
            CHECK (upi_vpa IS NULL OR upi_vpa ~ '^[A-Za-z0-9._-]{2,64}@[A-Za-z0-9.-]{2,32}$');
    END IF;
END $$;

-- (O2) a bank reference (UTR / transaction id) can back only one live receipt in a society.
-- Created only when the existing data has no duplicates, so an upgrade never fails half-way.
DO $$
BEGIN
    IF to_regclass('uq_receipts_txn_ref') IS NULL THEN
        IF EXISTS (SELECT 1 FROM receipts
                    WHERE transaction_id IS NOT NULL AND btrim(transaction_id) <> '' AND status NOT IN ('cancelled', 'rejected')
                    GROUP BY society_id, lower(btrim(transaction_id)) HAVING COUNT(*) > 1) THEN
            RAISE NOTICE 'uq_receipts_txn_ref NOT created: duplicate transaction references exist; clean them and re-run';
        ELSE
            CREATE UNIQUE INDEX uq_receipts_txn_ref ON receipts (society_id, lower(btrim(transaction_id)))
                WHERE transaction_id IS NOT NULL AND btrim(transaction_id) <> '' AND status NOT IN ('cancelled', 'rejected');
        END IF;
    END IF;
END $$;

-- (G3) a guard hands the cash collected on a shift to the society; the system computes what it expected
CREATE TABLE IF NOT EXISTS cash_handovers (
    id            SERIAL PRIMARY KEY,
    society_id    INT NOT NULL REFERENCES societies (id) ON DELETE CASCADE,
    guard_user_id INT NOT NULL REFERENCES users (id),
    shift_date    DATE NOT NULL,
    receipts_count INT NOT NULL CHECK (receipts_count >= 0),
    expected_cash NUMERIC(12, 2) NOT NULL CHECK (expected_cash >= 0),
    declared_cash NUMERIC(12, 2) NOT NULL CHECK (declared_cash >= 0),
    difference    NUMERIC(12, 2) GENERATED ALWAYS AS (declared_cash - expected_cash) STORED,
    status        VARCHAR(10) NOT NULL DEFAULT 'submitted' CHECK (status IN ('submitted', 'accepted', 'disputed')),
    note          TEXT,
    submitted_at  TIMESTAMP NOT NULL DEFAULT NOW(),
    accepted_by   INT REFERENCES users (id),
    accepted_at   TIMESTAMP,
    CONSTRAINT uq_cash_handover_shift UNIQUE (society_id, guard_user_id, shift_date)
);
CREATE INDEX IF NOT EXISTS idx_cash_handovers_society ON cash_handovers (society_id, shift_date);

-- (G3) pending receipts with their age, so a supervisor can see what has waited too long
CREATE OR REPLACE VIEW v_pending_receipts_aged AS
SELECT r.id AS receipt_id, r.society_id, r.created_by, r.role, r.entity_id, r.amount, r.mode,
       r.provisional_no, r.verifier_policy, r.created_at,
       ROUND(EXTRACT(EPOCH FROM (NOW() - r.created_at)) / 3600.0, 1) AS age_hours
  FROM receipts r
 WHERE r.status = 'pending';

-- True when the user raising a receipt is, or speaks for, the flat it is paid for: an admin who owns that flat, or an
-- office-bearer (president .. treasurer) seated for it. Such a receipt cannot be verified by an ordinary admin or accountant.
CREATE OR REPLACE FUNCTION fn_receipt_needs_officer(p_society_id INT, p_user_id INT, p_apartment_id INT)
RETURNS BOOLEAN LANGUAGE sql STABLE AS $$
    SELECT p_user_id IS NOT NULL AND p_apartment_id IS NOT NULL AND (
        EXISTS (SELECT 1 FROM users u
                 WHERE u.id = p_user_id AND u.society_id = p_society_id
                   AND u.role = 'admin' AND u.linked_id = p_apartment_id)
        OR EXISTS (SELECT 1 FROM committee_offices o
                    WHERE o.society_id = p_society_id AND o.user_id = p_user_id AND o.apartment_id = p_apartment_id
                      AND o.status = 'active' AND o.term_start <= CURRENT_DATE
                      AND (o.term_end IS NULL OR o.term_end >= CURRENT_DATE)
                      AND o.office_code IN ('president', 'vice_president', 'secretary', 'joint_secretary', 'treasurer'))
    )
$$;

-- One rule for "may this user verify / confirm this receipt?". Returns NULL when allowed, otherwise the reason.
--   standard: an active admin or accountant of the receipt's society; not the creator unless nobody else could (then flagged).
--   officer : the treasurer, secretary or joint secretary, never the creator; a receipt raised by the treasurer goes to the
--             secretary or joint secretary. If no such officer is seated, the standard rule applies instead.
CREATE OR REPLACE FUNCTION fn_receipt_verifier_error(
    p_society_id INT, p_verifier INT, p_creator INT, p_policy VARCHAR, p_receipt_id INT DEFAULT NULL
) RETURNS TEXT LANGUAGE plpgsql AS $$
DECLARE
    v_role     VARCHAR(20);
    v_active   BOOLEAN;
    v_voffice  VARCHAR(30);
    v_coffice  VARCHAR(30);
    v_eligible INT;
    v_others   INT;
BEGIN
    SELECT u.role, u.active INTO v_role, v_active FROM users u WHERE u.id = p_verifier AND u.society_id = p_society_id;
    IF NOT FOUND OR NOT COALESCE(v_active, FALSE) THEN
        RETURN 'the verifier is not an active admin or accountant of this society';
    END IF;

    IF COALESCE(p_policy, 'standard') = 'officer' THEN
        SELECT f.office_code INTO v_voffice
          FROM fn_office_for_user(p_society_id, p_verifier, CURRENT_DATE, ARRAY['treasurer', 'secretary', 'joint_secretary']) f;
        SELECT f.office_code INTO v_coffice
          FROM fn_office_for_user(p_society_id, p_creator, CURRENT_DATE, ARRAY['treasurer']) f;
        SELECT COUNT(*) INTO v_eligible
          FROM committee_offices o JOIN users u ON u.id = o.user_id AND u.active
         WHERE o.society_id = p_society_id AND o.status = 'active'
           AND o.term_start <= CURRENT_DATE AND (o.term_end IS NULL OR o.term_end >= CURRENT_DATE)
           AND o.user_id IS DISTINCT FROM p_creator
           AND ((v_coffice IS NULL AND o.office_code IN ('treasurer', 'secretary', 'joint_secretary'))
             OR (v_coffice IS NOT NULL AND o.office_code IN ('secretary', 'joint_secretary')));
        IF v_eligible > 0 THEN
            IF p_verifier IS NOT DISTINCT FROM p_creator THEN
                RETURN 'separation of duties - you cannot verify a receipt raised for your own flat';
            END IF;
            IF v_voffice IS NULL THEN
                RETURN 'this receipt is for an office-bearer''s flat: it must be verified by the treasurer, secretary or joint secretary';
            END IF;
            IF v_coffice IS NOT NULL AND v_voffice NOT IN ('secretary', 'joint_secretary') THEN
                RETURN 'a receipt raised by the treasurer must be verified by the secretary or joint secretary';
            END IF;
            RETURN NULL;
        END IF;
        -- nobody eligible is seated: fall back to the standard rule rather than lock the receipt for ever
    END IF;

    IF v_role NOT IN ('admin', 'accountant') THEN
        RETURN 'the verifier is not an active admin or accountant of this society';
    END IF;
    IF p_creator IS NOT NULL AND p_creator = p_verifier THEN
        SELECT COUNT(*) INTO v_others FROM users u
         WHERE u.society_id = p_society_id AND u.active AND u.role IN ('admin', 'accountant') AND u.id <> p_verifier;
        IF v_others > 0 THEN
            RETURN 'separation of duties - another admin or the accountant must verify a receipt you created';
        END IF;
        IF p_receipt_id IS NOT NULL THEN
            INSERT INTO compliance_flags (society_id, rule_code, source_table, source_id, detail)
            VALUES (p_society_id, 'SELF_VERIFIED_RECEIPT', 'receipts', p_receipt_id,
                    'Receipt created and verified by the same user; the society has no other active verifier.')
            ON CONFLICT (source_table, source_id, rule_code) DO NOTHING;
        END IF;
    END IF;
    RETURN NULL;
END;
$$;

-- G-02: the day's total is tested per payer. A payer is the (entity, role) pair; for a visitor or any receipt with no entity
-- it is the payer's name (source_reference), so splitting a payment across receipts no longer escapes the ceiling.
-- Rejected receipts were never received, so they do not count.
CREATE OR REPLACE FUNCTION fn_check_cash_receipt_limit(
    p_society_id         INT,
    p_amount             NUMERIC,
    p_mode               VARCHAR,
    p_entity_id          INT     DEFAULT NULL,
    p_role               VARCHAR DEFAULT NULL,
    p_receipt_date       DATE    DEFAULT NULL,
    p_exclude_receipt_id INT     DEFAULT NULL,
    p_source_reference   VARCHAR DEFAULT NULL
) RETURNS TEXT LANGUAGE plpgsql STABLE AS $$
DECLARE
    v_limit   NUMERIC;
    v_earlier NUMERIC := 0;
    v_total   NUMERIC;
    v_name    TEXT := lower(regexp_replace(btrim(COALESCE(p_source_reference, '')), '\s+', ' ', 'g'));
BEGIN
    IF p_mode IS DISTINCT FROM 'cash' THEN RETURN NULL; END IF;
    PERFORM fn_require_confirmed(p_society_id, 'rule', 'cash_receipt_limit', COALESCE(p_receipt_date, CURRENT_DATE));
    v_limit := COALESCE(fn_regime_param_num(p_society_id, 'cash_receipt_limit',
                                            COALESCE(p_receipt_date, CURRENT_DATE)), 200000);
    IF p_receipt_date IS NOT NULL AND (
           (p_entity_id IS NOT NULL AND p_role IS NOT NULL AND p_role <> 'other')
        OR (p_role = 'other' AND p_entity_id IS NOT NULL AND v_name <> '')
        OR (p_entity_id IS NULL AND v_name <> '')) THEN
        SELECT COALESCE(SUM(r.amount), 0) INTO v_earlier
          FROM receipts r
         WHERE r.society_id   = p_society_id
           AND r.receipt_date = p_receipt_date
           AND r.mode         = 'cash'
           AND r.status NOT IN ('cancelled', 'rejected')
           AND r.id IS DISTINCT FROM p_exclude_receipt_id
           AND r.entity_id IS NOT DISTINCT FROM p_entity_id
           AND (CASE WHEN p_role = 'other' OR p_entity_id IS NULL
                     THEN r.role IS NOT DISTINCT FROM p_role
                          AND lower(regexp_replace(btrim(COALESCE(r.source_reference, '')), '\s+', ' ', 'g')) = v_name
                     ELSE r.role = p_role END);
    END IF;
    v_total := p_amount + v_earlier;
    IF v_total < v_limit THEN RETURN NULL; END IF;
    RETURN format('Cash receipt of Rs %s%s reaches Rs %s: s.186 of the Income-tax Act 2025 '
                  '(s.269ST of the 1961 Act) prohibits receiving that much in cash from one person '
                  'in a day, for one transaction or for one event. Use an account-payee cheque, '
                  'bank transfer or UPI.',
                  p_amount,
                  CASE WHEN v_earlier > 0
                       THEN format(' (Rs %s already received in cash from the same person on %s, Rs %s in all)',
                                   v_earlier, p_receipt_date, v_total)
                       ELSE '' END,
                  to_char(v_limit, 'FM9999999990'));
END;
$$;

CREATE OR REPLACE FUNCTION trg_receipts_cash_limit() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE v_msg TEXT;
BEGIN
    IF NEW.mode IS DISTINCT FROM 'cash' OR NEW.status IN ('cancelled', 'rejected') THEN RETURN NEW; END IF;
    v_msg := fn_check_cash_receipt_limit(NEW.society_id, NEW.amount, NEW.mode,
                                         NEW.entity_id, NEW.role, NEW.receipt_date, NEW.id, NEW.source_reference);
    IF v_msg IS NULL THEN RETURN NEW; END IF;
    IF fn_cash_limit_mode(NEW.society_id) = 'block' THEN
        RAISE EXCEPTION '%', v_msg USING ERRCODE = 'check_violation';
    END IF;
    INSERT INTO compliance_flags (society_id, rule_code, source_table, source_id, detail)
    VALUES (NEW.society_id, 'CASH_RECEIPT_LIMIT', 'receipts', NEW.id, v_msg)
    ON CONFLICT (source_table, source_id, rule_code) DO NOTHING;
    RETURN NEW;
END;
$$;

-- G3: every receipt gets a provisional serial the moment it exists, so the payer can be given something traceable
-- before anyone has verified it; the tamper-evident receipt_number is still issued only at verification.
CREATE OR REPLACE FUNCTION trg_receipts_provisional() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.provisional_no IS NULL THEN
        NEW.provisional_no := 'PR-' || to_char(COALESCE(NEW.receipt_date, CURRENT_DATE), 'YYMM') || '-'
                              || lpad(NEXTVAL('seq_receipt_provisional')::TEXT, 6, '0');
    END IF;
    RETURN NEW;
END;
$$;

-- Money-in is audited in the database, whichever code path created or moved it (guard, owner report, admin, QR).
CREATE OR REPLACE FUNCTION trg_receipts_audit() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        INSERT INTO audit_events (society_id, actor_id, actor_role, action, resource_type, resource_id, after_value, source)
        VALUES (NEW.society_id, NEW.created_by, (SELECT u.role FROM users u WHERE u.id = NEW.created_by),
                'receipt_create', 'receipts', NEW.id::TEXT,
                jsonb_build_object('amount', NEW.amount, 'mode', NEW.mode, 'role', NEW.role, 'entity_id', NEW.entity_id,
                                   'status', NEW.status, 'verifier_policy', NEW.verifier_policy,
                                   'provisional_no', NEW.provisional_no),
                'sql');
    ELSIF NEW.status IS DISTINCT FROM OLD.status THEN
        INSERT INTO audit_events (society_id, actor_id, actor_role, action, resource_type, resource_id,
                                  before_value, after_value, source)
        VALUES (NEW.society_id, COALESCE(NEW.confirmed_by, NEW.created_by),
                (SELECT u.role FROM users u WHERE u.id = COALESCE(NEW.confirmed_by, NEW.created_by)),
                'receipt_status_change', 'receipts', NEW.id::TEXT,
                jsonb_build_object('status', OLD.status),
                jsonb_build_object('status', NEW.status, 'confirmed_by', NEW.confirmed_by, 'mode', NEW.mode),
                'sql');
    END IF;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION fn_save_receipt(
    p_society_id       INT,
    p_acc_id           INT,
    p_particulars      TEXT,
    p_amount           NUMERIC,

    p_entity_id        INT     DEFAULT NULL,
    p_role             VARCHAR DEFAULT 'other',
    p_mode             VARCHAR DEFAULT 'cash',
    p_receipt_date     DATE    DEFAULT CURRENT_DATE,
    p_created_by       INT     DEFAULT NULL,
    p_cheque_no        VARCHAR DEFAULT NULL,
    p_trx_id           VARCHAR DEFAULT NULL,
    p_source_reference VARCHAR DEFAULT NULL
)
RETURNS TABLE(receipt_id INT, transaction_id INT, journal_id INT, status VARCHAR(20), cash_warning TEXT)
LANGUAGE plpgsql AS $$
DECLARE
    v_receipt_id INT;
    v_trx_id     INT;
    v_journal_id INT;
    v_bank_acc   INT;
    v_drcr       VARCHAR(2);
    v_status     VARCHAR(20);
    v_cash_warning TEXT;
    v_dup_count  INT;
    v_active     BOOLEAN;
    v_primary_bank INT;
    v_max        NUMERIC;
    v_creator    users%ROWTYPE;
    v_policy     VARCHAR(10) := 'standard';
BEGIN
    IF p_amount IS NULL THEN RAISE EXCEPTION 'Amount must be > 0'; END IF;
    p_amount := ROUND(p_amount, 2);
    IF p_amount <= 0 THEN RAISE EXCEPTION 'Amount must be at least 0.01'; END IF;
    IF p_amount > 99999999.99 THEN RAISE EXCEPTION 'Amount cannot exceed 99,999,999.99'; END IF;
    IF p_acc_id IS NULL THEN RAISE EXCEPTION 'acc_id is required'; END IF;
    IF p_particulars IS NULL OR TRIM(p_particulars) = '' THEN RAISE EXCEPTION 'particulars is required'; END IF;

    -- R6, enforced where it cannot be bypassed: the society's own ceiling for one receipt.
    SELECT max_receipt_amount INTO v_max FROM societies WHERE id = p_society_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'Society % not found', p_society_id; END IF;
    IF v_max IS NOT NULL AND p_amount > v_max THEN
        RAISE EXCEPTION 'Amount exceeds the society limit of Rs % for one receipt', v_max USING ERRCODE = 'check_violation';
    END IF;

    p_mode := COALESCE(p_mode, 'cash');
    IF p_mode NOT IN ('cash', 'cheque', 'upi', 'card', 'bank', 'crypto', 'neft', 'rtgs', 'imp', 'other') THEN
        RAISE EXCEPTION 'Invalid payment mode %', p_mode;
    END IF;
    p_role := COALESCE(p_role, 'other');
    IF p_role NOT IN ('apartment', 'vendor', 'security', 'assets', 'deposits', 'other') THEN
        RAISE EXCEPTION 'Invalid payer role %', p_role;
    END IF;
    IF p_mode <> 'cash' AND COALESCE(TRIM(p_trx_id), '') = '' AND COALESCE(TRIM(p_cheque_no), '') = '' THEN
        RAISE EXCEPTION 'A cheque number or transaction reference is required for a non-cash receipt' USING ERRCODE = 'check_violation';
    END IF;

    -- The creator must be a live user of this society (a master admin may act in any society).
    IF p_created_by IS NOT NULL THEN
        SELECT * INTO v_creator FROM users WHERE id = p_created_by;
        IF NOT FOUND OR NOT v_creator.active OR (v_creator.society_id IS DISTINCT FROM p_society_id AND NOT v_creator.is_master_admin) THEN
            RAISE EXCEPTION 'The creating user is not an active member of this society' USING ERRCODE = 'insufficient_privilege';
        END IF;
    END IF;

    -- A security guard collects at the gate: from a flat, from a vendor, or from a visitor (recorded against the flat visited).
    IF v_creator.role = 'security' THEN
        IF p_role NOT IN ('apartment', 'vendor', 'other') THEN
            RAISE EXCEPTION 'A security guard can record receipts only from an apartment, a vendor or a visitor' USING ERRCODE = 'insufficient_privilege';
        END IF;
        IF p_entity_id IS NULL THEN
            RAISE EXCEPTION 'Select the apartment (or vendor) the payment is from';
        END IF;
        IF p_role = 'other' THEN
            IF NOT EXISTS (SELECT 1 FROM apartments WHERE id = p_entity_id AND society_id = p_society_id) THEN
                RAISE EXCEPTION 'A visitor receipt must name the apartment visited';
            END IF;
            IF COALESCE(TRIM(p_source_reference), '') = '' THEN
                RAISE EXCEPTION 'Enter the visitor''s name';
            END IF;
        END IF;
    END IF;

    -- A cash receipt of Rs 10,000 or more must say who paid (the s.186 total is kept per payer).
    IF p_mode = 'cash' AND p_amount >= 10000 AND p_entity_id IS NULL AND COALESCE(TRIM(p_source_reference), '') = '' THEN
        RAISE EXCEPTION 'A cash receipt of Rs 10,000 or more must name the payer' USING ERRCODE = 'check_violation';
    END IF;

    -- C-01: Income-tax Act 2025 s.186 (s.269ST of the 1961 Act).
    v_cash_warning := fn_check_cash_receipt_limit(p_society_id, p_amount, p_mode, p_entity_id, p_role, p_receipt_date, NULL, p_source_reference);
    IF v_cash_warning IS NOT NULL AND fn_cash_limit_mode(p_society_id) = 'block' THEN
        RAISE EXCEPTION '%', v_cash_warning USING ERRCODE = 'check_violation';
    END IF;
    IF v_cash_warning IS NULL AND p_mode = 'cash' AND p_amount >= 20000 THEN
        v_cash_warning := 'Cash receipt >= Rs 20,000 - if this is a loan or deposit, the cash-acceptance limit for loans/deposits may apply.';
    END IF;

    SELECT drcr_account, is_active INTO v_drcr, v_active FROM accounts WHERE id = p_acc_id AND society_id = p_society_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'Account % not found for this society', p_acc_id; END IF;
    IF v_drcr = 'Dr' THEN
        RAISE EXCEPTION 'Account % is a Dr (expense) account — use fn_save_expense for expenses', p_acc_id;
    END IF;
    IF NOT COALESCE(v_active, TRUE) THEN
        RAISE EXCEPTION 'Account % is inactive', p_acc_id;
    END IF;
    SELECT primary_bank_account_id INTO v_primary_bank FROM societies WHERE id = p_society_id;
    IF v_primary_bank IS NOT NULL AND v_primary_bank = p_acc_id THEN
        RAISE EXCEPTION 'Account % is the society bank account; a receipt must credit an income or fund account', p_acc_id;
    END IF;
    IF COALESCE(v_drcr, '') = '' AND p_role NOT IN ('deposits', 'assets') THEN
        RAISE EXCEPTION 'Account % is a balance-sheet account; a receipt must credit an income or fund account (balance-sheet accounts are allowed only for deposits and asset receipts)', p_acc_id;
    END IF;

    -- SECURITY FIX: Verify entity_id belongs to p_society_id to prevent cross-tenant IDOR
    IF p_entity_id IS NOT NULL THEN
        IF p_role = 'apartment' AND NOT EXISTS (SELECT 1 FROM apartments WHERE id = p_entity_id AND society_id = p_society_id) THEN
            RAISE EXCEPTION 'Entity ID % is not a valid apartment in society %', p_entity_id, p_society_id;
        ELSIF p_role = 'vendor' AND NOT EXISTS (SELECT 1 FROM vendors WHERE id = p_entity_id AND society_id = p_society_id) THEN
            RAISE EXCEPTION 'Entity ID % is not a valid vendor in society %', p_entity_id, p_society_id;
        ELSIF p_role = 'security' AND NOT EXISTS (SELECT 1 FROM security_staff WHERE id = p_entity_id AND society_id = p_society_id) THEN
            RAISE EXCEPTION 'Entity ID % is not valid security staff in society %', p_entity_id, p_society_id;
        ELSIF p_role = 'assets' AND NOT EXISTS (SELECT 1 FROM assets WHERE id = p_entity_id AND society_id = p_society_id) THEN
            RAISE EXCEPTION 'Entity ID % is not a valid asset in society %', p_entity_id, p_society_id;
        END IF;
    END IF;

    -- R4: pending for every creator; the receipt is posted only when someone else verifies it.
    v_status := 'pending';
    -- O4: a receipt raised by (or for) an office-bearer's own flat is verified by the officers, not an ordinary admin.
    IF p_role = 'apartment' AND fn_receipt_needs_officer(p_society_id, p_created_by, p_entity_id) THEN
        v_policy := 'officer';
    END IF;

    IF p_receipt_date > CURRENT_DATE THEN
        RAISE EXCEPTION 'Receipt date cannot be in the future' USING ERRCODE = 'check_violation';
    END IF;

    -- R7 / RCP-M5: duplicate detection within 24 hours, serialised against double clicks.
    PERFORM pg_advisory_xact_lock(
        hashtext('receipt_dup'),
        hashtext(p_society_id::TEXT || '|' || COALESCE(p_entity_id::TEXT, '') || '|' || COALESCE(p_role, '')
                 || '|' || p_receipt_date::TEXT || '|' || p_amount::TEXT));
    SELECT COUNT(*) INTO v_dup_count
      FROM receipts r
     WHERE r.society_id      = p_society_id
       AND r.entity_id       IS NOT DISTINCT FROM p_entity_id
       AND r.role            IS NOT DISTINCT FROM p_role
       AND r.receipt_date    = p_receipt_date
       AND r.amount          = p_amount
       AND r.particulars     = p_particulars
       AND r.created_at >= NOW() - INTERVAL '24 hours'
       AND r.status NOT IN ('cancelled', 'rejected');
    IF v_dup_count > 0 THEN
        RAISE EXCEPTION 'Duplicate receipt detected: same entity, amount, date, and particulars within 24 hours' USING ERRCODE = 'check_violation';
    END IF;

    -- RCP-M4: the same bank reference cannot be credited twice (also enforced by uq_receipts_txn_ref).
    IF COALESCE(TRIM(p_trx_id), '') <> '' THEN
        PERFORM pg_advisory_xact_lock(hashtext('receipt_txn'), hashtext(p_society_id::TEXT || '|' || lower(btrim(p_trx_id))));
        SELECT COUNT(*) INTO v_dup_count
          FROM receipts r
         WHERE r.society_id = p_society_id
           AND lower(btrim(r.transaction_id)) = lower(btrim(p_trx_id))
           AND r.status NOT IN ('cancelled', 'rejected');
        IF v_dup_count > 0 THEN
            RAISE EXCEPTION 'A receipt with transaction reference % already exists', p_trx_id USING ERRCODE = 'check_violation';
        END IF;
    END IF;

    INSERT INTO receipts(
        society_id, user_id, entity_id, role, receipt_date, acc_id, particulars,
        amount, mode, cheque_no, transaction_id, status, confirmed_by, confirmed_at,
        source_reference, created_at, created_by, verifier_policy
    ) VALUES (
        p_society_id, p_created_by, p_entity_id, p_role, p_receipt_date, p_acc_id, p_particulars,
        p_amount, p_mode, p_cheque_no, p_trx_id, v_status, NULL, NULL,
        p_source_reference, NOW(), p_created_by, v_policy
    ) RETURNING id INTO v_receipt_id;

    v_trx_id := NULL;
    v_journal_id := NULL;

    status := v_status;
    receipt_id := v_receipt_id;
    transaction_id := v_trx_id;
    journal_id := v_journal_id;
    cash_warning := v_cash_warning;

    RETURN NEXT;
END;
$$;

-- Admin direct post. When the admin is paying their own flat's dues (or an office-bearer's flat) nothing is posted here:
-- a pending receipt is raised for the treasurer / secretary / joint secretary to verify (O4).
CREATE OR REPLACE FUNCTION fn_pay_apartment_dues_fifo(
    p_apartment_id INT,
    p_amount       NUMERIC,
    p_mode         VARCHAR DEFAULT 'cash',
    p_confirmed_by INT     DEFAULT NULL,
    p_particulars  TEXT    DEFAULT NULL
)
RETURNS TABLE(transaction_id INT, allocated NUMERIC, unallocated NUMERIC, journal_id INT, receipt_id INT)
LANGUAGE plpgsql AS $$
DECLARE
    v_society INT;
    v_rid     INT;
BEGIN
    IF p_amount IS NULL OR p_amount <= 0 THEN
        RAISE EXCEPTION 'Amount must be > 0';
    END IF;
    SELECT society_id INTO v_society FROM apartments WHERE id = p_apartment_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'Apartment not found'; END IF;

    IF p_confirmed_by IS NOT NULL AND fn_receipt_needs_officer(v_society, p_confirmed_by, p_apartment_id) THEN
        INSERT INTO receipts (society_id, user_id, entity_id, role, receipt_date, acc_id, particulars, amount, mode,
                              status, created_by, verifier_policy)
        VALUES (v_society, p_confirmed_by, p_apartment_id, 'apartment', CURRENT_DATE, NULL,
                COALESCE(p_particulars, 'Maintenance Payment (own flat, awaiting officer verification)'),
                ROUND(p_amount, 2), COALESCE(p_mode, 'cash'), 'pending', p_confirmed_by, 'officer')
        RETURNING id INTO v_rid;
        RETURN QUERY SELECT NULL::INT, 0::NUMERIC, ROUND(p_amount, 2), NULL::INT, v_rid;
        RETURN;
    END IF;

    RETURN QUERY
    SELECT * FROM fn_apply_apartment_dues_fifo_core(
        p_apartment_id, p_amount, p_mode, p_confirmed_by, p_particulars,
        'receivables', NULL
    );
END;
$$;

CREATE OR REPLACE FUNCTION fn_report_apartment_payment_fifo(
    p_apartment_id INT,
    p_amount       NUMERIC,
    p_mode         VARCHAR DEFAULT 'cash',
    p_reported_by  INT     DEFAULT NULL,
    p_particulars  TEXT    DEFAULT NULL,
    p_reference    VARCHAR DEFAULT NULL
)
RETURNS TABLE(receipt_id INT, status TEXT) LANGUAGE plpgsql AS $$
DECLARE
    v_society_id INT;
    v_owns       BOOLEAN;
    v_receipt_id INT;
    v_max        NUMERIC;
    v_amount     NUMERIC;
    v_ref        TEXT := NULLIF(btrim(COALESCE(p_reference, '')), '');
BEGIN
    IF p_amount IS NULL OR p_amount <= 0 THEN
        RETURN QUERY SELECT NULL::INT, 'Error: Amount must be > 0'::TEXT; RETURN;
    END IF;
    v_amount := ROUND(p_amount, 2);

    SELECT society_id INTO v_society_id FROM apartments WHERE id = p_apartment_id;
    IF NOT FOUND THEN
        RETURN QUERY SELECT NULL::INT, 'Error: Apartment not found'::TEXT; RETURN;
    END IF;

    SELECT EXISTS (
        SELECT 1 FROM users
         WHERE id = p_reported_by AND role = 'apartment' AND linked_id = p_apartment_id
           AND society_id = v_society_id AND active
    ) INTO v_owns;
    IF NOT v_owns THEN
        RETURN QUERY SELECT NULL::INT, 'Error: You are not authorized to report a payment for this apartment'::TEXT; RETURN;
    END IF;

    SELECT max_receipt_amount INTO v_max FROM societies WHERE id = v_society_id;
    IF v_max IS NOT NULL AND v_amount > v_max THEN
        RETURN QUERY SELECT NULL::INT, ('Error: Amount exceeds the society limit of Rs ' || v_max)::TEXT; RETURN;
    END IF;
    IF p_mode IS NULL OR p_mode NOT IN ('cash', 'cheque', 'upi', 'card', 'bank', 'crypto', 'neft', 'rtgs', 'imp', 'other') THEN
        RETURN QUERY SELECT NULL::INT, 'Error: Invalid payment mode'::TEXT; RETURN;
    END IF;
    IF p_mode <> 'cash' AND v_ref IS NULL THEN
        RETURN QUERY SELECT NULL::INT, 'Error: Enter the transaction reference (UTR / cheque number) for a non-cash payment'::TEXT; RETURN;
    END IF;

    PERFORM pg_advisory_xact_lock(hashtext('self_report'), hashtext(p_apartment_id::TEXT));
    IF v_ref IS NOT NULL AND EXISTS (
        SELECT 1 FROM receipts r WHERE r.society_id = v_society_id AND lower(btrim(r.transaction_id)) = lower(v_ref)
           AND r.status NOT IN ('cancelled', 'rejected')) THEN
        RETURN QUERY SELECT NULL::INT, 'Error: That transaction reference has already been used for a payment'::TEXT; RETURN;
    END IF;
    IF p_mode = 'cash' AND EXISTS (
        SELECT 1 FROM receipts r WHERE r.society_id = v_society_id AND r.entity_id = p_apartment_id AND r.role = 'apartment'
           AND r.mode = 'cash' AND r.status = 'pending' AND r.amount = v_amount AND r.receipt_date = CURRENT_DATE) THEN
        RETURN QUERY SELECT NULL::INT, 'Error: An identical cash payment is already awaiting verification'::TEXT; RETURN;
    END IF;

    INSERT INTO receipts (
        society_id, user_id, entity_id, role, receipt_date, acc_id,
        particulars, amount, mode, transaction_id, status, created_by
    ) VALUES (
        v_society_id, p_reported_by, p_apartment_id, 'apartment', CURRENT_DATE, NULL,
        COALESCE(p_particulars, 'Maintenance Payment (Self-reported, FIFO)'),
        v_amount, p_mode, v_ref, 'pending', p_reported_by
    ) RETURNING id INTO v_receipt_id;

    RETURN QUERY SELECT v_receipt_id, 'Success: Payment reported (FIFO). Awaiting verification.'::TEXT;
END;
$$;

CREATE OR REPLACE FUNCTION fn_confirm_apartment_self_payment(
    p_receipt_id   INT,
    p_confirmed_by INT,
    p_mode         VARCHAR DEFAULT NULL
)
RETURNS TEXT LANGUAGE plpgsql AS $$
DECLARE
    v_receipt   receipts%ROWTYPE;
    v_result    RECORD;
    v_err       TEXT;
    v_mode      VARCHAR(20);
BEGIN
    SELECT * INTO v_receipt FROM receipts
     WHERE id = p_receipt_id AND role = 'apartment' AND status = 'pending'
     FOR UPDATE;
    IF NOT FOUND THEN
        RETURN 'Error: Receipt not found or not pending';
    END IF;

    v_err := fn_receipt_verifier_error(v_receipt.society_id, p_confirmed_by, v_receipt.created_by,
                                       v_receipt.verifier_policy, v_receipt.id);
    IF v_err IS NOT NULL THEN RETURN 'Error: ' || v_err; END IF;

    v_mode := COALESCE(p_mode, v_receipt.mode);
    IF v_mode IS NULL OR v_mode NOT IN ('cash', 'cheque', 'upi', 'card', 'bank', 'crypto', 'neft', 'rtgs', 'imp', 'other') THEN
        RETURN 'Error: invalid payment mode ' || COALESCE(v_mode, '(none)');
    END IF;
    IF v_mode = 'cash' AND v_receipt.mode IS DISTINCT FROM 'cash'
       AND fn_cash_limit_mode(v_receipt.society_id) = 'block'
       AND fn_check_cash_receipt_limit(v_receipt.society_id, v_receipt.amount, v_mode, v_receipt.entity_id,
                                       v_receipt.role, v_receipt.receipt_date, v_receipt.id, v_receipt.source_reference) IS NOT NULL THEN
        RETURN 'Error: ' || fn_check_cash_receipt_limit(v_receipt.society_id, v_receipt.amount, v_mode, v_receipt.entity_id,
                                       v_receipt.role, v_receipt.receipt_date, v_receipt.id, v_receipt.source_reference);
    END IF;

    SELECT * INTO v_result FROM fn_apply_apartment_dues_fifo_core(
        v_receipt.entity_id, v_receipt.amount, v_mode,
        p_confirmed_by, v_receipt.particulars, 'receipts', v_receipt.id
    );

    UPDATE receipts
       SET status = 'confirmed', mode = v_mode, confirmed_by = p_confirmed_by, confirmed_at = NOW()
     WHERE id = p_receipt_id;

    RETURN 'Success: Payment confirmed and posted — transaction #' || v_result.transaction_id::TEXT;
END;
$$;

CREATE OR REPLACE FUNCTION fn_report_apartment_payment_selective(
    p_apartment_id INT,
    p_amount       NUMERIC,
    p_receivable_ids INT[],
    p_mode         VARCHAR,
    p_reported_by  INT,
    p_cheque_no    VARCHAR DEFAULT NULL,
    p_trx_id       VARCHAR DEFAULT NULL
)
RETURNS INT LANGUAGE plpgsql AS $$
DECLARE
    v_society_id INT;
    v_receipt_id INT;
    v_owns       BOOLEAN;
    v_ref        VARCHAR(255);
    v_max        NUMERIC;
    v_amount     NUMERIC;
    v_trx        TEXT := NULLIF(btrim(COALESCE(p_trx_id, '')), '');
    v_valid      INT;
BEGIN
    SELECT society_id INTO v_society_id FROM apartments WHERE id = p_apartment_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'Apartment not found'; END IF;

    -- O3: the owner of THIS flat, or an admin of THIS society (never a vendor / guard whose linked_id happens to match).
    SELECT EXISTS (
        SELECT 1 FROM users u
         WHERE u.id = p_reported_by AND u.active
           AND ((u.role = 'apartment' AND u.linked_id = p_apartment_id AND u.society_id = v_society_id)
             OR (u.role = 'admin' AND u.society_id = v_society_id)
             OR u.is_master_admin)
    ) INTO v_owns;
    IF NOT v_owns THEN RAISE EXCEPTION 'Unauthorized: User does not own apartment %', p_apartment_id; END IF;

    IF p_amount IS NULL OR p_amount <= 0 THEN RAISE EXCEPTION 'Amount must be > 0'; END IF;
    v_amount := ROUND(p_amount, 2);
    SELECT max_receipt_amount INTO v_max FROM societies WHERE id = v_society_id;
    IF v_max IS NOT NULL AND v_amount > v_max THEN
        RAISE EXCEPTION 'Amount exceeds the society limit of Rs % for one receipt', v_max;
    END IF;
    IF p_mode IS NULL OR p_mode NOT IN ('cash', 'cheque', 'upi', 'card', 'bank', 'crypto', 'neft', 'rtgs', 'imp', 'other') THEN
        RAISE EXCEPTION 'Invalid payment mode %', COALESCE(p_mode, '(none)');
    END IF;
    IF p_mode <> 'cash' AND v_trx IS NULL AND COALESCE(btrim(p_cheque_no), '') = '' THEN
        RAISE EXCEPTION 'Enter the transaction reference (UTR / cheque number) for a non-cash payment';
    END IF;

    -- every bill named must be an open bill of this flat
    IF p_receivable_ids IS NULL OR COALESCE(array_length(p_receivable_ids, 1), 0) = 0 THEN
        RAISE EXCEPTION 'Select at least one bill to pay';
    END IF;
    SELECT COUNT(DISTINCT rv.id) INTO v_valid FROM receivables rv
     WHERE rv.id = ANY (p_receivable_ids) AND rv.entity_id = p_apartment_id AND rv.role = 'apartment'
       AND rv.society_id = v_society_id AND rv.status IN ('pending', 'partial');
    IF v_valid <> (SELECT COUNT(DISTINCT x) FROM unnest(p_receivable_ids) x) THEN
        RAISE EXCEPTION 'One or more selected bills are not open bills of this apartment';
    END IF;

    PERFORM pg_advisory_xact_lock(hashtext('self_report'), hashtext(p_apartment_id::TEXT));
    IF v_trx IS NOT NULL AND EXISTS (
        SELECT 1 FROM receipts r WHERE r.society_id = v_society_id AND lower(btrim(r.transaction_id)) = lower(v_trx)
           AND r.status NOT IN ('cancelled', 'rejected')) THEN
        RAISE EXCEPTION 'That transaction reference has already been used for a payment';
    END IF;

    v_ref := 'SELECTIVE:' || array_to_string(p_receivable_ids, ',');

    INSERT INTO receipts(
        society_id, user_id, entity_id, role, receipt_date,
        acc_id, particulars, amount, mode, cheque_no, transaction_id, status, created_by, source_reference
    ) VALUES (
        v_society_id, p_reported_by, p_apartment_id, 'apartment', CURRENT_DATE,
        NULL, 'Owner Reported Payment (Selective)', v_amount, p_mode, p_cheque_no, v_trx, 'pending', p_reported_by, v_ref
    ) RETURNING id INTO v_receipt_id;

    RETURN v_receipt_id;
END;
$$;

CREATE OR REPLACE FUNCTION fn_confirm_apartment_self_payment_selective(
    p_receipt_id   INT,
    p_confirmed_by INT,
    p_mode         VARCHAR DEFAULT NULL
)
RETURNS TEXT LANGUAGE plpgsql AS $$
DECLARE
    v_receipt   receipts%ROWTYPE;
    v_result    RECORD;
    v_receivable_ids INT[];
    v_err       TEXT;
    v_mode      VARCHAR(20);
BEGIN
    SELECT * INTO v_receipt FROM receipts
     WHERE id = p_receipt_id AND role = 'apartment' AND status = 'pending'
     FOR UPDATE;
    IF NOT FOUND THEN
        RETURN 'Error: Receipt not found or not pending';
    END IF;

    IF v_receipt.source_reference IS NULL OR v_receipt.source_reference NOT LIKE 'SELECTIVE:%' THEN
        RETURN 'Error: Receipt is not a selective payment receipt';
    END IF;

    v_err := fn_receipt_verifier_error(v_receipt.society_id, p_confirmed_by, v_receipt.created_by,
                                       v_receipt.verifier_policy, v_receipt.id);
    IF v_err IS NOT NULL THEN RETURN 'Error: ' || v_err; END IF;

    v_mode := COALESCE(p_mode, v_receipt.mode);
    IF v_mode IS NULL OR v_mode NOT IN ('cash', 'cheque', 'upi', 'card', 'bank', 'crypto', 'neft', 'rtgs', 'imp', 'other') THEN
        RETURN 'Error: invalid payment mode ' || COALESCE(v_mode, '(none)');
    END IF;
    IF v_mode = 'cash' AND v_receipt.mode IS DISTINCT FROM 'cash'
       AND fn_cash_limit_mode(v_receipt.society_id) = 'block'
       AND fn_check_cash_receipt_limit(v_receipt.society_id, v_receipt.amount, v_mode, v_receipt.entity_id,
                                       v_receipt.role, v_receipt.receipt_date, v_receipt.id, NULL) IS NOT NULL THEN
        RETURN 'Error: ' || fn_check_cash_receipt_limit(v_receipt.society_id, v_receipt.amount, v_mode, v_receipt.entity_id,
                                       v_receipt.role, v_receipt.receipt_date, v_receipt.id, NULL);
    END IF;

    v_receivable_ids := string_to_array(substring(v_receipt.source_reference from 11), ',')::INT[];

    SELECT * INTO v_result FROM fn_apply_apartment_dues_selective_core(
        v_receipt.entity_id, v_receipt.amount, v_receivable_ids, v_mode,
        p_confirmed_by, v_receipt.particulars, 'receipts', v_receipt.id
    );

    UPDATE receipts
       SET status = 'confirmed', mode = v_mode, confirmed_by = p_confirmed_by, confirmed_at = NOW()
     WHERE id = p_receipt_id;

    RETURN 'Success: Selective payment confirmed and posted — transaction #' || v_result.transaction_id::TEXT;
END;
$$;

-- Only a legitimate verifier of the record's own society may reject; a penalty needs a reason and cannot exceed the
-- amount that was claimed.
CREATE OR REPLACE FUNCTION fn_reject_apartment_self_payment(
    p_type VARCHAR, -- 'receipt' or 'bill_group'
    p_id TEXT,      -- receipt_id or bill_group_id
    p_confirmed_by INT,
    p_penalty_amount NUMERIC DEFAULT 0,
    p_reason TEXT DEFAULT NULL
) RETURNS TEXT LANGUAGE plpgsql AS $$
DECLARE
    v_entity_id INT;
    v_society_id INT;
    v_penalty_acc INT;
    v_rec receipts%ROWTYPE;
    v_claimed NUMERIC;
    v_err TEXT;
    v_penalty NUMERIC := COALESCE(p_penalty_amount, 0);
BEGIN
    IF v_penalty < 0 THEN RETURN 'Error: The penalty cannot be negative.'; END IF;
    IF v_penalty > 0 AND COALESCE(btrim(p_reason), '') = '' THEN
        RETURN 'Error: Give a reason when a penalty is charged.';
    END IF;

    IF p_type = 'receipt' THEN
        SELECT * INTO v_rec FROM receipts WHERE id = p_id::INT AND status = 'pending' FOR UPDATE;
        IF NOT FOUND THEN RETURN 'Error: Receipt not found or not pending.'; END IF;
        v_err := fn_receipt_verifier_error(v_rec.society_id, p_confirmed_by, NULL, v_rec.verifier_policy, v_rec.id);
        IF v_err IS NOT NULL THEN RETURN 'Error: ' || v_err; END IF;
        v_entity_id := v_rec.entity_id; v_society_id := v_rec.society_id; v_claimed := v_rec.amount;
        IF v_penalty > v_claimed THEN RETURN 'Error: The penalty cannot exceed the amount claimed (Rs ' || v_claimed || ').'; END IF;

        UPDATE receipts
           SET status = 'rejected', confirmed_by = p_confirmed_by, confirmed_at = NOW()
         WHERE id = v_rec.id;

    ELSIF p_type = 'bill_group' THEN
        SELECT entity_id, society_id, COALESCE(SUM(reported_amount), 0) INTO v_entity_id, v_society_id, v_claimed
          FROM receivables
         WHERE bill_group_id = p_id::UUID AND status = 'unverified'
         GROUP BY entity_id, society_id
         LIMIT 1;

        IF NOT FOUND THEN RETURN 'Error: Bill group not found or not unverified.'; END IF;
        v_err := fn_receipt_verifier_error(v_society_id, p_confirmed_by, NULL, 'standard', NULL);
        IF v_err IS NOT NULL THEN RETURN 'Error: ' || v_err; END IF;
        IF v_penalty > v_claimed THEN RETURN 'Error: The penalty cannot exceed the amount claimed (Rs ' || v_claimed || ').'; END IF;

        UPDATE receivables
           SET status = 'pending', -- revert to pending
               reported_amount = NULL,
               reported_mode = NULL,
               reported_reference = NULL,
               reported_at = NULL,
               reported_by = NULL
         WHERE bill_group_id = p_id::UUID AND status = 'unverified';
    ELSE
        RETURN 'Error: Invalid type';
    END IF;

    INSERT INTO audit_events (society_id, actor_id, actor_role, action, resource_type, resource_id, after_value, reason, source)
    VALUES (v_society_id, p_confirmed_by, (SELECT u.role FROM users u WHERE u.id = p_confirmed_by),
            'self_payment_reject', CASE p_type WHEN 'receipt' THEN 'receipts' ELSE 'receivables' END, p_id,
            jsonb_build_object('type', p_type, 'penalty', v_penalty, 'claimed', v_claimed), NULLIF(btrim(p_reason), ''), 'sql');

    IF v_penalty > 0 THEN
        SELECT id INTO v_penalty_acc FROM accounts
         WHERE society_id = v_society_id AND name ILIKE '%Bank Charges%' LIMIT 1;
        IF v_penalty_acc IS NULL THEN
            SELECT id INTO v_penalty_acc FROM accounts
             WHERE society_id = v_society_id AND name ILIKE '%Maintenance%' LIMIT 1;
        END IF;

        INSERT INTO receivables (
            society_id, entity_id, role,
            acc_id, description, period_month,
            base_amount, amount, paid_principal, due_date, status
        ) VALUES (
            v_society_id, v_entity_id, 'apartment',
            v_penalty_acc, 'Bank Bounce Penalty - ' || left(btrim(p_reason), 150), DATE_TRUNC('month', CURRENT_DATE)::DATE,
            v_penalty, v_penalty, 0, CURRENT_DATE, 'pending'
        );
    END IF;

    RETURN 'Success: Payment rejected.';
END;
$$;

-- End of shift: the guard declares the cash in hand; the system compares it with the cash receipts the guard raised that day.
CREATE OR REPLACE FUNCTION fn_guard_cash_handover_submit(
    p_society_id INT, p_guard_user_id INT, p_shift_date DATE, p_declared_cash NUMERIC, p_note TEXT DEFAULT NULL
) RETURNS TABLE (handover_id INT, expected_cash NUMERIC, declared_cash NUMERIC, difference NUMERIC, status VARCHAR)
LANGUAGE plpgsql AS $$
DECLARE
    v_expected NUMERIC(12, 2);
    v_count    INT;
    v_id       INT;
    v_status   VARCHAR(10);
BEGIN
    IF NOT EXISTS (SELECT 1 FROM users u WHERE u.id = p_guard_user_id AND u.society_id = p_society_id
                      AND u.role = 'security' AND u.active) THEN
        RAISE EXCEPTION 'Only an active security guard of this society can hand over cash' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF p_shift_date IS NULL OR p_shift_date > CURRENT_DATE THEN RAISE EXCEPTION 'Shift date cannot be in the future'; END IF;
    IF p_declared_cash IS NULL OR p_declared_cash < 0 THEN RAISE EXCEPTION 'Declared cash cannot be negative'; END IF;

    SELECT COALESCE(SUM(r.amount), 0), COUNT(*) INTO v_expected, v_count
      FROM receipts r
     WHERE r.society_id = p_society_id AND r.created_by = p_guard_user_id AND r.receipt_date = p_shift_date
       AND r.mode = 'cash' AND r.status IN ('pending', 'confirmed');
    v_status := CASE WHEN ROUND(p_declared_cash, 2) = v_expected THEN 'submitted' ELSE 'disputed' END;

    INSERT INTO cash_handovers (society_id, guard_user_id, shift_date, receipts_count, expected_cash, declared_cash, status, note)
    VALUES (p_society_id, p_guard_user_id, p_shift_date, v_count, v_expected, ROUND(p_declared_cash, 2), v_status, p_note)
    RETURNING id INTO v_id;

    RETURN QUERY SELECT h.id, h.expected_cash, h.declared_cash, h.difference, h.status
                   FROM cash_handovers h WHERE h.id = v_id;
END;
$$;

CREATE OR REPLACE FUNCTION fn_guard_cash_handover_accept(p_handover_id INT, p_accepted_by INT, p_society_id INT)
RETURNS TEXT LANGUAGE plpgsql AS $$
DECLARE
    v_h   cash_handovers%ROWTYPE;
    v_err TEXT;
BEGIN
    SELECT * INTO v_h FROM cash_handovers WHERE id = p_handover_id AND society_id = p_society_id FOR UPDATE;
    IF NOT FOUND THEN RETURN 'Error: Hand-over not found'; END IF;
    IF v_h.status = 'accepted' THEN RETURN 'Already accepted'; END IF;
    v_err := fn_receipt_verifier_error(p_society_id, p_accepted_by, v_h.guard_user_id, 'standard', NULL);
    IF v_err IS NOT NULL THEN RETURN 'Error: ' || v_err; END IF;
    UPDATE cash_handovers SET status = 'accepted', accepted_by = p_accepted_by, accepted_at = NOW() WHERE id = p_handover_id;
    INSERT INTO audit_events (society_id, actor_id, actor_role, action, resource_type, resource_id, after_value, source)
    VALUES (p_society_id, p_accepted_by, (SELECT u.role FROM users u WHERE u.id = p_accepted_by),
            'cash_handover_accept', 'cash_handovers', p_handover_id::TEXT,
            jsonb_build_object('expected', v_h.expected_cash, 'declared', v_h.declared_cash, 'difference', v_h.difference), 'sql');
    RETURN CASE WHEN v_h.difference = 0 THEN 'Success: Hand-over accepted.'
                ELSE 'Success: Hand-over accepted with a difference of Rs ' || v_h.difference END;
END;
$$;

CREATE OR REPLACE FUNCTION fn_set_society_upi(p_society_id INT, p_user_id INT, p_vpa VARCHAR, p_payee_name VARCHAR DEFAULT NULL)
RETURNS TEXT LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM users u WHERE u.id = p_user_id AND u.active AND u.society_id = p_society_id
                      AND u.role IN ('admin', 'accountant')) THEN
        RETURN 'Error: only an admin or accountant of this society can set the UPI handle';
    END IF;
    IF p_vpa IS NOT NULL AND p_vpa !~ '^[A-Za-z0-9._-]{2,64}@[A-Za-z0-9.-]{2,32}$' THEN
        RETURN 'Error: that is not a valid UPI handle (for example societyname@bank)';
    END IF;
    UPDATE societies SET upi_vpa = NULLIF(btrim(p_vpa), ''), upi_payee_name = NULLIF(btrim(p_payee_name), '') WHERE id = p_society_id;
    INSERT INTO audit_events (society_id, actor_id, actor_role, action, resource_type, resource_id, after_value, source)
    VALUES (p_society_id, p_user_id, (SELECT u.role FROM users u WHERE u.id = p_user_id), 'society_upi_set', 'societies',
            p_society_id::TEXT, jsonb_build_object('upi_vpa', p_vpa, 'payee', p_payee_name), 'sql');
    RETURN 'Success: UPI handle saved.';
END;
$$;

-- Adds user_id / created_by (the guard's own-receipts list filters on user_id, which this function never returned, so that
-- list failed), provisional_no, verifier_policy and source_reference, and names a visitor receipt after the visitor and the flat.
CREATE OR REPLACE FUNCTION fn_receipts_list(
    p_society_id  INT,
    p_search      TEXT DEFAULT NULL,
    p_entity_id   INT  DEFAULT NULL,
    p_entity_role TEXT DEFAULT NULL
)
RETURNS TABLE (
    id INT, society_id INT, entity_id INT, role VARCHAR(10), entity_name TEXT,
    receipt_date DATE, acc_id INT, account_name TEXT,
    particulars TEXT, amount NUMERIC(10,2), mode VARCHAR(20),
    cheque_no VARCHAR(50), transaction_id VARCHAR(255), status VARCHAR(20),
    confirmed_by INT, confirmed_at TIMESTAMP,
    last_printed_at TIMESTAMP, last_emailed_at TIMESTAMP, created_at TIMESTAMP,
    reconciled_at TIMESTAMP, reconciled_by INT, bank_statement_line_id INT,
    initiated_by VARCHAR(100),
    user_id INT, created_by INT, provisional_no VARCHAR(30), verifier_policy VARCHAR(10), source_reference VARCHAR(255)
)
LANGUAGE plpgsql STABLE AS $$
BEGIN
    RETURN QUERY
    SELECT
        r.id::INT, r.society_id::INT, r.entity_id::INT, r.role::VARCHAR(20),
        CASE
            WHEN r.role = 'apartment' THEN COALESCE(ap.flat_number||' — '||COALESCE(ap.owner_name,''), '')
            WHEN r.role = 'vendor'    THEN COALESCE(v.name||COALESCE(' ('||v.service_type||')',''), '')
            WHEN r.role = 'security'  THEN COALESCE(s.name, '')
            WHEN r.role = 'other' AND r.entity_id IS NOT NULL AND ao.id IS NOT NULL
                 THEN 'Visitor: ' || COALESCE(NULLIF(btrim(r.source_reference), ''), 'unnamed') || ' (to ' || ao.flat_number || ')'
            ELSE COALESCE('Other #'||r.entity_id::TEXT, '')
        END::TEXT,
        r.receipt_date::DATE,
        r.acc_id::INT,
        COALESCE(a.name, '—')::TEXT,
        r.particulars::TEXT,
        r.amount::NUMERIC(10,2), r.mode::VARCHAR(20),
        COALESCE(r.cheque_no,'')::VARCHAR(50),
        COALESCE(r.transaction_id,'')::VARCHAR(255),
        r.status::VARCHAR(20),
        r.confirmed_by::INT, r.confirmed_at::TIMESTAMP,
        r.last_printed_at::TIMESTAMP, r.last_emailed_at::TIMESTAMP,
        r.created_at::TIMESTAMP,
        r.reconciled_at::TIMESTAMP, r.reconciled_by::INT, r.bank_statement_line_id::INT,
        COALESCE(u.name, '')::VARCHAR(100) AS initiated_by,
        COALESCE(r.user_id, r.created_by)::INT, r.created_by::INT, r.provisional_no::VARCHAR(30),
        r.verifier_policy::VARCHAR(10), r.source_reference::VARCHAR(255)
    FROM receipts r
    LEFT JOIN accounts      a  ON a.id  = r.acc_id AND a.society_id = r.society_id
    LEFT JOIN apartments   ap  ON ap.id = r.entity_id AND r.role = 'apartment'
    LEFT JOIN apartments   ao  ON ao.id = r.entity_id AND r.role = 'other' AND ao.society_id = r.society_id
    LEFT JOIN vendors       v  ON  v.id = r.entity_id AND r.role = 'vendor'
    LEFT JOIN security_staff s ON  s.id = r.entity_id AND r.role = 'security'
    LEFT JOIN users          u ON  u.id = COALESCE(r.user_id, r.created_by)
    WHERE r.society_id = p_society_id
      AND (p_entity_id   IS NULL OR r.entity_id = p_entity_id)
      AND (p_entity_role IS NULL OR r.role = p_entity_role)
      AND (p_search IS NULL
           OR r.particulars ILIKE '%'||p_search||'%'
           OR a.name        ILIKE '%'||p_search||'%')
    ORDER BY r.receipt_date DESC, r.id DESC;
END;
$$;

CREATE OR REPLACE FUNCTION fn_verify_receipt(
    p_receipt_id   INT,
    p_confirmed_by INT,
    p_mode         VARCHAR DEFAULT NULL,
    p_society_id   INT     DEFAULT NULL
)
RETURNS TABLE(receipt_id INT, receipt_number VARCHAR(64), msg TEXT)
LANGUAGE plpgsql AS $$
DECLARE
    v_rec    receipts%ROWTYPE;
    v_trx_id INT;
    v_journal_id INT;
    v_bank_acc INT;
    v_mode VARCHAR(20);
    v_number VARCHAR(64);
    v_err TEXT;
BEGIN
    -- RCP-H1: when the caller's society is supplied (the application always supplies it) the receipt
    -- must belong to it; a receipt of another society looks exactly like a missing one.
    -- p_society_id stays optional only for internal SQL callers (fn_verify_event_ticket).
    IF p_society_id IS NOT NULL THEN
        SELECT * INTO v_rec FROM receipts WHERE id = p_receipt_id AND society_id = p_society_id FOR UPDATE;
    ELSE
        SELECT * INTO v_rec FROM receipts WHERE id = p_receipt_id FOR UPDATE;
    END IF;
    IF NOT FOUND    THEN receipt_id := p_receipt_id; receipt_number := NULL; msg := 'Error: Receipt not found'; RETURN NEXT; RETURN; END IF;
    IF v_rec.status = 'confirmed'  THEN receipt_id := p_receipt_id; receipt_number := v_rec.receipt_number; msg := 'Already confirmed'; RETURN NEXT; RETURN; END IF;
    IF v_rec.status = 'cancelled'  THEN receipt_id := p_receipt_id; receipt_number := v_rec.receipt_number; msg := 'Error: Receipt is cancelled'; RETURN NEXT; RETURN; END IF;
    IF v_rec.acc_id IS NULL        THEN receipt_id := p_receipt_id; receipt_number := v_rec.receipt_number; msg := 'Error: No income account on this receipt'; RETURN NEXT; RETURN; END IF;

    IF p_society_id IS NOT NULL THEN
        -- One rule for who may verify (admin / accountant, or the officers for an office-bearer's own flat) and for
        -- separation of duties; see fn_receipt_verifier_error.
        v_err := fn_receipt_verifier_error(v_rec.society_id, p_confirmed_by, v_rec.created_by, v_rec.verifier_policy, v_rec.id);
        IF v_err IS NOT NULL THEN
            receipt_id := p_receipt_id; receipt_number := v_rec.receipt_number;
            msg := 'Error: ' || v_err;
            RETURN NEXT; RETURN;
        END IF;
    END IF;

    v_mode := COALESCE(p_mode, v_rec.mode);
    -- RCP-M3: the mode used to post must be one the receipts table accepts.
    IF v_mode IS NULL OR NOT (v_mode = ANY (ARRAY['cash','cheque','upi','card','bank','crypto','neft','rtgs','imp','other'])) THEN
        receipt_id := p_receipt_id; receipt_number := v_rec.receipt_number;
        msg := 'Error: invalid payment mode ' || COALESCE(v_mode, '(none)');
        RETURN NEXT; RETURN;
    END IF;
    -- C-01: a receipt entered as UPI/cheque but confirmed as cash never met the
    -- insert-time check, so test it here (excluding the receipt itself).
    IF v_mode = 'cash' AND v_rec.mode IS DISTINCT FROM 'cash'
       AND fn_cash_limit_mode(v_rec.society_id) = 'block'
       AND fn_check_cash_receipt_limit(v_rec.society_id, v_rec.amount, v_mode, v_rec.entity_id,
                                       v_rec.role, v_rec.receipt_date, v_rec.id, v_rec.source_reference) IS NOT NULL THEN
        receipt_id := p_receipt_id; receipt_number := v_rec.receipt_number;
        msg := 'Error: ' || fn_check_cash_receipt_limit(v_rec.society_id, v_rec.amount, v_mode,
                   v_rec.entity_id, v_rec.role, v_rec.receipt_date, v_rec.id, v_rec.source_reference);
        RETURN NEXT; RETURN;
    END IF;
    -- Pass v_rec.acc_id as the credit account so a fund-specific bank
    -- mapping (fund_bank_account_map) can route this receipt's money into
    -- a dedicated account (e.g. a separate Corpus Fund account) instead of
    -- always landing in primary_bank_account_id — see fn_resolve_bank_leg.
    v_bank_acc := fn_resolve_bank_leg(v_rec.society_id, v_mode, v_rec.acc_id);
    v_journal_id := NEXTVAL('seq_transaction_number');

    -- Cr: income account (the receipt's acc_id)
    INSERT INTO transactions(
        society_id, entry_side, trx_date, acc_id, entity_id, role, acc_particulars,
        amount, mode, status, created_by, created_at, source_table, source_id, journal_id
    ) VALUES (
        v_rec.society_id, 'Cr', v_rec.receipt_date, v_rec.acc_id, v_rec.entity_id, v_rec.role,
        v_rec.particulars,
        v_rec.amount, v_mode, 'paid',
        p_confirmed_by, NOW(), 'receipts', v_rec.id, v_journal_id
    ) RETURNING id INTO v_trx_id;

    -- Dr: cash / bank paired side (double-entry)
    IF v_bank_acc IS NOT NULL THEN
        INSERT INTO transactions(
            society_id, entry_side, trx_date, acc_id, entity_id, role, acc_particulars,
            amount, mode, status, created_by, created_at, source_table, source_id, journal_id
        ) VALUES (
            v_rec.society_id, 'Dr', v_rec.receipt_date, v_bank_acc, v_rec.entity_id, v_rec.role,
            'Cash received - ' || v_rec.particulars,
            v_rec.amount, v_mode, 'paid',
            p_confirmed_by, NOW(), 'receipts', v_rec.id, v_journal_id
        );
    END IF;

    -- RCP-M3: write the mode actually used back to the receipt in the same statement that confirms it,
    -- so the printed receipt, the receipt hash and the ledger all show the same mode.
    UPDATE receipts
    SET status       = 'confirmed',
        mode         = v_mode,
        confirmed_by = p_confirmed_by,
        confirmed_at = NOW()
    WHERE id = p_receipt_id;

    v_number := fn_issue_receipt_hash_for_receipt(p_receipt_id);

    receipt_id := p_receipt_id;
    receipt_number := v_number;
    msg := 'Verified: transaction #' || v_trx_id::TEXT || ' receipt_number=' || COALESCE(v_number, 'N/A');
    RETURN NEXT;
END;
$$;

DROP TRIGGER IF EXISTS trg_receipts_a_provisional ON receipts;
CREATE TRIGGER trg_receipts_a_provisional
    BEFORE INSERT ON receipts
    FOR EACH ROW EXECUTE FUNCTION trg_receipts_provisional();

DROP TRIGGER IF EXISTS trg_receipts_z_audit ON receipts;
CREATE TRIGGER trg_receipts_z_audit
    AFTER INSERT OR UPDATE OF status ON receipts
    FOR EACH ROW EXECUTE FUNCTION trg_receipts_audit();

