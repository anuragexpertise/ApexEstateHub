-- Apply once to the live database, as the owner, after reading the preview below.
-- Replaces fn_auto_generate_payables with the version in patch 2.
--
-- PREVIEW (read-only, run it first): past guard shifts that will become pending salary payables.
--   SELECT sr.society_id, sr.security_id, sr.roster_date
--     FROM security_roster sr
--    WHERE sr.roster_date <= CURRENT_DATE
--      AND NOT EXISTS (SELECT 1 FROM payables p WHERE p.roster_id = sr.id)
--      AND EXISTS (SELECT 1 FROM users u WHERE u.role = 'security' AND u.linked_id = sr.security_id
--                                          AND u.society_id = sr.society_id)
--      AND (sr.attendance_status = 'leave_paid' OR EXISTS (
--             SELECT 1 FROM gate_access g WHERE g.society_id = sr.society_id AND g.entity_id = sr.security_id
--                AND g.role = 'SEC' AND g.time_in::DATE = sr.roster_date AND g.time_out IS NOT NULL))
--    ORDER BY 1, 2, 3;

BEGIN;

CREATE OR REPLACE FUNCTION fn_auto_generate_payables(p_society_id INT)
RETURNS VOID LANGUAGE plpgsql AS $$
DECLARE
    rec          RECORD;
    v_acc_id     INT;
    v_desc       TEXT;
BEGIN
    SELECT id INTO v_acc_id FROM accounts
    WHERE society_id = p_society_id AND tab_name = 'Salary'
    LIMIT 1;

    FOR rec IN
        SELECT sr.id AS roster_id, sr.security_id, sr.roster_date, ss.salary_per_shift, ss.ptl_penalty, sr.attendance_status,
               ga.duration_hours
        FROM security_roster sr
        JOIN security_staff ss ON ss.id = sr.security_id
        -- One row per roster day however many times the guard clocked in and out. For a guard,
        -- gate_access.entity_id is security_staff.id (not users.id).
        CROSS JOIN LATERAL (
            SELECT SUM(EXTRACT(EPOCH FROM (g.time_out - g.time_in))) / 3600.0 AS duration_hours
              FROM gate_access g
             WHERE g.society_id = sr.society_id AND g.entity_id = sr.security_id AND g.role = 'SEC'
               AND g.time_in::DATE = sr.roster_date AND g.time_out IS NOT NULL
        ) ga
        WHERE sr.society_id = p_society_id
          AND sr.roster_date <= CURRENT_DATE
          AND (ga.duration_hours IS NOT NULL OR sr.attendance_status = 'leave_paid')
          AND EXISTS (SELECT 1 FROM users u WHERE u.role = 'security' AND u.linked_id = sr.security_id
                                              AND u.society_id = sr.society_id)
          -- Today's pay waits while the guard is still clocked in, or it would be fixed on part of the day.
          AND NOT (sr.roster_date = CURRENT_DATE AND EXISTS (
                SELECT 1 FROM gate_access o WHERE o.society_id = sr.society_id AND o.entity_id = sr.security_id
                   AND o.role = 'SEC' AND o.time_in::DATE = sr.roster_date AND o.time_out IS NULL))
          AND NOT EXISTS (SELECT 1 FROM payables p WHERE p.roster_id = sr.id)
    LOOP
        v_desc := 'Salary ' || TO_CHAR(rec.roster_date, 'DD-Mon-YYYY');
        
        DECLARE
            v_fraction NUMERIC(3, 2);
            v_expected_scans INT := 0;
            v_actual_scans INT := 0;
            v_missed_scans INT := 0;
            v_penalty NUMERIC(10, 2) := 0;
            v_final_amount NUMERIC(10, 2) := 0;
        BEGIN
            IF rec.attendance_status = 'leave_paid' THEN
                v_fraction := 1.0;
                v_desc := v_desc || ' (Paid Leave)';
            ELSIF rec.duration_hours >= 8.0 THEN
                v_fraction := 1.0;
            ELSIF rec.duration_hours >= 4.0 THEN
                v_fraction := 0.5;
            ELSE
                v_fraction := 0.0;
                v_desc := v_desc || ' (Short shift: ' || ROUND(rec.duration_hours::NUMERIC, 1) || 'h - Review required)';
            END IF;

            v_final_amount := COALESCE(rec.salary_per_shift, 0) * v_fraction;

            IF rec.attendance_status != 'leave_paid' AND v_fraction > 0 THEN
                SELECT COALESCE(SUM(FLOOR((rec.duration_hours * 60.0) / COALESCE(NULLIF(pl.scan_interval, 0), 120))), 0)
                INTO v_expected_scans
                FROM patrol_locations pl
                WHERE pl.society_id = p_society_id AND pl.active = TRUE;

                SELECT COUNT(*) INTO v_actual_scans
                FROM patrol_scans ps
                JOIN users u ON u.id = ps.security_user_id AND u.role = 'security' AND u.linked_id = rec.security_id
                WHERE ps.society_id = p_society_id
                  AND EXISTS (SELECT 1 FROM gate_access g
                               WHERE g.society_id = p_society_id AND g.entity_id = rec.security_id AND g.role = 'SEC'
                                 AND g.time_in::DATE = rec.roster_date
                                 AND ps.scanned_at BETWEEN g.time_in AND g.time_out);

                IF v_actual_scans < v_expected_scans THEN
                    v_missed_scans := v_expected_scans - v_actual_scans;
                    v_penalty := v_missed_scans * COALESCE(rec.ptl_penalty, 0);
                    v_final_amount := GREATEST(0, v_final_amount - v_penalty);
                    IF v_penalty > 0 THEN
                        v_desc := v_desc || ' (Penalty: ₹' || v_penalty || ' for ' || v_missed_scans || ' missed patrol scans)';
                    END IF;
                END IF;
            END IF;

            INSERT INTO payables(
                society_id, entity_id, role, acc_id, kind, description,
                roster_id, shift_date, shift_fraction, amount, status, due_date, created_at
            ) VALUES (
                p_society_id, rec.security_id, 'security', v_acc_id, 'salary', v_desc,
                rec.roster_id, rec.roster_date, v_fraction, v_final_amount,
                'pending', rec.roster_date, NOW()
            );

            -- Automatically mark attendance as present if they worked at all and weren't on leave
            IF rec.attendance_status NOT IN ('leave_paid', 'leave_unpaid', 'absent') THEN
                UPDATE security_roster 
                SET attendance_status = 'present' 
                WHERE id = rec.roster_id AND attendance_status = 'scheduled';
            END IF;
        END;
    END LOOP;
END;
$$;

COMMIT;
