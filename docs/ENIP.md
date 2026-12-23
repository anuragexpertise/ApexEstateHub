# EstateHub — Opinion & Improvement Plan for Nemotron

Basis: latest commit `83f1f31` ("kilo reviews") on `anuragexpertise/ApexEstateHub`, plus the files that commit touches
(README gap tables, `database/estatehub.sql` triggers, Dash callbacks, tests). I did **not** read the whole codebase,
so treat "not built" claims as "not seen in what I read". Stack: Dash (Python), PostgreSQL on Aiven, Render
(web + cron jobs). Default regime: `UP_AOA_2010`.

## 1. Opinion

**Strengths (unusually good for this domain)**
- Controls live in the database, not just the UI: append-only `receivables`/`payables`, FY-lock trigger, cash-receipt
  trigger, ledger hash chain with signed anchors. No entry path can skip them.
- Maker–checker with explicit capability sets (no wildcards), tenant isolation as a hard deny, and an
  `authz_manifest.json` that classifies every endpoint with a CI check.
- Honest "provisional until an advocate/CA confirms" flags on the legal figures (₹2,500 / ₹20,000 / s.186 mapping).

**Weaknesses / risks**
1. **Legacy-gated callbacks are the biggest authorization risk.** Many callbacks are "logged-in + coarse role check".
   `unclassified_baseline` is still 114. This is where cross-flat and cross-society leaks happen
   (the visitor-pass QR leak fixed in this commit is the pattern).
2. **Client-supplied identity.** `auth-store` is client-editable; every remaining read of it for identity is a bug.
3. **Secrets in git history.** The README itself says they must be rotated. Rotate Aiven, Render and JWT/VAPID keys.
4. **Regime mixing.** The research brief is Maharashtra-centric (MCS Act, ₹5,000 cash limit, Forms M/N/O, 6-month AGM).
   The app's default is UP AOA 2010 with different limits and forms. Do not import Maharashtra rules into
   `UP_AOA_2010`; every statutory number must be a dated, regime-scoped parameter with a source.
5. **Brittle classification by text.** The new Salary/Bonus KPI split uses `description ILIKE '%bonus%'`. A typo moves
   money between cards. `payables` has no `kind` column; `acc_id` is the real category.
6. **Single-process scheduling risk.** Compliance jobs depend on five Render Cron Jobs being switched on; until a week
   of `job_runs` exists, nothing proves they run.
7. **Operational completeness lags legal completeness.** Gap-free voucher series, 26AS/AIS reconciliation, DPDP
   rights/breach workflow, and EPF/ESI gates for `security_staff`/`employees` are still open.

## 2. Plan (ordered; each item has an acceptance test)

### P0 — Security and correctness (do first)
| # | Task | Acceptance |
|---|------|-----------|
| 0.1 | Rotate every secret that appeared in history; add `gitleaks` to CI | scan of full history reports only rotated/dummy values |
| 0.2 | Apply patch `0001-harden-cascade-guard-and-cashbook-signer.patch` | live-DB test: nested-trigger delete on a live society refused; society cascade still works |
| 0.3 | Migrate legacy-gated callbacks to `@require_action`, one area per PR (finance, then members, then gate) | `inventory_endpoints.py --check` passes and `legacy-gated` count strictly decreases each PR |
| 0.4 | Ban `auth-store` for identity: grep gate in CI for `auth.get("apartment_id"|"linked_id"|"role"|"society_id")` outside display code | CI fails on a new use |
| 0.5 | Add a cross-tenant fuzz test: for every `action` endpoint, call as society A user with society B ids | all denied and audited |

### P1 — Finance and statutory completeness
| # | Task | Acceptance |
|---|------|-----------|
| 1.1 | Add `payables.kind` (`salary`,`bonus`,`vendor`,`other`) with backfill; replace the `ILIKE` split | Salary + Bonus cards sum to `kpi_security_salaries_due`; no text matching |
| 1.2 | Extend `fn_labour_invoice_hold_gate` to `security_staff` and `employees` (EPF/ESIC challans) | test: wages with TDS and no challan for the month are held |
| 1.3 | Gap-free per-society voucher series with gap report | concurrent-insert test yields no gaps; reversal keeps the series |
| 1.4 | Year-close as a true capability (`finance.year.close`; maker accountant, checker treasurer), then remove the legacy admin gate | admin without Treasurer assignment cannot close |
| 1.5 | Finish `act_version` (1961/2025) labels on exports | every export row carries both section labels |

### P2 — Compliance engine
| # | Task | Acceptance |
|---|------|-----------|
| 2.1 | Regime-scoped parameter table (`regime`, `param`, `value`, `valid_from`, `source_url`, `verified_by`) used by every limit | no hard-coded ₹ limits in code; provisional flags visible in UI |
| 2.2 | DPDP: consent, rights requests, retention, breach register as one workflow with SLAs | breach → notification task generated and tracked |
| 2.3 | Dated obligation rules for UP AOA: AGM, audit, returns, insurance/lift/fire renewals with 30/7-day warnings | seeded rules fire in a time-travel test |
| 2.4 | Watchdog proof: alert if any `job_runs` row is older than its schedule; deploy the 5 Render Cron Jobs and review after 7 days | alert fires in a staged outage test |

### P3 — Resident and operations experience
1. Visitor flow end-to-end: pre-approval, QR expiry, gate scan, check-out; rate-limit QR lookups.
2. Complaint SLA timers with vendor assignment and resident notifications at each stage.
3. Facility booking with approval workflow; move-in/out and renovation NOC.
4. Mobile-first review of Dash pages (Agra-region users are mostly on phones with weak networks): page weight, lazy
   tables, offline-tolerant gate screen.

### P4 — Platform and quality
1. Aiven: enable PITR/backups, test a restore quarterly, use a connection pooler, run the app as the restricted
   `estatehub_app` role (owner only for migrations).
2. Migrations: replace the monolithic `estatehub.sql` (25k+ lines) with versioned migrations (Alembic or sqitch) so a
   trigger change is a reviewable diff.
3. Test pyramid: keep the live-DB tests, add a nightly full run on a disposable Aiven branch/fork; coverage report on
   `app/services` and `app/security`.
4. Observability: structured logs with society id and request id, Sentry for errors, a dashboard of job runs.

## 3. Rules for Nemotron while executing this plan
- One PR per task; each PR must name its acceptance test and show it passing.
- Never loosen a database control to make a test pass; use `purge_rows()`-style fixtures instead.
- Any statutory figure, form number or section reference must cite a primary source (Act/Rule/notification) and be
  marked *provisional* until a CA or advocate confirms. Do not infer one state's rule from another's.
- Do not touch `fy_locks`, the ledger hash chain, or anchor signing without a written design note first.
- If a request conflicts with maker–checker (one person preparing and approving), stop and ask.
