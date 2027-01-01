# app/dash_apps/drilldown/profile_actions.py
"""
Profile action buttons — application WORKFLOW layer.
These cannot be derived from schema introspection; they encode which
button on a profile card triggers which navigation or server-side action.

v3 changes:
  - apartments: added 'issue_noc', kept 'pay_dues' (now routes to FIFO form)
  - vendors:    added 'sell_vendor_pass'
  - receivables: added 'verify_receivable' (admin-only; enforced in renderers.py)
  - payables:    added 'verify_payment'    (admin-only)
  - assets:      added 'dispose_asset'     (admin-only)
  - Removed:     sec_charges (table dropped in v3)
"""

PROFILE_ACTIONS: dict[str, list[dict]] = {

    # ── APARTMENTS ──────────────────────────────────────────────────────────
    "apartments": [
        {
            "label": "Pay Dues",
            "action_id": "pay_dues",
            "target_card": "form_pay_dues_new",
            "icon": "fa-rupee-sign",
            "color": "success",
            "roles": ["admin"],          # only admin can apply a payment
        },
        {
            "label": "My Transactions",
            "action_id": "show_my_ledger",
            "target_card": "form_my_ledger",
            "icon": "fa-file-invoice-dollar",
            "color": "info",
        },
        {
            "label": "Gate Pass",
            "action_id": "show_qr",
            "target_card": "modal_qr",
            "icon": "fa-qrcode",
            "color": "primary",
        },
        {
            "label": "Raise Concern",
            "action_id": "new_concern",
            "target_card": "form_concern_new",
            "icon": "fa-comment-alt",
            "color": "warning",
        },
        {
            "label": "Issue NOC",
            "action_id": "issue_noc",
            "target_card": "form_noc_print",
            "icon": "fa-certificate",
            "color": "dark",
            "roles": ["admin"],          # admin only; eligibility checked server-side
        },
    ],

    # ── VENDORS ─────────────────────────────────────────────────────────────
    "vendors": [
        {
            "label": "Sell Pass", # admin sells
            "action_id": "sell_vendor_pass",
            "target_card": "form_vendor_pass_new",
            "icon": "fa-id-card",
            "color": "success",
            "roles": ["admin"],  #admin portal 
        },
        {
            "label": "Buy Pass",         # NEW — vendor buys their own pass
            "action_id": "buy_vendor_pass",
            "target_card": "form_vendor_pass_new",
            "icon": "fa-id-card",
            "color": "primary",
            "roles": ["vendor"],         # vendor portal only
        },
        {
            "label": "My Transactions",
            "action_id": "show_my_ledger",
            "target_card": "form_my_ledger",
            "icon": "fa-file-invoice-dollar",
            "color": "info",
        },
        {
            "label": "Gate Pass",
            "action_id": "show_qr",
            "target_card": "modal_qr",
            "icon": "fa-qrcode",
            "color": "primary",
        },
    ],

    # ── PATROL LOCATION ──────────────────────────────────────────────────────
    "patrol_location": [
        {
            "label": "Program NFC / Show QR",
            "action_id": "show_qr",
            "target_card": "modal_qr",
            "icon": "fa-qrcode",
            "color": "primary",
        },
    ],

    # ── SECURITY ─────────────────────────────────────────────────────────────
    "security": [
        {
            "label": "My Transactions",
            "action_id": "show_my_ledger",
            "target_card": "form_my_ledger",
            "icon": "fa-file-invoice-dollar",
            "color": "info",
        },
        {
            "label": "Gate Pass",
            "action_id": "show_qr",
            "target_card": "modal_qr",
            "icon": "fa-qrcode",
            "color": "primary",
        },
        {
            # Manual on/off-duty clock toggle. Clocking IN opens a
            # gate_access row (role='SEC', time_out NULL), which is exactly
            # what fn_evaluate_gate_pass() checks to treat the guard as on
            # duty for gate scans. Clocking OUT stamps time_out=NOW() on
            # that row. Shift/payroll counting itself (fn_security_list's
            # shift_count) is driven separately by the security_roster +
            # payables system — this toggle only controls live on/off-duty
            # status for gate scans. See loaders.toggle_security_duty().
            #
            # Admin-only: a guard could otherwise open ANY other guard's
            # profile_security card (portal perm on ("security","security")
            # is view+edit, not self-scoped) and flip their on/off-duty
            # status. Restricting this action to admin closes that gap;
            # a guard's own duty status is set via the portal's own
            # Clock In/Out control or the timed attendance QR, not here.
            "label": "Toggle Duty",
            "action_id": "toggle_duty",
            "target_card": None,          # server-side only — no navigation
            "icon": "fa-toggle-on",
            "color": "warning",
            "roles": ["admin"],
        },
    ],


    # ── CONCERNS ─────────────────────────────────────────────────────────────
    "concerns": [
        {
        "label": "Invite",
        "action_id": "invite",
        "target_card": "modal_invite",  # opens the invite-to modal — no navigation;
                                         # this value is never looked up for routing
                                         # (action=="invite" is intercepted directly
                                         # in drilldown_callbacks.py's route_drilldown,
                                         # same as "show_qr"->"modal_qr" below), it's
                                         # just descriptive id metadata instead of ""
        "icon": "fa-envelope",
        "color": "info",
        "roles": ["admin", "apartment"],   # Admin portal + Owner portal
        },
        {
            "label": "Assign",
            "action_id": "assign",
            "target_card": "form_concern_edit",
            "icon": "fa-user-check",
            "color": "warning",
            # Admin portal + Owner portal. The Supervisor assigns too, but only to Staff and Security
            # (assign_to_callbacks.ROLES_ASSIGNABLE_BY enforces that on the server).
            "roles": ["admin", "apartment", "supervisor"],
        },
        {
            "label": "Bid",
            "action_id": "save_bid",
            "target_card": None,          # opens the bid-entry modal — no navigation
            "icon": "fa-hand-holding-usd",
            "color": "primary",
            # Vendor portal only, per the Concerns workflow spec
            # (workflow_vendor_kpi_list_profile). Shown across the whole
            # candidate window — the caller's own row is 'invited' OR
            # 'bid_submitted' (renderers.py) — so a vendor can revise a
            # figure before anyone is assigned.
            "roles": ["vendor"],
        },
        {
            "label": "Decline",
            "action_id": "decline_concern",
            "target_card": None,          # server-side only — no navigation
            "icon": "fa-times",
            "color": "secondary",
            # Vendor portal only, per spec — companion to "Bid". Only
            # shown while the caller's own concerns_assigns row is
            # 'invited' (same gate as "Bid" before a bid exists); sets
            # status='declined', notifies admin, and drops the caller from
            # the Assign modal's candidate pool for this concern until
            # re-invited. Security are never invited and so never decline.
            "roles": ["vendor"],
        },
        {
            "label": "Resolved",
            "action_id": "vendor_resolve",
            "target_card": None,          # server-side only — no navigation
            "icon": "fa-check",
            "color": "success",
            # Vendor portal: shown while the caller's own row is 'assigned'
            # (renderers.py). Security portal uses this same action id and
            # must ALSO hold their own 'assigned' SEC row — plus an admin
            # row on the same concern having reached 'accepted' (see
            # renderers.py / loaders.is_any_admin_accepted). Checking the
            # admin row alone used to offer the button to guards who had
            # never been assigned, or had already resolved.
            # Supervisor and Staff portals: same button for their OWN assigned row (SPV / STF, entity_id =
            # users.id). No admin 'accepted' step is required for them, unlike Security.
            "roles": ["vendor", "security", "supervisor", "staff"],
        },
        {
            "label": "Accept",
            "action_id": "accept_concern",
            "target_card": None,          # server-side only — no navigation
            "icon": "fa-thumbs-up",
            "color": "success",
            # Admin portal only, per workflow_admin_kpi_list_profile.
            # Shown while the caller's own ADM row is 'assigned'
            # (renderers.py); moves it to 'accepted'.
            "roles": ["admin"],
        },
        {
            "label": "Decline",
            "action_id": "decline_concern_admin",
            "target_card": None,          # server-side only — no navigation
            "icon": "fa-times",
            "color": "secondary",
            # Admin portal only, per workflow_admin_kpi_list_profile — an
            # assigned admin declining the assignment (distinct from the
            # vendor's pre-bid "decline_concern" above). Shown while the
            # caller's own ADM row is 'assigned' (renderers.py).
            "roles": ["admin"],
        },
        {
            "label": "Resolved",
            "action_id": "admin_resolve",
            "target_card": None,          # server-side only — no navigation
            "icon": "fa-check",
            "color": "success",
            # Admin portal only, per workflow_admin_kpi_list_profile.
            # Shown while the caller's own ADM row is 'accepted'
            # (renderers.py); moves it to 'resolved'.
            "roles": ["admin"],
        },
        {
            "label": "Resolve for team",
            "action_id": "resolve_on_behalf",
            "target_card": None,          # opens the remark/photo modal
            "icon": "fa-clipboard-check",
            "color": "success",
            # Supervisor / Admin: resolve on behalf of everyone still 'assigned'
            # (shown only while a non-admin assignee is at 'assigned', renderers.py).
            "roles": ["supervisor", "admin"],
        },
        {
            "label": "Close",
            "action_id": "close_concern",
            "target_card": None,          # server-side only — no navigation
            "icon": "fa-lock",
            "color": "dark",
            # Shown only where it can actually do something (renderers.py):
            # at least one assignment row exists and nobody is still at
            # 'assigned'/'accepted'. loaders.close_concern() enforces the
            # same precondition server-side — it used to render at every
            # stage and report "Concern closed" even on a concern with no
            # assignees, where the write matched nothing.
            "roles": ["admin", "apartment"],   # Admin portal + Owner portal (a supervisor cannot close)
        },
    ],

    # ── RECEIVABLES  (read-only tab — Verify is the only action) ────────────
    "receivables": [
        {
            "label": "Verify",
            "action_id": "verify_receivable",
            "target_card": "form_verify_receivable",
            "icon": "fa-check-double",
            "color": "success",
            "roles": ["admin"],          # admin-only; enforced in renderers.py
        },
        {
            "label": "Invoice",
            "action_id": "print_invoice",
            "target_card": "form_invoice_print",
            "icon": "fa-file-invoice",
            "color": "secondary",
            "condition": {"field": "role", "equals": "apartment"},
            # no "roles": an owner prints their own flat's bill (guarded in drilldown_callbacks), staff print any.
        },
        {
            "label": "Demand Letter",
            "action_id": "print_demand",
            "target_card": "form_demand_print",
            "icon": "fa-file-contract",
            "color": "secondary",
            "condition": {"field": "role", "equals": "apartment"},
            "roles": ["admin", "accountant"],
        },
        {
            "label": "Pay Due",
            "action_id": "pay_due_receivable",
            "target_card": "form_pay_dues_new",
            "icon": "fa-rupee-sign",
            "color": "primary",
            "roles": ["admin"],
        },
    ],

    "payables": [
        {
            "label": "Edit Shift Fraction",
            "action_id": "edit",
            "target_card": "form_payables",
            "icon": "fa-edit",
            "color": "primary",
            "roles": ["admin"],
            "condition": {"field": "status", "equals": "pending"},   # a verified salary is locked into the ledger
        },
        {
            "label": "Verify",
            "action_id": "verify_payment",
            "target_card": None,         # server-side only — no navigation
            "icon": "fa-check-double",
            "color": "success",
            "roles": ["admin"],
        },
    ],
    # ── RECEIPTS ─────────────────────────────────────────────────────────────
    "receipts": [
        {
            "label": "Verify & Post",
            "action_id": "verify_receipt",
            "target_card": None,        # server-side only
            "icon": "fa-check-double",
            "color": "success",
            "roles": ["admin"],
        },
        {
            "label": "Print Receipt",
            "action_id": "print_receipt",
            "target_card": "form_receipt_print",
            "icon": "fa-print",
            "color": "secondary",
            # no "roles" restriction — anyone who can view a receipt at all
            # (admin always; apartment/vendor/security for their own rows,
            # per the view-only _PORTAL_PERMS entries) can print/save/email it.
        },
    ],
    # ── EXPENSES ────────────────────────────────────────────────────────────
    "expenses": [
        {
            "label": "Verify & Post",
            "action_id": "verify_expense",
            "target_card": "form_expense_print",
            "icon": "fa-check-double",
            "color": "success",
            "roles": ["admin"],
        },
        {
            "label": "Print Expense",
            "action_id": "print_expense",
            "target_card": "form_expense_print",
            "icon": "fa-print",
            "color": "secondary",
            # no "roles" restriction — anyone who can view an expense at all
            # (admin always; apartment/vendor/security for their own rows,
            # per the view-only _PORTAL_PERMS entries) can print/save/email it.
        },
    ],
    # ── ASSETS ───────────────────────────────────────────────────────────────
    "assets": [
        {
            "label": "Sell / Dispose",
            "action_id": "dispose_asset",
            "target_card": "form_asset_dispose_new",
            "icon": "fa-sign-out-alt",
            "color": "danger",
            "roles": ["admin"],
            "condition": {"field": "disposed", "equals": False},
        },
        {
            "label": "Reverse Disposal",
            "action_id": "reverse_asset_disposal",
            "target_card": "form_disposal_reverse_new",
            "icon": "fa-undo",
            "color": "warning",
            "roles": ["admin"],
            "condition": {"field": "disposed", "equals": True},
        },
    ],
    # "active_assets" maps to the same singular "asset" as "assets" (see
    # ENTITY_MAP_REGISTRY), so it needs the same profile actions — the
    # quick-action buttons on the list card (render_list_card) look up
    # PROFILE_ACTIONS by the list entity key, which is "active_assets" for
    # the KPI-driven asset list.
    "active_assets": [{"label": "Sell / Dispose", "action_id": "dispose_asset",
                       "target_card": "form_asset_dispose_new", "icon": "fa-sign-out-alt",
                       "color": "danger", "roles": ["admin"],
                       "condition": {"field": "disposed", "equals": False}}],

    # ── POLLS ──────────────────────────────────────────────────────────
    "polls": [
        {
            "label": "Declare Results",
            "action_id": "declare_results",
            "target_card": None,
            "icon": "fa-check-circle",
            "color": "success",
            "roles": ["admin"],
        },
        {
            "label": "Close Poll",
            "action_id": "close_poll",
            "target_card": None,
            "icon": "fa-lock",
            "color": "dark",
            "roles": ["admin"],
        },
    ],

    # ── APT CHARGES ──────────────────────────────────────────────────────────
    "apt_charges": [
    ],

    # ── VEN CHARGES ──────────────────────────────────────────────────────────
    "ven_charges": [
    ],

    # ── EVENTS ──────────────────────────────────────────────────────────────
    "events": [
        {
            "label": "Sell Tickets",       # admin sells to a chosen apartment
            "action_id": "sell_event_ticket",
            "target_card": "form_event_ticket_new",
            "icon": "fa-ticket-alt",
            "color": "success",
            "roles": ["admin"],
        },
        {
            "label": "Buy Tickets",        # buyer purchases their own
            "action_id": "buy_event_ticket",
            "target_card": "form_event_ticket_new",
            "icon": "fa-ticket-alt",
            "color": "primary",
            # 2026-08: opened from apartment-only to all portals — actual
            # eligibility for a given event is gated by that event's own
            # open_to column (all/resident_only/resident_and_staff), enforced
            # server-side in fn_sell_event_ticket. This role list only
            # controls whether the action button/card appears at all.
            "roles": ["apartment", "staff", "supervisor", "accountant", "auditor", "ca", "adviser", "security"],
        },
        {
            "label": "Cancel Event",
            "action_id": "cancel_event",
            "target_card": None,           # server-side; asks for a second click
            "icon": "fa-ban",
            "color": "danger",
            "roles": ["admin"],
        },
    ],

    # ── EVENT TICKETS (purchased tickets) ─────────────────────────────────────
    "event_tickets": [
        {
            "label": "Verify",
            "action_id": "verify_event_ticket",
            "target_card": None,          # server-side only — no navigation
            "icon": "fa-check-double",
            "color": "success",
            "roles": ["admin"],
            "condition": {"field": "status", "equals": "pending"},
        },
    ],
    "event_ticket_items": [
        {
            "label": "Verify",
            "action_id": "verify_event_ticket",
            "target_card": None,          # server-side only — no navigation
            "icon": "fa-check-double",
            "color": "success",
            "roles": ["admin"],
            "condition": {"field": "status", "equals": "pending"},
        },
    ],

    # ── CHANNELS ─────────────────────────────────────────────────────────────
    "channels": [
        {
            "label": "Subscribe",
            "action_id": "subscribe_channel",
            "target_card": None,          # server-side only — no navigation
            "icon": "fa-bell",
            "color": "primary",
            "roles": ["apartment"],
        },
        {
            "label": "Trigger Alert",
            "action_id": "trigger_alert",
            "target_card": None,          # server-side only — no navigation
            "icon": "fa-bullhorn",
            "color": "warning",
            "roles": ["admin", "security"],
        },
        {
            "label": "Create Channel",
            "action_id": "create_channel",
            "target_card": "form_channel_new",
            "icon": "fa-plus",
            "color": "success",
            "roles": ["admin"],
        },
        {
            "label": "View Subscribers",
            "action_id": "view_subscribers",
            "target_card": "modal_subscribers",
            "icon": "fa-users",
            "color": "info",
            "roles": ["admin", "apartment", "security"],
        },
    ],
}


# ── Per-field RBAC ───────────────────────────────────────────────────────────
# Only fields that are MORE restrictive than the rest of their entity's row
# need an entry here. Everything else inherits from the portal permission matrix.
FIELD_VISIBILITY: dict[str, dict[str, set[str]]] = {
    "channels": {
        "owner_name":   {"admin", "master", "security"},
        "owner_mobile": {"admin", "master", "security"},
    },
    "security": {
        "salary_per_shift": {"admin", "master"},
        "salary_due":       {"admin", "master"},
        "salary_paid":      {"admin", "master"},
    },
    "vendors": {
        "mobile":  {"admin", "master", "vendor"},
    },
    "apartments": {
        "mobile":  {"admin", "master", "apartment"},
    },
    "receivables": {
        # All portals can VIEW their own receivables;
        # 'confirmed_by' and 'confirmed_at' are admin-only columns
        "confirmed_by": {"admin", "master"},
        "confirmed_at": {"admin", "master"},
    },
    "payables": {
        "confirmed_by": {"admin", "master"},
        "confirmed_at": {"admin", "master"},
    },
    "events": {
        # Internal accounting linkage (which Event Ticket account this event
        # posts to) — not meaningful to apartment/vendor/security portals,
        # so treat it like the other admin-only internal fields above.
        "account_id": {"admin", "master"},
    },
}
