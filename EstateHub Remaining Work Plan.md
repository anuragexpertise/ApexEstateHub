# EstateHub Remaining Work Plan

Dec 4, 2026 · @Anurag Gupta

Based on repo commit `2422e1f`. It combines what was verified in the test run with the "not done" notes in todo.txt. Items marked *to verify* have not yet been checked against the current code.

## Phase 1: Finish the test suite (verified)

1. **Export gate and Annex C (10 failing tests).** Needs answers to Q1 and Q2 first. Seven tests are in `test_scenario_j_reserve_appropriation.py` and three in `test_icai_statements.py`. Fix the logic so FYs after the onboarding year are not refused. Seed a sealed Annex C for society 1 if wanted. Add a gate test for a later FY that ties to live arrears.
2. **Full-suite re-run** on a fresh seed to confirm the final count (the last run was cut off).
3. **Stale figures in docs.** Update 470,700 and 1,391,175 in `FINAL_REPORT.md` and `FINAL_REPORT_ICAI4.md`, after confirming the new seed baseline (assets 2,110,025, surplus 410,025) is intended.
4. **Annex A "unverified" rule.** Needs Q3. Either keep it blocking and add a master "verify instruments" workflow, or make it a warning.

## Phase 2: Known defects from earlier reports (to verify)

5. **Seal and lock.** Re-check one-transaction sealing, the freeze on wizard and officer edits after sealing, and the empty-Agreement-row bug.
6. **Revoke button.** Check that Revoke really revokes evidence instead of re-verifying it.
7. **"Complete missing details" button** has a deleted callback (`onb-back-to-committee`).
8. **Operator confirmation.** Should be required always, not only when the environment variable is set.
9. **Wizard validation.**
   - A blank password confirmation is accepted.
   - The apartment-step and funds rules run only at Finalize.
   - `needs_review` is written but never read.
   - A non-integer financial year crashes with a raw database error.
10. **Brought Forward stage.**
    - Roll-up callback crash.
    - Arrears wiped when Next is clicked.
    - Add-row callback and total.
    - Apt-Arrears template columns (`as_on_date`, sheet named for the year).
    - Control-panel position.
    - Stale `save_annex_inputs` test.
11. **Dash console errors.**
    - Overlapping wildcard outputs on `image-preview` and `form-field-hidden`.
    - Unmatched `MATCH` keys on the `onb-seat` and `onb-adv-sign` callbacks.
12. **KPI cards stuck on "Loading…".** Verify the `kpi-card-ids-store` fix in a browser.

## Phase 3: ICAI and accounting (from the ICAI4/5 reviews)

13. **Audit attribution.** Set `app.actor_id` and `app.actor_role` so audit rows are not NULL.
14. **Depreciation posted on the 3280 fund account.** Check whether the reversal migration is applied to the seed or live society.
15. **Vendor MSME screen,** the notes pages with a real Dash tile, and the TDS completeness test.
16. **Role-gating matrix.** Auditor and adviser access is still open.
17. **Single final report** (`FINAL_REPORT_ICAI5.md`) replacing the conflicting ones.

## Phase 4: Features from todo.txt (to verify)

18. **Governance tabs.** Check which are done: RWA Compliance (UP) on master, admin and owner; Rules, Society By-laws and Meetings & Resolutions in admin Settings; the master-only "Edit a catalog entry".
19. **Amendment prompt button** next to Save Catalog Entry, producing SQL with Test, Export and Integrate steps.
20. **Team Logins.** Profile page for the four new roles, their KPI cards in the Enrolled tab, and staff attendance.
21. **eSign.** A real vendor adapter, and the eSign option in `AGREEMENT.md`.
22. **DPDP legal-review flags.** A decision for the advocate.
23. **Onboarding intake templates.** Builder's Declaration, Election Results, CA questionnaire and Account Balances, each with its PDF and SHA evidence. Show the Master-uploaded registration certificate instead of a second upload.
24. **Annexes F–H.** Add a signing UI and build G and H automatically.
25. **Paper-signing code.** Remove the leftover print/sign/scan code.
26. **Operational flows (code review only).** Receipts, expenses, asset sale under GST s.18(6), events and vendor passes, security shifts and patrol, concerns and polls.

## Phase 5: Open decisions

- **Q1:** Should the arrears-tie check use Annex C only for the onboarding FY, and live arrears afterwards?
- **Q2:** Should the seed include a sealed Annex C for society 1?
- **Q3:** Should unverified instruments block Annex A?
- **Q4:** Is the shifted FY2026 seed baseline expected?
- **Q5:** Which Phase 4 items are still wanted, and which were superseded?

**Suggested order:** Phase 1 and the "re-check" items in Phase 2 first, since they can be verified by running the code. The Phase 4 features are the larger work.
