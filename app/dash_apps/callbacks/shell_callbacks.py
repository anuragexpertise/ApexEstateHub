# app/dash_apps/callbacks/shell_callbacks.py
"""
Shell callbacks — owns auth-store, url, login-modal, society dropdown.
Must be registered FIRST in callbacks/__init__.py.

Dash allow_duplicate rules (definitive reference)
--------------------------------------------------
allow_duplicate=True  REQUIRES  prevent_initial_call != False
  ✓  prevent_initial_call=True             fires only on user interactions
  ✓  prevent_initial_call='initial_duplicate'  fires on load AND interactions
  ✗  prevent_initial_call=False (default)  → DuplicateCallback CRASH

Fixes in this version
---------------------
1. load_societies trigger changed from Input("login-modal","is_open") to
   Input("url","pathname") with prevent_initial_call=False.
   Reason: login-modal.is_open is written by guard_modal (allow_duplicate),
   creating a race condition. pathname fires once on initial mount,
   reliably and always, regardless of auth state.

2. guard_modal uses prevent_initial_call='initial_duplicate' so it fires
   on initial load to immediately close the modal for authenticated users.

3. All other allow_duplicate outputs use prevent_initial_call=True (user
   interactions only — buttons, logouts, etc.).
"""

import time

import dash
import dash_bootstrap_components as dbc
from dash import ALL, Input, Output, State, dcc, html, no_update
from dash.exceptions import PreventUpdate

from app.dash_apps.page_anchors import with_anchors
from app.dash_apps.app_shell import LOGIN_MODAL_BODY_BASE_STYLE, ROLE_CONFIG
from app.security.audit_context import (
    get_current_linked_id,
    get_current_society_id,
    get_current_user_id,
    get_current_user_role,
)
from app.security.guards import require_session
from app.utils.ux_toasts import (
    TOAST_TITLES,
    error_toast,
    normalize_toast,
    toast_duration_ms,
)

# ── DB helpers ────────────────────────────────────────────────────────────────

def _db():
    from database.db_manager import db
    return db


def _db_ok() -> bool:
    """Probe the DB with a trivial query. Never raises."""
    try:
        _db()._execute("SELECT 1", (), fetch_one=True)
        return True
    except Exception:  # noqa: BLE001
        return False


# Canonical tab → pathname map, one entry per page _portal_content() can
# actually render for that role. A tab missing here has no reachable URL
# (e.g. security "cashbook"/"charges"/"payables" are page branches with no
# pathname behind them), so cards declared only under such tabs are not
# searchable — pointing them at some other page would land the user on a
# screen that does not show the card they searched for.
_SEARCH_TAB_ROUTES = {
    "admin": {
        "dashboard": "/dashboard/admin-portal",
        "financials": "/dashboard/financials",
        "cashbook": "/dashboard/cashbook",
        "receipts": "/dashboard/receipts",
        "expenses": "/dashboard/expenses",
        "enrolled": "/dashboard/enrolled",
        "team": "/dashboard/team-logins",
        "registers": "/dashboard/registers",
        "events": "/dashboard/events",
        "concerns": "/dashboard/concerns",
        "polls": "/dashboard/polls",
        "settings": "/dashboard/settings",
    },
    "apartment": {
        "dashboard": "/dashboard/owner-portal",
        "cashbook": "/dashboard/owner-cashbook",
        "charges": "/dashboard/owner-charges",
        "payables": "/dashboard/owner-receivables",
        "events": "/dashboard/owner-events",
        "concerns": "/dashboard/owner-concerns",
        "polls": "/dashboard/owner-polls",
        "settings": "/dashboard/owner-settings",
    },
    "vendor": {
        "dashboard": "/dashboard/vendor-portal",
        "cashbook": "/dashboard/vendor-cashbook",
        "charges": "/dashboard/vendor-charges",
        "events": "/dashboard/vendor-events",
        "concerns": "/dashboard/vendor-concerns",
        "settings": "/dashboard/vendor-settings",
    },
    "security": {
        "dashboard": "/dashboard/security-users",
        "pass_evaluation": "/dashboard/pass-evaluation",
        "security_channels": "/dashboard/security-channels",
        "security_concerns": "/dashboard/security-concerns",
        "receipt": "/dashboard/security-receipt",
        "security_receipts": "/dashboard/security-receipts",
        "events": "/dashboard/security-events",
        "settings": "/dashboard/security-settings",
    },
    "master": {
        "dashboard": "/dashboard/master-societies",
        "tests":     "/dashboard/master-tests",
    },
    "accountant": {
        "dashboard": "/dashboard/accountant-portal", "receipts": "/dashboard/accountant-receipts",
        "expenses": "/dashboard/accountant-expenses", "dues": "/dashboard/accountant-dues",
        "cashbook": "/dashboard/accountant-cashbook", "financials": "/dashboard/accountant-financials",
        "taxrates": "/dashboard/accountant-taxrates", "attendance": "/dashboard/accountant-attendance",
    },
    "supervisor": {
        "dashboard": "/dashboard/supervisor-portal", "gate": "/dashboard/supervisor-gate",
        "users": "/dashboard/supervisor-users", "concerns": "/dashboard/supervisor-concerns",
        "events": "/dashboard/supervisor-events", "channels": "/dashboard/supervisor-channels",
        "attendance": "/dashboard/supervisor-attendance",
    },
    "staff": {
        "dashboard": "/dashboard/staff-portal", "concerns": "/dashboard/staff-concerns",
        "events": "/dashboard/staff-events", "attendance": "/dashboard/staff-attendance",
    },
    "adviser": {"dashboard": "/dashboard/adviser-portal"},
    "auditor": {
        "dashboard": "/dashboard/auditor-portal", "books": "/dashboard/auditor-books",
        "receipts": "/dashboard/auditor-receipts", "expenses": "/dashboard/auditor-expenses",
        "financials": "/dashboard/auditor-financials",
    },
}

_SEARCH_SYNONYMS = {
    "dues": "receivables receivables_overdue maintenance payables amount",
    "complaint": "concerns concern issue",
    "money": "cashbook receipts expenses ledger bank cash",
    "income": "receipts revenue",
    "gate": "gate security channels attendance pass",
    "member": "apartments apartment residents",
    "staff": "security security_staff guards",
    "supplier": "vendors vendor payables",
    "compliance": "gst tds settings compliance",
    "tax": "tds gst tax",
}


def _search_route(portal: str, tab: str) -> str:
    routes = _SEARCH_TAB_ROUTES.get(portal, {})
    return routes.get(tab) or routes.get("dashboard", "/dashboard/")


def _search_index(role: str) -> list[dict]:
    from app.dash_apps.callbacks.customize_kpi_callbacks import _KPI_PORTAL_ENTRIES
    from app.dash_apps.pages.card_catalogue import KPI_CARDS

    routes = _SEARCH_TAB_ROUTES.get(role, {})
    indexed: set = set()
    # Cards first declared under a tab with no reachable page, so a later
    # declaration under a routable tab can still claim them.
    unroutable: set = set()
    index = []
    for card_id, portal, tab, group in _KPI_PORTAL_ENTRIES:
        if portal != role or card_id in indexed or card_id not in KPI_CARDS:
            continue
        if tab not in routes:
            unroutable.add(card_id)
            continue
        unroutable.discard(card_id)
        indexed.add(card_id)
        cfg = KPI_CARDS.get(card_id, {})
        title = cfg.get("title", card_id)
        terms = " ".join(
            str(part) for part in (
                card_id, title, group, portal, tab.replace("_", " "),
            )
        ).lower()
        index.append({
            "card_id": card_id,
            "title": title,
            "group": group or cfg.get("group", ""),
            "portal": portal,
            "tab": tab,
            "terms": terms,
        })
    return index


def _search_matches(items: list[dict], query: str) -> list[dict]:
    words = set((query or "").strip().lower().split())
    terms = set(words)
    for word in words:
        terms.update(_SEARCH_SYNONYMS.get(word, "").split())
    if not terms:
        return []
    return [item for item in items if any(term in item["terms"] for term in terms)]


def _search_results(query: str, role: str):
    from dash import html as _html

    if not query:
        return _html.Div(
            [_html.I(className="fas fa-compass me-2"),
             "Search by card name, group, or what you want to do."],
            className="text-muted",
            style={"fontSize": "13px", "padding": "18px 6px"},
        )
    if not role:
        return _html.Div("Sign in to search dashboard cards.",
                         className="text-muted", style={"fontSize": "13px", "padding": "18px 6px"})
    needle = query.strip().lower()
    matches = _search_matches(_search_index(role), needle)
    matches.sort(key=lambda item: (0 if needle in item["title"].lower() else 1, item["title"]))
    if not matches:
        return _html.Div(
            [_html.I(className="fas fa-search me-2"), f"No cards match “{query.strip()}”."],
            className="text-muted",
            style={"fontSize": "13px", "padding": "18px 6px"},
        )
    return [
        dbc.Button(
            [
                _html.Span(_html.I(className="fas fa-chart-bar"), className="global-card-search-result-icon"),
                _html.Span(
                    [
                        _html.Div(item["title"], style={"fontWeight": "600", "fontSize": "13px"}),
                        _html.Div(f"{item['group'] or 'Dashboard'} · {item['tab'].replace('_', ' ').title()}",
                                  className="global-card-search-result-meta"),
                    ],
                ),
                _html.I(className="fas fa-chevron-right ms-auto", style={"color": "#c2cdda", "fontSize": "11px"}),
            ],
            id={"type": "global-card-search-result", "index": index},
            n_clicks=0,
            className="global-card-search-result",
            color="light",
        )
        for index, item in enumerate(matches[:25])
    ]

def _make_nav_items(role, society_id, pathname, user_type=None):
    """
    Build sidebar nav using dcc.Link — History API push, no page reload,
    all stores survive tab clicks, auth-store stays populated.
    """
    from app.security import ui_permissions as _uip
    is_master = role == "master"
    key   = "master" if is_master else (role or "admin")
    cfg   = ROLE_CONFIG.get(key, ROLE_CONFIG["admin"])
    color = cfg["color"]
    items = []
    for tab in cfg["tabs"]:
        href      = tab["href"]
        
        # What a tenant, family member or visitor does not see in the Owner portal: one table shared with the
        # list/profile permissions (app/security/ui_permissions.py).
        if role == "apartment" and _uip.tab_hidden_for(user_type, href):
            continue

        label     = tab["label"]
        is_active = bool(pathname and href.rstrip("/") in pathname)
        
        # ── 1. Create the main link element ──────────────────────────
        link_el = dcc.Link(
            [
                html.I(
                    className=f"fas {tab['icon']} me-2",
                    style={
                        "width": "18px",
                        "color": color if is_active else "rgba(255,255,255,0.55)",
                    },
                ),
                html.Span(
                    label,
                    style={"color": "#fff" if is_active else "rgba(255,255,255,0.8)"},
                ),
            ],
            href=href,
            refresh=False,
            className="snav-link" + (" snav-link--active" if is_active else ""),
            style={
                "display": "flex", "alignItems": "center",
                "padding": "10px 14px", "borderRadius": "10px",
                "textDecoration": "none",
                "background": "rgba(255,255,255,0.12)" if is_active else "transparent",
                "transition": "background 0.15s ease",
                "flexGrow": "1"
            },
        )
        
        # ── 2. Create the quick-link action buttons ───────────────────
        from app.dash_apps.drilldown.renderers import _perms_for
        action_buttons = []
        
        def _make_btn(entity, icon, btn_color, tooltip="New"):
            return html.Button(
                html.I(className=f"fas {icon}"),
                id={"type": "btn-new-sidebar", "entity": entity},
                title=tooltip,
                style={
                    "background": "transparent",
                    "border": "none",
                    "color": btn_color,
                    "padding": "4px 8px",
                    "marginLeft": "4px",
                    "cursor": "pointer",
                    "borderRadius": "4px",
                }
            )

        if label == "Financials":
            if "new" in _perms_for(role, "receipts"):
                action_buttons.append(_make_btn("receipt", "fa-plus", "#28a745", "New Receipt"))
            if "new" in _perms_for(role, "expenses"):
                action_buttons.append(_make_btn("expense", "fa-minus", "#dc3545", "New Expense"))
        elif label not in ["Dashboard", "Settings", "Customize", "Enroll", "Pass Eval", "Cashbook"]:
            _TAB_ENTITY_MAP = {
                "Channels": "channels",
                "Assets": "assets",
                "Events": "events",
                "Concerns": "concerns",
                "Polls": "polls",
                "Attendance": "attendance",
                "Users": "security",
                "Members": "apartment_users",
                "Receipts": "receipts",
                "Expenses": "expenses",
                "Bills Paid": "receipts",
                "Bills Due": "receivables",
                "Payables": "payables",
                "Charges": "apt_charges",
                "Societies": "master_societies",
            }
            mapped_plural = _TAB_ENTITY_MAP.get(label)
            if mapped_plural and "new" in _perms_for(role, mapped_plural):
                from app.dash_apps.drilldown.registry import to_singular
                singular = "security" if mapped_plural == "security" else to_singular(mapped_plural)
                tooltip_label = label if label.endswith('s') == False else to_singular(mapped_plural).replace('_', ' ').title()
                action_buttons.append(_make_btn(singular, "fa-plus", "#1d74d8", f"New {tooltip_label}"))

        items.append(
            html.Li(
                [link_el] + action_buttons,
                className="snav-item",
                style={
                    "listStyle": "none", 
                    "marginBottom": "2px",
                    "display": "flex",
                    "alignItems": "center",
                    "justifyContent": "space-between"
                },
            )
        )
    return items


_PATH_LABELS = {
    "admin-portal":      "Dashboard",
    "owner-portal":      "Dashboard",
    "owner-members":     "Members",
    "vendor-portal":     "Dashboard",
    "master":            "Societies",
    "master-societies":  "Societies",
    "master-onboarding": "Onboarding",
    "master-compliance-india": "RWA Compliance- INDIA",
    "master-compliance-up": "RWA Compliance (UP)",
    "master-aoa-rules":  "AOA Rule Editor",
    "master-tests":      "Tests",
    "master-settings":   "Settings",
    "pass-evaluation":   "Pass Eval",
    "cashbook":          "Cashbook",
    "owner-cashbook":    "Cashbook",
    "owner-financials":  "Financials",
    "vendor-cashbook":   "Cashbook",
    "vendor-financials": "Financials",
    "receipts":          "Receipts",
    "owner-receivables": "Bills Due",
    "owner-receipts":    "Bills Paid",
    "committee-digest":  "Committee Digest",
    "vendor-receipts":   "Bills Paid",
    "vendor-passes":     "Passes",
    "expenses":          "Expenses",
    "enrolled":          "Enrolled",
    "team-logins":       "Team Logins",
    "registers":         "Registers",
    "events":            "Events",
    "owner-events":      "Events",
    "vendor-events":     "Events",
    "security-events":   "Events",
    "evaluate-pass":     "Evaluate Pass",
    "customize":         "Customize",
    "settings":          "Settings",
    "owner-settings":    "Settings",
    "vendor-settings":   "Settings",
    "security-settings": "Settings",
    "payables":          "Payables",
    "vendor-payables":   "Payables",
    "charges":           "Charges",
    "vendor-charges":    "Charges",
    "concerns":          "Concerns",
    "owner-concerns":    "Concerns",
    "vendor-concerns":   "Concerns",
    "security-concerns": "Concerns",
    "polls":             "Polls",
    "owner-polls":       "Polls",
    "attendance":        "Attendance",
    "security-receipts":  "Receipts",
    "security-receipt":   "New Receipt",
    "security-users":    "Users",
    "accountant-portal": "Dashboard", "accountant-receipts": "Receipts", "accountant-expenses": "Expenses",
    "accountant-dues": "Dues", "accountant-cashbook": "Cashbook", "accountant-financials": "Financials", "accountant-taxrates": "TDS & GST", "accountant-attendance": "Attendance",
    "supervisor-portal": "Dashboard", "supervisor-gate": "Gate & Security", "supervisor-users": "Users",
    "supervisor-concerns": "Concerns", "supervisor-events": "Events", "supervisor-channels": "Channels", "supervisor-attendance": "Attendance",
    "staff-portal": "Dashboard", "staff-concerns": "Concerns", "staff-events": "Events", "staff-attendance": "Attendance",
    "adviser-portal": "Adviser", "auditor-portal": "Verify", "auditor-books": "Books", "auditor-receipts": "Receipts",
    "auditor-expenses": "Expenses", "auditor-financials": "Financials",
}


def _breadcrumb(pathname):
    parts = [p for p in (pathname or "").strip("/").split("/") if p and p != "dashboard"]
    items = [
        html.Li(
            dcc.Link(
                [html.I(className="fas fa-home me-1"), "Home"],
                href="/dashboard/", refresh=False,
                style={"textDecoration": "none", "color": "#1d74d8"},
            ),
            className="bc-item",
        )
    ]
    for i, part in enumerate(parts):
        name   = _PATH_LABELS.get(part, part.replace("-", " ").title())
        active = i == len(parts) - 1
        items.append(html.Li(
            html.Span(name, style={"fontWeight": "600"}) if active
            else dcc.Link(name, href=f"/dashboard/{part}", refresh=False,
                          style={"textDecoration": "none", "color": "#1d74d8"}),
            className="bc-item" + (" bc-item--active" if active else ""),
        ))
    return items


def _plan_expired_content(role):
    """Rendered by route_page instead of the dashboard for an expired society plan (A13)."""
    if role == "admin":
        message = ("Your society's EstateHub plan has expired. Please contact "
                   "EstateHub support to renew it; the dashboard will unlock "
                   "as soon as the new validity date is recorded.")
    else:
        message = ("Your society's EstateHub plan has expired. Please ask your "
                   "society administrator to renew it.")
    return html.Div(
        [
            html.I(className="fas fa-calendar-times",
                   style={"fontSize": "44px", "color": "#95a5a6", "marginBottom": "16px"}),
            html.H4("Plan Expired", style={"fontWeight": "700"}),
            html.P(message, className="text-muted",
                   style={"maxWidth": "420px", "margin": "0 auto"}),
        ],
        className="text-center",
        style={"paddingTop": "120px"},
    )


def _enrollment_lock_content():
    """Residents, vendors and guards see this between activation and the admin completing Enrollment (item 15)."""
    return html.Div(
        [html.I(className="fas fa-hourglass-half", style={"fontSize": "40px", "color": "#8895a5"}),
         html.H4("Your society is finishing enrollment", style={"marginTop": "14px"}),
         html.Div("Your portal opens when the administrator completes it.", style={"color": "#667"})],
        className="text-center", style={"paddingTop": "120px"},
    )


def _setup_pending_content(role):
    """
    Rendered by route_page in place of the real dashboard whenever the
    society is not active (societies.onboarding_state <> 'active') — see
    app/security/setup_guard.py. That includes 'suspended'.

    The Onboarding Hub (onboarding_page.render_pending) is the real content:
    the admin completes stages 1-4 there; other roles see a status line. The
    plain "Setup Not Complete" page below is only the fallback if the Hub
    itself fails to render.
    """
    try:                                                  # plan v5: the Onboarding Hub replaces the dead end
        from app.dash_apps.pages.onboarding_page import render_pending
        from app.security.audit_context import (
            get_current_society_id,
            get_current_user_id,
        )
        return render_pending(role, get_current_society_id(), get_current_user_id())
    except Exception:
        import logging
        logging.getLogger(__name__).exception("onboarding hub failed to render")
    if role == "admin":
        message = ("Please complete the Setup Wizard to activate your "
                    "society's dashboard.")
    else:
        message = ("Your society's administrator hasn't finished initial "
                    "setup yet. Please check back once setup is complete.")

    return html.Div(
        [
            html.I(className="fas fa-tools",
                   style={"fontSize": "44px", "color": "#95a5a6", "marginBottom": "16px"}),
            html.H4("Setup Not Complete", style={"fontWeight": "700"}),
            html.P(message, className="text-muted",
                   style={"maxWidth": "420px", "margin": "0 auto"}),
        ],
        className="text-center",
        style={"paddingTop": "120px"},
    )


def _portal_content(role, society_id, pathname, auth=None):
    from app.dash_apps.pages.portal_pages import (
        accountant_portal_page,
        admin_portal_page,
        auditor_portal_page,
        master_portal_page,
        owner_portal_page,
        security_portal_page,
        staff_portal_page,
        supervisor_portal_page,
        vendor_portal_page,
    )
    is_master = role == "master"
    p = pathname or ""

    if is_master:
        tab = (
            "master-settings"     if "/master-settings"     in p else
            "onboarding"          if "/master-onboarding"    in p else
            "rwa-compliance-india" if "/master-compliance-india" in p else
            "rwa-compliance-up"   if "/master-compliance-up" in p else
            "aoa-rules"           if "/master-aoa-rules"    in p else
            "tests"               if "/master-tests"        in p else
            "master"  # covers both /master and /master-societies — same page
        )
        return master_portal_page(active_tab=tab, sid=society_id)
    if role == "admin":
        tab = (
            "financials"    if "/financials"    in p else
            "cashbook"      if "/cashbook"      in p else
            "receipts"      if "/receipts"      in p else
            "expenses"      if "/expenses"      in p else
            "enrolled"      if "/enrolled"      in p else
            "team"          if "/team-logins"   in p else
            "registers"     if "/registers"     in p else
            "events"        if "/events"        in p else
            "concerns"      if "/concerns"      in p else
            "polls"         if "/polls"         in p else
            "assets"        if "/assets"        in p else
            "channels"      if "/channels"      in p else
            "evaluate_pass" if "/evaluate-pass" in p else
            "committee-digest" if "/committee-digest" in p else
            "customize"     if "/customize"     in p else
            "settings"      if "/settings"      in p else
            "dashboard"
        )
        if tab == "committee-digest":
            from app.dash_apps.pages.committee_digest_page import render_committee_digest
            return render_committee_digest(society_id, lang="en")
        return admin_portal_page(tab, sid=society_id)
    if role == "apartment":
        apt_id = (auth or {}).get("apartment_id") or (auth or {}).get("linked_id")
        tab = (
            "members"    if "/owner-members"    in p else
            "financials" if "/owner-financials" in p else
            "receivables" if "/owner-receivables" in p else
            "owner_receipts" if "/owner-receipts" in p else
            "cashbook" if "/owner-cashbook" in p or "/cashbook" in p else
            "charges"  if "/owner-charges"  in p else
            "events"   if "/owner-events"   in p or "/events"   in p else
            "concerns" if "/owner-concerns" in p or "/concerns" in p else
            "polls"    if "/owner-polls"    in p else
            "visitor_pass" if "/owner-visitor-pass" in p else
            "committee-digest" if "/committee-digest" in p else
            "settings" if "/owner-settings" in p or "/settings" in p else
            "dashboard"
        )
        if tab == "committee-digest":
            from app.dash_apps.pages.committee_digest_page import render_committee_digest
            return render_committee_digest(society_id, lang="en")
        return owner_portal_page(tab, sid=society_id, apt_id=apt_id)
    if role == "vendor":
        tab = (
            "financials" if "/vendor-financials" in p else
            "receivables" if "/vendor-receipts" in p else
            "passes"      if "/vendor-passes"     in p else
            "cashbook"    if "/vendor-cashbook"   in p or "/cashbook"  in p else
            "charges"     if "/vendor-charges"    in p or "/charges"   in p else
            "events"      if "/vendor-events"     in p or "/events"    in p else
            "concerns"    if "/vendor-concerns"   in p or "/concerns"  in p else
            "settings"    if "/vendor-settings"   in p or "/settings"  in p else
            "dashboard"
        )
        return vendor_portal_page(tab, sid=society_id)
    if role == "security":
        tab = (
            "pass_evaluation" if "/pass-evaluation"     in p else
            "security_channels" if "/security-channels" in p else
            "attendance"      if "/attendance"          in p else
            "security_receipts" if "/security-receipts" in p else
            "security_receipt" if "/security-receipt"   in p else
            "security_events"  if "/security-events"    in p else
            "security_concerns" if "/security-concerns"  in p else
            "dashboard"        if "/security-users"      in p else
            "settings"         if "/security-settings"   in p or "/settings" in p else
            "pass_evaluation"
        )
        return security_portal_page(tab, sid=society_id)
    if role == "accountant":
        tab = (
            "receipts"   if "/accountant-receipts"   in p else
            "expenses"   if "/accountant-expenses"   in p else
            "dues"       if "/accountant-dues"       in p else
            "cashbook"   if "/accountant-cashbook"   in p else
            "financials" if "/accountant-financials" in p else
            "taxrates"   if "/accountant-taxrates"   in p else
            "attendance" if "/accountant-attendance" in p else
            "dashboard"
        )
        return accountant_portal_page(tab, sid=society_id)
    if role == "supervisor":
        tab = (
            "gate"     if "/supervisor-gate"     in p else
            "users"    if "/supervisor-users"    in p else
            "concerns" if "/supervisor-concerns" in p else
            "events"   if "/supervisor-events"   in p else
            "channels" if "/supervisor-channels" in p else
            "attendance" if "/supervisor-attendance" in p else
            "dashboard"
        )
        return supervisor_portal_page(tab, sid=society_id)
    if role == "staff":
        tab = (
            "concerns" if "/staff-concerns" in p else
            "events"   if "/staff-events"   in p else
            "attendance" if "/staff-attendance" in p else
            "dashboard"
        )
        return staff_portal_page(tab, sid=society_id)
    if role == "auditor":
        tab = (
            "books"      if "/auditor-books"      in p else
            "receipts"   if "/auditor-receipts"   in p else
            "expenses"   if "/auditor-expenses"   in p else
            "financials" if "/auditor-financials" in p else
            "dashboard"
        )
        return auditor_portal_page(tab, sid=society_id)
    if role == "adviser":
        from app.dash_apps.pages.adviser_portal import adviser_portal_page
        from app.security.audit_context import get_current_user_id
        return adviser_portal_page(get_current_user_id(), society_id)
    return html.Div("Page not found", className="text-muted text-center p-5 mt-5")


# ═════════════════════════════════════════════════════════════════════════════
# REGISTER
# ═════════════════════════════════════════════════════════════════════════════

def register_shell_callbacks(app):
    print("  → Registering shell callbacks…")

    # ── 0. SOCIETY DROPDOWN ───────────────────────────────────────────────────
    # Trigger: url.pathname (fires on initial mount with prevent_initial_call=False)
    # Using pathname instead of login-modal.is_open avoids a race condition
    # with guard_modal which also writes login-modal.is_open.
    @app.callback(
        Output("society-dropdown", "options"),
        Output("society-dropdown", "disabled"),
        Output("login-db-error",   "children"),
        Output("login-db-error",   "style"),
        Input("url", "pathname"),
        prevent_initial_call=False,
    )
    def load_societies(pathname):
        print(f"\n🔍 load_societies — pathname={pathname}")
        _ERR = {"display": "block", "marginBottom": "15px",
                "padding": "8px", "borderRadius": "8px"}

        try:
            rows = _db()._execute(
                "SELECT id, name FROM societies s WHERE NOT COALESCE((to_jsonb(s)->>'login_hidden')::boolean, FALSE) ORDER BY name",
                None, fetch_all=True,
            ) or []
        except Exception as exc:  # noqa: BLE001
            print(f"❌ societies query error: {exc}")
            return (
                [], True,
                html.Div(
                    [html.I(className="fas fa-database me-2"),
                     error_toast(exc, "Unable to load societies right now. Please try again.")["message"]],
                    style={"color": "#dc3545", "fontSize": "12px", "textAlign": "center"},
                ),
                {**_ERR, "background": "#f8d7da"},
            )

        if not rows:
            print("⚠️  societies table empty")
            return (
                [], False,
                html.Div(
                    [html.I(className="fas fa-exclamation-triangle me-2"),
                     "No societies found. Contact your administrator."],
                    style={"color": "#856404", "fontSize": "12px", "textAlign": "center"},
                ),
                {**_ERR, "background": "#fff3cd"},
            )

        options = [{"label": r["name"], "value": r["id"]} for r in rows]
        print(f"✅ {len(options)} societies loaded: {[r['name'] for r in rows]}")
        return options, False, "", {"display": "none"}

    @app.callback(
        Output("global-card-search-modal", "is_open"),
        Output("global-card-search-input", "value"),
        Input("global-card-search-btn", "n_clicks"),
        prevent_initial_call=True,
    )
    @require_session
    def open_global_card_search(n):
        if not n:
            raise PreventUpdate
        return True, ""

    @app.callback(
        Output("global-card-search-results", "children"),
        Input("global-card-search-input", "value"),
        prevent_initial_call=True,
    )
    @require_session
    def update_global_card_search(query):
        return _search_results(query or "", get_current_user_role())

    @app.callback(
        Output("url", "href", allow_duplicate=True),
        Output("global-card-search-modal", "is_open", allow_duplicate=True),
        Input({"type": "global-card-search-result", "index": ALL}, "n_clicks"),
        State("global-card-search-input", "value"),
        prevent_initial_call=True,
    )
    @require_session
    def navigate_global_card_search(clicks, query):
        role = get_current_user_role()
        if not role or not query:
            raise PreventUpdate
        triggered = dash.callback_context.triggered
        if not triggered or not triggered[0].get("value"):
            raise PreventUpdate
        result_id = dash.callback_context.triggered_id
        if not isinstance(result_id, dict) or result_id.get("type") != "global-card-search-result":
            raise PreventUpdate
        matches = _search_matches(_search_index(role), query)
        matches.sort(key=lambda item: (0 if query.strip().lower() in item["title"].lower() else 1, item["title"]))
        index = result_id.get("index")
        if index is None or index >= len(matches):
            raise PreventUpdate
        item = matches[index]
        return _search_route(item["portal"], item["tab"]), False

    # ── 1. LOGIN MODAL GUARD ─────────────────────────────────────────────────
    # 'initial_duplicate': fires on load AND on subsequent auth-store changes.
    # Closes modal instantly when auth-store shows authenticated=True.
    # allow_duplicate=True required because logout also writes login-modal.is_open.
    @app.callback(
        Output("login-modal", "is_open", allow_duplicate=True),
        Input("auth-store",   "data"),
        Input("url",          "pathname"),
        prevent_initial_call="initial_duplicate",
    )
    def guard_modal(auth, pathname):
        authenticated = bool(auth and auth.get("authenticated"))
        return not authenticated  # True = open (not logged in), False = closed (logged in)

    # ── 2. STAGE 1 → STAGE 2 ─────────────────────────────────────────────────
    # allow_duplicate=True on auth-store + cookie-store.
    # prevent_initial_call=True: triggered by button click only.
    @app.callback(
        Output("login-stage-1", "style"),
        Output("login-stage-2", "style"),
        Output("auth-store",    "data",  allow_duplicate=True),
        Output("cookie-store",  "data",  allow_duplicate=True),
        Input("society-select-btn",        "n_clicks"),
        State("society-dropdown",          "value"),
        State("remember-society-checkbox", "value"),
        State("auth-store",                "data"),
        prevent_initial_call=True,
    )
    def transition_to_stage2(n, sid, remember, auth):
        if not n or not sid:
            raise PreventUpdate
        print(f"\n✅ Society selected: {sid}")
        auth = auth or {}
        auth.update({"society_id": sid, "authenticated": False})
        cookie = {"society_id": sid} if remember else no_update
        return {"display": "none"}, {"display": "block"}, auth, cookie

    # ── 3. BACK TO STAGE 1 ────────────────────────────────────────────────────
    # Resets the modal logo/background to the EstateHub defaults set in
    # inject_stage2, so switching societies (or clearing a wrong pick)
    # doesn't leave the previous society's branding showing behind stage 1.
    @app.callback(
        Output("login-stage-1", "style", allow_duplicate=True),
        Output("login-stage-2", "style", allow_duplicate=True),
        Output("login-society-logo", "src",  allow_duplicate=True),
        Output("login-modal-body",  "style", allow_duplicate=True),
        Input("back-to-stage1-btn", "n_clicks"),
        prevent_initial_call=True,
    )
    def back_to_stage1(n):
        if not n:
            raise PreventUpdate
        default_style = dict(LOGIN_MODAL_BODY_BASE_STYLE)
        default_style["--login-bg"] = "url(/static/assets/EH_bk.jpg)"
        return ({"display": "block"}, {"display": "none"},
                "/static/assets/EH_logo.png", default_style)

    # ── 4. COOKIE → AUTO-ADVANCE ──────────────────────────────────────────────
    @app.callback(
        Output("society-dropdown", "value"), 
        Output("login-stage-1",   "style",       allow_duplicate=True),
        Output("login-stage-2",   "style",       allow_duplicate=True),
        Output("auth-store",      "data",        allow_duplicate=True),
        Input("cookie-store",     "data"),
        State("society-dropdown", "options"),
        prevent_initial_call=True,
    )
    def restore_from_cookie(cookie, options):
        if not cookie or not cookie.get("society_id"):
            return no_update, no_update, no_update, no_update
        sid = cookie["society_id"]
        if options and not any(o.get("value") == sid for o in options if isinstance(o, dict)):
            return no_update, no_update, no_update, no_update
        print(f"\n✅ Cookie restore: society_id={sid}")
        return sid, {"display": "none"}, {"display": "block"}, \
               {"society_id": sid, "authenticated": False}

    # ── 5. INJECT STAGE-2 CONTENT ─────────────────────────────────────────────
    # Also swaps the modal header logo and modal-body background to the
    # selected society's own branding (logo / login_background), falling
    # back to the default EstateHub logo/background when the society hasn't
    # uploaded either — see get_letterhead_assets in print_letterhead.py for
    # the same resolution logic used on printed documents.
    @app.callback(
        Output("login-stage-2",     "children"),
        Output("login-society-logo", "src",   allow_duplicate=True),
        Output("login-modal-body",  "style",  allow_duplicate=True),
        Input("auth-store",     "data"),
        State("society-dropdown", "options"),
        prevent_initial_call=True,
    )
    def inject_stage2(auth, options):
        if not auth or auth.get("authenticated"):
            return no_update, no_update, no_update
        sid = auth.get("society_id")
        if not sid:
            return no_update, no_update, no_update
        society_name = next(
            (o["label"] for o in (options or [])
             if isinstance(o, dict) and o["value"] == sid),
            "Society",
        )
        print(f"\n✅ Injecting login form: {society_name}")

        logo_src = "/static/assets/EH_logo.png"
        body_style = dict(LOGIN_MODAL_BODY_BASE_STYLE)
        body_style["--login-bg"] = "url(/static/assets/EH_bk.jpg)"
        try:
            from app.dash_apps.drilldown.renderers import get_image_url
            society_row = _db()._execute(
                "SELECT logo, login_background FROM societies WHERE id = %s",
                (sid,), fetch_one=True,
            ) or {}
            society_logo_url = get_image_url(society_row.get("logo"), None, "society", sid)
            society_bg_url = get_image_url(society_row.get("login_background"), None, "society", sid)
            if society_logo_url:
                logo_src = society_logo_url
            if society_bg_url:
                body_style["--login-bg"] = f"url({society_bg_url})"
        except Exception as e:  # noqa: BLE001
            print(f"⚠️  stage-2 branding lookup failed: {e}")

        from app.dash_apps.pages.login_system import login_layout
        try:
            from app.services import dpdp_service
            grievance = dpdp_service.grievance_contact(sid)
        except Exception as e:                                              # noqa: BLE001  (a missing contact must never block login)
            print(f"⚠️  grievance contact lookup failed: {e}")
            grievance = None
        try:
            # PIN / pattern tabs appear only when THIS browser holds a usable device token for an account of this society.
            from app.services import device_service
            device = device_service.trusted_user(sid)
        except Exception as e:                                              # noqa: BLE001  (never block the password form)
            print(f"⚠️  trusted-device lookup failed: {e}")
            device = None
        return login_layout(society_name, grievance, device), logo_src, body_style

    # ── 6. MASTER LOGIN TOGGLE ────────────────────────────────────────────────
    @app.callback(
        Output("master-login-collapse", "style"),
        Input("toggle-master-btn",      "n_clicks"),
        prevent_initial_call=True,
    )
    def toggle_master(n):
        if not n:
            raise PreventUpdate
        return {"display": "block"} if n % 2 == 1 else {"display": "none"}

    # ── 7. LOGOUT ─────────────────────────────────────────────────────────────
    @app.callback(
        Output("auth-store",   "data",    allow_duplicate=True),
        Output("url",          "pathname",allow_duplicate=True),
        Output("toast-store",  "data",    allow_duplicate=True),
        Output("login-modal",  "is_open", allow_duplicate=True),
        Input("sb-logout-btn",       "n_clicks"),
        Input("qr-modal-logout-btn", "n_clicks"),
        prevent_initial_call=True,
    )
    def logout(n_sb, n_qr):
        if not (n_sb or n_qr):
            raise PreventUpdate
        print("\n🚪 Logout")
        try:
            # Manual sign-out: this browser stops being a trusted device (server row + cookie). Other devices keep theirs.
            from app.services import device_service
            device_service.sign_out_this_device()
        except Exception:  # noqa: BLE001, S110
            pass
        try:
            from flask_login import logout_user
            logout_user()
        except Exception:  # noqa: BLE001, S110
            pass
        try:
            # logout_user() leaves other session keys behind: the next person on this browser must not inherit the portal.
            from app.security.portals import forget_portal
            forget_portal()
        except Exception:  # noqa: BLE001, S110
            pass
        return None, "/dashboard/", {"type": "success", "message": "Signed out"}, True

    # ── 8. MAIN PAGE ROUTER ───────────────────────────────────────────────────
    # prevent_initial_call=False, NO allow_duplicate outputs.
    # login-modal.is_open is owned exclusively by guard_modal (above).
    @app.callback(
        Output("portal-content",   "children"),
        Output("portal-content-store", "data"),
        Output("sb-nav-list",      "children"),
        Output("breadcrumb-ol",    "children"),
        Output("hdr-portal-label", "children"),
        Output("hdr-portal-label", "style"),
        Output("sb-user-name",     "children"),
        Output("sb-user-role",     "children"),
        Output("sb-avatar",        "children"),
        Output("hdr-entity-name",  "children"),
        Output("hdr-avatar",       "children"),
        Output("hdr-society-name", "children"),
        Output("hdr-society-logo", "src"),
        Output("app-root", "style"),
        Input("url",        "pathname"),
        State("auth-store", "data"),
        prevent_initial_call=False,
    )
    def route_page(pathname, auth):
        # NOTE on the two dicts below: this store exists purely to let
        # downstream callbacks (refresh_kpi_values, load_polls_list) chain
        # off "portal-content has just been rebuilt" instead of racing the
        # same Input("url","pathname") route_page itself listens on. That
        # only works if this store's *value* actually changes on every
        # navigation — a literal, unchanging {"rendered": True} on every
        # call is treated by Dash's client as "no change", so those
        # downstream callbacks fired exactly once (the true initial page
        # load) and never again on any subsequent client-side navigation
        # (sidebar clicks, in-portal tabs, etc.) — this WAS the "KPIs go
        # blank after changing tabs and never recover" bug. The "ts" field
        # guarantees a distinct value every time so Dash always detects the
        # change and re-fires every downstream dependent.
        _BLANK = (
            with_anchors(html.Div("Please log in", className="text-muted text-center mt-5")),
            {"rendered": False, "ts": time.time()},
            [], [], "", {}, "—", "—", "?", "User", "?",
            "EstateHub", "/static/assets/EH_logo.png",
            {},
        )
        if not auth or not auth.get("authenticated"):
            return _BLANK

        # Server session is the sole source of truth for whether this
        # request is authenticated at all, and for role/society_id/
        # linked_id if so — auth-store is client-editable localStorage
        # (see app/security/guards.py's docstring). Previously this whole
        # function read role/society_id straight from auth-store: an
        # unauthenticated visitor, or a real user with a tampered
        # auth-store, could set role="admin" here and get the Admin
        # portal shell rendered — including whatever data admin_portal_page
        # fetches during this same render — regardless of who (if anyone)
        # was actually logged in. A missing/expired server session now
        # always renders _BLANK, no matter what auth-store claims.
        server_user_id = get_current_user_id()
        if server_user_id is None:
            return _BLANK

        # No `or "admin"` fallback here. This value decides which portal shell
        # is rendered and what role_config the whole page is built from, so an
        # unresolvable role must render nothing rather than silently assume the
        # most privileged one. A session whose role cannot be resolved is a bug
        # or a tampered token; both are denials, not admin.
        role = get_current_user_role()
        if role not in ROLE_CONFIG:
            return _BLANK
        society_id = get_current_society_id()
        linked_id  = get_current_linked_id()
        user_id    = server_user_id
        email      = auth.get("email", "")
        db = _db()
        role_cfg  = ROLE_CONFIG.get(role, ROLE_CONFIG["admin"])
        role_label = role_cfg["label"]

        # Hardened copy of auth-store's dict — same shape everything
        # downstream already expects, but role/society_id/linked_id (and
        # the role-specific id aliases several callbacks still read
        # directly) are overwritten with server-verified values before
        # being handed to _portal_content(). This is one request's worth
        # of hardening, not a durable fix for every callback that reads
        # auth-store on its own subsequent request (that's the broader
        # per-callback migration) — but it does mean the data actually
        # fetched and rendered on THIS page load can't be steered by a
        # tampered auth-store, even for portal pages that haven't been
        # individually migrated yet.
        verified_auth = dict(auth)
        verified_auth["authenticated"] = True
        verified_auth["user_id"]       = user_id
        verified_auth["role"]          = role
        verified_auth["society_id"]    = society_id
        verified_auth["linked_id"]     = linked_id
        if role == "apartment":
            verified_auth["apartment_id"] = linked_id
        elif role == "vendor":
            verified_auth["vendor_id"] = linked_id
        elif role == "security":
            verified_auth["security_id"] = linked_id

        # Setup-completion gate. This is the ONE place all portal content
        # for every role passes through, so it's the right chokepoint —
        # unlike the previous state where the wizard modal (admin-only,
        # triggered off auth-store rather than pathname) was the sole thing
        # standing between any authenticated session and the full
        # dashboard. See app/security/setup_guard.py for details on why
        # this was broken for non-admin roles and unenforced server-side
        # even for admin.
        from app.security.setup_guard import society_setup_incomplete
        if role != "master" and society_setup_incomplete(society_id):
            return (
                with_anchors(_setup_pending_content(role)),
                {"rendered": True, "ts": time.time()},
                [],
                _breadcrumb(pathname),
                "", {},
                email.split("@")[0].title() if email else "User",
                role_label, "?",
                "EstateHub", "?",
                "EstateHub", "/static/assets/EH_logo.png",
                {},
            )

        # Item 15: portal lock by onboarding phase. Residents' portals open when the admin completes Enrollment; the
        # admin's home shows the Hub (Stages 5-7) until onboarding is complete; every other admin tab stays usable.
        from app.security.setup_guard import admin_in_onboarding, society_portal_state
        _pstate = society_portal_state(society_id, role) if role != "master" else "open"
        _hub_home = admin_in_onboarding(society_id, role) and (pathname or "/").rstrip("/") in ("", "/dashboard", "/admin", "/setup-wizard", "/dashboard/admin-portal")
        if _pstate == "enrollment_lock" or _hub_home:
            return (
                with_anchors(_enrollment_lock_content() if _pstate == "enrollment_lock" else _setup_pending_content(role)),
                {"rendered": True, "ts": time.time()},
                # The admin keeps the sidebar while the Hub is home: Stage 5 sends them to the Enrolled tab, which would
                # otherwise be unreachable. Resident roles stay locked out (no nav) until enrollment is complete.
                (_make_nav_items(role, society_id, pathname, verified_auth.get("user_type"))
                 if (_hub_home and _pstate != "enrollment_lock") else []),
                _breadcrumb(pathname),
                "", {},
                email.split("@")[0].title() if email else "User",
                role_label, "?",
                "EstateHub", "?",
                "EstateHub", "/static/assets/EH_logo.png",
                {},
            )

        # A13: plan-validity gate, same chokepoint as the setup gate above, so a
        # society whose plan expired is cut off even for sessions already open.
        from app.security.plan_guard import society_plan_expired
        if role != "master" and society_plan_expired(society_id):
            return (
                with_anchors(_plan_expired_content(role)),
                {"rendered": True, "ts": time.time()},
                [],
                _breadcrumb(pathname),
                "", {},
                email.split("@")[0].title() if email else "User",
                role_label, "?",
                "EstateHub", "?",
                "EstateHub", "/static/assets/EH_logo.png",
                {},
            )

        try:
            u_row = db._execute(
                "SELECT name, user_type FROM users WHERE id = %s", (user_id,), fetch_one=True)
            user_name = (u_row or {}).get("name") or email.split("@")[0].title()
            if u_row and u_row.get("user_type"):
                verified_auth["user_type"] = u_row["user_type"]
        except Exception:  # noqa: BLE001
            user_name = email.split("@")[0].title()

        society_name = "EstateHub"
        society_logo = "/static/assets/EH_logo.png"
        society_bg_url = None
        if society_id:
            try:
                s_row = db._execute(
                    "SELECT name, logo, login_background FROM societies WHERE id = %s",
                    (society_id,), fetch_one=True)
                if s_row:
                    society_name = s_row.get("name", society_name)
                    if s_row.get("logo"):
                        society_logo = f"/assets/{society_id}/{s_row['logo']}"
                if s_row and s_row.get("login_background"):
                    try:
                        from app.dash_apps.drilldown.renderers import get_image_url
                        society_bg_url = get_image_url(s_row["login_background"], None, "society", society_id)
                    except Exception:  # noqa: BLE001, S110
                        pass
            except Exception:  # noqa: BLE001, S110
                pass

        app_root_style = {}
        if society_bg_url:
            app_root_style["--portal-bg"] = f"url({society_bg_url})"

        portal_style = {
            "fontWeight": "700", "fontSize": "20px",
            "color": role_cfg.get("label_color", role_cfg["color"]), "minWidth": "160px", "textAlign": "center",
        }
        avatar = (user_name or "?")[0].upper()

        return (
            with_anchors(_portal_content(role, society_id, pathname, auth=verified_auth)),
            {"rendered": True, "ts": time.time()},
            _make_nav_items(role, society_id, pathname, verified_auth.get("user_type")),
            _breadcrumb(pathname),
            role_label, portal_style,
            user_name, role_label, avatar,
            user_name, avatar,
            society_name, society_logo,
            app_root_style,
        )

    # ── 9. PUSH NOTIFICATION INIT ON LOGIN ──────────────────────────────────
    app.clientside_callback(
        """
        function(auth) {
            if (!auth || !auth.authenticated || !auth.access_token) {
                return window.dash_clientside.no_update;
            }
            if (window.initializePushNotifications) {
                window.initializePushNotifications();
            }
            if (window.EstateHubSSE && window.EstateHubSSE.start) {
                window.EstateHubSSE.start();
            }
            return window.dash_clientside.no_update;
        }
        """,
        Output("push-init-dummy", "children"),
        Input("auth-store", "data"),
        prevent_initial_call=True,
    )

    app.clientside_callback(
        """
        function(auth) {
            if (!auth || !auth.authenticated) {
                if (window.EstateHubSSE && window.EstateHubSSE.stop) {
                    window.EstateHubSSE.stop();
                }
            }
            return window.dash_clientside.no_update;
        }
        """,
        Output("push-init-dummy", "children", allow_duplicate=True),
        Input("auth-store", "data"),
        prevent_initial_call=True,
    )

    # ── 9. SIDEBAR TOGGLE ─────────────────────────────────────────────────────
    @app.callback(
        Output("app-sidebar",        "className"),
        Output("sb-overlay",         "style"),
        Output("sidebar-open-store", "data"),
        Input("hdr-hamburger-btn",   "n_clicks"),
        Input("sb-overlay",          "n_clicks"),
        Input("sb-collapse-btn",     "n_clicks"),
        State("sidebar-open-store",  "data"),
        prevent_initial_call=True,
    )
    @require_session
    def toggle_sidebar(ham, over, col, store):
        ctx = dash.callback_context
        if not ctx.triggered:
            raise PreventUpdate
        trigger   = ctx.triggered[0]["prop_id"].split(".")[0]
        collapsed = (store or {}).get("collapsed", False)
        if trigger in ("hdr-hamburger-btn", "sb-overlay"):
            nc = not collapsed
            return (
                "app-sidebar" if nc else "app-sidebar sidebar-open",
                {"display": "none"} if nc else {"display": "block"},
                {"collapsed": nc},
            )
        if trigger == "sb-collapse-btn":
            nc = not collapsed
            return (
                "app-sidebar sidebar-collapsed" if nc else "app-sidebar",
                {"display": "none"}, {"collapsed": nc},
            )
        raise PreventUpdate

    # ── 10. TOAST NOTIFICATIONS ───────────────────────────────────────────────
    @app.callback(
        Output("toast-container", "children"),
        Input("toast-store",      "data"),
        prevent_initial_call=True,
    )
    def show_toast(data):
        data = normalize_toast(data)
        if not data:
            return []
        t   = data["type"]
        msg = data["message"]
        action = data.get("action") or {}
        icons  = {"success": "fa-check-circle", "error": "fa-exclamation-circle",
                  "warning": "fa-exclamation-triangle", "info": "fa-info-circle"}
        colors = {"success": "#10b981", "error": "#ef4444",
                  "warning": "#f59e0b", "info": "#3b82f6"}

        body = [msg]
        duration = toast_duration_ms(msg, t)
        if action.get("kind") == "view_receipts" and action.get("receipt_ids"):
            ids = [str(i) for i in action["receipt_ids"] if i]
            if ids:
                label = "View Receipt" if len(ids) == 1 else f"View {len(ids)} Receipts"
                body = [
                    html.Div(msg, style={"marginBottom": "8px"}),
                    dbc.Button(
                        [html.I(className="fas fa-receipt me-2"), label],
                        id={"type": "toast-view-receipts", "ids": ",".join(ids)},
                        size="sm", color="light",
                        style={"fontWeight": "600", "fontSize": "12px"},
                    ),
                ]
                duration = 10000  # give the admin time to actually click it

        return dbc.Toast(
            body,
            id="toast",
            header=html.Div([
                html.I(className=f"fas {icons.get(t,'fa-info-circle')} me-2"),
                TOAST_TITLES.get(t, "Heads up"),
            ]),
            icon=t, duration=duration, is_open=True,
            style={"borderLeft": f"4px solid {colors.get(t,'#3b82f6')}"},
        )
 
    app.clientside_callback(
        """
        function(data) {
            if (!data) return window.dash_clientside.no_update;
            window.playEvaluationSound = window.playEvaluationSound || function(data) {
                const type = data.type || 'info';
                try {
                    const ctx = new (window.AudioContext || window.webkitAudioContext)();
                    if (ctx.state === 'suspended') ctx.resume();
                    const now = ctx.currentTime;

                    function tone(freq, dur, wave, start) {
                        const osc = ctx.createOscillator();
                        const gain = ctx.createGain();
                        osc.type = wave || 'sine';
                        osc.frequency.value = freq;
                        gain.gain.setValueAtTime(0.0001, start);
                        gain.gain.linearRampToValueAtTime(0.3, start + 0.01);
                        gain.gain.linearRampToValueAtTime(0.0001, start + dur);
                        osc.connect(gain);
                        gain.connect(ctx.destination);
                        osc.start(start);
                        osc.stop(start + dur + 0.05);
                    }

                    let t = now;
                    if (type === 'success') {
                        tone(523, 0.08, 'sine', t); t += 0.08;
                        tone(659, 0.08, 'sine', t); t += 0.08;
                        tone(784, 0.25, 'sine', t);
                    } else if (type === 'error') {
                        tone(180, 0.5, 'square', now);
                    } else if (type === 'warning' || type === 'alert') {
                        tone(1320, 0.1, 'sine', now);
                        tone(1320, 0.1, 'sine', now + 0.1);
                    } else if (type === 'info') {
                        tone(880, 0.15, 'sine', now);
                    } else {
                        tone(440, 0.5, 'sine', now);
                    }
                } catch (e) {
                    console.warn('Audio play failed', e);
                }
            };
            window.playEvaluationSound(data);

            if (data.type === 'success') {
                if (!window.confetti) {
                    var script = document.createElement('script');
                    script.src = 'https://cdn.jsdelivr.net/npm/canvas-confetti@1.6.0/dist/confetti.browser.min.js';
                    script.onload = function() {
                        window.confetti({particleCount: 300, spread: 120, origin: {y: 0.3}});
                    };
                    document.head.appendChild(script);
                } else {
                    window.confetti({particleCount: 300, spread: 120, origin: {y: 0.3}});
                }
            }

            return window.dash_clientside.no_update;
        }
        """,
        Output("toast-sound-trigger", "data"),
        Input("toast-store", "data"),
        prevent_initial_call=True,
    )

    app.clientside_callback(
        """
        function(data) {
            if (!data) return window.dash_clientside.no_update;
            if (!window.playEvaluationSound) {
                window.playEvaluationSound = function(data) {
                    const type = data.type || 'info';
                    try {
                        const ctx = new (window.AudioContext || window.webkitAudioContext)();
                        if (ctx.state === 'suspended') ctx.resume();
                        const now = ctx.currentTime;

                        function tone(freq, dur, wave, start) {
                            const osc = ctx.createOscillator();
                            const gain = ctx.createGain();
                            osc.type = wave || 'sine';
                            osc.frequency.value = freq;
                            gain.gain.setValueAtTime(0.0001, start);
                            gain.gain.linearRampToValueAtTime(0.3, start + 0.01);
                            gain.gain.linearRampToValueAtTime(0.0001, start + dur);
                            osc.connect(gain);
                            gain.connect(ctx.destination);
                            osc.start(start);
                            osc.stop(start + dur + 0.05);
                        }

                        let t = now;
                        if (type === 'success') {
                            tone(523, 0.08, 'sine', t); t += 0.08;
                            tone(659, 0.08, 'sine', t); t += 0.08;
                            tone(784, 0.25, 'sine', t);
                        } else if (type === 'error') {
                            tone(180, 0.5, 'square', now);
                        } else if (type === 'warning' || type === 'alert') {
                            tone(1320, 0.1, 'sine', now);
                            tone(1320, 0.1, 'sine', now + 0.1);
                        } else if (type === 'info') {
                            tone(880, 0.15, 'sine', now);
                        } else {
                            tone(440, 0.5, 'sine', now);
                        }
                    } catch (e) {
                        console.warn('Audio play failed', e);
                    }
                };
            }
            window.playEvaluationSound(data);
            return window.dash_clientside.no_update;
        }
        """,
        Output("evaluate-pass-sound-dummy", "children"),
        Input("evaluate-pass-sound-store", "data"),
        prevent_initial_call=True,
    )

    @app.callback(
        Output("toast-store", "data", allow_duplicate=True),
        Input("profile-action-trigger", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def _forward_profile_toast(data):
        if not data or "_toast" not in data:
            raise PreventUpdate
        return data["_toast"]

    @app.callback(
        Output("notifications-store", "data"),
        Output("toast-store", "data", allow_duplicate=True),
        Input("notifications-interval", "n_intervals"),
        Input("auth-store", "data"),
        State("notifications-store", "data"),
        prevent_initial_call="initial_duplicate",
    )
    def _load_notifications(n_intervals, auth, store):
        # Identity comes from the server session, NOT from auth-store: the
        # store is client-editable, and trusting its user_id let any visitor
        # read another user's notifications. `auth` is kept only to retrigger
        # this callback on login/logout.
        from app.security.audit_context import get_current_user_id as _uid
        uid = _uid()
        if not uid:
            return {"unread_count": 0, "items": []}, no_update
        try:
            from database.db_manager import db
            unread = db._execute(
                "SELECT COUNT(*) AS c FROM notifications WHERE user_id=:uid AND read=FALSE",
                {"uid": uid}, fetch_one=True
            )
            items = db._execute(
                """SELECT id, title, body, url, notification_type, created_at FROM notifications
                   WHERE user_id=:uid AND read=FALSE
                   ORDER BY created_at DESC LIMIT 20""",
                {"uid": uid}, fetch_all=True
            ) or []
            new_count = unread.get("c", 0) if unread else 0
            new_store = {"unread_count": new_count, "items": items}
            old_count = (store or {}).get("unread_count", 0)
            if n_intervals and new_count > old_count and items:
                # A failed notification send (push_service._report_problem) outranks
                # ordinary news: show it as a warning with the actual message.
                fresh = items[:max(new_count - old_count, 1)]
                problem = next((i for i in fresh if i.get("notification_type") == "push_error"), None)
                if problem:
                    toast = {"type": "warning", "message": f"⚠️ {problem.get('body') or problem.get('title')}"}
                    return new_store, toast
                latest = items[0]
                toast = {
                    "type": "info",
                    "message": f"🔔 {latest.get('title', 'New notification')}",
                }
                return new_store, toast
            return new_store, no_update
        except Exception as e:  # noqa: BLE001
            print(f"Notifications load error: {e}")
            return store or {"unread_count": 0, "items": []}, no_update

    @app.callback(
        Output("notifications-dropdown", "style"),
        Output("notifications-list", "children"),
        Input("notifications-btn", "n_clicks"),
        State("notifications-store", "data"),
        State("notifications-dropdown", "style"),
        prevent_initial_call=True,
    )
    @require_session
    def _toggle_notifications_dropdown(n_clicks, store, current_style):
        if not n_clicks:
            raise PreventUpdate
        visible = (current_style or {}).get("display") != "none"
        if visible:
            return {"display": "none"}, no_update
        items = (store or {}).get("items", [])
        children = []
        for item in items:
            children.append(
                html.Div(
                    html.A(
                        html.Div([
                            html.Div(item.get("title", ""), style={"fontWeight": "600", "fontSize": "13px"}),
                            html.Div(item.get("body", ""), style={"fontSize": "11px", "color": "#666", "marginTop": "2px"}),
                            html.Small(item.get("created_at", ""), style={"fontSize": "10px", "color": "#aaa"}),
                        ], style={"padding": "8px 10px", "borderRadius": "8px", "cursor": "pointer",
                                  "textDecoration": "none", "color": "inherit",
                                  "background": "#f8fafc"}),
                        href=item.get("url", "/dashboard/"),
                        id={"type": "notification-item", "notif_id": item["id"]},
                        n_clicks=0,
                    ),
                    style={"marginBottom": "4px"},
                )
            )
        if not children:
            children = [html.P("No unread notifications", className="text-muted text-center",
                                style={"fontSize": "12px", "padding": "12px 0"})]
        return (
            {"position": "fixed", "top": "68px", "right": "56px", "width": "340px",
             "maxHeight": "420px", "background": "#fff", "border": "1px solid #e2e8f0",
             "borderRadius": "12px", "boxShadow": "0 12px 40px rgba(0,0,0,0.15)",
             "zIndex": "9998", "display": "block", "overflow": "hidden"},
            children,
        )

    @app.callback(
        Output("notifications-dropdown", "style", allow_duplicate=True),
        Output("notifications-store", "data", allow_duplicate=True),
        Output("toast-store", "data", allow_duplicate=True),
        Input({"type": "notification-item", "notif_id": ALL}, "n_clicks"),
        State("auth-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def _mark_notification_read(n_clicks_list, auth):
        from app.security.audit_context import get_current_user_id as _uid
        uid = _uid()
        if not uid:
            raise PreventUpdate
        triggered = [c for c in n_clicks_list if c]
        if not triggered:
            raise PreventUpdate
        notif_id = triggered[0]
        try:
            from database.db_manager import db
            row = db._execute(
                "SELECT title FROM notifications WHERE id=:nid AND user_id=:uid AND read=FALSE",
                {"nid": notif_id, "uid": uid}, fetch_one=True
            )
            db._execute(
                "UPDATE notifications SET read=TRUE WHERE id=:nid AND user_id=:uid",
                {"nid": notif_id, "uid": uid}
            )
            unread = db._execute(
                "SELECT COUNT(*) AS c FROM notifications WHERE user_id=:uid AND read=FALSE",
                {"uid": uid}, fetch_one=True
            )
            new_count = unread.get("c", 0) if unread else 0
            items = db._execute(
                """SELECT id, title, body, url, created_at FROM notifications
                   WHERE user_id=:uid AND read=FALSE
                   ORDER BY created_at DESC LIMIT 20""",
                {"uid": uid}, fetch_all=True
            ) or []
            toast_data = {"type": "info", "message": f"Opened: {row['title'] if row else 'notification'}"}
            return ({"display": "none"}, {"unread_count": new_count, "items": items}, toast_data)
        except Exception as e:  # noqa: BLE001
            print(f"Mark read error: {e}")
            raise PreventUpdate

    @app.callback(
        Output("notifications-badge", "children"),
        Output("notifications-badge", "style"),
        Input("notifications-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def _update_badge(store):
        count = (store or {}).get("unread_count", 0)
        if count > 0:
            return str(count), {
                "position": "absolute", "top": "-6px", "right": "-8px",
                "background": "#ef4444", "color": "#fff", "fontSize": "10px",
                "fontWeight": "700", "width": "18px", "height": "18px",
                "borderRadius": "50%", "display": "flex",
                "alignItems": "center", "justifyContent": "center",
            }
        return "0", {"display": "none"}

    @app.callback(
        Output("notifications-store", "data", allow_duplicate=True),
        Input("notifications-mark-all", "n_clicks"),
        State("auth-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def _mark_all_read(n_clicks, auth):
        from app.security.audit_context import get_current_user_id as _uid
        uid = _uid()
        if not n_clicks or not uid:
            raise PreventUpdate
        try:
            from database.db_manager import db
            db._execute(
                "UPDATE notifications SET read=TRUE WHERE user_id=:uid AND read=FALSE",
                {"uid": uid}
            )
            return {"unread_count": 0, "items": []}
        except Exception as e:  # noqa: BLE001
            print(f"Mark all read error: {e}")
            raise PreventUpdate

    # ── 11. DRILL-BACK BUTTON ──────────────────────────────────────────────────
    @app.callback(
        Output("drill-back-btn", "style"),
        Input("drilldown-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def _toggle_drill_back(store):
        stack = (store or {}).get("stack") or []
        visible = len(stack) > 1
        return {"display": "block"} if visible else {"display": "none"}

    @app.callback(
        Output("drilldown-store", "data", allow_duplicate=True),
        Output("drill-content", "children", allow_duplicate=True),
        Output("drill-breadcrumb", "children", allow_duplicate=True),
        Output("kpi-row", "style", allow_duplicate=True),
        Input("drill-back-btn", "n_clicks"),
        State("drilldown-store", "data"),
        State("auth-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def _drill_back(n_clicks, store, auth):
        if not n_clicks:
            raise PreventUpdate
        store = store or {}
        stack = store.get("stack") or []
        if len(stack) <= 1:
            raise PreventUpdate
        from app.dash_apps.callbacks.drilldown_callbacks import _render_current
        from app.dash_apps.drilldown.state import navigate_back
        new_store = navigate_back(store, len(stack) - 2)
        hide_kpis = len(new_store.get("stack", [])) > 1
        try:
            content, bc, db_err = _render_current(new_store, auth)  # noqa: RUF059
        except Exception:  # noqa: BLE001
            content, bc, _db_err = html.Div("Error loading page."), [], "Error"
        kpi_style = {"display": "none"} if hide_kpis else {"display": "grid"}
        return new_store, content, bc, kpi_style

    # ── 12. RESET DRILL STACK ON PORTAL NAVIGATION ─────────────────────────
    # drilldown-store lives in app_shell with storage_type="session", so it
    # outlives route_page() rebuilding portal-content. Without this, a stack
    # pushed on one tab (e.g. Financials -> Fund Management) is still "active"
    # after switching to Dashboard. Keyed off portal-content-store, which
    # route_page() stamps with a fresh ts on every navigation, so this only
    # fires on real page rebuilds, never on in-page drill clicks.
    @app.callback(
        Output("drilldown-store", "data", allow_duplicate=True),
        Input("portal-content-store", "data"),
        State("drilldown-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def _reset_drill_on_navigation(content_store, drill_store):
        if not (content_store or {}).get("rendered"):
            raise PreventUpdate
        if len((drill_store or {}).get("stack") or []) <= 1:
            raise PreventUpdate
        from app.dash_apps.drilldown import state as nav_state
        return nav_state.initial_state(get_current_user_role(), get_current_society_id())

    # ── LANGUAGE SWITCHER ───────────────────────────────────────────────────
    # Clicking the globe toggle POSTs to /i18n/set-language (sets the eh_lang
    # cookie), remembers the choice in lang-store, and reloads so the shell
    # re-renders in the chosen language.
    app.clientside_callback(
        """
        function(n_clicks, current_lang) {
            if (!n_clicks) return window.dash_clientside.no_update;
            var next = (current_lang === 'en') ? 'hi' : 'en';
            try {
                fetch('/i18n/set-language?lang=' + next, {method: 'POST', credentials: 'same-origin'});
            } catch (e) {}
            try {
                document.cookie = 'eh_lang=' + next + '; path=/; max-age=31536000';
            } catch (e) {}
            window.location.reload();
            return window.dash_clientside.no_update;
        }
        """,
        Output("lang-store", "data"),
        Input("lang-toggle-btn", "n_clicks"),
        State("lang-store", "data"),
        prevent_initial_call=True,
    )

    # ── ACCESSIBILITY TOGGLE ────────────────────────────────────────────────
    # Clicking the A11y button cycles none → large → contrast → both → none,
    # persists to localStorage (eh-a11y) and applies the html class. The inline
    # script in shell_layout re-applies the class on every load, so a refresh
    # keeps the user's choice. No server round-trip is needed.
    app.clientside_callback(
        """
        function(n_clicks) {
            if (!n_clicks) return window.dash_clientside.no_update;
            var modes = ['none','large','contrast','both'];
            var cur = localStorage.getItem('eh-a11y') || 'none';
            var idx = modes.indexOf(cur);
            if (idx < 0) idx = 0;
            var next = modes[(idx + 1) % modes.length];
            localStorage.setItem('eh-a11y', next);
            var doc = document.documentElement;
            doc.classList.remove('large-text','high-contrast');
            if (next === 'large' || next === 'both') doc.classList.add('large-text');
            if (next === 'contrast' || next === 'both') doc.classList.add('high-contrast');
            return window.dash_clientside.no_update;
        }
        """,
        Output("lang-store", "data"),   # dummy output; real work is DOM + localStorage
        Input("a11y-toggle-btn", "n_clicks"),
        prevent_initial_call=True,
    )

    # ── PLAIN-LANGUAGE GLOSSARY ─────────────────────────────────────────────
    @app.callback(
        Output("glossary-modal", "is_open"),
        Input("glossary-toggle-btn", "n_clicks"),
        Input("close-glossary-modal", "n_clicks"),
        State("glossary-modal", "is_open"),
        prevent_initial_call=True,
    )
    def _toggle_glossary(open_click, close_click, is_open):
        return not (is_open or False)

    # ── OTP LOGIN (clientside) ──────────────────────────────────────────────
    app.clientside_callback(
        """
        function(n, email, cookie) {
            if (!n) return window.dash_clientside.no_update;
            var sid = null;
            try {
                var c = cookie || {};
                // cookie-store holds { society: {id: ...} } or similar; be tolerant.
                if (c && c.society && c.society.id) sid = c.society.id;
                else if (c && c.society_id) sid = c.society_id;
            } catch (e) {}
            var statusEl = document.getElementById('otp-send-status');
            fetch('/auth/otp-request', {
                method: 'POST', headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({ email: email || '', society_id: sid })
            })
            .then(function(r){ return r.json(); })
            .then(function(d){
                if (statusEl) {
                    statusEl.textContent = d.message || (d.success ? 'Code sent.' : 'Failed.');
                    statusEl.style.color = d.success ? '#17976e' : '#de5c52';
                    statusEl.style.display = 'block';
                }
            })
            .catch(function(){
                if (statusEl) {
                    statusEl.textContent = 'Could not reach the server.';
                    statusEl.style.color = '#de5c52';
                    statusEl.style.display = 'block';
                }
            });
            return window.dash_clientside.no_update;
        }
        """,
        Output("otp-send-status", "children", allow_duplicate=True),
        Input("otp-send-btn", "n_clicks"),
        State("otp-email", "value"),
        State("cookie-store", "data"),
        prevent_initial_call=True,
    )

    app.clientside_callback(
        """
        function(n, email, code, cookie) {
            if (!n) return window.dash_clientside.no_update;
            var sid = null;
            try {
                var c = cookie || {};
                if (c && c.society && c.society.id) sid = c.society.id;
                else if (c && c.society_id) sid = c.society_id;
            } catch (e) {}
            var statusEl = document.getElementById('otp-verify-status');
            fetch('/auth/otp-verify', {
                method: 'POST', headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({ email: email || '', otp: code || '', society_id: sid, portal: null })
            })
            .then(function(r){ return r.json(); })
            .then(function(d){
                if (d.success) {
                    // Persist the session like the password login does, then reload.
                    try { localStorage.setItem('auth-store', JSON.stringify({ access_token: d.access_token, refresh_token: d.refresh_token, user: d.user || {}, portal: d.portal, portals: d.portals || [] })); } catch (e) {}
                    window.location.reload();
                } else {
                    statusEl.textContent = d.message || 'Invalid code.';
                    statusEl.style.display = 'block';
                }
            })
            .catch(function(){
                statusEl.textContent = 'Could not reach the server.';
                statusEl.style.display = 'block';
            });
            return window.dash_clientside.no_update;
        }
        """,
        Output("otp-verify-status", "children", allow_duplicate=True),
        Input("otp-verify-btn", "n_clicks"),
        State("otp-email", "value"),
        State("otp-code", "value"),
        State("cookie-store", "data"),
        prevent_initial_call=True,
    )

    print("  ✓ Shell callbacks registered")