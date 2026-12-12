-- alter_004_todo_tasks.sql
-- Adds the To Do Tasks list to an EXISTING database that already has alter_002_receipt_payment_hardening.sql.
-- Fresh installs get this from estatehub.sql. Generated from estatehub.sql (do not edit by hand); one transaction:
--
--     python3 database/alter_database.py --file database/alter_004_todo_tasks.sql
--
--   * fn_todo_tasks(society_id, user_id): the tasks a user is expected to act on - receipts and owner payment reports to
--     verify (same rule as the verify screens), a guard's cash hand-over to accept or to submit, a concern assigned to an
--     admin, overdue dues for an owner, the society's UPI handle for an admin.
--   * fn_reject_apartment_self_payment: a penalty can only be charged on a flat's payment.

-- The "To Do Tasks" list: everything this user is expected to act on, oldest first.
--   * verify receipts and owner payment reports they are allowed to verify (same rule as the verify screens:
--     fn_receipt_verifier_error), flagged high priority once older than 24 hours
--   * accept a guard's cash hand-over
--   * a guard's shifts with cash receipts but no hand-over yet (the total is deliberately not shown: the guard counts the
--     cash and declares it, and the system compares)
--   * concerns assigned to an admin (to accept, then to resolve); overdue dues for an owner; the society's UPI handle for an admin
-- It returns only what the user can act on, so a task never appears for someone who would be refused.
CREATE OR REPLACE FUNCTION fn_todo_tasks(p_society_id INT, p_user_id INT)
RETURNS TABLE (
    task_key   TEXT,       -- stable id, e.g. receipt:123
    task_type  TEXT,       -- verify_receipt | verify_owner_payment | accept_handover | submit_handover | concern | pay_dues | setup_upi
    action_key TEXT,       -- verify | accept_handover | submit_handover | pay_dues | open | info
    title      TEXT,
    detail     TEXT,
    amount     NUMERIC,
    ref_type   TEXT,
    ref_id     TEXT,
    created_at TIMESTAMP,
    age_hours  NUMERIC,
    priority   INT         -- 1 high, 2 normal, 3 low
) LANGUAGE plpgsql AS $$
DECLARE
    v_role     VARCHAR(20);
    v_linked   INT;
    v_utype    VARCHAR(20);
    v_active   BOOLEAN;
    v_officer  BOOLEAN;
    v_verifier BOOLEAN;
    v_finance  BOOLEAN;
BEGIN
    SELECT u.role, u.linked_id, u.user_type, u.active INTO v_role, v_linked, v_utype, v_active
      FROM users u WHERE u.id = p_user_id AND u.society_id = p_society_id;
    IF NOT FOUND OR NOT COALESCE(v_active, FALSE) THEN RETURN; END IF;

    v_officer  := EXISTS (SELECT 1 FROM fn_office_for_user(p_society_id, p_user_id, CURRENT_DATE,
                                                            ARRAY['treasurer', 'secretary', 'joint_secretary']));
    -- The app lets only an admin (and, for an office-bearer's flat, the officers) verify, so that is who is listed here.
    v_finance  := v_role = 'admin';
    v_verifier := v_finance OR v_officer;

    IF v_verifier THEN
        -- receipts and owner payment reports waiting for this user to verify
        RETURN QUERY
        SELECT 'receipt:' || r.id,
               CASE WHEN r.role = 'apartment' AND r.acc_id IS NULL THEN 'verify_owner_payment' ELSE 'verify_receipt' END,
               'verify',
               CASE WHEN r.role = 'apartment' AND r.acc_id IS NULL THEN 'Verify owner payment' ELSE 'Verify receipt' END
                   || CASE WHEN r.verifier_policy = 'officer' THEN ' (office-bearer''s flat)' ELSE '' END,
               COALESCE(CASE r.role
                          WHEN 'apartment' THEN ap.flat_number || COALESCE(' — ' || ap.owner_name, '')
                          WHEN 'vendor'    THEN v.name
                          WHEN 'security'  THEN s.name
                          WHEN 'other'     THEN 'Visitor: ' || COALESCE(NULLIF(btrim(r.source_reference), ''), 'unnamed')
                                                || COALESCE(' (to ' || ao.flat_number || ')', '')
                          ELSE r.particulars END, r.particulars)
                 || ' · ' || upper(r.mode)
                 || COALESCE(' · ' || NULLIF(btrim(r.transaction_id), ''), '')
                 || COALESCE(' · ' || r.provisional_no, ''),
               r.amount, 'receipt', r.id::TEXT, r.created_at,
               ROUND(EXTRACT(EPOCH FROM (NOW() - r.created_at)) / 3600.0, 1),
               CASE WHEN r.created_at < NOW() - INTERVAL '24 hours' THEN 1 ELSE 2 END
          FROM receipts r
          LEFT JOIN apartments     ap ON ap.id = r.entity_id AND r.role = 'apartment'
          LEFT JOIN apartments     ao ON ao.id = r.entity_id AND r.role = 'other'
          LEFT JOIN vendors        v  ON v.id  = r.entity_id AND r.role = 'vendor'
          LEFT JOIN security_staff s  ON s.id  = r.entity_id AND r.role = 'security'
         WHERE r.society_id = p_society_id AND r.status = 'pending'
           AND fn_receipt_verifier_error(r.society_id, p_user_id, r.created_by, r.verifier_policy, NULL) IS NULL;
    END IF;

    IF v_finance THEN
        -- an owner's bill-group payment report (the owner ticked bills and said "I paid")
        RETURN QUERY
        SELECT 'billgroup:' || rv.bill_group_id, 'verify_owner_payment', 'verify', 'Verify owner payment (bills)',
               ap.flat_number || COALESCE(' — ' || ap.owner_name, '')
                   || ' · ' || upper(COALESCE(MAX(rv.reported_mode), 'cash'))
                   || COALESCE(' · ' || NULLIF(MAX(rv.reported_reference), ''), ''),
               SUM(rv.reported_amount), 'bill_group', rv.bill_group_id::TEXT, MIN(rv.reported_at),
               ROUND(EXTRACT(EPOCH FROM (NOW() - MIN(rv.reported_at))) / 3600.0, 1),
               CASE WHEN MIN(rv.reported_at) < NOW() - INTERVAL '24 hours' THEN 1 ELSE 2 END
          FROM receivables rv JOIN apartments ap ON ap.id = rv.entity_id
         WHERE rv.society_id = p_society_id AND rv.status = 'unverified' AND rv.bill_group_id IS NOT NULL
         GROUP BY rv.bill_group_id, ap.flat_number, ap.owner_name;

        -- a guard's hand-over waiting to be accepted
        RETURN QUERY
        SELECT 'handover:' || h.id, 'accept_handover', 'accept_handover',
               CASE WHEN h.status = 'disputed' THEN 'Accept cash hand-over (does not match)' ELSE 'Accept cash hand-over' END,
               COALESCE(g.name, 'Guard') || ' · ' || to_char(h.shift_date, 'DD Mon')
                   || ' · expected Rs ' || h.expected_cash || ', declared Rs ' || h.declared_cash,
               h.declared_cash, 'cash_handover', h.id::TEXT, h.submitted_at,
               ROUND(EXTRACT(EPOCH FROM (NOW() - h.submitted_at)) / 3600.0, 1),
               CASE WHEN h.status = 'disputed' THEN 1 ELSE 2 END
          FROM cash_handovers h LEFT JOIN users g ON g.id = h.guard_user_id
         WHERE h.society_id = p_society_id AND h.status IN ('submitted', 'disputed');
    END IF;

    IF v_role = 'security' THEN
        -- shifts on which this guard took cash but has not handed it over
        RETURN QUERY
        SELECT 'handover_day:' || d.day, 'submit_handover', 'submit_handover',
               'Hand over cash for ' || to_char(d.day, 'DD Mon'),
               d.n || ' cash receipt(s) raised by you', NULL::NUMERIC, 'handover_day', d.day::TEXT, d.first_at,
               ROUND(EXTRACT(EPOCH FROM (NOW() - d.first_at)) / 3600.0, 1),
               CASE WHEN d.day < CURRENT_DATE THEN 1 ELSE 2 END
          FROM (SELECT r.receipt_date AS day, COUNT(*) AS n, SUM(r.amount) AS total, MIN(r.created_at) AS first_at
                  FROM receipts r
                 WHERE r.society_id = p_society_id AND r.created_by = p_user_id AND r.mode = 'cash'
                   AND r.status IN ('pending', 'confirmed') AND r.receipt_date >= CURRENT_DATE - 14
                 GROUP BY r.receipt_date) d
         WHERE NOT EXISTS (SELECT 1 FROM cash_handovers h
                            WHERE h.society_id = p_society_id AND h.guard_user_id = p_user_id AND h.shift_date = d.day);
    END IF;

    IF v_role = 'admin' THEN
        RETURN QUERY
        SELECT 'concern:' || c.id, 'concern', 'open',
               CASE WHEN ca.status = 'assigned' THEN 'Accept concern assigned to you' ELSE 'Resolve concern you accepted' END,
               COALESCE(c.concern_type, 'Concern') || ': ' || left(COALESCE(c.description, ''), 80),
               NULL::NUMERIC, 'concern', c.id::TEXT, ca.created_at,
               ROUND(EXTRACT(EPOCH FROM (NOW() - ca.created_at)) / 3600.0, 1), 2
          FROM concerns_assigns ca JOIN concerns c ON c.id = ca.concern_id
         WHERE ca.society_id = p_society_id AND ca.role = 'ADM' AND ca.entity_id = p_user_id AND ca.status IN ('assigned', 'accepted');

        RETURN QUERY
        SELECT 'setup:upi', 'setup_upi', 'info', 'Add the society''s UPI handle',
               'Owners then see a UPI QR on the Pay Dues screen. Set it under Society Profile or in the setup wizard.',
               NULL::NUMERIC, 'society', p_society_id::TEXT, NOW()::TIMESTAMP, 0::NUMERIC, 3
          FROM societies so WHERE so.id = p_society_id AND so.upi_vpa IS NULL;
    END IF;

    IF v_role = 'apartment' AND v_linked IS NOT NULL AND COALESCE(v_utype, 'owner') NOT IN ('visitor', 'tenant') THEN
        RETURN QUERY
        SELECT 'dues:' || v_linked, 'pay_dues', 'pay_dues', 'Pay overdue maintenance',
               COUNT(*) || ' bill(s) past their due date', SUM(rv.amount - rv.paid_amount),
               'apartment', v_linked::TEXT, MIN(rv.due_date)::TIMESTAMP,
               ROUND(EXTRACT(EPOCH FROM (NOW() - MIN(rv.due_date)::TIMESTAMP)) / 3600.0, 1), 2
          FROM receivables rv
         WHERE rv.society_id = p_society_id AND rv.entity_id = v_linked AND rv.role = 'apartment'
           AND rv.status IN ('pending', 'partial') AND rv.due_date < CURRENT_DATE
        HAVING COUNT(*) > 0 AND SUM(rv.amount - rv.paid_amount) > 0;
    END IF;
END;
$$;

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
        IF v_penalty > 0 AND v_rec.role IS DISTINCT FROM 'apartment' THEN
            RETURN 'Error: A penalty can be charged only on a flat''s payment.';
        END IF;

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
