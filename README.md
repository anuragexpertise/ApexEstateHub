# EstateHub
### The Complete Society Management Platform

> **Multi-tenant · Role-aware · Real-time · Zero-reload**
> Python 3.12 (CI; also run on 3.13) · Dash 2.14 + Flask 2.2 · PostgreSQL 16 · gunicorn · deployed on Render + Aiven PostgreSQL, uploads in Cloudflare R2, scheduled jobs triggered by a Cloudflare Worker (see [Hosting](#hosting))

> ⚖️ **Secretaries, auditors, CAs, tax officers:** start at [At a glance](#at-a-glance-for-secretaries-auditors-cas-and-tax-officers) — what is enforced, how to check it yourself, and what is *not* claimed. Detail: [Statutory Compliance & Audit Assurance](#statutory-compliance--audit-assurance).

> 📌 **Schema source of truth:** `database/estatehub.sql` — 161 tables (+ 9 views), 320 `fn_*` functions, 94 triggers, as loaded into PostgreSQL 16 by `database/migrate.py`. It is the only `.sql` file in the repository and every install is fresh from it; there are no migration scripts. See [§22 Database install and reset](#22-deployment-environment-variables--database-operations).

> 🧭 **New to the repository?** Read [§0 Getting started](#0-getting-started) first (virtualenv, `.env`, schema + seed, run commands, demo logins), then [§3 Architecture](#3-architecture-overview) and [§17 Codebase Map](#17-codebase-map).

> ✅ **What this revision was checked against:** branch `master`, commit `b91f71e`
> (14 Nov 2026) plus the migration fold described in §22, on 15 Nov 2026, by running it: a fresh
> PostgreSQL 16 loaded with `database/migrate.py --seed`, the hermetic and the full pytest suites
> (Python 3.13), and the CI scripts. Module counts, file paths, `fn_*` names, environment variables,
> migrations and CI shape were reconciled against the code by script. **Not re-run in this pass:**
> `pip-audit`, `bandit`, `ruff`, the demo-login walk-through and the Dash callback count. The long
> compliance narrative (§1–§14 and the statutory tables) was **not** re-audited line by line.
> Historical claims are labelled as historical.

### Status — 15 Nov 2026 (test counts not re-run after the 17 Dec 2026 maker-checker commit)

| Check | Result |
|---|---|
| Install: `database/migrate.py --seed` on an empty PostgreSQL 16 | ✅ 161 tables, 9 views, 320 `fn_*`, 94 triggers, 1 society (counts re-measured 2 Dec 2026 on PostgreSQL 16; ledger anchoring not re-checked) |
| SQL files in the repository | ✅ one: `database/estatehub.sql` (no `migrations/` folder; schema changes are made inline) |
| Hermetic suite, as CI runs it | ✅ 1,423 passed · 528 skipped · 169 deselected |
| Full suite on a fresh seeded database | ✅ 2,117 passed · 3 skipped |
| `scripts/check_callback_guards.py` | ✅ 55 files |
| `scripts/inventory_endpoints.py --check` | ✅ 351 endpoints, 126 unclassified legacy |
| `scripts/build_scheme_sql.py --check` | ✅ scheme block is up to date |

---

## Hosting

| Part | Runs on | Where it is set |
|---|---|---|
| Web app (gunicorn) | Render web service `EstateHub` | `render.yaml` |
| Database | Aiven PostgreSQL | `DATABASE_URL` |
| Uploaded files | Cloudflare R2 | `R2_*`, `app/services/object_store.py` |
| Scheduled jobs | Cloudflare Worker `estatehub-cron` (Cron Trigger) | `cloudflare/cron-worker/` |

Setup steps: [`docs/CLOUDFLARE_R2_SETUP.md`](docs/CLOUDFLARE_R2_SETUP.md).

---

## ⚠️ Security notice — rotate previously hardcoded secrets

Real secrets were previously committed to this repository and are still present
in Git history (see commits `699903f7`, `dbd7b029`, `39dc3ff0`, `b1e5f5c9`,
`cbe11acb`). The old `.env` contained a Neon PostgreSQL password
(`PGPASSWORD=<redacted>`), a Flask `SECRET_KEY`
(`<redacted>`), a `JWT_SECRET_KEY` (`<redacted>`), and
VAPID keys. Deleting `.env` from the working tree does **not** remove those
values from Git history.

**If you deploy this app, rotate every secret that was ever hardcoded
immediately:** the Aiven database password, `SECRET_KEY`, `JWT_SECRET_KEY`,
`VAPID_PRIVATE`, `SMTP_PASS`, and `SECRET_VAULT_KEY`. Generate fresh values
and set them in `.env` (git-ignored) / your Render environment, never in
source code. Treat any value that appears in `git log -p` as compromised.

## Recent Changes — 22 Dec 2026 (3): owner own-scope and My Payments

| Change | Files | Description |
|---|---|---|
| **An owner sees only their own flat** | `drilldown_callbacks.py` (`_apply_portal_filters`, `_owner_may_see_profile`) | The browser keeps the navigation state, so a forged `entity_id` / `entity_role` could once widen what an owner's lists showed. For an owner login the filters are now forced to their own flat (`apartment_id`), forged entity values are dropped, and a login with no flat linked matches nothing rather than everything. An owner can open only their own flat, bills and receipts; the same check lets an owner print their own invoice and refuses another flat's. Staff are not narrowed. |
| **My Payments card** | `card_catalogue.py` (`kpi_my_receipts`), `registry.py`, `card_catalogue_callbacks.py` | The owner's Bills Paid tab was empty. A new card sums the owner's confirmed receipts and opens the receipts list (`owner_receipts` section of the owner layout). Tests: `test/test_owner_own_scope.py`. |

**What an owner can now do, in one place:** see the passbook (opening arrears included), get a push when each bill is raised, open and print / save / e-mail an invoice, and see their own payments. The committee gets correcting journals (Treasurer prepares, President or Secretary approves) and a read-only journal register for the auditor.

---
## Recent Changes — 1–2 Jan 2027: Admin portal KPI reviews

The KPI cards on the Admin portal were checked one by one against the lists they open. Tabs covered: **Dashboard, Channels, Assets, Events, Concerns, Polls, Registers**. The Enrolled, Financials, Receipts, Expenses and Settings tabs have no review in this round.

**Existing databases:** several fixes are in `database/estatehub.sql`. Run `pg_dump` first, then `python3 database/alter_database.py --upsert --dry-run`, then `--upsert`, then `python3 database/app_role.py --apply`.

Last full test run (2 Jan 2027, with live database tests): 3753 passed, 14 failed, 3 skipped. The failures were there before these changes (`test_committee_service`, `test_icai_engine`, `test_icai_live`, `test_seed_societies_live`).

### Dashboard

| Change | Files | Description |
|---|---|---|
| **A card and its list agree** | `app/dash_apps/pages/card_catalogue.py`, `app/dash_apps/drilldown/loaders.py`, `app/dash_apps/callbacks/card_catalogue_callbacks.py` | Vendor Passes counts active vendors holding a valid pass. Security On Duty and Off Duty count guards, not gate rows. Attendance covers all employees (`SEC`, `ACC`, `SPV`, `STF`). Pending receipts open only unreconciled rows. List totals follow the search box. |
| **Personal cards stay personal** | `app/dash_apps/callbacks/card_catalogue_callbacks.py` | To-do and "assigned to me" counts are cached under the signed-in user, so one admin is never shown another's number. |
| **Indian date** | `app/dash_apps/drilldown/loaders.py` | The month filter uses the IST date. |
| **Names in the gate log** | `database/estatehub.sql` | Office employees show by name. |
| **Customize editor** | `app/dash_apps/callbacks/customize_callbacks.py`, `app/dash_apps/callbacks/customize_kpi_callbacks.py` | The 12-card limit is gone, a card cannot be added twice, and a removed default card can be added back. |

### Channels

| Change | Files | Description |
|---|---|---|
| **Pending cards count channels** | `app/dash_apps/pages/card_catalogue.py`, `app/dash_apps/drilldown/loaders.py` | A channel counts once while it has an open alert (`pending` or `calling`, not expired). This applies to all pending, school bus and taxi. "Pending Gate Approvals" is renamed **Pending Channel Alerts**. |
| **Contacts hidden from residents** | `app/dash_apps/drilldown/loaders.py` | Residents see a subscriber's flat, name and status, not phone or email. |
| **Owner and visitor rows** | `database/estatehub.sql`, `app/dash_apps/drilldown/loaders.py` | A visitor login is no longer shown as a flat's owner. Admins can only view visitors. |

### Assets

| Change | Files | Description |
|---|---|---|
| **Disposed Assets card** | `app/dash_apps/pages/card_catalogue.py`, `app/dash_apps/drilldown/registry.py` | Opens disposed assets only. |
| **Posted assets cannot be deleted** | `app/dash_apps/drilldown/loaders.py` | An asset with ledger entries or expenses cannot be hard-deleted. Use Sell / Dispose. |

### Events

| Change | Files | Description |
|---|---|---|
| **Cancel Event** | `database/estatehub.sql`, `app/dash_apps/drilldown/loaders.py`, `app/dash_apps/callbacks/drilldown_callbacks.py` | Admin-only, asks for a second click. It cancels the event and its unused tickets and tells the buyers. Money is not moved: reverse or refund receipts through maker-checker. A past event cannot be cancelled. |
| **Cancelled tickets** | `app/dash_apps/drilldown/loaders.py`, `app/dash_apps/pages/card_catalogue.py`, `app/services/qr_service.py` | Ticket cards and lists leave out cancelled tickets, bookings and receipts. The gate refuses a ticket whose receipt was cancelled. |
| **Who sees what** | `app/dash_apps/drilldown/loaders.py`, `app/dash_apps/callbacks/drilldown_callbacks.py` | `open_to` is applied to the event list, count and profile. Owners, vendors and security open only their own tickets. A booking and a single ticket are separate records. |
| **Verify confirms the booking** | `app/dash_apps/drilldown/loaders.py`, `database/estatehub.sql` | Verify on one ticket confirms the whole booking's receipt. Booking verification is limited to the admin's own society. Admin ticket lists are view-only. |
| **Vendor tickets** | `database/estatehub.sql`, `app/dash_apps/callbacks/drilldown_callbacks.py` | A vendor cannot buy a ticket; the society admin can issue one. |
| **Indian date** | `app/dash_apps/pages/card_catalogue.py`, `app/dash_apps/drilldown/loaders.py`, `database/estatehub.sql` | Upcoming events, ticket cards, event creation and ticket sale use the IST date. |

### Concerns

| Change | Files | Description |
|---|---|---|
| **Total Concerns scope** | `app/dash_apps/callbacks/card_catalogue_callbacks.py`, `app/dash_apps/callbacks/drilldown_callbacks.py` | Society-wide for admin, supervisor and staff, closed concerns included. Owners, vendors and security see only their own. |
| **Personal counts** | `app/dash_apps/callbacks/card_catalogue_callbacks.py` | Concern cards that depend on the signed-in user are cached per login. |

### Polls

| Change | Files | Description |
|---|---|---|
| **Expired polls are not "active"** | `app/dash_apps/pages/card_catalogue.py`, `app/dash_apps/drilldown/loaders.py` | Active Polls and its list drop a poll once `ends_at` (IST) has passed, even before results are declared. The scheduler declares overdue polls as soon as it starts. |
| **Same visibility as the list** | `app/dash_apps/callbacks/card_catalogue_callbacks.py`, `app/dash_apps/drilldown/loaders.py` | Committee polls are counted only for the committee and the society admin. |
| **Voted polls are kept** | `app/dash_apps/drilldown/loaders.py`, `database/estatehub.sql` | A poll with votes cannot be deleted (`trg_polls_keep_voted`). Removing a whole society still works. |

### Registers

| Change | Files | Description |
|---|---|---|
| **Cards match the register** | `app/dash_apps/pages/card_catalogue.py`, `app/dash_apps/drilldown/loaders.py` | Clicking a card opens the full register with the counted rows first. Saving on the compliance card refreshes the counts. |
| **Active Tenants** | `app/dash_apps/pages/card_catalogue.py` | Ended tenancies are not counted. |
| **Admission Fees Pending** | `database/estatehub.sql` | `fn_record_admission` no longer crashes. A fee paid through Pay Dues clears the card. An unpaid fee is posted to the Capital Account unless a dedicated entrance-fee account exists (confirm the treatment with your CA). |
| **Borrowing Approvals** | `database/estatehub.sql` | An approval given with reference and date is accepted. |
| **Audits Pending** | `database/estatehub.sql` | A future sign-off date is refused. A zero does not mean the return was filed. |
| **Cut-offs In Progress** | `app/dash_apps/pages/card_catalogue.py` | Withdrawn proceedings are not counted. |
| **Compliance Flags** | `app/dash_apps/pages/card_catalogue.py` | The card only counts. No screen clears a flag yet. |
| **New entry forms** | `app/dash_apps/pages`, `app/dash_apps/callbacks` | Tenants, owner admissions and borrowings can now be recorded on the [UP AOA Compliance card](#up-aoa-compliance-card-admin--financials), for `UP_AOA_2010` societies. |

### Also changed (added, not part of the review)

| Change | Files | Description |
|---|---|---|
| **Patrol Compliance tab** | `app/dash_apps/pages/card_catalogue.py`, `app/dash_apps/callbacks/card_catalogue_callbacks.py` | New Admin tab with Scans Today and Tasks Completed / Missed / Pending, plus patrol locations. "Today" on these cards is the database date (`CURRENT_DATE`). |
| **Emergency alert** | `app/services/push_service.py` | Goes to residents, admin, staff and guards, not vendors or visitors, and reports when it could not be saved. |

---

## Recent Changes — 25 Dec 2026: event & event-ticket workflow hardening

| Change | Files | Description |
|---|---|---|
| **Events `open_to` aligned UI ↔ backend** | `database/estatehub.sql`, `app/dash_apps/drilldown/schema_introspect.py`, `app/dash_apps/drilldown/renderers.py` | The `events.open_to` column now carries a `CHECK (open_to IN ('all', 'resident_only', 'resident_and_staff'))`. Three tiers: `resident_only` (apartment owner/family/tenant, not visitor), `resident_and_staff` (above + staff, supervisor, accountant, auditor, CA, adviser, security), `all` (all above + visitor, no outsiders/vendors). The create/edit form offers exactly those three values and the profile caption matches each. |
| **Event ticket buyer roles redefined** | `app/dash_apps/callbacks/drilldown_callbacks.py` (`_SPECIAL_ENTITY_ROLES`), `app/services/push_service.py` | `event_ticket`/`event_ticket_new` write permission now includes `apartment, staff, supervisor, accountant, auditor, ca, adviser, security` (vendor removed — vendors are "outsiders" under the new scheme). Staff roles gained self-buy capability. Vendors can no longer buy tickets. |
| **Visitor logins blocked from buying** | `database/estatehub.sql` (`fn_sell_event_ticket`) | The function now rejects `user_type = 'visitor'` buyers, closing the gap where a visitor login (role=`apartment`, user_type=`visitor`) could pass the role check but has no purchasing entitlement. |
| **Ticket profile renders every item's QR** | `app/dash_apps/drilldown/loaders.py`, `app/dash_apps/drilldown/renderers.py` | The post-save toast links to the parent `event_tickets.id`, but the profile previously rendered only one QR using that id as a ticket-item id (wrong ticket, or no ticket at all). It now discriminates parent vs item: parent profiles render a QR card per ticket item (Adult + Child), item profiles render the single item's QR, print and email flow use the item id. |
| **Verify branches parent vs item** | `app/dash_apps/callbacks/drilldown_callbacks.py` (`verify_event_ticket`) | The Verify action always queried `event_ticket_items`, so verifying from a parent ticket profile verified a random/unrelated item. It now branches: parent `event_tickets.id` → `fn_verify_event_ticket` (receipt + all items → active); item `event_ticket_items.id` → `verify_event_ticket_item` (since 1 Jan 2027 this confirms the whole booking). |
| **Ticket list scoped to buyer for every resident role** | `app/dash_apps/callbacks/drilldown_callbacks.py` (`_apply_portal_filters`), `app/dash_apps/drilldown/loaders.py` | `list_event_ticket_items` was owner-scoped only; vendor/security now get `owner_user_id` too, so each resident sees only their own tickets (and `qr_payload` stays off the list). Item profiles are additionally scoped to the caller's `user_id` unless admin. |
| **Free tickets confirm immediately** | `database/estatehub.sql` (`fn_sell_event_ticket`) | Zero-amount bookings now confirm to `active` straight away instead of sitting `pending` awaiting admin verification. Paid bookings by non-admin still await verification. |
| **Booking reference persisted** | `database/estatehub.sql` (`fn_sell_event_ticket`) | `EVT-REF-<society>-<user>-<event>` is now written to `event_tickets.booking_reference` (was generated in-memory only and never stored). |
| **Event create/edit validated** | `app/dash_apps/callbacks/drilldown_callbacks.py` (`_save_event`) | Negative ticket prices are refused; past event dates are refused on create. HTML escaping is applied once (was double-escaped via `event_service.create_event`, producing `&amp;amp;`-style corruption). |
| **Ticket booking is transactional** | `app/services/event_service.py` (`book_event_tickets`) | The receipt + ticket + N item inserts + QR generation now run in one `db._conn()` transaction: any QR generation or DB failure rolls back the entire booking instead of leaving partial rows with `TEMP_QR` payloads. |
| **Gate scan rejects past events** | `app/services/qr_service.py` (`validate_event_ticket_qr`) | A scanned ticket is denied when the event date (and time, when the same day) is in the past. |
| **Events with tickets cannot be deleted** | `app/dash_apps/drilldown/loaders.py` (`delete_entity`) | `DELETE FROM events` now refuses when any `event_tickets` row references the event, preventing orphaned sale receipts and destroyed audit history. |

---

## Recent Changes — 22 Dec 2026 (2): correcting journals

The ledger is append-only, so a mistake is fixed by a **new, dated, explained journal**, never by editing a line. **Admin Portal → Governance → Managing Committee → Correcting journals** (President, Secretary, Treasurer and deputies standing in see it).

| Step | Who | Rule (enforced in the database: `fn_cj_prepare`, `fn_cj_decide`) |
|---|---|---|
| Prepare | **Treasurer only** | Reason of at least 20 characters (copied into the ledger particulars), a reference, 2+ lines, Dr = Cr. No Bank or Cash-in-hand line (use a receipt, expense or bank transfer). A Sundry Debtors line must name the flat. The date cannot be in the future and the FY lock refuses a locked year (post it in the open period). |
| Approve / reject | A **different** serving President, Secretary or Treasurer (the society admin login counts as President, a Vice-President or Joint Secretary only while that office is absent) | Confirms with their own password. Cannot decide a journal they prepared, one prepared from their own flat, or one that touches their own flat. Rejecting needs a note. Approving posts every line as one `journal` (`source_table='correcting_journals'`). Posted and rejected journals are final. |

Files: `app/services/correcting_journal_service.py`, `app/dash_apps/pages/correcting_journals_page.py`, `app/dash_apps/callbacks/correcting_journal_callbacks.py`, tables `correcting_journals` / `correcting_journal_lines` in `database/estatehub.sql`.

**Journal register (for the auditor).** Same section, below the queue: pick a period (default: this financial year to today), **Show**, or **Download Excel**. It lists every journal posted in the period, whatever created it: bill accruals, advance credits applied and approved corrections. Each shows date, number, type, particulars, who prepared and who approved it, and every line (account, flat, Dr, Cr). Every ledger status is shown, so a reversed or unpaid line cannot be missed; a journal whose debits and credits differ is marked NOT BALANCED; totals are at the foot. Read-only (`app/services/journal_register.py`), visible to the three Core offices; at most 5,000 journals per extract, so narrow the period for more. The adviser portal export is separate and is not changed.

**One-off advance-credit correction.** Before 22 Dec 2026, using an advance credit against a bill left Sundry Debtors overstated (see the `fn_apply_advance_credit` fix below). The Treasurer's screen shows how many flats are affected and a button, *Prepare advance-credit correction*, drafts one journal (Dr the income account, Cr Sundry Debtors, per flat; `fn_cj_advance_credit_gap`). Check the per-flat lines, then the President or Secretary approves it. It is safe to run again: it only ever prepares what is still missing, and only one can wait at a time. It assumes the overpayment was booked as maintenance income, which is what `fn_pay_apartment_dues_fifo` does; if a society posted an advance differently, reject the draft and prepare a manual journal instead.

**Deploying to an existing database** (take a `pg_dump` first):

```
python3 database/alter_database.py --upsert --dry-run
python3 database/alter_database.py --upsert
python3 database/app_role.py --apply
```

`--upsert` brings the database up to the current `database/estatehub.sql` (the `fn_apply_advance_credit` fix and the correcting-journal tables and functions included), in one transaction, and is safe to repeat.

---

## Recent Changes — 22 Dec 2026: bills, passbook, notices

| Change | Files | Description |
|---|---|---|
| **Opening arrears in the owner passbook** | `app/dash_apps/drilldown/loaders.py` (`get_member_ledger`) | Bills brought in from before EstateHub (Annex C arrears) have no accrual journal, so the passbook used to end below the Pending Dues card. Any bill whose posted Dr is short of its amount now adds one line, **"Opening dues brought forward"**, so the passbook closes at what the owner owes. Advance-credit markers (`status='credit'`) are not counted. |
| **"Your bill is ready" push** | `app/services/job_runner.py` (`job_billing_cycle`), `push_service.notify_bill_issued` | The daily `billing` job (in the 02:00 IST tick) raises bills and then tells each owner once (push, with an in-app notification as the fallback): *"Your bill for Dec 2026 is ready: ₹3,600.00. Due by 05 Dec 2026."* A watermark (`notified_through`) in `job_runs.detail` means a re-run never repeats a message. A failure in the notice step is reported in the job detail and never fails billing. To change the hour, edit the cron in `render.yaml` (UTC); billing and the notice move together. |
| **Maintenance invoice and demand letter** | `app/services/bill_documents.py`, `renderers.render_bill_document_card`, `profile_actions.py` (`receivables`) | Open a bill in **Bills Due**: **Invoice** (one bill: id `#<id>-YYYYMM-<Flat>`, period, bill date, due date, flat, owner, society GSTIN, lines, GST, interest, previous arrears, total payable) and **Demand Letter** (admin and accountant: every open bill of the flat in one table, plus the payment notice). Both are on the society letterhead with **Print / Save as PDF / Email** through the signed document framework (`document_spec.py`). Owners can open only their own flat's invoice. Read-only; nothing is posted. |
| **Advance credit now relieves Sundry Debtors** | `database/estatehub.sql` (`fn_apply_advance_credit`) | Using an advance credit against a bill reduced the receivable but posted nothing, so the ledger showed more owed than the bill list (the money had been booked as income twice). It now posts Dr the income account / Cr Sundry Debtors (`journal` mode) for each amount applied. **Existing databases:** the fix applies to advances used from now on; earlier ones stay as posted and need a correcting journal from the Treasurer. |

**Demand-letter settings.** The letter asks the owner to pay within **7 days** (`DEFAULT_PAY_WITHIN_DAYS` in `app/services/bill_documents.py`; `demand_spec(..., pay_within_days=N)` overrides it per call). It is not yet a society setting. The wording says action may follow *"as the UP Apartment Owners Act 2010, the bye-laws and General Body resolutions allow"*, and that facilities may be discontinued only *"after the notice and approvals the law prescribes"* (s.22: more than 6 months' default, 7 days' notice, General Body resolution). It is a draft: have the society's advocate approve it before first use.

**Test notes.** `test_document_resolution_link_live.py` and a few other signing tests need `SECRET_VAULT_KEY` (the key society 1 was seeded with); without it they now skip instead of failing.

---

## Recent Changes — 20 Nov 2026

| Change | Files | Description |
|---|---|---|
| `onb_seat_all` fix | `app/dash_apps/callbacks/onboarding_callbacks.py:136` | Added `exc_out = None` initialization to prevent `NameError` on the success path after `PartialSeating` exception handling. |
| `sw_bf_file` fix | `app/dash_apps/callbacks/onboarding_wizard_callbacks.py:328–354` | Added admin role check and form refresh (returns body + marker) after filing brought-forward statements. |
| AuthZ manifest: 3 CA callbacks | `docs/authz_manifest.json` | Added `onb_ca_template` (legacy-gated), `onb_ca_files` (exempt), `onb_ca_file` (action: `enrollment.commit`). |

---

## 0. Getting started

### What you need

| Requirement | Notes |
|---|---|
| **Python 3.12** | CI uses 3.12; the pins in `requirements.txt` target a modern 3.11+/3.12 runtime. |
| **PostgreSQL 16** | The schema relies on PostgreSQL-specific DDL, deferred constraint triggers, statement-level TRUNCATE triggers and `pgcrypto`. SQLite is only a fallback DSN in `app/config.py`; it is **not** a supported application database. |
| **`pgcrypto` extension** | Created by the `CREATE EXTENSION IF NOT EXISTS pgcrypto;` statement at the top of `database/estatehub.sql` (needs a role that may create extensions); `migrate.py` and `reset_database.py` no longer create it separately. Used for receipt/ledger hashing. |
| Optional: Redis | Only for Server-Sent Events fan-out across gunicorn workers (`REDIS_URL`/`KV_URL`). Without it, SSE stays per-process. |
| Optional: SMTP | Password-reset and notification email. Without it, reset tokens are written to the server log. |
| Optional: VAPID keys | Browser push notifications (`pywebpush`). FCM additionally needs `firebase_admin`, which is **not** in `requirements.txt`. |

### Install

```bash
git clone https://github.com/anuragexpertise/Esatehub.git
cd Esatehub
python3 -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### Configure `.env`

There is no committed `.env.example`; create `.env` in the repository root (it is
git-ignored). At an absolute minimum:

```env
# Database — either a single URL or the PG* set
DATABASE_URL=postgresql://estatehub:estatehub@localhost:5432/estatehub
# PGHOST=localhost
# PGPORT=5432
# PGDATABASE=estatehub
# PGUSER=estatehub
# PGPASSWORD=estatehub
# PGSSLMODE=require                 # set to disable for a local non-TLS server

# Signing secrets (production refuses to boot with missing/known/too-short values)
SECRET_KEY=<at least 32 random characters>
JWT_SECRET_KEY=<at least 32 random characters>

# Wraps every society's per-purpose signing keys (Fernet, comma-separated for rotation)
SECRET_VAULT_KEY=<output of the command below>
```

Generate a vault key:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

**Which database wins differs between the web app and the CLI tools** — this is
deliberate and a common source of "I seeded the wrong database":

* the **web application** (`app/config.py::get_database_url`) prefers `DATABASE_URL`, then the `PG*` set;
* the **install/reset/seed scripts** (`database/db_config.py`) prefer a complete `PG*` set, and use `DATABASE_URL` only when `PG*` is incomplete. Each script prints the resolved host/database before writing.

The full environment-variable reference is in [§22](#22-deployment-environment-variables--database-operations).

### Create the schema and demo data

```bash
createdb estatehub                       # or use your managed Postgres database
python3 database/migrate.py --seed       # schema + legal-reference data + demo society
```

`database/migrate.py` applies `database/estatehub.sql` as **one transaction onto an
empty database** and refuses a database that already has tables. To rebuild from
scratch:

```bash
python3 database/reset_database.py --yes --after seed
```

There is no upgrade path: an existing database is rebuilt from `estatehub.sql` with the command above.

### Run

```bash
python3 run.py                           # development, http://0.0.0.0:8050
# or production-style:
gunicorn wsgi:server --workers 2 --threads 8 --timeout 120 --bind 0.0.0.0:8050
```

`PORT`, `HOST`, `FLASK_CONFIG` and `FLASK_DEBUG` are read from the environment.
`/` redirects to `/dashboard/`; `/health` reports database connectivity.

### Demo logins (after `--seed`)

| Login | Password | Lands on |
|---|---|---|
| `master@estatehub.com` | `Master@2024` | Master Admin |
| `admin@srr.com` | `Admin@2024` | Admin portal |
| `owner1@srr.com` | `Owner1@2024` | Owner portal |
| `vendor1@srr.com` | `Vendor1@2024` | Vendor portal |
| `guard1@srr.com` | `Guard1@2024` | Security portal |
| `accountant@srr.com` | `Accountant@2024` | Accountant portal |
| `supervisor@srr.com` | `Supervisor@2024` | Supervisor portal |
| `staff@srr.com` | `Staff@2024` | Staff portal |
| `auditor@srr.com` | `Auditor@2024` | Auditor portal |
| `president@srr.com` | `President@2024` | Owner portal + committee powers |
| `secretary@srr.com` | `Secretary@2024` | Owner portal + committee powers |

These are demo credentials for a seeded development database. Change or remove
them before exposing any environment; the seed also uses `Setup@2024` as the
demo society's step-up password hash.

### First checks after boot

```bash
curl -s http://localhost:8050/health
python -m pytest -q test -m "not postgres_integration"   # hermetic suite
python scripts/check_callback_guards.py                  # every Dash callback has @require_session
python scripts/inventory_endpoints.py --check            # endpoint inventory matches the reviewed manifest
```

---

## At a glance: for Secretaries, auditors, CAs and tax officers

EstateHub is built for **Uttar Pradesh Apartment Owners' Associations** (UP Apartment Act, 2010; UP Apartment Rules, 2011; Model Bye-Laws, 2011), with the Central tax laws layered on top. This page says, in plain words, what the software **enforces**, how you can **check** it, and what it deliberately **does not** do. The detail, with the code that does each thing, follows in [Statutory Compliance & Audit Assurance](#statutory-compliance--audit-assurance).

**How to read the claims.** Where a control is described, it is enforced **inside the database**, so a screen, a bug or a hurried user cannot get round it. Where something is only partly done, or not done, it is said in the same breath. The software prepares and protects the society's books; it does **not** file returns, give legal or tax opinions, or replace the society's CA and advocate.

### Six things the software will not let anyone do

1. **Quietly change the books.** A posted ledger line cannot be edited or deleted. A mistake is corrected only by a visible *reversal* entry that carries a reason. Each society's ledger is a hash chain, and its head is *anchored* with a signature the database itself does not hold, on a certificate the Secretary and Treasurer sign and file with the CA. So a rewrite after the fact shows.
2. **Post a voucher that does not balance, or that says nothing about what it is for.** An unbalanced voucher cannot be committed. A cash voucher, which has no cash leg by design, must name its source document and cannot exceed that document's amount. The signed daily cash book can record the cash actually counted, and a difference is flagged (there is no screen for entering the count yet).
3. **Reopen a year that has been locked.** After a year is closed, the Treasurer alone can lock it, with a written reason. From then on nothing can be posted into that year or any earlier one, and a signed ledger anchor is taken first.
4. **Apply a rule without showing its authority.** Each of the **53 UP rules** carries its source text and a status: **38 checked** against public sources by the maintainers, **13 provisional** and **2 disputed**; **none is yet marked verified by an advocate**, and the software says so. A rule change is dated and never retroactive, a lower layer (society, board) can tighten a rule but never loosen it, and every change is recorded. Eight of the 53 are statutory; the other 45 are bye-law, policy or engine defaults and are labelled as such.
5. **Pass a General Body resolution on a number someone typed.** Quorum and majority are worked out from the attendance and vote registers, each flat weighted by its undivided interest, against the **30% quorum floor** and the majority the decision type requires, measured against *all* owners, not only those who voted. The registers are frozen once a resolution passes.
6. **Hide a tax assumption.** A cash receipt of **₹2,00,000 or more from one payer in a day** is refused. TDS sections and rates are dated rows. **GST is charged only when the society's turnover under s.2(6) clearly exceeds ₹20 lakh** and a member's monthly charge exceeds ₹7,500. Where the books cannot tell (contested heads such as deposit interest or sinking funds), GST is **held and flagged for the CA**, never charged on a guess.

### What each reader can check

| If you are the… | You will want to see | Where |
|---|---|---|
| **Secretary / Managing Committee** | Who can do what: the admin and secretary hold no finance powers, the accountant prepares and posts, the Treasurer approves, reverses and locks. Arrears and defaulter lists, the bye-law 49 filing calendar, and open compliance flags. | §5 Governance; §4 Audit readiness |
| **Legal auditor** | The catalogue of Acts, Rules and Bye-laws (21 instruments in the seeded catalogue), each rule's source and status, the append-only record of rule changes, and the register behind every resolution. The s.22 service cut-off check advises only and never cuts a service itself. | *How the rules are followed*; §5 |
| **Chartered Accountant** | Ledger integrity and cash-voucher reports, the year-end closing report, the GST aggregate-turnover worksheet, the TDS quarterly workbook, the mutuality working paper, and the anchor certificates. | §1, §2, §3, §4 |
| **Income-tax officer** | Income tagged *mutual* or *non-mutual*; the cash-receipt ceiling; TDS thresholds and PAN rules; the audit trail of who changed what. And, plainly, what is **not** computed (below). | §2 |

### Check it yourself in fifteen minutes

With read access to a society's database (a read-only account is enough), run these. An empty result is the good answer for the first three.

```sql
SELECT * FROM fn_verify_ledger_chain(<society_id>);              -- is the ledger chain intact, and does it match every signed anchor?
SELECT * FROM fn_ledger_integrity_report(<society_id>);          -- any voucher out of balance?
SELECT * FROM fn_cash_voucher_report(<society_id>) WHERE NOT amount_checked;   -- which cash vouchers are not amount-checked?
SELECT * FROM fn_gst_turnover_gate(<society_id>, <financial_year>);            -- GST gate: bounds and state
```

On a **test** copy, try to alter a posted entry (`UPDATE transactions SET amount = amount + 1 …`, or `TRUNCATE transactions`): the database refuses both. The full list of checks is in [*Verify it yourself*](#verify-it-yourself).

### What we do not claim

- **Not a return filer.** No income-tax computation, no return, no TRACES filing, no GST return. Exports are working papers for the CA.
- **Section 80P / 80AC, Form 26AS reconciliation and e-invoicing are not built.** The mutuality summary does not apportion common expenses, and takes no account of depreciation or carried-forward losses.
- **DPDP Act, 2023: the machinery is built, but compliance is not certified.** A versioned notice, per-purpose consent records, a rights register, profile-only erasure with blockers, a breach register, retention rules and a grievance-officer contact all exist (see §6). The statutory parameters (response period, lawful basis, notice effective date, retention length) are marked **[Verify]** until the society's adviser confirms them, and breach *notification* to the Data Protection Board is not automated.
- **Not independently assured, and not "audit-grade".** No external CA review, advocate opinion per rule, or penetration test has been recorded (plan tasks 5.1 to 5.3). See [`docs/PHASE5_ASSURANCE.md`](docs/PHASE5_ASSURANCE.md).
- **Provisional citations stay provisional** until an advocate confirms each against the gazette text.
- **Some inputs are still typed by people.** The attendance register is keyed in by the Secretary, and Managing Committee decisions rest on the minutes. TDS rates and thresholds must be re-confirmed by the CA each year.
- **A database owner holding the signing key is outside these controls.** Against anyone with the owner login alone, the signed and filed anchors catch a rewrite, but only up to the last anchor, so anchoring must be scheduled and the application deployed on its restricted login. The repository does neither for you.
- **One screen is still not built:** recording the cash actually counted at the cash-book signing. `up_aoa_actions.sign_cashbook()` and `fn_cashbook_reconciliation` exist and are tested, but no card calls them, so a cash count cannot yet be entered from the UI. GST account classification **is** built (Admin → Financials → GST Accounts).

The complete, itemised list is [*Gaps we are open about*](#gaps-we-are-open-about).

### Evidence, and its limits

- **A critical review.** `ER.md` is a first-person, **unsigned** review of this codebase dated 16 Oct 2026 (removed from the working tree in commit `b6ca8f3`, 13 Nov 2026; recover it with `git show b6ca8f3^:ER.md`). It says itself that it did not examine the user-interface code, the full SQL line by line, or the exact bye-law text. It is a list of places where a CA or advocate would push back, **not an audit opinion**. Its findings and what has been done about each are in [*Review findings and remediation status*](#review-findings-and-remediation-status). A **signed** review by the society's own CA or advocate is the step that would carry weight, and this repository is arranged so that they can run every check above themselves.
- **Automated tests.** **1,214 test functions in 111 files** (`test/test_*.py`), 15 of them marked `postgres_integration`. The hermetic subset runs with no database; the live subset needs a seeded PostgreSQL 16 and `ESTATEHUB_LIVE_TESTS=1`. CI runs both, plus `pip-audit`, `bandit`, gitleaks, the callback-guard check and the endpoint-inventory check on every push — see [§24 Testing & CI](#24-testing--ci). A dated snapshot of an actual run is recorded in [§24](#24-testing--ci); the figure this README used to carry was historical and is not presented as current.
- **Honesty about status.** Every control below is marked ✅ implemented and tested, 🟡 partial, or ⬜ not yet built, and the ⬜ and 🟡 rows state the limit.

---

## Statutory Compliance & Audit Assurance

> **For Society Secretaries, Managing Committees, statutory / legal auditors, Chartered Accountants and Income-tax officers.**
> EstateHub is built first for **Uttar Pradesh Apartment Owners' Associations (AOAs)** under the *UP Apartment (Promotion of Construction, Ownership and Maintenance) Act, 2010*, the *UP Apartment Rules, 2011* and the *Model Bye-Laws notified 16 Nov 2011*, with the Central tax Acts layered on top. This section states **what the software enforces, where in the code, and how you can verify it yourself**. It also states, in the same table, what it does **not** yet do. A compliance tool that overstates itself is worse than none, so every claim below carries a status:
>
> ✅ **Implemented and tested** · 🟡 **Partial** (works, with a stated limit) · ⬜ **Not yet built** (do not rely on it)
>
> Nothing here is legal, tax or audit advice. The society's own advocate and CA remain the authority on interpretation; the software's job is to make their decisions enforceable, visible and reproducible.
>
> **Reviewed, not certified.** `ER.md` (removed from the working tree in commit `b6ca8f3`, 13 Nov 2026; recover it with `git show b6ca8f3^:ER.md`) is a critical, unsigned review of this codebase (16 Oct 2026) that lists where a CA, advocate or tax officer would push back; it is a focused first pass, **not an audit opinion**. Its findings, and what has and has not been fixed since, are in [*Review findings and remediation status*](#review-findings-and-remediation-status).

### How the rules are followed — in spirit, not just in letter

Most software "complies" by hard-coding a number. EstateHub is designed so that a reviewer can see *why* a rule applies, *who* changed it, and *what it can never be silently turned into*:

| Principle | What it means in practice |
|---|---|
| **Rules are data, with effective dates** | Every statutory threshold (petty cash ₹20,000; cheque above ₹2,500; arrears > 60 days; 15-day deemed No-Dues; s.22 notice periods; bye-law 49 deadlines) is a dated row in `regime_rule_parameters`, resolved by `fn_regime_param_num(society, key, on_date)`. A change in law is a new dated row, not a code edit, and history stays queryable. |
| **Four layers of authority; a lower layer can tighten, never loosen** | L0 Act/Rules (locked) → L1 Model Bye-Laws as adopted/varied (General Body, 2/3) → L2 Society policy (General Body) → L3 Board decision (Managing Committee, must be ratified by the General Body within 180 days, bye-law 47(1), or it lapses). Resolved by `fn_resolve_rule`. |
| **"Rule not applicable" is never reported as "compliant"** | If a society's legal regime does not define a rule, the engine returns *empty*, not a default and not a pass. `fn_bye_law7_eligibility` returns zero rows rather than "everyone eligible". |
| **Statute is never confused with policy** | A parameter is badged as statutory only once its provision is verified. Engine policy and society choices are labelled as such (`source_reference`), and provisional readings are marked *provisional until ratified by the General Body on an advocate's written opinion*. |
| **Rule changes cannot be back-dated** | A rule or bye-law change that would silently re-grade filings and eligibility already reported is refused (`regime_rules_admin.py`). Statutory keys additionally require the amending instrument to be cited, an explicit confirmation and a reason. |
| **The software advises; it does not act unlawfully on its own** | `fn_service_cutoff_check` reports blockers and the earliest lawful date for an essential-services cut-off under **s.22** (more than 6 months' default, 7 days' notice, General Body resolution, certified copy, one-month wait, displayed notice, appeal window) and the screen refuses to record a cut-off the check does not allow. It never cuts a service itself. |
| **Every change to a rule is itself audited** | `regime_rule_audit` is append-only; a database trigger rejects `UPDATE` and `DELETE`, and the change and its audit row commit in one statement. |

The full, source-cited catalogue of Acts, Rules, Bye-laws and Notifications for UP is held in the `legal_instrument_catalog` table and shown at **Master → RWA Compliance (UP)**, with the Central Acts and Rules (regime `CENTRAL`) on **Master → RWA Compliance- INDIA**; the society sees the same list in the Setup Wizard's *UP AOA Compliance* step. Rows are never deleted. Superseded instruments are retired with `status = 'superseded'` and a `last_verified_on` date.

---

### 1. Financial integrity

| Control | Status | How it works | Where to verify |
|---|---|---|---|
| **Double-entry ledger (preventive)** | ✅ | Every confirmed receipt and expense posts **paired Dr / Cr legs** to `transactions`, sharing one `journal_id`. A **deferred constraint trigger** (`trg_transactions_balance`) checks each journal at commit and refuses one that is out of balance, so an unbalanced voucher cannot be committed. `amount > 0` and `entry_side ∈ {Dr, Cr}` are database constraints. **All-cash vouchers** are different by design: Cash-in-Hand is *derived* (`fn_cih_balance_asof`) and wired into the balance sheet and cash book, so a cash voucher has no Cash-in-Hand leg and cannot be balanced by arithmetic alone. It is therefore checked against things **independent of it**. *(1) Provenance, fail closed:* every leg must name the document it is for (`source_table` + `source_id`); an unattributed one-sided cash voucher is **refused** (it used to be silently exempt, and the RCM remittance posting, which named no source, now does). *(2) Amount:* the cash that moved may not exceed the amount on the source document(s), which is compared for receipts, expenses, receivables, payables, owner-loan disbursements and owner-loan repayments (across several documents, against their sum); a single-leg receipt or expense must equal its document exactly. *(3) Direction:* a cash receipt brings cash in, a cash expense pays it out. *(4) Physically:* the signed daily cash book carries the **cash actually counted** (`closing_cash_declared`), reconciled against the derived balance by `fn_cashbook_reconciliation`; a difference raises a `CASH_COUNT_DIFFERS` compliance flag at signing. `fn_cash_voucher_report` lists every cash voucher with its `check_basis` (*amount equals document*, *amount within document*, *provenance only*, *reversal*), so a CA sees exactly which are amount-checked. *Limits:* sources whose documents carry no usable amount (assets, deposits, fund journals, bank transfers, RCM remittances) get checks 1 and 4 only and are reported as *provenance only*. A partial payment is checked against a ceiling, not an exact figure. Check 4 depends on the signers actually counting the cash; **there is no screen for the count yet** (it is `sign_cashbook(..., closing_cash=)`, with no caller in the UI). **Cash-in-Hand has deliberately not been made an explicit ledger leg:** that would mean rewriting the cash book, balance sheet and about 66 posting sites, with a real risk of double-counting cash, and the controls above give the independent check an explicit leg would only have restated. | `trg_transactions_balance`, `fn_journal_balance_problem`, `fn_cash_source_amount`, `fn_cash_voucher_basis`, `fn_cash_voucher_report`, `fn_cashbook_reconciliation`, `fn_ledger_integrity_report`; `test_cash_voucher_controls_live.py`, `test_accounting_integrity_live.py`, `test_scenario_b_receipt_ledger.py` |
| **Books must balance before a year closes or is locked** | ✅ | `fn_fy_closing_report` rolls every account up its parent hierarchy; a non-zero root total is a hard error. Year-end reserve appropriation **refuses to run on unbalanced books**, and `fn_lock_fy` refuses to lock a year while any journal dated up to it is out of balance (`fn_ledger_integrity_report`). | `fn_fy_close_reserve_appropriation`, `fn_lock_fy`; `test_scenario_g_fy_close.py` |
| **Posted ledger lines are immutable** | ✅ | `trg_transactions_immutable` refuses any `DELETE`, and any `UPDATE` other than the bank-reconciliation flags (an allow-list, not a block-list; amount, side, account, date, journal, mode, source, entity and creator are frozen). Receipts and expenses carry a source-document guard (`trg_source_doc_guard`). The society-to-ledger foreign key is `ON DELETE RESTRICT`, so deleting a society can no longer wipe its books. The former bank-reconciliation `DELETE FROM transactions` path now posts a reversal instead. *Limit:* `payables` and `receivables` are not yet under the same guard. | `trg_transactions_immutable`, `trg_receipts_source_guard`, `trg_expenses_source_guard` |
| **Reversal-only correction** | ✅ | A wrong journal is corrected only by `fn_post_reversal_journal(society, journal, reason, user, date)`: a mirror-image journal (Dr↔Cr, each leg linked through `reverses_id`, `is_reversal`, mandatory reason) dated no earlier than the original and in an open period. A second reversal of the same journal is refused. *Limit:* the owner-loan tables have no compensating-entry screen yet. | `fn_post_reversal_journal`; used by Bank Reconcile |
| **Ledger hash chain, signed anchors and a restricted role** | ✅ | Each society's ledger is a **SHA-256 hash chain** over `(journal, side, account, amount, date)` with a per-society sequence. `fn_verify_ledger_chain()` returns rows when a line was altered, a link broken or a row removed (**empty = intact**). A bare chain is tamper-*evident*, not tamper-proof: whoever can rewrite the table can recompute every hash. Three further layers address that. **(1) Signed anchors:** `fn_anchor_ledger_chain` records the chain head (sequence, hash, row count) in the append-only `ledger_chain_anchors`; the application signs it with the society's **`SIGNING_LEDGER`** HMAC key, wrapped under `SECRET_VAULT_KEY` and never held by the database (`app/security/ledger_anchor.py`; `LEDGER_ANCHOR_SECRET` is now only a legacy verification key for old anchors), and `certificate_text` prints a page for the Secretary and Treasurer to sign and file with the society's CA. `fn_verify_ledger_chain` now also checks every anchor, so a chain **rebuilt after an alteration no longer matches what was signed and filed**; an anchor is never taken on a chain that does not verify. `scripts/anchor_ledgers.py` anchors every society and can verify all signatures (run it from a scheduler on a host that is *not* the database host). **(2) TRUNCATE guards:** `TRUNCATE` bypasses row-level triggers and used to bypass the ledger and audit protections; statement-level triggers now refuse it on the ledger, audit log, rule audit, FY locks, anchors and GST worksheets. **(3) A restricted database role:** `python database/app_role.py --apply` creates `estatehub_app`, which cannot truncate, create triggers, delete or update ledger lines (only the two bank-reconciliation flags), change audit/lock records, or call `fn_rebuild_ledger_chain`. Run as that login, **the application's normal work is unaffected**; the tests that fail under it are the ones that need owner privileges (creating functions, disabling triggers) or expect a trigger's message where the privilege check now refuses first. *Honest limits:* the chain covers only `(journal, side, account, amount, date)`; the other columns (mode, status, entity, source) are frozen by the immutability trigger and the restricted role but are **not in the hash**. Nothing constrains a **database owner or superuser who also holds the signing key**; against anyone with the owner login *alone*, the signed and filed anchors catch a rewrite, but only for entries **up to the last anchor**, so anchoring has to be scheduled (a cron job is **not** configured by this repo). The restricted role works only if the application is actually deployed to connect as it, and the owner's credentials kept off the application host. In development without a key, a random per-process key is used and signatures do not survive a restart. | `ledger_chain_anchors`, `fn_anchor_ledger_chain`, `fn_verify_ledger_chain`, `trg_no_truncate`; `app/security/ledger_anchor.py`, `scripts/anchor_ledgers.py`, `database/app_role.py`; `test_ledger_anchors_live.py` |
| **Year-end close is idempotent** | ✅ | `UNIQUE (society_id, financial_year)` on `fy_closures` makes a second close impossible, even under a race between two admins. | `fy_closures` |
| **Immutable audit trail** | 🟡 | `audit_events` records actor, role, society, action, resource, **before/after values (JSONB)**, reason, correlation id (ties one user action to the ledger and notification rows it produced), permission used, authorization-policy version and IP. A trigger raises an exception on any `UPDATE` or `DELETE`. When the caller supplies its transaction cursor the audit row commits or rolls back **with** the business change, so there is no un-audited write. Credential-like keys are stripped before logging. Other append-only logs cover rule changes, concern transitions, receivable payments and polls. *Limit:* the app connects as a single database role, so the trigger is the control; a database superuser can still alter the table. Production should `REVOKE` write access from the app role and back this table up separately (guidance is in the schema comments). Full coverage of every ledger write path has not been independently audited. | `audit_events`, `trg_audit_events_immutable`, `app/security/service_guard.py::audit_event` |
| **Tamper-evident receipt and expense numbering** | ✅ | On confirmation each receipt is issued a **SHA-256 number** computed over society, account, amount, timestamp, party, mode, date, source reference **and the previous confirmed receipt's hash** for that (society, account). The numbers therefore form a hash chain: altering, inserting or removing a historical receipt breaks every later link. Expenses are chained the same way. | `fn_compute_receipt_hash`, triggers `trg_receipt_hash_*` / `trg_expense_hash_*` |
| **Auditor-runnable chain verification** | ✅ | `fn_verify_receipt_chain(society, account)` recomputes every hash, checks each link and flags back-dated confirmations that follow newer ones. An auditor can run it independently of the application. | `fn_verify_receipt_chain`, `fn_verify_all_receipt_chains(society)`, `fn_audit_receipt_chain` |
| **Voucher / transaction numbering** | 🟡 | Every ledger leg gets `TXN-YYYYMM-NNNNNN` from a database sequence. *Limit:* the sequence is platform-wide, not per-society, and a rolled-back transaction can leave a gap. Receipt numbers are hash strings, not human serials; the auditor-facing serial is the TXN number. A per-society, gap-free voucher series is on the roadmap. | `fn_trg_transaction_number`, `seq_transaction_number` |
| **Maker–checker (segregation of duties)** | ✅ | Capabilities are **explicit sets with no wildcards**: the *Accountant* may prepare and post; the *Treasurer* may approve payments, reverse and reconcile; the *Secretary/Admin* manages roles, enrolment and polls but holds **no finance-approval capability**. The central `authorize()` decision point denies the preparer of an item approving, posting or reversing **their own item**. Tenant isolation is a hard deny, and a platform operator has no access to society data. Delegations (temporary maker/checker hand-over) are time-bound. *Limit:* per-item separation applies where the call site supplies the preparer's identity; `approval_steps` (multi-step approvals citing a resolution or bye-law clause) exists in the schema. | `app/security/authorization.py`, `policy.py`, `service_guard.py`; `test_rbac_policy.py`, `test_authorization_core.py`, `test_service_guard.py` |
| **Cash discipline (Model Bye-Laws 46-52; cash-receipt ceiling)** | ✅ | Cash payments above **₹2,500** are flagged in `compliance_flags`, or **refused** in `block` mode (the engine default, now also the default in the scheme packs the SQL is generated from, where it had silently still read `warn`). **Cash receipts:** the law is tested on the **day's total from one person**, not only the single receipt. A receipt that brings one payer's cash for the day to **₹2,00,000 or more** is refused in `block` mode, or flagged (`CASH_RECEIPT_LIMIT`) in `warn` mode. This is enforced by a **database trigger on `receipts`**, so no entry path can skip it, and re-checked if a receipt entered as UPI/cheque is confirmed as cash. The ceiling is the dated parameter `cash_receipt_limit`, with the statutory figure as fallback for any regime. The repo cites s.186 of the Income-tax Act, 2025 (s.269ST of the 1961 Act); three independent tax-publisher articles agree on that mapping, but **the bare Act text has not been checked**, so the parameter stays marked *provisional* until your CA confirms it. *Limit:* "one event" cannot be known to the engine, so only the day's total is tested. `fn_petty_cash_check` compares cash-in-hand with the **₹20,000** ceiling, and the **daily cash book must be signed** (bye-law 23(f)). The ₹2,500 and ₹20,000 figures stay **provisional until an advocate's opinion is stored against them**. | `fn_verify_expense`, `fn_check_cash_payment_limit`, `fn_check_cash_receipt_limit`, `trg_receipts_cash_limit`, `fn_petty_cash_check`, `cashbook_signatures`; `test_cash_receipt_limit_live.py` |
| **Earmarked funds kept ring-fenced** | ✅ | Corpus Fund principal is locked at the ledger (`accounts.statutory_lock_pct`; `fn_process_fund_utilization` refuses a draw that would breach it); Sinking, Repair and Major-Repair funds are segregated accounts; reserve appropriation from surplus is automatic at year-end at the society's configured percentage; income can be appropriated to a fund only through a confirmed, journalled step; each fund can route to its own bank account with per-account bank reconciliation. | `docs/UP_AOA_FUNDS.md`; `test_scenario_i/j/k_*`, `test_fund_controls_live.py` |
| **Period locking** | ✅ | A financial year is locked from a **panel on the FY Closing card**, by the **Treasurer alone** (`finance.period.close`; not the admin or secretary, who hold no finance powers, and not the accountant, who prepares). The lock is **irreversible**: `fy_locks` is append-only, a trigger on `transactions` (`trg_transactions_fy_lock`) then refuses any posting dated in that year **or any earlier one**, and corrections must be reversals dated in an open period. The panel shows what is needed: the year has ended, the year has been closed (the reserve appropriation is posted at close, and a locked year accepts no posting), every journal balances, the ledger hash chain verifies, and any receipts or expenses still pending are listed as a warning (they cannot be confirmed once the year is locked). Locking asks for a **written reason** and an explicit "I understand a locked year can never be reopened", and may cite a **passed resolution**. The server re-runs every check (the browser is never trusted), **takes and signs a ledger anchor first** (so a chain that does not verify blocks the lock, and the society holds evidence of what the ledger contained when the year was frozen), then locks, records the anchor against the lock, and writes an audit row. The locked year then shows its lock, reason and the anchor certificate to print, sign and file. *Limits:* a lock covers every earlier year as well (the panel says how many unlocked years it also locks); there is no way to unlock, by design. The society needs a **Treasurer assigned** (`user_role_assignments`) to lock anything. The *year close* button (reserve appropriation) may be used by the admin or the Treasurer; the lock itself is the Treasurer's alone. | `fy_locks`, `fn_lock_fy`, `fn_fy_lock_preview`, `fn_check_fy_lock`, `trg_transactions_fy_lock`; `app/services/fy_lock_service.py`; `test_fy_lock_screen_live.py`, `test_ledger_integrity_live.py` |
| **Receipts and expenses** | ✅ | Not edited in place; *cancelled* and *pending* are distinct states, and a posted fund journal cannot be un-posted (corrected by reversal as above). | README §20 |

---

### 2. Income-tax treatment

| Area | Status | What EstateHub does | What it deliberately does not do |
|---|---|---|---|
| **Principle of mutuality (working paper)** | 🟡 | Every income account is tagged `mutual` or `non_mutual` (`accounts.mutuality_nature`, database `CHECK`). Member contributions are mutual; bank/FD interest, rentals, cell-tower and advertisement income and guest event tickets are non-mutual. `fn_income_tax_summary_fy` now sits on `fn_income_expenditure_fy` (**profit-and-loss accounts only, accrual basis**), and the Mutuality Summary Excel (`income_tax_export.py`, `Decimal` arithmetic) is labelled a **working paper for the society's CA, not a return**. | **No apportionment** of common expenses between mutual and non-mutual heads, **no depreciation, no brought-forward losses**, no tax computation. The "non-mutual income − non-mutual expense" line is a starting point only. Apportionment needs a resolution-approved assumption, and that module is not built. |
| **Section 80P / 80AC** | ⬜ | **Not computed.** Whether any 80P deduction is available to an AOA assessed as an AOP, as opposed to a co-operative society, is a question for the society's CA. 80AC is likewise not modelled. The software neither claims nor calculates either. | No deduction schedule is produced. |
| **TDS on payments (vendors / contractors / professionals / rent)** | ✅ | `fn_compute_tds_pct` and `tds_compliance.py` are a single choke-point for **section, rate, threshold and PAN-vs-no-PAN** (194A, 194C, 194H, 194-I, 194-IA/IB/IC, 194J). Section rates are now **effective-dated rows** (`effective_from`/`effective_to`), so a return for FY 2024-25 and one for FY 2026-27 each use the figures in force, and each row carries `act_version` (`IT1961` / `IT2025`) and `section_2025` (the Sec 393 reference). Thresholds use a strict "exceeds" test (194-IA is inclusive). 194H (₹20,000 from 1-Apr-2025) and 194-IB (2% from 1-Oct-2024) were re-derived. | **Limits, confirm each figure with your CA:** other 1961-Act rows for 1-Apr-2025 to 31-Mar-2026 were not re-derived; 194A's threshold for a society paying interest is unverified; 192A has no 2025-Act row; rent is a per-*month* test in the 2025 Act but the engine tests one bill at a time; 194-IA and 194Q need inputs the engine does not hold. |
| **TDS return support (Form 26Q)** | 🟡 | `tds_export.py` produces a **26Q-shaped quarterly workbook** with per-deduction records (date, section, rate, PAN, amount, TDS) for the CA to transcribe. The society's TAN can be entered in the Setup Wizard; it is optional. | It is **not** a TRACES integration and does not e-file or generate challans. |
| **Form 26AS / AIS reconciliation** | ⬜ | **Not built.** The society's TDS-deducted records can be exported for comparison, but there is no automated match against 26AS or AIS. | |
| **Return of income, tax audit** | 🟡 | Out of e-filing scope by design: EstateHub is a **books-of-account** system, not an e-filer. A **provisional s.44AB flag** exists (`fn_tax_audit_flag`, effective-dated `tax_audit_thresholds`, both figures marked provisional): it warns from 80% of the limit; the CA decides. | |
| **Statute version (Income-tax Act, 2025)** | 🟡 | The 2025 Act applies from **1 April 2026**. TDS rows now carry both the 1961 section and the Sec 393 reference, and the 1961 rows end on 31-Mar-2026. **Not yet done:** dual 1961/2025 references on the 26Q-shaped export header, on depreciation, disposal and audit-threshold labels, and on the statutory wizard rows. Those still cite 1961-Act sections (43(6)(c), 50, 139(1), 44AB). | |

---

### 3. GST

| Rule | Status | Implementation |
|---|---|---|
| **Member-charge threshold** (CGST Act s.22(1); Notification 12/2017-CT(R), Entry 77; Circular 109/28/2019-GST) | ✅ | Billing (`fn_auto_generate_receivables`) levies GST only when the apartment's monthly taxable charge **exceeds ₹7,500** (`gst_per_member_monthly`) **and** the gate on the society's **aggregate turnover (s.2(6))** reads *above* the ₹20 lakh threshold (`gst_turnover_lakh`); both are rows in `state_compliance_thresholds`. **The turnover is a classified worksheet, not a credit-side sum.** The old figure added every credit to every credit-natured account, so it counted GST payable (tax is *excluded* by s.2(6)), funds, capital and liabilities (not supplies), and *dropped* exempt supplies (which s.2(6) *includes*). Now each credit-natured account carries a class (`accounts.gst_supply_class`): **taxable**, **exempt** (counted), **not_a_supply** or **tax** (not counted). Exempt, not-a-supply and tax classes need a reference to the CA's or advocate's advice. The unambiguous heads default sensibly (member maintenance and society charges taxable; GST payable accounts tax; capital, reserves and liabilities not a supply; "Exempt Income" exempt), and **contested heads (interest, rent, tickets, fines, sinking/repair/corpus funds) stay *unclassified*: the software does not guess.** Because unclassified amounts are real, the gate has **three states**: *above* (classified supplies alone exceed the threshold: GST charged), *below* (even counting every unclassified credit it is within the threshold: not charged), and *indeterminate* (the threshold falls between the two bounds: **GST is not charged to members**, a `GST_TURNOVER_INDETERMINATE` compliance flag is raised once per society and year, and the CA classifies the open accounts). Charging tax that may not be due is the worse error, so doubt is never resolved in that direction. The RCM "registered person" gate uses the same test. A dated worksheet can be saved and confirmed against a CA reference (`gst_turnover_worksheets`, immutable once confirmed), and the GST export has an *Aggregate Turnover* sheet. The export's old "Total Turnover" column, which also added the GST collected, now shows the value of supplies excluding GST. If no `gst_rates` row exists, billing raises an error rather than silently charging 0%. *Limits:* it uses **the society's own books only**: s.2(6) is PAN-wide and all-India, so a society with other registrations must add them. The classification is the CA's judgement, and **there is no screen to classify accounts yet**; today it is `fn_set_gst_supply_class` from SQL. Societies that collect sinking/repair funds or earn deposit interest will usually see *indeterminate* until the CA classifies those heads. | `fn_gst_turnover_lines`, `fn_gst_turnover_gate`, `fn_gst_default_supply_class`, `fn_set_gst_supply_class`, `fn_save_gst_turnover_worksheet`, `fn_confirm_gst_turnover_worksheet`; `test_gst_turnover_live.py` |
| **Rates with effective dates** | ✅ | CGST/SGST come from `gst_rates` (`effective_from` / `effective_to`) in force for the billing month, replacing any hard-coded 18%. |
| **Sinking / repair fund treatment** | ✅ | `fund_gst_exempt` now **defaults to FALSE** (sinking and repair contributions are inside the taxable base). Setting it to TRUE is refused by the database (`ck_fund_gst_exempt_authority`) unless a **resolution reference and a CA/advocate opinion reference** are both recorded. The authority wording is copied onto each exempt line (`receivables.gst_exempt_authority`, via `fn_gst_exemption_authority`) and printed on the receipt and on the bill's detail view. |
| **Reverse charge (RCM) and ITC** | ✅ | RCM on unregistered-vendor supplies is computed; **CGST/SGST/IGST Payable and ITC-Receivable** are separate ledger accounts; inter-state supply is determined from `societies.state` and `vendors.state`. |
| **Returns support** | 🟡 | `gst_export.py` / `rcm_export.py` produce **GSTR-1 / GSTR-3B-shaped summaries** and an RCM register for the CA. EstateHub does not file returns. |
| **E-invoicing (IRN / QR)** | ⬜ | **Not implemented.** E-invoicing applies only above a notified aggregate-turnover threshold, which a typical society will not reach, but the CA should confirm for each society. |
| **GST registration decision** | 🟡 | The ₹20 lakh gate drives *whether tax is billed*; it does not register the society or issue a GSTIN. Registration remains the society's act. |

Tests: `test_scenario_gst_summary.py`.

---

### 4. Audit readiness

Everything below is produced from the ledger on demand. It is not re-keyed, so the report and the books cannot drift apart.

| Report / register | Status | Source | Notes for the auditor |
|---|---|---|---|
| **Financial statements** (Receipts & Payments, Income & Expenditure, Balance Sheet, Depreciation, Capital Account, asset holdings) | ✅ | `financial_statements_export.py`, `fn_income_expenditure_fy`, `fn_balance_sheet_fy` | Carries an authorisation footer for the Secretary's signature. |
| **FY closing report / trial-balance roll-up** | ✅ | `fn_fy_closing_report`, `ledger_export.py` | Hierarchical roll-up with a root-must-be-zero check. Exports a per-account ledger workbook and index. |
| **Cash book** (day-wise, with daily signature status) | ✅ | `cashbook_export.py`, `fn_cashbook_paired_v3` | Bye-law 23(f) signature tracked per day. |
| **Bank reconciliation** | ✅ | Admin → Bank Reconcile | Per-bank-account statement upload, exact and fuzzy matching, manual reconcile. |
| **Receipt chain verification** | ✅ | `fn_verify_receipt_chain` | Independent re-computation of every hash (see §1). |
| **Ledger chain, integrity and cash-voucher reports** | ✅ | `fn_verify_ledger_chain` (empty = intact, and matches every signed anchor), `fn_ledger_integrity_report` (journals out of balance today, including legacy data the trigger never saw; correct by reversal), `fn_cash_voucher_report` (every all-cash voucher, the Cash-in-Hand movement inferred for it, and its `check_basis`), `fn_cashbook_reconciliation` (counted cash against the books, per signed day). | A CA can filter the cash-voucher report to `check_basis = 'provenance only'` to see exactly which vouchers are not amount-checked. |
| **Mutuality summary** | ✅ | `income_tax_export.py` | See §2. |
| **GST summary / RCM register** | ✅ | `gst_export.py`, `rcm_export.py` | See §3. |
| **TDS quarterly (26Q-shaped)** | ✅ | `tds_export.py` | See §2. |
| **Defaulter and arrears lists** | ✅ | `fn_get_standing`: the single defaulter definition behind No-Dues/NOC, poll voting, bye-law 7 and s.22; `fn_bye_law7_eligibility`; `fn_s20_recovery_candidates` (s.20(2)) | The same definition is used everywhere, so the lists cannot disagree. |
| **Bye-law 49 filing calendar and owner/loanee lists** | ✅ | `fn_statutory_calendar`, `aoa_statutory_filings`, `fn_aoa_owner_list`, `fn_aoa_loanee_list` | Audited statement by **31 Jul**, copy to the competent authority by **15 Aug**, summary to owners within **15 days**; Excel download of both lists. |
| **Transfers, No-Dues, purchaser statement** | ✅ | `fn_record_apartment_transfer`, `fn_nodues_certificate_status`, `fn_issue_purchaser_statement` | Bye-law 39 fee (½%) levied to the Major Repair Fund; 15-day deemed No-Dues; s.23(2) statement frozen as at transfer date. |
| **Owner loans (bye-law 3(1)(f))** | ✅ | `fn_disburse_owner_loan`, `fn_repay_owner_loan` | A **passed General Body resolution is mandatory**; the cash limit applies. |
| **Rule-Application Register; signed per-FY Compliance Certificate** | ⬜ | Not built. The review recommends an export linking each posting to the rule key, layer, decision, resolution number, advocate-opinion reference and effective dates, and a signed snapshot per financial year. | |
| **Member-wise ledger / Form 26AS match** | 🟡 / ⬜ | Receivables and payment history are available in the apartment profile and the account ledger. 26AS match: not built (see §2). | |
| **Independent assurance (plan 5.1 to 5.4): CA review, advocate opinions per rule, penetration test, per-release check of the Income-tax Act 2025 transition and the July 2026 IFMS amendment** | 🟡 | `assurance_engagements`, `assurance_findings`, `rule_opinion_references`, `release_verifications`, `app/services/assurance.py`, `scripts/release_check.py`, [`docs/PHASE5_ASSURANCE.md`](docs/PHASE5_ASSURANCE.md) | The records and gates are built and tested; **no review, opinion or penetration test has been done yet**, so all of it is provisional. `fn_assurance_label()` says so, and "audit-grade" may be used only when `scripts/release_check.py status` exits 0. A stored reference proves a document was filed, not that it is sound. |

---

### 5. Governance

| Area | Status | What is enforced |
|---|---|---|
| **Meetings and resolutions** | ✅ | General Body (GBM), Extraordinary (EGM) and Managing Committee meetings are recorded with **quorum flag, minutes reference, notice date and sent date, agenda, venue, chair, adjournment link, requisition reference and minutes sign-off**. Resolution validity is now **enforced in the database**, not only in Python: `ck_resolution_passed_consistency` ties `passed` to `status = 'passed'` and requires a majority reached and a passed-on date; `trg_resolutions_validity` refuses a passed resolution at a meeting with no quorum, and **freezes** a passed resolution (no edit of meeting, wording, tallies or status; no delete). `fn_rule` activates a rule only if its linked resolution **has actually passed**. For General Body decisions, quorum (**30%**, bye-law 9) and the majority are computed from the attendance and vote registers (next row), weighted by undivided interest (bye-laws 2(e), 8). |
| **Majorities by decision type** | ✅ | `decision_types` carries `majority_pct` and `majority_basis`: 2/3 of all votes for adopting or varying a bye-law, or for setting society policy; 51% with quorum for ordinary resolutions; simple committee majority for Board parameters, which then require ratification. Dropping a Model clause requires 2/3 **and** an advocate's opinion reference, and is never allowed for statute-backed clauses (bye-laws 7, 39, 49, 55). |
| **Provisional → active** | ✅ | A choice saved without a resolution is *provisional* and ignored by the engine. It becomes active only when a **passed resolution of the right type, in the same society, at a valid meeting** is linked. |
| **Board decisions must be ratified** | 🟡 | `loa_ratification` tracks every Layer-3 decision. If the General Body does not ratify within **180 days** (bye-law 47(1)), `fn_expire_overdue_ratifications` lapses it, `fn_rule` reverts to the layer beneath, and a `RATIFICATION_EXPIRED` **compliance flag** is raised. *Limit:* postings already made under the decision are **not reversed automatically**, because no posting is linked to the decision that authorised it. The reversal is a manual `fn_post_reversal_journal`, and the job must be scheduled. |
| **Voting rights** | ✅ | Bye-law 7: owners with arrears beyond **60 days** may not vote or stand for the Board (`fn_bye_law7_eligibility`; whether "year" is the financial or calendar year is contested, so it is a switchable parameter, default financial year). |
| **Online polls** | ✅ | One vote per apartment; the eligible-voter set is **frozen at poll creation**; **secret ballot by design**: "who voted" and "what was chosen" live in two tables that cannot be joined (no user, apartment, id or timestamp on ballot rows), and admins receive counts only. A poll that misses quorum or majority is **not declared**. Online polls are labelled as *not* General Body resolutions where the bye-laws require in-person quorum. |
| **Role boundaries** | ✅ | Secretary/Admin (roles, enrolment, polls, concerns, events) ≠ Accountant (prepare/post) ≠ Treasurer (approve, reverse, reconcile) ≠ Owner (own dues and vote only). Cross-society access is a hard deny; the role is read from the **server-side session**, never from the browser. |
| **General Body tally: derived from the registers** | ✅ | A General Body resolution is **passed from the attendance and vote registers, not from typed percentages**. The secretary lists the flats present in person, present by proxy, and voting FOR / AGAINST / ABSTAIN; each flat is weighted by its **undivided interest** (snapshotted from the apartment record, at the same 6-decimal precision), and the database derives `owners_present_pct` and `votes_for_pct` as shares of **all** owners' undivided interest, the legal denominator (bye-laws 2(e), 8), **not** of the votes cast. `fn_pass_resolution` checks quorum (floor = the Model Bye-Laws' 30%, which a society may raise but never lower) and the decision type's majority, then passes the resolution, rejects it (*Not carried*) or leaves it a draft (*Quorum not met*). `trg_resolutions_validity` refuses any other route: a typed figure that differs from the registers, an empty register, or a direct insert as "passed". Both registers are **frozen** once a resolution has passed on them, and `meetings.quorum_met` is set from the derived figure for General Body decisions. *Limits:* the register is still **keyed in by the secretary**: the software cannot prove who attended (no signed attendance sheet or owner-side confirmation yet), and the validity of a **proxy** is not checked. Every active flat needs an undivided-interest percentage (Act s.5(2)) or the tally is refused. **Managing Committee decisions** still rest on the committee minutes and take a typed percentage. | `fn_resolution_tally`, `fn_record_resolution_register`, `fn_pass_resolution`, `trg_resolutions_validity`, `trg_register_freeze`; `test_resolution_registers_live.py` |
| **Limit: thresholds under legal review** | 🟡 | Voting thresholds not yet verified against the gazette text are marked **provisional** on screen and in the resolution form until the General Body ratifies them (`RATIFY_VOTING_THRESHOLDS`) on a written advocate's opinion. The open items for the advocate (bye-law 58, droppable clauses, 2/3 reading for loans and fund appropriation, clause-numbering) are listed in *Legal hierarchy and decision procedure*. |

---

### 6. Data and privacy (DPDP Act, 2023)

**Status: the DPDP controls are implemented, but this is not a certification.** EstateHub
holds personal data of owners, tenants, family members, vendors and security staff
(names, contact details, ID-proof and photo images, vehicle and visitor records), so
the Act applies to the society as Data Fiduciary. The product now carries the
notice, consent, rights, retention, breach and grievance machinery; the legal
parameters behind it are marked **[Verify]** until the society's adviser confirms
them (`app/services/dpdp_service.py` centralises them).

| Control | Status | Detail |
|---|---|---|
| Tenant isolation | ✅ | Every record is scoped by `society_id`; cross-society access is denied centrally. |
| Least-privilege access | ✅ | Explicit capability sets, no wildcards (see §1 and §5). |
| Credential protection | ✅ | Werkzeug scrypt/pbkdf2 password, PIN and pattern hashes; one password policy; server-side Flask-Login session plus JWT; vault-wrapped signing keys; credential-like keys stripped from audit records. (`passlib`/`bcrypt` are pinned but unused.) |
| Secret ballot | ✅ | Vote choice cannot be linked to a voter (see §5). |
| Masked sensitive logs | ✅ | Audit redaction (`pii_masking.redact_for_audit`) and QR re-issue logs that mask nonces to their last two digits. |
| Purpose-bound access trail | 🟡 | `audit_events` records who did what, with a reason, policy version and correlation id; read-access logging of personal data is not comprehensive. |
| Notice and **consent records** | ✅ | `privacy_notices` is versioned per society (title, body ≥100 characters, effective dates, current flag) and a notice gate holds every user before the dashboard. `consent_records` stores per-purpose consent with the notice version and a withdrawal time; dues and gate safety are recorded as `legitimate_use` **[Verify]**, optional purposes as `consent`. Draft notices carry a "pending legal review" banner. |
| Data-principal rights (access, correction, **erasure**, nominee, grievance) | ✅ / 🟡 | `rights_requests` records type, due date (`RESPONSE_DAYS = 30`, **[Verify]**) and outcome. Erasure blanks the **profile** only, after a 48-hour notice, and only when `fn_erasure_blockers` reports no blocker (`fn_erase_person_profile`); it never touches ledger rows. Self-service is through Privacy in Settings, not a separate portal. |
| **Retention and deletion schedule** | 🟡 | `retention_rules` (default 5 years, configurable per society) are read by `retention_engine.sweep_all_societies`, which the in-process retention loop calls once a day. **That function currently only lists each society's rules and returns empty placeholder results; it reports and purges nothing**, so no deletion schedule is enforced yet (see O1 in §19). Whether any Act requires a longer period for a class of record is still a question for the CA (`docs/PHASE0_TRACKER.md`, task 0.4). |
| Breach notification workflow | 🟡 | `breach_register` records incidents and statuses. **Notification** to the Data Protection Board / affected persons is an operational process, not automated. |
| Grievance officer / contact | ✅ | `societies.grievance_officer_name/email/phone` are shown on the login page and in every notice; a grievance is one of the request types in the rights register. |

Even with these controls, the society should adopt its own written privacy and
retention policy and restrict ID-proof images to the roles that need them.

---

### Review findings and remediation status

`ER.md` is a critical review of this codebase written to find the places where a CA, advocate, auditor or tax officer would push back. It was kept in the repository unedited until it was removed from the working tree in commit `b6ca8f3`, 13 Nov 2026; recover it with `git show b6ca8f3^:ER.md`; read the findings there in full. The table shows what has been done about each one. Statutory figures in the review are marked *Verified*, *Verify* or *Code-only*; **please treat anything marked *Verify* as unconfirmed until your CA or advocate confirms it.**

| Finding | Status | What changed, and what has not |
|---|---|---|
| **A-01** Posted ledger lines were editable and deletable | ✅ Done, with limits | Append-only `transactions`, reversal-only correction, society FK `RESTRICT`, per-society hash chain, now with signed anchors, TRUNCATE guards and a restricted application role (see §1). `payables` / `receivables` not yet guarded. The owner/superuser remains outside the controls; only the signed, filed anchors cover a rewrite by them. |
| **A-02** Double-entry was detective, not preventive | ✅ Done, with limits | Deferred balance trigger. All-cash vouchers (no Cash-in-Hand leg, by design) are now refused when unattributed, amount-checked against their source document where it carries one, direction-checked, and reconciled daily against the cash counted at signing. Not done, deliberately: an explicit Cash-in-Hand leg. No screen for the cash count yet. |
| **A-03** Income-tax summary was not a computation | 🟡 Partly done | Rebuilt on accrual P&L accounts and relabelled a working paper. The old function referenced a non-existent column and could not run. No expense apportionment, depreciation or brought-forward losses. |
| **A-04** No period lock | ✅ Done | Database-enforced lock, now with a Treasurer-only screen that checks the year is closed, balanced and chain-verified, anchors the ledger, records a written reason and (optionally) a passed resolution, and audits the act (see §1). Irreversible by design. |
| **T-01 / T-02** TDS stale; Income-tax Act 2025 absent | 🟡 Done, with limits | Effective-dated rows, `act_version`, `section_2025`; see the §2 limits. Every figure to be confirmed by your CA. |
| **X-01** Fund GST toggle defaulted to exempt | ✅ Done | Default FALSE; TRUE needs resolution, opinion and who gave it. The authority is copied to `receivables.gst_exempt_authority` and prints on the receipt and bill detail. |
| **X-02** Turnover is a credit-side sum; 0% GST on a missing rate | ✅ Done, with limits | Missing rate raises. Turnover is now a classified s.2(6) worksheet with a three-state gate, an export sheet and the **GST Accounts** classification screen (CA/Treasurer/Secretary). Own books only, not PAN-wide. |
| **G-01** Resolution validity only in Python | ✅ Done | CHECK, quorum trigger, freeze, `fn_rule` requires a passed resolution. |
| **G-02** Self-attested vote tallies | ✅ Done, with limits | General Body resolutions pass only from the registers (see §5). The register is still keyed in by the secretary, and Managing Committee decisions still rest on typed minutes. |
| **G-03** Thin meeting record | ✅ Already in base | Notice, agenda, chair, adjournment, sign-off fields present. |
| **G-04** Ratification expiry cosmetic | 🟡 Partly done | Compliance flag on expiry; no automatic reversal. |
| **C-01** Cash rules mis-framed | ✅ Done | Ceiling is a dated rule parameter; day's total per payer tested; enforced by trigger on every insert path; `block` default now consistent between SQL and scheme packs; 40A(3) on the expense side only. The 269ST → s.186 mapping stays *provisional* pending the CA. |
| **I-02** Arrears interest | 🟡 | No silent default rate. No cap check against any bye-law/Act limit and no simple-vs-compound declaration on the invoice. |
| **G-05** Gazette citations self-verified | ⬜ Needs an advocate | Several bye-law numbers and the ₹2,500 ceiling remain **provisional** until an advocate's opinion is stored against each (`advocate_opinion_ref`). |
| **G-06** No delegation-of-financial-powers ladder | ⬜ Decision made (24 Oct 2026); build planned | Owner decision: optional per-society ladder, default Rs 20,000 (bye-law 49) for Secretary or Treasurer, resolution plus 2 office-bearers above it. Not built: plan task 2.5. No "spend before approval → ratify" state yet. |
| **I-01** Depreciation rates / Act versions | ⬜ | Rates live in per-account data; confirm against the CA's schedule. |
| **X-03** Proportionate ITC reversal on exempt supplies | ⬜ | Sec 18(6) disposal reversal exists; proportionate reversal of common-input ITC for exempt supplies not found. |
| **Review §7** Ratification-of-Irregular-Item register | ⬜ | A single record for exceptions (expense before approval, emergency spend, arrears write-off, interest waiver, and similar) with reversal on reject/expire. New module. |
| **Review §8.7** Rule-Application Register; Compliance Certificate | ⬜ | New exports. |
| **Hygiene** `float` in money paths | ✅ | Rupee amounts that are added, compared, stored or matched use `Decimal` through `database/money.py` (fund withdrawals and balances, bank statement lines and matching, salary and purchase values, I&E totals, TDS on the printed expense). The remaining `float(` calls are percentages, rule parameters, display formatting or JSON/Excel edges, each listed with its reason in [`docs/FLOAT_AUDIT.md`](docs/FLOAT_AUDIT.md) (Plan v4 C.9; `test_money_paths_decimal.py`). |

Owner decisions taken on 24-25 Oct 2026 are in the *Decisions record* at the end of `ER.md` §9 (see above for where to find it). The questions waiting for an advocate or CA are listed in [`docs/PHASE0_ADVISER_QUESTIONS.md`](docs/PHASE0_ADVISER_QUESTIONS.md), and Phase 0 progress is in [`docs/PHASE0_TRACKER.md`](docs/PHASE0_TRACKER.md).

### Who signs what

Status marks: ✅ built, 🟡 partly built, ⬜ planned (Gold-Standard Plan v3, no longer in the tree; the current plans are in `.kilo/plans/`). A password confirmation records who confirmed; it is **not** a legal e-signature, and whether it satisfies the bye-laws and the IT Act is a question for the society's advocate. Keep signed paper minutes.

| Record | Today | Planned signers | Sealed with | Status |
|---|---|---|---|---|
| Ordinary expense | Accountant prepares; Treasurer or President approves; nobody approves their own item; no amount ladder | Up to ₹20,000 (bye-law 49, adjustable): administrator verifies. Above, or when the same payee's bills within 30 days add up above it: a Managing Committee resolution reference plus at least 2 different serving office-bearers (adjustable 1 to 5) who confirm with their own password; nobody signs a payment to their own flat. Verification is refused until this is met | `SIGNING_AGREEMENT` | ✅ (Approve / Decline panel on a pending expense) |
| Fund withdrawal | Managing Committee tab lists pending withdrawals with Approve and Decline (the signer's password is re-checked); a decline stops the withdrawal and a wrong password records nothing; the amount, accounts and approval reference cannot be edited once sealed; the withdrawal cannot complete until its resolution is passed and linked | Same engine for the amount ladder as expenses | `SIGNING_AGREEMENT` | ✅ (Plan v4 C.5; `test_fund_withdrawal_approval_live.py`) |
| Document to resolution link | NOC, agreement, minutes, expense and fund-withdrawal documents can be linked to a **passed** resolution of the same society from the Sign panel; a sealed document's link cannot change; a withdrawal cannot complete without it | Same | `SIGNING_AGREEMENT` | ✅ (Plan v4 C.4; `test_document_resolution_link_live.py`) |
| Adviser decision | Governance page, **Adviser Decisions** tab: the administrator, Secretary or Treasurer fills in the advocate's, CA's or auditor's reference and PDF; the Secretary and the Treasurer each approve with their password; changing a confirmed row voids its approvals | Same | `SIGNING_AGREEMENT` | ✅ (Plan v4 C.6) |
| GST account classification | Governance page, **GST Accounts** tab: the CA, the Treasurer (or the Secretary when none is seated) classify each income and fund account as taxable, exempt, not a supply or GST payable, with the advice reference required for all but taxable; the tab shows the turnover gate (above, below, or undecided) and the admin sees it read-only. No SQL needed | Same | n/a | ✅ (Plan v4 C.6; `test_adviser_gst_screens_live.py`) |
| NOC | Admin issues; the Secretary's signature image prints | Admin prepares, Secretary signs, system confirms no dues. Anyone can check a printed NOC at `/verify/noc/<id>` | `SIGNING_NOC` | ✅ (Sign panel on the NOC card) |
| Agreement | Admin creates it at setup; no signing recorded | President and Secretary for the society; platform operator for the platform. Editing is blocked once sealed | `SIGNING_AGREEMENT` | ✅ (Sign panel on the Agreement card) |
| Resolution and minutes | General Body **and Managing Committee** tallies are derived from registers (committee register added in Phase 1); `minutes_signed_by` is not yet set by anything | Chair and Secretary sign; system records the tally (and the vote register's hash). Editing a sealed resolution or minutes is blocked; `minutes_signed_by` is set when sealed | `SIGNING_AGREEMENT` | ✅ (Governance > Meetings and Resolutions > Signatures) |
| Poll result | Admin declares | Secretary or President declares; system seals the tally only (no voter identity appears in a signed poll record) | `SIGNING_AGREEMENT` | ✅ (Sign panel on a declared poll) |
| Ledger anchor certificate | **Signed by the application with the society's `SIGNING_LEDGER` key** (key version recorded); Secretary and Treasurer sign the printed copy and file it with the CA | Same, and each also signs in the app. A per-financial-year compliance certificate (every check with result and date, every provisional item) is signed with this key and has a public page at `/verify/certificate/<id>` showing only the year, overall result and date | `SIGNING_LEDGER` | ✅ certificate; 🟡 officers' in-app signatures |
| QR gate passes, receipts, NOC tags | Signed with the society's `SIGNING_QR` key; reissue confirmed by the admin's step-up password | Unchanged | `SIGNING_QR` | ✅ |

**Keys.** Each society has four random keys (`SIGNING_QR`, `SIGNING_NOC`, `SIGNING_AGREEMENT`, `SIGNING_LEDGER`), wrapped under `SECRET_VAULT_KEY` (host `.env`, never in the database). `SECRET_MASTER_KEY`, held by the platform operator outside `.env` and the database, is needed to change the vault key (`scripts/rotate_vault_key.py`). No human knows a signing key. The admin's former "signing secret" is now a **step-up password**, stored as a one-way hash, that only confirms sensitive actions. Anyone who controls the host and the database can sign as any society: independence for authorities comes from the paper certificate the Secretary and Treasurer sign and file, and from the CA holding copies of anchor heads.

**Registers added in Phase 2.** *Rule-application register*: each posting is linked to the rule key, layer, decision, resolution, advocate-opinion reference and effective dates it was made under (append-only; CSV export on the Governance tab; expense verification writes to it today, other postings to follow). *Ratification register*: spend before approval, emergency spend, arrears write-off and interest waiver stand for 90 days; if rejected or the date passes, their postings are reversed through `fn_post_reversal_journal` and the item shows as reversed (the `ratification` job does the expiry). *Statute catalogue*: a row is marked verified only by the Treasurer or an Auditor, with the source link, notification number, date and an opinion reference; editing a verified row sends it back to unverified, and unverified rows are labelled and carry no link. *Undivided interest*: flats' shares are worked out from area after enrolment unless the Declaration's own figures were typed (those are never overwritten).

**Scheduled jobs.** `python scripts/run_job.py anchors|patrol|ratification` writes a `job_runs` row and alerts the platform masters on failure. Add `billing` (daily 02:00 IST: raises the month's bills, then sends the bill-ready push) and `watchdog` (hourly), which alerts the masters when a job has not run on time. The jobs refuse to run as the database owner. In production a Cloudflare Worker triggers them through the web app ([§25](#25-scheduled-jobs-key-management--operations)): schedule, login and how to read the log are in `docs/SCHEDULER.md` (plan task 1.4).

### Gaps we are open about

| Gap | Why it matters | Planned |
|---|---|---|
| **Confirm** the schedule is running in production, as the restricted `estatehub_login` | The jobs, the run log, the failure alert and the Cloudflare trigger are in the repository. Deploying the Worker and setting `CRON_SECRET` and `JOB_DATABASE_URL` is the owner's step, and a week of logged runs can only be shown on the host. | `npx wrangler deploy` in `cloudflare/cron-worker`, then read `job_runs` after a week |
| Year close has no maker step yet | The year close (reserve appropriation) is now a pure capability action: `finance.year.close` (`@require_action`), held by the **Treasurer alone**. The society admin no longer has the button. The accountant (maker) does not yet prepare the close for the Treasurer to approve (ENIP P1.4 asks for that) | Add the accountant's prepare step; the Treasurer's close becomes the checker |
| Cash-book signing is limited to finance officers | The cash-count screen exists (`cashbook_sign_callbacks.py`) and only the admin, accountant, or a holder of `finance.period.close` / `finance.post` can sign; the signer's name is now read from the authenticated user (`users.name`); the box only adds an optional capacity label | Add a Secretary capability |
| `payables` / `receivables` are guarded, with limits | `trg_payables_immutable` locks verified, failed and cancelled rows; `trg_receivables_immutable` locks paid, cancelled and rejected rows (part-paid `partial` and `credit` rows stay open so later receipts can settle them). DELETE is refused except when a society is removed by cascade (nested trigger **and** the parent society row gone, so another trigger cannot delete a live society's rows); test fixtures use `purge_rows()` in `test/live_db_gate.py` | Review whether settled rows need further columns frozen |
| Dual 1961 / 2025 section labels on exports and wizard rows | Statutory references on filings | Finish the `act_version` rollout |
| Per-society gap-free voucher series | Auditors expect serial vouchers | Per-society sequences with gap reporting |
| 26AS / AIS reconciliation, 80P/80AC, s.44AB flag | Income-tax completeness | Alongside the Income-tax Act, 2025 re-mapping |
| E-invoicing | Only relevant above the notified turnover threshold | Only if a society crosses it |
| DPDP rights, consent, retention, breach workflow | Statutory obligations of the Data Fiduciary | See §6 |
| EPF / ESI / contract-labour challan gate only protects **manpower agencies** | `fn_verify_expense` calls `fn_labour_invoice_hold_gate` before TDS is deducted, but that function matches only `manpower_agencies.agency_name`. For `security_staff` and `employees` names (and vendors that are not registered manpower agencies) it never finds a match, so **no hold is applied**. Vendors are tried under both `business_name` and `name` | Extend `fn_labour_invoice_hold_gate` to cover `security_staff` and `employees` (EPF/ESIC challans for directly employed staff) |
| Delegation-of-powers ladder; irregular-item register; rule-application register; compliance certificate | Items the review recommends that need a policy decision or a new module | After advocate and CA input |
| Many callbacks are *legacy-gated*, not yet capability-gated | `docs/authz_manifest.json` classifies every endpoint (`python scripts/inventory_endpoints.py --check` passes). *Legacy-gated* means logged-in plus a coarse role or ownership check, awaiting migration to `@require_action`. The login, token-refresh, society-list and VAPID-key routes are `exempt` (public by design); the society list is unauthenticated and returns society names, addresses and logos | Migrate legacy-gated callbacks area by area |
| Full audit-log coverage of every write path and read access | Completeness of the trail | Ongoing |
| **Rate limits are per process, not global** | `app/utils/rate_limit.py` keeps its counters in each gunicorn worker's memory. With *N* workers the effective limit is up to *N* times the configured figure, and a restart clears the counts. This applies to every limiter that uses it: login (5 per minute per IP), password reset (3 per hour per IP), `/api/scan-qr` (30 per minute per user) and visitor lookups (60 per minute per scanner). They blunt abuse; they are not an exact quota | Move the counters to a shared store such as Redis if an exact global limit is needed, or run a single web worker per service |


### Verify it yourself

You do not have to take any of this on trust.

```bash
# 1. Run the automated suite (several live-DB tests are skipped unless a Postgres 16 URL is configured)
pip install -r requirements.txt
pytest test/ -q
```

```sql
-- 2. Is the society's ledger chain intact, and does it still match every signed anchor?  (empty = yes)
SELECT * FROM fn_verify_ledger_chain(<society_id>);

-- 2b. Anchor the chain now, and check every anchor's signature (run on a host holding SECRET_VAULT_KEY; legacy anchors also need LEDGER_ANCHOR_SECRET):
--      python scripts/anchor_ledgers.py --verify

-- 3. Any journal out of balance today?  (empty result = none)
SELECT * FROM fn_ledger_integrity_report(<society_id>);

-- 4. Which cash vouchers are NOT amount-checked against a source document, and does the counted cash agree?
SELECT * FROM fn_cash_voucher_report(<society_id>) WHERE NOT amount_checked;
SELECT * FROM fn_cashbook_reconciliation(<society_id>, CURRENT_DATE);

-- 5. Re-compute the receipt hash chain
SELECT * FROM fn_verify_receipt_chain(<society_id>, <acc_id>);   -- one account
SELECT * FROM fn_verify_all_receipt_chains(<society_id>);        -- whole society

-- 6. Confirm the books and audit log refuse tampering (each raises an exception)
UPDATE transactions SET amount = amount + 1 WHERE id = 1;
DELETE FROM transactions WHERE id = 1;
TRUNCATE transactions;
UPDATE audit_events SET reason = 'x' WHERE id = 1;

-- 7. Compare a resolution's typed tally with the attendance and vote registers
SELECT * FROM fn_resolution_vote_summary(<resolution_id>);

-- 8. Which Acts, Rules and Bye-laws bind the society, and when was each last verified?
SELECT instrument_type, title, status, last_verified_on FROM legal_instrument_catalog;
```

Relevant suites include `test_accounting_integrity_live`, `test_scenario_b_receipt_ledger`, `test_scenario_g_fy_close`, `test_scenario_tds_compliance`, `test_scenario_gst_summary`, `test_aoa_bye_laws_live`, `test_up_aoa_compliance_live`, `test_rule_layers_live`, `test_poll_weights_and_regime`, `test_rbac_policy` and `test_authorization_core`.

> **If you are a CA or auditor reviewing a society that uses EstateHub:** start at `database/estatehub.sql` (schema is the source of truth), the `legal_instrument_catalog`, `regime_rule_parameters` and `regime_rule_audit` tables, and run the verification queries above. Findings, disagreements with our reading of a provision, and corrections are welcome; the rules are data precisely so that they can be fixed without a redeploy.

---

## Table of Contents

0. [Getting started](#0-getting-started)
0. [At a glance: for Secretaries, auditors, CAs and tax officers](#at-a-glance-for-secretaries-auditors-cas-and-tax-officers)
0. [Statutory Compliance & Audit Assurance](#statutory-compliance--audit-assurance)
1. [What is EstateHub?](#1-what-is-estatehub)
2. [Feature Highlights](#2-feature-highlights)
3. [Architecture Overview](#3-architecture-overview)
4. [The ten portal surfaces](#4-the-ten-portal-surfaces)
    - [4.11 Role codes and gate-pass rules](#411-role-codes-and-gate-pass-rules)
    - [4.12 Concern Lifecycle (`concerns_assigns`)](#412-concern-lifecycle-concerns_assigns)
5. [Portal Data Scoping](#5-portal-data-scoping)
6. [Drill-Down Navigation Engine](#6-drill-down-navigation-engine)
7. [Authentication, Roles & Security](#7-authentication-roles--security)
    - [7A. Capabilities and Permissions](#7a-capabilities-and-permissions)
8. [KPI Dashboard System](#8-kpi-dashboard-system)
9. [Financial Module](#9-financial-module)
10. [Pay Dues — Five Paths](#10-pay-dues--five-paths)
11. [QR Code & Access Control Architecture](#11-qr-code--access-control-architecture)
12. [Default Profile (No KPI Selected)](#12-default-profile-no-kpi-selected)
13. [Customize Tab — Layout Editor & KPI Inspector](#13-customize-tab--layout-editor--kpi-inspector)
14. [File & Image Management](#14-file--image-management)
15. [Tech Stack Reference](#15-tech-stack-reference)
16. [PostgreSQL Function Index](#16-postgresql-function-index)
17. [Codebase Map](#17-codebase-map)
18. [Critical Dash Rules](#18-critical-dash-rules)
19. [Open Items](#19-open-items)
20. [🚩 Open Design Subtleties & Flagged Caveats](#20--open-design-subtleties--flagged-caveats)
21. [🧹 Legacy Code Cleanup Status](#21--legacy-code-cleanup-status)
22. [Deployment, environment variables & database operations](#22-deployment-environment-variables--database-operations)
23. [Workflows, role by role](#23-workflows)
24. [Testing & CI](#24-testing--ci)
25. [Scheduled jobs, key management & operations](#25-scheduled-jobs-key-management--operations)
A. [Appendix: implementation plan — where it stands](#appendix-implementation-plan--where-it-stands)

---

## 1. What is EstateHub?

**EstateHub** is a **multi-tenant society management web application** that gives housing societies, apartment complexes, and gated communities a single platform to manage residents, vendors, security staff, finances, events, and gate access — all without page reloads.

Each society gets its own fully isolated data silo scoped by `society_id`. A **Master Admin** oversees all societies on the platform. Within each society there are **ten portal surfaces** (master, admin, owner, vendor, security, accountant, supervisor, staff, auditor, adviser), each reached by its own login role and each seeing only the rows its role is scoped to. The sidebar for each portal is defined once in `app/dash_apps/app_shell.py::ROLE_CONFIG`; the landing page is defined once in `app/security/roles.py::PORTAL_HOME`.

---

## 2. Feature Highlights

| Category | Features |
|---|---|
| **Portals (10)** | Master · Admin · Owner (owner/family/tenant/visitor) · Vendor · Security · Accountant · Supervisor · Staff · Auditor · Adviser |
| **Auth** | Password · PIN · Pattern · server-side Flask-Login session · JWT access/refresh tokens · lockout and password policy · first-login password change · step-up password for sensitive acts |
| **Authorization** | Coarse `users.role` portal gate (`security/roles.py`) **plus** society-scoped RBAC (`user_role_assignments` → `role_permissions`) and the pure capability engine (`security/authorization.py`); `@require_session` on every Dash callback |
| **Navigation** | Zero-reload SPA — KPI → List → Profile → Form drill-down, with a back stack and default profile per portal |
| **Financials** | Cashbook · Receipts · Expenses · Receivables · Payables · FIFO and selective Pay Dues · interest · reversals · FY close and irreversible FY lock · bank reconciliation · automatic monthly billing with a bill-ready push · invoice and demand-letter PDF / e-mail · correcting journals (Treasurer prepares, Core member approves) · auditor's journal register with Excel export |
| **Statutory engine** | UP AOA 2010 / Model Bye-Laws 2011 as dated data (`regime_rule_parameters`, scheme packs in `schemes/*.toml`) · bye-laws 7/39/49 · undivided interest · s.22 service cut-off checks · cash limits · owner loans · statutory calendar · funds schedule |
| **Tax** | Effective-dated TDS sections/rates with PAN handling · GST rates by billing month · classified s.2(6) turnover worksheet with a three-state gate · RCM · ITC reversal (Rule 42) · CA confirmation of rates |
| **Governance** | Meetings · attendance and vote registers · resolution tally and passing · committee offices · polls (secret ballot, frozen eligibility) · ratification register · adviser decisions sealed by two office-bearers |
| **Entities** | Societies · Apartments · Owners/tenants/family/visitors · Vendors · Security staff · Employees · Accounts · Assets · Deposits · Investments |
| **Operations** | Concerns with vendor bidding and per-assignee stages · Events and tickets · Gate logs and passes · Patrols and geofencing · Attendance · NOCs · Visitor pre-registration |
| **Gate pass** | HMAC-signed QR with per-society vault keys and per-entity revocation · Web NFC write · camera scanner (client jsQR + server OpenCV) · entry IN / exit OUT |
| **Notifications** | Web push (VAPID) · FCM hook (needs `firebase_admin`, not pinned) · Server-Sent Events with Redis pub/sub fan-out · alert channels and subscriptions |
| **Reports & exports** | XLSX on lists · cashbook · ledger · financial statements · asset register · GST/RCM · TDS 26Q-shaped · mutuality working paper · QR reissue log · KPI Audit Report |
| **Customization** | Drag-and-drop KPI layout editor per portal+tab · KPI / List / Form inspectors · master "Tests" tab |
| **Images** | Server-side WebP compression · logo · login background · secretary signature · payment QR · profile and evidence photos, stored per society |
| **Onboarding** | 7-stage Onboarding Hub in three groups (Set up 1-3, Sign 4, Go-live checklist 5-7): register → founding committee → Setup Wizard draft → Annexes A-E + Agreement signatures → enrollment → bye-law adoption → adviser access; Annex E indexes scanned source documents; supplementary annexures F-G-H seal after go-live signed by the three office-bearers only; nothing posts before activation |
| **Privacy** | Versioned DPDP notice gate · purpose-bound consents · rights register (access/correction/erasure/grievance/nominee) · breach register · profile-only erasure that never touches ledger rows |
| **Assurance** | Auditor portal with eight read-only checks · signed per-FY compliance certificate with a public `/verify/...` page · assurance engagements/findings · rule-opinion references · release gates |
| **Signing** | Four per-society HMAC-SHA256 purposes (`SIGNING_QR`, `SIGNING_NOC`, `SIGNING_AGREEMENT`, `SIGNING_LEDGER`) wrapped under `SECRET_VAULT_KEY`; eSign adapter (Leegality contract, not live) |
| **Database** | PostgreSQL 16 · 161 tables · 320 `fn_*` functions · 94 triggers · hash-chained ledger and receipt chains · `pgcrypto` |
| **Bulk enrollment** | XLSX template download, preview/validation and commit for residents, vendors and staff |
| **Society admin** | Pending receipt creation at the gate → admin verification; pending expenses above the approval threshold go to the approval ladder |

---

## 3. Architecture Overview

EstateHub is one Flask application with a Dash SPA mounted at `/dashboard/`.
PostgreSQL does the heavy lifting: balances, fund rules, receipts, interest,
resolution tallies and most reporting live in `fn_*` functions, so the Python
layer is mostly orchestration, rendering and authorization.

```
Browser
  │  HTTP + EventSource + Push
  ▼
Flask app (app/__init__.py::create_app)
  ├── /auth/*            login / refresh / logout / check-auth / push subscribe
  ├── /api/*             societies, KPIs, QR scan, push, eSign callback
  ├── /health            DB liveness
  ├── /verify/<kind>/<id> public signed-record verification (no login)
  ├── /print_doc/*, /print_wizard/*, /assets/*  (login-gated)
  └── /dashboard/*       Dash SPA (app/dash_apps/)
        ├── app_shell.py        ROLE_CONFIG (10 portals), header, sidebar, stores, modals
        ├── pages/              one file per portal / major screen (22 modules)
        ├── callbacks/          54 registered modules (55 files), one ordered list
        ├── drilldown/          KPI → list → profile → form engine
        └── assets/             CSS/JS served by Dash
  │
  ├── services/ (53)    business logic: auth, QR, onboarding, finance approvals,
  │                     DPDP, signing, assurance, jobs, mail, push, SSE
  ├── security/ (15)    roles, RBAC policy, capability engine, guards, vault,
  │                     ledger anchors, PII masking, password policy
  ├── routes/ (10)      Flask blueprints above (incl. esign_routes, evidence_routes, push_routes)
  ├── models/           User and Poll models
  ├── utils/            fiscal year, field config, particulars, toasts
  └── auth/             JWT handler
        │
        ▼
  PostgreSQL 16  (database/estatehub.sql: 161 tables, 9 views, 320 fn_* functions, 94 triggers)
```

### Request and identity flow

1. `POST /auth/login` verifies password, PIN or pattern with `werkzeug` hashes
   (`app/services/auth_service.py`), derives the session role (`master` is
   computed, never stored), starts a Flask-Login session and issues a JWT pair.
2. Dash callbacks never trust `auth-store` (a browser-editable `dcc.Store`).
   `@require_session` refuses the callback without a real server session;
   `app/security/audit_context.py` resolves the actor, role, society and linked
   entity from that session for audit and scoping.
3. Fine-grained actions call `app/security/policy.py` / `authorization.py`
   (`can(user, action, resource, society_id, entity_id, amount)`), which reads
   active `user_role_assignments` and `role_permissions` and fails closed.
4. Writes go through `database/db_manager.py` (psycopg2 pool, quiet retry, named
   or positional parameters). Stateful workflows use
   `app/services/workflow.py::transition()` so transition logs stay append-only.

### Access control layers (who can see, change, sign and vote)

A request passes several independent checks. Each layer answers a different question, and a later layer never
widens what an earlier one refused. All of them take the user, role and society from the **server session**
(`app/security/audit_context.py`), never from the browser-editable `auth-store`.

| # | Layer | Question it answers | Where |
|---|---|---|---|
| 1 | Session guard | Is there a real login? Is an adviser's appointment still in force? | `@require_session` in `app/security/guards.py`; `adviser_access.in_force` |
| 2 | Society guards | Is the society active (`onboarding_state`) and is its plan unexpired? If not, no postings or resident logins | `setup_guard.py`, `plan_guard.py` |
| 3 | Portal gate | Which portal does this role land on? | `roles.py` (`users.role`; `master` is computed, never stored) |
| 4 | **Read scope** | Which drill-down cards may this role open or export at all? | `app/security/read_scope.py`, called from `_render_card` and the XLS export |
| 5 | Action permissions | Which buttons (view, new, edit, delete) does this role get on an entity, and may it save? | `renderers._PORTAL_PERMS`, `_perms_for`, the save gate in `handle_form_submit` |
| 6 | Capabilities | May this principal perform this named action, in this society? | `authorization.py` (`DEFAULT_CAPABILITIES`), `service_guard.check` / `require_action` |
| 7 | Role filters | Which rows of an allowed entity belong to this user? | `_apply_portal_filters` in `drilldown_callbacks.py` |
| 8 | Signatures | Who must confirm before a record is sealed? | `signing_service.py`, `document_signing.py`, Sign panels |
| 9 | Database rules | Maker-checker, period lock, tenant scoping, append-only audit | `fn_verify_receipt`, `fn_verify_expense`, triggers |

**Read scope (`app/security/read_scope.py`).** `_PORTAL_PERMS` only decides which action buttons appear, so a role could
once open any card by naming it. The read scope closes that:

| Role | Rule | May open |
|---|---|---|
| staff | closed list | concerns, events, event ticket items, channels |
| supervisor | closed list | security, security roster, gate logs, visitors, patrol locations, concerns, events, event ticket items, channels, apartments, vendors |
| accountant | open, minus operations | everything except gate logs, visitors, patrol locations, security roster, event ticket items, polls, channels |
| auditor | open, minus operations | as accountant, and also not the security-staff list |
| admin, master, apartment, vendor, security, adviser | unchanged here | scoped by layers 5 to 7 |

A closed-list role is also refused every entity form that is not on its list, including the financial statements,
closing report and fund management cards. The XLS export calls the same check. Exports blank `owner_name`, `name`,
`holder_name`, `contact_name`, `email`, `mobile` and `phone` for auditor, adviser, accountant, supervisor and staff
(`REDACTED_EXPORT_ROLES`), and write an `export_log` row for every export. To open a new entity to a role, add it to
`READ_ALLOW` (closed lists) or remove it from `READ_DENY` (open lists), and add a test in
`test/test_portal_read_scope.py`. Cards of a denied entity show "Access denied" rather than an empty list.

**Action permissions and capabilities.** `_PORTAL_PERMS[(role, entity)]` is the set of actions a role has on an entity;
`("role", "*")` is the default for that role. Supervisor can edit only `security_roster`; accountant can add receipts,
expenses and cashbook entries; auditor and staff have no write path. A save is refused unless `_perms_for` allows it.
For sensitive actions the capability matrix in `authorization.py` adds a second check, for example
`STAFF_ROSTER_MANAGE` and `CONCERN_ASSIGN` (supervisor; assignees limited to Staff and Security), `FINANCE_RECEIPT_PREPARE`, `FINANCE_POST` and `FINANCE_TAX_RATES_MANAGE`
(accountant), `AUDIT_VIEW` (auditor) and `POLL_VOTE` (owners). Staff holds no capability today.

**Shadow and enforce modes.** Capabilities listed in `SHADOW_BY_DEFAULT` (`POLL_VOTE`, `GATE_VISITOR_PROCESS`,
`FINANCE_SELF_VIEW`, `CONCERN_CREATE`, `EVENT_TICKET_PURCHASE`, `FINANCE_RECEIPT_PREPARE`, `FINANCE_POST`) log a denial
but do not block, so a stricter policy can be replayed on staging first. Tenant isolation is enforced in every mode.
Switch one action to enforce with `ESTATEHUB_AUTHZ_MODE_<ACTION>=enforce`, a whole prefix with
`ESTATEHUB_AUTHZ_MODE_<PREFIX>=enforce` (for example `..._FINANCE`), or everything with `ESTATEHUB_AUTHZ_MODE`.

**Role filters (`_apply_portal_filters`).** Row scoping applied after the read scope:
apartment sees its own `apartment_id`, the concerns it created and the tickets it bought; vendor sees rows for its own
`vendor_id` and concerns assigned to it; security sees its own `security_id`, receipts it created and concerns assigned
to it; admin may filter concerns by assignee. Concerns can be assigned to `ADM`, `VND`, `SEC`, `SPV` and `STF`; for `ADM`, `SPV` and `STF` the `entity_id` is `users.id`. Supervisor, accountant, auditor and staff see the whole society, which is
why the read scope matters for them. `stamp_scope.py` applies the same ownership rule to "printed" and "emailed" stamps.

**Roster and attendance.** A roster row can be created or changed only for a guard of the caller's own society, by an
admin, master, or a supervisor holding `STAFF_ROSTER_MANAGE`; each change writes `roster.created` or `roster.edited`
to the audit log, and a shift already used in a payable run cannot be edited. That lock is enforced three times: a check before the write, the same condition inside the `UPDATE` (so a payable generated in between cannot slip past), and the `roster_locked_by_payable` trigger, which also stops direct SQL. Guards, accountants, supervisors and
staff clock in and out from their portal or the gate QR (`employee_attendance.py`); the register and the roster feed
`fn_auto_generate_payables` for guard pay.

**Signatures and maker-checker.** See *Who signs what* above for each record. In short: expenses and receipts follow
maker-checker (the creator cannot verify their own entry unless the society has no other admin or accountant, and then
a compliance flag is recorded); expense approval above the bye-law limit needs a resolution reference and at least two
serving office-bearers confirming with their own password; seals use the society's `SIGNING_QR`, `SIGNING_NOC`,
`SIGNING_AGREEMENT` or `SIGNING_LEDGER` key. A password confirmation is not a legal e-signature.

**Voting.** Poll votes go through `handle_poll_vote`, which checks `POLL_VOTE` for the caller's own society and
server-resolved apartment (owners only; shadow mode by default) and casts through `fn_cast_vote`. The ballot is secret:
the audit log records that a vote was cast (`poll.vote`), never the choice, and a declared poll is sealed with the tally
only. General Body and Managing Committee resolution tallies are derived from their registers, not typed in.

**Who can do what, by employee role.**

| | Supervisor | Accountant | Auditor | Staff |
|---|---|---|---|---|
| Reads | gate, security, roster, concerns, events, channels, apartments, vendors | books, dues, apartments, vendors, security | books, receipts, expenses, financials | concerns, events, ticket items, channels |
| Writes | roster; assigns and resolves concerns | receipts, expenses, cashbook entries, TDS/GST rates (with the treasurer rule) | nothing; runs and stores the eight checks | resolves a concern assigned to them |
| Verifies | none | other people's receipts and expenses | none | none |
| Exports | redacted | redacted | redacted, watermarked | redacted |
| Login lifetime | until deactivated | until deactivated | until deactivated (expiry is a planned change) | until deactivated |

Known gaps are tracked in the *Supervisor, Accountant, Auditor and Staff Portals: Security and Functional Review*.

### Single-Page Flow


```
Login → auth-store populated
    └─► shell_callbacks.route_page()
            ├── renders portal page into #portal-content
            └── writes portal-content-store {"rendered": True}

portal-content-store change
    └─► drilldown_callbacks.route_drilldown()  [page-load trigger]
            └── active_card = "dashboard_*"
                └─► _render_default_profile()  → user's own profile shown below KPIs

KPI card click
    └─► route_drilldown()
            ├─► loaders.load_list()          → DB via fn_*
            ├─► renderers.render_list_card() → HTML table
            └─► kpi-row hidden, drill-content populated

List row click
    └─► route_drilldown()
            ├─► loaders.load_profile()           → DB
            └─► renderers.render_profile_card()  → HTML

Profile action / Form submit
    └─► handle_form_submit()
            └─► _save_entity() → DB write → navigate_back() → list refresh
```

---

## 4. The ten portal surfaces

`ROLE_CONFIG` in `app/dash_apps/app_shell.py` is the single source of the sidebar
for every portal, and `PORTAL_HOME` in `app/security/roles.py` is the single
source of the landing route. A user's `users.role` chooses the portal; the
office they hold (`user_role_assignments`) and the capabilities that come with it
decide what they may do inside it.

| # | Portal | Login role | Landing route |
|---|---|---|---|
| 4.1 | Master Admin | `master` (derived: admin, no society, `is_master_admin`) | `/dashboard/master-societies` |
| 4.2 | Admin | `admin` with a society | `/dashboard/admin-portal` |
| 4.3 | Owner / family / tenant / visitor | `apartment` + `user_type` | `/dashboard/owner-portal` |
| 4.4 | Vendor | `vendor` | `/dashboard/vendor-portal` |
| 4.5 | Security | `security` | `/dashboard/pass-evaluation` |
| 4.6 | Accountant | `accountant` | `/dashboard/accountant-portal` |
| 4.7 | Supervisor | `supervisor` | `/dashboard/supervisor-portal` |
| 4.8 | Staff | `staff` | `/dashboard/staff-portal` |
| 4.9 | Auditor | `auditor` | `/dashboard/auditor-portal` |
| 4.10 | Adviser (Auditor / CA / Advocate) | `adviser` | `/dashboard/adviser-portal` |

`users.role` also drives gate-pass codes (`ADM`, `APT`, `VND`, `SEC`, `ACC`,
`SPV`, `STF`, `ADT`, `ADV`, `MST`); the rules are in §4.11.

### 4.1 Master Admin Portal
Accessible only to users flagged `is_master_admin = TRUE` with `society_id = NULL`.
The role itself is derived by `resolve_role()` and never written to the database.

**Tabs:** Societies · Onboarding · RWA Compliance (INDIA) · RWA Compliance (UP) · AOA Rule Editor · Tests · Settings

- Platform-wide KPIs and society list; drill into any society, edit its profile, plan and validity.
- Register a society and its first admin login; follow it through the 7-stage Onboarding Hub
  and sign the Agreement last, which activates the society and posts its opening position.
- Maintain the Acts/Rules/Bye-Laws catalogue and the dated rule parameters (every change audited).
- KPI / List / Form inspectors, endpoint and SQL debugging, and the test-runner tab.
- Masters have **no society-data capability**: `authorization.py` denies them society rows by design.

### 4.2 Admin Portal (Society Admin)
Primary management console, scoped to `society_id`.

**Tabs:** Dashboard · Financials · Channels · Assets · Events · Concerns · Polls · Evaluate Pass · Enrolled · Team Logins · Registers · Customize · Settings

- Enrol residents, vendors and guards singly or by XLSX; issue team logins for accountant, supervisor, staff and auditor.
- Financial ledger: auto-generated receivables, FIFO/selective Pay Dues, receipts, expenses, bank reconciliation,
  fund management, FY close/lock, NOC issuance and pending-receipt verification.
- Governance: meetings and resolutions, committee, bye-laws, adviser decisions, TDS/GST rates and GST account classification.
- Society operations: concerns (invite/bid/assign/close), polls, events and tickets, channels, assets, gate passes and QR reissue.
- Register views for tenants, owner loans, flat transfers, admissions and statutory filings.
- KPI layout customization and the KPI/List/Form inspectors.

### 4.3 Apartment Portal (Owner / Family / Tenant / Visitor)
Self-service for residents, scoped to `[society_id, apartment_id]`.

**Tabs:** Dashboard · Members · Financials · Channels · Visitor Pass · Bills Paid · Events · Concerns · Polls · Settings

- Own dues, charges, payment history and receipts; own gate-pass QR and visitor pre-registration.
- A **My Payments** card on the Bills Paid tab; an owner can open only their own flat, bills and receipts.
- Ledger passbook that includes opening arrears, a push when each month's bill is raised, and a printable / PDF / e-mailable **invoice** for any bill (previous arrears, interest and GST shown).
- Raise and track concerns, vote in polls (owner logins only), read notices and events.
- Household logins: an owner can add family, tenant and visitor; a family member or tenant can add visitors only.
- Office-bearers (President, Secretary, Treasurer, committee) use this same portal with extra
  governance tabs and capabilities; the seat, not the login, grants the power.
- Default view: own apartment profile card below the KPIs.

#### Apartment User Type Permissions Matrix

| User Type | View Bills | Raise Concerns | Approve Gate Pass | Add Users |
|---|---|---|---|---|
| **owner** | Yes | Yes | Yes | family, tenant, visitor |
| **family** | Yes | Yes | Yes | visitor only |
| **tenant** | No | Yes | Yes | visitor only |
| **visitor** | No | No | No | None |

#### Expected visitors: QR only

A resident choosing **Visitor** under Create Channel gets just a QR pass, with no channel or login. The **Visitor Pass** tab offers the same choices:

| Pass | Suggested for | Rule |
|---|---|---|
| **One-time** (default) | Delivery, courier, a single guest | One entry and one exit |
| **Day** | Painter, movers, house party guest | Re-entry on that date, within the set hours |
| **Period** | Maid, tutor, nurse, house guest | Daily re-entry between two dates, up to 90 days |

The 90-day cap is a product setting (`MAX_PERIOD_DAYS` in `app/services/visitor_flow.py`), not a legal rule.
For unexpected visitors, the guard registers them and the resident approves.

A login of type `visitor` cannot issue a pass, has no gate pass of its own and cannot answer gate alerts.

### 4.4 Vendor Portal
For registered service vendors, scoped to `[society_id, vendor_id]`.

**Tabs:** Dashboard · Financials · Passes · Events · Concerns · Settings

- View pass fees, payment status and own cashbook/ledger.
- Gate-pass QR generation and validity; concerns the vendor has been invited to, with bid submission/revise.
- Default view: own vendor profile card below the KPIs.

### 4.5 Security Portal
For gate security staff, scoped to `[society_id, security_staff.id]`.

**Tabs:** Pass Eval · Channels · Attendance · Receipts · Events · Concerns · Users · Settings

- **Primary:** QR camera scanning — entry IN / exit OUT, gate alerts (school bus, taxi, visitor, walk-in).
- Create cash receipts at the gate (saved `status='pending'`, verified by an admin) and use the employee attendance QR.
- Clock-in / clock-out; duty is an open `gate_access` row and doubles as the attendance record.
- Read-only views of residents, vendors and events; concerns assigned directly to security (they do not bid).
- Default view: own security profile card below the KPIs.

### 4.6 Accountant Portal
For the society's accountant login. Prepare and post, but do not approve, reverse or close.

**Tabs:** Dashboard · Receipts · Expenses · Dues · Cashbook · Financials · TDS & GST

- Prepare/post receipts and expenses, work pending dues and run the cashbook and statements.
- TDS/GST rates screen (shared with the Treasurer and Secretary) and GST account classification.
- Approval of payments, reversal and period close belong to the Treasurer/committee, not this portal.

### 4.7 Supervisor Portal
For the society's supervisor login, focused on the gate and field staff.

**Tabs:** Dashboard · Gate & Security · Users · Concerns · Events · Channels · Attendance

- Gate and security oversight, user lists, concerns, events and channels.
- **Attendance:** the supervisor clocks in and out here, like every employee login (`employee_attendance.py`). The tab is not a KPI page: `supervisor_portal_page` renders `attendance_panel` directly for `/dashboard/supervisor-attendance`, so it has no entry in `_EMPLOYEE_TABS`. Accountant and Staff have the same tab.
- **Needs Triage:** the first Concerns card (also on the dashboard) counts open concerns nobody has taken on, and opens them oldest first. A concern with an assigned, accepted or resolved assignee is out of the queue; one a vendor was only invited to or has bid on stays in it. The drill-down needs `concern.triage`, checked on the server (`_apply_portal_filters`), so a forged `triage` filter is dropped for anyone without it. Open a concern from the queue to assign it.
- **Assigned To Me / Resolved:** Supervisor and Staff both get these cards. They count the person's own `SPV` / `STF` rows in `concerns_assigns` and open the matching list; the counts are cached per person.
- **Concerns:** the supervisor can assign a concern to **Staff** and **Security** (not to an admin, vendor or another supervisor) and resolve a concern assigned to them.
- A supervisor is an employee login (`users.role = 'supervisor'`) with a wider capability set than staff. It has no other identity record; onboarding counts and DPDP handling both read that same row.

### 4.8 Staff Portal
For general society staff.

**Tabs:** Dashboard · Concerns · Events

- Read concerns, events, event ticket items and channels, keep own attendance, and mark a concern resolved when it has been assigned to them (own `STF` row only). No other write path and no financial or enrolment surface; see *Access control layers*.

### 4.9 Auditor Portal
Read-only verification for the statutory/internal auditor.

**Tabs:** Verify · Books · Receipts · Expenses · Financials

- Runs the eight read-only checks in `app/services/auditor_checks.py` (ledger chain, journal balance,
  cash vouchers, cashbook reconciliation, receipt chains, tamper guards, and more) against the SQL
  verification functions; shows pass / finding / info badges.
- Views books, receipts, expenses and financial statements without any write path.

### 4.10 Adviser Portal
For an appointed Auditor, CA or Advocate, bound to an appointment.

**Tabs:** My access

- Shows the appointment, its term (days left) and what the role may read.
- Lists the society's latest 50 resolutions (`RESOLUTIONS_SHOWN`). Long decision text is cut with an ellipsis so it is never
  mistaken for the whole decision, and a note says when earlier resolutions exist. A link opens the signed Agreement's
  verification page.
- Provides the one masked, logged ledger export (`app/services/adviser_export.py`), for Auditor and CA kinds only; every
  export writes an `export_log` row. An Advocate is refused before any query runs.
- Access works only while the appointment is in force (`app/security/adviser_access.py`): not revoked,
  inside its term, and signed by the required office-bearers.
- When access is closed, the screen says which of five reasons applies: no appointment linked to the login; term not
  started yet (access opens that day); term ended; appointment revoked; or not yet signed by the President, Secretary and
  Treasurer (or a signature is no longer valid).

**How the ledger export behaves**

| Rule | What happens |
|---|---|
| Owner names | Never appear; a line against a flat shows the flat number only |
| Watermark | The first line names the adviser, the kind, the society and the time, so a leaked copy can be traced |
| Spreadsheet formulas | Text starting with `=`, `+`, `-`, `@`, tab or carriage return gets a leading apostrophe, so Excel, Sheets or LibreOffice cannot run it (CSV injection) |
| Size cap | At most `MAX_ROWS` = 50,000 lines. A longer ledger gets an `INCOMPLETE` line in the file, `truncated_at` in the log's `scope_json`, and an on-screen warning |
| Double click | The button is disabled while the file is built, so one click makes one export and one log row |

### 4.11 Role codes and gate-pass rules

A gate pass is the text `<society>-<CODE>-<entity>` (signed where the role has a society key). Codes live in `app/security/roles.py` (`ROLE_CODES`).

| Code | Role | Who | Gate result |
|---|---|---|---|
| `ADM` `APT` `VND` | admin, apartment, vendor | As before | Dues / expiry rules, unchanged |
| `SEC` `ACC` `SPV` `STF` | security, accountant, supervisor, staff | The society's **employees** | **PASS only if status = Active AND duty = OnDuty** |
| `ADT` `ADV` `MST` | auditor, adviser, master | Reviewers and the platform operator | **Always PASS** |

- **Always-PASS codes** are exactly `0-ADT-None`, `0-ADV-None`, `0-MST-None`: society 0, no entity, unsigned, accepted at every society's gate, no database lookup. `None` is accepted nowhere else. Because they are unsigned, anyone who knows the text can present one.
- **Employees** are signed passes keyed on `users.id` (`ACC`/`SPV`/`STF`) or `security_staff.id` (`SEC`); an unsigned employee code is refused when the society has a signing key. *Status* is `users.active` (and `security_staff.active` for a guard). *Duty* is an open `gate_access` row (clocked in, not yet out), checked by `fn_evaluate_gate_pass`.
- **Attendance:** that same `gate_access` row is the attendance record. `fn_employee_attendance(society, from, to)` (Python: `employee_attendance.attendance_register`) gives one line per person per day: first in, last out, minutes on duty, still-on-duty flag. Only closed sessions count towards minutes; a night shift is dated by the day it started.
- **Going on duty:** an employee clocks themselves in and out from the **Attendance** tab of their own portal (security, accountant, supervisor and staff all have one; `employee_attendance.clock_in` / `clock_out`), or by scanning the society's attendance QR (`validate_attendance_qr`). A gate **exit** scan of a signed employee pass also clocks them out; an entry scan writes nothing, because a PASS already means they are clocked in. A deactivated employee cannot clock in but can always clock out.
- **The header avatar** shows the user's own pass: `0-ADT-None` / `0-ADV-None` / `0-MST-None` for auditor, adviser and master, the login's `users.id` for admin and the three team roles, and the linked row (`apartments.id` / `vendors.id` / `security_staff.id`) for apartment, vendor and security (`qr_service.generate_own_qr_code`). A login with nothing to encode shows a message, never a code that names nobody.
- **Visitor passes (`VST`):** `<society>-VST-<visitors.id>-<version>-<signature>`, signed with the society's `SIGNING_QR` key (unsigned codes are refused once a society has a key). A pass is honoured only inside its visit window (`visit_date`, optional `visit_time_from` / `visit_time_to`, plus 15 minutes' grace; a date-only pass is valid all day, and `time_to` earlier than `time_from` is an overnight visit). `pass_type` is `one_time`, `day` or `period` (to `valid_until`, with the same hours each day); day and period passes return to `approved` on exit, and each of their entries and exits is written to `audit_events`. **An expired or not-yet-valid pre-approved pass is denied**; it is not escalated to the owner. A *pending* visitor still goes to owner confirmation. The **exit gate is a check-out**: only a visitor who has entered can leave, and a used one-time pass cannot enter again. Visitor lookups are rate-limited to 60 per minute per scanner. Logic is in `app/services/visitor_flow.py`, applied by `qr_service.validate_visitor_qr`; passes are issued by `app/services/visitor_pass_service.py`; tests in `test/test_visitor_flow.py` and `test/test_visitor_pass_types.py`.

### 4.12 Concern Lifecycle (`concerns_assigns`)

A concern's state lives in **one row per assignee** in `concerns_assigns`, keyed
by `(concern_id, role, entity_id)` where `role` is `ADM` / `VND` / `SEC`.
`concerns.status` is **not** written by application code after the initial
INSERT — it is a read-only aggregate cache maintained by one trigger,
`fn_trg_sync_concern_status` → `fn_sync_concern_status(concern_id)`.

**Per-role stage chains**

| Role | Chain | How they get on the concern |
|---|---|---|
| `VND` (vendor) | `invited` → `bid_submitted` → `assigned` → `resolved` → `closed` (or `declined` from `invited`) | **Invite** → **Bid** (may submit *and revise* while `invited` or `bid_submitted`) |
| `SEC` (security) | `assigned` → `resolved` → `closed` | **Assign** only — see below |
| `ADM` (admin) | `assigned` → `accepted` → `resolved` → `closed` (or `declined` from `assigned`) | **Assign** (admins never bid) |

**Security do not bid.** There is no invitation round for them: an `invited`
`SEC` row has no legal way forward, because `Bid`/`Decline` are vendor-only and
`bid_submitted` is not reachable from any security action. The Invite modal's
`SEC` branch therefore writes the row straight at `assigned`, and
`loaders.invite_concern_assignee()` rejects `SEC` outright with a pointer to
Assign. Their **Resolved** button needs *both* halves of the gate — the guard's
own row at `assigned` **and** an admin row on the same concern having reached
`accepted`. Checking the admin row alone (as the code once did) offered the
button to guards who were never assigned, or had already resolved.

**The `concerns.status` aggregate counts "touched" rows only** — rows that
reached `assigned` or beyond. Candidates still at `invited` / `bid_submitted` /
`declined` are excluded entirely, so a losing bidder can never hold a concern
back at `assigned` after its actual assignee has resolved.

| Condition (over touched rows) | `concerns.status` |
|---|---|
| no touched rows | `open` |
| all `closed` | `closed` |
| all `resolved` or `closed` | `resolved` |
| otherwise | `assigned` |

`open` is a bucket covering three different situations — nobody invited yet,
candidates invited and bidding, and every candidate declined — so the profile
banner derives its wording from the actual assignment rows rather than from
this column alone.

**Invariants — do not break these**

- Every helper in `loaders.py` is a **stage transition**, not an unconditional
  write. Re-invite refuses to touch a row at `assigned` / `accepted` /
  `resolved` / `closed` (`RE_INVITE_BLOCKED_STAGES`); re-assign refuses
  `accepted` / `resolved` / `closed` (`REASSIGN_BLOCKED_STAGES`) but *does*
  allow re-pointing a still-`assigned` row, which is a legitimate mid-flight
  correction. Each guard reads the row under `SELECT … FOR UPDATE` so a
  rejection can name the stage that blocked it.
- `close_concern()` requires at least one assignment row and no row still at
  `assigned` / `accepted` (`CLOSE_BLOCKING_STAGES`). Without that it reported
  "Concern closed" on a concern with no assignees — the write matched nothing,
  the trigger left `concerns.status` at `open`, and a close push still went out.
  `loaders.concern_is_closable()` is the same predicate and gates the button.
- Unchecking someone in the Assign modal must not erase committed work:
  `accepted` rows are protected exactly like `resolved` / `closed`.
- A concern's content is **frozen** once any row reaches `bid_submitted` or
  beyond — `_save_concern`'s edit branch refuses, because the
  `v.service_type ILIKE concern_type` match is what decides which vendors can
  be invited at all.
- The `concerns.preferred_time` column is `TIME`: an unset form value must be
  `NULL`, never the string `"anytime"`.
- `concerns.concern_type` defaults to `field_config.DEFAULT_CONCERN_TYPE`
  (`"general"`), shared by the form pre-fill and the save handler so the two
  cannot disagree. The default decides which vendors a blank concern can ever
  be assigned to.
- Owner-initiated Invite / Assign / Close are restricted to concerns whose
  `created_by` is the caller, checked server-side on every path (button
  visibility is not a guard).
- **Only Admin and Owner may raise a concern.** `("vendor", "concerns")` and
  `("security", "concerns")` are **view-only** — a `"new"` perm renders a
  `New` button on the list card that routes to `form_concern_new`, where
  `apartment_id` is `ADMIN_ONLY`-editable and therefore read-only and empty
  for those roles, so the only thing it could ever produce is an orphan
  concern with `apartment_id = NULL` that no owner can see, invite for, or
  close. `_save_concern` refuses such a write server-side too, so a directly
  posted callback cannot get around the perm. (Note that
  `field_config.get_validation()` has **no callers** — every `_save_*` handler
  validates its own fields by hand, so `"required"` in `FIELD_CONFIG` is
  documentation, not enforcement.)

---

## 5. Portal Data Scoping

Every list, profile, KPI and form is filtered at the data layer by the portal's
identity. The browser's `auth-store` is **not** the input used for that decision:
`get_server_auth(auth_data)` overlays the signed Flask-Login session, so a forged
`role` / `society_id` in localStorage cannot widen a query. (Some older code that
still accepts the store payload for convenience goes through the same overlay.)

### 5.1 KPI Scoping (`card_catalogue_callbacks.py`)

```python
auth_data = get_server_auth(auth_data)      # server session wins over auth-store
sid       = auth_data.get("society_id")
role      = auth_data.get("role", "admin")
apt_id    = auth_data.get("apartment_id")   # linked_id for the owner portal
vendor_id = auth_data.get("vendor_id")      # linked_id for the vendor portal
sec_id    = auth_data.get("security_id") or (
    auth_data.get("linked_id") if role == "security" else None)

# Admin / Master: the KPI's own SQL, bound with society_id
params = tuple(sid for _ in range(n_params))

# Apartment portal: entity-specific override
"kpi_apartments_dues": (
    "SELECT COALESCE(SUM(amount-paid_amount),0) AS v FROM receivables
     WHERE entity_id=%s AND role='apartment' AND status IN ('pending','partial')",
    (apt_id,),
)
```

Gate-log KPIs use `auth_data["user_id"]`, because `gate_access.entity_id` stores a
`users.id`, not a `linked_id`. Employee portals (accountant, supervisor, staff)
have no linked entity row, so their KPIs are society-scoped like the admin's.

### 5.2 List / Profile Scoping (`drilldown_callbacks._apply_portal_filters`)

The current function reads the **server session**, not the argument it accepts
for backwards compatibility (abridged):

```python
def _apply_portal_filters(filters, auth):
    role = get_current_user_role()          # from the Flask-Login session
    f = dict(filters)
    if role == "apartment":
        apt_id = get_current_linked_id()    # apartments.id
        f["apartment_id"] = apt_id
        f["concern_creator_id"] = get_current_user_id()
    elif role == "vendor":
        f["vendor_id"] = get_current_linked_id()   # vendors.id
        f["vnd_assignee_id"] = f["vendor_id"]
    elif role == "security":
        f["security_id"] = get_current_linked_id() # security_staff.id
        f["user_id"] = get_current_user_id()       # receipts.created_by
        f["sec_assignee_id"] = f["security_id"]
    return f
```

`loaders.load_list()` short-circuits to a single-row query when a portal entity
filter is present:

```python
if entity == "apartments" and p_apt_id:
    rows = db._execute("SELECT * FROM fn_apartments_list(%s,%s,NULL) WHERE id=%s", ...)
    return rows, len(rows)
```

### 5.3 Scoping summary

| Portal | society_id | entity filter | Notes |
|---|---|---|---|
| Master | ✗ (platform) | ✗ | Deliberately has no society-data capability in the policy engine |
| Admin | ✓ | ✗ | Society-wide |
| Apartment | ✓ | `apartment_id = linked_id` | Concerns also filtered by creator |
| Vendor | ✓ | `vendor_id = linked_id` | Concern rows at every stage |
| Security | ✓ | `security_id = linked_id` | Receipts additionally by `users.id` |
| Accountant / Supervisor / Staff | ✓ | ✗ | No linked entity record |
| Auditor | ✓ | ✗ | Read-only, verification functions only |
| Adviser | ✓ | ✗ | Appointment-bound; only the masked export path |

---

## 6. Drill-Down Navigation Engine

The heart of the UX. All navigation is **stateful and stackable** — no page reloads.

### Navigation Stack (`drilldown-store`)

```json
{
  "stack": [
    {"card_id": "dashboard_admin",    "label": "Dashboard",  "filters": {"society_id": 1}, "entity_pk": null},
    {"card_id": "list_apartments",    "label": "Apartments", "filters": {"society_id": 1}, "entity_pk": null},
    {"card_id": "profile_apartment",  "label": "Flat A-101", "filters": {"society_id": 1}, "entity_pk": 42},
    {"card_id": "form_pay_dues_new",  "label": "Pay Dues",   "prefill": {"amount": 3500},  "entity_pk": 42}
  ],
  "active_card": "form_pay_dues_new",
  "filters":     {"society_id": 1},
  "prefill":     {"entity_id": 42, "role": "apartment", "amount": 3500}
}
```

### Card ID Convention

| Prefix | Example | Meaning |
|---|---|---|
| `dashboard_` | `dashboard_admin` | Home card — shows default profile |
| `kpi_` | `kpi_apartments_total` | Clickable KPI metric |
| `list_` | `list_apartments` | Paginated data table |
| `profile_` | `profile_apartment` | Single record detail view |
| `form_<entity>_new` | `form_receipt_new` | Create form |
| `form_<entity>_edit` | `form_apartment_edit` | Edit form (pre-filled) |
| `form_pay_dues_new` | — | Special FIFO payment form |
| `form_noc_print` | — | NOC rich-text editor |
| `modal_qr` | — | Gate pass QR modal |

### Portal Permission Matrix

```python
_PORTAL_PERMS = {
    ("admin",     "*"):            {"view", "edit", "delete", "new"},
    ("master",    "societies"):    {"view", "edit", "new"},
    ("master",    "*"):            {"view"},
    ("apartment", "concerns"):     {"view", "new"},
    ("apartment", "*"):            {"view"},   # own data only
    ("vendor",    "*"):            {"view"},   # own data only
    ("security",  "receipts"): {"view", "new"},
    ("security",  "*"):            {"view"},
}
```

### DRILLDOWN_MAP — Key Entries

```python
# KPI → List (examples)
"kpi_apartments_total":   {"target": "list_apartments",  "label": "All Apartments"},
"kpi_apartments_dues":    {"target": "list_apartments",  "label": "Apartments With Dues",
                           "filter": {"has_dues": True}},
"kpi_receivables_total":  {"target": "list_receivables", "label": "Receivables Total"},  # ← fixed
"kpi_receipts_month":     {"target": "list_receipts","label": "Receipts This Month"},

# List → Profile
"list_apartments":    {"target": "profile_apartment",    "label": "Apartment Profile"},
"list_receivables":   {"target": "profile_receivable",   "label": "Receivable Details"},
"list_receipts":  {"target": "profile_receipt_entry","label": "Receipt Details"},

# Profile actions in registry.py
"profile_apartment": {"actions": {
    "pay_dues":   {"target": "form_pay_dues_new",  ...},
    "gate_pass":  {"target": "modal_qr",           ...},
    "new_concern":{"target": "form_concern_new",   ...},
    "issue_noc":  {"target": "form_noc_print",     ...},
}},
```

---

## 7. Authentication, Roles & Security

### Login Methods

```
Login modal:
  [Password]   email + password  → authenticate_user(method="password")
  [PIN]        email + 4-digit   → authenticate_user(method="pin")
  [Pattern]    email + dot-grid  → authenticate_user(method="pattern")
  [Master]     email + password  + is_master_admin=TRUE DB check
```

### Auth Store Schema

```python
{
    "user_id":       int,
    "email":         str,
    "role":          "admin" | "apartment" | "vendor" | "security" | "accountant"
                     | "supervisor" | "staff" | "auditor" | "adviser" | "master",
    "society_id":    int | None,   # None for master admin
    "linked_id":     int,          # FK → apartments.id / vendors.id / security_staff.id
    "apartment_id":  int | None,   # = linked_id when role="apartment"
    "vendor_id":     int | None,   # vendors.id (NOT users.id)
    "authenticated": True,
    "token":         str           # JWT
}
```

> **Note:** `vendor_id` in auth-store is `vendors.id` (via `linked_id`), but `fn_vendors_list` returns `users.id` as the row `id`. When loading a vendor profile or applying portal filters, use `auth.get("user_id")` to match `fn_vendors_list`'s `id` column.

### Forgot Password Flow

**Plan expiry (A13).** A paid society whose `plan_validity` has passed can no longer log in, and open sessions are cut off at the router with a "Plan Expired" page. The `Free` plan never expires and Master (no society) is exempt. `PLAN_GRACE_DAYS` (env, default 7) keeps an expired society usable for a few days after the validity date; set it to `0` for a hard cut-off. The rule lives in `app/security/plan_guard.py`; Master renews by editing the society's validity date.

1. User enters email → `request_password_reset()` → SHA-256 token stored in DB with a 1h expiry (`RESET_TOKEN_HOURS`)
2. Token is emailed via `app/services/mailer.py` (uses the `SMTP_*` settings). If SMTP is not configured or the send fails, the token is written to the server log so an operator can relay it. The user always sees the same message, "Reset mail sent if account available in database.", whether or not the account exists or the mail went out. The mail server should offer **STARTTLS**; if it does not, the mail is still sent but a warning is logged and the message travels unencrypted. **For Gmail (`smtp.gmail.com:587`):** Gmail rejects a regular account password at `AUTH` and closes the connection. Enable **2-Step Verification** on the Google account, then go to **Security → 2-Step Verification → App passwords**, generate a password for "Mail", and paste the resulting **16-character App Password** (no spaces) into `SMTP_PASS` in `.env`. Restart the app after changing it.
3. User enters token + new password → `reset_password()` → hash updated, token cleared

### Roles, residencies and seats — three different things

Keeping these apart explains most of the permission questions in this codebase:

1. **Login role** — `users.role`, constrained to `admin`, `apartment`, `vendor`,
   `security`, `accountant`, `supervisor`, `staff`, `auditor`, `adviser`
   (`PERSISTED_ROLES` in `app/security/roles.py`). `master` is **virtual**: an
   `admin` with no `society_id` and `is_master_admin = TRUE`, derived by
   `resolve_role()` and written into the session/JWT, never into the database.
2. **Resident type** — `users.user_type` on an `apartment` login: `owner`,
   `family`, `tenant` or `visitor`, with `linked_id` pointing at the flat.
3. **Office-bearer seat** — `committee_offices` plus `user_role_assignments`
   (`society_president`, `society_secretary`, `treasurer`, `committee_member`,
   …). A seat is held *through* an owner login and adds capabilities; it does not
   create a login. `app/services/committee_service.py` keeps the two records in
   step, and a flat in arrears cannot hold office (bye-law 7).

Role codes used in gate passes and `gate_access.role` live in the same module
(`ROLE_CODES`, `CODE_FOR_ROLE`, `EMPLOYEE_CODES`, `ALWAYS_PASS_CODES`), and the
landing route for every role lives in `PORTAL_HOME`. Nothing else should
hard-code a role string.

### Authorization — four layers, deny by default

| Layer | File | What it decides |
|---|---|---|
| Portal gate | `app/security/roles.py` | Which dashboard a login may land on (`resolve_role`, `normalize_role`, `portal_home`). Unknown spellings are denied, not guessed. |
| Session guard | `app/security/guards.py` | `@require_session` refuses a Dash callback body when there is no real Flask-Login session, whatever `auth-store` claims. `scripts/check_callback_guards.py` enforces it in CI, with a reviewed allowlist for login/reset/router callbacks. |
| RBAC + capability engine | `app/security/policy.py`, `authorization.py`, `service_guard.py` | `can(user_id, action, resource, society_id, entity_id, amount)` reads active `user_role_assignments` → `role_permissions`; capabilities are explicit names, never wildcards; tenant isolation is a hard deny; platform operators have **no** society-data capability; a maker cannot approve/post/reverse their own item; amount thresholds and time-bound delegations are honoured. `service_guard` is the service-boundary wrapper and writes `audit_events`. |
| Domain guards | `setup_guard.py`, `plan_guard.py`, `adviser_access.py`, `stamp_scope.py` | A society that is not `active` cannot post or bill; an expired paid plan locks out after `PLAN_GRACE_DAYS` (default 7, `Free` never expires); an adviser login works only inside a signed appointment; print/email stamps are ownership-scoped. |

Identity for every audit field and scoped query comes from
`app/security/audit_context.py` (server session), never from the browser's
`auth-store`. That was a real vulnerability class: the store is a localStorage
value, so any callback that trusted its `role`/`society_id` was forgeable by
calling Dash's update endpoint directly.

### Secrets, signing keys and the vault

| Secret | Where it lives | Purpose |
|---|---|---|
| `SECRET_KEY` | host env | Signs the Flask-Login session cookie. Production refuses to boot with a missing, known-default or <32-character value (`app/security/secret_policy.py`). Development generates a random per-process key, so sessions do not survive a restart. |
| `JWT_SECRET_KEY` | host env | Signs access/refresh JWT pairs (`app/auth/jwt_handler.py`). Same fail-closed policy. |
| `SECRET_VAULT_KEY` | host env, **not** the database | One Fernet key, or several comma-separated during rotation. Wraps every society's per-purpose signing keys (`app/services/secret_vault.py`). Production calls `assert_vault_ready()` at startup and refuses to boot without it. |
| `SECRET_MASTER_KEY` | operator's own machine only | Authorises a vault-key rotation (`scripts/rotate_vault_key.py`). Never read by the web app. |
| `LEDGER_ANCHOR_SECRET` | legacy, optional | Only verifies anchors signed before per-society ledger keys existed; new anchors use `SIGNING_LEDGER`. |
| `ESIGN_CALLBACK_SECRET` | host env | HMAC of the raw eSign callback body; with no secret set, every callback is refused. |

Each society gets four independent HMAC-SHA256 keys — `SIGNING_QR`,
`SIGNING_NOC`, `SIGNING_AGREEMENT`, `SIGNING_LEDGER` — created from
`os.urandom`, stored wrapped in `society_signing_keys`, and unwrapped only inside
`app/services/signing_service.py`. Every signed message carries a purpose label
(`Esatehub/v1/<PURPOSE>/society:<id>|`) so a QR tag cannot pass as a NOC
signature. Rotation retires a key version without deleting it, so old records
still verify; revoking a compromised key makes later signatures "untrusted".
Creation, rotation and revocation are audited.

### Public, unauthenticated surfaces

Only these are reachable without a login, and each is deliberately narrow:

* `GET /verify/<kind>/<id>` and `GET /verify/certificate/<id>` — recompute a
  signed record's hash and show valid/superseded/revoked/tampered/untrusted/
  unsigned, plus the signing offices. They never show content, names, flats or
  voter information (`Cache-Control: no-store`, `X-Robots-Tag: noindex`).
* `POST /api/esign/callback/<vendor_request_id>` — HMAC-authenticated vendor
  callback, idempotent, returns only a status.
* `GET /health` — database liveness, no data.
* The login/reset endpoints themselves.

---

## 7A. Capabilities and Permissions

EstateHub is a Society Management WebApp for India. The default legal regime is `UP_AOA_2010`; other regimes are
selected per society (`society_legal_regime`). Who may do what is decided in layers, each with a single source:

| Layer | Question it answers | Where |
|---|---|---|
| Capabilities | May this login perform this action at all? Enforced server-side. | `app/security/authorization.py` (`Cap`, `DEFAULT_CAPABILITIES`, `capability_matrix()`), `service_guard.py` |
| Screen verbs | Which of **new / view / edit / delete** buttons and which sidebar tabs does a role see? | `app/security/ui_permissions.py`, `_PORTAL_PERMS` in `drilldown/renderers.py`, `crud_matrix()` |
| Maker / checker | Who must approve what somebody else made? | `app/security/maker_checker.py` (policy table; see status below) |

### Who is who

- **Master** registers a new society on the Master portal. **Admin** (the society's own login) onboards it and seats the committee.
- **Core committee** = President, Secretary, Treasurer (statutory). **Vice-President** and **Joint Secretary** are optional;
  other members sit as Working Committee members. Seats are recorded in `committee_offices` (`committee_service.appoint`).
- Core officers have an **Owner portal** (their flat) and an **Admin portal** (committee work).
- **Admin login = President.** Once a President is seated, the society's own admin login holds the same powers
  (`committee_service.sync_admin_president`); it is revoked if the presidency falls vacant. In sign-offs the two logins are
  **one seat**: the admin login can never be the second signee next to the President.
- **Vice-President** acts as President, and **Joint Secretary** as Secretary, **only while the principal is absent** (seat vacant
  or declared absent). Otherwise they are ordinary committee members.
- All sitting committee members may vote in **Board Meeting / Working Committee** polls.
- **Accountant** is subordinate to the Treasurer; **Supervisor** is subordinate to the Secretary. Escalation goes up, never sideways.
- Other portals: Owner (owner / family / tenant / visitor), Vendor, Security, Staff, CA, Auditor.

### Maker / checker

Every transaction and day-to-day activity has a maker and, unless marked *none*, a checker. **Core** = any of President,
Secretary, Treasurer. **System** = programmed by the application. A maker never checks their own entry. "2 signees" means two
*other* Core seats must sign.

**Receipts**

| Maker | Creation checker | Reversal checker | Example |
|---|---|---|---|
| Owner / Security | Accountant or Core | Accountant or Core | parking, breakage / other fines, event tickets |
| Accountant | Treasurer or Core | Treasurer or Core | NOC issued |
| President / Secretary / Treasurer | none | Core, 2 signees | fines |
| System | none | none | maintenance dues |

**Expenses**

| Maker | Creation checker | Reversal checker | Example |
|---|---|---|---|
| Security / Supervisor | Accountant | Accountant | |
| Accountant | Treasurer or Core | Treasurer or Core | |
| President / Secretary / Treasurer | Core, 2 signees | Core, 2 signees | assets, deposits |
| System | none | none | salaries, admin callbacks |

**Non-financial (any activity)**

| Maker | Checker |
|---|---|
| Owner / Vendor / Security / Staff | Supervisor |
| Supervisor | Secretary or Core |
| Accountant | Treasurer or Core |
| President / Secretary / Treasurer | Core, 2 signees |

If the primary checker's role is not filled (no Accountant, no Supervisor) the superior may check instead.

### Implementation status (honest)

- **Enforced for receipts and expenses** once a Core office is seated (`fn_mc_enforced`; before that the onboarding admin works
  under the older rules). The pure table (`app/security/maker_checker.py`) is the specification; `database/estatehub.sql` enforces
  it next to the data (`fn_mc_rules()`, `fn_mc_check_error`, `fn_mc_gate_expense`, `fn_mc_reversal_gate`), and
  `app/services/maker_checker_service.py` is the Python door. `test_maker_checker_sql_parity.py` fails if the SQL table and
  `RULES` differ; `test_maker_checker_sql_live.py` exercises the enforcement against PostgreSQL.
  - `fn_receipt_verifier_error` and `fn_verify_expense` accept only the checker class the table names for that maker; the older,
    more specific refusals (own flat, officer policy) still show first.
  - Two or more **different Core seats** sign where the table says so (an officer's expense; any expense or reversal above the
    society's approval threshold, `expense_approval_policy`). One person counts once; the admin login and the President are one
    seat; the maker's own seat can never sign. If too few seats exist the spend is flagged `MC_QUORUM_SHORT` for ratification.
  - **Deputies**: Vice-President acts as President, Joint Secretary as Secretary, only while the seat is vacant or a declared
    absence (`committee_absences`) covers the date.
  - **Conflict of interest**: nobody from the maker's flat, or the flat the entry is for, checks it.
  - **Reversal** is a request (`mc_reversal_requests`) a checker approves; a confirmed entry is reversed by a contra journal, a
    pending one is voided; trigger `trg_mc_reversal_required` refuses any cancel without an approved request. Nothing is deleted.
- **Also enforced (commit 85a6ea6, 17 Dec 2026):**
  - **Reversal sign-off**: the list screen asks for a reason (`form_reverse_entry`); the checker signs in **To Do** with a password
    (`maker_checker_service.approve_reversal`). The database consumes a one-use proof (`mc_signature_proofs`) before accepting a
    signature. A request older than `STALE_DAYS` widens UP to any Core seat (`fn_mc_reversal_check_error`) and a scheduler job
    (every 6 h, `fn_mc_flag_stale_reversals`) flags it and notifies the Core officers.
  - **Non-financial checks**: engine in SQL (`mc_checks`, `fn_mc_check_open` / `fn_mc_check_decide`), shown in To Do. Closing a
    concern asks for one (`loaders.close_concern`).
  - **Committee-only polls** (`polls.open_to = 'committee'`): enforced when voting and counting, hidden from non-members
    (`fn_poll_visible_to`), one vote per flat.
  - **Poll kinds and weighting** (`polls.open_to` / `polls.vote_basis`, stored values unchanged): GBM ALL (`all_members`) and GBM No Due
    (`no_dues`) are counted by a toggle, **undivided interest %** (default, UP_AOA_2010 bye-law 8) or **flat area**; WC (`committee`) is
    always one vote per flat and has no toggle. The create screen offers only those two weights for a GBM poll; older polls keep and show
    their stored basis.
  - **Admin-first landing**: a Core officer lands on the Admin portal (`portals.preferred_portal`); a stated Owner choice is honoured.
  - **Segregation of duties**: vendor enrolment, bill approval and payment release are logged by triggers (`sod_step_log`); one
    person doing all three is flagged `SOD_CONFLICT`.
  - The To Do card is on the Accountant and Supervisor dashboards.
- **Still different from the table** (`maker_checker.KNOWN_DIVERGENCES` has the full list):
  - Only concern closure asks for a non-financial check; notices, rule changes and the like are not wired in yet (engine ready).
  - Payables, fund withdrawals, asset / deposit disposals and event tickets keep their own approval rules on purpose.
  - The password is checked by the application; the database only enforces that a fresh one-use proof exists.
  - SoD covers a vendor's bills and payments only (enrolment, bill confirmed or signed on the approval ladder, payment verified);
    expenses that are not for a vendor have no chain.
  - **Deliberate:** a committee poll gives one vote per flat (two members from one flat share a vote and the voter sees a
    conflict-of-interest warning); the admin login can see such a poll but not vote; a deputy (Vice-President / Joint Secretary)
    standing in for a principal does not get the Admin-first landing.

- **In office / On leave** (17 Dec 2026): every committee bearer (all six offices) has a switch in the avatar menu (the ▾ beside the
  avatar). On leave marks their own seats absent (`committee_absences`, `source = 'self'`) so the Vice-President / Joint Secretary
  can stand in; Core officers and the admin login can still declare an absence for someone else (`declare_absence`). **A person on
  leave (or declared absent) cannot check or sign**: their seat is dropped from `fn_mc_effective_offices` / `Actor.on_leave`, the admin
  login does not stand in as President while the President is away, and a deputy who is also on leave does not stand in. Two
  Working Committee members: one leave is not an absence of the office.
- **Poll kinds** (`polls.open_to`): **GBM ALL** (`all_members`, every flat's owner, 1 vote per flat), **GBM No Due** (`no_dues`, owners
  of flats with no dues) and **WC** (`committee`, Working Committee: sitting committee members only, 1 vote per flat, never weighted).
  **A member on leave (absent) cannot vote in a WC poll, and the WC quorum base counts only members in office; leave is a committee
  matter, so the same person still votes as an owner in a GBM poll.** Two members in one flat share the flat's vote (the voter gets a
  conflict-of-interest warning).
- **A member on leave cannot sign a document** (NOC, agreement, resolution, minutes, expense and every other record in the signature
  panel) or act in any gate that uses `document_signing.serving_offices` (fund withdrawals, ratifications, instrument verification,
  adviser decisions, compliance certificates). `trg_doc_signature_absent` refuses the insert even if a path skips the Python check.
- **Dates are India time.** `fn_today_ist()` replaces `CURRENT_DATE` in committee terms, committee polls and the maker-checker
  functions, so the result no longer depends on the database session timezone (Aiven may refuse to set it).

Upgrading a live database: `python database/alter_database.py --upsert --dry-run`, then `--upsert`, then
`python database/app_role.py --apply`. `--upsert` adds the `committee_absences.user_id` / `source` columns and the leave index by itself; to apply them on
their own first, use a one-off `--file` script (kept out of the repository: `estatehub.sql` is its only `.sql` file).

Change a rule in `maker_checker.RULES` and its test together; the README table above must match.

## 8. KPI Dashboard System

### How KPIs Work

1. **Definition** — each KPI is a dict entry in `KPI_CARDS` (`card_catalogue.py`)
2. **Shell rendered** — `make_kpi_card()` creates the clickable card with `id={"type":"kpi-value","card_id":"..."}` showing `"—"` placeholder
3. **Value filled** — `refresh_kpi_values()` pattern-matches ALL `kpi-value` IDs, runs each SQL query on `url.pathname` or `auth-store` change
4. **Portal scoping** — apartment/vendor/security portals use entity-specific SQL overrides, not the global `society_id`-scoped query
5. **Click action** — `DRILLDOWN_MAP` maps each `kpi_*` id to a target list card + optional filter

### KPI Definition Schema

```python
"kpi_apartments_total": {
    "query":  "SELECT COUNT(*) AS v FROM apartments WHERE society_id=%s AND active=TRUE",
    "params": 1,          # number of %s bindings (all are society_id repeats)
    "format": "number",   # number | currency | percent | date | text
    "icon":   "fa-home",
    "color":  "#1859b8",
    "title":  "Apartments",
    "group":  "active",   # subtitle shown under value
},
```

### Format Types

| Format | Example Output | Notes |
|---|---|---|
| `number` | `1,234` | Integer with comma separator |
| `currency` | `₹2.50L` / `₹1.20Cr` / `₹850` | Auto-abbreviates at 1L / 1Cr |
| `percent` | `12.5%` | One decimal place |
| `date` | `in 14d` / `3d ago` / `24 Jun 2025` | Relative within 30d, absolute beyond |
| `text` | `Active` | `.title()` cased |

### KPI Audit Report

Navigate to **Admin → Customize → KPI Audit** and click **Run Full Audit**:
- Executes every KPI query against the live DB with your `society_id`
- Status per KPI: ✓ OK / ⚠ NULL / ✗ ERROR / ⊕ DUPLICATE KEY
- Shows raw value, formatted value, execution time (ms)
- Detects duplicate keys in `KPI_CARDS` dict via source-file regex scan

---

## 9. Financial Module

### EstateHub Compliance — Statutory Framework Coverage

Mapped against the consolidated statutory framework for Indian RWAs/CHS/AOAs (`database/Statutory Compliance Framework for Indian RWAs.pdf`) — both its core statutory table (Income Tax Act, TDS, GST, earmarked-fund/bye-law regime) and its Section 1 internal-audit checklist, which is where the Labour & Safety row below comes from. ✅ = implemented and live-verified. 🟡 = partially covered or not yet built (see note). State Cooperative Societies Acts / Model Bye-laws vary by state — coverage below is UP AOA 2010–first, with a jurisdiction table so other states can be added without a schema change.

| Regulatory Area / Statute | Governing Sections / Rules | Statutory Requirement & Scope | EstateHub Coverage |
|---|---|---|---|
| Income Tax Act, 1961 — Taxability & Mutuality | Sec. 2(31), Sec. 4, Doctrine of Mutuality | Member maintenance is exempt under Mutuality; non-mutual income (bank interest, rentals, cell towers) is taxable at AOP rates | ✅ `accounts.mutuality_nature` tags every income account mutual/non-mutual; `fn_income_tax_summary_fy` + Mutuality Summary export (`income_tax_export.py`) segregate the two automatically |
| Income Tax Act, 1961 — Deductions | Sec. 80P(2)(c) / 80P(2)(d) | Deduction on interest from cooperative banks, claimed via annual return | 🟡 Not yet tracked — no 80P deduction computation; would sit alongside the mutuality report |
| Income Tax Act, 1961 — Return of Income | Sec. 139(1), Sec. 44AB | Annual ITR-5 filing; tax audit if commercial turnover exceeds threshold | 🟡 Out of e-filing scope by design (EstateHub is a books-of-account system, not a TRACES/ITR e-filer); no Sec. 44AB turnover-threshold flag yet |
| TDS (Income Tax Act, 1961) | Sec. 194A, 194C, 194H, 194-I, 194-IA/IB/IC, 194J | Deduct TDS on vendor payouts (contracts, professional fees, rent, brokerage, etc.), remit, file 26Q | ✅ `tds_compliance.py` — full section/rate/PAN-vs-no-PAN engine (`fn_compute_tds_pct`), single-bill & annual-aggregate threshold logic, no-PAN warn/block setting; `tds_export.py` produces a structured 26Q-shaped quarterly export (a CA transcribes it into the government portal — not a live TRACES integration) |
| Labour & Safety Compliances | EPF & MP Act, 1952 / ESI Act, 1948 / Contract Labour (Regulation & Abolition) Act, 1970 | Minimum-wage/EPF/ESIC compliance for direct employees; manpower agencies (security, housekeeping) must furnish monthly PF/ESIC challans (ECR) before their invoice is cleared | 🟡 Not tracked at all — no ECR/PF/ESIC challan capture, verification, or invoice-hold gate exists anywhere in the vendor payment flow (`fn_save_expense`/`fn_verify_expense`); this is a genuine gap, not a partial implementation, and would need a new challan-attachment + hold-until-verified step ahead of TDS deduction |
| GST (CGST Act, 2017) | Sec. 22(1), Notification 12/2017-CT(R) Entry 77 | ≤ ₹7,500/month/member exempt; above that, 18% on the entire amount if society turnover > ₹20L (₹10L special-category states); RCM on unregistered vendors | ✅ `gst_rates` table (replacing hardcoded 18%), registration-threshold gate, segregated RCM CGST/SGST/IGST Payable + ITC-Receivable accounts, interstate/IGST determination via `societies.state`/`vendors.state`; `gst_export.py` produces a GSTR-1/3B-shaped summary |
| Reserve Fund | Societies Registration Act / State Cooperative Societies Acts (e.g. MCS Act Sec. 66 / 154B-17) | Statutory reserve from net surplus, for long-term solvency. Under the UP regime the ½% transfer fee does **not** go here: bye-law 39 sends it to the Major Repair Fund (3270) | ✅ Mapped to the `RESERVE_FUND` statutory head (UP AOA regime); ledger-segregated from operating income, verified via reserve-fund-segregation test scenarios. **The net-surplus appropriation is automatic** — closing a financial year transfers the society's configured share (`reserve_appropriation_pct`, default 25%; a society policy, since the Act and Model Bye-Laws fix no percentage) of that year's surplus into the reserve (see How Money Enters Each Fund below) |
| Sinking Fund | Not prescribed by the UP Apartment Act 2010 or the 2011 Model Bye-Laws (society policy / builder agreement) | Dedicated fund for structural overhauls, lifts, DG sets; any rate (e.g. ~0.25–0.33%/yr of construction cost) is a society choice, not a UP statutory rate | ✅ Dedicated `Sinking Fund Reserve` ledger account, per-society rate config (`sinking_fund_rate_basis`: per-sq-ft or construction-cost), state-specific statutory rate defaults (UP/MH) in `state_compliance_thresholds`, auto-billed monthly |
| Repair & Maintenance Fund | UP Apartment Act 2010 s.18 (common expenses by undivided interest) | Routine upkeep of common areas/plumbing/electricals; no minimum rate is fixed by the UP Act or Model Bye-Laws | ✅ Dedicated `Repair & Maintenance Fund Reserve` ledger account, same rate-config/billing pipeline as Sinking Fund |
| | Corpus Fund | RERA Act, 2016 (Sec. 11(4)(g), Sec. 17) / State Apartment Ownership Acts | One-time builder-handover capital receipt; principal inviolable, only interest deployable | ✅ Dedicated `Corpus Fund` ledger account, mapped to its statutory head; balance sheet treats it as a capital reserve, not operating income (per the three-statement report's I&E vs. Balance Sheet split). **Principal protected at the ledger level** — `accounts.statutory_lock_pct` (100.00 for the seeded Corpus Fund) is enforced by `fn_process_fund_utilization()`, which refuses any draw that would breach the locked share and reports the deployable amount separately |
| UP Apartment Act 2010 / Model Bye-Laws 2011 — Major Repair Fund | Model Bye-Laws bye-law 39 | ½% of the transfer value on a **sale**, payable by the **seller**, goes to the association for major repairs (no fee on gift / succession); No Dues Certificate deemed granted if not refused within 15 days | ✅ Engine + card — `fn_record_apartment_transfer` levies the fee as a receivable into account 3270 (head `MAJOR_REPAIR_FUND`) with its accrual leg; `fn_nodues_certificate_status` tracks the 15-day deemed grant; `fn_ensure_major_repair_fund` creates 3270 idempotently. UI: **UP AOA Compliance** card §3 |
| UP Apartment Act 2010 — Undivided interest | Act s.5(2), s.12(1)(f), s.18(1) | Common expenses are shared by each flat's percentage of undivided interest in the Declaration | ✅ Engine + card — `apartments.undivided_interest_pct` (flat area ÷ total area × 100 until the Declaration's own figure is entered) + `fn_undivided_interest_report/summary` + `fn_backfill_undivided_interest`. Billing can run **by undivided interest** (`apt_charges_fines_basis.billing_basis`, monthly budget × %); default stays per sq ft, and a flat without a % falls back to per sq ft. Sinking/repair levies stay per sq ft. Switch it on the UP AOA Compliance card §2 |
| UP Model Bye-Laws — Bye-law 49 filings | bye-law 49 | Audited statement by 31 Jul, copy to competent authority by 15 Aug, summary to owners within 15 days, owner and loanee lists attached | ✅ Engine + card — `fn_statutory_calendar` + `aoa_statutory_filings` (upsert per `fy_start_year`); `fn_aoa_owner_list` / `fn_aoa_loanee_list`. UI: UP AOA Compliance card §1, including an Excel download of both lists |
| UP Model Bye-Laws — Bye-law 7 | bye-law 7 | Owners with arrears over 60 days cannot vote or stand for the Board | ✅ Engine + card — `fn_bye_law7_eligibility` / `fn_bye_law7_cutoff_date`. Whether "year" means financial or calendar year is contested; default is financial year, switchable via `regime_rule_parameters.bye_law7_year_basis`, the `p_basis` argument, or the card's basis dropdown. Uses the balance outstanding when called. Card §4 |
| UP Apartment Act 2010 — Section 22 | s.22 | Essential services may be cut only after >6 months default, 7 days notice, a general-body resolution, certified copy to the competent authority and owner, a one-month wait, a displayed notice and the appeal window | ✅ Engine + card — `service_cutoff_proceedings` + `fn_service_cutoff_check` reports blockers and the earliest lawful date; it never cuts anything itself, and the card refuses to record a cut-off the check does not allow. Card §5 |
| UP Model Bye-Laws — Cash and cheque limits | financial provisions (bye-laws 46-52) | Petty cash ceiling ₹20,000; payments above ₹2,500 by cheque | ✅ Engine + card — `fn_verify_expense` flags cash payments over the threshold (`compliance_flags`), or refuses them when `societies.cash_limit_mode='block'`; `fn_petty_cash_check` compares cash-in-hand with the ceiling; `fn_disburse_owner_loan` applies the same limit to cash disbursals. Card §7 is read-only |
| UP Model Bye-Laws — Loans to owners | bye-law 3(1)(f) | The association may lend to owners | ✅ Engine + card — `fn_disburse_owner_loan` (Dr Loans to Owners 1410 / Cr cash or bank; resolution reference mandatory; cash limit applies) and `fn_repay_owner_loan` (Cr 1410 principal, Cr Interest on Owner Loans 4116 interest). Loans entered before this change stay register-only and cannot be repaid through the ledger. See [Owner Loans & Loanees](#owner-loans--loanees-bye-law-31f) |

### UP AOA Regime Parameters — `regime_rule_parameters`

Every statutory threshold the UP layer enforces is **data, not code**, in `regime_rule_parameters (regime_code, rule_key, value, value_text, unit, source_reference, effective_from, effective_to)`. Looked up through `fn_regime_param_num(society_id, key, on DATE DEFAULT CURRENT_DATE)` / `fn_regime_param_text(...)`, which pick the latest row whose `effective_from <= p_on` and whose `effective_to` is NULL or still open — so a rule change is a data migration, never a redeploy.

A society reaches these rows only through `society_legal_regime` (assigned by `seed.py:seed_society_legal_regime()` where `societies.state = 'Uttar Pradesh'` → `UP_AOA_2010`, `effective_from 2011-11-16`). **If that row is absent, every function in this layer returns empty/`NULL` rather than a default** — see the "rule not applicable ≠ compliant" note below.

| `rule_key` | Value | Unit | What it drives |
|---|---|---|---|
| `transfer_fee_pct` | `0.5` | % of value | Bye-law 39 fee on a flat transfer → Major Repair Fund. **Also the on/off switch for the whole card** |
| `nodues_deemed_days` | `15` | days | No Dues Certificate deemed granted if not refused within 15 days |
| `petty_cash_limit` | `20000` | INR | Cash-in-hand ceiling (`fn_petty_cash_check`) |
| `cash_payment_cheque_threshold` | `2500` | INR | Cash above this must be cheque/bank. Only `mode='cash'` counts as a breach — the threshold pre-dates UPI/NEFT |
| `cash_limit_default_mode` | `'block'` | text | Engine policy (default changed from `warn` after the ER.md review): `block` refuses the posting; `warn` records a `compliance_flags` row and still posts. A society may relax it to `warn` in `societies.cash_limit_mode` |
| `statement_publish_due_month` / `_day` | `7` / `31` | month/day | Bye-law 49 audited statements published |
| `authority_copy_due_month` / `_day` | `8` / `15` | month/day | Bye-law 49 copy to the competent authority |
| `owner_summary_days` | `15` | days | Summary to every owner after publication |
| `arrears_disqualify_days` | `60` | days | Bye-law 7: arrears beyond this bar voting / standing |
| `bye_law7_year_basis` | `'financial_year'` | text | Whether "the year before" is the financial or calendar year (contested — advocates differ) |
| `s22_default_months` | `6` | months | s.22 service cut-off only after **more than** 6 months' default |
| `s22_notice_days` | `7` | days | s.22 notice to the defaulter |
| `s22_wait_months` | `1` | months | Wait after the certified copy goes to the authority and the owner |
| `s22_appeal_days` | `15` | days | Owner appeal window |
| `s20_recovery_months` | `12` | months | Seeded, but **no function in this layer reads it** |

Three override tiers sit on top: **per call** (`p_basis` on the bye-law 7 functions, exposed as the card's basis dropdown) → **per society** (`societies.cash_limit_mode`, set by master in **Master → AOA Rule Editor**) → **per regime + effective date** (insert a new `regime_rule_parameters` row).

> **A rule the society's regime doesn't define returns empty/`NULL`, never a default and never "compliant".** Callers must read that as *rule not applicable*. `fn_bye_law7_eligibility` returns **zero rows** (not "everyone is eligible") when `arrears_disqualify_days` is unset, and the card hides itself entirely when `fn_regime_param_num(society_id, 'transfer_fee_pct') IS NULL`.

### AOA Rule Editor (Master → AOA Rule Editor)

Master-only maintenance of the rule tables behind the UP AOA layer: `app/services/regime_rules_admin.py`, `pages/master_rules_page.py`, `callbacks/master_rules_callbacks.py` (ids prefixed `mrl-`). The role is read from the server-side session, never the browser's auth-store.

| Area | How it changes | Guards |
|---|---|---|
| `regime_rule_parameters` | **New dated version** (`effective_from` ≥ tomorrow, after every existing version); the row it replaces gets `effective_to = start − 1` | Only seeded keys; type/range check per key; bye-law 49 dates must be real and publish ≤ authority copy; unchanged value refused; statutory keys need the amending instrument cited (different from the one on file) plus an explicit confirmation; reason required |
| `legal_instrument_catalog` | Status / applicability / provisions / source / last-verified | Never deleted — retire with `status = 'superseded'`; no future verified date |
| `societies.cash_limit_mode` | `warn` / `block` / blank = regime default | Society must exist; reason required |

Every write is one SQL statement that also inserts into `regime_rule_audit` (append-only; a trigger rejects UPDATE/DELETE), so change and audit commit together. **Integrate to DB** now refuses INSERT / UPDATE / DELETE / TRUNCATE / ALTER / DROP / COPY on `regime_rule_parameters`, `legal_instrument_catalog`, `legal_regime_profiles`, `society_legal_regime` and `regime_rule_audit` — a guardrail, not a security boundary.

**State → regime sync.** `societies.state` is written as a code (`UP`) by the wizard, but every `fn_regime_param_*` / compliance function reads `society_legal_regime`, which only `seed.py` ever filled (matching the full name `Uttar Pradesh`). `fn_sync_society_regime` + trigger `societies_sync_regime` now assign the active regime for a state on insert/update (code or full name; a draft regime such as MH is never assigned; a state with no active regime leaves any existing row untouched).

Owner loans in the dues checks are governed by three policy switches in this editor — see Owner Loans & Loanees.

### Verifying catalogue instruments in bulk (Master → RWA Compliance- INDIA / RWA Compliance (UP))

The master portal has two catalogue tabs: **RWA Compliance- INDIA** (regime `CENTRAL`, Central Acts and Central
Rules) and **RWA Compliance (UP)** (regime `UP_AOA_2010`). On each, the platform master can mark unverified
instruments *verified* without opening them one at a time, in either of two ways. Both use **one opinion reference
(advocate or CA) and one date for the whole batch**; the date may not be in the future (IST), and a blank date means today.

* **Tick and verify.** Tick the instruments you have checked (or **Tick all unverified**), type each one's notification
  number and the `https://` link to its text, then **Verify ticked**.
* **Download template, fill, upload.** **Download template** gives a `verified.xlsx` with the regime's *unverified*
  instruments already listed (sheet *Central Acts Rules* or *UP Acts Rules*: title, year, authority, "applies when").
  Fill in only **Notification / Gazette No.** and **Official URL (Complete)**, then upload it and press **Upload & verify**.
  Rows are matched to catalogue rows by title (and enactment year when given); a title shorter than 15 characters
  matches exactly only. A `verified.xlsx` with both sheets is tracked at the repository root as the reference copy; the
  generated `*_template.xlsx` downloads are git-ignored.

**Rules (both paths).** Only the platform master may use them. All or nothing: every row is checked first, and any badly
filled row (notification number over 255 characters, a link that is not `http(s)://`, a title matching more than one
instrument, an instrument listed twice) stops the whole batch and is reported. On upload, a row left blank in notification
number or link is skipped, an already-verified instrument is skipped (re-verifying would send it back to unverified through
`trg_instrument_unverify`), and titles that match nothing are listed. The writes and one `audit_events` row
(`INSTRUMENTS_VERIFIED_BULK` for tick-and-verify, `INSTRUMENTS_VERIFIED_XLSX` for upload) share one transaction. The
Treasurer's or Auditor's one-row path (`instrument_verification.verify`) is unchanged. Code:
`app/services/instrument_verification.py` (`verify_many_as_master`, `template_rows`, `verify_from_uploaded_xlsx`),
`app/dash_apps/callbacks/master_rules_callbacks.py`, `app/dash_apps/pages/portal_pages.py`.

### Amending a Central / State Act figure (Master → RWA Compliance → "Amendment prompt")

When an Act, rule or notification changes a figure the engine uses (for example the GST exemption of
₹7,500 per member per month becoming ₹10,000), the catalog entry records what the law now says, but the
figure itself lives elsewhere: dated rows in `state_compliance_thresholds` (or `regime_rule_parameters`),
fallbacks hard-coded in SQL functions, and text in the code. The **Amendment prompt** button, beside
*Save catalog entry*, walks the master through finding and changing them:

1. Fill and save the catalog entry ("Edit a catalog entry"), then press **Amendment prompt**.
2. Enter the figure now in use, the new figure and the date it takes effect, then **Find usages & build prompt**.
   The panel searches threshold rows, rule parameters, SQL function source and the `app/` and `database/` files for
   that figure (7500, 7,500 and 7_500 all match; 17500 does not) and builds a prompt from the form and what it found.
3. Copy the prompt to Claude. It asks for: which variable or function must change, the SQL, a verification query, a
   rollback script and the non-SQL follow-ups. It tells Claude to close the old row and add a dated new one with
   `INSERT … ON CONFLICT`, never to overwrite history, never to touch the protected rule tables, and to ask for
   `pg_get_functiondef(...)` before rewriting a function.
4. Paste Claude's SQL into the box and use, as in the KPI Inspector, **Test SQL** (runs it and rolls it back, shows the
   rows it would return), **Export .sql** (download with its SHA-256) and **Integrate to DB**.

**Guard rails.** Integrate runs only on the exact script that last passed Test SQL (changing one character needs a new
test). Scripts that write to the legal-regime rule tables (`regime_rule_parameters`, `legal_instrument_catalog`, …) are
refused: those change through the AOA Rule Editor. `COMMIT`/`ROLLBACK`/`SAVEPOINT` lines and `DROP`/`TRUNCATE`/`DELETE FROM`
are refused. Test and Integrate need the `platform.sql.inspect` capability and are written to the audit log
(`platform.sql.execute`, `platform.sql.integrate`) with the script's SHA-256. Code lives in
`app/services/amendment_prompt.py` and `app/dash_apps/callbacks/master_rules_callbacks.py`. Fallbacks such as
`COALESCE(v_gst_threshold, 7500)` in `fn_auto_generate_receivables`, `database/seed.py` (which re-creates the old
figure on a fresh install) and the display text in `statutory_rules.py` and `renderers.py` are code or schema, so the
prompt lists them as follow-ups for a repository change. The tool does not decide what the law says: confirm the
amendment with an advocate before integrating.

### Bye-Laws Acceptance & Governance

How a society's own decisions — not just the statute — reach the engine. Tables `society_bye_laws`, `meetings`, `resolutions`, `decision_types`, `resolution_effects`; service `regime_rules_admin.py`; functions `fn_resolve_rule`, `fn_get_standing`.

**Four layers; a lower layer never loosens a higher one.**

| Layer | Source | Who decides | Stored as |
|---|---|---|---|
| 0 | UP Apartment Act 2010 / Rules 2011 | Locked | Baseline inside `fn_resolve_rule` (bye-laws 7, 39, 46, 49; ss. 20, 22) and `regime_rule_parameters` |
| 1 | Model Bye-Laws 2011 — per clause: **adopt as-is / adopt with variation / not adopted** | General Body, 2/3 (`ADOPT_BYE_LAW`) | `society_bye_laws.layer = 1` |
| 2 | Society policy — may only tighten a Layer-1 clause | General Body, 2/3 (`SET_SOCIETY_POLICY`) | `layer = 2` |
| 3 | Board decision — operational limits | Managing Committee (`SET_BOARD_PARAM`) | `layer = 3` |

#### Legal hierarchy and decision procedure (Uttar Pradesh AOA)

EstateHub is built first for Uttar Pradesh Apartment Owners' Associations, so every figure below states where it comes from and how sure we are of it. **Authority** (which layer a decision creates or changes) and **majority** (how many must agree) are separate: `decision_types.authority_layer` vs `majority_pct` / `majority_basis`.

| Layer | Instrument | Who may change it | Procedure | Status |
|---|---|---|---|---|
| L0 | Central Acts: Income-tax Act, 2025; Central GST Act, 2017 (and the UP GST Act, 2017, a state law mirroring it); RERA Act, 2016 | Nobody in the society. Not a choice, so there is no "Central Acts" setup step, only a banner on *Legal Regime Selection* | n/a | Verified as to existence; section references still follow the 1961 Income-tax Act and must be re-mapped by the society's CA |
| L0 | UP Apartment (Promotion of Construction, Ownership and Maintenance) Act, 2010 | Nobody in the society | n/a | In force; the 2016 amendment was repealed without being enforced |
| L0 | UP Apartment Rules, 2011 (made under s.30) | Nobody in the society | n/a | In force |
| L0 | Model Bye-Laws, notified 16 Nov 2011 under s.14(6) | Nobody in the society | n/a | Made by the Governor; a society makes its bye-laws in accordance with them |
| L1 | Society bye-laws (the Model Bye-Laws as adopted or varied) | General Body | `ADOPT_BYE_LAW`, `VARY_BYE_LAW`: 2/3 of all votes | Provisional: bye-law 58 as cited by the engine, gazette text not yet checked |
| L1 | A Model clause recorded as **not adopted** | General Body, on a written advocate's opinion | `REJECT_BYE_LAW`: 2/3 of all votes and `advocate_opinion_ref`; never for a clause the Act or Rules back (`STATUTE_BACKED_CLAUSES`) | Provisional: dropping a clause treated as a variation |
| L2 | Society policy | General Body | `SET_SOCIETY_POLICY`: 2/3 of all votes; tighten only | Provisional: a policy that only applies an existing bye-law may need only an ordinary majority |
| L2 | Ordinary General Body resolution | General Body | `GENERAL_RESOLUTION`, `AMEND_CASH_LIMIT`: 51% of all votes, with quorum | Checked: bye-law 2(e) |
| L3 | Board / working committee decision | Committee | `SET_BOARD_PARAM`: simple majority of the committee, then placed before the General Body for ratification (`loa_ratification`) | Provisional |

**How a resolution is checked** (`regime_rules_admin.create_resolution`). A General Body resolution cannot be recorded as passed unless the meeting recorded a quorum **and** the entry gives `owners_present_pct` (owners present in person, at least the society's `poll_quorum_pct`, 30 under bye-law 9) **and** `votes_for_pct` (share of **all** votes in favour, each weighted by the owner's undivided interest under bye-laws 2(e) and 8, at least the decision type's majority). Both are stored on the resolution with the threshold that applied. The engine checks the percentages it is given; it does not yet tally per-apartment votes at a General Body meeting.

**Provisional until ratified.** Every threshold whose `verification` is not `verified` is provisional. A society's General Body ratifies the set with a `RATIFY_VOTING_THRESHOLDS` resolution on a written advocate's opinion; until then the resolution form and the legal hierarchy table say so. `thresholds_ratification(society_id)` reports the status.

**Open items for the society's advocate and CA** (nothing here is a legal opinion):
1. Bye-law 58: does a policy need 2/3, or only an ordinary majority? Confirm the text and fix `SET_SOCIETY_POLICY`.
2. Whether a Model clause may be recorded as not adopted at all, and with which majority.
3. 2/3 for `APPROVE_LOAN`, `APPROPRIATE_FUND` and `SERVICE_CUTOFF` is the engine's stricter reading; bye-law 3(1)(f) and s.22 were not checked for a majority.
4. Re-map every Income-tax Act, 1961 section cited in the app (43(6)(c), 50, 80P, 194C and others) to the Income-tax Act, 2025 for FY 2026-27 onward.
5. Clause numbering: `statutory_rules.py` cites "Act prevails (54)" while the bye-law engine uses `BL_55`; confirm against the gazette.
6. In UP an AOA is itself registered as a society under the Societies Registration Act, 1860 as amended in UP, with the Apartment Act on top; confirm how a Registered Society or Co-operative should be treated when the Apartment Act also applies.

#### Layer of Authority — colour code (VIBGYOR)

Every rule, parameter and adoption is shown with the **layer it comes from**, so a reader can tell at a glance whether a value is the law, the Model Bye-Laws, the society's own policy or a Board decision. Warm colours are reserved for deviation from a higher layer.

| Colour | Badge text | Layer of Authority | Source | Society may change it? |
|---|---|---|---|---|
| 🟣 Violet `#6A1B9A` | `L0 · Central` | 0 | Central Act / Rules (GST, Income Tax, EPF/ESI, …) | No — Master adds a dated row when the law changes |
| 🔵 Indigo `#3949AB` | `L0 · State` | 0 | State Act and Rules (e.g. UP Apartment Act 2010, Rules 2011) | No — locked |
| 🔷 Blue `#1565C0` | `L1 · Model BL` | 1 | Model Bye-Laws adoption (adopt as-is / with variation / not adopted) | Yes — General Body, 2/3, within the Act's limits |
| 🟢 Green `#2E7D32` | `L2 · Policy` | 2 | Society policy | Yes — General Body resolution, tighten only |
| 🟡 Yellow `#FBC02D` (dark text) | `L3 · Board` | 3 | Board / Managing Committee decision (operational limits) | Yes — Board minute, tighten only |
| 🟠 Orange `#FB8C00` (dark text) | `Variance` | — | Marks any value **adopted with variation** from the layer above it | — |
| 🔴 Red `#C62828` | `Not adopted` | — | Clause recorded as not adopted, or a value that conflicts with a higher layer | — |

**Reading the code.**
- **Precedence decides validity; specificity decides the value.** Layer 0 > 1 > 2 > 3 in authority: a lower layer may fill a gap or tighten what a higher layer allows, never loosen it. The value the engine uses is the most specific *active* adoption — Layer 3 over 2 over 1 — falling back to the Layer-0 baseline (`fn_resolve_rule`).
- **A badge shows the layer that supplied the effective value.** Orange or red is an overlay on that badge, not a replacement for it.
- **Provisional choices** (no passed resolution yet) are drawn with a dashed outline in their layer colour; the engine ignores them and the next layer up applies.
- **Statutory means Layer 0.** A parameter is only badged violet or indigo once its provision has been verified; anything unverified is badged as the lowest layer that can be shown to apply, and a society policy must never be presented as statutory.

**Accessibility.** The seven hues are never the only signal: every badge carries its text label (`L0`…`L3`, `Variance`, `Not adopted`), and light-coloured badges use dark text. Contrast of badge text on its fill is at least 4.5:1 for all seven (violet 9.4, indigo 7.7, blue 5.8, green 5.1, yellow 9.7 with dark text, orange 6.8 with dark text, red 5.6).

> **Status.** The layer model, provisional → active flow and `fn_resolve_rule` exist for **bye-law clauses**; the same model now also applies to individual rule **parameters** (see *Scheme packs and parameter-level layers* below). The colour badges are not yet rendered in the UI.

**Layer-3 ratification workflow.** A Board decision (Layer 3) is valid within the MC's delegated powers, but bye-law 47(1) requires it to be placed before the next General Body for endorsement within 180 days. The `loa_ratification` table tracks each Layer-3 decision that became active: it starts `pending`, and `fn_rule` excludes pending/expired/rejected rows so the engine falls through to the Layer-2 value beneath. The society admin ratifies or rejects via a passed GBM resolution through `fn_ratify_board_decision`; the reject path also sets the `society_rule_decisions` row to `not_adopted` so the resolver reverts. A scheduled call to `fn_expire_overdue_ratifications` auto-expires anything past its `ratify_by` date. Pending items surface in the compliance card's "Pending Ratification" list.

**Provisional → active.** A choice saved without a resolution is stored `status = 'provisional'` and remembers the intended outcome in `proposed_status`; the engine ignores it. It becomes active when the society admin records a **passed** resolution (`gov_save_resolution` activates the matching provisional choice automatically; `link_provisional_to_resolution` remains as a service-level manual path). `_check_resolution` refuses a resolution that is not this society's, not passed, for a different clause, of the wrong decision type for the layer, taken at a meeting with no recorded quorum, or (for GBM-bodied types) not taken at a GBM/EGM. `create_resolution` will not record a resolution as passed on a smaller majority than its decision type requires. The four statute-backed clauses (`STATUTE_BACKED_CLAUSES`: BL_07 arrears bar, BL_39 No Dues / transfer fee, BL_49 cash limits and statement filings, BL_55 Act prevails) cannot be "not adopted" unless the society's `droppable_BL_xx` policy (Setup Wizard → Bye-Laws Adoption → Society resolution settings, active once a passed resolution is recorded) says otherwise. Clause numbers and titles follow the Model Bye-Laws notified 16 Nov 2011 (No. 3977/8-1-11-115D.A./02T.C.-I); which clauses are non-droppable is a legal call, so confirm with an advocate. BL_55 can never take a variation. Other Setup Wizard policies: `nodues_blocks_on` (loans only | dues and loans), `vote_ineligibility_basis` (any overdue bill | arrears over 60 days) and `vote_loan_basis` (loan over 60 days past due | any loan past due) for "no dues" polls. Bye-law 7 itself governs Board elections only; poll eligibility is engine policy. Arrears of exactly 60 days are still eligible.

**Where each choice is made**

| Where | Who | What |
|---|---|---|
| Setup Wizard → **Bye-Laws Adoption** | Society admin (own society only) | Radio per clause → provisional Layer-1 row, saved on click (`record_wizard_adoption`). Clauses left alone follow the Model Bye-Laws / Act as written |
| Master → AOA Rule Editor → Society Bye-Laws | Master | Radio form for any layer, with an optional passed-resolution id; register shows layer, state (Provisional / Active) and the intended outcome |
| Master → AOA Rule Editor → Meetings & Resolutions | Master | Record GBM / EGM / MC meetings (quorum flag, minutes path) and resolutions; link a provisional choice to a passed resolution (service-level; the admin's governance screen activates it automatically) |

Every write also inserts into `regime_rule_audit`.

### Constitution Types (UP)

In UP, the Setup Wizard's Constitution dropdown offers four distinct legal forms. **AOA ≠ Co-operative** — they are formed under completely different statutes.

| Constitution Value | Legal Basis | Key Difference |
|---|---|---|
| **AOA** | UP Apartment Act, 2010 | Formed by apartment owners; **the AOA is itself registered as a society** under the Societies Registration Act |
| **REG_SOCIETY** | Societies Registration Act, 1860 (UP amendment) | Traditional registered society (not apartment-specific) |
| **COOP** | UP Co-operative Societies Act | Co-operative housing society — different governance, membership, and audit requirements |
| **GENERIC** | Central laws only | Fallback for states without a seeded regime |

> **Key distinction**: An **AOA under the UP Apartment Act** is a specific legal entity that *also* gets registered as a society. A **co-operative housing society** is formed under the Co-operative Societies Act with different rules for membership, voting, fund management, and audit. The regime selection logic (`regime_for_society` in `statutory_rules.py`) maps **State + Constitution** to a regime code (e.g., `UP_AOA_2010` for UP + AOA). Only UP + AOA is fully seeded today; other combinations fall back to `UP_AOA_2010` as a reference.

### Key Implementation Files

| Component | File |
|---|---|
| **Catalog of Acts/Rules/Bye-laws** | `legal_instrument_catalog` table (seeded from `LEGAL_INSTRUMENTS_UP_AOA` in `database/seed.py`) |
| **Society Bye-law choices** | `society_bye_laws` table; CRUD via `regime_rules_admin.save_bye_law_version()` / `record_wizard_adoption()` |
| **Society Policy choices** | `society_policy_settings` table; specs in `POLICY_SPECS` (`regime_rules_admin.py` lines 405–450); CRUD via `record_wizard_policy()` |
| **Meetings** | `meetings` table (GBM/EGM/MC); `create_meeting()` |
| **Resolutions** | `resolutions` table linked to `decision_types`; `create_resolution()` |
| **Resolution → Rule activation** | `_auto_activate()` (`regime_rules_admin.py` lines 928–973) — fires on passed resolution, activates matching provisional L1/L2/L3 choices |
| **Resolution enactments (regime-wide)** | `resolution_effects` table with handlers `set_regime_param`, `set_society_policy`, `set_board_param`; executed via `execute_enactment()` |
| **Rule resolver (engine)** | SQL function `fn_resolve_rule` / `fn_rule` — reads Layer 0 → 1 → 2 → 3, only tightening |
| **UI: Society governance tabs** | `governance_settings.py` → tabs: RWA Compliance \| Rules \| Society By-laws \| Meetings & Resolutions \| Managing Committee |
| **UI: Managing Committee** | `committee_page.py` / `committee_callbacks.py` / `committee_service.py`. Everyone sees who serves, with each flat's standing and any vacant President / Secretary / Treasurer seat. The President, signed in to the Admin portal (capability `roles.manage`, own society only), appoints an office-bearer flat-first (while no President is seated, the society's own admin login may seat one; the Owner portal never shows the forms): pick the flat, then the owner login and name follow, and bye-law 7 arrears are shown before submitting and enforced by `fn_appoint_office_bearer`. Appointing writes `committee_offices`, the matching RBAC role (`society_president` / `society_secretary` / `treasurer` / `committee_member`) and an audit row in ONE transaction. Ending an office (with a reason) revokes only the role that office gave, and only if no other seat or manual grant still confers it. The setup wizard cannot take committee details because an office needs a flat, so its Administrator step points here |
| **UI: Setup Wizard steps** | `setup_wizard.py` → "Legal Regime Selection", "State Act & Rules", "Model Bye-Laws Adoption", "Funds" |

### Flow Example: Adopting a Bye-law Clause

1. Admin opens **Setup Wizard → Model Bye-Laws Adoption**
2. Chooses "Adopt with variation" for BL_36 (Maintenance and Repairs), enters variation text
3. Choice saved as **provisional** in `society_bye_laws` (Layer 1, status=`provisional`)
4. Later, General Body meets → Admin records **Meeting (GBM)** → records **Resolution** (type `ADOPT_BYE_LAW`, clause `BL_36`, passed, quorum met, 2/3 majority)
5. `_auto_activate()` fires → finds provisional choice for BL_36 Layer 1 → validates resolution matches → **activates** it (status=`adopted_with_variation`, resolution_id linked)
6. Billing engine (`fn_resolve_rule`) now reads the society's variation for BL_36 instead of the Model Bye-law text

### Flow Example: Setting Sinking Fund Rate Basis (Policy)

1. Admin on **Setup Wizard → Funds** step chooses `levy_sinking_fund = yes`, `sinking_fund_basis = per_sq_ft`
2. Saved as **provisional** in `society_policy_settings` (policy_key=`sinking_fund_basis`)
3. General Body passes resolution (type `SET_SOCIETY_POLICY`, clause `BL_46`)
4. `_auto_activate()` → activates the provisional policy → billing engine uses `per_sq_ft` basis

This architecture ensures **auditability** (every change has a resolution trail), **legal correctness** (layers only tighten), and **separation of concerns** (Master maintains statutes; Society admin governs via resolutions).

**`fn_resolve_rule(society, clause, date)`** returns the most specific *active* adoption — Layer 3 over 2 over 1 — and falls back to the Layer-0 baseline. `provisional`, `not_adopted` and resolution-less rows never resolve. `adopted_as_is` resolves to the baseline text.

**`fn_get_standing(society, apartment, date)`** is the one defaulter definition behind No Dues / NOC, poll voting, bye-law 7 candidacy and s.22:

| Column | Meaning |
|---|---|
| `dues_outstanding` / `dues_overdue` | Pending + partial receivables / those past `due_date` |
| `arrears_bye_law7` | Receivables more than `arrears_disqualify_days` (60) past due |
| `loan_outstanding` / `loan_overdue` | Owner-loan balance / the part past the bye-law 7 margin — counted only when the society opts in (`owner_loan_counts_bye_law7`, **default 0**) |
| `ineligible_vote` | Any overdue receivable, or an overdue loan — used by `fn_cast_vote` for "no dues" polls |
| `ineligible_stand` | `arrears_bye_law7 > 0` or overdue loan — bye-law 7 candidacy. *Merely overdue is not enough: arrears must exceed the margin* |
| `noc_blocked` | Any outstanding dues, or an outstanding loan when `owner_loan_blocks_nodues` |
| `s22_blocked` | No receivable beyond `s22_default_months` (and no counted loan) — cut-off not allowed |

**Polls.** `polls.quorum_pct` (default 33.33) and `majority_pct` (default 50). `fn_declare_results` returns `(success, message, results)`. A poll that misses quorum or majority is **not** declared — it stays as it was and the admin sees why; only a poll that carries is marked `results_declared` and notified.

**How the modules are governed**

| Module | Governed by | In the engine today |
|---|---|---|
| Enrollment of apartments / members | Bye-law 29 (register of members), 40 (succession) | 🟡 Register only — no rule-driven check |
| Receivables / receipts | Bye-laws 15, 38 (levy), s.18(1), s.18(2) | ✅ Billing by area or undivided interest; s.20 recovery candidates listed; s.18(2) tenant joint liability tracked |
| Payables / expenses | Bye-law 46–47 (cash/cheque, petty cash), 23(f) (cashbook signature) | ✅ `fn_verify_expense` flags or blocks; `fn_petty_cash_check`; `fn_cashbook_signature_check` |
| Funds | Bye-laws 16–18, 39, 45, 48 | ✅ Fund accounts, FY-close appropriation, ½% transfer fee → Major Repair Fund; 25% reserve as policy; investment check |
| Owner loans | Bye-law 3(1)(f), 44(d) (borrowing) | ✅ Ledger-posted; counted in No Dues / bye-law 7 per policy; `fn_borrowing_check` enforces CA approval |
| Transfers / NOC | Bye-law 39, s.23(2) | ✅ `fn_get_standing.noc_blocked`; 15-day deemed grant; `fn_issue_purchaser_statement` for s.23(2) |
| Polls / voting | Bye-laws 7, 33; quorum | ✅ Eligibility via `fn_get_standing`; quorum + majority at declaration |
| Board elections | Bye-law 7, 8 | ✅ `fn_bye_law7_eligibility` tested as at cutoff; `fn_board_election_eligibility` with weighted voting (bye-law 8) |
| Service cut-off | s.22 | ✅ `fn_service_cutoff_check`; resolution reference recorded |
| Statements & filings | Bye-law 49–52 | ✅ Calendar, filings, owner and loanee lists |
| Entrance / share capital | Bye-laws 4, 5 | ✅ `owner_admissions` table; `fn_entrance_fee_due` / `fn_share_capital_due` |
| Concerns, Channels | Bye-law 9 (Board powers), 13 (committees) | 🟡 Not linked to any bye-law or resolution |
| Vendors, Security | Bye-law 19 (staff), 27 | 🟡 Not linked to any bye-law or resolution |

#### Scheme packs and parameter-level layers

**Scheme = state × constitution.** `legal_regime_profiles` carries a `constitution` (`AOA`, `REG_SOCIETY`, `COOP`, `GENERIC`) and so does `societies`; `fn_sync_society_regime` picks the profile for that pair. Where no researched scheme exists (another state, or a UP society that is not an AOA) the society gets `GENERIC`: central laws only, no state statute, every rule is the society's own decision. A UP co-operative therefore never inherits AOA rules by accident.

**One file per scheme.** `schemes/<CODE>.toml` (`UP_AOA_2010.toml`, `GENERIC.toml`) is the single source of truth for the rules of a scheme. Each `[[parameter]]` says:

| Field | Meaning |
|---|---|
| `instrument`, `provision`, `clause` | The Act / Rules / Model Bye-Laws provision it comes from |
| `nature`, `base_source` | `statutory` exactly when the baseline comes from `central` or `state_act_rules` (Layer 0). `model_bye_law` baselines are Layer 1; `engine_default` has no authority behind it and is shown as an unset default |
| `value` / `value_text`, `min`, `max`, `choices` | Baseline and sanity limits (choices are ordered loosest → strictest) |
| `layers`, `vary_min`/`vary_max`, `tighten`, `droppable` | Which layers may set a value, the envelope a society may vary within, whether Layers 2-3 may only go `lower` or `higher`, and whether a Model Bye-Law clause may be recorded *not adopted* |
| `enforcement`, `feeds`, `implemented` | `hard_wired` / `gated` / `tracked` / `policy`; the SQL functions that read it; `false` if nothing reads it yet |
| `verification`, `verified_on` | `provisional` (unchecked), `checked` (matches the text of the Act or an adopted copy of the Model Bye-Laws; advocate sign-off pending), `verified`, `disputed` |
| `needs_decision` | The society must choose (drives the onboarding list) |

Everything derived from a pack is generated or validated from it: the SQL seed block in `database/estatehub.sql` (between the `GENERATED` markers; rewrite with `python scripts/build_scheme_sql.py`, `--check` in CI), the Master rule editor's `RULE_SPECS`, and the conformance tests in `test/test_scheme_packs.py` (every feed is a real function, every implemented rule is read by the SQL, every rule the SQL reads is defined, statutory rules are Layer 0 and locked, no policy default is presented as law). Needs Python ≥ 3.11 (`tomllib`).

**Decisions at parameter level.** `society_rule_decisions` records the VALUE a society decided for a rule in `rule_parameter_defs` — Layer 1 (Model Bye-Law adoption: as-is / with variation / not adopted), 2 (Society policy, GBM), 3 (Board decision, MC). The society admin records it with the meeting minutes attached; it is **provisional** (ignored by the engine) until a passed, quorate, correctly-typed resolution naming the rule (`resolutions.clause_id = rule_key`) backs it, which `create_resolution` does automatically. Master spot-checks decisions and can **flag** one, which suspends it (`rule_params.review_decision`).

**`fn_rule(society, key, on)`** returns the effective value, the layer that supplied it, its status and source. *Authority decides validity, specificity decides value*: a decision applies only if it passes `fn_rule_decision_check` against the value beneath it (inside the rule's envelope; Layers 2-3 may only tighten), and the most specific valid decision wins (3 over 2 over 1) over the baseline. An invalid decision is ignored, never applied. Statutory rules are Layer 0: no society decision touches them. `fn_regime_param_num/text` are thin wrappers over `fn_rule`, so a society's adopted value reaches every SQL function that reads a rule, with no change at the call sites.

**Known gaps (not yet built)**
- Clause-level variations (`society_bye_laws.variation_text`) are still free text and do not change the engine. A value a society decides for a rule the engine reads is recorded at **parameter** level instead (`society_rule_decisions`, below), and that does reach the engine.
- Parameter-level decisions have service functions (`app/services/rule_params.py`) but no Setup Wizard / Master UI yet.
- `resolution_effects` has no writer, so Master's "pending enactments" list is always empty; provisional → active happens automatically when the admin records a passed resolution (`link_provisional_to_resolution` is the manual service-level path).
- "Tighten only" is enforced for parameter-level decisions (`fn_rule_decision_check`) but not for clause-level free-text variations.
- Meetings and resolutions are recorded by Master; there is no admin/secretary entry screen and no read-only mirror on the Admin UP AOA Compliance card.
- A poll that carries does not create a resolution; ratification at a GBM is manual.
- Voting for Board elections with undivided-interest weighting (bye-law 8) is implemented in SQL (`fn_board_election_eligibility`, `fn_declare_board_election_results`) but has no UI on the compliance card yet; advisory polls still use one-apartment-one-vote.
- Daily cashbook signatures (bye-law 23(f)) and investment checks (bye-law 45) are tracked in tables and checked by functions, but have no write side on the compliance card yet.

> Confirm bye-law numbers and the statute-backed clause list with an advocate before relying on them in a filing.

### UP AOA Compliance Card (Admin → Financials)

Nav tile `kpi_up_compliance` (group `Financials`, icon `fa-gavel`) → card `form_up_compliance`, bypasses `DRILLDOWN_MAP` like `kpi_fund_management`. Present **only** in `DEFAULT_LAYOUTS["admin"]["financials"]`. Admin-only is enforced in **three independent places** — the tile click (`drilldown_callbacks.py`), the card render, and `up_compliance_callbacks._ctx()` on every write — and `society_id`/`user_id` always come from the server session, never the browser. Non-admins (including `master`) get "Admin only."

The card **records and checks**; it never files with an authority, never disqualifies a member and never cuts a service itself. Its standing disclaimer: *"Confirm bye-law numbers with an advocate before relying on them in a filing."* When the regime isn't UP, it renders a single alert pointing at the State field in Society Details.

| § | Section | What the admin does | Component id prefix |
|---|---|---|---|
| 1 | Statement filings (bye-law 49) | Records the three filing dates + auditor, ticks the owner/loanee list attachments (upsert on `(society_id, fy_start_year)`), **downloads the owner + loanee annexures as a 2-sheet XLSX** | `upc-fil-*`, `upc-export-*` |
| 2 | Undivided interest & billing basis | Backfills missing `%` from area share, switches society-wide maintenance billing between `per_sqft` and `undivided_interest` with a monthly budget | `upc-ui-*`, `upc-basis-*` |
| 3 | Transfers: Major Repair Fund & No Dues | Records a flat transfer and levies the ½% fee; then sets No Dues requested / refused / issued dates | `upc-tr-*`, `upc-nd-*` |
| 4 | Who can vote or stand (bye-law 7) | Picks an election date + year basis → lists only the **blocked** flats with overdue amount, oldest due date and days overdue | `upc-b7-*` |
| 5 | Cutting an essential service (s.22) | Opens a proceeding, records each of the 7 steps, and sees the exact blocker list + earliest lawful cut-off date | `upc-s22-*` |
| 6 | Loans to owners (bye-law 3(1)(f)) | Records a disbursement and repayments — see below | `upc-ln-*`, `upc-rp-*` |
| 7 | Cash & cheque limits | **Read-only**: petty-cash badge + the last 10 `compliance_flags` | — |
| 8 | Entrance fee + share capital (bye-laws 4, 5) | Records owner admission; marks entrance fee (₹1,000) and share capital (one share per owner) received | `upc-ad-*`, `upc-ap-*` |
| 9 | Cashbook signature (bye-law 23(f)) | Checks daily cashbook signed; signs a day via the action service | `upc-cb-*` |
| 10 | Investments (bye-law 45) | Validates new deposits against permitted institution types | `upc-in-*` |
| 11 | Borrowing (bye-law 44(d)) | Records a borrowing with its CA approval reference and date | `upc-br-*` |
| 12 | Tenant liability (s.18(2)) | Records tenants and sets a tenancy's end date | `upc-tn-*` |
| 13 | Board elections (bye-law 8) | Weighted voting by undivided interest; declares results | `upc-be-*`, `upc-vt-*` |

**Admissions and borrowings: what the forms do and do not do**

- **Entrance fee:** an unpaid fee goes to the flat's dues. You collect it through Pay Dues, and the admission form won't let you tick it off by hand.
- **Money:** ticking "already received", or recording a borrowing, only updates the register. Record the money through Receipts.
- **New owner:** entering a different owner name for a flat raises a new fee, but replaces the earlier admission row, because the database allows one per flat.

Python side is `app/services/up_aoa_actions.py` (every handler returns `(ok, message)` and re-checks society ownership via `_owns()` before touching a browser-supplied id) plus `app/dash_apps/pages/up_compliance_card.py` (renderer). **The rules are enforced in SQL**; `up_aoa_actions` only validates form input and calls them.

> **`app/services/up_aoa_compliance_service.py` is currently dead code** — a thin read-only wrapper over nine of these functions with zero importers; the card uses `up_aoa_actions` instead. Its docstring is still the clearest statement of the contract ("These functions REPORT. They never cut a service, never disqualify a member and never file anything"), so keep it or delete it, but don't wire both in and let them drift.

### Owner Loans & Loanees (bye-law 3(1)(f))

**The society lends money to a member**, not the reverse. Account `1410 Loans to Owners` is a **Dr** asset under `1400 Loans & Advances Given`, mapped to statutory head `LOANS_GIVEN`; the opposite direction is the separate `2110 Loans & Advances Taken` / `LOANS_TAKEN`. There is no separate "loanees" table and no loanee id — **"loanees" is just the set of flats with an outstanding `owner_loans` balance**, i.e. the annexure bye-law 49 requires.

**How the money moves** — a direct balanced journal into `transactions`, *not* a receipt and *not* a `receivables` row, so it deliberately bypasses the five-path Pay Dues FIFO:

| Action | Function | Legs |
|---|---|---|
| Disburse | `fn_disburse_owner_loan(society_id, apartment_id, loan_date, principal, rate_pct, mode, purpose, resolution_ref, created_by)` → `{loan_id, msg}` | `Dr 1410 principal` / `Cr <primary bank> principal` |
| Repay | `fn_repay_owner_loan(loan_id, repay_date, principal, interest, mode, created_by)` → `{repayment_id, msg}` | `Dr <primary bank> (principal + interest)` / `Cr 1410 principal` / `Cr 4116 interest` |

Both post with `role='apartment'`, `status='paid'`, and a shared `journal_id` from `seq_transaction_number`. The **credit leg is omitted when `mode='cash'`** because `fn_resolve_bank_leg` returns NULL for `cash`/`journal` — cash-in-hand is derived from the cash book, never posted to directly. `fn_repay_owner_loan` takes a `FOR UPDATE` row lock on the loan and re-checks the outstanding balance.

**Validation is engine policy, not statute** (the SQL says so in a comment): a **resolution reference is mandatory** (`"Error: a Board / general-body resolution reference is required"`), `mode='journal'` is refused, and the cash-payment limit applies to cash disbursals. `fn_ensure_owner_loan_accounts(society_id)` idempotently creates 1410 and 4116 and maps 1410 → `LOANS_GIVEN`.

**Interest is simple interest on the outstanding principal, per annum, 365-day year, and it is an estimate — not an accrual:**

```
fn_owner_loan_interest_estimate(loan_id, asof) =
    ROUND( (principal − repaid_amount) × rate_pct / 100
           × GREATEST( asof − GREATEST(loan_date, MAX(repay_date)), 0 ) / 365.0, 2)
```

No journal is ever posted for accrued interest; income is booked **only** when cash actually arrives through `fn_repay_owner_loan` (which validates the principal against the outstanding balance but accepts any interest figure). The clock restarts on *any* repayment, including an interest-only one. Do not confuse the per-loan rate with `setup_wizard.MAX_INTEREST_RATE_PCT` — that is the late-payment cap on maintenance receivables.

**Lifecycle:** there is no status column. The only axis is the derived `owner_loans.ledger_posted BOOLEAN`. Rows inserted directly into the table (i.e. predating the ledger change) are **register-only**: shown in the table and in `fn_aoa_loanee_list`, tagged "register only", excluded from the repayment dropdown, and refused by `fn_repay_owner_loan` with *"this loan is a register-only entry (never posted to the ledger); repay it by editing the register"*. Fully-repaid loans simply fall out of the loanee list and the dropdown. There is **no** requested → approved → disbursed → repaid state machine and **no** two-stage pending/confirm flow as on the Fund Management card — an admin's click posts the full journal immediately.

**Where it lands in the reports:** 1410 is on the Balance Sheet under Assets (`statement_section='Assets'`, head `LOANS_GIVEN`, `has_bf = TRUE` so it carries forward); 4116 is Income in the I&E (`tab_name='Inc'`) and carries `mutuality_nature='mutual'`, so it flows into `fn_income_tax_summary_fy` as exempt income. Loan legs inherit `bank_reconciled = TRUE`, so they never appear as unmatched in bank reconciliation.

> **Owner loans are NOT receivables** — no `receivables` row is ever created — so `fn_apartment_outstanding` (which also drives the NOC check and the flat-deactivation guard) still reports **₹0 for a flat with an unpaid loan**. That function is deliberately unchanged. The loan is instead wired into the three compliance checks, each behind an **engine-policy switch** that master edits in **Master → AOA Rule Editor** (dated, audited; none is a statutory figure, so none needs the amendment confirmation):
>
> | Check | Switch (default) | Behaviour |
> |---|---|---|
> | No Dues (bye-law 39) | `owner_loan_blocks_nodues` (**1**) | `fn_nodues_issue_check` refuses to record the certificate as **issued** while any loan principal is outstanding on the flat — whether or not it has a repayment date. Recording a **refusal** is never blocked. The bye-law's 15-day deemed grant still runs by the calendar, so the Board must refuse inside the window; the Transfers table shows a red *Loan o/s* figure for exactly that |
> | Bye-law 7 | `owner_loan_counts_bye_law7` (**1**) | `fn_bye_law7_eligibility` adds the outstanding balance of a loan whose `due_date` is on or before *cut-off − arrears days* to `overdue_amount`, `oldest_due_date` and `days_overdue` (so a loanee can be ineligible; the amount is not split out) |
> | Section 22 | `owner_loan_counts_s22` (**0**) | Off by default: s.22 concerns unpaid charges, so an overdue loan does not by itself justify cutting a service. When on, an overdue loan counts toward the "dues remain" blocker in `fn_service_cutoff_check`. Whether it may is a legal question — get advice before enabling |
>
> **`owner_loans.due_date`** (nullable, `CHECK (due_date >= loan_date)`) is what makes a loan *overdue*. A loan with no repayment date can never be overdue, so it blocks No Dues but is invisible to bye-law 7 and s.22. Existing loans have none until someone sets it: the card has a *Repay by* field on the new-loan form and a *Set repayment date* control for existing loans (`fn_set_owner_loan_due_date`; blank clears it). `fn_apartment_dues_position(apartment_id, asof)` returns receivables, loan outstanding, loan overdue, an interest estimate and the total for one flat. Not changed: `fn_aoa_owner_list.outstanding_dues` still excludes loans (the Loanees sheet carries them); `start_cutoff` still records receivables only as `arrears_amount`.

Tables: `owner_loans` (`principal > 0`, `repaid_amount >= 0`, `ledger_posted`, `disbursal_mode`, `journal_id` — the trailing `register only` comment on its `CREATE TABLE` is now stale) and `owner_loan_repayments` (`CHECK (principal_amount + interest_amount > 0)`, immutable, no status column). Note `owner_loan_repayments.created_at` is always `NOW()` — a back-dated repayment still records a current creation timestamp; the value date is `repay_date`.

**The loanee annexure** — `fn_aoa_loanee_list(society_id)` returns `sr_no, flat_number, owner_name, loan_date, principal, interest_rate_pct, repaid_amount, outstanding, resolution_ref` for rows where `principal > repaid_amount`, and is written to the `Loanees` sheet of `UP_AOA_Annexures_Owners_and_Loanees.xlsx` (`annexure_workbook_bytes()`, alongside the `Owners` sheet from `fn_aoa_owner_list`). No totals row, no overdue flag, and it does **not** filter on `ledger_posted` — register-only loans appear in the statutory annexure.

**Tests** (both **live-Postgres**, skipped unless `PGHOST` is set; load `estatehub.sql`, run `seed.py`, then point `PGHOST`/`PGDATABASE`/`PGUSER`/`PGPASSWORD` at it):

```bash
python -m pytest test/test_up_aoa_compliance_live.py -v -k "loan or loanee"
python -m pytest test/test_up_compliance_ui_live.py -v
```

### Capital Account vs Corpus Fund — Key Distinction under RWA Laws

| Aspect | **Capital Account (3100)** | **Corpus Fund (3230)** |
|---|---|---|
| **Legal Source** | UP Apartment Act 2010, Sec 14(5); Model Bye-Laws 2011, bye-laws 5 and 46 | RERA 2016, Sec 11(4)(g), 17; State Apartment Acts |
| **Origin** | Member contributions: share subscriptions, entrance fees, common profits (nucleus of reserve fund). UP transfer fees are not capital: bye-law 39 routes the ½% to the Major Repair Fund (3270) | **Builder handover** — one-time payment from developer at society formation (RERA mandatory) |
| **Nature** | Society's **owned equity** — grows/shrinks with member admissions/exits | **Capital reserve** — principal **inviolable** (cannot be spent) |
| **Usage (Principal)** | Capital expenditure, loan repayment, asset acquisition — **General Body approval** | **Never** — only **interest income** deployable |
| **Usage (Interest/Returns)** | Entire surplus available for society purposes | Only **interest earnings** usable (for maintenance/capex) |
| **Accounting** | Cr-normal equity account; balance = members' paid-up capital | Cr-normal reserve; balance = builder corpus + accrued interest (segregated) |
| **Governance** | General Body resolution | General Body (but stricter — RERA-mandated protection) |
| **Tax Treatment** | Not income; capital receipt | Principal = capital receipt (exempt); interest = taxable income |

**In short:** Capital Account = *Members' money* (society owns it, can deploy for capex with GB approval). Corpus Fund = *Builder's money* (society is trustee; principal locked forever, only interest usable).

---

### How Money Enters Each Fund (Current Implementation)

| Fund | Source | Automation | Key Code |
|------|--------|------------|----------|
| **Sinking Fund (3210)** | Monthly member contribution (per sq ft rate) | ✅ **Auto** — `sp_generate_monthly_bills()` creates receivable, `fn_post_receivable_accrual()` credits on payment | `estatehub.sql:2760-2853` |
| **Repair & Maintenance Fund (3220)** | Monthly member contribution (per sq ft rate) | ✅ **Auto** — same pipeline as Sinking Fund | `estatehub.sql:2760-2853` |
| **Reserve Fund (3220)** | `reserve_appropriation_pct` of net surplus (default 25%, society policy) + entrance fees + common profits (UP transfer fee goes to Major Repair Fund 3270, not here) | ✅ **Auto** — `fn_fy_close_preview()` shows the proposed appropriation and every blocker before you commit; `fn_fy_close_reserve_appropriation()` posts it (Dr Income Expenditure A/c → Cr Reserve Fund) and records the closure on the FY Closing card | `estatehub.sql` — `fn_fy_close_preview`, `fn_fy_close_reserve_appropriation`, `fy_closures` |
| **Major Repair Fund (3270)** | ½% of the transfer value on every flat sale (UP Model Bye-Laws 2011, bye-law 39) | ✅ **Semi-auto** — `fn_record_apartment_transfer()` levies it as a receivable with its accrual leg; collect it like any other dues | `estatehub.sql` — `fn_record_apartment_transfer`, `apartment_transfers`; UI: Compliance card |
| **Capital Account (3100)** | Share subscriptions + entrance fees | ❌ **Manual** — onboarding/transfer events | Admin receipt / journal entry |
| **Corpus Fund (3230)** | Builder handover (RERA Sec 11(4)(g)) | ❌ **One-time** — at society formation | One-time setup |
| **Any fund — interest earned on it** | Bank / FD interest on the fund's own balance | ❌ **Manual** — credited to an **income** account, never back to the fund | **Appropriate Income → Fund** on the Fund Management card (`fn_appropriate_income_to_fund`) |

**Sinking & Repair Fund auto-billing details:** `sp_generate_monthly_bills()` calculates per-apartment amounts from `apt_charges_fines_basis.apt_sinking_fund_rate` / `apt_repair_fund_rate` (per sq ft/month), creates `receivables` rows with `acc_id` pointing to the fund accounts, and `fn_post_receivable_accrual()` credits the fund (Cr) when the member pays. Because the receivable row itself carries the fund's `acc_id`, the Fund Management routing below follows the same money automatically on every collection path.

**Statutory reserve appropriation (FY close):** closing a financial year from the FY Closing card automatically transfers the society's configured share of that year's net surplus (`reserve_appropriation_pct`, default 25% - society policy, not a UP statutory rate) into the Repair & Maintenance Fund Reserve. The transfer is one balanced two-leg journal, the receiving account is resolved through `account_statutory_mappings` for the society's own legal regime — preferring an unlocked fund over the law-protected Corpus Fund, which shares the same `RESERVE_FUND` statutory head — and the remaining surplus stays in the P&L and keeps reporting as Reserves & Surplus on the Balance Sheet. Closes are idempotent (`UNIQUE (society_id, financial_year)` plus a `unique_violation` guard), so a double click or two clicks racing cannot appropriate the reserve twice; the second attempt reports `already_closed` having posted nothing. A deficit year is still closeable and records `no_surplus` with no journal, because a loss year carries forward *against* the reserve rather than being funded from it — blocking it would leave the year permanently open. The close refuses to run on books that do not balance.

**Interest appropriation (ad-hoc, any time):** the FY close above only handles the surplus reserve. A **locked** fund's own interest is a separate case: because its principal is inviolable, `fn_process_fund_utilization` refuses any draw against it, so that interest is credited to an **income** account (`4110 Interest Income`, and a locked Corpus Fund in particular earns it) and stays there. Moving it into a spendable fund is `fn_appropriate_income_to_fund` — a Dr income / Cr fund journal on the Fund Management card, `mode='journal'` because the rupees were already banked when the interest was credited. `fn_process_fund_utilization` cannot do this and must not be extended to: it requires a **Dr**-natured debit leg, and an income account is Cr, so it raises *"must be a Dr (expense/asset) account"* on exactly this case. Non-admin callers get a `pending` row that an admin action later confirms via `fn_confirm_fund_appropriation`.

> **Available balance is a subtree figure, never a single row.** The account an admin picks is usually a *rollup* — `4110 Interest Income` has no transactions of its own, its children `4111/4112/4113` carry the postings. Both `fn_appropriate_income_to_fund` and `loaders.get_income_accounts_for_appropriation` therefore sum the account **and every descendant**. An account-only sum reports ₹0 forever and makes the feature look broken on a society that has in fact earned interest.

### Fund Deposit Routing — `fund_bank_account_map`

Fund segregation is enforced at the ledger level (dedicated Cr-natured accounts, never commingled with operating income/expenditure) **and now also at the physical-bank-account level**.

| Layer | Mechanism |
|---|---|
| Which bank a fund's money lands in | `fund_bank_account_map (society_id, fund_acc_id) → bank_acc_id`, edited on the Fund Management card → `fn_set_fund_bank_mapping(society_id, fund_acc_id, bank_acc_id, user_id)`. `p_bank_acc_id = NULL` clears the mapping and reverts the fund to `societies.primary_bank_account_id`. |
| Who sets it | Admin only, **and scoped to their own society** — the function resolves the acting user inside `p_society_id`, so an admin of society A cannot re-route society B's funds. Master admins and unassigned seeded admins (NULL `society_id`) stay permitted. |
| Where it is enforced | `fn_resolve_bank_leg(society_id, mode, credit_acc_id)`. The 3rd argument is **optional and NULL by default**, so every call site that isn't about a fund is byte-for-byte unaffected. It returns NULL for `cash`/`journal` before the mapping is ever consulted. |
| Which call sites pass it | `fn_verify_receipt`, `fn_verify_receivable`, `fn_save_receipt` (one known credit account each), **and both "Pay Dues" engines** — see below. |
| Reconcile the right statement | `bank_statement_lines.bank_acc_id` + a Bank Account selector on the upload modal; candidates are restricted to rows whose money provably landed in that account. |

**The FIFO / selective "Pay Dues" split.** One dues payment routinely settles rows carrying *different* `acc_id`s — a Sinking Fund line (3210), a Repair Fund line (3220), a Maintenance line (4210). `fn_apply_apartment_dues_fifo_core` and `fn_apply_apartment_dues_selective_core` therefore resolve a bank account **per settled row**, accumulate a `{bank_acc_id: amount}` map, and emit **one Dr leg per distinct account** instead of one lump leg to the primary. The invariant is `Σ legs = Σ row takes + overpayment = p_amount`, identical to the single-leg version it replaces; any overpayment goes to the primary account (an advance is maintenance income, not a fund contribution). With no mapping configured the output is exactly the old single primary leg.

> **Both engines must stay in step.** They were originally left pointing at the primary account while the single-verify paths honoured the mapping, which made routing silently inconsistent: verifying dues one flat at a time banked into the mapped account, paying the same dues through FIFO did not. A society with a second account could reconcile an SBI statement against money that had gone to ICICI.

### Fund Management — Write Contract (Do Not Collapse These Two Phases)

Every write callback in `fund_management_callbacks.py` — **Utilize Fund**, **Appropriate Income → Fund**, **Confirm/Cancel** a pending appropriation, and **Save Routing** — is deliberately split into two phases:

| Phase | Scope | On failure |
|---|---|---|
| **1 — the write** | `fn_process_fund_utilization` / `fn_appropriate_income_to_fund` / `fn_confirm_fund_appropriation` / `fn_cancel_fund_appropriation` / `fn_set_fund_bank_mapping` only | Red toast reading **`Not saved: <reason>`**; every other output is `no_update` so the form keeps what was typed |
| **2 — the refresh** | reload loaders + rebuild the balances/log/mapping tables | **The committed outcome line is kept**, wrapped in a warning that reads *"The entry was saved, but this card could not refresh: … Do not submit again."* (`_committed_with_refresh_failure`). Card outputs stay `no_update`; the form is **still cleared**, because the journal exists |

> **This split is a correctness requirement, not cosmetics.** The two phases used to share one `try`, so any *rendering* bug in the card reported a *committed* journal as `Error: ...` — and an admin who reads that and clicks again posts the same appropriation twice. Nothing in the database can catch it: the income account simply had enough balance to cover both. If you add a write to this module, keep the SQL call alone in the first `try` and every loader/builder call in the second.

The same file also owns the shared card builders (`build_balances_table`, `build_fund_options`, `build_income_source_options`, `build_appropriation_log_table`, `build_fund_bank_mapping_rows`, `build_log_table`) — the card renderer imports these rather than hand-rolling a second copy (Rule 11 in [§18](#18-critical-dash-rules)).

> **Log tables format `created_at` through `_log_date()`, never `value[:10]`.** `fund_appropriations.created_at` and the utilization log's are `TIMESTAMP` columns, so psycopg2 hands back a `datetime.datetime`, which is not subscriptable. The renderer and the callbacks share one helper so the first render and the post-submit render cannot disagree about the format.

### Table Roles

| Table | Type | Who creates | Status flow | Posts to transactions |
|---|---|---|---|---|
| `receivables` | Auto-calculated credits | `fn_auto_generate_receivables` | pending → partial → paid | On admin verify |
| `receipts` | Manual credits | Admin / Security | pending → confirmed / cancelled | On create (admin) or verify (security) |
| `payables` | Auto-calculated debits | `fn_auto_generate_payables` | pending → verified / cancelled | On admin verify |
| `expenses` | Manual debits | Admin | confirmed immediately | On create |
| `transactions` | Immutable ledger | All of above | paid | Source of truth |
| `fund_appropriations` | Manual credits (income → fund) | `fn_appropriate_income_to_fund` | pending → confirmed / cancelled | On confirm (admin), never on insert |
| `owner_loans` | Manual credits (society lends to a flat) | `fn_disburse_owner_loan` | `ledger_posted` boolean; no status column | On create, single `Dr 1410` leg (+ bank leg unless cash) |
| `owner_loan_repayments` | Manual debits (loan collected) | `fn_repay_owner_loan` | immutable — no status | On create, `Dr` bank + `Cr 1410` / `Cr 4116` |
| `apartment_transfers` | Register + transfer-fee accrual | `fn_record_apartment_transfer` | `nodues_requested_on` / `_refused_on` / `_issued_on` | Only the ½% fee, as a `receivables` row on 3270 |
| `service_cutoff_proceedings` | Register of s.22 steps | Admin, via the UP AOA card | in_progress → cut_off / withdrawn / restored | **Never** — the card records dates only |
| `aoa_statutory_filings` | Bye-law 49 filing record | Admin, via the UP AOA card | upsert per `(society_id, fy_start_year)` | Never |
| `compliance_flags` | Rule-breach log | `fn_verify_expense`, `fn_disburse_owner_loan` | none — `UNIQUE (source_table, source_id, rule_code)` de-dupes | Never; the posting continues in `warn` mode |
| `regime_rule_parameters` | Statutory thresholds (data, not code) | `seed.py` / manual migration | effective-dated | Never |

`transactions.role` (`'apartment' / 'vendor' / 'security' / 'other' / 'assets'`) is written on every insert alongside `entity_id`, mirroring the `role` column already on `receivables`/`receipts`/`payables`/`expenses`. It exists because `entity_id` alone is not a safe join key — an apartment id and a vendor id can collide — so any query resolving an entity's display name (`fn_account_ledger_fy`, `fn_cashbook_paired_v3`, `fn_cashbook_month_page`) must join `apartments`/`vendors`/`security_staff` **with `AND t.role = '...'`**, not on `entity_id` alone. `role = 'assets'` covers asset purchase/sale/writeoff legs, where `entity_id` points at `assets.id` — a distinct ID space that should never match an entity-name join.

### Two Financial Engines — Use Only Engine 1

**Engine 1 (canonical):** `fn_verify_receivable()` / `fn_verify_payment()` → INSERT into `transactions`. Called by Python `loaders.verify_receivable()` / `loaders.verify_payment()`.

**Engine 2 (deprecated):** Status-cache approach that writes pass/fail back into status columns on list page load. Do not call.

### Account Types

| `drcr_account` | Used For | Validation |
|---|---|---|
| `Cr` | Income accounts — Receipts | Cannot use for Expenses |
| `Dr` | Expense accounts — Expenses | Cannot use for Receipts |
| `NULL` / `''` | Asset / Balance-sheet accounts | Allowed for both |

### fn_save_receipt / fn_save_expense — Correct Argument Order

```python
# CORRECT call order (p_society_id, p_acc_id, p_particulars, p_amount, entity_id, role, mode, date, user_id, cheque_no, trx_id, source_reference)
db._execute(
    "SELECT * FROM fn_save_receipt(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
    (sid, acc_id, particulars, amt, entity_id, role, mode, date, user_id, cheque_no, trx_id, source_reference)
)
# NOTE: entity_id and role come AFTER amount, not before acc_id
```

### Receivables Auto-Generation

`fn_auto_generate_receivables(society_id)` is called inside `fn_apartments_list()` on every list load. It:
1. Reads `calc_start_date` from `societies`
2. Loops all active apartments
3. Finds charge rule from `apt_charges_fines_basis` (per-apartment or society-wide)
4. Inserts one `receivables` row per month from `calc_start_date` to now (ON CONFLICT DO NOTHING)

**Bug fixed:** When no charge rule exists, the fallback previously set `acc_id = NULL` and `interest_acc_id = NULL`, causing `fn_verify_receivable` to refuse with "No income account set". Fix: fallback now looks up accounts by name:

```sql
SELECT id INTO v_fallback_maint_acc FROM accounts
WHERE society_id = p_society_id AND name ILIKE '%Society Maintenance%' AND drcr_account='Cr' LIMIT 1;
```

One-time patch to fix existing NULL rows:
```sql
UPDATE receivables r
SET acc_id = (SELECT id FROM accounts WHERE society_id=r.society_id AND name ILIKE '%Society Maintenance%' AND drcr_account='Cr' LIMIT 1),
    interest_acc_id = COALESCE(r.interest_acc_id, (SELECT id FROM accounts WHERE society_id=r.society_id AND name ILIKE '%Interest Income%' AND drcr_account='Cr' LIMIT 1))
WHERE r.acc_id IS NULL AND r.role='apartment' AND r.status IN ('pending','partial');
```

### Interest Calculation & Subtleties

EstateHub calculates simple interest on overdue maintenance receivables dynamically. Key subtleties to note regarding financial calculations:

1. **Daily Pro-Rata Formula**: Interest is calculated using a standard banking 30-day month pro-rata basis:
   `Interest = Unpaid Principal × Monthly Rate × (Total Days Elapsed / 30.0)`.
   This ensures that partial months (including the current incomplete month) are fairly calculated down to the exact day.
2. **Compound Interest Prevention**: To comply with standard housing society by-laws, interest is calculated strictly on the *unpaid principal* (the base amount), never on accumulated past interest.
3. **Database Precision**: The `interest_months_applied` column in the `receivables` table is defined as `NUMERIC(10,4)` to handle the exact decimal fraction of months elapsed (e.g., 28 days = `0.9333` months).
4. **FIFO Allocation**: When an apartment pays dues, the `fn_pay_apartment_dues_fifo` function applies the payment to the oldest outstanding receivable first. Within a specific receivable, payments are applied to clear interest first, then the principal base amount.
5. **Component Breakdown**: When rendering the "My Transactions" ledger, the system runs a Common Table Expression (CTE) to fetch a grouped string (e.g. `Society Maint: 1500, Sinking Fund: 200`) representing the different journal entry legs that made up the receivable.

> **Owner-loan interest is a different formula entirely** — simple interest on the outstanding principal over a **365-day** year, not this 30-day pro-rata, and it is only ever an *estimate*. See [Owner Loans & Loanees](#owner-loans--loanees-bye-law-31f). Do not reuse `fn_apply_receivable_interest`'s constants for it, or vice versa.
---

## 10. Pay Dues — Five Paths

All five paths ultimately call `fn_pay_apartment_dues_fifo(apartment_id, amount, mode, confirmed_by, particulars)` which processes payables FIFO (oldest due_date first).

### Path 1 — Admin: KPI → Apartments List → Profile → Pay Dues

```
kpi_apartments_dues (DRILLDOWN_MAP → list_apartments, filter: has_dues=True)
  → list_apartments (fn_apartments_list)
    → profile_apartment (load_profile)
      → [Pay Dues] button (profile_actions.py: action_id="pay_dues", roles=["admin"])
        → form_pay_dues_new (renderers.render_pay_dues_card)
          → handle_form_submit → _save_pay_dues → loaders.pay_apartment_dues_fifo
```

### Path 2 — Security Portal: Manual Receipt → Pending → Admin Verify → FIFO

```
Guard creates receipt (receipts → New): payer role = apartment | vendor | other (visitor),
                                        entity_id = the flat (or vendor) the payment is from / the flat visited
  → _save_receipt_v3: creator / society / role come from the session; a guard may use only apartment, vendor, other
    → fn_save_receipt (status='pending', no transaction yet; receipts.provisional_no 'PR-YYMM-nnnnnn' issued at once)
       · guard rules in SQL: payer entity required; a visitor (role 'other') needs the visitor's name in source_reference
         and a flat that exists in this society
       · cash ceiling (s.186 / s.269ST) is kept per payer — per name for a visitor

Admin or accountant: list_receipts → profile_receipt_entry
  → [Verify & Post] button (profile_actions.py: action_id="verify_receipt", roles=["admin"])
    → loaders.verify_receipt → fn_verify_receipt  (verifier rule: fn_receipt_verifier_error)
      → INSERT into transactions + UPDATE receipts SET status='confirmed'
      → BEFORE UPDATE trigger issues SHA256 receipt_number

End of shift: fn_guard_cash_handover_submit(guard, date, declared_cash) compares the declared cash with the cash receipts
the guard raised that day ('submitted' if equal, 'disputed' if not); an admin / accountant accepts it with
fn_guard_cash_handover_accept. v_pending_receipts_aged lists receipts still waiting for verification.
```

> A guard's list shows only the receipts that guard raised (the receipts loader ignores any entity_id held in the browser for the
> owner, vendor and guard portals), and Print Receipt opens only the caller's own receipts for those three portals.

**Who may verify (`receipts.verifier_policy`).** `standard` (the default): an active admin or accountant of the receipt's
society; not the creator unless nobody else could (then a `SELF_VERIFIED_RECEIPT` compliance flag is raised).
`officer`: used when the receipt is raised by an admin or office-bearer for their own flat. It is verified by the treasurer,
secretary or joint secretary, never by its creator; a receipt raised by the treasurer goes to the secretary or joint
secretary. If no such officer is seated, the standard rule applies. See `fn_receipt_verifier_error`.

### Path 3 — Admin: KPI → Receivables List → Profile → Pay Due

```
kpi_receivables_total (DRILLDOWN_MAP → list_receivables)
  → list_receivables (fn_receivables_named)
    → profile_receivable (load_profile "receivable")
      → [Pay Due] button (profile_actions.py: action_id="pay_due_receivable", roles=["admin"])
        → handler reads receivable.entity_id → loads apartment
          → form_pay_dues_new (pre-filled with receivable amount)
            → _save_pay_dues → fn_pay_apartment_dues_fifo
```

### Path 4 — Admin: KPI → Receipts List → New Receipt → Manual Entry

```
kpi_receipts_month (DRILLDOWN_MAP → list_receipts)
  → [New] button → form_receipt_new
    → Admin fills amount, account, particulars, mode, date
      → _save_receipt_v3 (caller_role="admin")
        → fn_save_receipt (status='pending'; nothing is posted until someone else verifies it — Path 2)
```

### Path 5 — Admin: Apartment Profile → Pay Dues (direct)

```
Any path to profile_apartment
  → [Pay Dues] button
    → same as Path 1 from the profile step onwards
```

> An admin or office-bearer paying **their own flat's** dues is not posted directly: `fn_pay_apartment_dues_fifo` raises a
> `pending`, `verifier_policy='officer'` receipt, which the treasurer, secretary or joint secretary confirms.

### Path 6 — Owner: Pay Dues (self-report) → Admin confirms

```
Owner portal → Pay Dues (form_pay_dues_new)
  → _save_pay_dues / _save_pay_due_bg / _save_pay_due_selective  (apartment is the session's linked flat)
    → fn_report_apartment_payment_fifo | fn_self_report_receivable_by_bill_group | fn_report_apartment_payment_selective
       · a non-cash payment needs its UTR / cheque number; a bank reference can back one live receipt in a society
         (uq_receipts_txn_ref); an identical pending cash report is refused
       · the owner's amount is also capped (pending dues + 12 months advance) and by the society's receipt ceiling
Admin / accountant: Verify & Post
  → loaders.verify_receipt → fn_confirm_apartment_self_payment(_selective)  (same verifier rule as Path 2)
  or Reject → fn_reject_apartment_self_payment (a penalty needs a reason and cannot exceed the amount claimed)
```

The Pay Dues screen shows a UPI QR generated from the society's handle when `societies.upi_vpa` is set (an admin or
accountant sets it with `fn_set_society_upi(society_id, user_id, 'name@bank', 'Payee name')`), with the handle printed beside
it; if no handle is saved it falls back to the uploaded `societies.payment_qr` image. The owner pays in their own UPI app and
then reports the payment with its UTR; nothing is posted until an admin confirms. There is no payment gateway.

---

## 11. QR Code & Access Control Architecture

The platform relies heavily on QR codes for access control, asset tracking, and auditing. Unlike simple static text, the QR architecture uses cryptographic signing to prevent forgery and a versioning system to allow for remote revocation of lost or stolen passes.

### Core Cryptography & Generation
- **Payload Format:** `<society_id>-<ROLE_CODE>-<entity_id>` for legacy codes, or
  `<society_id>-<ROLE_CODE>-<entity_id>-<qr_version>-<10-char HMAC>` once the
  society has a signing key (`build_qr_payload()`).
- **Signing:** each society has a random `SIGNING_QR` key held in the vault
  (`app/services/signing_service.py`, wrapped under `SECRET_VAULT_KEY`). No human
  knows it. `_get_signing_secret()` resolves it per call and `_qr_sign()` computes
  HMAC-SHA256 over `society-ROLE-entity-version`, truncated to 10 hex characters.
  This makes forgery by guessing sequential entity IDs infeasible.
- **Fail closed:** a configured-but-unwrappable key raises `QRSigningError`
  instead of silently downgrading the society to unsigned codes.
- **Legacy Unsigned Codes:** a society with no key yet (setup not finished) gets a
  3-part unsigned payload. `ADT`, `ADV` and `MST` are deliberately never signed:
  they are `0-<CODE>-None` platform/reviewer passes with no society or entity row.

### Identity & Versioning (Revocable Passes)
Long-lived passes include a `qr_version` nonce (a random 4-digit number) and are
revocable.
- **Versioned roles:** apartments (`APT`), vendors (`VND`), security staff (`SEC`),
  patrol locations (`PTL`), admins (`ADM`), concerns (`CON`), receipts (`RPT`),
  expenses (`EXP`), assets (`AST`), NOCs (`NOC`), event tickets (`EVT`), polls
  (`POL`), plus employee logins keyed on `users.id` (`ACC`, `SPV`, `STF`).
- **Revocation (`revoke_and_reissue`):** an Admin revokes a lost or stolen pass
  after confirming the step-up password. The replacement nonce is derived from the
  society's key, `qr_version` is bumped for that one entity, and every previously
  printed code for it stops validating. The action is written to `qr_reissue_log`.
  There is no unsigned fallback for revocation.
- **Admin edge-case:** a promoted apartment owner's Admin badge rides on their
  `apartments.qr_version`; a seeded first admin falls back to `users.qr_version`.

### Lookup & Utility Tags
Document tags are now signed and versioned too (the 2026-09 extension): receipts,
expenses, concerns, assets, NOCs, event tickets and polls each carry their own
`qr_version`, so reissuing one document invalidates only its old tag. A scan
performs a read against the source table and returns the current status
(pending/confirmed, disposed, resolved, etc.); it does not by itself post a
ledger entry.

### Actionable Workflows
- **Visitors (`VST`)**: Scans enforce a strict Two-Actor security policy. Only pre-approved passes (`status='approved'`) are admitted instantly on scan. Pending passes resolve to `PENDING_CONFIRMATION` which triggers an app alert, forcing the guard to wait for explicit owner approval before entry is granted.
- **Event Tickets (`EVT`)**: Scans verify ticket validity and **immediately mark the ticket as used** (`UPDATE event_ticket_items SET used = true`) to prevent double-scanning at the venue door.
- **Patrol Locations (`PTL`)**: Scans enforce strict anti-spoofing via GPS geo-fencing (guard must be within 50 meters) and time-speed checks against their last scan (travel speed > 25km/h is rejected). Valid scans mark the assigned patrol task as `COMPLETED`.
- **Security Attendance (`ATD`)**: Security guards clock in/out using a dynamically generated, 60-second expiring epoch QR code (`attendance_entry`). This time-boxes the scan to prevent replay attacks.

### Physical NFC Integration
For long-term physical passes (like vendor ID cards) or fixed patrol checkpoints, the dashboard integrates with the **Web NFC API**. An admin can click the "Write to NFC Tag" button on a QR modal to transmit the exact QR payload string directly into an NDEF-formatted physical NFC tag. Security guards can then tap the NFC tag with their phones instead of relying purely on the camera scanner.

### Camera Scanner (Security Portal)

```
[Entry IN] → getUserMedia({facingMode:'environment'})
    → setInterval(captureAndSend, 800ms)
        → POST /api/scan-qr (server-side QR decode)
            → on success: stop camera → setReact(qr-scan-mode, qr-scan-input)
                → click qr-validate-btn → validate_qr_scanned callback
                    → PASS: INSERT gate_access (time_in=NOW())
                    → FAIL: show denial reason

[Exit OUT] → same camera flow
    → UPDATE gate_access SET time_out=NOW() WHERE entity_id=? AND time_out IS NULL
       ORDER BY time_in DESC LIMIT 1
```

Additional controls: **Flip** (front/back toggle) · **Torch** (flashlight via `applyConstraints`) · **Emergency** (creates society-wide event) · **Call Admin** (shows admin phone from society profile)

---

## 12. Default Profile (No KPI Selected)

When the user logs in and no KPI has been clicked, the drill panel shows the user's own profile card below a visual divider. This is implemented via:

1. **`portal-content-store` as Input** — shell_callbacks writes `{"rendered":True}` on every page load; `route_drilldown` listens with `prevent_initial_call="initial_duplicate"`.
2. **`dashboard_*` handler in `_render_card`** — when `active_card` is `"dashboard_admin"` / `"dashboard_apartment"` etc., calls `_render_default_profile()`.
3. **`_render_default_profile()`** — role-keyed config selects which entity/PK to load:

| Role | Shows | Entity PK source |
|---|---|---|
| `admin` | Society profile (no edit buttons) | `auth.society_id` |
| `apartment` | Flat profile + action buttons | `auth.apartment_id` or `auth.linked_id` |
| `vendor` | Vendor profile + action buttons | `auth.user_id` (matches `fn_vendors_list` id) |
| `security` | Security profile + action buttons | `auth.user_id` |

The divider label reads **"Your Profile"** (non-admin) or **"Society Overview"** (admin).

Breadcrumb back-navigation to index 0 also re-renders the default profile because `navigate_back(store, 0)` sets `active_card` back to the home `dashboard_*` card, which then hits the same handler.

---

## 13. Customize Tab — Layout Editor & KPI Inspector

### Layout Editor

Accessible at **Admin → Customize → Layout Editor**.

- Filter KPI palette by **Portal** and **Tab** using cascading dropdowns
- Drag cards from **Palette** into **Active Zone** (max 12)
- Layout saved to `Dashboard_settings` table per `(society_id, portal, tab)` key: `"dashboard_layout_{portal}_{tab}"`
- Reset to role-level default

### KPI Inspector

Accessible at **Admin → Customize → KPI Inspector**.

1. Select Portal → Tab → KPI (duplicate-safe `_KPI_PORTAL_ENTRIES` list-of-tuples)
2. View raw SQL, metadata: format, group, color, icon, param count, portal, tab
3. **Test SQL Query** — runs live with your `society_id`, returns raw + formatted + ms
4. **Export SQL** — downloads `.sql` block with KPI metadata header
5. **Entity Reference** panel — shows list columns, profile fields, profile actions

---

## 14. File & Image Management

### Upload Flow

```
dcc.Upload → handle_image_upload() callback
    → image_utils.compress_to_webp()   (Pillow: resize max 1920px, WebP quality=85, ≤25KB)
    → safe_filename = f"{field}_{timestamp}.webp"   # built AFTER compression
    → Save to /app/assets/{society_id}/{entity}/{pk}/{filename}
    → Copied to Cloudflare R2 after the request (when R2_* are set)
    → Returns filename only (not full path) into hidden form field
    → On form save: _move_temp_images() moves from /assets/default/{entity}/
      to final path once PK is known
```

### Camera Capture Flow

```
Camera [Snap] → canvas.toDataURL('image/jpeg') → data:image/jpeg;base64,...
    → injected into hidden Dash Input via native setter + dispatchEvent
    → handle_form_submit detects data: prefix → compress_to_webp → save to disk
    → filename stored in form_data (replaces base64)
```

### Asset Directory Structure

```
app/assets/
├── {society_id}/                     ← society logo, login background, secretary sign
│   ├── apartment/{apt_id}/           ← owner photo, ID proof
│   ├── vendor/{vendor_id}/           ← logo, photo, license
│   ├── security/{sec_id}/            ← photo, ID proof
│   ├── concern/{concern_id}/         ← complaint photos
│   └── event/{event_id}/             ← event banners
└── default/                          ← temp staging before PK is assigned
    ├── apartment/ · vendor/ · society/ · security/ · concern/ · event/
```

### Durable storage (Cloudflare R2)

Render's disk is wiped on every deploy and restart, so `app/services/object_store.py` mirrors the sub-folders of `app/assets/` to R2. The app still reads and writes local files.

| When | What happens |
|---|---|
| Container start | `python -m app.services.object_store restore` copies the bucket to disk; the server does not start if this fails |
| After each `POST` request | New or changed files are uploaded; a failed upload is logged and retried after the next `POST` |
| Asset requested but not on disk | It is fetched from R2, after the same access check |
| Existing files, one time | `python -m app.services.object_store push` |

It is off unless all four of `R2_ENDPOINT_URL`, `R2_BUCKET`, `R2_ACCESS_KEY_ID` and `R2_SECRET_ACCESS_KEY` are set. Deletions are not mirrored: a file deleted locally stays in the bucket and returns at the next restore. The bucket stays private; files are served through `/assets/...`, where only a society's logo and login background are readable before sign-in.

Always construct full asset URLs at render time using `renderers.get_image_url(filename, society_id, entity, pk)`. Only filenames are stored in the DB.

---

## 15. Tech Stack Reference

Versions are the pins in `requirements.txt`.

| Layer | Technology | Notes |
|---|---|---|
| Frontend | Dash 2.14.2 with its bundled React 18 | SPA at `/dashboard/`, no page reloads; `app/dash_patch.py` patches a Dash 2.14.2 `State` + pattern-matching `ALL` bug |
| UI | dash-bootstrap-components 1.7.1, plotly 7.1.0 | Cards, modals, badges; Plotly is used by Dash itself |
| Map | Leaflet 1.9.4 (CDN) | Patrol-location map and geofencing UI |
| Backend | Flask 2.2.5 / Werkzeug 2.2.3 | Flask app hosts the Dash app (`dash_app.server`) plus the blueprints in `app/routes/` |
| Server | gunicorn 26 (Procfile: 2 workers, 8 threads, 120 s timeout) | `wsgi:server` is the production entry point; `run.py` is for development |
| Auth | Werkzeug password/PIN/pattern hashes, Flask-Login session, PyJWT 2.15 | Access and refresh tokens; server session is the source of truth |
| Database | PostgreSQL 16 + `pgcrypto` | Aiven for PostgreSQL 16 (managed, TLS required); schema is PostgreSQL-specific |
| DB driver | psycopg2-binary 2.9.13 with `ThreadedConnectionPool` | `db._execute()` accepts both `:name` dict params and positional `%s`; no SQLAlchemy ORM is in use (the SQLAlchemy imports were removed) |
| Models | Python dataclasses (`app/models/`) | `User`, `Poll` and helpers — not ORM entities |
| Money | `database/money.py` | `Decimal` to the paisa; `D` / `money` / `rupee`; float is forbidden on money paths (see `docs/FLOAT_AUDIT.md`) |
| Images | Pillow 13 | Upload → WebP compression, per-society asset folders |
| Excel | openpyxl 3.1 + pandas 3 | Statement/ledger/cashbook/GST/TDS/asset exports |
| QR | `qrcode[pil]` 8.2, HMAC-SHA256, `cryptography` Fernet | Signed payloads + vault-wrapped keys |
| Camera | jsQR (clientside) + OpenCV `QRCodeDetector` (`/api/scan-qr`) | Server decode is login-gated and size-capped |
| Push / realtime | pywebpush + VAPID, APScheduler, Redis pub/sub, SSE | FCM is a code path but `firebase_admin` is not pinned |
| Documents | Markdown 3.11 | `/print_doc` renders `docs/ADMIN_QUICKSTART.md` and `database/AGREEMENT.md` |
| Testing | pytest 9.1.1, `sqlparse`, `Markdown` | 1,214 tests; `postgres_integration` marker for live DB |
| Pinned but unused | Flask-Migrate, Flask-WTF, Flask-Session, passlib, bcrypt | Kept in `requirements.txt`; no import in `app/`, `database/`, `scripts/` or `test/` |

---

## 16. PostgreSQL Function Index

`database/estatehub.sql` defines **320 `fn_*` functions** and 94 triggers. This
section indexes the ones a reader is most likely to need; it is not exhaustive —
search the SQL file for the full list. Every function name below was checked
against `CREATE OR REPLACE FUNCTION` in that file.

| Function | Purpose |
|---|---|
| `fn_auto_generate_receivables(society_id)` | Creates monthly receivable rows per apartment |
| `fn_apply_receivable_interest(society_id)` | Accrues interest on overdue receivables |
| `fn_auto_generate_payables(society_id)` | Creates salary payment rows per security shift |
| `fn_pay_apartment_dues_fifo(apt_id, amount, mode, confirmed_by, particulars)` | FIFO payment → marks receivables paid → creates receipt + transaction |
| `fn_verify_receivable(receivable_id, confirmed_by, mode)` | Posts pending receivable to transactions |
| `fn_verify_payment(payment_id, confirmed_by, mode)` | Posts pending salary payment to transactions |
| `fn_save_receipt(society_id, acc_id, particulars, amount, entity_id, role, mode, date, created_by, cheque_no, trx_id, source_reference)` | Self-determining: admin→confirmed+transactions, others→pending. Issues SHA256 receipt_number on confirmation. |
| `fn_verify_receipt(receipt_id, confirmed_by, mode)` | Promotes pending→confirmed, posts double-entry transactions, issues SHA256 receipt_number |
| `fn_save_expense(society_id, acc_id, particulars, amount, entity_id, role, mode, date, created_by, cheque_no, trx_id, source_reference)` | Self-determining: admin→confirmed+transactions, others→pending. |
| `fn_verify_expense(expense_id, confirmed_by, mode)` | Promotes pending→confirmed, posts double-entry transactions, issues SHA256 receipt_number |
| `fn_sell_vendor_pass(user_id, pass_type, acc_id, mode, created_by, issued_date, particulars)` | Creates vendor pass + receipt (pending/confirmed by role) + transaction |
| `fn_buy_asset(society_id, name, type, value, acc_id, date, mode, user_id, particulars)` | Purchases asset + expense + transaction |
| `fn_dispose_asset(asset_id, sale_value, mode, user_id, date, particulars)` | Disposes asset + receipt + transaction |
| `fn_check_noc_eligibility(apartment_id)` | Returns `{eligible, reason, outstanding}` |
| `fn_evaluate_gate_pass(role, entity_id)` | Returns `{passed, reason, amount_due}` |
| `fn_apartments_list(society_id, search, has_dues)` | Apartment list with dues summary |
| `fn_vendors_list(society_id, search)` | Vendor list with pass status |
| `fn_security_list(society_id, search)` | Security list with salary/duty status |
| `fn_receivables_named(society_id, search, status, entity_id, entity_role)` | Receivables with account names |
| `fn_receipts_list(society_id, search, entity_id, entity_role)` | Receipts with entity names |
| `fn_cashbook_paired_v3(society_id, entity_id, entity_role, search, start, end)` | Paired Cr/Dr cashbook, mode-excludes `'journal'` entries; entity name/role filter keyed off `transactions.role` |
| `fn_cashbook_month_page(society_id, month, entity_id, entity_role)` | Single-month Cashbook page (12 monthly sheets, Apr–Mar); same `transactions.role`-keyed entity join as `fn_cashbook_paired_v3` |
| `fn_account_ledger_fy(account_id, society_id, financial_year)` | Per-account ledger folio for the Ledger Index card drilldown; resolves entity name via `transactions.role`-keyed join |
| `fn_accounts_list / fn_account_profile` | Chart of accounts |
| `fn_societies_list / fn_society_profile` | Master portal society data |
| `fn_gate_logs_named(society_id, search, date)` | Gate access with entity names |
| `fn_resolve_bank_leg(society_id, mode, credit_acc_id DEFAULT NULL)` | Resolves the bank account for an incoming payment. 2-arg form → `societies.primary_bank_account_id` (all pre-existing call sites unchanged). 3-arg form → `fund_bank_account_map` first, so a fund's contributions reach the account the admin mapped it to. NULL for `cash`/`journal` |
| `fn_set_fund_bank_mapping(society_id, fund_acc_id, bank_acc_id, user_id)` | Admin-only, society-scoped upsert of `fund_bank_account_map`. `p_bank_acc_id = NULL` clears. Validates the fund is Cr-natured and the bank is Dr-natured |
| `fn_appropriate_income_to_fund(society_id, income_acc_id, fund_acc_id, particulars, amount, created_by, approval_ref, approval_date)` | Dr income / Cr fund book entry. The only route for moving a locked fund's earned interest into a spendable fund. Balance-checked over the income account's **whole subtree**; admin → `confirmed` + journal, non-admin → `pending` |
| `fn_confirm_fund_appropriation(appropriation_id, confirmed_by)` | Admin-only, society-scoped. Re-checks the accrued balance *and* both accounts' Dr/Cr nature, then posts the journal and flips `pending → confirmed`. Refuses to run twice |
| `fn_cancel_fund_appropriation(appropriation_id, cancelled_by)` | Withdraws a still-`pending` request. Only ever legal on `pending` — a posted journal can never be orphaned by a status flip |
| `fn_apply_apartment_dues_fifo_core` / `fn_apply_apartment_dues_selective_core` | The two "Pay Dues" engines. Both resolve a bank account **per settled row** and emit one Dr leg per distinct account, so a mixed Sinking+Repair+Maintenance payment reaches each fund's mapped account |
| `fn_funds_account_fy(society_id, fy)` | 5th Financial Statement — Funds Account schedule (Opening B/F, Additions, Deductions, Closing C/F) per statutory fund |

**UP AOA layer** (all seeded from `regime_rule_parameters`; see [§9](#up-aoa-regime-parameters--regime_rule_parameters))

| Function | Purpose |
|---|---|
| `fn_regime_param_num(society_id, key, on DEFAULT CURRENT_DATE)` / `fn_regime_param_text(...)` | Effective-dated statutory-threshold lookup for the society's `society_legal_regime`. NULL = rule not applicable, never a default |
| `fn_statutory_calendar(society_id, asof, years DEFAULT 3)` | Bye-law 49 filing calendar: 3 FYs × 3 steps (publish / copy to authority / owner summary) with `done · overdue · due_soon · upcoming` (`due_soon` = within 30 days) |
| `fn_aoa_owner_list(society_id)` | Annexure — one row per active flat with undivided-interest % and `outstanding_dues`. **Excludes owner loans** |
| `fn_aoa_loanee_list(society_id)` | Annexure — flats with `principal > repaid_amount`: principal, rate, repaid, outstanding, resolution ref. No status, no totals, and does not filter on `ledger_posted` |
| `fn_backfill_undivided_interest(society_id, overwrite DEFAULT FALSE)` | Fills NULL `apartments.undivided_interest_pct` from area share (6 dp), pushing the sub-0.001 residual onto the largest flat. The Declaration is authoritative — this is a convenience |
| `fn_undivided_interest_summary(society_id)` | `{apartments_total, apartments_missing, total_declared_pct, balanced}` (balanced = no NULL and \|total − 100\| ≤ 0.001) |
| `fn_undivided_interest_report(society_id)` | Per-flat drift from the area share: `missing · matches_area · differs_from_area` |
| `fn_undivided_interest_bill_preview(society_id, monthly_budget)` | Splits a budget by undivided-interest %; tested, not wired to a card |
| `fn_bye_law7_eligibility(society_id, election_date, basis DEFAULT NULL)` | Flats barred from voting/standing. **Zero rows when the rule is unset** — not "everyone is eligible". Uses the balance outstanding at call time |
| `fn_bye_law7_cutoff_date(society_id, election_date, basis DEFAULT NULL)` | FY basis → Apr 1 of the FY − 1 day; calendar basis → Jan 1 of the election year − 1 day |
| `fn_service_cutoff_check(proceeding_id, asof)` | s.22 preconditions: `can_cut_off`, `earliest_cutoff_date`, `blockers[]`. Reports only — it does not cut anything |
| `fn_nodues_certificate_status(transfer_id, asof)` | `not_found · issued · not_requested · refused · deemed_granted · pending`; `deemed_on = requested_on + 15` |
| `fn_petty_cash_check(society_id, asof)` | `{cash_in_hand, limit_amount, breach}` against the ₹20,000 ceiling |
| `fn_cash_limit_mode(society_id)` / `fn_check_cash_payment_limit(society_id, amount, mode)` | `warn`/`block` resolution; the check returns a message only for `mode='cash'` over threshold |
| `fn_record_apartment_transfer(society_id, apartment_id, transfer_date, transfer_value, transferor, transferee, created_by)` | Bye-law 39: ½% fee as a `receivables` row on 3270 + its accrual leg, plus the transfer register. **Does not change `apartments.owner_name`** |
| `fn_ensure_major_repair_fund(society_id)` | Idempotently creates 3270 and its `MAJOR_REPAIR_FUND` statutory mapping |
| `fn_ensure_owner_loan_accounts(society_id)` | Idempotently creates 1410 (Dr) / 4116 (Cr, `mutuality_nature='mutual'`) and maps 1410 → `LOANS_GIVEN`. Silently no-ops if parents 1400 / 4110 are missing |
| `fn_disburse_owner_loan(society_id, apartment_id, loan_date, principal, rate_pct, mode, purpose, resolution_ref, created_by)` | `Dr 1410 / Cr cash-or-bank`, `ledger_posted = TRUE`. Resolution reference mandatory (engine policy, not statute); refuses `mode='journal'`, negative principal/rate, an unknown or inactive flat, and over-limit cash when `cash_limit_mode='block'` |
| `fn_repay_owner_loan(loan_id, repay_date, principal, interest, mode, created_by)` | `Dr bank (principal + interest) / Cr 1410 / Cr 4116` under a `FOR UPDATE` row lock. Refuses over-repayment and register-only loans. **Interest is not validated against anything** — it posts straight to income |
| `fn_owner_loan_interest_estimate(loan_id, asof DEFAULT CURRENT_DATE)` | Scalar simple-interest estimate on the outstanding principal (365-day year). A Board aid, never an accrual |

---

## 17. Codebase Map

```
Esatehub/
├── app/
│   ├── __init__.py              Flask factory: config, error handlers, blueprints,
│   │                            /assets, /print_doc, /print_wizard, vault fail-fast, scheduler
│   ├── config.py                Config classes; DATABASE_URL → PG* → SQLite fallback
│   ├── dash_patch.py            Dash 2.14.2 State+ALL pattern-matching fix
│   ├── crossfile_validation.py  Cross-file consistency checks used by scripts/tests
│   ├── auth/jwt_handler.py      JWT creation, verify, bearer auth, role_required
│   ├── models/                  User, Poll (dataclasses)
│   ├── utils/                   fiscal year, field_config, auto_particulars, ux_toasts
│   ├── assets/                  Serving folder for per-society uploads (`<society_id>/…`)
│   ├── static/                  Logo/background, JS (push, mobile, error monitor, QR scanner,
│   │                            service worker), templates (base/index/login/test_push)
│   ├── templates/               Flask/Jinja pages
│   ├── routes/                  10 modules + __init__ → blueprints: auth, api, web, scan, push,
│   │                            sse, presumed_visitor, verify, esign, evidence
│   ├── services/                53 modules + __init__ (below)
│   ├── security/                15 modules (below)
│   └── dash_apps/
│       ├── __init__.py          Dash factory: assets, external scripts/styles, callbacks
│       ├── app_shell.py         ROLE_CONFIG (10 portals), header, sidebar, stores, modals
│       ├── layout.py            Shared layout components
│       ├── print_render.py      Component → HTML for print views
│       ├── callbacks/           54 registered modules + print_letterhead.py (helper)
│       ├── drilldown/           loaders, renderers, registry, curated, drillin, state,
│       │                        profile_actions, schema_introspect, image_utils, __init__
│       └── pages/               22 modules: portal_pages, card_catalogue, login_system,
│                                setup_wizard, onboarding_page, wizard_registry,
│                                governance_settings, governance_guide, committee_page,
│                                adviser_page, adviser_portal, auditor_page, privacy_page,
│                                poll_page, team_page, tax_rates_page, gst_accounts_page,
│                                master_rules_page, customize_layout, adoption_panel,
│                                up_compliance_card, attendance_panel
│
├── database/
│   ├── estatehub.sql            THE schema: 161 tables, 9 views, 320 fn_* (367 functions), 94 triggers
│   ├── migrate.py               Fresh install onto an empty DB (+ --seed)
│   ├── reset_database.py        Destructive: drop schema, reinstall, optional seed
│   ├── seed.py                  Idempotent demo society (Sunrise Residency)
│   ├── legal_reference.py       Acts/Rules/Bye-laws catalogue + regime profiles
│   ├── db_config.py             CLI target resolution (PG* first, DATABASE_URL fallback)
│   ├── db_manager.py            psycopg2 pool, named→pyformat params, retry, health
│   ├── app_role.py              Creates the restricted `estatehub_app` DB login
│   ├── money.py                 Decimal money policy
│   ├── exports: asset_export, cashbook_export, financial_statements_export,
│   │            gst_export, income_tax_export, ledger_export, qr_reissue_export,
│   │            rcm_export, tds_export
│   ├── tds_compliance.py        Python wrappers over TDS SQL functions
│   ├── default_accounts_estateacc.py, enroll_and_calc.py, make_sbi_statement.py
│   └── reference documents: AGREEMENT.md, VISION.md, xlsx templates, statutory PDF
│
├── schemes/                     TOML scheme packs (UP_AOA_2010, GENERIC) + loader +
│                                fund_register.py; `scripts/build_scheme_sql.py` renders
│                                the reviewable SQL block from the TOML
├── scripts/                     anchor_ledgers, audit_drilldown, build_scheme_sql,
│                                check_callback_guards, check_save_handlers,
│                                inventory_endpoints, manage_apartment_users,
│                                patrol_cron, release_check, rotate_vault_key,
│                                run_job, simulate_workflows
├── test/                        122 test files, fake_db.py, conftest.py, fixtures,
│                                live_db_gate.py
├── cloudflare/cron-worker/      Cron Trigger that starts the hourly job tick
├── docs/                        ADMIN_QUICKSTART, admin onboarding + re-audit,
│                                CLOUDFLARE_R2_SETUP, audit and work plans, PROGRESS,
│                                FLOAT_AUDIT, PHASE0_*, PHASE5_ASSURANCE, SCHEDULER,
│                                UP_AOA_FUNDS, authz_manifest.json, endpoint_inventory.*
├── .github/workflows/tests.yml  Three CI jobs: hermetic, postgres, security-scans
├── .kilo/                       Agent notes and implementation plans (not runtime)
├── run.py                       Development server (debug, no reloader)
├── wsgi.py                      Production WSGI entry point (`server`)
├── Procfile                     gunicorn command
├── requirements.txt             Pinned dependencies
├── db_query.py, seed_legal_instrument_sources.py   Operator utilities
└── legal reference PDFs/DOCX, sample workbooks (`EstateAcc.xlsx`, `conversation.xlsx`, `verified.xlsx`,
    `tds_rates_template.xlsx`), brochure PDF, `study 10 chatGPT code.txt`; `demo_data/` (RRA, Sunrise)
    (`ER.md` and the Gold-Standard Plan v2–v5 files were removed on 13 Nov 2026)
```

### `app/services/` (53 modules + package `__init__`)

| Area | Modules |
|---|---|
| Auth, people, access | `auth_service`, `society_service`, `team_service`, `committee_service`, `employee_attendance`, `adviser_decisions`, `adviser_export`, `plan_limits` |
| Money and funds | `expense_approval`, `fund_withdrawal_approval`, `fy_lock_service`, `pending_receivables`, `receivable_dispute_service`, `ratification_service` |
| Tax and compliance | `gst_classification`, `itc_reversal_service`, `tax_rate_service`, `instrument_verification`, `amendment_prompt`, `statutory_rules`, `regime_rules_admin`, `rule_params`, `up_aoa_actions`, `up_aoa_compliance_service` (live: registers via `up_aoa_actions.load_card_data`), `up_aoa_fund_catalog`, `compliance_certificate` |
| Onboarding and e-sign | `onboarding_service`, `onboarding_jobs`, `xlsx_templates`, `document_signing`, `esign_adapter`, `signing_service`, `secret_vault`, `paper_evidence`, `evidence_service`, `undivided_declaration` |
| Privacy and audit | `dpdp_service`, `retention_engine`, `auditor_checks`, `audit_runs`, `assurance` |
| Operations | `qr_service`, `alert_service`, `event_service`, `maintenance_service`, `workflow`, `workflow_service`, `kpi_rule_links_service` |
| Infrastructure | `scheduler`, `job_runner`, `mailer`, `push_service`, `redis_broker` (+ package `__init__.py`) |

### `app/security/` (15 modules)

`roles`, `guards`, `audit_context`, `policy`, `authorization`, `service_guard`,
`setup_guard`, `plan_guard`, `adviser_access`, `password_policy`, `secret_policy`,
`pii_masking`, `stamp_scope`, `ledger_anchor`, `vault_rotation`.

### Callback registration order (`app/dash_apps/callbacks/__init__.py`)

`__init__.py` imports each module in a fixed list and calls **every** function
whose name starts with `register_`. Each import is wrapped in `try/except`, so one
broken module logs a warning and the rest still boot. A startup check warns when
a `*_callbacks.py` file defines `register_*` but is missing from the list. The
current list (54 entries; `print_letterhead.py` is a helper, not a module):

```python
"shell_callbacks"              # 1. routing MUST be first
"login_callbacks"              # 2. auth before data callbacks
"drilldown_callbacks"          # 3. KPI → list → profile → form
"patrol_map_callbacks"         #    Leaflet map (module-level clientside callback)
"card_catalogue_callbacks"     # 4. KPI refresh
"onboarding_wizard_callbacks"  # 4b. Setup Wizard nav/save/review
"customize_callbacks"          # 5. layout editor
"qr_callbacks"                 # 6. QR modal, camera, gate scan, NFC
"security_callbacks"           # 6b. gate alerts
"camera_callbacks"             # 7. image capture
"customize_kpi_callbacks"      # 8. KPI inspector
"list_inspector_callbacks"     # 8b. list columns
"form_inspector_callbacks"     #    form fields
#  "setup_wizard_callbacks"     # 9. intentionally disabled: merged into the Onboarding Hub
"debug_callbacks"              # 10. KPI audit + SQL tester
"onboarding_callbacks"         # 10b2. Onboarding Hub (seat, annexes, sign)
"adviser_portal_callbacks"     # 10b4. adviser masked ledger export
"privacy_callbacks"            # 10b3. DPDP notice + rights register
"ratification_callbacks"       # 10d. to-ratify + rule-application registers
"dispute_callbacks"            # 10e. disputed bills
"itc_callbacks"                # 10f. ITC reversal register
"signature_callbacks"          # 10c. sign/decline panel
"admin_callbacks"              # 11. documented no-op slot
"form_autofill_callbacks"      # 12. particulars suggestions
"document_actions_callbacks"      # 13. Print / Save PDF / Email for every document card (one factory)
"fund_management_callbacks"       # 13f. funds + routing
"up_compliance_callbacks"         # 13g. UP AOA card
"master_rules_callbacks"          # 13h. AOA rule editor
"master_tests_callbacks"          # 13i. master test runner
"team_callbacks"                  # 13j2. team logins
"governance_callbacks"            # 13j. governance settings
"committee_callbacks"             # 13j2. managing committee
"tax_rate_callbacks"              # 13j3. TDS & GST rates
"adviser_callbacks"               # 13j4. adviser decisions
"gst_class_callbacks"             # 13j5. GST account classes
"auditor_callbacks"               # 13k. auditor portal
"bulk_enroll_callbacks"        # 14. XLSX enrolment
"paper_sign_callbacks"         # 14-ps. paper signing of the bye-laws adoption
"bank_reconcile_callbacks"     # 14a2. bank reconciliation
"assign_to_callbacks"          # 14b. assign concern
"concern_bid_callbacks"        # 14c. vendor bid
"invite_to_callbacks"          # 14d. invite vendors; security assigned directly
"drillin_callbacks"            # 14e. entity picker + bill-group pay
"channel_callbacks"            # 15. channels
"poll_callbacks"               # 16. polls
"account_callbacks"            # 17. account settings
"mode_conditional_callbacks"   # 18. mode-dependent fields
"qty_stepper_callbacks"        # 19. quantity stepper
"qr_reissue_callbacks"         # 21. QR revoke/reissue
```

Every uncommented entry exists on disk. `setup_wizard_callbacks` is commented out
and its file is no longer in the tree (its functionality moved into
`onboarding_wizard_callbacks` and the Onboarding Hub). `paper_sign_callbacks` is
registered at step 14-ps, between `bulk_enroll_callbacks` and `bank_reconcile_callbacks`,
and `print_letterhead.py` sits in the folder without being in the registration list.

---

## 18. Critical Dash Rules

```
Rule 1: allow_duplicate=True + prevent_initial_call=False      → CRASH at startup
Rule 2: allow_duplicate=True + prevent_initial_call=True       → OK (user triggers only)
Rule 3: allow_duplicate=True + prevent_initial_call="initial_duplicate" → OK (fires on load + user)

Rule 4: ENTITY_META must be lazily initialised — never build at module import time.
        Use get_entity_meta() which builds and caches on first callback invocation.

Rule 5: db._execute() accepts BOTH styles: a dict → :name / %(name)s, or a
        tuple/list → positional %s. Never build SQL by string interpolation;
        pass parameters. (The old blanket "always %s" rule was wrong — both are
        in use and both are supported by _to_pyformat().)

Rule 6: fn_save_receipt arg order: (society_id, acc_id, particulars, amount, entity_id, role, ...)
        NOT (society_id, entity_id, role, acc_id, particulars, amount, ...).
        Wrong order = silent data corruption (no Python error, wrong columns written).

Rule 7: Always build safe_filename AFTER WebP compression, not before.
        Always force .webp extension regardless of upload source format.

Rule 8: _save_entity must stamp the actor from the SERVER SESSION
        (app/security/audit_context.py), never from auth-store. Forms never
        collect user_id, and client-supplied role/society/user values are not
        trusted for identity-bearing writes.

Rule 9: portal-content-store is the page-load trigger for the drilldown router.
        Do not remove it. Do not replace with prevent_initial_call=False on the main router
        (that causes conflicts with allow_duplicate outputs).

Rule 10: Any component id a callback names in Input/State/Output MUST be emitted by the
         renderer on every path that callback can fire from — including the error path.
         A card that returns early on `if error:` drops the whole body, and every id
         inside it; a callback still referencing those ids then fails at invocation.

Rule 11: One builder per surface, imported by both the renderer and the callback.
         Hand-rolling a "close enough" table or dropdown in renderers.py means the card's
         FIRST render and its post-submit/Reload render are two different components —
         and the two quietly drift. Render into a container div (id=...-table) whose
         children the callback then replaces, rather than putting the id on the built
         component itself.

Rule 12: dbc.Label/Button take ONE positional arg (children). dbc.Label("x", html.Small(...))
         raises at import/build time, not at render time — wrap multiple children in a list.
```

---

## 19. Open Items

* **O1 — Retention is not enforced.** `app/services/retention_engine.sweep_all_societies` returns placeholder results without reading or deleting any data, although `retention_rules` exist and §6/§25 describe a sweep.
* **O2 — Test isolation.** Live tests commit societies and other rows to the seeded database, so a second run against the same database can fail (for example payables lists show 18 rows instead of 3). Use a fresh database for each live run.
* **O3 — Credential rotation (operations).** `ca.pem`, `service.cert`, `service.key` and `setup_aiven_db.sh` were once tracked in git, so the database CA certificate and the server's private key sit in the repository history. They were removed from the index and are now ignored, but the credentials themselves must be rotated on the database host. That is an ops action, not a repository change, and it is not recorded as done.
* **O4 — Gate alert KPIs can lag by up to a minute.** KPI values are cached for 60 seconds inside each Gunicorn worker (`_KPI_CACHE` in `card_catalogue_callbacks.py`), and raising or answering a gate alert (`alert_service.py`) does not clear that cache. The pending-alert cards can therefore be up to 60 seconds behind the gate; the header **Refresh KPI** button reads the database again. The worker count comes from `WEB_CONCURRENCY` (default 1 in `render.yaml` and `docker-entrypoint.sh`; the `Procfile` sets 2). With more than one worker, clearing the cache on write would clear only the worker that handled the write.

---

## 20. 🚩 Open Design Subtleties & Flagged Caveats

Behaviors the code deliberately implements a specific (non-obvious) way, or
explicitly defers — not bugs, but easy to break by accident if a future
change doesn't know the reasoning below. Distinct from [§18](#18-critical-dash-rules), which is
Dash-framework footguns.

### Concurrency / "First Writer Wins" Patterns

- **The DB driver layer exposes no `cur.rowcount`.** Every place that needs
  to detect "did my write actually win a race" (visitor admission in
  `qr_service.validate_visitor_qr`, alert state transitions in
  `alert_service.py`) uses a conditional `UPDATE ... WHERE <still-pending>
  RETURNING id` and checks whether a row came back — not a rowcount check.
  Any new concurrent-write code must follow the same `RETURNING`-based
  pattern; a naive `UPDATE` + assume-success will not be race-safe here.
- **`entity_id` alone collides across `apartments`/`vendors`/`security_staff`.**
  Every
  join against those three tables on `entity_id` must also filter on
  `role`, since the ids are independent per-table sequences, not a shared
  namespace.

### Trust Boundary

- **Client-supplied `profile_action` / `auth_data` fields are never trusted
  directly for identity-bearing actions.** `toggle_qr_modal` re-derives
  `role`/`society_id`/`user_id` from the server session for the caller's
  *own* QR, and separately re-validates admin/master + same-society scope
  before minting a gate pass *for another entity* from `profile_action`
  (`qr_callbacks.py`). The comments there call out that this was previously
  a real vulnerability (QR identity sourced from client-editable
  `auth-store`) — any new profile action that mints a credential or writes
  `confirmed_by`/`user_id` needs the same re-derivation, not a pass-through
  of whatever the client sent.

### UP AOA Layer — Invariants Not to Break

- **The rules are data.** Every threshold is a `regime_rule_parameters` row
  resolved through `fn_regime_param_*`, which honours `effective_from` /
  `effective_to`. Hardcoding a percentage or a day count in either SQL or the
  card puts it out of reach of the override tiers, and the card's own prose
  already drifts from the data (see below).
- **"Rule not applicable" must never render as "compliant."** An unset
  parameter returns `NULL`/zero rows, and callers must say so. That is why
  `fn_bye_law7_eligibility` returns **zero rows** rather than everyone, and why
  the whole card hides itself when `transfer_fee_pct` is absent.
- **The card records, it does not act.** It never files with an authority,
  never disqualifies a member and never cuts a service. `fn_service_cutoff_check`
  only *reports* blockers, and the card refuses to write a `cut_off_on` the
  check does not allow. Keep it that way — the Board and the competent
  authority act, and anything this card decides by itself is a legal opinion
  the software has no business making.
- **Society ownership is re-derived, never accepted from the browser.**
  `up_aoa_actions._owns()` re-checks every id against the session's society
  before touching it. A new handler that skips this is a cross-tenant write.
- **The card's threshold prose is hard-coded and will drift.** It says
  "31 July", "15 August", "₹20,000", "₹2,500" as literal strings while the
  tables read from `regime_rule_parameters`. Change a parameter in SQL and the
  numbers in the tables move but the sentences do not.
- **`societies.cash_limit_mode` has no UI.** `warn` vs `block` is DB-only;
  the card shows the current value in parentheses. Don't assume the card can
  set it.
- **Regime assignment is seed-time only.** `society_legal_regime` is written
  by `seed_society_legal_regime()` (and only for `state = 'Uttar Pradesh'`),
  and that function returns early if a row already exists. The card's advice
  to "set the State in Society Details" does **not** switch the rules on by
  itself — an existing society needs the seed or a manual insert.
- **`cash_limit_default_mode` is engine policy, not statute.** It is seeded
  with `source_reference` saying so. Don't cite it in a filing.
- **Only `mode='cash'` counts as a cash-limit breach** (the ₹2,500 threshold
  pre-dates UPI/NEFT, per its own source note). A ₹50,000 cheque is never
  flagged, by design.
- **Undivided-interest backfill is a convenience, not a legal computation.**
  The SQL says "*The Declaration is authoritative*". `fn_undivided_interest_report`
  deliberately reports `differs_from_area` as a drift, and the card renders it
  in the same amber as a due-soon date rather than "fixing" it.
- **s.22 blockers include live dues, not just elapsed time.** A proceeding
  also raises `'no outstanding dues remain for this apartment'`, so a cut-off
  is unreachable while the flat is actually paid up. That reads like a bug and
  is not.
- **Once `appeal_filed_on` is recorded, the cut-off is unreachable from the
  UI** — the card can set `appeal_outcome='pending'` but nothing sets
  `dismissed`, and `withdrawn`/`restored` are equally unreachable. These need
  a direct SQL update today; add UI before relying on that path.

### Owner Loans — Invariants & Sharp Edges

- **Owner loans are deliberately not receivables.** No `receivables` row is
  created, so `fn_apartment_outstanding` (NOC, deactivation guard) still reports
  ₹0 for a flat with an unpaid loan. The loan reaches the compliance checks
  separately: it blocks *issuing* a No Dues Certificate, counts toward bye-law 7
  once past its `due_date` (null = never overdue), and counts toward s.22 only if
  master switches `owner_loan_counts_s22` on (default off). See the policy table
  under Owner Loans & Loanees.
- **Known, not fixed:** `fn_bye_law7_eligibility` and `fn_service_cutoff_check`
  read receivables with `status = 'pending'` only, so a *partly paid* receivable
  (`status = 'partial'`, which `fn_apartment_outstanding` does include) is
  invisible to both.
- **The resolution reference is mandatory by engine policy, not statute.**
  The SQL comment says so explicitly. It is nonetheless the right rule —
  a loan without a GB/MC resolution has no authority behind it.
- **`ledger_posted` is the whole lifecycle.** There is no status column and
  no pending/confirm stage. Register-only rows (`ledger_posted = FALSE`, i.e.
  inserted before the ledger change) are refused by `fn_repay_owner_loan` and
  must be corrected by editing the register — and they still appear in the
  statutory loanee annexure, which does not filter on the flag.
- **Interest is an estimate, never an accrual.** `fn_owner_loan_interest_estimate`
  is a Board aid. `fn_repay_owner_loan` validates the **principal** against
  the outstanding balance but accepts **any** interest figure, which posts
  straight to income 4116. Nothing cross-checks the two.
- **Any repayment resets the interest clock.** The estimate keys off
  `MAX(repay_date)`, so an interest-only repayment (`principal = 0`) silently
  discards accrued-but-unbooked interest for the elapsed period.
- **Cash disbursals and cash repayments post a single leg.** `fn_resolve_bank_leg`
  returns NULL for `cash`, so only the `Dr 1410` / `Cr 1410`+`Cr 4116` side is
  written and the cash side is left to the cash book. A cash loan therefore
  does **not** balance on its own in `transactions` — that is intended, and a
  test asserts it exactly.
- **There is no correction path.** No edit, no delete, no reversal for either
  table, and no compensating-entry UI. A wrong disbursal or repayment can
  only be fixed by direct SQL.
- **`PAY_MODES` includes `'transfer'`, which is not a legal `transactions.mode`.**
  The CHECK allows `cash · cheque · upi · card · bank · crypto · journal ·
  neft · rtgs · imp`. Picking **Transfer** passes both the Python and the SQL
  guard and then dies on the INSERT with a raw constraint violation instead
  of a clean message. Conversely `card`/`neft`/`rtgs`/`crypto` are legal in
  the DB and unreachable from the UI. Fix the tuple, not the guard.
- **The card's loan table is `LIMIT 20`**, and the repayment dropdown is built
  from it — a society with more than 20 loans **cannot repay an older one
  through the UI at all**.
- **`4116` has no `account_statutory_mappings` row** (only 1410 does), so it
  reports a NULL statutory head in the I&E. And `fn_ensure_owner_loan_accounts`
  silently no-ops when parents 1400 / 4110 are missing — the caller only
  errors for the 1410 case.
- **`owner_loan_repayments.created_at` is always `NOW()`**, so a back-dated
  repayment carries a current creation timestamp. `repay_date` is the value
  date that reaches `transactions.trx_date`.

### Deferred / Not-Yet-Built

- **Cashbook `Cr LF` / `Dr LF` (ledger folio) columns are deliberately
  omitted** from `_CASHBOOK_LIST_COLUMNS` in `schema_introspect.py` —
  waiting on the Ledger Index/pagination feature that would actually
  assign folio numbers.
- **`MST` (master admin) has no QR entry at all, by design** — a
  platform-level onboarding role with no `society_id` or gate/entity
  identity to represent (`qr_service.py`). Don't add one without first
  deciding what a master-level QR would even mean.
- **PDF password protection is not built.** PDFs are now drawn on the server
  (`document_pdf.py`, reportlab), so encryption is a small server-side step
  (pikepdf/qpdf over the bytes from `document_delivery.prepare_pdf`) — but it is
  not done, and the UI does not ask for a password.
- **The UP AOA card records dates, it does not handle documents.** Bye-law 49
  and s.22 notices, GB minutes and auditor certificates are typed in as dates
  and free text; there is no notice generation, no minutes upload and no
  attachment storage anywhere in this feature. A loan's `resolution_ref` is a
  string, not a linked resolution.
- **The UP AOA tables live only in `estatehub.sql`.** `regime_rule_parameters`,
  `apartment_transfers`, `service_cutoff_proceedings`, `compliance_flags`,
  `aoa_statutory_filings`, `owner_loans` and `owner_loan_repayments` come with
  every fresh install; there is no upgrade path.

### Fund Money — Invariants Not to Break

- **Never merge a write and its card refresh into one `try`.** The
  two-phase contract in [Fund Management — Write Contract](#fund-management--write-contract-do-not-collapse-these-two-phases)
  exists because a committed transaction reported as `Error: ...` invites a
  duplicate posting that the database cannot detect. `save_fund_bank_mappings`
  was the last holdout; it now follows the same shape.
- **`fn_resolve_bank_leg` must keep its 3rd argument optional.** It was added
  as `p_credit_acc_id INT DEFAULT NULL` specifically so that every pre-existing
  2-argument call site (`fn_verify_expense`, `fn_verify_payment`,
  `fn_save_expense`, pass sales, asset buy/dispose, `fn_pay_rcm_liability`)
  keeps resolving to `primary_bank_account_id` untouched. Dropping the default,
  or reordering the parameters, silently re-routes every one of them.
- **The two "Pay Dues" cores must be changed together.** Routing lives in
  both `fn_apply_apartment_dues_fifo_core` and
  `fn_apply_apartment_dues_selective_core`. They were briefly out of step —
  one honoured the mapping, the other didn't — and the symptom was a society
  whose bank balances disagreed with its statements depending on which screen
  the payment was entered from. If you touch one, check the other.
- **The bank leg is emitted from an accumulator, not from `p_amount`.** In both
  cores the Dr legs are built from a `jsonb` map of `{bank_acc_id: amount}`
  accumulated per settled row, and their sum is
  `Σ row takes + overpayment = p_amount`. Adding a term to one side without the
  other unbalances the journal. Overpayment deliberately goes to the *primary*
  account: an advance is maintenance income, not a fund contribution.
- **`fn_appropriate_income_to_fund` checks the income account's SUBTREE, and
  the confirm function must too.** An account-only `SUM` is always ₹0 for a
  rollup like `4110 Interest Income` and makes the whole feature look dead.
  The check is repeated at confirm time because two pending requests can race
  for the same interest — the pending row reserves nothing.
- **Corpus Fund's interest lands on an income account, not back on Corpus.**
  That is the intended design (the principal is 100% statutory-locked, so only
  its *interest* is deployable), not an oversight. Moving it into a spendable
  fund is the explicit `Appropriate Income → Fund` action, which wants a
  General Body / Managing Committee approval reference recorded against it.
  `fn_process_fund_utilization` must keep refusing it: that function requires a
  Dr-natured debit leg, and an income account is Cr. Extending it to "allow"
  the case would be a regression, not a feature.
- **The statutory lock constrains outflow only, never inflow.** That is why
  the appropriation destination dropdown uses `build_appropriation_fund_options`
  (all funds, none disabled) and not `build_fund_options` (which disables funds
  with no drawable headroom). Topping up a 100%-locked fund is precisely the
  operation the feature exists for.

### Data-Scoping Invariants Added Alongside

- **"Unknown" is never treated as "the primary account".** Two places resolve
  a payment's landing bank account: the reconciliation candidate filter and the
  per-row Reconcile picker. Both resolve it from the posted bank leg
  (`source_table`/`source_id` + the opposite `entry_side` — `Dr` for receipts,
  `Cr` for expenses) and both treat an unresolvable row as *matching anything*,
  never as belonging to the primary. Narrowing on a guess would drop matches
  that were previously found; a society that never configures a second account
  must see no behavioural change at all.

---

## 21. 🧹 Legacy Code Cleanup Status

All dead, superseded, or bug-inducing code identified in previous phases has been **successfully cleaned up and removed** from the repository to ensure optimal performance, prevent startup crashes, and keep the codebase tidy:

| File | What was Removed | Lines | Status |
|---|---|---|---|
| `shell_callbacks.py` | Stale `render_default_profile` callback | ~120 | ✅ Removed |
| `card_catalogue_callbacks.py` | Callbacks #2–#10 (stale list loaders) | ~280 | ✅ Removed |
| `card_catalogue.py` | `FORM_CARDS` dict + `make_form_card()` | ~480 | ✅ Removed |
| `card_catalogue.py` | Duplicate `format_kpi_value()` | ~60 | ✅ Removed |
| `card_catalogue.py` | Unused `calculate_maintenance_*` helpers | ~90 | ✅ Removed |
| `drilldown_callbacks.py` | Duplicate `_apply_portal_filters()` definition | ~15 | ✅ Removed |
| `loaders.py` | Typed entity loader functions (redundant wrappers) | ~250 | ✅ Removed |
| `savers.py` | Entire redundant file | ~230 | ✅ Removed |

**Total codebase reduction: ~1,500 lines of dead code.**

### Additional items cleaned up since last README pass

| File | Status |
|---|---|
| `app/dash_apps/callbacks/kpi_rule_links_callbacks.py` | ✅ Removed — `register_kpi_rule_links_callbacks()` was dead code; confirmed absent from working tree |
| `app/dash_apps/drilldown/__init__ ().py` | ✅ Removed — stray duplicate file (space + parens in name) confirmed gone |

---

## 22. Deployment, environment variables & database operations

### Environment variables

The code reads the variables below (`os.getenv` / `os.environ.get` across
`app/`, `database/`, `scripts/`). There is no committed `.env.example`.

| Variable | Required | Purpose |
|---|---|---|
| `FLASK_ENV` | no | Only read for the startup banner (`app/config.py`) and, with `APP_ENV`, `ENV` and `FLASK_CONFIG`, by `secret_policy` to decide which environment it is in. |
| `FLASK_CONFIG` | no (default `development`) | Chooses `DevelopmentConfig`, `ProductionConfig` or `TestingConfig` from `app/config.py`. `wsgi.py` defaults to `production`. |
| `FLASK_DEBUG` | no (default `true` in `run.py`) | Debug flag for the development server. |
| `HOST`, `PORT` | no (default `0.0.0.0`, `8050`) | Development bind address and port. |
| `DATABASE_URL` | one of this or `PG*` | Full PostgreSQL DSN. `postgres://` is rewritten to `postgresql://`. |
| `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER`, `PGPASSWORD` | one of this or `DATABASE_URL` | Discrete connection settings; the app adds `sslmode` and a CA if configured. |
| `PGSSLMODE` | no (default `require`) | `disable` for a local server without TLS. |
| `PGSSL_CA` | no | Path to a CA file; the app builds an SSL context from it. |
| `PGSSLROOTCERT` | no | CA path used by the CLI install/reset scripts and the pool; `db_manager` also accepts `PGSSL_CA` and `PGSSLROOTCA` as aliases. |
| `TZ` | no (default `Asia/Kolkata`) | Sent to PostgreSQL as `options=-c timezone=…` (`Asia/Calcutta` is normalised). |
| `PG_SKIP_STARTUP_OPTIONS` | no | Set `1` behind PgBouncer/Aiven pools that reject the `options` startup parameter. |
| `DB_POOL_MIN`, `DB_POOL_MAX` | no (default `4`, `10`) | psycopg2 `ThreadedConnectionPool` bounds. |
| `DB_POOL_WAIT` | no (default `20`) | Seconds to wait for a free pooled connection slot (`database/db_manager.py`). |
| `SECRET_KEY` | **yes in production** | Flask session signing. Missing/short/known values refuse to boot in production; development gets a random per-process key. |
| `JWT_SECRET_KEY` | **yes in production** | JWT signing. Same policy. |
| `JWT_ACCESS_TOKEN_EXPIRES`, `JWT_REFRESH_TOKEN_EXPIRES` | no (default 3600 s / 2592000 s) | Token lifetimes. |
| `SECRET_VAULT_KEY` | **yes in production** | Fernet key(s) wrapping society signing keys. Startup fails without it. |
| `SECRET_MASTER_KEY` | rotation only | Offline key that authorises `scripts/rotate_vault_key.py`; never read by the web app. |
| `LEDGER_ANCHOR_SECRET` | legacy only | Verifies anchors signed before per-society ledger keys. |
| `ESIGN_CALLBACK_SECRET` | eSign only | HMAC secret for the vendor callback; with none set every callback is refused. |
| `ESIGN_SANDBOX` | no | `1` enables the demo-vendor completion helper in `esign_adapter.py`; leave unset in production. |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `SMTP_FROM` | no | Password-reset and notification mail. Without SMTP, reset tokens go to the log. For Gmail (`smtp.gmail.com:587`), `SMTP_PASS` must be a **16-char App Password** (Google Account → Security → 2-Step Verification → App passwords → Mail), not the regular account password; enable 2-Step Verification first. |
| `FRONTEND_URL` | no | Base URL used in reset/notification links. |
| `VAPID_PUBLIC` / `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE` / `VAPID_PRIVATE_KEY`, `VAPID_EMAIL` / `VAPID_CLAIM_EMAIL` | web push only | Web-push key pair and contact. Both spellings are read. |
| `FCM_SERVER_KEY` | no | Legacy FCM push hook; also needs `firebase_admin`, which is not pinned. |
| `R2_ENDPOINT_URL`, `R2_BUCKET`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY` | production | Cloudflare R2 (or any S3-compatible store) for uploads; storage mirroring is off unless all four are set. `R2_REGION` defaults to `auto`. |
| `CRON_SECRET` | production | Bearer secret for `POST /internal/cron/tick`; the same value is a secret on the Cloudflare Worker. |
| `JOB_DATABASE_URL` | production | DSN of the restricted `estatehub_login`, used by jobs the cron route starts. |
| `REDIS_URL` or `KV_URL` | no | Redis pub/sub for SSE fan-out across workers. |
| `PLAN_GRACE_DAYS` | no (default `7`) | Days a paid society stays usable after `plan_validity`; `0` = hard cut-off. `Free` never expires. |
| `JOB_ALLOW_OWNER_LOGIN` | no | Development escape hatch: allows scheduled jobs to run as the DB owner/superuser. |
| `RENDER`, `DYNO` | no | Presence is treated as a production host by `secret_policy.py`. |
| `DATABASE_HOST`, `DATABASE_PORT`, `DATABASE_NAME`, `DATABASE_USER`, `DATABASE_PASSWORD`, `DATABASE_SSL_*` | legacy | Read by the standalone `db_query.py` utility only. |

### Run commands

```bash
# development (debugger on, reloader off)
python3 run.py

# production (Render): restore uploads, then serve
python -m app.services.object_store restore && \
  gunicorn wsgi:server --workers 1 --threads 8 --timeout 120 --bind 0.0.0.0:8050
```

`render.yaml` and `docker-entrypoint.sh` run these two steps. `Procfile` carries a gunicorn command (no restore step) and honours `${PORT}`. `wsgi.py` adds
the project root to `sys.path`, builds `create_app('production')` and exports
`server`; it must not be run directly in production.

**Startup does real work:**

* `create_app` calls `assert_vault_ready()` unless `TESTING`. In production a
  missing, malformed or wrong-database `SECRET_VAULT_KEY` is a **hard startup
  failure**, not a warning.
* The APScheduler background scheduler starts once per worker process (skipped
  under Werkzeug's reloader and in tests). With several gunicorn workers, each
  worker starts its own scheduler; the scheduled jobs in §25 are designed to be
  run by an external scheduler instead.
* `app/assets/default/*` folders are created; the folder must be writable, as
  must `app/static/uploads/` for uploads.

Production notes:

* `suppress_callback_exceptions=True` is required because list, profile and form
  components are rendered dynamically.
* The database must be PostgreSQL with `pgcrypto`; SQLite is only a development
  fallback and cannot run the schema.
* Put the web host on the restricted `estatehub_app` database login (see §25),
  keep the owner credentials off the web host, and keep `SECRET_VAULT_KEY` out of
  the database.
* Serve HTTPS. Session cookies and the SSE endpoint assume same-origin, and push
  subscriptions require a secure context.
* `flask_session` is configured for filesystem sessions (`SESSION_TYPE`), but the
  package is not imported; the default Flask signed-cookie session is what is in
  use. Do not assume server-side session storage.

### Database install and reset

> **`database/estatehub.sql` is the source of truth for the schema, and the ONLY `.sql`
> file in the repository.** Every table, view, trigger and `fn_*` function is defined
> there, and every schema change is made **inline** in that file: add the column to its
> `CREATE TABLE`, edit the function with `CREATE OR REPLACE FUNCTION`. There is no
> `migrations/` folder and no incremental script (`test_estatehub_sql_is_the_only_sql_file`
> enforces this). The project is alpha with no backward compatibility, so a database is
> rebuilt, never upgraded. Read or diff that file before trusting any prose description,
> including this one.

Two paths exist:

```bash
# 1. New/empty database: schema + legal-reference data (+ optional demo society)
python3 database/migrate.py
python3 database/migrate.py --seed

# 2. Destructive rebuild (drops and recreates the public schema) - also how an existing database picks up a schema change
python3 database/reset_database.py
python3 database/reset_database.py --yes --after seed
```

* `migrate.py` applies the schema as **one transaction onto an empty database**
  and refuses a database that already has tables. The SQL has no `IF NOT EXISTS`
  guards on tables; the supported reinstall is `reset_database.py`.
* The database must be reachable with `pgcrypto`:
  `CREATE EXTENSION IF NOT EXISTS pgcrypto;`. Everything lives in `public`; no
  `search_path` overrides are required.
* Schema changes normally touch four places: `database/estatehub.sql`, the query
  in `app/dash_apps/drilldown/loaders.py`, the matching `_save_*` handler in
  `app/dash_apps/callbacks/drilldown_callbacks.py` (or the feature callback), and
  the scheme pack in `schemes/*.toml` when a rule parameter is involved. Run
  `python3 scripts/build_scheme_sql.py --check` if you edited a scheme pack.

### Demo / seed data (`database/seed.py`)

`migrate.py --seed` delegates to `database/seed.py`, which idempotently seeds a
single demo society ("Sunrise Residency", `society_id = 1`). Re-running it is
safe: every insert is guarded by an existence check, so it fills missing rows
rather than duplicating them (and does **not** update rows that already exist).

| Entity | Approx. count | Notes |
|---|---|---|
| Master admin | 1 | `master@estatehub.com` |
| Society admin | 1 | `admin@srr.com` |
| Apartment owners | 21 | 9 original owners plus the 12 office-bearers' flats (C-101…C-112) |
| Managing Committee | 12 | President, Secretary and 10 working members, each holding a flat via `committee_offices` and an RBAC role; the admin keeps the treasurer post until a Treasurer is elected |
| Society employees | 4 | `accountant@`, `auditor@`, `supervisor@`, `staff@` — team logins, each routed to its portal |
| Vendors | 12 | 12 distinct service types |
| Security staff | 12 | Mixed shifts, roster and gate-log attendance for the first guards |
| Events / concerns | 12 / 11 | Mixed statuses and types; several concerns pre-assigned |
| Chart of accounts | ~82 | Full block tree (Assets/Liabilities/Equity & Funds/Income/Expenses), `mutuality_nature` and `tds_section` inline on each row |

Credentials are listed in [§0](#0-getting-started). Two seed helpers are specific
to the UP AOA layer and run only from `run_seed`:

* `seed_society_legal_regime()` writes `society_legal_regime = ('UP_AOA_2010')`
  only where `societies.state = 'Uttar Pradesh'`, and returns early if a row
  already exists. Without it the UP AOA card renders "rules are not active".
* `seed_account_statutory_mappings()` applies `UP_AOA_ACCOUNT_MAPPINGS`
  (e.g. 1410 → `LOANS_GIVEN`, 3270 → `MAJOR_REPAIR_FUND`, 3230 → `IFMS_CORPUS`).
  `4116 Interest on Owner Loans` is deliberately unmapped.

The rule-parameter rows themselves live in `estatehub.sql` and the TOML scheme
packs, not in `seed.py`.

### Operations quick reference

| Task | Command |
|---|---|
| Health check | `curl -s http://localhost:8050/health` |
| Hermetic tests | `python -m pytest -q test -m "not postgres_integration"` |
| Live tests | `ESTATEHUB_LIVE_TESTS=1 python -m pytest -q test` |
| Callback guard check | `python scripts/check_callback_guards.py` |
| Endpoint inventory check | `python scripts/inventory_endpoints.py --check` |
| Scheme SQL drift check | `python scripts/build_scheme_sql.py --check` |
| Anchor every ledger + verify signatures | `python scripts/anchor_ledgers.py --verify` |
| Scheduled job | `python scripts/run_job.py anchors` (and §25) |
| Assurance/release gate | `python scripts/release_check.py status` |
| Create restricted DB login | `python database/app_role.py --apply` |
| Rotate the vault key | `python scripts/rotate_vault_key.py rotate` (operator machine) |

### VS Code / Pylance Setup

If VS Code shows missing import warnings on Flask/Dash components, it is usually because it is not pointing to the correct virtual environment. You can fix this by creating/updating:

```json
// .vscode/settings.json
{
    "python.pythonPath": "./venv/bin/python",
    "python.analysis.extraPaths": ["./"],
    "python.analysis.reportMissingModuleSource": "none"
}
```

Or press `Ctrl+Shift+P` → **Python: Select Interpreter** and select your active virtual environment.

## 23. Workflows

This section lists, role by role, the workflows the code implements. It was written by reading the code at commit `a3ef730` (4 Nov 2026), not by running the app. Where a screen could not be traced to a rule, it says so.

- **§23.1** explains what "role" means in this codebase (it means three different things).
- **§23.2** lists the workflows of each of the 17 roles.
- **§23.3** keeps the earlier screen-by-screen tables (KPI → list → profile) for the original five portals (Master, Admin, Owner, Vendor, Security). The employee, auditor and adviser portals are covered by §23.2 and §4.
- **§23.4** shows the hand-offs between roles (who prepares, who approves, who signs).
- **§23.5** lists mismatches found while mapping.
- **§23.6** gives one compact workflow list per portal.
- **§23.7** shows what changes in the workflows under each legal regime (`UP_AOA_2010` default, `UP_REG_SOC`, `GENERIC`).

Status marks: ✅ built · 🟡 partly built or provisional · ⛔ exists in code but cannot be used today.

### 23.1 Roles, logins and seats

"Role" means three different things here. Keeping them apart explains most of the tables below.

1. **Login role** (`users.role`): `admin`, `apartment`, `vendor`, `security`, `accountant`, `supervisor`, `staff`, `auditor`, `adviser`. `master` is derived (an admin with no society and `is_master_admin`) and is never stored. Defined in `app/security/roles.py`.
2. **Resident type** (`users.user_type`, only on `apartment` logins): `owner`, `family`, `tenant`, `visitor`.
3. **Office-bearer seat** (`committee_offices` plus `user_role_assignments`): President, Vice President, Secretary, Joint Secretary, Treasurer, Working Committee Member. A seat belongs to a **flat** and is held through that flat's **owner login**. It adds powers to that login; it is not a separate login. Defined in `app/services/committee_service.py`; powers in `app/security/authorization.py`.
   *Owner / Admin portal.* The stored `users.role` of an appointed owner stays `admin` (database functions and the ADM gate-pass check read it), but the **session** role follows the portal the person opens: `apartment` for the Owner portal, `admin` for the Admin portal. The choice is kept in the server session (and a `portal` claim in API tokens), defaults to Owner, and is re-checked against `committee_offices` on every request. See `app/security/portals.py`, `app/dash_apps/callbacks/portal_callbacks.py`, and `POST /auth/portal` for API clients.

| Role | What it is in the code | Lands on | Created by |
|---|---|---|---|
| **Master** | Derived: admin login with no society and `is_master_admin`. Platform operator; has no access to any society's data | `/dashboard/master-societies` | Platform operator |
| **Admin** | `users.role = admin`, with a society | `/dashboard/admin-portal` | Master, at registration |
| **President, Secretary, Treasurer, Committee** | Seats. They grant `society_president`, `society_secretary`, `treasurer` or `committee_member` while the seat is held (Vice President, Joint Secretary and Working Committee Member all grant `committee_member`) | Two portals, chosen at sign-in and switchable by clicking the portal name in the header: the **Owner portal** (the flat: APT gate pass, dues, polls, votes) and the **Admin portal** (committee work, ADM pass). The Admin portal opens only while the seat is held. The appoint / end forms under Settings → Society governance appear only in the Admin portal, and only for the President | The President appoints a flat's owner login; powers end when the seat ends |
| **Owner, Family, Tenant, Visitor** | `users.role = apartment` with `user_type` set and `linked_id` = the flat | `/dashboard/owner-portal` | Admin or bulk enrolment. An owner adds household logins; a family member or tenant can add `visitor` logins only; a visitor adds none (`_save_apartment_user`) |
| **Vendor** | `users.role = vendor`, linked to a vendor record | `/dashboard/vendor-portal` | Admin enrolment |
| **Security** | `users.role = security`, linked to a guard record | `/dashboard/pass-evaluation` | Admin enrolment |
| **Accountant, Supervisor, Staff, Auditor** | Team logins: a `role` only, no flat, vendor or guard record | `/dashboard/accountant-portal`, `supervisor-portal`, `staff-portal`, `auditor-portal` | Admin → Team Logins (`team_service.py`); first sign-in forces a new password |
| **CA** | No login role of its own. Either (a) an **accountant** login, because `authorization.py` states the society's CA logs in as an accountant, or (b) an **adviser** login of kind `ca`: read-only and term-bound. An Auditor can also be an adviser (kind `auditor`); an Advocate is the third kind | (a) accountant portal; (b) `/dashboard/adviser-portal` | (a) Admin; (b) Admin, on a passed resolution, sealed by the President, Secretary and Treasurer |

### 23.2 Workflows by role

Each table has the same three columns as §23.3. Code references are to the file that holds the rule.

#### Master (platform operator)

| Name of Workflow | Sequence of Interaction | Goal and guard |
|---|---|---|
| **Register a society** ✅ | Societies tab → society list → New → Create Society form (society details, its admin login, registration evidence) | Starts a tenant in state `registered`, stage 1 of 7 (`society_service.create_society_checked`, `onboarding_service.STAGES`) |
| **Platform signature and activation** ✅ | Onboarding tab → queue of societies waiting for the platform (`master_queue`) → sign the Agreement with own password (paper or e-sign) → the fourth signature triggers activation | The platform signs last. The opening position is posted only at activation (`master_queue`, `fn_activate_society`) |
| **Manage societies and plans** ✅ | Societies tab → KPI → society list → society profile → Edit / Compliance settings | See §23.3, Master portal |
| **Maintain statutory rule data** ✅ | RWA Compliance (India / UP) tabs → AOA Rule Editor → edit a catalogue entry or change a rule value | Rules are data, corrected without a redeploy; every change is written to `regime_rule_audit`. Capability `platform.rules.manage` (§9) |
| **Inspect the platform** ✅ | Settings → KPI, List and Form inspectors (view SQL, test, export, audit); Tests tab | Capability `platform.sql.inspect`; every run is audited. Master is denied every society-data capability (`authorization.py`) |
| **Keys and scheduled jobs** ✅ | Holds `SECRET_MASTER_KEY` outside `.env` and the database; runs `scripts/rotate_vault_key.py` to change `SECRET_VAULT_KEY`; gets an alert when a scheduled job (`anchors`, `patrol`, `ratification`, `watchdog`) fails or is late | Operator-only key custody (see "Who signs what", Keys and Scheduled jobs) |

#### Admin (society administrator)

| Name of Workflow | Sequence of Interaction | Goal and guard |
|---|---|---|
| **Complete society setup** ✅ | Onboarding Hub → Setup Wizard saves a draft (nothing posted) → finalize with the admin password → Annexes A, B, C are built → seal the annexes and the Agreement with the admin password → wait for the President, Secretary and Treasurer, then the platform | Draft first, post at activation (`onboarding_service.py`, `onboarding_page.py`) |
| **Seat and change the Managing Committee** ✅ | Founding: Onboarding Hub → enrol the office-bearer's flat and login with election evidence (resolution reference, minutes file, SHA-256) → when President, Secretary and Treasurer are seated the society moves to `committee seated`. Later: Governance → Managing Committee → Appoint / Edit / End office (a reason of at least 5 characters) | A flat in arrears cannot hold office (bye-law 7). Changing a core office raises a 7-day "replace the step-up password" notice. Powers are granted and revoked with the seat. Admin of the same society only (`committee_service.py`) |
| **Enrol residents, vendors and guards** ✅ | Enrolled tab → single record, or bulk CSV (`user_type`; `adult_confirmed` required for non-owners) → preview → commit | Capability `enrollment.commit`; each person gets a privacy notice (`bulk_enroll_callbacks.py`) |
| **Issue team logins** ✅ | Team Logins → choose Accountant, Supervisor, Staff or Auditor → name, email, temporary password → later disable, enable or reset the password | New login must change its password at first sign-in; you cannot disable your own login; every change is audited (`team_service.py`) |
| **Appoint advisers** ✅ | Onboarding stage 7 → choose Auditor, CA or Advocate → pick a passed resolution, term dates, optional login → President, Secretary and Treasurer sign → revoke with a reason when needed | The login works only while the appointment is in force (`appoint_adviser`, `adviser_access.py`) |
| **Verify money** ✅ | Pending receipts and expenses → Verify (dues are settled first-in-first-out) → posted. Expenses up to the approval threshold (default ₹20,000, bye-law 49) are verified by the Admin; above it see §23.4 | Verification is refused until the signature rule is met (`expense_approval.gate`). Bank reconcile, Fund Management and the UP AOA Compliance card are in §23.3 |
| **Record governance** ✅ | Governance → Meetings & Resolutions → record meeting → record resolution. Society By-laws → provisional choice, activated by a matching passed resolution. Rules → decision on a non-statute rule; cash-limit mode | Statute figures are Master-only. Order matters: choice first, then resolution (`governance_settings.py`) |
| **Run society operations** ✅ | Concerns (invite, assign, accept, close), Polls (create, declare results, close), Events and tickets, Channels, Assets, NOCs, gate passes, QR revoke and reissue with the step-up password | The Admin creates polls but cannot vote: only an `apartment` login votes |
| **Read statutory registers** ✅ | Registers tab → tenants, owner loans, flat transfers, admissions, filings, flags | Read-only (`drilldown/curated.py`) |

#### President

| Name of Workflow | Sequence of Interaction | Goal and guard |
|---|---|---|
| **Chair meetings, sign resolutions and minutes** ✅ | Governance → Meetings & Resolutions → Signatures → confirm with own password | Default: the Secretary and the chair sign; a sealed resolution cannot be edited (`document_signing.DEFAULT_POLICY`) |
| **Approve spending** ✅ | Pending expense → Approve / Decline panel; pending fund withdrawals in the Managing Committee tab → Approve / Decline | Capability `finance.payment.approve`; never prepares a payment; nobody signs a payment to their own flat |
| **Sign the Agreement and step-up changes** ✅ | Onboarding signing panel; step-up password change needs the President, Secretary and Treasurer | `agreement` and `stepup_change` signing kinds |
| **Declare a poll result** ✅ | Poll → Sign panel → declare (Secretary or President) | The signed record holds the tally only, never voter identity |
| **Sign an adviser's appointment** ✅ | Appointment awaiting signatures → confirm with own password | The adviser cannot act until sealed (`adviser_access.in_force`) |
| **Run concerns, polls, events and channels** 🟡 | Capabilities `concern.triage`, `concern.assign`, `poll.manage`, `channel.manage`, `event.manage` are granted | The Owner-portal screens that use them were not traced (§23.5, item 5) |

#### Secretary

| Name of Workflow | Sequence of Interaction | Goal and guard |
|---|---|---|
| **Sign a NOC** ✅ | Admin prepares the NOC (no-dues check) → NOC card → Sign panel → Secretary confirms → the signature image prints | Required signer; anyone can verify a printed NOC at `/verify/noc/<id>` |
| **Sign resolutions and minutes** ✅ | Governance → Meetings & Resolutions → Signatures | Required signer with the chair |
| **Declare a poll result** ✅ | As for the President | Eligible signer |
| **Approve adviser decisions** ✅ | Governance → Adviser Decisions → fill in the adviser's reference and PDF (Admin, Secretary or Treasurer) → Approve | The Secretary and the Treasurer, two different people, must each approve; until then the decision is provisional and dependent actions are blocked (`adviser_decisions.py`) |
| **Approve spending** ✅ | Same panel as the President | Eligible signer by default |
| **Confirm TDS and GST rates, only when no Treasurer is seated** ✅ | Governance → TDS & GST Rates | Fallback only; checked against `committee_offices` (`tax_rate_service.py`) |
| **Sign the ledger anchor certificate** 🟡 | Print the certificate → Secretary and Treasurer sign the paper → file it with the CA | In-app officer signatures are not built yet; the application's own signature is |

The Secretary holds `roles.manage` and `enrollment.commit`, but the committee and team-login services still require the society Admin (`_require_writer`).

#### Treasurer

| Name of Workflow | Sequence of Interaction | Goal and guard |
|---|---|---|
| **Lock a financial year** ✅ | FY Closing card → preview of blockers → written reason (at least 10 characters) and acknowledgement that it is permanent → ledger chain anchored and signed → lock | Capability `finance.period.close`, held by the Treasurer alone. Irreversible (`fy_lock_service.py`) |
| **Approve spending** ✅ | Approve / Decline on pending expenses and fund withdrawals | `finance.payment.approve`; maker-checker applies |
| **Confirm TDS and GST rates** ✅ | Governance → TDS & GST Rates → edit → confirm | Any edit returns the figures to "pending" until confirmed again |
| **Classify GST accounts** ✅ | Governance → GST Accounts (with the CA) | Advice reference required for all but taxable |
| **Approve adviser decisions** ✅ | As for the Secretary | Two different approvers |
| **Verify a statute catalogue row** ✅ | Statute catalogue → mark verified with source link, notification number, date and opinion reference | Only the Treasurer or an Auditor; editing a verified row sends it back to unverified. The platform master can verify a batch (§9, *Verifying catalogue instruments in bulk*) |
| **Ratify irregular items** ✅ | Ratification register → spend before approval, emergency spend, arrears write-off, interest waiver | Stand for 90 days; if rejected or expired the postings are reversed (`ratification_service.py`). The Admin or any serving office-bearer may act |
| **Reverse and reconcile** 🟡 | Capabilities `finance.reverse` and `finance.reconcile` are granted, not on one's own items | The reversal and reconcile screens documented today are the Admin's (§23.3) |

#### Committee (Vice President, Joint Secretary, Working Committee Member)

| Name of Workflow | Sequence of Interaction | Goal and guard |
|---|---|---|
| **Triage and assign concerns** 🟡 | Capabilities `concern.triage` and `concern.assign` | Screen path not traced (§23.5, item 5) |
| **Sign resolutions and minutes** ✅ | Vice President and Joint Secretary are eligible signers by default; Working Committee Members are not | Per society, `signer_policy` can change who is eligible |
| **Approve spending** 🟡 | Default eligible signers are the Secretary, Treasurer and President; a society may widen the list | Needs at least the configured number of different serving office-bearers (adjustable 1 to 5) |
| **Sit in the Managing Committee register** ✅ | Managing Committee resolution tallies are derived from the committee register | The flat keeps its own vote as an apartment, cast through the Owner portal |

#### Owners

| Name of Workflow | Sequence of Interaction | Goal and guard |
|---|---|---|
| **See and pay dues** ✅ | Financials → pending and overdue dues, My Transactions → own apartment profile → Pay Now → a **pending** payment → Admin confirms (whole or selected bills) or rejects with a reason → receipt | Not final until the Admin confirms (`fn_confirm_apartment_self_payment`). Needs `finance.self.view`, held by owners and vendors only |
| **Vote in polls** ✅ | Polls → open poll → vote | One vote per apartment, secret ballot, weighted by undivided interest when the poll says so; quorum 30 %, majority 51 % of eligible votes; admins cannot vote |
| **Raise and follow concerns** ✅ | Concerns → New → track; invite, assign or close only your own (§4.6) | Close only after every assignee has resolved |
| **Answer gate alerts** ✅ | Channels / gate-alerts panel → Approve or Deny | Only a login linked to that flat can answer; Security cannot (`respond_to_alert`) |
| **Pre-register an expected visitor** ✅ | Visitor Pass tab, or Channels → New → Visitor | QR pass only: one-time, day or period (§4.3) |
| **Subscribe to alert channels** ✅ | Channels → profile → Subscribe | School bus and taxi channels (and visitor channels created earlier) |
| **Manage the household** ✅ | Members → New → family, tenant or visitor login | `_save_apartment_user` |
| **Buy event tickets, print own receipts** ✅ | Events → Buy Tickets; Bills Paid → Print | See §23.3 |
| **Hold an office** ✅ | If the flat's owner login is seated, Settings shows the Society governance tabs and the signing panels | Tabs such as TDS & GST Rates appear only to those entitled |

#### Family

| Name of Workflow | Sequence of Interaction | Goal and guard |
|---|---|---|
| **Household member** ✅ | Dashboard, Members, Channels, Events, Concerns, Settings. Raise concerns, subscribe to channels, buy event tickets, add `visitor` logins | Polls tab is hidden and `poll.vote` is owner-only |
| **View bills** 🟡 | The Financials and Bills Paid tabs stay visible | `finance.self.view` is owner-only, so own-ledger and pay-dues are denied (§23.5, item 2) |

#### Tenant

| Name of Workflow | Sequence of Interaction | Goal and guard |
|---|---|---|
| **Tenant member** ✅ | Dashboard, Members, Channels, Events, Concerns, Settings. Raise concerns, subscribe to channels, add `visitor` logins | Financials and Bills Paid tabs are hidden and money lists return nothing; Polls hidden |
| **Tenancy on record** 🟡 | Admin → Registers → Tenants (read-only) | Tenant liability for common expenses (s.18(2)) is not yet built |

#### Visitor

| Name of Workflow | Sequence of Interaction | Goal and guard |
|---|---|---|
| **Visitor login** ✅ | Read-only portal: Financials, Concerns and Polls hidden; no member creation | Capability set is `resident.self.view` only |
| **Walk-in at the gate** ✅ | Security → walk-in form (name, mobile, purpose, flat, vehicle) → visitor row `pending` and the gate notice is logged → push alert to the flat's owner → Approve (`entered`) or Deny (`denied`) | Two-actor rule: the guard cannot approve (`alert_service.py`) |
| **QR visitor pass** ✅ | Security scans a `VIS` pass → pre-approved passes enter at once inside their validity; pending visitors wait for the owner | §11 |
| **Presumed visitor** ✅ | Security → Channels → presumed visitors → Notify owner / Call | `pending` rows for today; a resident's own passes are already approved and are scanned at the gate |

#### Vendors

| Name of Workflow | Sequence of Interaction | Goal and guard |
|---|---|---|
| **Respond to concerns** ✅ | Concerns → invited → Bid (revisable until assigned) or Decline (only while unbid) → Admin assigns → Resolved | §4.6; `concern_bid_callbacks.py` |
| **Gate pass** ✅ | Passes → Buy Pass → Gate Pass QR (`VND`, versioned) | Admin can revoke and reissue (§11) |
| **Money** ✅ | Financials → own receipts and charge rules. Payments to vendors go through expense approval and TDS section rules | `database/tds_compliance.py`; §10 |
| **Events and profile** ✅ | Events → Buy Tickets; Settings → edit own profile | `vendor.self.update` |

#### Security

| Name of Workflow | Sequence of Interaction | Goal and guard |
|---|---|---|
| **Gate duty** ✅ | Pass Eval → Entry IN / Exit OUT → camera scan → PASS writes a `gate_access` row, FAIL shows the reason | §11 |
| **Walk-in visitors and gate alerts** ✅ | Walk-in form → alert the owner → second press escalates to a call; presumed visitors → Notify / Call | Cannot answer its own alert |
| **Patrol** ✅ | Scan a patrol tag (`PTL`) | Guard within 50 m by GPS; travel speed over 25 km/h rejected; a valid scan completes the task |
| **Attendance** ✅ | Attendance → Clock In / Clock Out with the 60-second time QR (`ATD`) | Time-boxed against replay |
| **Collect cash** ✅ | Receipts → create receipt → `pending` | Admin verifies (§10, Path 2) |
| **Resolve assigned concerns** ✅ | Concerns → Resolved | Only after the Admin has assigned and accepted it |
| **Emergency** ✅ | Emergency button → society-wide event; Call Admin | |

#### Staff

| Name of Workflow | Sequence of Interaction | Goal and guard |
|---|---|---|
| **Daily read-only view** ✅ | Staff Dashboard → Concerns, Events (and alert channels) | The capability set is empty; each write workflow will get its own capability when built (`authorization.py`) |
| **Resolve my concern** ✅ | Concerns → a concern assigned to me by the Supervisor or Admin → Resolved | Own `STF` row only, from `assigned`; self-service, so no capability is needed. Staff cannot assign |

#### Supervisor

| Name of Workflow | Sequence of Interaction | Goal and guard |
|---|---|---|
| **Set the shift roster** ✅ | Gate & Security → shift roster → New / Edit | The only thing a supervisor writes (`security_roster`) |
| **Watch the gate** ✅ | Gate logs, visitors, patrol locations, who is on duty | View only |
| **Watch the society** ✅ | Concerns, Events, Alert Channels; Users (security, vendors, apartments) | View only. No finance entity is listed. Phone and email are shown on screen because resolving a concern needs them; exports are redacted |
| **Assign a concern** ✅ | Concerns → open a concern → Assign → pick Staff (STF) and/or Security (SEC) → Submit | `concern.assign`. The server refuses any other role, and a supervisor cannot remove an admin's or vendor's existing assignment (`plan_assignment_changes`) |
| **Resolve my concern** ✅ | Concerns → a concern assigned to me → Resolved | Own `SPV` row only, from `assigned`. Unlike Security, no admin "accepted" step is needed |
| **Clock in / out** ✅ | Attendance | Own attendance only |

#### Accountant

| Name of Workflow | Sequence of Interaction | Goal and guard |
|---|---|---|
| **Prepare receipts** ✅ | Receipts → New → saved for verification | You prepare; the Treasurer or Admin verifies |
| **Prepare expenses** ✅ | Expenses → New → pending approval (§23.4) | Cannot approve or verify |
| **Cashbook entries** ✅ | Cashbook → New | Maker-checker: not on own items |
| **Read dues and reports** ✅ | Dues (receivables, payables), ledger, accounts, Financials (FY closing report and the six statements) | Read-only |
| **TDS and GST rates** ✅ | TDS & GST tab → edit → confirm | Same capability as the CA and Treasurer (`finance.taxrates.manage`) |

#### Auditor

| Name of Workflow | Sequence of Interaction | Goal and guard |
|---|---|---|
| **Run the verification checks** ✅ | Verify → run one check or Run all → each result stored with its date and signed | Ten checks: ledger hash chain, journal balance, tie-out, cash vouchers, cash book vs counted cash, receipt chains, tamper guards, resolution tally, legal instruments, signed anchors (`audit_runs.CHECKS`) |
| **Browse the books** ✅ | Books, Receipts, Expenses, Financials | May open any record; changes nothing |
| **Verify a statute catalogue row** ✅ | As for the Treasurer | Treasurer or Auditor only |
| **Appointed as adviser** ✅ | Adviser portal → appointment and days left → latest 50 resolutions → verify the signed Agreement → ledger CSV with owner names hidden | Term-bound; each download is logged and watermarked; formula-like text is neutralised; stops at 50,000 lines and says so (`adviser_access.py`, `adviser_export.py`) |

#### CA

| Name of Workflow | Sequence of Interaction | Goal and guard |
|---|---|---|
| **Confirm TDS and GST rates** ✅ | Accountant login → TDS & GST tab → edit → confirm | Figures typed in the Setup Wizard stay provisional until the CA confirms (`societies.ca_rates_confirmed_at`) |
| **Classify GST accounts** ✅ | Governance → GST Accounts → taxable, exempt, not a supply or GST payable | Advice reference required for all but taxable; shows the turnover gate |
| **Confirm the Rule 42 ITC reversal** 🟡 | Admin records the CA's name, reference, date and the two journal accounts → drafts can then be posted | Provisional until the CA's worked example is added (§ Phase 1 leftovers, 1.7) |
| **Prepare entries** ✅ | Same as the Accountant | |
| **Give advice on record** ✅ | Governance → Adviser Decisions → reference and PDF filed by the Admin, Secretary or Treasurer on the CA's behalf | Secretary and Treasurer approve |
| **Read as adviser (kind `ca`)** ✅ | Adviser portal → appointment, resolutions, Agreement, ledger CSV | Same reach and same export rules as an Auditor adviser; an Advocate cannot read the ledger |
| **Receive the anchor certificate** 🟡 | The Secretary and Treasurer sign the printed certificate and file it with the CA | In-app officer signatures not built yet |

#### Advocate

| Name of Workflow | Sequence of Interaction | Goal and guard |
|---|---|---|
| **Read the legal record** ✅ | Adviser portal → appointment → latest 50 resolutions → verify the signed Agreement | Resolutions, agreements and appointments only (`adviser_access.CAPABILITIES`) |
| **Ledger read refused** ✅ | Any ledger, statement or export request | An Advocate cannot read the ledger; the refusal is raised before any query runs |
| **Give advice on record** ✅ | Governance → Adviser Decisions → opinion reference and PDF filed by the Admin, Secretary or Treasurer on the Advocate's behalf | Secretary and Treasurer approve |
| **Sign in when access is closed** ✅ | Sign in outside the term, after revocation or before signing | The screen names the reason: not linked, not started, ended, revoked or not signed (`_closed_message`) |

### 23.3 Portal screen flows (KPI → list → profile)

The following tables map every user-reachable workflow in the application, organized by Portal → Tab → KPI/Quick-link → Drill Target, with the goal of each workflow. 

> **Note on KPI Groups:** The `group` attribute for all KPIs in `card_catalogue.py` has been semantically aligned with the **Name of Workflow** listed below. When using the Customize Layout editor or KPI Inspector, you will see KPIs grouped precisely by these workflow names (e.g., *Society Dashboard*, *Financials*, *Pass Evaluation*).

#### 🟠 MASTER Portal (role: `master`)

| Name of Workflow | Sequence of Interaction on UI/UX | Goal of Workflow |
|---|---|---|
| **Master → Society Overview** | Sidebar: Societies → Dashboard tab → 7 KPI cards (`kpi_societies_total`, `kpi_societies_free`, `kpi_societies_9apts`, `kpi_societies_99apts`, `kpi_societies_999apts`, `kpi_societies_unlimited`, `kpi_societies_expiring_soon`) → click any → `list_master_societies` → row → `profile_society` → Edit / Compliance Settings | View/manage all societies on the platform, monitor plan distribution and expirations |
| **Master → KPI Inspector** | Sidebar: Settings → `master-settings` tab → Inspector KPI sub-tab → Select Portal/Tab/KPI → View SQL, Test SQL, Export, Integrate | Inspect, test, and edit KPI SQL queries; run KPI Audit |
| **Master → List Inspector** | Sidebar: Settings → `master-settings` tab → Inspector List sub-tab → Select list → Load SQL → View result box | Inspect list SQL queries and data; run List Audit |
| **Master → Form Inspector** | Sidebar: Settings → `master-settings` tab → Inspector Form sub-tab → Select form → Preview | Inspect and audit all schema-driven forms |

#### 🔵 ADMIN Portal (role: `admin`)

| Name of Workflow | Sequence of Interaction on UI/UX | Goal of Workflow |
|---|---|---|
| **Admin → Society Dashboard** | Sidebar: Dashboard → 12 default KPI cards (`kpi_todo_tasks`, `kpi_apartments_dues`, `kpi_security_on_duty`, `kpi_attendance_count`, `kpi_events_total`, `kpi_concerns_not_closed`, `kpi_concerns_assigned`, `kpi_gate_logs`, `kpi_assets_count`, `kpi_receipts_pending`, `kpi_nocs_total`, `kpi_receivables_overdue`) → drill panel. More can be added in Customize | High-level society health overview; one-click drill into any entity |
| **Admin → Enrolled Members** | Sidebar: Enrolled → 3 KPI cards (`kpi_apartments_total`, `kpi_vendors_total`, `kpi_security_total`) → `list_apartments` / `list_vendors` / `list_security` → profile → Edit / Gate Pass / Pay Dues / Sell Pass / Toggle Duty | CRUD for apartments, vendors, security staff; sidebar `+` quick-link for New |
| **Admin → Financials** | Sidebar: Financials → 10 KPI cards (`kpi_receipts_month`, `kpi_receipts_total`, `kpi_expenses_month`, `kpi_expenses_total`, `kpi_security_salaries_due`, `kpi_cash_in_hand`, `kpi_bank_balance`, `kpi_cashbook_open`, `kpi_ledger_open`, `kpi_fy_closing_report`) → lists / reports; sidebar `+` New Receipt / `−` New Expense | Track income/expenses, cashbook, ledger; create receipts/expenses; FY closing report |
| **Admin → Fund Management** | Sidebar: Financials → `kpi_fund_management` nav tile → `form_fund_management` card: Fund Balances (gross / statutory lock / drawable) → **Utilize Fund** (honours `statutory_lock_pct`) → **Appropriate Income → Fund** (Dr income / Cr fund; non-admins get a `pending` row) → **Fund Deposit Routing** (per-fund destination bank account) → Recent Utilizations + Recent Appropriations logs with Confirm/Cancel on pending rows; **Reload Data** refreshes all four surfaces | Admin-only. See [§9 Financial Module](#9-financial-module) for the accounting and segregation rules |
| **Admin → Bank Reconcile** | Receipts / Expenses list → **Bulk Reconcile** (or per-row **Reconcile**) → pick the **Bank Account** the statement is from → download template → upload Excel → auto-matched / needs-review / unmatched summary; **Post Unmatched** / **Delete Unreconciled** | Reconcile an uploaded statement against receipts/expenses, restricted to rows whose money actually landed in the chosen account |
| **Admin → UP AOA Compliance** | Sidebar: Financials → `kpi_up_compliance` nav tile → `form_up_compliance` card, including forms for tenants, owner admissions and borrowings, and these 7 sections: ① **Bye-law 49 filings** — record the 3 filing dates + auditor, tick the owner/loanee annexures, **download the Owners + Loanees XLSX** ② **Undivided interest & billing basis** — backfill missing % from area, switch society-wide maintenance to per-% billing with a monthly budget ③ **Transfers & No Dues** — record a flat transfer (auto-levies the ½% Major Repair Fund fee), set No Dues requested/refused/issued ④ **Bye-law 7** — election date + year basis → the list of flats barred from voting/standing ⑤ **s.22 service cut-off** — open a proceeding, record each of the 7 steps, see the blocker list and earliest lawful date ⑥ **Loans to owners** — record a disbursement (resolution ref mandatory) and repayments ⑦ **Cash & cheque limits** — read-only petty-cash badge + compliance flags. **Reload Data** refreshes the whole card | Admin-only, and only for societies whose `society_legal_regime` is `UP_AOA_2010` — otherwise the card says so and hides. The card records and checks; it never files, disqualifies or cuts. See [§9](#up-aoa-compliance-card-admin--financials) |
| **Admin → Channels** | Sidebar: Channels → 4 KPI cards (`kpi_channels_total`, `kpi_channels_active`, `kpi_channels_pending` → `list_channels` → `profile_channel`; `kpi_presumed_visitor` → `list_visitors`) → Create / Subscribe / Trigger Alert / View Subscribers | Manage school bus, taxi, visitor alert channels and subscriptions |
| **Admin → Assets** | Sidebar: Assets → 3 KPI cards (`kpi_assets_count`, `kpi_assets_value` → `list_active_assets`; `kpi_assets_disposed` → `list_assets`) → `profile_asset` → Edit / Dispose | Buy, manage, depreciate, and dispose of society assets |
| **Admin → Events** | Sidebar: Events → 2 KPI cards (`kpi_events_total`, `kpi_events_tickets`) → `list_events` / `list_event_ticket_items` → profile → Edit / Sell Tickets / Cancel Event | Create, edit and cancel events; sell and verify tickets |
| **Admin → Concerns** | Sidebar: Concerns → 2 KPI cards (`kpi_concerns_not_closed`, `kpi_concerns_total`, closed ones included) → `list_concerns` → `profile_concern` → Invite / Assign / Accept / Decline / Resolved / Close (Close appears only once every assignee has resolved) | Full concern lifecycle management |
| **Admin → Polls** | Sidebar: Polls → 2 KPI cards (`kpi_polls_total`, `kpi_polls_active`, open for voting only) → `list_polls` → `profile_poll` → Edit / Declare Results / Close | Create, manage, and close community polls; a poll with votes cannot be deleted |
| **Admin → Registers** | Sidebar: Registers → 8 KPI cards (`kpi_tenants_count`, `kpi_owner_loans_count`, `kpi_apartment_transfers_count`, `kpi_owner_admissions_count`, `kpi_borrowing_approvals_count`, `kpi_compliance_flags_count`, `kpi_aoa_statutory_filings_count`, `kpi_service_cutoff_proceedings_count`) → full register, counted rows first | Read the statutory registers; entries are made on the UP AOA Compliance card |
| **Admin → Patrol Compliance** | Sidebar: Patrol Compliance → 5 KPI cards (`kpi_patrol_scans_today`, `kpi_patrol_tasks_completed`, `kpi_patrol_tasks_missed`, `kpi_patrol_tasks_pending`, `kpi_patrol_locations`) → lists | See guard scans and patrol tasks |
| **Admin → Evaluate Pass** | Sidebar: Evaluate Pass → QR Scanner → Entry IN / Exit OUT / NFC Patrol; Manual QR entry; Recent Scans; KPIs (`kpi_events_total`, `kpi_concerns_assigned`) | Gate access control via QR scanning (shared with Security portal) |
| **Admin → Customize** | Sidebar: Customize → Layout Editor → Select Portal/Tab → Drag-and-drop KPIs → Save/Reset | Customize KPI dashboard layout per portal/tab per society |
| **Admin → Settings** | Sidebar: Settings → 10 KPI cards (`kpi_societies_calc_start_date`, `kpi_plan_validity`, `kpi_accounts_count`, `kpi_apt_charges_count`, `kpi_ven_charges_count`, `kpi_compliance_settings`, `kpi_time_qr`, `kpi_patrol_locations`, `kpi_tds_rates`, `kpi_qr_reissue`) → drill into respective entities | Society config: accounts, charge rules, compliance, attendance QR, patrol, TDS, QR reissue |

#### 🟢 OWNER (Apartment) Portal (role: `apartment`)

| Name of Workflow | Sequence of Interaction on UI/UX | Goal of Workflow |
|---|---|---|
| **Owner → My Dashboard** | Sidebar: Dashboard → 7 KPI cards (`kpi_my_pending_dues`, `kpi_my_overdue_dues`, `kpi_advance_credits`, `kpi_gate_logs`, `kpi_concerns_not_closed`, `kpi_events_total`, `kpi_channels_total`) → drill panel | Personal overview: dues, gate logs, concerns, events, channels |
| **Owner → Members** | Sidebar: Members → 1 KPI (`kpi_apartment_members`) → `list_apartment_users` → `profile_apartment_user` | View family members, tenants, visitors registered to the flat |
| **Owner → Financials** | Sidebar: Financials → 4 KPIs (`kpi_my_pending_dues`, `kpi_my_overdue_dues`, `kpi_maintenance_charges`, `kpi_my_ledger`) → receivables / charges / My Transactions passbook | View personal dues, charge rules, and transaction history |
| **Owner → Channels** | Sidebar: Channels → 3 KPIs (`kpi_channels_total`, `kpi_channels_active`, `kpi_channels_pending`) → `list_channels` → `profile_channel` → Subscribe | Subscribe to school bus/taxi/visitor alert channels |
| **Owner → Bills Paid** | Sidebar: Bills Paid → KPI (`kpi_receipts_total`) → `list_receipts` → `profile_receipt` → Print | View own confirmed receipts and print them |
| **Owner → Events** | Sidebar: Events → 2 KPIs (`kpi_events_total`, `kpi_events_tickets`) → `list_events` / `list_event_ticket_items` → profile → Buy Tickets | View events, buy tickets, view purchased tickets |
| **Owner → Concerns** | Sidebar: Concerns → 2 KPIs (`kpi_concerns_not_closed`, `kpi_concerns_total`) → `list_concerns` → `profile_concern` → Raise New / Invite / Assign / Close (Invite, Assign and Close restricted to concerns the owner raised; Close only once every assignee has resolved) | Raise, track, and close own concerns |
| **Owner → Polls** | Sidebar: Polls → 2 KPIs (`kpi_polls_total`, `kpi_polls_active`) → `list_polls` → `profile_poll` (vote) | View and vote in community polls |
| **Owner → Settings** | Sidebar: Settings → 1 KPI (`kpi_owner_member_since`) → `list_apartments` (self-scoped) → `profile_apartment` → Edit | View/edit own apartment profile |

#### 🟡 VENDOR Portal (role: `vendor`)

| Name of Workflow | Sequence of Interaction on UI/UX | Goal of Workflow |
|---|---|---|
| **Vendor → My Dashboard** | Sidebar: Dashboard → 5 KPIs (`kpi_my_pass_expiry`, `kpi_gate_logs`, `kpi_concerns_invited`, `kpi_concerns_assigned`, `kpi_events_total`) → drill panel | Gate pass status, assigned concerns, events overview |
| **Vendor → Financials** | Sidebar: Financials → 2 KPIs (`kpi_receipts_total`, `kpi_ven_charges_count`) → `list_receipts` / `list_ven_charges` | View own receipts and charge rules |
| **Vendor → Passes** | Sidebar: Passes → 2 KPIs (`kpi_my_pass_expiry`, `kpi_vendors_passes`) → `list_vendors` (self-scoped) → `profile_vendor` → Buy Pass / Gate Pass | View/buy own gate passes |
| **Vendor → Events** | Sidebar: Events → 1 KPI (`kpi_events_total`) → `list_events` → `profile_event` → Buy Tickets | View events and buy tickets |
| **Vendor → Concerns** | Sidebar: Concerns → 3 KPIs (`kpi_concerns_invited`, `kpi_concerns_assigned`, `kpi_concerns_resolved`) → `list_concerns` (read-only — no New button) → `profile_concern` → Bid (submit **and revise** until assigned) / Decline (only while unbid) / Resolved (only once assigned); Manual QR concern lookup | Vendor concern workflow: receive invites, bid, get assigned, resolve |
| **Vendor → Settings** | Sidebar: Settings → 1 KPI (`kpi_vendors_date`) → `list_vendors` (self-scoped) → `profile_vendor` → Edit | View/edit own vendor profile |

#### 🔴 SECURITY Portal (role: `security`)

| Name of Workflow | Sequence of Interaction on UI/UX | Goal of Workflow |
|---|---|---|
| **Security → Pass Evaluation** | Sidebar: Pass Eval → QR Scanner → Entry IN / Exit OUT / NFC Patrol; KPIs (`kpi_events_total`, `kpi_concerns_assigned`); Manual QR entry; Recent Scans; Emergency button | Primary gate duty: scan QR passes for entry/exit, NFC patrol check-ins |
| **Security → Channels** | Sidebar: Channels → 5 KPIs (`kpi_channels_total`, `kpi_channels_pending`, `kpi_channels_pending_bus`, `kpi_channels_pending_taxi`, `kpi_presumed_visitor`) → lists | Monitor and act on pending gate alerts (bus/taxi/visitor) |
| **Security → Attendance** | Sidebar: Attendance → Clock In / Clock Out buttons | Clock in/out for shift duty |
| **Security → Receipts** | Sidebar: Receipts → 1 KPI (`kpi_security_receipts`) → `list_receipts` (self-scoped) | View own collected receipts |
| **Security → Events** | Sidebar: Events → 1 KPI (`kpi_events_total`) → `list_events` | View upcoming events |
| **Security → Concerns** | Sidebar: Concerns → 2 KPIs (`kpi_concerns_assigned`, `kpi_concerns_resolved`) → `list_concerns` → `profile_concern` → Resolved (read-only until assigned by an admin, and until an admin has **accepted** the concern; security are never invited and never bid) | View and resolve assigned concerns |
| **Security → Users** | Sidebar: Users → 3 KPIs (`kpi_security_total`, `kpi_security_on_duty`, `kpi_security_off_duty`) → `list_security` → `profile_security` | View fellow security staff duty roster |
| **Security → Settings** | Sidebar: Settings → 1 KPI (`kpi_time_qr`) → Attendance QR | View/manage own profile, attendance QR |

### 23.4 Hand-offs between roles

| Chain | Steps in order | Guard |
|---|---|---|
| **Society goes live** | Master registers → Admin seats the founding President, Secretary and Treasurer with election evidence → Admin completes the Setup Wizard draft → Admin seals the annexes and Agreement → President, Secretary and Treasurer sign → Master signs → activation | Nothing is posted before the last signature (`onboarding_service.py`) |
| **Spending money** | Accountant prepares the expense (pending) → up to ₹20,000 the Admin verifies → above it (or when the same payee's bills within 30 days add up above it) a Managing Committee resolution reference plus at least 2 different serving office-bearers approve with their own passwords → verified and posted → Auditor can check it later | Nobody approves their own item or a payment to their own flat; the limit and the number of signers are adjustable (`expense_approval.py`) |
| **Collecting money** | Owner uses Pay Now, or Security creates a receipt, or the Accountant prepares one → pending → Admin (or Treasurer) confirms or rejects → receipt | Dues are settled first-in-first-out (§10) |
| **Year-end** | Accountant prepares → Auditor runs and stores the checks → CA reviews → Treasurer locks the year (the ledger is anchored and signed first) → Secretary and Treasurer sign the anchor certificate and file it with the CA | A lock cannot be undone (`fy_lock_service.py`) |
| **Appointing an adviser** | Admin records a passed resolution and creates the read-only login → President, Secretary and Treasurer sign → adviser works within the term → access ends on the last day | Checked at sign-in and on every callback (`adviser_access.py`) |
| **A concern** | Owner raises → Admin invites vendors or assigns → Vendor bids (revisable) → Admin assigns → Vendor or Security resolves → raiser or Admin closes | Close only after every assignee has resolved (§4.6) |
| **A visitor at the gate** | Security records a walk-in or scans a `VIS` pass → the flat's owner approves or denies → status `entered` or `denied` | The guard cannot approve (`alert_service.py`) |
| **A rule changes** | Master changes a statute figure → Admin records the society's decision and resolution for a non-statute rule → Secretary and Treasurer approve the adviser's reference → dependent actions unblock | Provisional until both approve (`adviser_decisions.py`) |

### 23.5 Mismatches found while mapping

1. ~~Owner pre-registration of visitors has no screen.~~ The Visitor Pass tab and Channels → New → Visitor now issue QR passes. Owner, family and tenant logins can issue them; `visitor` logins cannot.
2. **Family and bills.** The matrix in §4.3 says a family member can view bills. In the code, `finance.self.view` is held by owners and vendors only, while the sidebar and drill-down blank the money tabs for tenants and visitors only. Decide which is intended. The gate-alert callback checks `role = apartment`, and `respond_to_alert` then requires the caller to be an `apartment` login of that alert's flat and society (any resident type; Security cannot). An alert not linked to a flat is refused.
3. **Supervisor.** ~~Held `gate.visitor.process`~~ removed (the gate is Security's job). Holds `concern.triage` (the Needs Triage queue), `concern.assign` and `staff.roster.manage`.
4. **Secretary.** Holds `roles.manage` and `enrollment.commit`, while the committee and team-login services accept only the society Admin.
5. **Office-bearer powers.** `authorization.py` grants the President, Secretary and Committee concern, poll, channel and event capabilities, and the Treasurer reverse and reconcile. The screens confirmed for them are the signing panels, the governance tabs, the FY lock and the tax-rate screens. The Owner-portal concern, poll and event screens were not traced to these capabilities.
6. **§4 tab lists.** The tab lists in §4.2 to §4.5 are older than `ROLE_CONFIG` in `app/dash_apps/app_shell.py`. §23 follows `ROLE_CONFIG`.

### 23.6 Workflows at a glance — one list per portal

A compact summary of the workflows each portal surface supports. Detail: §23.2 (workflows by role), §23.3 (screen flows KPI → list → profile for Master/Admin/Owner/Vendor/Security), §4 (the ten portal surfaces), §23.4 (hand-offs between roles).

Status marks: ✅ built · 🟡 partly built or provisional · ⛔ exists in code but cannot be used today.

| Portal | Workflows |
|---|---|
| **4.1 Master Admin** | Register a society ✅ · Sign the Agreement to activate a society ✅ · Manage societies and plans ✅ · Maintain statutory rule data ✅ · Inspect the platform (KPI/List/Form inspectors, Tests tab) ✅ · Custody of signing keys and scheduled jobs ✅ |
| **4.2 Admin** | Complete society setup ✅ · Seat and change the Managing Committee ✅ · Enrol residents, vendors and guards ✅ · Issue team logins ✅ · Appoint advisers ✅ · Verify money (receipts/expenses, FIFO) ✅ · Record governance (meetings, resolutions, bye-laws, TDS/GST rates) ✅ · Run operations (concerns, polls, events, channels, assets, NOCs, gate passes) ✅ · Read statutory registers ✅ |
| **4.3 Owner / Apartment** | See and pay dues ✅ · Vote in polls ✅ · Raise and follow concerns ✅ · Answer gate alerts ✅ · Pre-register expected visitor ✅ (QR pass) · Subscribe to alert channels ✅ · Manage the household ✅ · Buy event tickets and print receipts ✅ · Hold an office ✅ |
| **4.4 Vendor** | Respond to concerns (bid/revise/resolve) ✅ · Buy gate pass ✅ · View own money and charge rules ✅ · View events ✅ · Edit own profile ✅ |
| **4.5 Security** | Gate duty (scan QR in/out) ✅ · Walk-in visitors and gate alerts ✅ · Patrol ✅ · Attendance clock in/out ✅ · Collect cash (pending receipts) ✅ · Resolve assigned concerns ✅ · Emergency ✅ |
| **4.6 Accountant** | Prepare receipts ✅ · Prepare expenses ✅ · Cashbook entries ✅ · Read dues and reports ✅ · Confirm TDS/GST rates ✅ |
| **4.7 Supervisor** | Set shift roster ✅ · Watch the gate and society ✅ · Assign a concern ✅ · Resolve own assigned concern ✅ · Clock in/out ✅ |
| **4.8 Staff** | Daily read-only view ✅ · Resolve own assigned concern ✅ |
| **4.9 Auditor** | Run verification checks ✅ · Browse the books ✅ · Verify statute catalogue rows ✅ · Read as masked adviser ✅ |
| **4.10 Adviser (CA/Advocate/Auditor)** | Confirm TDS/GST rates ✅ · Classify GST accounts ✅ · Prepare entries ✅ · File adviser decisions ✅ · Read the latest 50 resolutions and verify the Agreement ✅ · Read masked ledger export (Auditor/CA only; 50,000-line cap; formula-safe; logged) ✅ · See why access is closed ✅ · Confirm Rule 42 ITC reversal 🟡 · Receive anchor certificate 🟡 |

### 23.7 Workflows by legal regime

The workflows in §23.2 to §23.6 are written for the default regime, `UP_AOA_2010`. A society's regime is held in
`society_legal_regime`, and each regime's rules are a scheme pack in `schemes/*.toml`. Where a regime does not define a rule,
the workflow that depends on it returns *rule not applicable*, never *compliant* (see "How the rules are followed" under Statutory Compliance & Audit Assurance).

| Regime | Applies to | What changes behind the workflows |
|---|---|---|
| **`UP_AOA_2010`** (default) | Uttar Pradesh Apartment Owners Association under the UP Apartment Act, 2010, the 2011 Rules and the Model Bye-Laws (notified 16 Nov 2011) | Everything in §23.2 applies. 8 statutory parameters (s.22 default months, notice, wait and appeal days; s.20 recovery months; tenant joint liability; billing basis required; cash receipt limit) drive dues recovery, service cut-off and cash discipline, and 45 policy parameters are set by the General Body or Board |
| **`UP_REG_SOC`** | Uttar Pradesh society registered under the Societies Registration Act, 1860 (typically an RWA) | The s.20 and s.22 recovery workflows, tenant liability and billing-basis rules do not exist; a registered society cannot give itself those powers. The 8 statutory parameters are the cash receipt limit and the 1860 Act's deadlines (renewal, annual list, rule-change notice, member list, name change, election dispute). The deadline parameters are shown and tracked but no engine function reads them yet, and stay provisional until an advocate checks them. 36 policy parameters start from the UP_AOA_2010 values and the General Body decides them |
| **`GENERIC`** | Fallback for a state or constitution with no researched pack | No state statute is loaded: 4 policy parameters only (cash limit mode, reserve appropriation, fund collection mode, fund allocation basis). The Setup Wizard shows a banner that state rules are not loaded, and the society's own resolutions are the only source of rules |

A building with 4 or more apartments may also fall under the Apartment Act 2010 even if it is a registered society. Ask your
advocate which regime governs before choosing `UP_REG_SOC`.

## 24. Testing & CI

### Layout

* `test/test_*.py` — **122 files, 1,599 `def test_` functions** (parametrised cases expand the count at run time).
* `test/conftest.py` — puts the repo root on `sys.path`, resets the in-memory
  `FakeDB` around every test, and provides fixtures such as `patched_db`,
  `grant_society_admin` and `revoke_role` that mirror `database/seed.py`'s RBAC
  grants.
* `test/fake_db.py` — a small in-memory database used by the hermetic suite.
* `test/live_db_gate.py` — decides whether a live suite may run.
* `test/*_fixtures.py` — loan and resolution fixtures.

Two kinds of test:

| Kind | Gate | Needs |
|---|---|---|
| Hermetic | default | nothing; no database, no network |
| Live (`postgres_integration` marker, 22 uses, plus the `*_live.py` suites that skip without a database) | `ESTATEHUB_LIVE_TESTS=1` | a real PostgreSQL 16 loaded from `database/estatehub.sql` and seeded, plus `SECRET_VAULT_KEY` |

There is no `pytest.ini`/`pyproject.toml`; run pytest from the repository root.

**Status observed on 15 Nov 2026** (Python 3.13 virtualenv, PostgreSQL 16):

```
hermetic:       1423 passed, 528 skipped, 169 deselected
full + live:    2117 passed, 3 skipped
```

Live runs used a fresh database seeded with `database/migrate.py --seed` and
`ESTATEHUB_LIVE_TESTS=1`; run them against a fresh database each time (O2 in §19).
Re-run the commands below before quoting a number; this is a snapshot, not a guarantee.

```bash
# Hermetic suite exactly as CI runs it (DB env vars explicitly removed)
env -u PGHOST -u PGDATABASE -u PGUSER -u PGPASSWORD -u DATABASE_URL \
  python -m pytest -q test -m "not postgres_integration"

# Full suite against a local, seeded database
export PGHOST=localhost PGDATABASE=estatehub PGUSER=estatehub PGPASSWORD=estatehub
export ESTATEHUB_LIVE_TESTS=1
export SECRET_VAULT_KEY="$(python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
python -m pytest -q test
```

### CI (`.github/workflows/tests.yml`)

Every push and pull request runs three jobs:

1. **hermetic** — Python 3.12, `pip install -r requirements.txt`, the DB-less
   suite, `scripts/check_callback_guards.py` and
   `scripts/inventory_endpoints.py --check`.
2. **postgres** — a PostgreSQL 16 service, schema loaded with
   `psql -v ON_ERROR_STOP=1`, demo seed run with a throwaway vault key, then
   **every** test (live suites included).
3. **security-scans** — `pip-audit --strict` with an explicit, documented
   ignore-list for the pinned Flask/Werkzeug/Dash stack, `bandit -lll -iii` over
   `app`, `database` and `scripts`, and gitleaks.

The ignore-list in the workflow is intentional: any **new** known-vulnerable pin
fails the push. Removing an id requires upgrading the package, and the comment
says to record it in `docs/`.

### Other checks in `scripts/`

| Script | What it enforces | In CI? |
|---|---|---|
| `check_callback_guards.py` | Every Dash callback has `@require_session` except a reviewed allowlist | yes |
| `inventory_endpoints.py --check` | Every Flask route and server callback appears in `docs/authz_manifest.json` with a classification | yes |
| `build_scheme_sql.py --check` | The generated scheme block in `estatehub.sql` matches `schemes/*.toml` | no (run locally/pre-commit) |
| `check_save_handlers.py` | Save handlers' keys against the schema/entity metadata | no |
| `release_check.py gate/status/worklist` | Phase-5 assurance gates and what may be claimed | operator/CI gate |

On 15 Nov 2026 `check_callback_guards.py` exits 0 (55 files),
`inventory_endpoints.py --check` exits 0 (351 endpoints, 126 unclassified legacy) and
`build_scheme_sql.py --check` reports the scheme block up to date. `bandit` and
`pip-audit` were not re-run on that date.

`docs/endpoint_inventory.md` is generated by `inventory_endpoints.py --write`;
do not hand-edit it. The reviewed classifications live in
`docs/authz_manifest.json`, where new endpoints are added as `unclassified` so a
human must classify them.

---

## 25. Scheduled jobs, key management & operations

### Scheduled jobs (`python scripts/run_job.py <job>`)

Each run writes one `job_runs` row (start, finish, `ok`/`failed`, detail, error).
A failure alerts every platform master by push and exits non-zero so the host's
scheduler also flags it. Jobs refuse to run as the database owner or a superuser
unless `JOB_ALLOW_OWNER_LOGIN=1` (development only).

| Job | Recommended cadence | What it does |
|---|---|---|
| `anchors` | daily, e.g. `0 21 * * *` UTC (02:30 IST) | Anchors every society's ledger chain (`method='scheduled'`) and verifies every anchor signature; a chain that does not verify is never anchored and the job fails. |
| `patrol` | hourly | Marks missed patrol scans and assigns new patrols. |
| `ratification` | daily | Expires overdue ratifications and ratification items (`fn_expire_overdue_ratifications`), returning rules to the layer beneath and raising a compliance flag. |
| `expiry` | daily | Ends adviser appointments past their term and expires stale eSign requests. |
| `watchdog` | hourly | Alerts masters when `anchors`/`ratification`/`expiry` has no successful run in 26 hours or `patrol` in 2.5 hours — this is what catches a scheduler that never fired. |

**Trigger.** A Cloudflare Worker (`cloudflare/cron-worker`) fires at minute 30 of every
hour UTC, which is on the IST hour, and calls `POST /internal/cron/tick` with
`Authorization: Bearer $CRON_SECRET`. The web app answers `202` and runs
`scripts/run_job.py tick` in a child process: `patrol` and `watchdog` every hour, plus
`billing`, `anchors`, `ratification`, `expiry` and `compliance` in the 02:00 IST run.
The cadences in the table above are the intent; this tick is what runs them.

| Answer | Meaning |
|---|---|
| `202` | Run started; results are in `job_runs` |
| `409` | A run is still going (one older than 50 minutes is stopped and replaced) |
| `401` | Wrong or missing secret |
| `503` | `CRON_SECRET` or `JOB_DATABASE_URL` is not set |

The Worker tries three times, 30 seconds apart, then marks the run failed in the
Cloudflare dashboard. If the 02:00 IST call never gets through, the daily jobs wait for
the next night; run one by hand with `python scripts/run_job.py <job>`.

The child process connects with `JOB_DATABASE_URL` (`estatehub_login`, in the role
`estatehub_app`), not the owner. See [`docs/CLOUDFLARE_R2_SETUP.md`](docs/CLOUDFLARE_R2_SETUP.md)
for setup and [`docs/SCHEDULER.md`](docs/SCHEDULER.md) for the login and run log.

### In-process threads

Besides the `run_job.py` jobs, `app/services/scheduler.py::init_scheduler()` starts three
daemon threads when the web app boots (skipped when `TESTING` is set and in the Werkzeug
reloader's parent process): `poll-scheduler` (expires polls and sends "ending soon"
reminders), `retention-sweep` (daily, see O1) and `poll-redis-listener`. With several
gunicorn workers each worker starts its own copy.

### Database roles

```bash
python database/app_role.py --apply
```

Creates the restricted `estatehub_app` login. It cannot truncate, create
triggers, delete or update ledger lines (except the two bank-reconciliation
flags), alter audit/lock rows, or call `fn_rebuild_ledger_chain`. Deploy the web
app (and the scheduled jobs) as this login; keep owner credentials off those
hosts. A separate key-rotation login is created for `scripts/rotate_vault_key.py`.

### Signing keys and rotation

* Four per-society HMAC keys (`SIGNING_QR`, `SIGNING_NOC`, `SIGNING_AGREEMENT`,
  `SIGNING_LEDGER`) live wrapped in `society_signing_keys`.
* `SECRET_VAULT_KEY` can hold several comma-separated Fernet keys: the first
  wraps new material, all listed keys can unwrap (rotation window).
* Rotation is an **operator-machine** action, never a web-host action:

```bash
# once: record the master verifier and vault fingerprint
python scripts/rotate_vault_key.py init
# generate a new vault key, re-wrap every society key, write a sealed recovery file
python scripts/rotate_vault_key.py rotate
# print the vault key from a sealed recovery file
python scripts/rotate_vault_key.py recover FILE
```

Put the new key in the host `.env`, restart, verify, then destroy the old key.
`SECRET_MASTER_KEY` must stay outside `.env` and the database.

### Ledger anchors

```bash
python scripts/anchor_ledgers.py            # anchor every society
python scripts/anchor_ledgers.py --verify   # also verify every stored signature
```

Run it on a schedule from a host that holds `SECRET_VAULT_KEY` and is **not** the
database host. A chain that does not verify is never anchored; the exit status is
non-zero if any society fails or any signature is bad.

### Assurance and release gate

```bash
python scripts/release_check.py status      # where 5.1–5.3 stand; what may be claimed
python scripts/release_check.py gate v2026.11.0 --max-age 30
python scripts/release_check.py worklist    # rules/decision types with no opinion
```

`status` exits 0 only when the external review, advocate opinions and penetration
test records are complete. Until then the product's own label is *"Provisional:
independent assurance incomplete"*. Do not use "audit-grade" before the gate
passes. Marking an opinion `disputes` does not cover a rule.

### Retention and privacy operations

`app/services/retention_engine.py` is called once a day by the in-process retention loop
and is meant to sweep each society's `retention_rules` (default 5 years, configurable), but
the function is currently a placeholder that purges and reports nothing (§19, O1).
`app/services/dpdp_service.py` enforces the 48-hour erasure notice and refuses
erasure while `fn_erasure_blockers` reports a blocker; erasure blanks the
person's profile and never touches ledger rows. Breach and rights requests stay
in `breach_register` and `rights_requests`.

### Backups and evidence

Back up PostgreSQL and keep a copy of signed anchor certificates and the
`job_runs` log off the database host. A database dump alone yields only
vault-wrapped signing keys — the vault key is what makes them usable, so treat
its custody as a separate operational duty.

## Appendix. Implementation plan — where it stands

These are the stage and task notes from the plan of record, kept because the
compliance tables above cite them. They are not a claim that every task is done;
open items are stated as open.

### Stage 2 compliance changes (UP Apartment Act 2010 / Model Bye-Laws 2011, gazette numbering)

- **Weighted polls.** `polls.vote_basis = 'undivided_interest'` weights each vote by the flat's percentage (bye-law 8, Act s.12(1)(f)); quorum is 30% of owners (bye-law 9) and the majority is 51% of all eligible votes (bye-law 2(e)); both come from `poll_quorum_pct` / `poll_majority_pct`. Weights live in a per-choice tally so the ballot stays secret. An online poll is never a General Body resolution (bye-law 10: votes are cast in person) - results say so.
- **Owner loans** need a passed General Body "Approve owner loan" resolution, a stated purpose and a repayment date within `owner_loan_max_term_days` (`owner_loan_resolution_mode = linked`, the UP default; `text` restores free-text references). The mode and the term limit are engine policy, not statute.
- **s.20(2)**: `fn_s20_recovery_candidates` lists flats with common expenses unpaid beyond `s20_recovery_months`. **s.23(2)**: `fn_issue_purchaser_statement` freezes the unpaid-assessment figure on the transfer.
- **Audit gate**: a statement cannot be recorded as published without an auditor and a sign-off date on or before publication.
- Citation fix: the reserve appropriation provision is bye-law 46(c). The Corpus Fund's RERA citations in this README were not found in the UP Act or bye-laws and should be read as unverified.
- Not yet built: cheque co-signatories (bye-law 49(1)), interest-rate resolution, investment limits (bye-law 47), borrowing approval (46(d)), daily cashbook signature (25(f)), s.18(2) tenant liability. Bye-law 35 (assessment on "value of the unit") versus s.18(1) (undivided interest) needs an advocate's view.

---

### Phase 0 — recorded answers (24 Oct 2026)

- **Wizard steps:** keep all steps; labels only (task 0.1).
- **Cash-in-Hand leg:** deferred; stays in risks.
- **Interest wording:** "Simple Interest - Bye-law 46(a) - Rate <rate> via Resolution by GBM" (task 1.9).
- **Approval ladder:** optional with UI; default ₹20,000 (bye-law 49) for Secretary/Treasurer, unlimited for Committee and General Body (task 2.5).
- **Scheduler and keys:** Render Cron Jobs; four keys per society; `SECRET_VAULT_KEY` in the Render environment group; `SECRET_MASTER_KEY` held offline (tasks 1.2–1.4, 4.5). Dropped: news feature and monthly bill job.
- **Advisers and retention:** Treasurer/Auditor files advocate opinions and CA sign-offs; 5-year default retention (tasks 0.3, 0.4, 2.7, 4.4).

Provisional figures needing an opinion: 2/3 policy and 1/2 resolution majorities, cash ceiling, bye-law 46(d) depreciation-fund label, bye-law 7 year basis, poll majority basis (task 0.2). Retention default 5 years, configurable per society, subject to CA confirmation on longer periods required by any applicable Act (task 0.4).

### Phase 3 (auditor and CA experience) — status

Done: 3.1/3.2 signed stored auditor checks and tie-out report, 3.8 source-document guard and voucher numbers, 3.4 Decimal money policy (`database/money.py`: paisa for ledgers, whole rupee for TDS; floats only at JSON/Excel display boundaries and for rule parameters and vote weights).

Open, needs CA sign-off before building: 3.3 schedule-format statements and notes, 3.5 depreciation by Act version / apportionment / brought-forward losses, 3.6 TDS challan reconciliation and quarterly statements, 3.7 GST books-to-return reconciliation, 3.9 Form 26AS/AIS comparison.

---

### Phase 1 leftovers (Plan v3, tasks 1.5, 1.8, 1.9)

- **1.5 Disputed / under-protest bills.** `receivable_disputes` (append-only), `fn_raise_receivable_dispute`, `fn_decide_receivable_dispute`, service `app/services/receivable_dispute_service.py`. While a dispute is open the bill accrues **no interest** and is **not in default** (overdue, bye-law 7 arrears, s.22 six-month test, apartment list); it stays outstanding in the books. The hold is dated, so a past "as at" test sees the bill as it stood that day. Deciding: *dismissed* or *withdrawn* ends the hold and the held months' interest catches up on the next run; *upheld* reverses the bill's accrual journals through `fn_post_reversal_journal` and cancels it.
  - Limits: the hold covers the whole unpaid bill, not part of it. A part-paid bill can be held but not upheld (that needs a refund, posted separately by reversing the payment). Interest for the held period is charged on dismissal; a waiver goes through the ratification register as an `interest_waiver`. **[Verify with the advocate]** whether held-period interest is chargeable after a dismissal.
  - Screen: Governance, *Meetings & Resolutions*, section **Disputed bills** (`app/dash_apps/callbacks/dispute_callbacks.py`). Shown only to the administrator and serving office-bearers, because the register names flats and owners.
- **1.8 Sec 44AB flag.** `fn_tax_audit_flag` was already built; it is now shown as a prompt on the UP compliance card from 80% of the limit, and covered by tests. The thresholds remain provisional until the CA confirms them.
- **1.9 Interest wording.** Covered by tests: the wording, and no interest without a resolved rate and resolution number.
- **1.6 GST exemption authority on bills and receipts.** Fixed and completed. The receipt's authority lookup read columns from `societies` that live in `society_compliance_settings`; the error was swallowed, so no authority ever printed. Now one function, `fn_gst_exemption_authority`, gives the wording (resolution, opinion, **who gave it**: new column `fund_gst_exempt_opinion_by`, required with the other two). The billing run copies it onto each exempt sinking/repair line (`receivables.gst_exempt_authority`, shown on the bill's profile, not as a list column) and refuses to issue bills if the funds are exempt but no authority is on file. The settings screen's save path now writes and checks the three fields (it wrote none, so switching the exemption on from the UI could only fail on the constraint). The printed "invoice" is the bill's detail view: bills have no print of their own.
- **1.7 Proportionate ITC reversal (Rule 42 CGST Rules). PROVISIONAL, awaiting the CA.** `fn_itc_rule42` (C1 = T-(T1+T2+T3); C2 = C1-T4; D1 = E/F x C2; D2 = non-business % x C2; reverse D1+D2; each rounded to the paisa once), `itc_reversal_register` (one row per tax head and month, plus the Rule 42(2) annual true-up against what the months reversed), service `app/services/itc_reversal_service.py`. The books hold no purchase-side input-credit ledger, so T, T1-T4, E and F are entered with their source. A draft can be computed any time; it can be **posted only after the administrator records the CA's confirmation (name, reference, date) and the two accounts the CA chose** for the Dr/Cr journal. A posted row is never edited: it is reversed and recomputed. Interest on a short reversal is not computed.
  - **Open:** the plan's done-when needs the **CA's own worked example** to reproduce to the paisa. Tests use the worked example in the GST circular at cewacor.nic.in instead; add the CA's figures to `test_ca_worked_example` (currently skipped). Also for the CA: the E and F definitions (deemed exempt supplies, unclassified turnover), whether the non-business 5% applies to a society, and the rounding rule.
  - Screen: Governance, *TDS & GST Rates* tab, section **ITC reversal for exempt supplies (Rule 42)** (`app/dash_apps/callbacks/itc_callbacks.py`). A banner says **PROVISIONAL** until the CA's confirmation is recorded. The administrator records the CA's confirmation, the two journal accounts and the non-business %; the administrator or a serving office-bearer works out drafts, posts, reverses (with a reason) or discards them; the register shows every step and its basis, and downloads as CSV for the CA. Drawn only for people who may act.
- **1.11 NOC and Security Salaries lists.** Confirmed by building the lists' column metadata and running their loaders against a seeded database (the running app was not opened in a browser, so please glance at both lists as admin): the *Security Salaries Due/Paid* and *Vendor Payables Due* cards sum payables by role and status but opened the payables list with no role, which the loader answers with an empty list on purpose; they now pass the same filter as their totals. The payables list showed *Shift Fraction* and *Mode* columns that `fn_payables_named` never returned (always blank); it now returns them. The NOC list showed *Revoked At* (never selected, always blank) and *Revoked By* (a raw user id); the first is now selected and the second hidden from the list. Four entities showed a label twice (vendors PAN and GSTIN, receivables and assets Account, societies Gate Logic); computed fields no longer duplicate a column already shown. Other lists also have columns their loaders never fill; that wider clean-up is not part of 1.11.
- **CI (historical).** At the time of that plan pass, the Postgres job passed on a fresh database and the DB-less job passed; stale tests were brought into line with earlier deliberate changes and `database/migrations/` is allowed by the single-SQL-file guard (each migration may only create what `estatehub.sql` also defines). Re-run the suites for the current state; §24 records the green snapshot taken for this revision.


---

*EstateHub — Built for societies that mean business.*
