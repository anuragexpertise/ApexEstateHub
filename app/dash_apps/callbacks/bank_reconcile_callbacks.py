# app/dash_apps/callbacks/bank_reconcile_callbacks.py
"""
Bank Statement Reconciliation — Excel Upload + Per-Row Reconcile
======================================================================
Adds two things to the Admin portal:

  1. A "Bulk Reconcile" button next to "New" on list_receipts /
     list_expenses (see renderers.py), opening a modal to upload a bank
     statement (Excel) against that list. Uses the same
     upload/template-download shape as bulk_enroll_callbacks.py.

  2. A per-row "Reconcile" button (list-reconcile) on any unreconciled
     receipt/expense row, opening a small picker modal of candidate
     bank_statement_lines for that specific row (same amount, still
     unmatched, within a date window) — or a "mark reconciled manually"
     fallback when no bank line exists yet.

STATEMENT FILE CONTRACT (header row required, case-insensitive):

    txn_date* , description* , debit , credit , reference_no , balance

  * txn_date and description are required on every row; exactly one of
    debit/credit must be present per row (credit = money in, matched
    against receipts; debit = money out, matched against expenses).
    reference_no and balance are optional. Extra columns are ignored.

MATCHING (run once per uploaded row, against unreconciled rows only —
no mode filter, all payment modes are eligible):

  - WHICH ACCOUNT: the admin picks the bank account the statement was drawn
    from. Candidates are then restricted to rows whose own money actually
    landed in that account (resolved from the posted Dr/Cr bank leg of the
    receipt/expense, via fund_bank_account_map for anything routed there).
    A row whose landing account cannot be determined is NOT excluded —
    unknown is treated as "any", so a society that never configures a
    second account reconciles exactly as it did before this existed.
  - EXACT (auto-confirmed): same amount, within +/-3 days, AND
    reference_no is a substring of the row's cheque_no or
    transaction_id. A reference match is mandatory for auto-confirm —
    an amount-only match, however unique, is never auto-confirmed.
  - FUZZY (left for review): same amount, within +/-7 days, no
    reference match (or no reference_no supplied at all). Surfaced as
    a candidate in the per-row Reconcile picker, never auto-applied.
  - No candidates within the window: line stays unmatched in
    bank_statement_lines, reported in the upload result summary.

Everything here is scoped server-side via audit_context
(get_current_society_id/get_current_user_role/get_current_user_id) —
never from the client-editable auth-store — matching the security
posture already established in bulk_enroll_callbacks.py.
"""
from __future__ import annotations

import base64
import io
import uuid
from datetime import timedelta
from decimal import Decimal

import dash_bootstrap_components as dbc
import pandas as pd
from dash import ALL, Input, Output, State, ctx, dcc, html, no_update
from dash.exceptions import PreventUpdate

from app.dash_apps.callbacks.card_catalogue_callbacks import invalidate_kpi_cache
from app.security.audit_context import (
    get_current_society_id,
    get_current_user_id,
    get_current_user_role,
)
from app.security.authorization import Cap
from app.security.guards import require_session
from app.security.service_guard import require_action
from app.utils.ux_toasts import error_toast
from database.db_manager import db
from database.money import (  # noqa: F401  (Plan v4 C.9: rupee amounts are Decimal)
    D,
    money,
    rupee,
)

# Defense-in-depth cap — same reasoning as bulk_enroll_callbacks.py's
# MAX_BULK_ROWS: a huge statement file shouldn't trigger unbounded inserts.
MAX_STATEMENT_ROWS = 2000

DATE_WINDOW_EXACT = timedelta(days=3)
DATE_WINDOW_FUZZY = timedelta(days=7)

TEMPLATE_COLUMNS = ["Date", "Description", "RefNo", "Debit", "Credit", "Balance"]

_ENTITY_LABELS = {"receipts": "Receipts", "expenses": "Expenses"}

# Which side of the double entry the CASH/BANK leg sits on for each entity.
# A receipt is Dr bank / Cr income, an expense is Dr expense / Cr bank (see
# fn_save_receipt and fn_save_expense), so the bank leg is the opposite side
# in each case. Used to work out which physical account a given
# receipt/expense's money actually landed in.
_BANK_LEG_SIDE = {"receipts": "Dr", "expenses": "Cr"}


# ══════════════════════════════════════════════════════════════════════════════
# BANK ACCOUNT RESOLUTION
# ══════════════════════════════════════════════════════════════════════════════

def get_primary_bank_account_id(sid) -> int | None:
    """The society's primary bank account (societies.primary_bank_account_id)."""
    row = db.execute(
        "SELECT primary_bank_account_id FROM societies WHERE id=%s",
        (sid,), fetch_one=True,
    )
    return row.get("primary_bank_account_id") if row else None


def get_bank_account_options(sid) -> list[dict]:
    """Every bank/cash account this society can hold a statement for, with
    the primary one first so it is the sensible default. A statement with
    no account chosen is treated as the primary one."""
    primary = get_primary_bank_account_id(sid)
    rows = db.execute(
        """SELECT id, name, tab_name FROM accounts
           WHERE society_id=%s AND drcr_account='Dr'
             AND (tab_name IN ('BkAc','SBI','ICICI','CiH') OR name ILIKE ANY(ARRAY['%%bank%%','%%cash%%']))
           ORDER BY (id=%s) DESC, id""",
        (sid, primary), fetch_all=True,
    ) or []
    return [
        {"id": r["id"], "name": r["name"],
         "is_primary": r["id"] == primary}
        for r in rows
    ]


def _landing_bank_accounts(entity: str, sid: int, row_ids: list[int]) -> dict[int, int | None]:
    """
    Map receipt/expense id -> the bank account its money actually landed in.

    Resolved from the posted bank leg rather than from any denormalised
    column on receipts/expenses (neither table carries one, and adding it
    would mean touching every writer). Returns None for rows with no
    discoverable bank leg — a cash-mode receipt, a still-pending receipt, or
    one written before the mapping existed. Callers MUST treat None as
    "unknown, don't exclude", never as "belongs to the primary account":
    guessing there would silently drop valid matches.
    """
    if not row_ids:
        return {}
    side = _BANK_LEG_SIDE.get(entity)
    if not side:
        return {}
    rows = db.execute(
        """SELECT source_id, acc_id FROM transactions
            WHERE society_id=%s AND source_table=%s AND source_id = ANY(%s)
              AND entry_side=%s AND mode <> 'cash' AND status='paid'
            ORDER BY id ASC""",
        (sid, entity, list(row_ids), side), fetch_all=True,
    ) or []
    out: dict[int, int | None] = {rid: None for rid in row_ids}
    for r in rows:
        # First leg wins: a split payment (see fn_apply_apartment_dues_fifo_core
        # after the per-account bank split) legitimately has more than one, and
        # the first is the one the statement line would correspond to.
        if out.get(r["source_id"]) is None:
            out[r["source_id"]] = r["acc_id"]
    return out


def _filter_candidates_by_account(entity: str, sid: int, statement_bank_acc: int | None,
                                  candidates: list[dict]) -> list[dict]:
    """
    Drop candidates whose money provably landed in a DIFFERENT bank account
    than the statement being uploaded.

    Only applies when the admin actually chose an account. Rows whose
    landing account can't be determined are kept — the pre-2026-09 behaviour
    was to consider every same-amount row, and narrowing that on a guess
    would lose matches that used to be found.
    """
    if not statement_bank_acc or not candidates:
        return candidates
    landing = _landing_bank_accounts(entity, sid, [c["id"] for c in candidates])
    kept = [c for c in candidates if landing.get(c["id"]) in (None, statement_bank_acc)]
    return kept or candidates  # never filter down to nothing silently


# ══════════════════════════════════════════════════════════════════════════════
# STATEMENT PARSER (Excel)
# ══════════════════════════════════════════════════════════════════════════════

def _parse_statement(contents: str, filename: str) -> pd.DataFrame:
    """
    Decode a dcc.Upload `contents` data URI into a normalised DataFrame:
    lowercase columns, txn_date as a Python date, debit/credit/balance as
    floats (NaN where blank). Raises ValueError with a user-facing message
    on a bad/incomplete file.
    """
    _content_type, content_string = contents.split(",", 1)
    decoded = base64.b64decode(content_string)

    name = (filename or "").lower()
    if name.endswith((".xlsx", ".xls")):
        df = pd.read_excel(io.BytesIO(decoded), header=None)
    else:
        raise ValueError("Only Excel (.xlsx, .xls) files are supported.")

    # Find the header row by looking for expected column names
    header_row = None
    for i, row in df.iterrows():
        row_vals = [str(v).strip().lower() for v in row.values if pd.notna(v)]
        if any(v in ("txn_date", "date", "description", "refno", "reference_no", "debit", "credit", "balance") for v in row_vals):
            header_row = i
            break

    if header_row is None:
        raise ValueError("Could not find header row with expected columns (txn_date, description, debit, credit, reference_no, balance)")

    # Set the header row as column names and slice data below it
    df.columns = [str(c).strip().lower() for c in df.iloc[header_row]]
    df = df.iloc[header_row + 1:].reset_index(drop=True)

    # Accept both old and new column names
    col_map = {
        "date": "txn_date",
        "refno": "reference_no",
        "ref no": "reference_no",
    }
    df.columns = [col_map.get(c, c) for c in df.columns]

    missing_required = [c for c in ("txn_date", "description") if c not in df.columns]
    if missing_required:
        raise ValueError(f"Missing required column(s): {', '.join(missing_required)}")
    if not ({"debit", "credit"} & set(df.columns)):
        raise ValueError("File must have at least one of: debit, credit")

    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        df["txn_date"] = pd.to_datetime(df["txn_date"], dayfirst=True, errors="coerce")
    for col in ("debit", "credit", "balance"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        else:
            df[col] = None

    if "reference_no" not in df.columns:
        df["reference_no"] = None

    df = df.dropna(subset=["txn_date"])
    df = df[df["debit"].notna() | df["credit"].notna()]
    return df


# ══════════════════════════════════════════════════════════════════════════════
# MATCHING + INSERT
# ══════════════════════════════════════════════════════════════════════════════

def _match_and_insert(df: pd.DataFrame, entity: str, sid: int, uploaded_by: int,
                      bank_acc_id: int | None = None, tracker=None) -> dict:
    """
    entity: 'receipts' or 'expenses'. Inserts one bank_statement_lines row
    per statement row, auto-confirming exact matches. bank_acc_id is the
    account the statement was drawn from (None = the society's primary
    account, i.e. the historical behaviour). Returns
    {"exact": n, "fuzzy": n, "unmatched": n}.
    """
    amount_col = "credit" if entity == "receipts" else "debit"
    date_col = "receipt_date" if entity == "receipts" else "expense_date"

    batch_id = str(uuid.uuid4())
    exact = fuzzy = unmatched = 0

    total = len(df)
    every = max(total // 50, 1)     # about 50 progress writes however long the statement is
    for pos, (_, row) in enumerate(df.iterrows()):
        if tracker is not None and pos % every == 0:
            tracker.step(int(pos / total * 100), f"Matching line {pos + 1} of {total}")
        amount = row.get(amount_col)
        if pd.isna(amount):
            continue  # this row belongs to the other side of the statement

        txn_date = row["txn_date"].date()
        ref_no = str(row.get("reference_no") or "").strip()
        ref_no = "" if ref_no.lower() == "nan" else ref_no

        # No mode filter — every payment mode is eligible for reconciliation.
        candidates = db.execute(
            f"""SELECT id, {date_col} AS d, cheque_no, transaction_id
                FROM {entity}
                WHERE society_id=%s AND amount=%s AND reconciled_at IS NULL
                  AND {date_col} BETWEEN %s AND %s
                ORDER BY ABS({date_col} - %s::date) ASC""",
            (
                sid, D(amount),
                txn_date - DATE_WINDOW_FUZZY, txn_date + DATE_WINDOW_FUZZY,
                txn_date,
            ),
            fetch_all=True,
        ) or []

        # ...but only against rows whose money actually landed in the account
        # this statement was drawn from. Without this, uploading the ICICI
        # statement would happily auto-reconcile an SBI receipt of the same
        # amount, and the two accounts' balances would then disagree with the
        # bank in a way nothing in the app could explain.
        candidates = _filter_candidates_by_account(entity, sid, bank_acc_id, candidates)

        # A reference match is mandatory for auto-confirm — an amount-only
        # hit, however unique, always falls through to manual review.
        exact_hit = None
        if ref_no:
            for c in candidates:
                within_exact = abs((c["d"] - txn_date).days) <= DATE_WINDOW_EXACT.days
                ref_hit = ref_no in (c["cheque_no"] or "") or ref_no in (c["transaction_id"] or "")
                if within_exact and ref_hit:
                    exact_hit = c
                    break

        debit_val = None if pd.isna(row.get("debit")) else money(row.get("debit"))
        credit_val = None if pd.isna(row.get("credit")) else money(row.get("credit"))
        balance_val = None if pd.isna(row.get("balance")) else money(row.get("balance"))

        line_r = db.execute(
            """INSERT INTO bank_statement_lines
               (society_id, txn_date, description, debit, credit, reference_no, balance,
                batch_id, bank_acc_id, uploaded_by)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (
                sid, txn_date, row.get("description"), debit_val, credit_val,
                ref_no or None, balance_val, batch_id, bank_acc_id, uploaded_by,
            ),
            fetch_one=True,
        )
        line_id = line_r["id"]

        if exact_hit:
            db.execute(
                f"""UPDATE {entity} SET reconciled_at=NOW(), reconciled_by=%s,
                    bank_statement_line_id=%s WHERE id=%s""",
                (uploaded_by, line_id, exact_hit["id"]),
            )
            db.execute(
                """UPDATE bank_statement_lines SET matched_entity=%s, matched_id=%s,
                   match_confidence='exact' WHERE id=%s""",
                (entity[:-1], exact_hit["id"], line_id),
            )
            exact += 1
        elif candidates:
            fuzzy += 1  # left unmatched here — surfaced via the row's Reconcile picker
        else:
            unmatched += 1

    return {"exact": exact, "fuzzy": fuzzy, "unmatched": unmatched}


# ══════════════════════════════════════════════════════════════════════════════
# UI HELPERS
# ══════════════════════════════════════════════════════════════════════════════

def _instructions_for(entity: str) -> html.Div:
    label = _ENTITY_LABELS.get(entity, entity.title())
    return html.Div([
        html.P(
            f"Reconcile {label.lower()} against a bank statement — choose how:",
            className="mb-2",
            style={"fontWeight": "600", "fontSize": "13px"},
        ),
        html.P(
            "A) Bulk upload: pick the bank account this statement was drawn from, download "
            "the template, fill it with your statement rows (txn_date, description, "
            "credit for money-in), and upload it. Rows with a matching reference (UTR / "
            "cheque no) within ±3 days are reconciled automatically.",
            className="mb-1",
            style={"fontSize": "12px", "color": "#7d8ea3"},
        ),
        html.P(
            "B) Per row: click “Reconcile” on an individual receipt row to pick a matching "
            "already-uploaded bank line, or “mark reconciled manually” when no bank line "
            "exists yet.",
            className="mb-1",
            style={"fontSize": "12px", "color": "#7d8ea3"},
        ),
        html.P(
            "Only unreconciled receipts are offered, and only for accounts whose money "
            "actually landed in the chosen bank account.",
            className="mb-2",
            style={"fontSize": "12px", "color": "#7d8ea3"},
        ),
        html.P(
            "Required columns: txn_date, description, and at least one of debit/credit. "
            "reference_no (cheque no / UTR / UPI ref) is optional but recommended — only "
            "rows with a matching reference are reconciled automatically.",
            className="mb-2",
            style={"fontSize": "12px", "color": "#de5c52"},
        ),
        html.P(
            "Download the template below for the exact column names and a sample row.",
            style={"fontSize": "11px", "color": "#aaa"},
        ),
    ])


def _render_bulk_results(results: dict, filename: str) -> html.Div:
    exact, fuzzy, unmatched = results["exact"], results["fuzzy"], results["unmatched"]
    children = [html.Div([
        html.I(className="fas fa-check-circle me-2", style={"color": "#17976e"}),
        f"{exact} row(s) auto-reconciled from «{filename}».",
    ], style={"color": "#17976e", "fontWeight": "600", "marginBottom": "6px"})]

    if fuzzy:
        children.append(html.Div([
            html.I(className="fas fa-question-circle me-2", style={"color": "#e59620"}),
            (f"{fuzzy} row(s) have a possible match but need your review — "
            f"use the Reconcile button on the matching list row."),
        ], style={"color": "#e59620", "fontWeight": "600", "marginBottom": "6px"}))

    if unmatched:
        children.append(html.Div([
            html.I(className="fas fa-circle-xmark me-2", style={"color": "#de5c52"}),
            (f"{unmatched} row(s) had no candidate at all — check for typos "
            f"in amount/date, or these may not belong to this list."),
        ], style={"color": "#de5c52", "fontWeight": "600"}))

    return html.Div(children)


def _fmt_line(line: dict) -> str:
    d = line.get("txn_date")
    d_str = d.strftime("%d/%m/%Y") if hasattr(d, "strftime") else str(d)
    amt = line.get("credit") if line.get("credit") is not None else line.get("debit")
    desc = (line.get("description") or "").strip()
    ref = line.get("reference_no")
    parts = [d_str, f"₹{amt:,.2f}" if amt is not None else "—", desc]
    if ref:
        parts.append(f"Ref: {ref}")
    return " · ".join(p for p in parts if p)


def _apply_reconcile(entity: str, pk: int, sid: int, actor_id: int,
                      line_id: int | None, confidence: str) -> tuple[bool, str]:
    """Stamps reconciled_at/reconciled_by on the receipt/expense row, and —
    when a bank line was picked — marks that line matched too. line_id=None
    is the "mark reconciled manually, no bank line found" path."""
    try:
        db.execute(
            f"""UPDATE {entity} SET reconciled_at=NOW(), reconciled_by=%s,
                bank_statement_line_id=%s WHERE id=%s AND society_id=%s""",
            (actor_id, line_id, pk, sid),
        )
        if line_id:
            db.execute(
                """UPDATE bank_statement_lines SET matched_entity=%s, matched_id=%s,
                   match_confidence=%s WHERE id=%s""",
                (entity[:-1], pk, confidence, line_id),
            )
        invalidate_kpi_cache()
        return True, "Reconciled."
    except Exception as e:  # noqa: BLE001
        return False, f"Reconcile failed: {e}"


# ══════════════════════════════════════════════════════════════════════════════
# UNMATCHED LINE POSTING (Fixs 1-3)
# ══════════════════════════════════════════════════════════════════════════════

def _resolve_account_id(sid, nature):
    """Resolve a chart-of-accounts ID by nature for unmatched bank lines.
    nature='expense' → find a Dr account (expenses), nature='income' → Cr account (income).
    Falls back to the first matching account by name convention."""
    if nature == 'expense':
        name_pattern = '%Expense%'
    else:
        name_pattern = '%Income%'
    row = db.execute(
        """SELECT id FROM accounts
           WHERE society_id=%s AND drcr_account=%s AND name ILIKE %s
           ORDER BY id LIMIT 1""",
        (sid, 'Dr' if nature == 'expense' else 'Cr', name_pattern),
        fetch_one=True,
    )
    return row.get("id") if row else None


def post_unmatched_bank_lines(sid, actor_id):
    """Admin-only: post all unmatched bank_statement_lines (no match, not
    yet reconciled) to the ledger so they appear in the Balance Sheet.
    Returns the count of lines posted.

    Each line becomes ONE balanced journal — the statement's own bank account
    against the counter account — written, together with the "this line is now
    posted" flag, in a single SQL statement (ER.md A-02: a half-written voucher
    is rejected at commit, and a crash between the posting and the flag would
    otherwise let the next run post the same line twice).

    A statement DEBIT is money leaving the bank (Dr counter / Cr bank); a
    CREDIT is money arriving (Dr bank / Cr counter).
    """
    lines = db.execute(
        """SELECT id, txn_date, description, debit, credit, bank_acc_id
           FROM bank_statement_lines
           WHERE society_id=%s AND matched_id IS NULL AND reconciled=FALSE
           ORDER BY id""",
        (sid,), fetch_all=True,
    ) or []
    primary = get_primary_bank_account_id(sid)
    created = 0
    for line in lines:
        debit, credit = line.get("debit"), line.get("credit")
        is_debit = bool(debit)
        amt = Decimal(str(debit if is_debit else credit))
        counter_acc = _resolve_account_id(sid, "expense" if is_debit else "income")
        bank_acc = line.get("bank_acc_id") or primary
        if counter_acc is None or bank_acc is None or amt <= 0:
            continue    # left unposted and visible in the unreconciled list
        desc = (line.get("description") or ("Bank Charge" if is_debit else "Bank Credit"))[:200]
        counter_side, bank_side = ("Dr", "Cr") if is_debit else ("Cr", "Dr")
        jid = db.execute("SELECT NEXTVAL('seq_transaction_number') AS jid", fetch_one=True)["jid"]
        # Bank-reconciled behaviour is unchanged: mode="bank" keeps these rows
        # out of the cashbook / CiH logic, and bank_reconciled stays FALSE until
        # matched. The cash-limit guard is not re-applied: a statement line is
        # the bank's own record of money already moved.
        row = db.execute(
            """WITH claim AS (
                   UPDATE bank_statement_lines SET reconciled=TRUE
                   WHERE id=%s AND reconciled=FALSE AND matched_id IS NULL
                   RETURNING id
               )
               INSERT INTO transactions
                   (society_id, entry_side, trx_date, acc_id, entity_id, role,
                    acc_particulars, amount, mode, status, created_by,
                    bank_reconciled, bank_line_id, source_table, source_id, journal_id)
               SELECT %s, v.side, %s, v.acc, NULL, 'other', %s, %s, 'bank', 'paid', %s,
                      FALSE, claim.id, 'bank_statement_lines', claim.id, %s
               FROM claim, (VALUES (%s::varchar, %s::int), (%s::varchar, %s::int)) AS v(side, acc)
               RETURNING id""",
            (line["id"], sid, line["txn_date"], desc, amt, actor_id, jid,
             counter_side, counter_acc, bank_side, bank_acc),
            fetch_one=True,
        )
        if row:
            created += 1
    return created


def delete_unreconciled_bank_txns(sid, actor_id):
    """Admin-only: withdraw bank-import postings that have NOT been reconciled
    to a receipt/expense (bank_reconciled=FALSE, source bank_statement_lines).
    Returns the number of journals reversed.

    ER.md A-01: posted ledger lines are never deleted (trg_transactions_immutable
    refuses it). Each such journal is cancelled by posting a reversing journal
    through fn_post_reversal_journal, which keeps the audit trail intact; the
    statement lines those postings came from stay (the ledger references them)
    and remain marked posted, so they cannot be posted a second time. Only
    statement lines that never reached the ledger are removed.

    Before this change the function ran DELETE ... AND status='pending', but
    post_unmatched_bank_lines posts status='paid', so it never matched anything.
    """
    jids = db.execute(
        """SELECT DISTINCT t.journal_id
           FROM transactions t
           WHERE t.society_id=%s
             AND t.source_table='bank_statement_lines'
             AND t.bank_reconciled=FALSE
             AND NOT t.is_reversal
             AND NOT EXISTS (SELECT 1 FROM transactions r WHERE r.reverses_id = t.id)
           ORDER BY t.journal_id""",
        (sid,), fetch_all=True,
    ) or []
    reversed_count = 0
    for r in jids:
        db.execute(
            "SELECT fn_post_reversal_journal(%s, %s, %s, %s)",
            (sid, r["journal_id"], "Unreconciled bank-import posting withdrawn", actor_id),
            fetch_one=True,
        )
        reversed_count += 1
    db.execute(
        """DELETE FROM bank_statement_lines l
           WHERE l.society_id=%s AND l.matched_id IS NULL AND l.reconciled=FALSE
             AND NOT EXISTS (SELECT 1 FROM transactions t WHERE t.bank_line_id = l.id)""",
        (sid,),
    )
    return reversed_count


# ══════════════════════════════════════════════════════════════════════════════
# CALLBACKS
# ══════════════════════════════════════════════════════════════════════════════

def register_bank_reconcile_callbacks(app):

    # ── BULK UPLOAD MODAL ───────────────────────────────────────────────────

    @app.callback(
        Output("bank-reconcile-modal", "is_open"),
        Output("bank-reconcile-entity-store", "data"),
        Output("bank-reconcile-modal-title", "children"),
        Output("bank-reconcile-instructions", "children"),
        Output("bank-reconcile-bank-select", "options"),
        Output("bank-reconcile-bank-select", "value"),
        Output("bank-reconcile-result", "children"),
        Output("bank-reconcile-upload", "contents"),
        Input({"type": "btn-bulk-reconcile", "entity": ALL}, "n_clicks"),
        prevent_initial_call=True,
    )
    @require_session
    def open_bank_reconcile_modal(n_clicks_list):
        if not ctx.triggered or not any(n_clicks_list):
            raise PreventUpdate
        trig_id = ctx.triggered_id
        entity = trig_id.get("entity") if isinstance(trig_id, dict) else None
        if entity not in _ENTITY_LABELS:
            raise PreventUpdate
        title = f"Bank Reconcile — {_ENTITY_LABELS[entity]}"

        # Which account is this statement from? Defaults to the primary one,
        # which is the only possible answer for any society that hasn't
        # split its money across accounts (and therefore the only thing the
        # upload used to consider).
        sid = get_current_society_id()
        options, default = [], None
        if sid:
            for a in get_bank_account_options(sid):
                label = f"{a['name']}{' (primary)' if a['is_primary'] else ''}"
                options.append({"label": label, "value": a["id"]})
                if a["is_primary"]:
                    default = a["id"]
            if default is None and options:
                default = options[0]["value"]

        return True, entity, title, _instructions_for(entity), options, default, "", None

    @app.callback(
        Output("bank-reconcile-modal", "is_open", allow_duplicate=True),
        Input("close-bank-reconcile-modal", "n_clicks"),
        prevent_initial_call=True,
    )
    @require_session
    def close_bank_reconcile_modal(n_clicks):
        if not n_clicks:
            raise PreventUpdate
        return False

    @app.callback(
        Output("bank-reconcile-template-download", "data"),
        Input("bank-reconcile-template-btn", "n_clicks"),
        prevent_initial_call=True,
    )
    @require_session
    def download_bank_template(n_clicks):
        if not n_clicks:
            raise PreventUpdate
        df = pd.DataFrame(columns=TEMPLATE_COLUMNS)
        df.loc[0] = ["2026-09-01", "NEFT-J DOE-MAINT SEP", "UTR123456", "", 15000, 842300]
        df.loc[1] = ["2026-09-03", "CHQ 000512 PLUMBER PMT", "000512", 8000, "", 834300]
        
        output = io.BytesIO()
        with pd.ExcelWriter(output, engine='openpyxl') as writer:
            df.to_excel(writer, index=False)
            
        return dcc.send_bytes(
            output.getvalue(), filename="bank_statement_template.xlsx"
        )

    @app.callback(
        Output("bank-reconcile-result", "children", allow_duplicate=True),
        Output("drilldown-store", "data", allow_duplicate=True),
        Output("drill-content", "children", allow_duplicate=True),
        Output("drill-breadcrumb", "children", allow_duplicate=True),
        Output("profile-action-trigger", "data", allow_duplicate=True),
        Input("bank-reconcile-upload", "contents"),
        State("bank-reconcile-upload", "filename"),
        State("bank-reconcile-entity-store", "data"),
        State("bank-reconcile-bank-select", "value"),
        State("auth-store", "data"),
        State("drilldown-store", "data"),
        State("op-token-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def process_bank_statement_upload(contents, filename, entity, bank_acc_id, auth, store, op_token=None):
        if not contents or entity not in _ENTITY_LABELS:
            raise PreventUpdate

        # SECURITY: role/society_id/actor_id resolved server-side from the
        # Flask-Login session (audit_context), never from auth-store — same
        # reasoning as bulk_enroll_callbacks.py's process_bulk_enroll_upload.
        role = get_current_user_role()
        if role not in ("admin", "master"):
            return (
                html.Div("You don't have permission to do that.", style={"color": "#de5c52"}),
                no_update, no_update, no_update, no_update,
            )

        sid = get_current_society_id()
        if not sid:
            return (
                html.Div("Not authenticated.", style={"color": "#de5c52"}),
                no_update, no_update, no_update, no_update,
            )

        actor_id = get_current_user_id()

        # The chosen account must be one of THIS society's own bank
        # accounts — the dropdown is client-rendered, so its value is
        # untrusted input and the composite FK would only reject it after a
        # partial write.
        bank_options = {a["id"] for a in get_bank_account_options(sid)}
        if bank_acc_id is not None and int(bank_acc_id) not in bank_options:
            bank_acc_id = None
        bank_acc_id = int(bank_acc_id) if bank_acc_id is not None else None

        try:
            df = _parse_statement(contents, filename or "statement.xlsx")
        except Exception as e:  # noqa: BLE001
            return (
                html.Div(error_toast(e, "Unable to read this bank statement. Please try again.")["message"], style={"color": "#de5c52"}),
                no_update, no_update, no_update, no_update,
            )

        if df.empty:
            return (
                html.Div("The file has no usable rows.", style={"color": "#e59620"}),
                no_update, no_update, no_update, no_update,
            )

        if len(df) > MAX_STATEMENT_ROWS:
            return (
                html.Div(
                    f"Too many rows ({len(df)}) — split into batches of "
                    f"{MAX_STATEMENT_ROWS} or fewer.",
                    style={"color": "#de5c52"},
                ),
                no_update, no_update, no_update, no_update,
            )

        from app.services import op_progress
        try:
            with op_progress.begin(op_token, "bank_reconcile", "Reconciling the bank statement",
                                   steps_total=100, society_id=sid) as trk:
                results = _match_and_insert(df, entity, sid, actor_id, bank_acc_id, tracker=trk)
        except Exception as e:  # noqa: BLE001
            return (
                html.Div(error_toast(e, "Unable to reconcile this bank statement. Please try again.")["message"], style={"color": "#de5c52"}),
                no_update, no_update, no_update, no_update,
            )

        if results["exact"]:
            invalidate_kpi_cache()

        result_ui = _render_bulk_results(results, filename or "upload")

        from .drilldown_callbacks import _render_current
        store = dict(store or {})
        store["refresh"] = True
        content, breadcrumb, _db_err = _render_current(store, auth)

        toast_type = "success" if results["exact"] else ("warning" if results["fuzzy"] else "error")
        toast = {"_toast": {
            "type": toast_type,
            "message": (
                f"Reconciliation: {results['exact']} auto-matched, "
                f"{results['fuzzy']} need review, {results['unmatched']} unmatched."
            ),
        }}
        return result_ui, store, content, breadcrumb, toast

    # ── PER-ROW RECONCILE PICKER MODAL ──────────────────────────────────────

    @app.callback(
        Output("bank-reconcile-picker-modal", "is_open"),
        Output("bank-reconcile-picker-store", "data"),
        Input({"type": "list-reconcile", "entity": ALL, "pk": ALL}, "n_clicks"),
        State("auth-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def open_reconcile_picker(n_clicks_list, auth):
        if not ctx.triggered or not any(n_clicks_list):
            raise PreventUpdate
        if get_current_user_role() not in ("admin", "master"):
            raise PreventUpdate
        trig_id = ctx.triggered_id
        entity = trig_id.get("entity")
        pk = trig_id.get("pk")
        if entity not in _ENTITY_LABELS or not pk:
            raise PreventUpdate

        sid = get_current_society_id()
        row = db.execute(f"SELECT * FROM {entity} WHERE id=%s AND society_id=%s",
                          (int(pk), sid), fetch_one=True)
        if not row:
            raise PreventUpdate

        store = {
            "entity": entity, "pk": int(pk), "society_id": sid,
            "amount": float(row["amount"]),
            "row_date": str(row["receipt_date"] if entity == "receipts" else row["expense_date"]),
            # Where this row's money actually landed, so the picker offers
            # the statement line from the same account first and hides the
            # ones from a different one. None = not determinable (cash mode,
            # still pending, or predates the mapping) and the picker then
            # shows everything, as it always did.
            "bank_acc_id": _landing_bank_accounts(entity, sid, [int(pk)]).get(int(pk)),
        }
        return True, store

    @app.callback(
        Output("bank-reconcile-picker-modal", "is_open", allow_duplicate=True),
        Input("close-bank-reconcile-picker-modal", "n_clicks"),
        prevent_initial_call=True,
    )
    @require_session
    def close_reconcile_picker(n_clicks):
        if not n_clicks:
            raise PreventUpdate
        return False

    @app.callback(
        Output("bank-reconcile-picker-list", "children"),
        Input("bank-reconcile-picker-modal", "is_open"),
        State("bank-reconcile-picker-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    def populate_reconcile_picker(is_open, store):
        if not is_open:
            raise PreventUpdate
        store = store or {}
        sid = store.get("society_id")
        amount = store.get("amount")
        if not sid or amount is None:
            return html.P("Nothing to reconcile.", className="text-muted text-center",
                          style={"padding": "30px"})

        try:
            row_date = pd.to_datetime(store.get("row_date")).date()
        except Exception:  # noqa: BLE001
            row_date = None

        query_params = [sid, amount, amount]
        date_clause = ""
        if row_date:
            date_clause = " AND txn_date BETWEEN %s AND %s"
            query_params += [row_date - DATE_WINDOW_FUZZY, row_date + DATE_WINDOW_FUZZY]

        lines = db.execute(
            f"""SELECT * FROM bank_statement_lines
                WHERE society_id=%s AND matched_id IS NULL
                  AND (debit=%s OR credit=%s){date_clause}
                ORDER BY txn_date DESC LIMIT 20""",
            query_params,
            fetch_all=True,
        ) or []

        # Show lines from the same account this row's money landed in first
        # (when that is determinable). Lines from a different account are
        # still listed afterwards rather than hidden — an admin reconciling
        # a mis-keyed row needs to see them to be able to say "yes, that is
        # the one".
        row_bank = store.get("bank_acc_id")
        if row_bank:
            same = [l for l in lines if l.get("bank_acc_id") == row_bank]
            other = [l for l in lines if l.get("bank_acc_id") != row_bank]
            lines = (same + other)[:20]

        cards = []
        acc_names = {a["id"]: a["name"] for a in get_bank_account_options(sid)}
        for line in lines:
            line_bank = line.get("bank_acc_id")
            is_same = bool(row_bank) and line_bank == row_bank
            cards.append(dbc.Card(
                dbc.CardBody([
                    html.Div(_fmt_line(line), style={"fontSize": "13px", "marginBottom": "4px"}),
                    html.Div(
                        [html.I(className="fas fa-university me-1"),
                         acc_names.get(line_bank, "Unknown account")],
                        style={"fontSize": "11px", "marginBottom": "8px",
                               "color": "#17976e" if is_same else "#b8860b",
                               "fontWeight": "600" if is_same else "400"},
                    ),
                    dbc.Button(
                        "Match this line", size="sm", color="success", outline=True,
                        id={"type": "reconcile-pick", "line_id": line["id"]},
                    ),
                ]),
                className="mb-2",
                # Same account as the row's own money: the obvious candidate,
                # so mark it. Different account: still offered, but the admin
                # should know they're matching across accounts.
                style={"borderLeft": "3px solid #17976e"} if is_same else None,
            ))

        cards.append(html.Hr())
        cards.append(dbc.Button(
            [html.I(className="fas fa-check me-1"), "No matching line — mark reconciled manually"],
            id="reconcile-mark-manual", color="secondary", outline=True, size="sm",
            className="w-100",
        ))

        if not lines:
            cards.insert(0, html.P(
                "No unmatched bank lines found for this amount/date window.",
                className="text-muted text-center", style={"padding": "10px"},
            ))

        return html.Div(cards)

    @app.callback(
        Output("bank-reconcile-picker-modal", "is_open", allow_duplicate=True),
        Output("drilldown-store", "data", allow_duplicate=True),
        Output("drill-content", "children", allow_duplicate=True),
        Output("drill-breadcrumb", "children", allow_duplicate=True),
        Output("profile-action-trigger", "data", allow_duplicate=True),
        Input({"type": "reconcile-pick", "line_id": ALL}, "n_clicks"),
        Input("reconcile-mark-manual", "n_clicks"),
        State("bank-reconcile-picker-store", "data"),
        State("auth-store", "data"),
        State("drilldown-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    @require_action(Cap.FINANCE_POST, "journal_entry")
    def confirm_reconcile(pick_clicks, manual_clicks, store, auth, drill_store):
        if not ctx.triggered or not (any(pick_clicks or []) or manual_clicks):
            raise PreventUpdate
        if get_current_user_role() not in ("admin", "master"):
            raise PreventUpdate

        store = store or {}
        entity, pk, sid = store.get("entity"), store.get("pk"), store.get("society_id")
        if entity not in _ENTITY_LABELS or not pk or not sid:
            raise PreventUpdate

        actor_id = get_current_user_id()
        trig_id = ctx.triggered_id
        if trig_id == "reconcile-mark-manual":
            ok, msg = _apply_reconcile(entity, pk, sid, actor_id, None, "manual")
        else:
            line_id = trig_id.get("line_id") if isinstance(trig_id, dict) else None
            if not line_id:
                raise PreventUpdate
            ok, msg = _apply_reconcile(entity, pk, sid, actor_id, line_id, "manual")

        drill_store = dict(drill_store or {})
        drill_store["refresh"] = True
        from .drilldown_callbacks import _render_current
        content, breadcrumb, _db_err = _render_current(drill_store, auth)

        toast = {"_toast": {"type": "success" if ok else "error", "message": msg}}
        return False, drill_store, content, breadcrumb, toast

    # ── POST UNMATCHED LINES (Fixs 1-3, admin only) ──────────────

    @app.callback(
        Output("bank-reconcile-result", "children", allow_duplicate=True),
        Input("btn-post-unmatched", "n_clicks"),
        State("bank-reconcile-entity-store", "data"),
        State("auth-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    @require_action(Cap.FINANCE_POST, "journal_entry")
    def post_unmatched(n_clicks, entity_store, auth):
        if not n_clicks:
            return no_update
        if get_current_user_role() not in ("admin", "master"):
            return html.Div("You don't have permission to do that.",
                            style={"color": "#de5c52"})
        sid = get_current_society_id()
        if not sid:
            return html.Div("Not authenticated.",
                            style={"color": "#de5c52"})
        actor_id = get_current_user_id()
        created = post_unmatched_bank_lines(sid, actor_id)
        invalidate_kpi_cache()
        return html.Div(
            f"Posted {created} unmatched bank line(s) as transactions.",
            style={"color": "#17976e", "fontWeight": "600"},
        )

    # ── DELETE UNRECONCILED (Fix 3, admin only) ──────────────────

    @app.callback(
        Output("bank-reconcile-result", "children", allow_duplicate=True),
        Input("btn-delete-unreconciled", "n_clicks"),
        State("auth-store", "data"),
        prevent_initial_call=True,
    )
    @require_session
    @require_action(Cap.FINANCE_POST, "journal_entry")
    def delete_unreconciled(n_clicks, auth):
        if not n_clicks:
            return no_update
        if get_current_user_role() not in ("admin", "master"):
            return html.Div("You don't have permission to do that.",
                            style={"color": "#de5c52"})
        sid = get_current_society_id()
        if not sid:
            return html.Div("Not authenticated.",
                            style={"color": "#de5c52"})
        actor_id = get_current_user_id()
        deleted = delete_unreconciled_bank_txns(sid, actor_id)
        invalidate_kpi_cache()
        return html.Div(
            f"Withdrew {deleted} unreconciled bank-import posting(s) by reversing journal; unposted bank lines were removed.",
            style={"color": "#de5c52", "fontWeight": "600"},
        )
