# app/dash_apps/drilldown/registry.py
"""
Card Registry & Drill-Down Navigation Map
==========================================
CARD ID CONVENTION:
  kpi_<entity>_<metric>       e.g. kpi_apartments_total
  list_<entity>               e.g. list_apartments       (PLURAL)
  profile_<entity>            e.g. profile_apartment     (SINGULAR)
  form_<entity>_<action>      e.g. form_receipt_new      (SINGULAR)

NAMING STANDARDS:
  - List/loader keys use PLURAL   (apartments, gate_logs)
  - Profile/form/save keys use SINGULAR (apartment, gate_log)
  - PK_MAP and ENTITY_MAP are the single source of truth
"""

# ══════════════════════════════════════════════════════════════════════════════
# PRIMARY KEY MAP  — plural entity name → PK column in DB row
# ══════════════════════════════════════════════════════════════════════════════
PK_MAP: dict = {
    "apartments": "id",
    "vendors": "id",
    "security": "id",
    "events": "id",
    "concerns": "id",
    "gate_logs": "id",
    "receipts": "id",
    "expenses": "id",
    "cashbook": "id",
    "societies": "id",
    "master_societies": "id",
    "accounts": "id",
    "apt_charges": "id",
    "ven_charges": "id",
    "attendance": "id",
    "receivables": "id",
    "payables": "id",
    "assets": "id",
    "active_assets": "id",
    "security_roster": "id",
    "ledger": "row_date",
    "channels": "id",
    "polls": "id",
    "visitors": "id",
    "event_ticket_items": "id",
    "patrol_locations": "id",
    "patrol_scans": "id",
    "patrol_tasks": "id",
    "compliance_settings": "id",
    "apartment_users": "id",
    "tds_rates": "id",
    "tds_section_rates": "id",
    "nocs": "id",
    "accountants": "id",
    "supervisors": "id",
    "staff": "id",
    "auditors": "id",
    "committee_bearers": "id",
    "tenants": "id",
    "owner_loans": "id",
    "apartment_transfers": "id",
    "owner_admissions": "id",
    "borrowing_approvals": "id",
    "compliance_flags": "id",
    "aoa_statutory_filings": "id",
    "service_cutoff_proceedings": "id",
    "todo_tasks": "task_key",
}



# ══════════════════════════════════════════════════════════════════════════════
# ENTITY MAP  — plural → singular
# ══════════════════════════════════════════════════════════════════════════════
ENTITY_MAP: dict = {
    "apartments": "apartment",
    "vendors": "vendor",
    "security": "security",
    "events": "event",
    "concerns": "concern",
    "gate_logs": "gate_log",
    "receipts": "receipt",
    "expenses": "expense",
    "cashbook": "transaction",
    "societies": "society",
    "master_societies": "master_society",
    "accounts": "account",
    "apt_charges": "apt_charge",
    "ven_charges": "ven_charge",
    "attendance": "attendance_entry",
    "receivables": "receivable",
    "payables": "payable",
    "assets": "asset",
    "active_assets": "asset",
    "security_roster": "security_roster",
    "ledger": "ledger",
    "channels": "channel",
    "polls": "poll",
    "visitors": "visitor",
    "event_ticket_items": "event_ticket_item",
    "event_tickets": "event_ticket",
    "patrol_locations": "patrol_location",
    "patrol_scans": "patrol_scan",
    "patrol_tasks": "patrol_task",
    "compliance_settings": "compliance_setting",
    "apartment_users": "apartment_user",
    "tds_rates": "tds_rate",
    "tds_section_rates": "tds_rate",
    "asset_disposes": "asset_dispose",
    "vendor_passes": "vendor_pass",
    "verify_receivable_amts": "verify_receivable_amt",
    "nocs": "noc",
    "accountants": "accountant",
    "supervisors": "supervisor",
    "staff": "staff",
    "auditors": "auditor",
    "committee_bearers": "committee_bearer",
    "tenants": "tenant",
    "owner_loans": "owner_loan",
    "apartment_transfers": "apartment_transfer",
    "owner_admissions": "owner_admission",
    "borrowing_approvals": "borrowing_approval",
    "compliance_flags": "compliance_flag",
    "aoa_statutory_filings": "aoa_statutory_filing",
    "service_cutoff_proceedings": "service_cutoff_proceeding",
    "todo_tasks": "todo_task",
}

ENTITY_MAP_REV: dict = {v: k for k, v in ENTITY_MAP.items()}

# Override: both "assets" and "active_assets" map to singular "asset" in
# ENTITY_MAP, so the reverse comprehension above keeps only "active_assets"
# (last wins). "assets" is the canonical plural entity key used by
# PROFILE_ACTIONS, _HIDDEN_ON_FORM, _NEW_FORM_DEFAULTS, etc., so to_plural()
# must return "assets" for singular "asset".
ENTITY_MAP_REV["asset"] = "assets"


# ══════════════════════════════════════════════════════════════════════════════
# ROLE FILTERS
# ══════════════════════════════════════════════════════════════════════════════
ROLE_FILTERS: dict = {
    "master": [],
    "admin": ["society_id"],
    "apartment": ["society_id", "apartment_id"],
    "vendor": ["society_id", "vendor_id"],
    "security": ["society_id", "security_id"],
}


# ══════════════════════════════════════════════════════════════════════════════
# DRILL-DOWN NAVIGATION MAP
# ══════════════════════════════════════════════════════════════════════════════
DRILLDOWN_MAP: dict = {
    # ── KPI → LIST ────────────────────────────────────────────────────────────
    "kpi_channels_total": {"target": "list_channels", "label": "All Channels"},
    "kpi_channels_active": {"target": "list_channels", "label": "Active Channels", "filter": {"active": True}},
    "kpi_channels_pending": {"target": "list_channels", "label": "Pending Channel Alerts", "filter": {"state": "pending"}},
    "kpi_channels_pending_bus": {
        "target": "list_channels",
        "label": "Pending Bus Alerts",
        "filter": {"channel_type": "school_bus", "state": "pending"},
    },
    "kpi_channels_pending_taxi": {
        "target": "list_channels",
        "label": "Pending Taxi Alerts",
        "filter": {"channel_type": "taxi", "state": "pending"},
    },
    "kpi_polls_total": {"target": "list_polls", "label": "All Polls"},
    "kpi_polls_active": {"target": "list_polls", "label": "Active Polls", "filter": {"status": "active"}},
    "kpi_tds_rates": {"target": "list_tds_rates", "label": "TDS Rates"},
    "kpi_apartments_total": {
        "target": "list_apartments",
        "label": "All Apartments"
    },
    "kpi_apartments_dues": {
        "target": "list_apartments",
        "label": "Apartments With Dues",
        "filter": {"pending_dues": {"gt":0.0}},
    },
    "kpi_apartments_no_dues": {
        "target": "list_apartments",
        "label": "Apartments No Dues",
        "filter": {"pending_dues": {"eq":0.0}},
    },
    "kpi_apartment_members": {
        "target": "list_apartment_users",
        "label": "Apartment Members",
    },
    "kpi_nocs_total": {
        "target": "list_nocs",
        "label": "Issued NOCs",
    },
    "kpi_vendors_total": {"target": "list_vendors", "label": "All Vendors"},
    "kpi_vendors_passes": {
        "target": "list_vendors",
        "label": "Vendors With Passes",
        "filter": {"active_passes": {"gt": 0}},
    },
    "kpi_my_pass_expiry": {
        "target": "list_vendors",
        "label": "My Pass & Vendor Details",
    },
    "kpi_security_total": {"target": "list_security", "label": "Security Staff"},
    "kpi_security_on_duty": {
        "target": "list_security",
        "label": "Security On Duty",
        "filter": {"gate_pass": True},
    },
    "kpi_security_off_duty": {
        "target": "list_security",
        "label": "Security Off Duty",
        "filter": {"gate_pass": False, "active": True},
    },
    "kpi_events_total": {"target": "list_events", "label": "Upcoming Events"},
    "kpi_events_tickets": {
        "target": "list_event_ticket_items",
        "label": "My Event Tickets",
    },
    "kpi_concerns_open": {
        "target": "list_concerns", "label": "Open Concerns",
        "filter": {"status": "open"},
    },
    "kpi_concerns_not_closed": {
        "target": "list_concerns", "label": "Not Closed Concerns",
        "filter": {},   # {} => builder's default "status != 'closed'" branch
    },
    "kpi_concerns_total": {
        "target": "list_concerns", "label": "Total Concerns",
        # society_wide is dropped for own-scope portals by _apply_portal_filters.
        "filter": {"status": "all", "society_wide": True},
    },
    # Supervisor's triage queue: open concerns nobody has taken on, oldest first (needs concern.triage).
    "kpi_concerns_triage": {
        "target": "list_concerns", "label": "Needs Triage",
        "filter": {"triage": True},
    },
    "kpi_concerns_assigned": {
        "target": "list_concerns", "label": "Assigned To Me",
        "filter": {"assigned_status": "assigned"},
    },
    "kpi_concerns_invited": {
        "target": "list_concerns", "label": "Invited",
        "filter": {"assigned_status": "invited"},
    },
    "kpi_concerns_resolved": {
        "target": "list_concerns", "label": "Resolved",
        "filter": {"assigned_status": "resolved"},
    },
    "kpi_patrol_locations": {
        "target": "list_patrol_locations", "label": "Active Patrol Locations",
    },
    "kpi_patrol_scans_today": {
        "target": "list_patrol_scans", "label": "Patrol Scans Today",
        "filter": {"today": True},
    },
    "kpi_patrol_tasks_completed": {
        "target": "list_patrol_tasks", "label": "Patrol Tasks Completed",
        "filter": {"status": "COMPLETED", "today": True},
    },
    "kpi_patrol_tasks_missed": {
        "target": "list_patrol_tasks", "label": "Patrol Tasks Missed",
        "filter": {"status": "MISSED", "today": True},
    },
    "kpi_patrol_tasks_pending": {
        "target": "list_patrol_tasks", "label": "Patrol Tasks Pending",
        "filter": {"status": "PENDING", "today": True},
    },
    "kpi_gate_logs": {"target": "list_gate_logs", "label": "Gate Logs Today"},
    "kpi_presumed_visitor": {
        "target": "list_visitors",
        "label": "Presumed Visitors",
        "filter": {"status": "pending"},
    },
    "kpi_receipts_month": {
        "target": "list_receipts",
        "label": "Receipts This Month",
        "filter": {}, #  static filter here, dynamic filter in callback
    },
    "kpi_receipts_total": {
        "target": "list_receipts",
        "label": "All Receipts",
    },
    "kpi_expenses_month": {
        "target": "list_expenses",
        "label": "Expenses This Month",
        "filter":{}, #  static filter here, dynamic filter in callback
    },
    "kpi_expenses_total": {
        "target": "list_expenses",
        "label": "All Expenses",
    },
    "kpi_bank_balance": {"target": "list_cashbook", "label": "Cashbook"}, # to do
    "kpi_cash_in_hand": {"target": "list_cashbook", "label": "Cash in Hand"}, # to do
    "kpi_cashbook_open": {"target": "list_cashbook", "label": "Cashbook"},
    "kpi_societies_calc_start_date": {
        "target": "list_societies",
        "label": "Calc Start Date",
    },
    "kpi_receivables_total": {
        "target": "list_receivables",
        "label": "Receivables Total",
    },
    "kpi_receivables_overdue": {
        "target": "list_receivables",
        "label": "Overdue Receivables",
        "filter": {"status": "overdue"},
    },
    "kpi_advance_credits": {
        "target": "list_receivables",
        "label": "Advance Credits",
        "filter": {"status": "credit"},
    },
    "kpi_my_pending_dues": {
        "target": "list_receivables",
        "label": "My Pending Dues",
        # 'owed' = pending + partial + unverified (fn_receivables_named). It used to be the exact status 'pending',
        # which hid part-paid bills that the card's total already included.
        "filter": {"status": "owed"},
    },
    "kpi_my_overdue_dues": {
        "target": "list_receivables",
        "label": "My Overdue Dues",
        "filter": {"status": "overdue"},
    },
    "kpi_my_receipts": {"target": "list_receipts", "label": "My Payments"},
    "kpi_receipts_pending": {
        "target": "list_receipts",
        "label": "Receipts Pending Confirmation",
        "filter": {"status": "pending", "unreconciled": True},
    },

    "kpi_payables_total": {"target": "list_payables", "label": "Payables Total"},
    # Task 1.11: each card's total is a SUM over (role, status) in card_catalogue.py; the list it opens must use the same
    # filter. With no role the payables loader returns an empty list on purpose, so these three opened an empty list.
    "kpi_vendors_payables_due": {
        "target": "list_payables",
        "label": "Vendor Payables Due",
        "filter": {"role": "vendor", "status": "pending"},
    },
    "kpi_security_salaries_due": {
        "target": "list_payables",
        "label": "Security Salaries Due",
        "filter": {"role": "security", "status": "pending"},
    },
    "kpi_security_salaries_paid": {
        "target": "list_payables",
        "label": "Security Salaries Paid",
        "filter": {"role": "security", "status": "verified"},
    },
    "kpi_amc_due": {"target": "list_expenses", "label": "AMC Due"},
    "kpi_maintenance_charges": {
        "target": "list_apt_charges",
        "label": "Maintenance Charges",
    },
    "kpi_apartments_fines": {"target": "list_receivables", "label": "Apartment Fines"},
    "kpi_apartments_other_charges": {
        "target": "list_apt_charges",
        "label": "Other Charges",
    },
    "kpi_vendors_fines": {"target": "list_receipts", "label": "Vendor Fines"},
    "kpi_vendors_other_charges": {
        "target": "list_ven_charges",
        "label": "Other Charges",
    },

    "kpi_security_other_charges": {
        "target": "list_payables",
        "label": "Other Charges",
    },
    "kpi_receipts_in_hand_total": {
        "target": "list_cashbook",
        "label": "Receipts in Hand",
    },
    "kpi_security_shift_count": {"target": "list_gate_logs", "label": "Shift Count"},
    "kpi_security_shifts_pending": {
        "target": "list_payables",
        "label": "Shifts Unpaid",
        "filter": {"role": "security", "status": "pending"},
    },
    # ── KPI → LIST ─────────────────────────────────────────────────────────
    "kpi_security_paid_for_month": {
        "target": "list_payables",
        "label": "Salary Paid (Month)",
    },
    "kpi_security_receipts": {
        "target": "list_receipts",
        "label": "My Receipts",
    },
    # MASTER PORTAL KPIs — all 7 master-dashboard society KPIs (including
    # Total) target "list_master_societies", a separate list entity from
    # "list_societies" that adds an apartment_count column via a joined
    # query (see loaders.py + _MASTER_SOCIETIES_LIST_COLUMNS in
    # schema_introspect.py). "list_societies" itself is reserved for
    # non-master portals/contexts (e.g. the Settings-tab KPIs further down
    # that operate on a single society's own record).
    "kpi_societies_total": {"target": "list_master_societies", "label": "All Societies"},
    # The plan/status filter dict below is carried for documentation/
    # Inspector purposes only; the master_societies loader does not apply
    # it (see loaders.py), so these currently all show the same unfiltered
    # list, just with the extra column. Filtering by plan/status is a
    # separate follow-up.
    "kpi_societies_1_50": {
        "target": "list_master_societies",
        "label": "Small Communities (1-50)",
        "filter": {"size": "1-50"},
    },
    "kpi_societies_51_100": {
        "target": "list_master_societies",
        "label": "Mid-sized Societies (51-100)",
        "filter": {"size": "51-100"},
    },
    "kpi_societies_101_150": {
        "target": "list_master_societies",
        "label": "Growing Societies (101-150)",
        "filter": {"size": "101-150"},
    },
    "kpi_societies_150_plus": {
        "target": "list_master_societies",
        "label": "Large Societies (>150)",
        "filter": {"size": "150+"},
    },
    "kpi_societies_expired": {
        "target": "list_master_societies",
        "label": "Expired Plans",
        "filter": {"status": "expired"},
    },
    "kpi_societies_expiring_soon": {
        "target": "list_master_societies",
        "label": "Expiring Soon",
        "filter": {"status": "expiring_soon"},
    },
    # kpi_master_apartments_total REMOVED (2026-09, per plan) — not one of
    # the Master "Societies" tab's 7 KPIs, and it wasn't referenced by any
    # DEFAULT_LAYOUTS anywhere else either; orphaned dead weight left over
    # from the "Master module overhaul". See card_catalogue.py and
    # customize_kpi_callbacks.py for the matching removals.
    # OWNER PORTAL KPIs
    "kpi_apartments_date": {"target": "list_apartments", "label": "Managed Apartments"},
    # VENDOR PORTAL KPIs
    "kpi_vendors_date": {"target": "list_vendors", "label": "Managed Vendors"},
    # SECURITY PORTAL KPIs
    "kpi_security_date": {"target": "list_security", "label": "Managed Security"},
    "kpi_security_salary_per_shift": {
        "target": "list_security",
        "label": "Security Salary",
    },
    "kpi_security_shift": {"target": "list_gate_logs", "label": "Completed Shifts"},
    "kpi_plan_validity": {"target": "list_societies", "label": "Society Plan Validity"},
    "kpi_accounts_count": {"target": "list_accounts", "label": "Chart of Accounts"},
    "kpi_ledger_open": {"target": "list_ledger_index", "label": "Ledger Index"},
    # NOTE: "kpi_assets_total" doesn't exist in KPI_CARDS — the real card id
    # is "kpi_assets_count" (titled "Active Assets" in card_catalogue.py).
    "kpi_assets_count": {"target": "list_active_assets", "label": "Active Assets"},
    "kpi_assets_value": {"target": "list_active_assets", "label": "Active Assets"},
    "kpi_assets_disposed": {"target": "list_assets", "label": "Disposed Assets", "filter": {"disposed": True}},
    "kpi_apt_charges_count": {
        "target": "list_apt_charges",
        "label": "Apartment Charges Rules",
    },
    "kpi_ven_charges_count": {
        "target": "list_ven_charges",
        "label": "Vendor Charges Rules",
    },
    "kpi_sec_charges_count": {
        "target": "list_payables",
        "label": "Security Charges Rules",
    },
    "kpi_attendance_count": {
        "target": "list_attendance",
        "label": "Attendance Records",
    },
    "kpi_security_roster_count": {
        "target": "list_security_roster",
        "label": "Security Roster",
    },
    "kpi_accountant_total": {"target": "list_accountants", "label": "Accountants"},
    "kpi_supervisor_total": {"target": "list_supervisors", "label": "Supervisors"},
    "kpi_staff_total": {"target": "list_staff", "label": "Staff"},
    "kpi_auditor_total": {"target": "list_auditors", "label": "Auditors"},
    "kpi_committee_bearers": {"target": "list_committee_bearers", "label": "Committee Bearers"},
    "kpi_tenants_count": {"target": "list_tenants", "label": "Tenants"},
    "kpi_owner_loans_count": {"target": "list_owner_loans", "label": "Owner Loans"},
    "kpi_apartment_transfers_count": {"target": "list_apartment_transfers", "label": "Flat Transfers"},
    "kpi_owner_admissions_count": {"target": "list_owner_admissions", "label": "Owner Admissions"},
    "kpi_borrowing_approvals_count": {"target": "list_borrowing_approvals", "label": "Borrowing Approvals"},
    "kpi_compliance_flags_count": {"target": "list_compliance_flags", "label": "Compliance Flags"},
    "kpi_aoa_statutory_filings_count": {"target": "list_aoa_statutory_filings", "label": "Statutory Filings"},
    "kpi_service_cutoff_proceedings_count": {"target": "list_service_cutoff_proceedings",
                                             "label": "Service Cut-offs"},
    "kpi_compliance_settings": {
        "target": "list_compliance_settings",
        "label": "Compliance Settings",
    },


    "kpi_late_fees_due": {"target": "list_receivables", "label": "Late Fees Due"},
    "kpi_maintenance_due": {"target": "list_receivables", "label": "Maintenance Due"},
    "kpi_payables_this_month": {
        "target": "list_payables",
        "label": "Payables This Month",
        "filter": {},
    },
    "kpi_receivables_this_month": {
        "target": "list_receivables",
        "label": "Receivables This Month",
        "filter": {},
    },
    # ── LIST → PROFILE ────────────────────────────────────────────────────────
    "list_apartments": {"target": "profile_apartment", "label": "Apartment Profile"},
    "list_vendors": {"target": "profile_vendor", "label": "Vendor Profile"},
    "list_security": {"target": "profile_security", "label": "Security Profile"},
    "list_events": {"target": "profile_event", "label": "Event Details"},
    "list_concerns": {"target": "profile_concern", "label": "Concern Details"},
    "list_gate_logs": {"target": "profile_gate_log", "label": "Gate Log Details"},
    "list_nocs": {"target": "profile_noc", "label": "NOC Details"},
    "list_receipts": {
        "target": "profile_receipt",
        "label": "Receipt Details",
    },
    "list_expenses": {
        "target": "profile_expense",
        "label": "Expense Details",
    },
    "list_cashbook": {"target": "profile_transaction", "label": "Transaction Details"},
    "list_societies": {"target": "profile_society", "label": "Society Profile"},
    # master_societies is a separate list entity (societies + apartment_count),
    # but rows still open the same real society profile/edit form.
    "list_master_societies": {"target": "profile_society", "label": "Society Profile"},
    "list_accounts": {"target": "profile_account", "label": "Account Details"},
    "list_ledger": {"target": "profile_account", "label": "Account Ledger"},
    "list_ledger_index": {"target": "profile_account", "label": "Account Profile"},
    "list_assets": {"target": "profile_asset", "label": "Asset Details"},
    "list_active_assets": {"target": "profile_asset", "label": "Asset Details"},
    "list_apt_charges": {
        "target": "profile_apt_charge",
        "label": "Apartment Charge Details",
    },
    "list_ven_charges": {
        "target": "profile_ven_charge",
        "label": "Vendor Charge Details",
    },
    "list_attendance": {
        "target": "profile_attendance_entry",
        "label": "Attendance Details",
    },
    "list_security_roster": {
        "target": "profile_security_roster",
        "label": "Roster Details",
    },
    "list_accountants": {"target": "profile_accountant", "label": "Accountant Profile"},
    "list_supervisors": {"target": "profile_supervisor", "label": "Supervisor Profile"},
    "list_staff": {"target": "profile_staff", "label": "Staff Profile"},
    "list_auditors": {"target": "profile_auditor", "label": "Auditor Profile"},
    "list_committee_bearers": {"target": "profile_committee_bearer", "label": "Committee Bearer Profile"},
    # Read-only registers (see curated.py): KPI -> list -> profile, no forms.
    "list_tenants": {"target": "profile_tenant", "label": "Tenant Details"},
    "list_owner_loans": {"target": "profile_owner_loan", "label": "Owner Loan Details"},
    "list_apartment_transfers": {"target": "profile_apartment_transfer", "label": "Transfer Details"},
    "list_owner_admissions": {"target": "profile_owner_admission", "label": "Admission Details"},
    "list_borrowing_approvals": {"target": "profile_borrowing_approval", "label": "Approval Details"},
    "list_compliance_flags": {"target": "profile_compliance_flag", "label": "Flag Details"},
    "list_aoa_statutory_filings": {"target": "profile_aoa_statutory_filing", "label": "Filing Details"},
    "list_service_cutoff_proceedings": {"target": "profile_service_cutoff_proceeding",
                                        "label": "Proceeding Details"},
    # To Do Tasks (curated.py): KPI -> list -> a task, whose buttons act on the thing it points at.
    "kpi_todo_tasks": {"target": "list_todo_tasks", "label": "To Do Tasks"},
    "list_todo_tasks": {"target": "profile_todo_task", "label": "Task"},
    "profile_todo_task": {"actions": {
        "todo_reject": {"target": "form_todo_reject",
                        "prefill": {"task_key": "task_key", "ref_type": "ref_type", "ref_id": "ref_id",
                                    "title": "title", "detail": "detail"}},
        "todo_check_decide": {"target": "form_check_decide",
                              "prefill": {"task_key": "task_key", "title": "title", "detail": "detail"}},
        "todo_submit_handover": {"target": "form_cash_handover_new",
                                 "prefill": {"shift_date": "ref_id", "detail": "detail", "title": "title"}},
    }},

    "list_receivables": {
        "target": "profile_receivable",
        "label": "Receivable Details"
    },
    "list_polls": {
        "target": "profile_poll",
        "label": "Poll Details"
    },
    "list_channels": {
        "target": "profile_channel",
        "label": "Channel Details",
    },
    "list_payables": {
        "target": "profile_payment",
        "label": "Payment Details",
    },
    # ── LIST → PROFILE (newly registered scan entities) ───────────────────────
    "list_visitors": {
        "target": "profile_visitor",
        "label": "Visitor Profile",
    },
    "list_event_ticket_items": {
        "target": "profile_event_ticket_item",
        "label": "Ticket Details",
    },
    "list_patrol_locations": {
        "target": "profile_patrol_location",
        "label": "Patrol Location",
    },
    "list_patrol_scans": {
        "target": "profile_patrol_scan",
        "label": "Patrol Scan",
    },
    "list_patrol_tasks": {
        "target": "profile_patrol_task",
        "label": "Patrol Task",
    },
    "list_compliance_settings": {
        "target": "profile_compliance_setting",
        "label": "Compliance Settings",
    },
    "list_apartment_users": {
        "target": "profile_apartment_user",
        "label": "Member Details",
    },
    # ── PROFILE ACTIONS → FORM ────────────────────────────────────────────────
    "profile_apartment": {
        "actions": {
            # NOTE: "Gate Pass" is NOT routed through this map. It uses
            # action_id="show_qr" (see profile_actions.py), which
            # route_drilldown() in drilldown_callbacks.py intercepts with
            # an early return before DRILLDOWN_MAP is ever consulted. A
            # "gate_pass" entry here was dead code, and its role constant
            # was also wrong (_const_a maps to admin's gate code "ADM", not
            # apartment's "APT" — see role_code_map in qr_callbacks.py).
            "new_concern": {
                "target": "form_concern_new",
                "prefill": {"apartment_id": "id"},
            },
            "edit": {"target": "form_apartment_edit", "prefill": {"*": "*"}},
        }
    },
    "profile_vendor": {
        "actions": {
            # See note above profile_apartment — same dead "gate_pass" entry removed.
            "edit": {"target": "form_vendor_edit", "prefill": {"*": "*"}},
        }
    },
    "profile_security": {
        "actions": {
            # See note above profile_apartment — same dead "gate_pass" entry removed.
            # "edit" is auto-populated by the post-processing loop below.
        }
    },
    "profile_concern": {
        "actions": {
            # "assign", "save_bid", "vendor_resolve", "close_concern" are all
            # intercepted directly in drilldown_callbacks.py before this map
            # is consulted (server-side actions / the assign-to modal /
            # the bid modal) — no target_card mapping needed here.
        }
    },
    "profile_event": {
        "actions": {
            "edit": {"target": "form_event_edit", "prefill": {"*": "*"}},
            "cancel_event": {"target": None, "prefill": {}},
        }
    },
    "profile_society": {
        "actions": {
            "edit": {"target": "form_society_edit", "prefill": {"*": "*"}},
            "compliance_settings": {
                "target": "form_compliance_setting_edit",
                "prefill": {"society_id": "id"},
            },
        }
    },
    "profile_apt_charge": {
        "actions": {
            "edit": {"target": "form_apt_charge_edit", "prefill": {"*": "*"}},
        }
    },
    "profile_ven_charge": {
        "actions": {
            "edit": {"target": "form_ven_charge_edit", "prefill": {"*": "*"}},
        }
    },
    "profile_attendance_entry": {
        "actions": {
            "edit": {"target": "form_attendance_entry_edit", "prefill": {"*": "*"}},
        }
    },
    "profile_account": {
        "actions": {
            "edit": {"target": "form_account_edit", "prefill": {"*": "*"}},
            "show_ledger": {
                "target": "list_ledger",
                "prefill": {"account_id": "id"},
            },
        }
    },
    "profile_ledger": {
        "actions": {}
    },
    # ── Profiles opened from gate QR scan (no full CRUD forms wired; read-only
    # scan context). These back the "QR scan opens the profile it represents"
    # behaviour added to validate_qr_scanned in qr_callbacks.py.
    "profile_visitor": {
        "actions": {}
    },
    "profile_noc": {
        "actions": {}
    },
    "profile_event_ticket_item": {
        "actions": {
            "verify_event_ticket": {"target": None, "prefill": {}},
        }
    },
    "profile_event_ticket": {
        "actions": {
            "verify_event_ticket": {"target": None, "prefill": {}},
        }
    },
    "profile_patrol_location": {
        "actions": {}
    },
    "profile_patrol_scan": {
        "actions": {}
    },
    "profile_patrol_task": {
        "actions": {}
    },
    "profile_accountant": {"actions": {"edit": {"target": "form_accountant_edit", "prefill": {"*": "*"}}}},
    "profile_supervisor": {"actions": {"edit": {"target": "form_supervisor_edit", "prefill": {"*": "*"}}}},
    "profile_staff": {"actions": {"edit": {"target": "form_staff_edit", "prefill": {"*": "*"}}}},
    "profile_auditor": {"actions": {"edit": {"target": "form_auditor_edit", "prefill": {"*": "*"}}}},
    "profile_committee_bearer": {
        "actions": {"edit": {"target": "form_committee_bearer_edit", "prefill": {"*": "*"}}}},
    "profile_compliance_setting": {
        "actions": {
            "edit": {"target": "form_compliance_setting_edit", "prefill": {"*": "*"}},
        }
    },
}


# ══════════════════════════════════════════════════════════════════════════════
# HELPERS
# ══════════════════════════════════════════════════════════════════════════════


def get_pk(entity_plural: str, row: dict):
    """Extract PK value from a DB row using PK_MAP."""
    pk_field = PK_MAP.get(entity_plural, "id")
    return row.get(pk_field) or row.get("id")


def to_singular(entity_plural: str) -> str:
    """Convert plural → singular via ENTITY_MAP."""
    return ENTITY_MAP.get(entity_plural, entity_plural.rstrip("s"))


def to_plural(entity_singular: str) -> str:
    """Convert singular → plural via reverse map."""
    return ENTITY_MAP_REV.get(entity_singular, entity_singular + "s")


def build_breadcrumb(nav_stack: list) -> list:
    """Build breadcrumb from navigation stack."""
    crumbs = []
    for i, item in enumerate(nav_stack):
        crumbs.append(
            {
                "label": item.get("entity_label") or item.get("label", "—"),
                "card_id": item.get("card_id"),
                "index": i,
                "active": i == len(nav_stack) - 1,
            }
        )
    return crumbs


# Entities whose profile_* block above deliberately declares "actions": {}
# to opt OUT of the generic defaults below (not "forgot to fill it in"):
#   - concern: assign/save_bid/vendor_resolve/close_concern are intercepted
#     directly in drilldown_callbacks.py before DRILLDOWN_MAP is consulted.
#   - visitor / event_ticket: read-only QR-scan profiles,
#     never user-editable.
#   - ledger: entirely synthetic profile constructed from transactions,
#     no underlying entity table to edit.
#   - concern: highly-customized profile layout in renderers.py that embeds
#     its own workflow action buttons (Assign, Bid, Resolve), skipping the
#     generic footer entirely.
_NO_AUTO_ACTIONS = {"concern", "visitor", "event_ticket", "event_ticket_item", "ledger", "channel", "noc",
                    # read-only registers (curated.py): written by their own workflows, never by a generic form
                    "tenant", "owner_loan", "apartment_transfer", "owner_admission", "borrowing_approval",
                    "compliance_flag", "aoa_statutory_filing", "service_cutoff_proceeding", "todo_task"}

# Ensure profile action mappings exist for entities.
# This programmatically adds sensible defaults (edit prefill) and
# a `show_transactions` action for financial entities when missing.
try:
    for plural, singular in ENTITY_MAP.items():
        profile_key = f"profile_{singular}"
        # ensure entry exists
        if profile_key not in DRILLDOWN_MAP:
            DRILLDOWN_MAP[profile_key] = {"actions": {}}
        # ensure actions dict exists
        actions = DRILLDOWN_MAP.get(profile_key, {}).get("actions") or {}
        # add default edit mapping if not present (unless this entity
        # explicitly opted out above via an empty "actions": {} block)
        if "edit" not in actions and singular not in _NO_AUTO_ACTIONS:
            actions["edit"] = {"target": f"form_{singular}_edit", "prefill": {"*": "*"}}
        # financial show_transactions action for financial-like entities
        if plural in (
            "receipts",
            "expenses",
            "receivables",
            "payables",
            "cashbook",
            "transactions",
        ) and "show_transactions" not in actions:
            actions["show_transactions"] = {
                "target": "list_cashbook",
                "prefill": {},
            }
        # write back
        DRILLDOWN_MAP[profile_key]["actions"] = actions
    # also ensure list-level receivables mapping exists
    if "list_receivables" not in DRILLDOWN_MAP:
        DRILLDOWN_MAP["list_receivables"] = {
            "target": "profile_receivable",
            "label": "Receivable Details",
        }
    if "list_tds_rates" not in DRILLDOWN_MAP:
        DRILLDOWN_MAP["list_tds_rates"] = {
            "target": "profile_tds_rate",
            "label": "TDS Rate Details",
        }
except Exception:  # noqa: BLE001, S110
    pass


def propagate_filters(auth_data: dict, extra: dict | None = None) -> dict:
    """Merge auth filters with extra filters."""
    filters = {
        "society_id": auth_data.get("society_id"),
        "user_id": auth_data.get("user_id"),
        "role": auth_data.get("role"),
        "apartment_id": auth_data.get("apartment_id"),
        "vendor_id": auth_data.get("vendor_id"),
        "security_id": auth_data.get("security_id"),
    }
    if extra:
        filters.update(extra)
    return {k: v for k, v in filters.items() if v is not None}


def build_prefill(profile_data: dict, prefill_map: dict) -> dict:
    """
    Map profile fields → form fields.

    Special source values:
      "_const_<value>"  →  inject literal string
      "*"               →  copy ALL profile fields first
    """
    result: dict = {}

    if prefill_map.get("*") == "*":
        result = dict(profile_data)

    for target_field, source in prefill_map.items():
        if target_field == "*":
            continue
        if isinstance(source, str) and source.startswith("_const_"):
            result[target_field] = source[7:]
        else:
            result[target_field] = profile_data.get(
                source, profile_data.get(target_field)
            )

    return result
