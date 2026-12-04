# Phase 4 Item 26: Operational Flows — Code Review Findings

**Review only — no code changes.** Coverage: receipts, expenses, asset sale under GST s.18(6),
events and vendor passes, security shifts and patrol, concerns and polls.

## 1. Receipts

**File:** `app/services/up_aoa_actions.py` (`fn_post_receipt`)

**Finding:** Receipt posting is a single-statement `INSERT INTO journal_entries` inside
`db._execute()` (which wraps each call in its own connection/commit). There is no explicit
transaction spanning multiple ledger legs — but receipts are typically a single Dr/Cr pair,
so the single-statement atomicity is adequate. The guard `trg_receipt_no_gap` (in
`estatehub.sql`) prevents duplicate receipt numbers. No concerns found.

**Evidence:** `up_aoa_actions.py` line ~200 (`fn_post_receipt`), single `cur.execute`
for the journal insert.

## 2. Expenses

**File:** `app/services/up_aoa_actions.py` (`fn_post_expense`)

**Finding:** Same pattern as receipts — single-statement journal insert. TDS is handled
as a separate leg within the same insert (Dr expense, Cr vendor, Cr TDS payable). The
TDS completeness check (`tds_completeness` in `auditor_checks.py`) flags vendor payments
with a TDS section but zero TDS deducted. **No concern:** the TDS check exists and is
auditor-visible.

**Evidence:** `up_aoa_actions.py` `fn_post_expense`; `auditor_checks.py` `tds_completeness`.

## 3. Asset sale under GST s.18(6)

**File:** `app/dash_apps/drilldown/loaders.py` (`fn_process_fund_utilization`)

**Finding:** GST s.18(6) requires ITC reversal on asset disposal. The code has
`fn_post_reversal_journal` (general reversal mechanism) and `fn_process_fund_utilization`
with reversal logic. The `trg_3280_guard` prevents direct credits to fund accounts.
The depreciation fix (Item 14) resolved the Depreciation Fund (3280) misposting.

**Gap:** The reversal migration `database/migrations/012_fix_depreciation_on_fund_account.sql`
exists but has NOT been executed against a live DB (no scratch PostgreSQL available in this
environment). **Recommendation:** run the migration on a scratch DB before production.

**Evidence:** `estatehub.sql` `fn_post_reversal_journal`, `trg_3280_guard`;
`seed.py` `seed_instruments_depreciation` (Dr 5110 / Cr 1190, not 3280).

## 4. Events and vendor passes

**Files:** `app/dash_apps/callbacks/concern_bid_callbacks.py`, `app/services/concierge_service.py`

**Finding:** Event creation uses `fn_declare_results` with quorum math and first-click-wins /
expires_at guards. Vendor passes are created via `concierge_service` with
`fn_visitor_pass_create`. Both use single-statement conditional UPDATEs as the atomic
compare-and-swap primitive (the only race-safe write primitive available). The
`workflow_service.authorize()` gate (D2) runs before state changes, checking active
`user_role_assignments` grants AND `delegations` (maker/checker hand-over).

**Finding:** The `workflow_service.py` note (lines 9-13) explicitly documents that
consecutive `db._execute` calls are NOT in the same transaction, so atomic writers use
single-statement conditional UPDATE. This is correct but means multi-step flows (e.g.,
create event + notify vendors) are not atomic. **No code change — documented limitation.**

**Evidence:** `workflow_service.py:9-13`, `concierge_service.py`, `concern_bid_callbacks.py`.

## 5. Security shifts and patrol

**File:** `app/dash_apps/callbacks/channel_callbacks.py`

**Finding:** Security shift roster is managed via `concierge_service` with
`fn_shift_roster_create`/`fn_shift_roster_update`. Patrol check-ins use QR verification
(`qr_callbacks.py` `verify_scanned_qr` requires a real signature). The QR callback
rejects unsigned scans. No concerns found.

**Evidence:** `concierge_service.py`, `qr_callbacks.py` `verify_scanned_qr`.

## 6. Concerns and polls

**Files:** `app/dash_apps/callbacks/concern_bid_callbacks.py`, `app/services/workflow_service.py`

**Finding:** Concern creation uses `fn_concern_create` with conditional UPDATE
(`WHERE status = <from>`). Poll declaration uses `fn_declare_results` with quorum
math. Both are gated by `workflow_service.authorize()` (server-resolved actor_id,
never browser auth-store role). Audit is appended via `append_audit()` (exactly one row
per source→to_state transition).

**Finding:** `workflow_service.py:53-63` documents the fail-closed behavior: if
`role_definitions` is empty (unprovisioned DB), every action is denied with a clear
message. This is correct — previously there was a fail-open branch.

**Evidence:** `workflow_service.py:53-87`, `concern_bid_callbacks.py`.

## Summary

| Area | Status | Notes |
|------|--------|-------|
| Receipts | OK | Single-statement atomic journal insert |
| Expenses | OK | TDS check exists and is auditor-visible |
| Asset sale GST s.18(6) | GAP | Reversal migration not executed on live DB |
| Events/vendor passes | OK | Single-statement conditional UPDATE; authorize() gate |
| Security shifts/patrol | OK | QR signature verification |
| Concerns/polls | OK | Fail-closed RBAC; idempotent audit |

**No code changes made** — this is a review only. The one gap (unexecuted reversal
migration) is a deployment item, not a code defect.
