# app/dash_apps/pages/card_catalogue.py
"""
KPI Card Catalogue — EstateHub v3
===================================
All financial KPIs now query the authoritative tables directly:
  receivables  → credits (auto-generated monthly dues + interest)
  payables     → debits  (auto-generated security payroll per roster shift)
  receipts     → manual credits (fines, donations, pass sales, etc.)
  expenses     → manual debits  (vendor payables, utilities, etc.)
  transactions → the ledger (source of truth for cashbook / balances)

drcr_account semantics:
  'Cr'  → income account  (Society Maintenance, Interest, Society Charge …)
  'Dr'  → expense account (Salary, Electricity, Repairs …)
  ''    → balance-sheet / asset account (can appear on either side)
  NULL  → same as ''

Running balance = SUM(Cr transactions) - SUM(Dr transactions) + BF balance.
"""

from dash import html

# ════════════════════════════════════════════════════════════════════════════
# KPI CARDS — each entry has:
#   query    : parametrised SQL returning a single column 'v'
#   params   : number of %s placeholders (all filled with society_id)
#   format   : 'currency' | 'number' | 'date'
#   icon / color / title / group : display metadata
# ════════════════════════════════════════════════════════════════════════════

KPI_CARDS = {

    # ══════════════════════════════════════════════════════════════════════
    # RECEIVABLES (auto-generated maintenance dues)
    # ══════════════════════════════════════════════════════════════════════

    "kpi_receivables_total": {
        "query": """
            -- 'unverified' = the owner reported a payment that no one has confirmed yet: the money is still owed
            -- (nothing is posted until fn_verify_*), so it stays in the total. Ties to Sundry Debtors in the ledger.
            SELECT COALESCE(SUM(amount - paid_amount), 0) AS v
            FROM receivables
            WHERE society_id=%s AND status IN ('pending','partial','unverified')
        """,
        "params": 1, "format": "currency",
        "icon": "fa-hand-holding-usd", "color": "#17976e",
        "title": "Total Receivables", "group": "Financials",
    },

    "kpi_ptl_to_scan": {
        "query": """
            SELECT pl.location_name || ' (in ' || GREATEST(0, COALESCE(pl.scan_interval, 120) - EXTRACT(EPOCH FROM (NOW() - COALESCE(MAX(ps.scanned_at), CURRENT_DATE::TIMESTAMP)))/60)::INT || 'm)' AS v
            FROM patrol_locations pl
            LEFT JOIN patrol_scans ps ON ps.location_id = pl.id AND ps.security_user_id = %s AND ps.scanned_at >= CURRENT_DATE
            WHERE pl.society_id = %s AND pl.active = TRUE
            GROUP BY pl.id, pl.location_name, pl.scan_interval
            ORDER BY MAX(ps.scanned_at) ASC NULLS FIRST
            LIMIT 1;
        """,
        "params": 2, "format": "text",
        "icon": "fa-map-marker-alt", "color": "#ff9800",
        "title": "PTL to Scan", "group": "Pass Evaluation",
        "scoped": True,
    },

    "kpi_patrol_scans_today": {
        "query": """
            SELECT COUNT(*) AS v
            FROM patrol_scans ps
            WHERE ps.society_id = %s AND ps.scanned_at >= CURRENT_DATE
        """,
        "params": 1, "format": "number",
        "icon": "fa-qrcode", "color": "#1d74d8",
        "title": "Patrol Scans Today", "group": "Patrol",
    },

    "kpi_patrol_tasks_completed": {
        "query": """
            SELECT COUNT(*) AS v
            FROM patrol_tasks pt
            WHERE pt.society_id = %s AND pt.status = 'COMPLETED' AND pt.assigned_at >= CURRENT_DATE
        """,
        "params": 1, "format": "number",
        "icon": "fa-check-circle", "color": "#17976e",
        "title": "Patrol Tasks Completed", "group": "Patrol",
    },

    "kpi_patrol_tasks_missed": {
        "query": """
            SELECT COUNT(*) AS v
            FROM patrol_tasks pt
            WHERE pt.society_id = %s AND pt.status = 'MISSED' AND pt.assigned_at >= CURRENT_DATE
        """,
        "params": 1, "format": "number",
        "icon": "fa-times-circle", "color": "#de5c52",
        "title": "Patrol Tasks Missed", "group": "Patrol",
    },

    "kpi_patrol_tasks_pending": {
        "query": """
            SELECT COUNT(*) AS v
            FROM patrol_tasks pt
            WHERE pt.society_id = %s AND pt.status = 'PENDING' AND pt.assigned_at >= CURRENT_DATE
        """,
        "params": 1, "format": "number",
        "icon": "fa-clock", "color": "#e59620",
        "title": "Patrol Tasks Pending", "group": "Patrol",
    },

    "kpi_channels_total": {
        "query": """
            SELECT COUNT(*) AS v FROM alert_channels WHERE society_id=%s
        """,
        "params": 1, "format": "number",
        "icon": "fa-bullhorn", "color": "#1d74d8",
        "title": "Alert Channels", "group": "Channels",
    },

    "kpi_channels_active": {
        "query": """
            SELECT COUNT(*) AS v FROM alert_channels WHERE society_id=%s AND alert_channels.active=TRUE
        """,
        "params": 1, "format": "number",
        "icon": "fa-check-circle", "color": "#17976e",
        "title": "Active Channels", "group": "Channels",
    },

    "kpi_channels_pending": {
        "query": """
            -- Channels (not events) so the card equals the list it opens. 'calling' is an escalated, still unanswered
            -- alert. Walk-in visitor alerts have no channel; they are counted by kpi_presumed_visitor.
            SELECT COUNT(*) AS v FROM alert_channels ac WHERE ac.society_id=%s AND EXISTS (
                SELECT 1 FROM alert_events pe WHERE pe.channel_id=ac.id AND pe.state IN ('pending','calling')
                  AND (pe.expires_at IS NULL OR pe.expires_at > NOW()))
        """,
        "params": 1, "format": "number",
        "icon": "fa-hourglass-half", "color": "#e59620",
        "title": "Pending Channel Alerts", "group": "Channels",
    },

    "kpi_receivables_overdue": {
        "query": """
            -- Same rule as the Overdue list (fn_receivables_named), fn_apartments_list and
            -- fn_apartment_overdue_outstanding (what gate pass / NOC hang off), so the card and the list it opens agree:
            --  * a bill held by an open dispute is not in default (task 1.5);
            --  * an 'unverified' bill is still OWED (see Total Receivables) but is not OVERDUE: the owner has reported
            --    paying and nobody has verified it yet, so it is not counted as a default while that claim is pending.
            SELECT COALESCE(SUM(r.amount - r.paid_amount), 0) AS v
            FROM receivables r
            WHERE r.society_id=%s AND r.status IN ('pending','partial')
              AND r.due_date < CURRENT_DATE
              AND NOT fn_receivable_disputed_asof(r.id, CURRENT_DATE)
        """,
        "params": 1, "format": "currency",
        "icon": "fa-exclamation-circle", "color": "#de5c52",
        "title": "Overdue Dues", "group": "Financials",
    },

    "kpi_advance_credits": {
        "query": """
            SELECT COALESCE(SUM(amount - paid_amount), 0) AS v
            FROM receivables
            WHERE society_id=%s AND status='credit'
        """,
        "params": 1, "format": "currency",
        "icon": "fa-hand-point-down", "color": "#0ea5a8",
        "title": "Advance Credits", "group": "Financials",
    },
    # Personal: the count comes from fn_todo_tasks(society, user) through the scoped override in
    # card_catalogue_callbacks.py; this query is only the safe default and never runs for a signed-in user.
    "kpi_todo_tasks": {
        "query": """
            SELECT COUNT(*) AS v
            FROM receipts
            WHERE society_id=%s AND FALSE
        """,
        "params": 1, "format": "number",
        "icon": "fa-list-check", "color": "#e59620",
        "title": "To Do Tasks", "group": "Tasks",
    },
    "kpi_receipts_pending": {
        "query": """
            SELECT COUNT(*) AS v
            FROM receipts
            WHERE society_id=%s AND status='pending' AND reconciled_at IS NULL
        """,
        "params": 1, "format": "number",
        "icon": "fa-hourglass-half", "color": "#e59620",
        "title": "Receipts Pending Confirmation", "group": "Financials",
    },

    "kpi_apartments_dues": {
        "query": """
            -- 'unverified' = payment reported by the owner but not yet confirmed: still owed (same rule as Total
            -- Receivables). Ties to fn_apartments_list(..., p_has_dues => TRUE), the list this card opens.
            SELECT COUNT(DISTINCT entity_id) AS v
            FROM receivables
            WHERE society_id=%s AND role='apartment'
              AND status IN ('pending','partial','unverified')
              AND amount - paid_amount > 0
        """,
        "params": 1, "format": "number",
        "icon": "fa-exclamation-triangle", "color": "#de5c52",
        "title": "Apts With Dues", "group": "Society Dashboard",
    },

    "kpi_apartments_no_dues": {
        "query": """
            -- Exact complement of "Apts With Dues": an apartment with an unverified claim still owes it.
            SELECT COUNT(*) AS v FROM apartments a
            WHERE a.society_id=%s AND a.active=TRUE
              AND NOT EXISTS (
                SELECT 1 FROM receivables r
                WHERE r.society_id=a.society_id AND r.entity_id=a.id AND r.role='apartment'
                  AND r.status IN ('pending','partial','unverified')
                  AND r.amount - r.paid_amount > 0
              )
        """,
        "params": 1, "format": "number",
        "icon": "fa-check-circle", "color": "#17976e",
        "title": "Apts Dues Clear", "group": "Society Dashboard",
    },

    "kpi_nocs_total": {
        "query": """
            SELECT COUNT(*) AS v FROM nocs WHERE society_id=%s
        """,
        "params": 1, "format": "number",
        "icon": "fa-file-signature", "color": "#1d74d8",
        "title": "Issued NOCs", "group": "Society Dashboard",
    },


    # ══════════════════════════════════════════════════════════════════════
    # payables (security payroll — auto-generated, pending verification)
    # ══════════════════════════════════════════════════════════════════════

    "kpi_payables_total": {
        "query": """
            SELECT COALESCE(SUM(amount), 0) AS v
            FROM payables
            WHERE society_id=%s AND status='pending'
        """,
        "params": 1, "format": "currency",
        "icon": "fa-wallet", "color": "#de5c52",
        "title": "Total Payables", "group": "Financials",
    },

    "kpi_security_salaries_due": {
        "query": """
            SELECT COALESCE(SUM(amount), 0) AS v
            FROM payables
            WHERE society_id=%s AND role='security' AND status='pending'
              AND kind IN ('salary', 'bonus')
        """,
        "params": 1, "format": "currency",
        "icon": "fa-user-shield", "color": "#b63b3b",
        "title": "Security Salary Due", "group": "Financials",
    },

    "kpi_security_salaries_paid": {
        "query": """
            SELECT COALESCE(SUM(amount), 0) AS v
            FROM payables
            WHERE society_id=%s AND role='security' AND status='verified'
        """,
        "params": 1, "format": "currency",
        "icon": "fa-check-double", "color": "#17976e",
        "title": "Security Salary Paid", "group": "Financials",
    },

    "kpi_security_salary_due": {
        "query": """
            SELECT COALESCE(SUM(amount), 0) AS v
            FROM payables
            WHERE society_id=%s AND role='security' AND status='pending'
              AND kind='salary'
        """,
        "params": 1, "format": "currency",
        "icon": "fa-user-shield", "color": "#b63b3b",
        "title": "Security Salary Due", "group": "Financials",
    },

    "kpi_security_bonus_due": {
        "query": """
            SELECT COALESCE(SUM(amount), 0) AS v
            FROM payables
            WHERE society_id=%s AND role='security' AND status='pending'
              AND kind='bonus'
        """,
        "params": 1, "format": "currency",
        "icon": "fa-star", "color": "#e59620",
        "title": "Security Bonus Due", "group": "Financials",
    },

    # ══════════════════════════════════════════════════════════════════════
    # RECEIPTS (manual credits — this month)
    # ══════════════════════════════════════════════════════════════════════

    "kpi_receipts_month": {
        "query": """
            SELECT COALESCE(SUM(r.amount), 0) AS v
            FROM receipts r
            WHERE r.society_id=%s AND r.status='confirmed'
              AND COALESCE(r.role,'other') NOT IN ('assets','deposits')   -- capital realisations are not receipts of the year
              AND r.receipt_date >= DATE_TRUNC('month', CURRENT_DATE)
              AND r.receipt_date <  DATE_TRUNC('month', CURRENT_DATE) + INTERVAL '1 month'
        """,
        "params": 1, "format": "currency",
        "icon": "fa-receipt", "color": "#17976e",
        "title": "Receipts (Month)", "group": "Financials",
    },

    "kpi_receipts_total": {
        "query": """
            SELECT COALESCE(SUM(amount), 0) AS v
            FROM receipts
            WHERE society_id=%s AND status='confirmed'
              AND COALESCE(role,'other') NOT IN ('assets','deposits')
        """,
        "params": 1, "format": "currency",
        "icon": "fa-receipt", "color": "#17976e",
        "title": "Receipts (All)", "group": "Financials",
    },

    # ══════════════════════════════════════════════════════════════════════
    # EXPENSES (manual debits — this month)
    # ══════════════════════════════════════════════════════════════════════

    "kpi_expenses_month": {
        "query": """
            SELECT COALESCE(SUM(e.amount), 0) AS v
            FROM expenses e
            WHERE e.society_id=%s AND e.status='confirmed'
              AND COALESCE(e.role,'other') NOT IN ('assets','deposits')   -- buying an asset / placing a deposit is not an expense
              AND e.expense_date >= DATE_TRUNC('month', CURRENT_DATE)
              AND e.expense_date <  DATE_TRUNC('month', CURRENT_DATE) + INTERVAL '1 month'
        """,
        "params": 1, "format": "currency",
        "icon": "fa-wallet", "color": "#de5c52",
        "title": "Expenses (Month)", "group": "Financials",
    },

    "kpi_payables_this_month": {
        "query": """
            -- Still to be paid for this month, the counterpart of Total Payables (status 'pending').
            -- (It used to sum status='verified', i.e. what was already PAID - a duplicate of 'Salary Paid (Month)'.)
            SELECT COALESCE(SUM(p.amount), 0) AS v
            FROM payables p
            WHERE p.society_id=%s AND p.status='pending'
              AND p.shift_date >= DATE_TRUNC('month', CURRENT_DATE)
              AND p.shift_date <  DATE_TRUNC('month', CURRENT_DATE) + INTERVAL '1 month'
        """,
        "params": 1, "format": "currency",
        "icon": "fa-money-check-alt", "color": "#e59620",
        "title": "Payables (This Month)", "group": "Financials",
    },

    "kpi_receivables_this_month": {
        "query": """
            -- Still owed for THIS month's billing period: bounded above (it used to take every later period too) and
            -- net of any part-payment, like Total Receivables.
            SELECT COALESCE(SUM(r.amount - r.paid_amount), 0) AS v
            FROM receivables r
            WHERE r.society_id=%s AND r.status IN ('pending','partial','unverified')
              AND r.period_month >= DATE_TRUNC('month', CURRENT_DATE)
              AND r.period_month <  DATE_TRUNC('month', CURRENT_DATE) + INTERVAL '1 month'
        """,
        "params": 1, "format": "currency",
        "icon": "fa-hand-holding-usd", "color": "#de5c52",
        "title": "Receivables (This Month)", "group": "Financials",
    },

    "kpi_expenses_total": {
        "query": """
            SELECT COALESCE(SUM(e.amount), 0) AS v
            FROM expenses e
            WHERE e.society_id=%s AND e.status='confirmed'
              AND COALESCE(e.role,'other') NOT IN ('assets','deposits')
        """,
        "params": 1, "format": "currency",
        "icon": "fa-receipt", "color": "#c0392b",
        "title": "Expenses (All-Time)", "group": "Financials",
    },

    # ══════════════════════════════════════════════════════════════════════
    # CASHBOOK / BALANCE — derived from transactions (the ledger)
    # For KPI purposes: Cr transactions = income, Dr transactions = outflow
    # ══════════════════════════════════════════════════════════════════════

    "kpi_bank_balance": {
        # Current Balance = money in the society's bank accounts (children of 'Bank Accounts', 1310).
        # Per bank account: this FY's brought-forward + Dr (money in) - Cr (money out), by each leg's entry_side.
        # The old query summed every transaction by its ACCOUNT's nature, ignoring entry_side, and counted Dr-nature
        # BF as negative - so every bank receipt (a Dr leg on a Dr-nature account) was subtracted and the card
        # went negative. Cash-in-Hand has its own card (kpi_cash_in_hand) and is not part of this figure.
        "query": """
            WITH bank AS (
                -- every account under the 'Bank Accounts' header (tab BkAc), plus the primary and any fund-mapped bank
                SELECT a.id, a.society_id FROM accounts a
                WHERE a.society_id=%s AND a.is_active
                  AND (a.parent_account_id IN (SELECT h.id FROM accounts h WHERE h.society_id=a.society_id AND h.tab_name='BkAc')
                       OR a.id IN (SELECT s.primary_bank_account_id FROM societies s WHERE s.id=a.society_id)
                       OR a.id IN (SELECT m.bank_acc_id FROM fund_bank_account_map m WHERE m.society_id=a.society_id))
            ),
            bf AS (
                SELECT COALESCE(SUM(CASE WHEN f.drcr_bf='Dr' THEN f.bf_amount ELSE -f.bf_amount END),0) AS amt
                FROM bank b JOIN brought_forward f ON f.acc_id=b.id AND f.society_id=b.society_id
                WHERE f.financial_year=fn_current_financial_year()
            ),
            mv AS (
                SELECT COALESCE(SUM(CASE WHEN t.entry_side='Dr' THEN t.amount ELSE -t.amount END),0) AS amt
                FROM bank b JOIN transactions t ON t.acc_id=b.id AND t.society_id=b.society_id
                WHERE t.status='paid'
                  AND t.trx_date >= MAKE_DATE(fn_current_financial_year()::INT, 4, 1)
                  AND t.trx_date <= CURRENT_DATE      -- same cut-off as Cash in Hand (fn_cih_balance_asof)
            )
            SELECT (bf.amt + mv.amt) AS v FROM bf, mv
        """,
        "params": 1, "format": "currency",
        "icon": "fa-coins", "color": "#2c3e50",
        "title": "Current Balance", "group": "Financials",
    },

    "kpi_cash_in_hand": {
        "query": """
            SELECT fn_cih_balance_asof(%s, CURRENT_DATE) AS v
        """,
        "params": 1, "format": "currency",
        "icon": "fa-money-bill-wave", "color": "#27ae60",
        "title": "Cash in Hand", "group": "Financials",
    },

    # ══════════════════════════════════════════════════════════════════════
    # ENTITY COUNTS
    # ══════════════════════════════════════════════════════════════════════

    "kpi_apartments_total": {
        "query": "SELECT COUNT(*) AS v FROM apartments WHERE society_id=%s AND apartments.active=TRUE",
        "params": 1, "format": "number",
        "icon": "fa-home", "color": "#1859b8",
        "title": "Apartments", "group": "Enrolled Members",
    },

    "kpi_vendors_total": {
        "query": "SELECT COUNT(*) AS v FROM vendors WHERE society_id=%s AND vendors.active=TRUE",
        "params": 1, "format": "number",
        "icon": "fa-truck", "color": "#b98a07",
        "title": "Vendors", "group": "Enrolled Members",
    },

    "kpi_vendors_passes": {
        "query": """
            -- Counts the rows of the list this card opens (active vendors holding a valid pass).
            SELECT COUNT(*) AS v FROM fn_vendors_list(%s, NULL, TRUE)
        """,
        "params": 1, "format": "number",
        "icon": "fa-id-card", "color": "#b98a07",
        "title": "Vendors w/ Pass", "group": "Passes",
    },

    "kpi_security_total": {
        "query": "SELECT COUNT(*) AS v FROM security_staff WHERE society_id=%s AND security_staff.active=TRUE",
        "params": 1, "format": "number",
        "icon": "fa-user-shield", "color": "#b63b3b",
        "title": "Security Staff", "group": "Enrolled Members",
    },

    "kpi_accountant_total": {
        "query": "SELECT COUNT(*) AS v FROM users WHERE society_id=%s AND role='accountant' AND COALESCE(active, TRUE)=TRUE",
        "params": 1, "format": "number",
        "icon": "fa-calculator", "color": "#7c3aed",
        "title": "Accountant", "group": "Enrolled Members",
    },

    "kpi_supervisor_total": {
        "query": "SELECT COUNT(*) AS v FROM users WHERE society_id=%s AND role='supervisor' AND COALESCE(active, TRUE)=TRUE",
        "params": 1, "format": "number",
        "icon": "fa-user-tie", "color": "#ea580c",
        "title": "Supervisors", "group": "Enrolled Members",
    },

    "kpi_staff_total": {
        "query": "SELECT COUNT(*) AS v FROM users WHERE society_id=%s AND role='staff' AND COALESCE(active, TRUE)=TRUE",
        "params": 1, "format": "number",
        "icon": "fa-users", "color": "#64748b",
        "title": "Staff", "group": "Enrolled Members",
    },

    "kpi_auditor_total": {
        "query": "SELECT COUNT(*) AS v FROM users WHERE society_id=%s AND role='auditor' AND COALESCE(active, TRUE)=TRUE",
        "params": 1, "format": "number",
        "icon": "fa-search", "color": "#dc2626",
        "title": "Auditors", "group": "Enrolled Members",
    },

    "kpi_committee_bearers": {
        "query": "SELECT COUNT(DISTINCT co.id) AS v FROM committee_offices co WHERE co.society_id=%s AND co.status='active'",
        "params": 1, "format": "number",
        "icon": "fa-users-cog", "color": "#0f766e",
        "title": "Committee Bearers", "group": "Enrolled Members",
    },



    "kpi_security_on_duty": {
        "query": """
            -- Guards, not gate rows: a guard with two open check-ins is one person on duty, as in the list.
            SELECT COUNT(*) AS v FROM security_staff s
            WHERE s.society_id=%s AND EXISTS (
                SELECT 1 FROM gate_access ga
                WHERE ga.entity_id=s.id AND ga.role='SEC' AND ga.time_out IS NULL)
        """,
        "params": 1, "format": "number",
        "icon": "fa-shield-alt", "color": "#691b1b",
        "title": "On Duty Now", "group": "Users",
    },

    "kpi_security_off_duty": {
        "query": """
            -- Active guards with no open check-in, as in the list this card opens.
            SELECT COUNT(*) AS v FROM security_staff s
            WHERE s.society_id=%s AND s.active=TRUE AND NOT EXISTS (
                SELECT 1 FROM gate_access ga
                WHERE ga.entity_id=s.id AND ga.role='SEC' AND ga.time_out IS NULL)
        """,
        "params": 1, "format": "number",
        "icon": "fa-user-clock", "color": "#8a8f98",
        "title": "Off Duty", "group": "Users",
    },

    "kpi_security_shifts_pending": {
        "query": """
            SELECT COUNT(*) AS v FROM payables
            WHERE society_id=%s AND role='security' AND status='pending'
        """,
        "params": 1, "format": "number",
        "icon": "fa-clock", "color": "#e59620",
        "title": "Shifts Unpaid", "group": "Users",
    },

    # ══════════════════════════════════════════════════════════════════════
    # EVENTS & CONCERNS
    # ══════════════════════════════════════════════════════════════════════

    "kpi_events_total": {
        "query": """
            SELECT COUNT(*) AS v FROM events
            WHERE society_id=%s AND event_date>=(NOW() AT TIME ZONE 'Asia/Kolkata')::date AND cancelled_at IS NULL
        """,
        "params": 1, "format": "number",
        "icon": "fa-calendar-check", "color": "#8e44ad",
        "title": "Upcoming Events", "group": "Events",
    },

    # Owner portal: how many event tickets this owner has bought for upcoming
    # events. Apartment-scoped override below; admin falls back here (all
    # tickets society-wide).
    "kpi_events_tickets": {
        "query": """
            SELECT COUNT(*)::INT AS v FROM event_ticket_items eti
            JOIN event_tickets et ON et.id = eti.event_ticket_id
            JOIN events e ON e.id = et.event_id
            WHERE et.society_id=%s AND e.event_date>=(NOW() AT TIME ZONE 'Asia/Kolkata')::date
            AND eti.status <> 'cancelled' AND et.status <> 'cancelled'
            AND NOT EXISTS (SELECT 1 FROM receipts r WHERE r.id = et.receipt_id AND r.status = 'cancelled')
        """,
        "params": 1, "format": "number",
        "icon": "fa-ticket-alt", "color": "#2563eb",
        "title": "Tickets Bought", "group": "Events",
    },

    "kpi_concerns_open": {
        "query": """
            SELECT COUNT(*) AS v FROM concerns
            WHERE society_id=%s AND status='open'
        """,
        "params": 1, "format": "number",
        "icon": "fa-hand-point-up", "color": "#de5c52",
        "title": "Open Concerns", "group": "Concerns",
    },

    # Admin/Owner: every concern not yet closed (open OR assigned OR
    # resolved-but-not-closed). Owner sees only concerns THEY raised — see
    # the "apartment" override in card_catalogue_callbacks.py.
    "kpi_concerns_not_closed": {
        "query": """
            SELECT COUNT(*) AS v FROM concerns
            WHERE society_id=%s AND status != 'closed'
        """,
        "params": 1, "format": "number",
        "icon": "fa-hand-point-up", "color": "#de5c52",
        "title": "Not Closed Concerns", "group": "Concerns",
    },

    # Every concern regardless of status. Society-wide for admin / supervisor / staff; the Owner portal override in
    # card_catalogue_callbacks.py counts only the concerns that owner raised.
    "kpi_concerns_total": {
        "query": """
            SELECT COUNT(*) AS v FROM concerns
            WHERE society_id=%s
        """,
        "params": 1, "format": "number",
        "icon": "fa-list", "color": "#3f7cd6",
        "title": "Total Concerns", "group": "Concerns",
    },

    # Vendor-only: count of concerns_assigns rows currently assigned to
    # THIS vendor and not yet resolved/closed. Society-wide default query
    # below is a harmless fallback (0 for non-vendor entity_ids); the real
    # count is supplied via the vendor override in card_catalogue_callbacks.py.
    "kpi_concerns_assigned": {
        "query": """
            SELECT COUNT(*) AS v FROM concerns_assigns
            WHERE society_id=%s AND role='VND' AND status='assigned'
        """,
        "params": 1, "format": "number",
        "icon": "fa-tools", "color": "#e59620",
        "title": "Assigned To Me", "group": "Concerns",
    },

    # Supervisor: the triage queue — open concerns nobody has taken on yet (loaders.TRIAGE_WHERE). Society-wide
    # by design; the drill-down only opens for a caller holding concern.triage (_apply_portal_filters).
    "kpi_concerns_triage": {
        "query": """
            SELECT COUNT(*) AS v FROM concerns c
            WHERE c.society_id=%s AND c.status='open'
              AND NOT EXISTS (SELECT 1 FROM concerns_assigns ca WHERE ca.concern_id=c.id
                              AND ca.status IN ('assigned','accepted','resolved'))
        """,
        "params": 1, "format": "number",
        "icon": "fa-inbox", "color": "#f59e0b",
        "title": "Needs Triage", "group": "Concerns",
    },

    # Vendor/Security: count of concerns_assigns rows this caller has been
    # INVITED to (not yet bid/declined). Real per-vendor/security count is
    # supplied via the role overrides in card_catalogue_callbacks.py.
    "kpi_concerns_invited": {
        "query": """
            SELECT COUNT(*) AS v FROM concerns_assigns
            WHERE society_id=%s AND role='VND' AND status='invited'
        """,
        "params": 1, "format": "number",
        "icon": "fa-envelope-open-text", "color": "#8e44ad",
        "title": "Invited", "group": "Concerns",
    },

    # Vendor/Security: count of concerns_assigns rows this caller has
    # marked resolved. Real per-vendor/security count is supplied via the
    # role overrides in card_catalogue_callbacks.py.
    "kpi_concerns_resolved": {
        "query": """
            SELECT COUNT(*) AS v FROM concerns_assigns
            WHERE society_id=%s AND role='VND' AND status='resolved'
        """,
        "params": 1, "format": "number",
        "icon": "fa-check-circle", "color": "#27ae60",
        "title": "Resolved", "group": "Concerns",
    },

    # ════════════════════════════════════════════════════════════════
    # POLLING
    # ════════════════════════════════════════════════════════════════

    "kpi_polls_total": {
        "query": "SELECT COUNT(*) AS v FROM polls WHERE society_id=%s",
        "params": 1, "format": "number",
        "icon": "fa-poll", "color": "#1859b8",
        "title": "Total Polls", "group": "Polls",
    },

    "kpi_polls_active": {
        "query": "SELECT COUNT(*) AS v FROM polls WHERE society_id=%s AND status='active' "
                 "AND (ends_at IS NULL OR ends_at > (NOW() AT TIME ZONE 'Asia/Kolkata'))",
        "params": 1, "format": "number",
        "icon": "fa-circle-check", "color": "#2ecc71",
        "title": "Active Polls", "group": "Polls",
    },


    # ══════════════════════════════════════════════════════════════════════
    # GATE LOGS
    # ══════════════════════════════════════════════════════════════════════

    "kpi_gate_logs": {
        "query": """
            SELECT COUNT(*) AS v FROM gate_access
            WHERE society_id=%s AND time_in>=CURRENT_DATE
        """,
        "params": 1, "format": "number",
        "icon": "fa-receipt", "color": "#1abc9c",
        "title": "Gate Logs Today", "group": "Society Dashboard",
    },

    # ══════════════════════════════════════════════════════════════════════
    # ASSETS
    # ══════════════════════════════════════════════════════════════════════

    "kpi_assets_count": {
        "query": """
            SELECT COUNT(*) AS v FROM assets
            WHERE society_id=%s AND disposed=FALSE
        """,
        "params": 1, "format": "number",
        "icon": "fa-boxes", "color": "#6c5ce7",
        "title": "Active Assets", "group": "Assets",
    },

    "kpi_assets_value": {
        "query": """
            SELECT COALESCE(SUM(purchase_value), 0) AS v
            FROM assets WHERE society_id=%s AND disposed=FALSE
        """,
        "params": 1, "format": "currency",
        "icon": "fa-coins", "color": "#6c5ce7",
        "title": "Assets at Cost", "group": "Assets",
    },

    "kpi_assets_disposed": {
        "query": """
            SELECT COUNT(*) AS v FROM assets
            WHERE society_id=%s AND disposed=TRUE
        """,
        "params": 1, "format": "number",
        "icon": "fa-sign-out-alt", "color": "#64748b",
        "title": "Disposed Assets", "group": "Assets",
    },

    # ══════════════════════════════════════════════════════════════════════
    # SETTINGS / CHARGES
    # ══════════════════════════════════════════════════════════════════════

    "kpi_societies_calc_start_date": {
        "query": "SELECT calc_start_date AS v FROM societies WHERE id=%s",
        "params": 1, "format": "date",
        "icon": "fa-clock", "color": "#34ee45",
        "title": "Calc Start Date", "group": "Settings",
    },

    "kpi_plan_validity": {
        "query": "SELECT plan_validity AS v FROM societies WHERE id=%s",
        "params": 1, "format": "date",
        "icon": "fa-calendar-times", "color": "#e67e22",
        "title": "Plan Expires", "group": "Settings",
    },

    "kpi_accounts_count": {
        "query": "SELECT COUNT(*) AS v FROM accounts WHERE society_id=%s",
        "params": 1, "format": "number",
        "icon": "fa-book-open", "color": "#6c5ce7",
        "title": "Accounts", "group": "Settings",
    },

    "kpi_ledger_open": {
        "query": "SELECT COUNT(*) AS v FROM accounts WHERE society_id=%s",
        "params": 1, "format": "number",
        "icon": "fa-columns", "color": "#1d74d8",
        "title": "Open Ledger", "group": "Financials",
    },

    # Nav tile for the Cashbook list (fn_cashbook_paired_v3). Unlike
    # kpi_ledger_open — which must land on list_accounts first because
    # fn_account_ledger_fy is a single-account report and needs an
    # account_id it doesn't have at KPI-click time — the cashbook loader
    # is society-wide with no required account_id, so this tile can jump
    # straight to list_cashbook (see DRILLDOWN_MAP in registry.py).
    "kpi_cashbook_open": {
        "query": "SELECT COUNT(*) AS v FROM transactions WHERE society_id=%s AND status='paid'",
        "params": 1, "format": "number",
        "icon": "fa-book", "color": "#17976e",
        "title": "Open Cashbook", "group": "Financials",
    },

    # Nav tile for the FY Closing Report (fn_fy_closing_report). Shared
    # across Admin/Owner/Vendor/Security — see the "financials" context
    # arrays below and the special-case dispatch in drilldown_callbacks.py
    # (kpi_fy_closing_report bypasses DRILLDOWN_MAP, same pattern as
    # kpi_time_qr, since its target isn't a schema-driven entity list).
    "kpi_fy_closing_report": {
        "query": "SELECT 'View' AS v",
        "params": 0, "format": "text",
        "icon": "fa-file-invoice-dollar", "color": "#17976e",
        "title": "FY Closing Report", "group": "Financials",
    },

    # Nav tile for the 6 Statements Financial Report (Dep, InExp, CapAc, Bal).
    "kpi_financial_statements": {
        "query": "SELECT 'View' AS v",
        "params": 0, "format": "text",
        "icon": "fa-file-invoice-dollar", "color": "#2c3e50",
        "title": "6 Statements", "group": "Financials",
    },
    "kpi_4_statements": {
        "query": "SELECT 'View' AS v",
        "params": 0, "format": "text",
        "icon": "fa-file-invoice-dollar", "color": "#2c3e50",
        "title": "6 Statements", "group": "Financials",
    },

    # Nav tile for Fund Management (Admin only) — Capital/Reserve/Sinking/Repair/Corpus
    "kpi_fund_management": {
        "query": "SELECT 'View' AS v",
        "params": 0, "format": "text",
        "icon": "fa-coins", "color": "#15304f",
        "title": "Fund Management", "group": "Financials",
    },

    # Nav tile for the UP Apartment Act / Model Bye-Laws compliance card (Admin only).
    # Bypasses DRILLDOWN_MAP like kpi_fund_management (see drilldown_callbacks.py).
    "kpi_up_compliance": {
        "query": "SELECT 'View' AS v",
        "params": 0, "format": "text",
        "icon": "fa-gavel", "color": "#7a4f01",
        "title": "UP AOA Compliance", "group": "Financials",
    },

    "kpi_apt_charges_count": {
        "query": "SELECT COUNT(*) AS v FROM apt_charges_fines_basis WHERE society_id=%s AND apt_status=TRUE",
        "params": 1, "format": "number",
        "icon": "fa-file-invoice", "color": "#1859b8",
        "title": "Apt Charge Rules", "group": "Settings",
    },

    "kpi_ven_charges_count": {
        "query": "SELECT COUNT(*) AS v FROM ven_charges_fines_basis WHERE society_id=%s AND ven_status=TRUE",
        "params": 1, "format": "number",
        "icon": "fa-file-invoice", "color": "#b98a07",
        "title": "Vendor Charge Rules", "group": "Settings",
    },

    # Nav tile for the Compliance Settings page. Click routes through
    # DRILLDOWN_MAP to list_compliance_settings -> profile_compliance_setting,
    # which renders the "Rules & Regulations" external links banner.
    "kpi_compliance_settings": {
        "query": "SELECT 'View' AS v",
        "params": 0, "format": "text",
        "icon": "fa-scale-balanced", "color": "#2563eb",
        "title": "Compliance Settings", "group": "Settings",
    },

    "kpi_patrol_locations": {
        "query": "SELECT COUNT(*) AS v FROM patrol_locations WHERE society_id=%s AND patrol_locations.active=TRUE",
        "params": 1, "format": "number",
        "icon": "fa-map-location-dot", "color": "#17976e",
        "title": "Patrol Locations", "group": "Settings",
    },

    "kpi_tds_rates": {
        "query": "SELECT COUNT(*) AS v FROM tds_section_rates WHERE society_id=%s",
        "params": 1, "format": "number",
        "icon": "fa-percent", "color": "#8e44ad",
        "title": "TDS Rates", "group": "Settings",
    },

    # Nav tile for the Re-issue QR tool (Settings tab, admin-only). Custom
    # card, not schema-driven — same "View" + bypass-DRILLDOWN_MAP pattern
    # as kpi_fy_closing_report/kpi_my_ledger (see the special-case dispatch
    # in drilldown_callbacks.py and renderers.render_qr_reissue_card).
    # Replaces the old in-modal "Revoke & Reissue" button that used to live
    # inside the Gate Pass QR viewer (qr-modal) — moved here so revoking a
    # printed pass is a deliberate Settings-tab action requiring the
    # society's own SIGNING_SECRET, not a button next to every QR view.
    "kpi_qr_reissue": {
        "query": "SELECT 'View' AS v",
        "params": 0, "format": "text",
        "icon": "fa-rotate", "color": "#de5c52",
        "title": "Re-issue QR", "group": "Settings",
    },

    # ══════════════════════════════════════════════════════════════════════
    # MASTER ADMIN
    # ══════════════════════════════════════════════════════════════════════

    "kpi_societies_total":    {"query": "SELECT COUNT(*) AS v FROM societies",                  "params": 0, "format": "number",   "icon": "fa-building",            "color": "#c96a19", "title": "Total Societies",  "group": "Society Overview"},
    "kpi_societies_1_50":     {"query": "SELECT COUNT(*) AS v FROM (SELECT s.id FROM societies s JOIN apartments a ON a.society_id=s.id AND a.active=TRUE GROUP BY s.id HAVING COUNT(a.id) BETWEEN 1 AND 50) sub", "params": 0, "format": "number", "icon": "fa-star", "color": "#17976e", "title": "Small Communities (1-50) • ₹19,950/mo", "group": "Society Overview"},
    "kpi_societies_51_100":   {"query": "SELECT COUNT(*) AS v FROM (SELECT s.id FROM societies s JOIN apartments a ON a.society_id=s.id AND a.active=TRUE GROUP BY s.id HAVING COUNT(a.id) BETWEEN 51 AND 100) sub", "params": 0, "format": "number", "icon": "fa-star", "color": "#17976e", "title": "Mid-sized Societies (51-100) • ₹34,900/mo", "group": "Society Overview"},
    "kpi_societies_101_150":  {"query": "SELECT COUNT(*) AS v FROM (SELECT s.id FROM societies s JOIN apartments a ON a.society_id=s.id AND a.active=TRUE GROUP BY s.id HAVING COUNT(a.id) BETWEEN 101 AND 150) sub", "params": 0, "format": "number", "icon": "fa-star", "color": "#17976e", "title": "Growing Societies (101-150) • ₹44,850/mo", "group": "Society Overview"},
    "kpi_societies_150_plus": {"query": "SELECT COUNT(*) AS v FROM (SELECT s.id FROM societies s JOIN apartments a ON a.society_id=s.id AND a.active=TRUE GROUP BY s.id HAVING COUNT(a.id) > 150) sub", "params": 0, "format": "number", "icon": "fa-star", "color": "#17976e", "title": "Large Societies (>150) • ₹58,000/mo", "group": "Society Overview"},
    "kpi_societies_expired":  {"query": "SELECT COUNT(*) AS v FROM societies WHERE plan_validity<CURRENT_DATE", "params": 0, "format": "number", "icon": "fa-exclamation-triangle", "color": "#de5c52", "title": "Expired Plans", "group": "Society Overview"},
    "kpi_societies_expiring_soon": {
        "query": """
            SELECT COUNT(*) AS v FROM societies
            WHERE plan_validity >= CURRENT_DATE
              AND plan_validity <= CURRENT_DATE + INTERVAL '30 days'
        """,
        "params": 0, "format": "number",
        "icon": "fa-hourglass-half", "color": "#e2a03f",
        "title": "Expiring Soon", "group": "Society Overview",
    },
    # kpi_master_apartments_total REMOVED (2026-09, per plan) — not part of
    # the Master "Societies" tab's 7 KPIs, and wasn't referenced by any
    # DEFAULT_LAYOUTS anywhere else either; it was orphaned dead weight left
    # over from the "Master module overhaul". See registry.py and
    # customize_kpi_callbacks.py for the matching removals.

    # ══════════════════════════════════════════════════════════════════════
    # OWNER / APARTMENT PORTAL
    # ══════════════════════════════════════════════════════════════════════

    "kpi_my_pending_dues": {
        "query": """
            -- Includes 'unverified' (reported, not yet confirmed): the owner still owes it until it is verified.
            SELECT COALESCE(SUM(amount - paid_amount), 0) AS v
            FROM receivables
            WHERE society_id=%s AND entity_id=%s AND role='apartment'
              AND status IN ('pending','partial','unverified')
        """,
        "params": 2, "format": "currency",    # second %s = apartment_id
        "icon": "fa-rupee-sign", "color": "#de5c52",
        "title": "My Pending Dues", "group": "Financials",
    },

    "kpi_time_qr": {
        # Live clock display; click intercepted in drilldown_callbacks.py
        # (same early-return pattern as "show_qr") to open the 1-min ATD
        # QR modal instead of routing through DRILLDOWN_MAP.
        "query": "SELECT (NOW() AT TIME ZONE 'Asia/Kolkata')::TIME(0) AS v",
        "params": 0, "format": "time",
        "icon": "fa-qrcode", "color": "#1859b8",
        "title": "Attendance QR", "group": "Settings",
    },

    "kpi_owner_member_since": {
        # Fallback (society-wide) query — the real per-apartment value is
        # supplied via the "apartment" scoped override in
        # card_catalogue_callbacks.py (WHERE id=%s using apt_id), since a
        # generic society_id filter can't identify a single apartment.
        "query": "SELECT MIN(created_at)::DATE AS v FROM apartments WHERE society_id=%s",
        "params": 1, "format": "date",
        "icon": "fa-calendar-check", "color": "#1859b8",
        "title": "Member Since", "group": "Settings",
    },

    "kpi_my_overdue_dues": {
        "query": """
            -- A bill the society holds under an open dispute is not in default (task 1.5): the owner is shown the same
            -- figure the admin's Overdue list and fn_apartment_overdue_outstanding (gate pass / NOC) use for them.
            SELECT COALESCE(SUM(r.amount - r.paid_amount), 0) AS v
            FROM receivables r
            WHERE r.society_id=%s AND r.entity_id=%s AND r.role='apartment'
              AND r.status IN ('pending','partial') AND r.due_date<CURRENT_DATE
              AND NOT fn_receivable_disputed_asof(r.id, CURRENT_DATE)
        """,
        "params": 2, "format": "currency",
        "icon": "fa-exclamation-circle", "color": "#de5c52",
        "title": "My Overdue Dues", "group": "Financials",
    },

    "kpi_my_receipts": {
        "query": """
            SELECT COALESCE(SUM(amount), 0) AS v FROM receipts
            WHERE society_id=%s AND entity_id=%s AND role='apartment' AND status='confirmed'
        """,
        "params": 2, "format": "currency",
        "icon": "fa-receipt", "color": "#17976e",
        "title": "My Payments", "group": "Financials",
    },

    "kpi_maintenance_charges": {
        "query": "SELECT COUNT(*) AS v FROM apt_charges_fines_basis WHERE society_id=%s AND apt_status=TRUE",
        "params": 1, "format": "number",
        "icon": "fa-file-invoice", "color": "#e59620",
        "title": "Maintenance Rules", "group": "Financials",
    },

    "kpi_apartment_members": {
        "query": """
            SELECT COUNT(*) AS v
            FROM users
            WHERE society_id=%s AND linked_id=%s AND role='apartment'
        """,
        "params": 2, "format": "number",
        "icon": "fa-users", "color": "#18794e",
        "title": "Apartment Members", "group": "Members",
    },

    # Nav tile for the "My Transactions" passbook (loaders.get_member_ledger).
    # Custom card, not schema-driven — same "View" + bypass-DRILLDOWN_MAP
    # pattern as kpi_fy_closing_report / kpi_time_qr (see the special-case
    # dispatch in drilldown_callbacks.py). Owner-only for now; the loader
    # and renderer are role-agnostic (entity_id + role), so a vendor/
    # security "My Transactions" card can reuse both directly later.
    "kpi_my_ledger": {
        "query": "SELECT 'View' AS v",
        "params": 0, "format": "text",
        "icon": "fa-receipt", "color": "#18794e",
        "title": "My Transactions", "group": "Financials",
    },

    # ══════════════════════════════════════════════════════════════════════
    # SECURITY PORTAL
    # ══════════════════════════════════════════════════════════════════════

    "kpi_security_shift_count": {
        "query": """
            SELECT COUNT(*) AS v FROM gate_access
            WHERE society_id=%s AND role='SEC' AND time_out IS NULL
        """,
        "params": 1, "format": "number",
        "icon": "fa-hand-point-up", "color": "#de5c52",
        "title": "Shifts Active", "group": "Pass Evaluation",
    },

    "kpi_receipts_in_hand_total": {
        "query": """
            SELECT COALESCE(SUM(t.amount), 0) AS v
            FROM transactions t JOIN accounts a ON a.id=t.acc_id AND a.society_id=t.society_id
            WHERE t.society_id=%s AND t.status='paid' AND a.drcr_account='Cr'
        """,
        "params": 1, "format": "currency",
        "icon": "fa-money-bill-wave", "color": "#27ae60",
        "title": "Receipts-in-hand", "group": "Pass Evaluation",
    },

    "kpi_security_date": {
        "query": "SELECT joining_date AS v FROM security_staff WHERE society_id=%s AND security_staff.active=TRUE LIMIT 1",
        "params": 1, "format": "date",
        "icon": "fa-calendar-alt", "color": "#de5c52",
        "title": "Joined", "group": "Settings",
    },

    "kpi_security_salary_per_shift": {
        "query": "SELECT salary_per_shift AS v FROM security_staff WHERE society_id=%s AND security_staff.active=TRUE LIMIT 1",
        "params": 1, "format": "currency",
        "icon": "fa-rupee-sign", "color": "#b63b3b",
        "title": "Salary per Shift", "group": "Settings",
    },

    # ══════════════════════════════════════════════════════════════════════
    # VENDOR PORTAL
    # ══════════════════════════════════════════════════════════════════════

    "kpi_vendors_date": {
        "query": "SELECT created_at::DATE AS v FROM vendors WHERE society_id=%s AND vendors.active=TRUE LIMIT 1",
        "params": 1, "format": "date",
        "icon": "fa-calendar-alt", "color": "#de5c52",
        "title": "Registered", "group": "Settings",
    },

    "kpi_my_pass_expiry": {
        "query": """
            SELECT MAX(valid_until) AS v FROM vendor_passes vp
            JOIN users u ON u.id=vp.user_id
            WHERE u.society_id=%s AND vp.status='active'
        """,
        "params": 1, "format": "date",
        "icon": "fa-id-card", "color": "#b98a07",
        "title": "Pass Expiry", "group": "Passes",
    },
 
    "kpi_sec_charges_count": {
        "query": "SELECT COUNT(*) AS v FROM payables WHERE society_id=%s AND role='security' AND status='pending'",
        "params": 1, "format": "number",
        "icon": "fa-file-invoice", "color": "#b63b3b",
        "title": "Security Pending Pays", "group": "Settings",
    },
 
    "kpi_attendance_count": {
        "query": """
            -- All employees, employed directly or through an agency (same roles as the attendance list).
            SELECT COUNT(*) AS v FROM gate_access
            WHERE society_id=%s AND role IN ('SEC','ACC','SPV','STF')
              AND time_in < DATE_TRUNC('month', CURRENT_DATE) + INTERVAL '1 month'
              AND time_out >= DATE_TRUNC('month', CURRENT_DATE)
              AND time_out < DATE_TRUNC('month', CURRENT_DATE) + INTERVAL '1 month'
        """,
        "params": 1, "format": "number",
        "icon": "fa-clock", "color": "#b63b3b",
        "title": "Shifts (Month)", "group": "Society Dashboard",
    },

    "kpi_security_roster_count": {
        "query": """
            SELECT COUNT(*) AS v FROM security_roster
            WHERE society_id=%s AND roster_date >= CURRENT_DATE
        """,
        "params": 1, "format": "number",
        "icon": "fa-calendar-check", "color": "#1859b8",
        "title": "Shifts Rostered (Upcoming)", "group": "Users",
    },
 
    "kpi_maintenance_due": {
        "query": """
            -- Includes 'unverified' so it reconciles with Total Receivables for the apartment role.
            SELECT COALESCE(SUM(amount - paid_amount), 0) AS v
            FROM receivables
            WHERE society_id=%s AND role='apartment'
              AND status IN ('pending','partial','unverified')
        """,
        "params": 1, "format": "currency",
        "icon": "fa-home", "color": "#de5c52",
        "title": "Maintenance Due", "group": "Financials",
    },
 
    "kpi_late_fees_due": {
        "query": """
            SELECT COALESCE(SUM(interest_amount), 0) AS v
            FROM receivables
            WHERE society_id=%s AND role='apartment'
              AND status IN ('pending','partial')
              AND interest_amount > 0
        """,
        "params": 1, "format": "currency",
        "icon": "fa-exclamation-circle", "color": "#de5c52",
        "title": "Late Fees Due", "group": "Financials",
    },
 
    "kpi_vendors_payables_due": {
        "query": """
            SELECT COALESCE(SUM(amount), 0) AS v
            FROM payables
            WHERE society_id=%s AND role='vendor' AND status='pending'
        """,
        "params": 1, "format": "currency",
        "icon": "fa-truck", "color": "#b98a07",
        "title": "Vendor Payables", "group": "Financials",
    },
 
    "kpi_amc_due": {
        "query": """
            SELECT COALESCE(SUM(amount), 0) AS v
            FROM expenses
            WHERE society_id=%s AND status='confirmed'
              AND acc_id IN (
                  SELECT id FROM accounts
                  WHERE society_id=%s AND name ILIKE '%%AMC%%'
              )
        """,
        "params": 2, "format": "currency",
        "icon": "fa-tools", "color": "#6c5ce7",
        "title": "AMC Expenses", "group": "Financials",
    },
 
    "kpi_apartments_fines": {
        "query": """
            SELECT COALESCE(SUM(interest_amount), 0) AS v
            FROM receivables
            WHERE society_id=%s AND role='apartment'
              AND status IN ('pending','partial')
              AND interest_amount > 0
        """,
        "params": 1, "format": "currency",
        "icon": "fa-gavel", "color": "#de5c52",
        "title": "Interest Accrued", "group": "Financials",
    },
 
    "kpi_apartments_other_charges": {
        "query": """
            SELECT COUNT(*) AS v
            FROM apt_charges_fines_basis
            WHERE society_id=%s AND apt_status=TRUE
        """,
        "params": 1, "format": "number",
        "icon": "fa-list-alt", "color": "#e59620",
        "title": "Apt Other Charges", "group": "Financials",
    },
 
    "kpi_vendors_fines": {
        "query": """
            SELECT COALESCE(SUM(amount), 0) AS v
            FROM receipts
            WHERE society_id=%s AND role='vendor'
              AND status='confirmed'
              AND receipt_date >= DATE_TRUNC('month', CURRENT_DATE)
        """,
        "params": 1, "format": "currency",
        "icon": "fa-id-badge", "color": "#b98a07",
        "title": "Vendor Pass Income", "group": "Financials",
    },
 
    "kpi_vendors_other_charges": {
        "query": """
            SELECT COUNT(*) AS v
            FROM ven_charges_fines_basis
            WHERE society_id=%s AND ven_status=TRUE
        """,
        "params": 1, "format": "number",
        "icon": "fa-list-alt", "color": "#b98a07",
        "title": "Vendor Other Charges", "group": "Financials",
    },

    "kpi_security_other_charges": {
        "query": """
            SELECT COUNT(*) AS v
            FROM payables
            WHERE society_id=%s AND role='security'
        """,
        "params": 1, "format": "number",
        "icon": "fa-list-alt", "color": "#b63b3b",
        "title": "Security Pay Records", "group": "Financials",
    },
    "kpi_security_paid_for_month": {
        "query": """
            SELECT COALESCE(SUM(amount), 0) AS v
            FROM payables
            WHERE society_id=%s AND role='security' AND status='verified'
              AND shift_date >= DATE_TRUNC('month', CURRENT_DATE)
        """,
        "params": 1, "format": "currency",
        "icon": "fa-check-circle", "color": "#17976e",
        "title": "Salary Paid (Month)", "group": "Financials",
    },
  
    "kpi_security_receipts": {
        "query": """
            SELECT COUNT(*) AS v
            FROM receipts
            WHERE society_id=%s AND status='confirmed'
        """,
        "params": 1, "format": "number",
        "icon": "fa-receipt", "color": "#17976e",
        "title": "My Receipts", "group": "Receipts",
    },
  
    "kpi_security_shift": {
        "query": """
            SELECT COUNT(*) AS v FROM gate_access
            WHERE society_id=%s AND role='SEC' AND time_out IS NOT NULL
        """,
        "params": 1, "format": "number",
        "icon": "fa-check-circle", "color": "#17976e",
        "title": "Completed Shifts", "group": "Pass Evaluation",
    },

    "kpi_presumed_visitor": {
        "query": """
            SELECT COUNT(*) AS v FROM visitors
            WHERE society_id=%s AND visit_date=CURRENT_DATE AND status='pending'
        """,
        "params": 1, "format": "number",
        "icon": "fa-user-clock", "color": "#e59620",
        "title": "Presumed Visitors", "group": "Channels",
    },

    "kpi_channels_pending_bus": {
        "query": """
            SELECT COUNT(*) AS v FROM alert_channels ac
            WHERE ac.society_id=%s AND ac.channel_type='school_bus' AND EXISTS (
                SELECT 1 FROM alert_events pe WHERE pe.channel_id=ac.id AND pe.state IN ('pending','calling')
                  AND (pe.expires_at IS NULL OR pe.expires_at > NOW()))
        """,
        "params": 1, "format": "number",
        "icon": "fa-bus", "color": "#e59620",
        "title": "Pending Bus Alerts", "group": "Channels",
    },

    "kpi_channels_pending_taxi": {
        "query": """
            SELECT COUNT(*) AS v FROM alert_channels ac
            WHERE ac.society_id=%s AND ac.channel_type='taxi' AND EXISTS (
                SELECT 1 FROM alert_events pe WHERE pe.channel_id=ac.id AND pe.state IN ('pending','calling')
                  AND (pe.expires_at IS NULL OR pe.expires_at > NOW()))
        """,
        "params": 1, "format": "number",
        "icon": "fa-taxi", "color": "#e59620",
        "title": "Pending Taxi Alerts", "group": "Channels",
    },
 
    "kpi_apartments_date": {
        "query": "SELECT MIN(created_at)::DATE AS v FROM apartments WHERE society_id=%s AND apartments.active=TRUE",
        "params": 1, "format": "date",
        "icon": "fa-calendar-alt", "color": "#18794e",
        "title": "First Apt Added", "group": "Settings",
    },
 
    "kpi_receipts_total": {  # noqa: F601
        "query": """
            SELECT COALESCE(SUM(amount), 0) AS v
            FROM receipts WHERE society_id=%s AND status='confirmed'
              AND COALESCE(role,'other') NOT IN ('assets','deposits')
        """,
        "params": 1, "format": "currency",
        "icon": "fa-receipt", "color": "#17976e",
        "title": "Receipts (All)", "group": "Financials",
    },
}

# ════════════════════════════════════════════════════════════════════════════
# DEFAULT LAYOUTS  — which KPIs appear on each portal's default dashboard
# ════════════════════════════════════════════════════════════════════════════

def _register_kpi_cards() -> dict:
    """One count card per read-only register, generated from curated.REGISTERS (single source of truth)."""
    from app.dash_apps.drilldown.curated import (
        REGISTERS,
        register_kpi_id,
        register_kpi_sql,
    )
    return {
        register_kpi_id(plural): {
            "query": register_kpi_sql(plural), "params": 1, "format": "number",
            "icon": d["icon"], "color": d["color"], "title": d["kpi_title"], "group": "Registers",
        }
        for plural, d in REGISTERS.items()
    }


KPI_CARDS.update(_register_kpi_cards())


DEFAULT_LAYOUTS = {
    "master": {
        "dashboard": [
            "kpi_societies_total",
            "kpi_societies_1_50",
            "kpi_societies_51_100",
            "kpi_societies_101_150",
            "kpi_societies_150_plus",
            "kpi_societies_expiring_soon",
        ],
        "master-settings": [
        ],
    },
    "admin": {
        "dashboard": [
            "kpi_todo_tasks",
            "kpi_apartments_dues",
            "kpi_security_on_duty",
            "kpi_attendance_count",
            "kpi_events_total",
            "kpi_concerns_not_closed",
            "kpi_concerns_assigned",
            "kpi_gate_logs",
            "kpi_assets_count",
            "kpi_receipts_pending",
            "kpi_nocs_total",
            "kpi_receivables_overdue",
        ],
        "enrolled": [
            "kpi_apartments_total",
            "kpi_vendors_total",
            "kpi_security_total",
            "kpi_accountant_total",
            "kpi_supervisor_total",
            "kpi_staff_total",
            "kpi_auditor_total",
            "kpi_committee_bearers",
        ],
        # Read-only statutory / governance registers (drilldown/curated.py REGISTERS).
        "registers": [
            "kpi_tenants_count",
            "kpi_owner_loans_count",
            "kpi_apartment_transfers_count",
            "kpi_owner_admissions_count",
            "kpi_borrowing_approvals_count",
            "kpi_compliance_flags_count",
            "kpi_aoa_statutory_filings_count",
            "kpi_service_cutoff_proceedings_count",
        ],
        "financials": [
            "kpi_receipts_month",
            "kpi_receipts_total",
            "kpi_expenses_month",
            "kpi_expenses_total",
            "kpi_security_salaries_due",
            "kpi_cash_in_hand",
            "kpi_bank_balance",
            "kpi_cashbook_open",
            "kpi_ledger_open",
            "kpi_fy_closing_report",
            "kpi_financial_statements",
            "kpi_fund_management",
            "kpi_up_compliance",
        ],
        "events": ["kpi_events_total", "kpi_events_tickets"],
        # Per the Concerns workflow spec: Admin/Concerns tab shows
        # "not closed" + "total" (society-wide).
        "concerns": ["kpi_concerns_not_closed", "kpi_concerns_total"],
        "polls": ["kpi_polls_total", "kpi_polls_active"],
        "assets": ["kpi_assets_count", "kpi_assets_value", "kpi_assets_disposed"],
        "receipts": [
            "kpi_receipts_total",
            "kpi_receivables_total",
            "kpi_maintenance_due",
            "kpi_late_fees_due",
        ],
        "expenses": [
            "kpi_expenses_total",
            "kpi_payables_total",
            "kpi_security_salaries_due",
            "kpi_amc_due",
        ],
        "settings": [
            "kpi_societies_calc_start_date",
            "kpi_plan_validity",
            "kpi_accounts_count",
            "kpi_apt_charges_count",
            "kpi_ven_charges_count",
            "kpi_compliance_settings",
            "kpi_time_qr",
            "kpi_patrol_locations",
            "kpi_tds_rates",
            "kpi_qr_reissue",
        ],
        "channels": [
            "kpi_channels_total",
            "kpi_channels_active",
            "kpi_channels_pending",
        ],
        "patrol_compliance": [
            "kpi_patrol_scans_today",
            "kpi_patrol_tasks_completed",
            "kpi_patrol_tasks_missed",
            "kpi_patrol_tasks_pending",
            "kpi_patrol_locations",
        ],
    },
    "owner": {
        "dashboard": [
            "kpi_todo_tasks",
            "kpi_my_pending_dues",
            "kpi_my_overdue_dues",
            "kpi_advance_credits",
            "kpi_gate_logs",
            "kpi_concerns_not_closed",
            "kpi_events_total",
            "kpi_channels_total",
        ],
        "channels": [
            "kpi_channels_total",
            "kpi_channels_active",
            "kpi_channels_pending",
        ],
        "financials": [
            "kpi_my_pending_dues",
            "kpi_my_overdue_dues",
            "kpi_maintenance_charges",
            "kpi_my_ledger",
        ],
        "receivables": [
            "kpi_my_pending_dues",
            "kpi_my_overdue_dues",
        ],
        "owner_receipts": [
            "kpi_my_receipts",
        ],
        "concerns": [
            "kpi_concerns_not_closed",
            "kpi_concerns_total"],
        "events": [
            "kpi_events_total",
            "kpi_events_tickets"],
        "polls": [
            "kpi_polls_total",
            "kpi_polls_active"],
        "members": [
            "kpi_apartment_members",
        ],
        "settings": ["kpi_owner_member_since"],
    },
    "vendor": {
        "dashboard": [
            "kpi_my_pass_expiry",
            "kpi_gate_logs",
            "kpi_concerns_invited",
            "kpi_concerns_assigned",
            "kpi_events_total",
        ],
        "financials": [
            "kpi_receipts_total",
            "kpi_ven_charges_count",
        ],
        "passes": [
            "kpi_my_pass_expiry",
            "kpi_vendors_passes",
        ],
        "vendor_receipts": ["kpi_receipts_total"],
       
        "concerns": [
            "kpi_concerns_invited",
            "kpi_concerns_assigned",
            "kpi_concerns_resolved"],
        "charges": [
            "kpi_ven_charges_count",
            "kpi_vendors_other_charges"],
        "events": [
            "kpi_events_total",
            "kpi_events_tickets"],
        "settings": ["kpi_vendors_date"],
    },
    # ── Accountant (maker): prepares receipts/expenses, reads dues, cash and the year-end reports ───────────
    "accountant": {
        "dashboard": ["kpi_todo_tasks", "kpi_receipts_month", "kpi_expenses_month", "kpi_receivables_total",
                      "kpi_receivables_overdue", "kpi_payables_total", "kpi_cash_in_hand", "kpi_bank_balance",
                      "kpi_receipts_pending"],
        "receipts": ["kpi_receipts_total", "kpi_receipts_month", "kpi_receipts_pending", "kpi_advance_credits"],
        "expenses": ["kpi_expenses_total", "kpi_expenses_month", "kpi_payables_this_month", "kpi_amc_due",
                     "kpi_security_salaries_due"],
        "dues": ["kpi_receivables_total", "kpi_receivables_overdue", "kpi_receivables_this_month",
                 "kpi_payables_total", "kpi_maintenance_due", "kpi_late_fees_due"],
        "cashbook": ["kpi_cash_in_hand", "kpi_bank_balance", "kpi_cashbook_open", "kpi_ledger_open"],
        "financials": ["kpi_fy_closing_report", "kpi_financial_statements"],
    },
    # ── Supervisor: gate / security staff and day-to-day operations (no finance cards) ──────────────────────
    "supervisor": {
        "dashboard": ["kpi_todo_tasks", "kpi_security_on_duty", "kpi_security_off_duty", "kpi_gate_logs",
                      "kpi_attendance_count", "kpi_concerns_triage", "kpi_concerns_assigned", "kpi_concerns_not_closed", "kpi_events_total",
                      "kpi_channels_pending"],
        "gate": ["kpi_security_on_duty", "kpi_security_off_duty", "kpi_gate_logs", "kpi_security_roster_count",
                 "kpi_attendance_count", "kpi_patrol_locations"],
        "users": ["kpi_security_total", "kpi_vendors_total", "kpi_apartments_total"],
        "concerns": ["kpi_concerns_triage", "kpi_concerns_assigned", "kpi_concerns_resolved",
                     "kpi_concerns_open", "kpi_concerns_not_closed", "kpi_concerns_total"],
        "events": ["kpi_events_total", "kpi_events_tickets"],
        "channels": ["kpi_channels_total", "kpi_channels_active", "kpi_channels_pending", "kpi_presumed_visitor"],
        "patrol_compliance": [
            "kpi_patrol_scans_today",
            "kpi_patrol_tasks_completed",
            "kpi_patrol_tasks_missed",
            "kpi_patrol_tasks_pending",
            "kpi_patrol_locations",
        ],
    },
    # ── Staff: read-only operations view ────────────────────────────────────────────────────────────────────
    "staff": {
        "dashboard": ["kpi_concerns_assigned", "kpi_concerns_not_closed", "kpi_events_total", "kpi_channels_active"],
        "concerns": ["kpi_concerns_assigned", "kpi_concerns_resolved",
                     "kpi_concerns_open", "kpi_concerns_not_closed", "kpi_concerns_total"],
        "events": ["kpi_events_total", "kpi_events_tickets"],
    },
    # ── Auditor: read-only books. "dashboard" is the Verify page (no cards); the rest are view-only drill-downs ─
    "auditor": {
        "books": ["kpi_cash_in_hand", "kpi_bank_balance", "kpi_cashbook_open", "kpi_ledger_open"],
        "receipts": ["kpi_receipts_total", "kpi_receipts_month", "kpi_receivables_total", "kpi_receivables_overdue"],
        "expenses": ["kpi_expenses_total", "kpi_expenses_month", "kpi_payables_total", "kpi_security_salaries_due"],
        "financials": ["kpi_fy_closing_report", "kpi_financial_statements"],
    },

    "security": {
        # NOTE: "dashboard" is what the sidebar's "Users" link renders
        # (shell_callbacks.py maps /security-users -> tab "dashboard").
        # Kept as a dedicated on-duty/off-duty roster set per request.
        "dashboard": [
            "kpi_todo_tasks",
            "kpi_security_total",
            "kpi_security_on_duty",
            "kpi_security_off_duty",
        ],
        "payables": [
            "kpi_security_salaries_due",
        ],
        # "financials" removed (2026-08): its only card was
        # kpi_fy_closing_report, which was pulled from the Security
        # portal entirely (society-wide Balance Sheet / Capital Account /
        # Income & Expenditure detail isn't appropriate for gate staff).
        # With no cards left, the tab itself was removed too — see
        # app_shell.py, shell_callbacks.py, portal_pages.py, and
        # renderers.py's _PORTAL_PERMS for the matching removals.
        "security_receipts": ["kpi_security_receipts"],
        "security_events": ["kpi_events_total", "kpi_events_tickets"],
        "security_concerns": [
            "kpi_concerns_assigned",
            "kpi_concerns_resolved"],
        "security_channels": [
            "kpi_channels_total",
            "kpi_channels_pending",
            "kpi_channels_pending_bus",
            "kpi_channels_pending_taxi",
            "kpi_presumed_visitor",
        ],
        "pass_evaluation": [
            "kpi_ptl_to_scan",
            "kpi_events_total",
            "kpi_concerns_assigned",
        ],
        # NEW — security portal had no "settings" tab before this. Needs a
        # matching route added in shell_callbacks.py (see admin's /admin-settings
        # -> tab "settings" mapping for the pattern) before this will render.
        "settings": ["kpi_time_qr"],
        # NEW — My Patrol Log tab for security guards
        "patrol_log": [
            "kpi_patrol_scans_today",
            "kpi_patrol_tasks_completed",
            "kpi_patrol_tasks_missed",
            "kpi_patrol_tasks_pending",
        ],
    },
}

# ════════════════════════════════════════════════════════════════════════════
# CARD CATALOGUE  (master dict — referenced by KPI audit and customize tabs)
# ════════════════════════════════════════════════════════════════════════════
CARD_CATALOGUE = {**KPI_CARDS}


# ════════════════════════════════════════════════════════════════════════════
# KPI CARD RENDERER  — matches the shell in portal_pages._kpi()
# ════════════════════════════════════════════════════════════════════════════

def make_kpi_card(card_id: str, value) -> html.Div:
    cfg     = KPI_CARDS.get(card_id, {})
    color   = cfg.get("color", "#3498db")
    icon    = cfg.get("icon", "fa-chart-bar")
    title   = cfg.get("title", card_id)
    subtitle = cfg.get("group", "")
    return html.Div(
        [
            html.Div("⠿", className="dnd-handle", style={
                "position": "absolute", "top": "5px", "left": "7px",
                "fontSize": "12px", "color": "#ccc", "cursor": "grab",
                "userSelect": "none",
            }),
            html.Div([
                html.I(className=f"fas {icon}", style={"color": color, "fontSize": "15px", "marginRight": "8px"}),
                html.Div(
                    value,
                    id={"type": "kpi-value", "card_id": card_id},
                    className="kpi-num",
                    style={"fontWeight": "800",
                           "color": "#15304f", "lineHeight": "1"},
                ),
            ], style={"display": "flex", "alignItems": "center", "justifyContent": "center", "marginBottom": "4px"}),
            html.Div(title, className="kpi-title", style={
                "fontWeight": "600",
                "color": "#000000", "marginTop": "3px",
                "textTransform": "uppercase", "letterSpacing": "0.3px",
            }),
            html.Div(subtitle, className="kpi-sub", style={"color": "#334155", "marginTop": "2px"}),
        ],
        id={"type": "kpi-card", "card_id": card_id},
        n_clicks=0,
        **{"data-card-id": card_id, "data-card-type": "kpi"},
        className="dnd-card",
        style={
            "position": "relative",
            "background": (
                f"linear-gradient(135deg, {color}20 0%, {color}00 20%), "
                "linear-gradient(180deg,rgba(255,255,255,0.94),rgba(248,251,255,0.9))"
            ),
            "borderRadius": "9px",
            "padding": "12px 9px 9px", "borderLeft": f"5px solid {color}",
            "boxShadow": "0 2px 8px rgba(0,0,0,0.07)",
            "cursor": "pointer", "userSelect": "none",
            "transition": "transform 0.1s, box-shadow 0.1s",
            "display": "flex",
            "flexDirection": "column", "justifyContent": "center",
            "backdropFilter": "blur(10px)", "overflow": "hidden",
        },
    )
