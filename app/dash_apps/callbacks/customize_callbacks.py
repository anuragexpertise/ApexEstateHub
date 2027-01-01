# app/dash_apps/callbacks/customize_callbacks.py
from __future__ import annotations

import json

import dash_bootstrap_components as dbc
from dash import Input, Output, State, clientside_callback, html, no_update
from dash.exceptions import PreventUpdate

from app.dash_apps.drilldown.loaders import _is_db_error
from app.dash_apps.pages.card_catalogue import (
    DEFAULT_LAYOUTS,
    KPI_CARDS,
    make_kpi_card,
)
from app.security.audit_context import (
    get_current_society_id,
    get_current_user_role,
)
from app.security.authorization import Cap
from app.security.guards import require_session
from app.security.service_guard import audit_event, require_action
from app.utils.ux_toasts import error_toast


def _kpi_ids_for_portal_tab(portal, tab):
    """Duplicate-safe KPI list for a given portal+tab."""
    try:
        from app.dash_apps.callbacks.customize_kpi_callbacks import (
            _KPI_PORTAL_ENTRIES,
            get_kpi_ids_for_portal_tab,
        )
    except Exception:  # noqa: BLE001
        return list(KPI_CARDS.keys())
 
    if not portal and not tab:
        return list(KPI_CARDS.keys())
    if portal and tab:
        ids = get_kpi_ids_for_portal_tab(portal, tab)
        return ids if ids else list(KPI_CARDS.keys())
    # portal only — union across all tabs
    seen: set = set()
    result: list = []
    for cid, p, _t, _ in _KPI_PORTAL_ENTRIES:
        if p == portal and cid in KPI_CARDS and cid not in seen:
            seen.add(cid)
            result.append(cid)
    return result if result else list(KPI_CARDS.keys())
 
 
def _layout_key(portal: str | None, tab: str | None) -> str:
    """DB key for Dashboard_settings to store a specific portal+tab layout."""
    p = portal or "all"
    t = tab    or "all"
    return f"dashboard_layout_{p}_{t}"


def _card_group(card_id: str) -> str:
    """Group shown on the palette card — make_kpi_card renders KPI_CARDS' own
    group as the card subtitle, so filtering must key on the same value or the
    dropdown offers groups the user cannot see on any card."""
    return KPI_CARDS.get(card_id, {}).get("group") or "Other"
 
 
_SORTABLE_JS = """
function initDnD(initSignal, pathname) {
    function getOrder() {
        var az = document.getElementById('dnd-active-zone');
        var pz = document.getElementById('dnd-palette-zone');
        if (!az || !pz) return null;
        return {
            active:    [].slice.call(az.querySelectorAll('[data-card-id]'))
                          .map(function(e){return e.getAttribute('data-card-id');}),
            available: [].slice.call(pz.querySelectorAll('[data-card-id]'))
                          .map(function(e){return e.getAttribute('data-card-id');})
        };
    }
    function pushOrder() {
        var order = getOrder(); if (!order) return;
        var inp = document.getElementById('dnd-order-capture');
        if (inp) {
            var setter = Object.getOwnPropertyDescriptor(
                window.HTMLInputElement.prototype,'value').set;
            setter.call(inp, JSON.stringify(order));
            inp.dispatchEvent(new Event('input', {bubbles:true}));
            inp.dispatchEvent(new Event('change',{bubbles:true}));
        }
        var badge = document.getElementById('active-count-badge');
        if (badge) {
            var n = order.active.length;
            badge.textContent = n + ' active';
        }
    }
    function initSortable() {
        var az = document.getElementById('dnd-active-zone');
        var pz = document.getElementById('dnd-palette-zone');
        if (!az || !pz) { setTimeout(initSortable, 300); return; }
        if (az._si) { try{az._si.destroy();}catch(e){} az._si=null; }
        if (pz._si) { try{pz._si.destroy();}catch(e){} pz._si=null; }
        var shared = {
            group:{name:'kpi-dnd',pull:true,put:true}, animation:200,
            handle:'.dnd-handle', ghostClass:'dnd-ghost',
            chosenClass:'dnd-chosen', dragClass:'dnd-drag'
        };
        az._si = Sortable.create(az, Object.assign({},shared,{
            onAdd:function(evt){
                // The palette also lists active cards: do not let the same one in twice.
                var id = evt.item.getAttribute('data-card-id');
                if(az.querySelectorAll('[data-card-id="'+id+'"]').length > 1){
                    evt.from.appendChild(evt.item);
                }
                pushOrder();
            },
            onRemove:pushOrder, onSort:pushOrder
        }));
        pz._si = Sortable.create(pz, Object.assign({},shared,{
            onAdd:pushOrder, onRemove:pushOrder, onSort:pushOrder
        }));
        pushOrder();
    }
    function boot() {
        if (typeof Sortable !== 'undefined') { setTimeout(initSortable,100); return; }
        if (window._sortableLoading) { setTimeout(boot,200); return; }
        window._sortableLoading = true;
        var s = document.createElement('script');
        s.src = 'https://cdn.jsdelivr.net/npm/sortablejs@1.15.0/Sortable.min.js';
        s.onload = function(){ window._sortableLoading=false; initSortable(); };
        document.head.appendChild(s);
    }
    if (!window._dndMO) {
        window._dndMO = new MutationObserver(function(){
            var az = document.getElementById('dnd-active-zone');
            if (az && !az._si && typeof Sortable !== 'undefined') initSortable();
        });
        window._dndMO.observe(document.body,{childList:true,subtree:true});
    }
    boot();
    return window.dash_clientside.no_update;
}
"""
 
 
def register_customize_callbacks(app):
 
    # ── SortableJS boot ──────────────────────────────────────────────────────
    clientside_callback(
        _SORTABLE_JS,
        Output("dnd-init-dummy", "style"),
        Input("dnd-init-dummy",  "children"),
        Input("url",             "pathname"),
        prevent_initial_call=True,
    )
 
    # ── Capture DnD order → store ────────────────────────────────────────────
    @app.callback(
        Output("dnd-layout-store", "data"),
        Input("dnd-order-capture", "value"),
        prevent_initial_call=True,
    )
    @require_session
    def capture_order(value):
        if not value:
            return no_update
        try:
            data = json.loads(value)
            if "active" in data and "available" in data:
                return data
        except Exception as e:  # noqa: BLE001
            print(f"capture_order parse error: {e}")
        return no_update
 
    # ── Tab options cascade from portal ──────────────────────────────────────
    @app.callback(
        Output("layout-tab-select", "options"),
        Input("layout-portal-select", "value"),
        prevent_initial_call=False,
    )
    @require_session
    def layout_tab_options(portal):
        if not portal:  # the hidden stand-in on every page other than Customize
            raise PreventUpdate
        try:
            from app.dash_apps.callbacks.customize_kpi_callbacks import (
                get_tabs_for_portal,
            )
            return [{"label": t.replace("_", " ").title(), "value": t}
                    for t in get_tabs_for_portal(portal)]
        except Exception:  # noqa: BLE001
            return []

    @app.callback(
        Output("layout-tab-select", "value"),
        Input("layout-portal-select", "value"),
        prevent_initial_call=False,
    )
    @require_session
    def layout_tab_reset(portal):
        if not portal:  # the hidden stand-in on every page other than Customize
            raise PreventUpdate
        try:
            from app.dash_apps.callbacks.customize_kpi_callbacks import (
                get_tabs_for_portal,
            )
            tabs = get_tabs_for_portal(portal)
            return tabs[0] if tabs else None
        except Exception:  # noqa: BLE001
            return None

    # ── Load palette + saved active zone when portal/tab changes ─────────────
    @app.callback(
        Output("dnd-active-zone",    "children"),
        Output("dnd-palette-zone",   "children"),
        Output("dnd-layout-store",   "data",       allow_duplicate=True),
        Output("active-count-badge", "children"),
        Output("dnd-init-dummy",     "children"),
        Output("layout-group-filter", "options"),
        Input("portal-content",      "children"),      # fires when Customize page renders
        Input("layout-portal-select","value"),
        Input("layout-tab-select",   "value"),
        State("auth-store",          "data"),
        prevent_initial_call="initial_duplicate",
    )
    @require_session
    def load_layout(_dummy_id, portal, tab, auth_data):
        if not portal or not tab:  # not on the Customize page
            raise PreventUpdate
        society_id = get_current_society_id()
        role       = get_current_user_role() or 'admin'

        # ── Palette: all KPIs for this portal+tab ─────────────────────────
        palette_ids = _kpi_ids_for_portal_tab(portal, tab)
        group_options = [{"label": g, "value": g} for g in sorted({
            _card_group(cid) for cid in palette_ids
        })]

        # ── Active zone: load saved layout for this portal+tab ────────────
        # Default active KPIs for this portal+tab come from DEFAULT_LAYOUTS
        # — the same single source of truth the live dashboards render from,
        # so the Customize editor's default matches what actually displays.
        default_active = list(
            DEFAULT_LAYOUTS.get(portal or role, {}).get(tab, [])
        ) or palette_ids[:4]

        saved_active: list[str] = []
        if society_id and portal and tab:
            key = _layout_key(portal, tab)
            try:
                from database.db_manager import db
                row = db._execute(
                    "SELECT value FROM Dashboard_settings "
                    "WHERE society_id=%s AND key=%s",
                    (society_id, key), fetch_one=True,
                )
                if row and row.get("value"):
                    parsed = json.loads(row["value"])
                    saved_active = list(dict.fromkeys(
                        c for c in parsed.get("active", []) if c in KPI_CARDS))
            except Exception as e:  # noqa: BLE001
                print(f"load_layout DB error: {e}")

        active_ids    = saved_active if saved_active else default_active
        # The store keeps the FULL palette: it is what save_layout persists,
        # so a filtered/searched palette must never shrink the saved record.

        values    = _fetch_kpi_values(society_id, set(active_ids) | set(palette_ids))
        layout    = {"active": active_ids, "available": list(palette_ids)}
        badge_txt = f"{len(active_ids)} active"
        signal    = (f"loaded-{len(active_ids)}-"
                     f"{portal or 'all'}-{tab or 'all'}")

        active_cards = [make_kpi_card(c, values.get(c, "—"))
                        for c in active_ids]
        palette_cards = [make_kpi_card(c, values.get(c, "—"))
                         for c in palette_ids]

        if not active_cards:
            active_cards = [html.Div(
                [html.I(className="fas fa-arrow-down me-2"),
                 "Drag KPI cards here from the palette below"],
                style={"color": "#ccc", "fontSize": "13px",
                       "textAlign": "center", "padding": "30px"},
            )]
        if not palette_cards:
            palette_cards = [html.Div(
                "All KPIs are already in the active zone",
                style={"color": "#aaa", "fontSize": "12px",
                       "textAlign": "center", "padding": "20px"},
            )]

        return (active_cards, palette_cards, layout, badge_txt, signal, group_options)

    # ── Palette search / group filter: renders the palette only ──────────────
    # Kept out of load_layout so typing never re-runs the saved-layout DB read
    # or rebuilds the active zone.
    @app.callback(
        Output("dnd-palette-zone", "children", allow_duplicate=True),
        Input("layout-portal-select", "value"),
        Input("layout-tab-select",    "value"),
        Input("layout-palette-search","value"),
        Input("layout-group-filter",  "value"),
        State("auth-store",           "data"),
        prevent_initial_call=True,
    )
    @require_session
    def filter_palette(portal, tab, palette_search, group_filter, auth_data):
        if not portal or not tab:
            raise PreventUpdate
        palette_ids = _kpi_ids_for_portal_tab(portal, tab)
        needle      = (palette_search or "").strip().lower()
        selected    = group_filter or ""

        matches = [
            cid for cid in palette_ids
            if (not selected or _card_group(cid) == selected)
            and (not needle or needle in " ".join(str(part) for part in (
                cid, KPI_CARDS.get(cid, {}).get("title", ""),
                KPI_CARDS.get(cid, {}).get("group", ""), tab,
            )).lower())
        ]

        if not matches:
            message = ("No cards match your search or filter" if (needle or selected)
                       else "All KPIs are already in the active zone")
            return html.Div(
                message,
                style={"color": "#aaa", "fontSize": "12px",
                       "textAlign": "center", "padding": "20px"},
            )

        values = _fetch_kpi_values(
            get_current_society_id(), set(matches),
        )
        return [make_kpi_card(c, values.get(c, "—")) for c in matches]

    # ── Reset the group filter whenever the portal/tab context changes ───────
    @app.callback(
        Output("layout-group-filter", "value", allow_duplicate=True),
        Input("layout-portal-select", "value"),
        Input("layout-tab-select",    "value"),
        prevent_initial_call=True,
    )
    @require_session
    def reset_group_filter(portal, tab):
        return None

    # ── Save layout per portal+tab ────────────────────────────────────────────
    @app.callback(
        Output("layout-status-msg", "children"),
        Output("toast-store", "data", allow_duplicate=True),
        Input("save-layout-btn",    "n_clicks"),
        State("dnd-layout-store",   "data"),
        State("auth-store",         "data"),
        State("layout-portal-select","value"),
        State("layout-tab-select",  "value"),
        prevent_initial_call=True,
    )
    @require_session
    def save_layout(n_clicks, layout_data, auth_data, portal, tab):
        if not n_clicks:
            return no_update, no_update
        try:
            from database.db_manager import db
            sid = get_current_society_id()
            if not sid:
                return (no_update,
                        {"type": "error", "message": "No society selected"})
            key = _layout_key(portal, tab)
            _upsert_layout(db, sid, key, json.dumps(layout_data or {}))
            label = (f"{portal or 'all'} / {tab or 'all'}").title()
            return (
                dbc.Alert(
                    [html.I(className="fas fa-check-circle me-2"),
                     f"Layout saved for {label}"],
                    color="success", dismissable=True, duration=4000,
                    className="py-2",
                ),
                {"type": "success",
                 "message": f"Layout saved for {label}"},
            )
        except Exception as e:  # noqa: BLE001
            return (no_update,
                    {"type": "error", "message": f"Save failed: {e}"})
 
    # ── Reset to portal+tab default ───────────────────────────────────────────
    @app.callback(
        Output("dnd-active-zone",    "children",   allow_duplicate=True),
        Output("dnd-palette-zone",   "children",   allow_duplicate=True),
        Output("dnd-layout-store",   "data",       allow_duplicate=True),
        Output("active-count-badge", "children",   allow_duplicate=True),
        Output("toast-store",        "data",       allow_duplicate=True),
        Input("reset-layout-btn",    "n_clicks"),
        State("auth-store",          "data"),
        State("layout-portal-select","value"),
        State("layout-tab-select",   "value"),
        prevent_initial_call=True,
    )
    @require_session
    def reset_layout(n_clicks, auth_data, portal, tab):
        if not n_clicks:
            return no_update, no_update, no_update, no_update, no_update
 
        role   = get_current_user_role() or 'admin'
        sid    = get_current_society_id()
        palette_ids = _kpi_ids_for_portal_tab(portal, tab)
 
        # Default active KPIs for this portal+tab come from DEFAULT_LAYOUTS
        # — the same single source of truth the live dashboards render from,
        # so the Customize editor's default matches what actually displays.
        default_active = list(
            DEFAULT_LAYOUTS.get(portal or role, {}).get(tab, [])
        ) or palette_ids[:4]
        active_ids    = default_active
        available_ids = list(palette_ids)
        values        = _fetch_kpi_values(sid, set(active_ids) | set(available_ids))
        layout        = {"active": active_ids, "available": available_ids}
 
        return (
            [make_kpi_card(c, values.get(c, "—")) for c in active_ids],
            [make_kpi_card(c, values.get(c, "—")) for c in available_ids],
            layout,
            f"{len(active_ids)} active",
            {"type": "info", "message": "Layout reset to default"},
        )
 
    # ── Integrate SQL → DB ────────────────────────────────────────────────────
    @app.callback(
        Output("kpi-integrate-result", "children"),
        Input("kpi-integrate-sql-btn", "n_clicks"),
        State("customize-kpi-sql",     "value"),
        State("customize-kpi-select",  "value"),
        State("auth-store",            "data"),
        prevent_initial_call=True,
    )
    @require_session
    @require_action(Cap.PLATFORM_SQL_INSPECT, "platform_console",
                    on_deny=lambda d: dbc.Alert("Unauthorized: Master role required.", color="danger",
                                                className="mt-2", style={"fontSize": "12px"}))
    def integrate_kpi_sql(n_clicks, sql_text, kpi_id, auth_data):
        if not n_clicks or not (sql_text or "").strip():
            return no_update
        # Server-session role, never the browser's auth-store (RWA3 §3.1). This
        # callback WRITES arbitrary SQL, so it must hold even in shadow mode.
        if get_current_user_role() != "master":
            return dbc.Alert("Unauthorized: Master role required.", color="danger", className="mt-2", style={"fontSize": "12px"})
        audit_event("platform.sql.integrate", "platform_console", f"kpi_integrate:{kpi_id}",
                    after={"sql": sql_text.strip()[:2000]}, permission_used=Cap.PLATFORM_SQL_INSPECT)

        sql_upper = sql_text.upper()
        if "DELETE " in sql_upper or "DROP " in sql_upper:  # noqa: SIM102
            if "-- DELETE THIS SOCIETY" not in sql_upper:
                return dbc.Alert(
                    "Destructive query detected. Append '-- DELETE THIS SOCIETY' to confirm.",
                    color="danger", className="mt-2 py-2", style={"fontSize": "12px"}
                )
        import time

        from app.services.regime_rules_admin import is_protected_rule_sql
        from database.db_manager import db

        # Legal-regime rule tables are edited through Master -> AOA Rule Editor (validated, effective-dated,
        # audited). A raw write here would skip all three, so it is refused. This is not a security boundary.
        _hit = is_protected_rule_sql(sql_text)
        if _hit:
            return dbc.Alert(
                f"'{_hit}' is a legal-regime rule table. Change it from Master → AOA Rule Editor so the change "
                "is validated, dated and audited.", color="danger", className="mt-2 py-2", style={"fontSize": "12px"})

        get_current_society_id()
        sql = sql_text.strip()
 
        t0 = time.perf_counter()
        try:
            db._execute(sql, (), fetch_one=False)
            elapsed = (time.perf_counter() - t0) * 1000
            return dbc.Alert(
                [html.I(className="fas fa-check-circle me-2"),
                 html.Strong("Integrated successfully."),
                 html.Small(f"  ({elapsed:.1f} ms)",
                            style={"color": "#888"})],
                color="success", className="mt-2 py-2",
                style={"fontSize": "12px"},
            )
        except Exception as e:  # noqa: BLE001
            elapsed = (time.perf_counter() - t0) * 1000
            return dbc.Alert(
                [html.I(className="fas fa-times-circle me-2"),
                 html.Strong("Unable to run this query. "),
                 html.Code(error_toast(e, "Please check the query and try again.")["message"],
                           style={"fontSize": "11px",
                                  "whiteSpace": "pre-wrap"}),
                 html.Br(),
                 html.Small(f"({elapsed:.1f} ms)",
                            style={"color": "#888"})],
                color="danger", className="mt-2 py-2",
                style={"fontSize": "12px"},
            )
 
    print("✓ Customize callbacks registered")
 
 
# ── Helpers ───────────────────────────────────────────────────────────────────
 
def _fetch_kpi_values(society_id, needed_ids=None) -> dict:
    """
    Fetch display values for KPI cards on the Customize page.

    needed_ids: optional iterable of card_ids actually shown (active +
    palette for the current portal/tab). Previously this ran one DB query
    per card for EVERY card in the entire KPI_CARDS registry (70+ queries)
    on every Customize tab load, even though only a dozen or so of those
    values were ever displayed. Now it only fetches what's needed, reuses
    the same in-memory KPI cache the live dashboards use (keyed per
    society, role-agnostic since Customize is admin/master-only and shows
    unscoped values), and fetches every cache miss in a single batched
    round trip instead of one query per card.
    """
    if not society_id:
        return {}

    from app.dash_apps.callbacks.card_catalogue_callbacks import (
        _cache_key,
        _get_cached,
        _set_cached,
        format_kpi_value,
    )
    from database.db_manager import db

    card_ids = list(needed_ids) if needed_ids is not None else list(KPI_CARDS.keys())

    values: dict = {}
    pending = []  # (card_id, query, params, fmt, ckey)

    for card_id in card_ids:
        cfg = KPI_CARDS.get(card_id)
        if not cfg:
            continue
        query = cfg.get("query")
        if not query:
            continue
        fmt = cfg.get("format", "number")

        ckey = _cache_key(society_id, "customize", card_id)
        cached = _get_cached(ckey)
        if cached is not None:
            values[card_id] = cached
            continue

        n_params = cfg.get("params", 0)
        params = () if n_params == 0 else tuple(society_id for _ in range(n_params))
        pending.append((card_id, query, params, fmt, ckey))

    if pending:
        select_parts = []
        batch_params: list = []
        # Cast every branch to ::text — same reasoning as the batch builder
        # in card_catalogue_callbacks.py's refresh_kpi_values: cards return
        # mixed underlying types (NUMERIC vs DATE, etc.) and Postgres
        # requires one common type across all UNION branches.
        for slot, (card_id, query, params, fmt, ckey) in enumerate(pending):
            select_parts.append(f"SELECT {slot} AS slot, ({query.strip().rstrip(';')})::text AS v")
            batch_params.extend(params)

        batch_sql = " UNION ALL ".join(select_parts)
        batch_net_error = False
        try:
            rows = db._execute(batch_sql, tuple(batch_params), fetch_all=True)
            value_by_slot = {r["slot"]: r.get("v") for r in (rows or [])}
            for slot, (card_id, query, params, fmt, ckey) in enumerate(pending):
                raw = value_by_slot.get(slot)
                value = format_kpi_value(raw, fmt)
                _set_cached(ckey, value)
                values[card_id] = value
        except Exception as exc:  # noqa: BLE001
            batch_net_error = _is_db_error(exc)
            print(f"KPI batch value error, falling back per-card: {exc}")
            for card_id, query, params, fmt, ckey in pending:
                if batch_net_error:
                    cached = _get_cached(ckey)
                    if cached is not None:
                        values[card_id] = cached
                    else:
                        values[card_id] = "Network unreachable"
                    continue
                try:
                    row = db._execute(query, params, fetch_one=True)
                    raw = (row or {}).get("v")
                    value = format_kpi_value(raw, fmt)
                    _set_cached(ckey, value)
                    values[card_id] = value
                except Exception as e:  # noqa: BLE001
                    if _is_db_error(e):
                        cached = _get_cached(ckey)
                        if cached is not None:
                            values[card_id] = cached
                        else:
                            values[card_id] = "Network unreachable"
                    else:
                        print(f"KPI value error [{card_id}]: {e}")
                        values[card_id] = "ERR"

    return values
 
 
def _upsert_layout(db, society_id: int, key: str, value_json: str) -> None:
    db._execute(
        """INSERT INTO Dashboard_settings (society_id, key, value)
           VALUES (%s, %s, %s)
           ON CONFLICT (society_id, key)
           DO UPDATE SET value = EXCLUDED.value""",
        (society_id, key, value_json),
    )
 