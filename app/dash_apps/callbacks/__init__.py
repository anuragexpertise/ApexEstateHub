# ============================================================
# app/dash_apps/callbacks/__init__.py
# ============================================================
# Changes vs previous version:
#   - Print / Save as PDF / Email for every document card is one factory
#     (document_actions_callbacks); the per-card modules were removed.
#   - admin_callbacks (step 11) fully pruned — validate_qr_code_admin
#     moved to qr_callbacks.py's validate_manual_qr_scoped; remaining
#     callbacks (update_society_count, update_recent_societies,
#     enroll_member) had no matching layout IDs and were removed.
# ============================================================

def register_callbacks(app):
    if getattr(app, "_callbacks_registered", False):
        print("📋 Callbacks already registered — skipping")
        return
    app._callbacks_registered = True
    app._failed_callbacks = []

    print("📋 Registering callbacks...")

    import importlib
    import pathlib

    # Define the intended order of callback registrations
    CALLBACK_MODULES = [
        "shell_callbacks",            # 1. Shell FIRST
        "login_callbacks",            # 2. Login
        "portal_callbacks",           # 2b. Owner / Admin portal choice and switch for office-bearers
        "leave_callbacks",            # 2c. Avatar menu: In office / On leave for committee bearers
        "drilldown_callbacks",        # 3. Drilldown
        "patrol_map_callbacks",       
        "card_catalogue_callbacks",   # 4. Card catalogue
        "onboarding_wizard_callbacks",# 4b. Setup Wizard callbacks (onboarding review): nav, step save, review
        "customize_callbacks",        # 5. Customize
        "qr_callbacks",               # 6. QR gate pass
        "security_callbacks",         # 6b. Security gate-alert
        "camera_callbacks",           # 7. Camera capture
        "customize_kpi_callbacks",    # 8. KPI Inspector
        "list_inspector_callbacks",   # 8b. List Inspector
        "form_inspector_callbacks",   
        # "setup_wizard_callbacks",     # 9. Setup Wizard — merged into Onboarding Hub (onboarding_service.submit_setup_draft / onboarding_callbacks)
        "document_actions_callbacks", # 10a. Print / Save as PDF / Email for every printable document (+ shared e-mail dialog)
        "onboarding_callbacks",       # 10b2. Onboarding Hub (plan v5): seat committee, annexes, sign
        "adviser_portal_callbacks",   # 10b4. adviser portal: masked, logged ledger export
        "privacy_callbacks",          # 10b3. DPDP privacy notice gate + rights register
        "ratification_callbacks",     # 10d. To-ratify register + rule-application register
        "dispute_callbacks",          # 10e. Disputed / under-protest bills (task 1.5)
        "itc_callbacks",              # 10f. ITC reversal register (task 1.7)
        "signature_callbacks",        # 10c. Sign / Decline panel (NOC, agreements, resolutions...)
        "admin_callbacks",            # 11. Admin callbacks
        "form_autofill_callbacks",    # 12. Form autofill
        "fund_management_callbacks",     # 13f. Fund Management (admin only)
        "up_compliance_callbacks",       # 13g. UP AOA Compliance (admin only)
        "master_rules_callbacks",        # 13h. AOA Rule Editor (master only)
        "master_tests_callbacks",        # 13i. Master Tests tab (run test files)
        "team_callbacks",                # 13j2. Team Logins (admin, own society)
        "governance_callbacks",          # 13j. Settings governance tabs (admin, own society)
        "committee_callbacks",           # 13j2. Managing Committee tab (admin, own society)
        "correcting_journal_callbacks",  # 13j2b. Correcting journals (Treasurer prepares, President / Secretary approves)
        "tax_rate_callbacks",            # 13j3. TDS & GST Rates tab (CA / Treasurer / Secretary, own society)
        "adviser_callbacks",             # 13j4. Adviser Decisions tab (fill in: admin / Secretary / Treasurer; approve: Secretary + Treasurer)
        "gst_class_callbacks",           # 13j5. GST Accounts tab (CA / Treasurer / Secretary, own society)
        "documents_callbacks",           # 13j6. Documents tab: issued Agreements and NOCs as PDF, Verify / Verify all (admin, own society)
        "auditor_callbacks",             # 13k. Auditor portal (read-only verification)
        "bulk_enroll_callbacks",      # 14. Bulk Enroll
        "paper_sign_callbacks",       # 14-ps. Paper signing of the bye-laws adoption (Society_bye_laws.xlsx)
        "bank_reconcile_callbacks",   # 14a2. Bank Reconcile
        "cashbook_sign_callbacks",    # 14a3. Cashbook daily sign + cash count
        "assign_to_callbacks",        # 14b. Assign-To
        "concern_bid_callbacks",      # 14c. Concern Bid
        "concern_resolve_callbacks",  # 14c2. Concern Resolve (remark + photo)
        "attendance_proof_callbacks", # 14c3. Attendance proof (location / patrol-NFC tag)
        "invite_to_callbacks",        # 14d. Invite-To
        "drillin_callbacks",          # 14e. Drill-In (and pay dues)
        "channel_callbacks",          # 15. Channel
        "poll_callbacks",             # 16. Poll
        "account_callbacks",          # 17. Account Settings
        "mode_conditional_callbacks", # 18. Mode-conditional
        "qty_stepper_callbacks",      # 19. Quantity stepper
        "qr_reissue_callbacks",       # 21. Re-issue QR
        "visitor_pass_callbacks",     # 22. Owner Visitor Pass
        "op_progress_callbacks",      # 23. Celebration modal + progress bar
        "debug_callbacks",            # 23. KPI audit report (Customize > KPI Inspector); platform operators only (Cap.PLATFORM_SQL_INSPECT)
    ]

    for mod_name in CALLBACK_MODULES:
        full_mod_name = f"app.dash_apps.callbacks.{mod_name}"
        try:
            mod = importlib.import_module(full_mod_name)
            
            # Find and call any function starting with 'register_'
            registered_any = False
            for attr_name in dir(mod):
                if attr_name.startswith("register_") and callable(getattr(mod, attr_name)):
                    getattr(mod, attr_name)(app)
                    registered_any = True
            
            # Some modules (e.g. patrol_map_callbacks) only have module-level clientside_callbacks
            if not registered_any and "register_" not in "".join(dir(mod)):
                pass
                
        except Exception as e:  # noqa: BLE001
            err_msg = f"⚠️ {mod_name} failed: {e}"
            print(err_msg)
            import traceback; traceback.print_exc()  # noqa: I001
            app._failed_callbacks.append({"module": mod_name, "error": str(e)})

    # Startup-time check for unregistered callback modules
    try:
        callbacks_dir = pathlib.Path(__file__).parent
        all_callback_files = [f.stem for f in callbacks_dir.glob("*_callbacks.py")]
        unregistered = set(all_callback_files) - set(CALLBACK_MODULES)
        
        for unreg_mod in unregistered:
            content = (callbacks_dir / f"{unreg_mod}.py").read_text(encoding="utf-8")
            if "def register_" in content:
                print(f"⚠️  WARNING: Module {unreg_mod}.py contains a register_* function but is NOT listed in CALLBACK_MODULES in __init__.py!")
    except Exception as e:  # noqa: BLE001
        print(f"⚠️  WARNING: Could not perform dead-code startup check: {e}")

    print("✅ All callbacks registered")
