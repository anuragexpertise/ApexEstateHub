# Historical Upload: Action Plan

**Project:** ApexEstateHub (Dash/Flask, Aiven Postgres, JWT auth, hosted on Render)
**Feature:** Pre-activation historical transaction import, matching, review and posting, driven by xlsx templates
**Status:** Planning. Source analysis was produced by Nemotron; every file path, line number and function name below must be verified against the repo in Phase 0 before coding.

---

## 1. Goal

When `calc_start_date` and `brought_forward_date` (BF date) differ, the society must supply the transactions between the two dates **before Agreement finalisation**. The flow:

1. Admin uploads bank statements via an xlsx template, paired with the signed PDF statement.
2. The system auto-matches and de-duplicates the lines.
3. Admin reviews fuzzy matches and assigns counter accounts in the wizard.
4. Hard controls block sealing of the annexes until coverage, tie-out and review are complete.
5. Reviewed lines post as balanced journals **inside `fn_activate_society()`**, in the same transaction as the state flip.

## 2. Why it does not work today

| # | Finding | Location (verify) |
|---|---|---|
| 1 | Ledger guard rejects inserts into `receipts`, `expenses`, `transactions` unless `onboarding_state = 'active'` | `fn_trg_onboarding_guard()`, `database/estatehub.sql` ~L4563 |
| 2 | Activation seeds `brought_forward`, flips state, anchors the chain, and posts no transactions | `fn_activate_society()` ~L16583 |
| 3 | Bulk Reconcile only matches existing receipts/expenses, and `setup_guard.py` holds the admin on the Onboarding Hub | `bank_reconcile_callbacks.py`, `setup_guard.py` |
| 4 | `bank_statement_lines` has **no onboarding guard**, so it can be the staging table | schema |
| 5 | Entry validation refuses dates earlier than `calc_start_date` | `drilldown_callbacks.py` ~L4562, L4798 |
| 6 | `post_unmatched_bank_lines()` guesses the counter account (first `%Expense%`/`%Income%` match) | `_resolve_account_id` |

## 3. Design decisions

### D1. Date rule (BF step of the wizard)

| Condition | Action |
|---|---|
| `bf_as_on == calc_start_date` | No gap. Current flow unchanged. |
| `bf_as_on > calc_start_date` | Historical import must cover `[calc_start_date, bf_as_on)` before sealing. |
| `bf_as_on < calc_start_date` | Move `calc_start_date` back to `bf_as_on`, with a visible warning and confirmation. |

**Accounting rule (critical):** statements compute `BF(FY) + sum(transactions in FY)`. The seeded BF must be the **opening balance at `calc_start_date`**. The user's BF date becomes a **closing control date**, a tie-out target and never a second seeded BF. Otherwise movements are double-counted.

> Open question for Anurag: does the society currently enter the BF figure as of the BF date? If so, the wizard must derive the opening at `calc_start_date` as `BF_closing - sum(history)`, or ask for the opening directly. Decide this before Phase 2 (see Section 8).

### D2. Staging, not posting
Lines go to `bank_statement_lines` (plus new columns) before activation. Nothing touches the ledger until activation.

### D3. Posting happens only in `fn_activate_society()`
Same transaction, after the state flip. Any failure rolls back the whole activation, so the society is never half-activated.

### D4. Phase scoping
- **Phase 1 (build now):** journals only. Apartment-wise allocation is lost, and arrears at period end still come from the existing Apt-Arrears upload.
- **Phase 2 (later, optional):** historical receipts/expenses workbook created via `fn_save_receipt` / `fn_save_expense`. Expense approvals above threshold need resolution references.

## 4. Phased plan

### Phase 0: Verification and decisions (0.5 to 1 day)
- [ ] Confirm each referenced function, line and file exists in `github.com/anuragexpertise/ApexEstateHub`; correct this document where it differs.
- [ ] Read `fn_activate_society()`, `fn_trg_onboarding_guard()`, the ledger seq/hash/prev trigger, and `post_unmatched_bank_lines()` end to end.
- [ ] Decide the BF semantics question in D1.
- [ ] Decide the ledger-hash question: does the trigger allow inserts with back-dated `txn_date` in strict chronological order only? Posting must be sorted by `txn_date, line id`.
- [ ] Confirm the cash-account model: is there a cash `bank_acc_id`, or is cash a separate account type?
- [ ] Decide max batch size (proposed: 2,000 rows per bank account per batch).
- [ ] Capture the current test baseline (`pytest`) so regressions are visible.

**Exit:** a short list of confirmed facts and answered open questions appended to this file.

### Phase 1: Database layer (1 to 2 days)
Create a numbered migration (do not hand-edit only `estatehub.sql`; keep the migration and the base schema in sync).

- [ ] `bank_statement_lines`: add `counter_acc_id`, `review_status` (`pending | auto_matched | fuzzy_candidate | accepted | rejected | assigned`), `batch_id`, `source` (`bank | cash`), `onboarding_history boolean default false`, `posted_txn_id` (nullable, for idempotency).
- [ ] New table `onboarding_history_batches`: `batch_id`, `society_id`, `bank_acc_id`, `period_from`, `period_to`, `opening_balance`, `closing_balance`, `row_count`, `file_sha256`, `status`, `uploaded_by`, `uploaded_at`.
- [ ] Unique index on `(society_id, bank_acc_id, txn_date, amount, reference_no)` for duplicate prevention, or a computed `line_hash` column.
- [ ] Apply multi-tenant/RLS conventions already used by sibling tables (copy from `bank_statement_lines`).
- [ ] SQL function `fn_history_coverage(society_id)` returning gaps per bank account, used by both Python controls and `fn_activate_society()`.
- [ ] SQL function `fn_history_tie_out(society_id)` returning opening + credits - debits vs closing per account.
- [ ] Test migration against a **Neon branch** (create a branch from production, never test on the main branch).

**Exit:** migration applies and rolls back cleanly on a Neon branch; functions return expected results on seed data.

### Phase 2: Template (1 day)
`build_history_statement_template()` in `xlsx_templates.py`, extending `TEMPLATE_COLUMNS` (`txn_date, description, debit, credit, reference_no, balance`).

| Sheet | Content |
|---|---|
| `Header` | `bank_acc_id`, `period_from`, `period_to`, `opening_balance`, `closing_balance` |
| `Transactions` | existing columns plus `counter_acc_id` (dropdown from Accounts sheet) |
| `Accounts` | society chart of accounts, locked and grey like the BF statement template |
| `Cash` | same columns as Transactions, `mode='cash'` |
| `Instructions` | rules: one file per bank account per batch, date format, debit/credit sign convention |

- [ ] Data validation on `counter_acc_id`, dates and numerics.
- [ ] Pre-fill `Header` from the wizard (account, period range of the gap).
- [ ] Template version stamp so the parser can reject outdated templates.

### Phase 3: Import service (2 to 3 days)
New `history_import_service.py`.

- [ ] Parse with openpyxl (read-only mode), strict schema validation, row-level error report returned as a downloadable xlsx.
- [ ] Validations: header present, `bank_acc_id` belongs to the society, dates within `[calc_start_date, bf_as_on)`, not both debit and credit on one row, balance continuity (opening + credits - debits = running balance = closing), batch size limit.
- [ ] Duplicate detection (same hash within the batch and against existing staged lines).
- [ ] Reuse the `paired_intake.py` pattern: signed PDF statement paired to the xlsx, SHA-256 evidence filing.
- [ ] Bulk insert in one transaction (`execute_values` or `COPY`); on Aiven keep batches modest and wrap in a single transaction to respect pooler behaviour.
- [ ] Auto-match: exact matches (date + amount + reference) get `auto_matched`; fuzzy candidates (same amount within +/-7 days, reuse `DATE_WINDOW_FUZZY`) get `fuzzy_candidate`.
- [ ] Do not log full rows (financial data) at INFO level.

### Phase 4: Wizard UI (3 to 4 days)
Files: `setup_wizard.py`, `onboarding_wizard_callbacks.py`.

- [ ] BF step shows the gap computed from D1 and, when a gap exists, the "Historical Import" panel.
- [ ] Per-bank-account cards: download template, upload xlsx + PDF, batch status, coverage bar.
- [ ] Review grid (Dash `dash_table` or AG Grid): filters by status, per-row actions Accept match / Reject / Assign `counter_acc_id`; bulk-accept for exact matches.
- [ ] Tie-out summary per account (opening, credits, debits, closing, difference).
- [ ] Step validator blocks "Next" while controls fail.
- [ ] Callbacks must go through the existing JWT-authenticated Flask endpoints; verify that society id comes from the token, never from client input.
- [ ] Allow re-upload and replacement of a batch before sealing (supersede, not delete, for audit).

### Phase 5: Annex C gate (1 to 2 days)
In `bf_controls.py` and `_annex_c()`, following the existing `three_controls` pattern. Add three blocking controls:

| Control | Passes when |
|---|---|
| `history_coverage` | staged batches cover the full gap for every bank account, with no date holes |
| `history_tie_out` | BF opening + sum(staged movements) = closing control at `bf_date`, per account |
| `history_reviewed` | zero lines unmatched-and-unassigned |

- [ ] `seal_annexes()` (`onboarding_service.py` ~L2150) already refuses while Annex C controls block; confirm the new controls flow through it.
- [ ] Define tolerance: tie-out difference must be exactly 0.00.
- [ ] Re-check coverage in SQL inside `fn_activate_society()` as defence in depth.

### Phase 6: Posting at activation (2 to 3 days, highest risk)
Inside `fn_activate_society()` after the state flip, same transaction:

1. Post each reviewed line ordered by `txn_date, line id` as a balanced journal (Dr bank / Cr counter, or reverse), with `source_table='bank_statement_lines'`.
2. Reuse the claim-CTE pattern from `post_unmatched_bank_lines()` so a line can never post twice (`posted_txn_id` null check plus row lock).
3. Seed `brought_forward` for **each FY spanned** (closing of FY25 becomes opening of FY26).
4. Existing anchor step runs last so the hash chain covers history.
5. Assert at the end: ledger bank balance at `bf_date` equals the control closing for every account; otherwise raise and roll back.

- [ ] Cash lines post against the cash account.
- [ ] Lines marked `rejected` or matched to an existing record never post.
- [ ] Performance test with 10k+ lines on a Neon branch; check statement timeout and compute-unit limits.

### Phase 7: Tests (2 days, parallel with phases 3 to 6)
Mirror `test_paired_intake.py` and `test_bf_end_to_end.py`.

- [ ] Unit: template build/parse, date-rule branches, duplicate detection, fuzzy window, continuity check.
- [ ] Control tests: each of the three controls passing and failing.
- [ ] Live activation test: stage, review, seal, activate, assert journals balance, per-FY BF seeded, hash chain valid, tie-out matches.
- [ ] Negative tests: activation with a gap fails and rolls back fully; double activation does not double-post; cross-society access is rejected.
- [ ] Concurrency: two admins editing the review grid.

### Phase 8: Rollout (1 day)
- [ ] Run the migration on a Neon branch copy of production first, then on main.
- [ ] Feature flag (`HISTORY_IMPORT_ENABLED`) so societies already mid-onboarding are not disrupted.
- [ ] Societies with `calc_start_date == bf_as_on` see no change.
- [ ] Short admin guide: how to fill the template, what the three controls mean.
- [ ] Deploy to Render after the full test suite passes.

## 5. Estimated effort
About 13 to 20 working days for Phase 1 scope, as one developer. Phase 6 and the BF semantics decision carry the most uncertainty.

## 6. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Double-counting BF (D1) | Seed opening only at `calc_start_date`; BF date is control-only; assert tie-out at activation |
| Hash chain broken by back-dated inserts | Post strictly in chronological order; verify chain in the live test |
| Activation timeout on large histories | Batch sizes, bulk inserts, test on Neon branch with realistic volume |
| Wrong counter accounts from admins | Mandatory `counter_acc_id`, dropdown from locked chart, `history_reviewed` control |
| Cash movements missing | `Cash` sheet; tie-out exposes gaps |
| Phase 1 loses apartment-wise allocation | Documented limitation; arrears from Apt-Arrears upload; Phase 2 if needed |
| Document line numbers are stale or wrong | Phase 0 verification |

## 7. Files touched

`database/estatehub.sql` plus a new migration · `xlsx_templates.py` · new `history_import_service.py` · `bf_controls.py` · `onboarding_service.py` · `setup_wizard.py` · `onboarding_wizard_callbacks.py` · `bank_reconcile_callbacks.py` (reuse only) · new tests alongside `test_paired_intake.py` and `test_bf_end_to_end.py`, plus a live activation test.

## 8. Open questions (answer before Phase 2)

1. Does the existing BF entry represent the balance at the BF date or at `calc_start_date`? (Drives D1.)- Answer. existing BF entry represent the balance at the BF date. Ask for Brought forwards at Calc_Start_date
2. Is cash tracked as a bank-style account or a separate type?. Answer bank-style
3. Maximum expected history length per society (months/years, rows)?. Unlimited. Add note that the software is not ressposible for accuracy of entries before BF date (ie calc_start_date < BF date)
4. Should `bf_as_on < calc_start_date` auto-move `calc_start_date` or require explicit admin confirmation? (Recommended: explicit confirmation.). Answer -Yes with explict confirmation
5. Are Phase 2 receipts/expenses needed for any current society, or is journals-only acceptable?. Answer - eceipts/expenses needed

## 9. Definition of done

- A society with a gap cannot seal annexes or activate until all three controls pass.
- After activation, ledger bank balance at the BF date equals the signed statement closing, per account.
- Hash chain verifies end to end; no line posted twice; all tests green; rollout run on a Neon branch first.

---

## Implementation status (Phase 0–6 code landed)

**Phase 0 findings (verified against code, superseding some assumptions above):**
- `bank_statement_lines` has **no** onboarding guard — it is the staging table; posting happens inside `fn_activate_society` after the state flip, in one transaction.
- The ledger hash-chain trigger assigns `ledger_seq`/`ledger_hash`/`prev_ledger_hash` on insert, so chronological posting at activation keeps the chain intact and the existing anchor step covers history.
- Statements read `BF(financial_year) + Σ FY transactions`, so history journals and a closing-balance BF in the same FY would double-count. Implemented semantics: BF grid = opening balances **at `calc_start_date`**; the user's BF date is the separate **control date** (`history_to_date` in the draft, set in the Historical Import panel). Activation seeds BF openings for each fully-covered later FY from `BF(prev) + Σ prev-FY transactions`.
- Duplicate protection is service-level (per-society line hash across active batches), not a DB unique index, so legitimately identical twin payments cannot collide; re-uploading the same account+period supersedes the old batch.
- The date rule in the step validator is enforced when a control date is declared (or the wizard sends the confirmation flag); `bf_as_on < calc_start_date` needs the explicit panel confirmation checkbox.
- Phase 2-lite: `entry_type`/`entity_role`/`entity_ref` are captured in the template, resolved to `entity_id` at staging (bad flat/vendor fails the upload), and preserved on the journal legs at activation. Creating real receipt/expense documents inside activation is deferred: `fn_verify_*` return policy error strings and expense approvals above threshold are enforced in Python, so blind save+verify inside `fn_activate_society` is unsafe. Journals carry the allocation in the meantime.

**IST/date audit:** all new code follows the codebase convention — `today_ist()`/`Asia/Kolkata` DB session, `YYYY-MM-DD` pickers, calendar-date parsing of statement cells (ISO and d-m-Y/d/m/Y accepted, as in the existing bank parser); no naive `date.today()`/`datetime.now()` was introduced.

**Shipped:** `onboarding_history_batches` + line columns (`database/estatehub.sql`, the only .sql file in the repo); `fn_history_tie_out`/`fn_history_gap_clear`/`fn_post_historical_journals`; activation gate + posting + per-FY seeding + tie-out assertion; `xlsx_templates.build_history_statement_template`; `app/services/history_import_service.py`; three blocking Annex C controls (`history_coverage`, `history_tie_out`, `history_reviewed`); wizard Historical Import panel + review grid; `HISTORY_IMPORT_ENABLED` flag. Tests: `test/test_history_import.py` (17 tests) plus the onboarding/BF/annex regression set (365 tests) green. New callbacks classified `legacy-gated` in `docs/authz_manifest.json`.

**Pending before production use:** bring the target database to estatehub.sql (reset, or `alter_database.py --upsert`, which generates the upgrade from estatehub.sql in memory) and run the live activation test (seed society with a gap, sign agreement, activate, verify ledger + hash chain + FY seeding) on a branch database — this was not run against the configured production DB.
