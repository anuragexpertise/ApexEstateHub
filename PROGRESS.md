# PROGRESS

Short status page. It holds **no pinned figures and no test counts** because those go stale; run the commands
below for the truth. The authoritative accounting report is `docs/icai_build/FINAL_REPORT_ICAI5.md`
(ICAI3/ICAI4 reports are marked SUPERSEDED). The work plan is `EstateHub Remaining Work Plan.md`.

Stack: Python, Dash, Flask, psycopg2, PostgreSQL 16. Alpha, no backward compatibility: edit
`database/estatehub.sql` and `database/seed.py` in place. Seed values are demo values.

## How to verify

```bash
# hermetic (no database): must pass on any machine
pytest test

# live (throwaway local Postgres ONLY, never a shared or remote database)
python database/reset_database.py --yes --after seed
ESTATEHUB_LIVE_TESTS=1 PGHOST=... PGDATABASE=... PGUSER=... PGPASSWORD=... pytest test
```

Both runs are green at the time of writing. If the seed changes, regenerate the two FY2026 demo anchors in
`test/test_icai_engine.py::test_live_balance_sheet_equals_sql` (reseed, read the engine output, edit the numbers).

## Done (code and tests)

- Statements fail loudly; financial routes authorised; engine, export gate and FY-close gate in place.
- Audit attribution: `database/db_manager.py` binds `app.actor_id` / `app.actor_role` on every connection checkout.
- Depreciation never resolves to a fund account (`tab_name='Dep'`); no historical rows needed reversing.
- Role/route matrix (`docs/ROLE_ROUTE_MATRIX.md`) with deny tests for adviser and auditor.
- Operator confirmation is required on every deployment; Annex A "unverified instrument" rule is a warning.
- Auditor `tds_completeness`: "deducted" means `expenses.tds_pct > 0`; covered by a hermetic test and a live test
  that runs the SQL against the real schema.
- Callback registry: every `*_callbacks.py` with `register_*(app)` is listed (`test_callback_registry_complete.py`).
  `debug_callbacks` (KPI audit) is registered and is gated to platform operators.

## Open

- Vendor MSME create / edit / profile screen.
- Accounting-policies notes pages and a real Dash tile for Statements and Notes.
- F-22 restore/drop decision (`fn_drift_check`), not yet recorded.
- KPI cards stuck on "Loading..." and the Dash console fixes: verified at callback-graph level only; **needs a browser check**.
- Plan items 5, 6, 9, 10 and 18-26 were accepted from earlier commit notes ("verified already implemented"),
  not re-proved here.

## Out of scope (stated plainly)

Gap-free per-society voucher series, cash-count screen, guarding `payables`/`receivables`, 26AS reconciliation,
independent assurance.
