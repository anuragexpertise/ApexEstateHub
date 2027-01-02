# app/utils/i18n.py
"""
EstateHub i18n — English + Hindi string table.

Usage:
    from app.utils.i18n import t, LANGUAGES, detect_language
    t("login.title", "hi")   # -> "अपनी सोसाइटी चुनें"
    LANGUAGES                 # -> {"en": "English", "hi": "हिन्दी"}

Language is resolved from (in order):
  1. ?lang= query parameter (stored in a cookie for the session)
  2. the "eh_lang" cookie
  3. the browser Accept-Language header (hi if it starts with "hi")
  4. default "en"

The cookie is set by the /i18n/set-language Flask route and read by the
Dash shell callbacks so every rendered page uses the chosen language.
String keys are dotted paths. Missing keys fall back to English, then to
the key itself.
"""

from __future__ import annotations

from flask import has_request_context, request

LANGUAGES = {
    "en": "English",
    "hi": "हिन्दी",
}

DEFAULT_LANG = "en"
COOKIE_NAME = "eh_lang"
QUERY_PARAM = "lang"

# ═════════════════════════════════════════════════════════════════════════════════
# STRING TABLE
# ═════════════════════════════════════════════════════════════════════════════════
# Each entry: {key: {"en": "...", "hi": "..."}}
STRINGS: dict[str, dict[str, str]] = {
    "a11y.button": {"en": "Text size", "hi": "अक्षर आकार"},
    "help.button": {"en": "Help with terms", "hi": "शब्दों का अर्थ"},
    # ── App / brand ──
    "app.name": {"en": "EstateHub", "hi": "एस्टेटहब"},
    "app.tagline": {"en": "Society Management Platform", "hi": "सोसाइटी प्रबंधन मंच"},

    # ── Login (stage 1: society selection) ──
    "login.title": {"en": "Select Your Society", "hi": "अपनी सोसाइटी चुनें"},
    "login.subtitle": {"en": "Choose your society to continue", "hi": "जारी रखने के लिए अपनी सोसाइटी चुनें"},
    "login.dropdown_placeholder": {"en": "Search or select society…", "hi": "सोसाइटी खोजें या चुनें…"},
    "login.remember_society": {"en": "Remember my society", "hi": "मेरी सोसाइटी याद रखें"},
    "login.continue": {"en": "Continue", "hi": "जारी रखें"},
    "login.master_admin": {"en": "Master Admin Login", "hi": "मास्टर एडमिन लॉगिन"},
    "login.master_email": {"en": "Admin email", "hi": "एडमिन ईमेल"},
    "login.master_password": {"en": "Admin password", "hi": "एडमिन पासवर्ड"},
    "login.master_login": {"en": "Login as Master Admin", "hi": "मास्टर एडमिन के रूप में लॉगिन करें"},
    "login.back": {"en": "Back to society selection", "hi": "सोसाइटी चयन पर वापस जाएं"},
    "login.help": {"en": "Need help? Contact your society administrator.", "hi": "मदद चाहिए? अपने सोसाइटी एडमिन से संपर्क करें।"},

    # ── Login (stage 2: credentials) ──
    "login.email": {"en": "Email address", "hi": "ईमेल पता"},
    "login.password": {"en": "Password", "hi": "पासवर्ड"},
    "login.show_password": {"en": "Show password", "hi": "पासवर्ड दिखाएं"},
    "login.forgot_password": {"en": "Forgot password?", "hi": "पासवर्ड भूल गए?"},
    "login.remember_device": {"en": "Remember this device (lets you sign in here with a PIN or pattern)", "hi": "इस डिवाइस को याद रखें (इससे आप यहां PIN या पैटर्न से साइन इन कर सकते हैं)"},
    "login.login": {"en": "Login", "hi": "लॉगिन करें"},
    "login.login_pin": {"en": "Login with PIN", "hi": "PIN से लॉगिन करें"},
    "login.login_pattern": {"en": "Login with Pattern", "hi": "पैटर्न से लॉगिन करें"},
    "login.method_password": {"en": "Password", "hi": "पासवर्ड"},
    "login.method_pin": {"en": "PIN", "hi": "पिन"},
    "login.method_pattern": {"en": "Pattern", "hi": "पैटर्न"},
    "login.draw_pattern": {"en": "Draw your pattern to sign in", "hi": "साइन इन करने के लिए अपना पैटर्न बनाएं"},
    "login.no_pattern": {"en": "No pattern drawn", "hi": "कोई पैटर्न नहीं बनाया गया"},
    "login.clear": {"en": "Clear", "hi": "साफ करें"},
    "login.invalid_credentials": {"en": "Invalid credentials", "hi": "अमान्य क्रेडेंशियल"},
    "login.service_unavailable": {"en": "Service temporarily unavailable — please try again shortly", "hi": "सेवा अस्थायी रूप से अनुपलब्ध — कृपया कुछ देर बाद पुनः प्रयास करें"},
    "login.too_many_attempts": {"en": "Too many login attempts. Try again later.", "hi": "बहुत अधिक लॉगिन प्रयास। बाद में प्रयास करें।"},
    "login.invalid_method": {"en": "Invalid authentication method", "hi": "अमान्य प्रमाणीकरण विधि"},

    # ── Account settings / quick sign-in ──
    "account.settings": {"en": "Account Settings", "hi": "खाता सेटिंग्स"},
    "account.current_password": {"en": "Current password", "hi": "वर्तमान पासवर्ड"},
    "account.new_password": {"en": "New password", "hi": "नया पासवर्ड"},
    "account.confirm_password": {"en": "Confirm new password", "hi": "नया पासवर्ड पुष्टि करें"},
    "account.password_min": {"en": "Must be at least 8 characters.", "hi": "कम से कम 8 अक्षर होने चाहिए।"},
    "account.update_password": {"en": "Update Password", "hi": "पासवर्ड अपडेट करें"},
    "account.logout": {"en": "Logout", "hi": "लॉगआउट"},
    "account.privacy": {"en": "Privacy & data rights", "hi": "गोपनीयता और डेटा अधिकार"},
    "account.quick_signin": {"en": "Quick sign-in on this device", "hi": "इस डिवाइस पर त्वरित साइन-इन"},
    "account.quick_signin_help": {"en": "Type your current password above, then set a PIN or pattern. This browser becomes a trusted device.", "hi": "ऊपर अपना वर्तमान पासवर्ड टाइप करें, फिर एक पिन या पैटर्न सेट करें। यह ब्राउज़र एक विश्वसनीय डिवाइस बन जाता है।"},
    "account.pin": {"en": "PIN (4-6 digits)", "hi": "पिन (4-6 अंक)"},
    "account.pin_confirm": {"en": "Repeat PIN", "hi": "पिन दोहराएं"},
    "account.save_pin": {"en": "Save PIN", "hi": "पिन सेव करें"},
    "account.pattern": {"en": "Pattern (connect at least 4 dots, then draw it again to confirm)", "hi": "पैटर्न (कम से कम 4 बिंदु जोड़ें, फिर पुष्टि करने के लिए फिर से बनाएं)"},
    "account.save_pattern": {"en": "Save pattern", "hi": "पैटर्न सेव करें"},
    "account.disable": {"en": "Remove PIN and pattern, and untrust all devices", "hi": "पिन और पैटर्न हटाएं, और सभी डिवाइसों को अनविश्वसनीय करें"},

    # ── Header / shell ──
    "header.search": {"en": "Search dashboard cards", "hi": "डैशबोर्ड कार्ड खोजें"},
    "header.search_placeholder": {"en": "Search dues, receipts, concerns, gates…", "hi": "बकाया, रसीदें, शिकायतें, गेट खोजें…"},
    "header.refresh_kpi": {"en": "Refresh KPIs on this tab", "hi": "इस टैब पर KPI रीफ्रेश करें"},
    "header.notifications": {"en": "Notifications", "hi": "अधिसूचनाएं"},
    "header.mark_all_read": {"en": "Mark all read", "hi": "सभी पढ़ा हुआ चिह्नित करें"},
    "header.no_notifications": {"en": "No notifications yet", "hi": "अभी तक कोई अधिसूचना नहीं"},
    "header.qr_title": {"en": "Gate Pass QR Code", "hi": "गेट पास क्यूआर कोड"},
    "header.qr_write_nfc": {"en": "Write to NFC Tag", "hi": "NFC टैग पर लिखें"},
    "header.qr_save_png": {"en": "Save PNG", "hi": "PNG सेव करें"},
    "header.qr_print": {"en": "Print", "hi": "प्रिंट करें"},
    "header.qr_close": {"en": "Close", "hi": "बंद करें"},
    "header.account_settings": {"en": "Account Settings", "hi": "खाता सेटिंग्स"},
    "header.portal_switch_owner": {"en": "Owner Portal", "hi": "मालिक पोर्टल"},
    "header.portal_switch_admin": {"en": "Admin Portal", "hi": "एडमिन पोर्टल"},
    "header.portal_choice_title": {"en": "Which portal do you want to open?", "hi": "आप कौन सा पोर्टल खोलना चाहते हैं?"},
    "header.portal_choice_body": {"en": "You hold a seat on the Managing Committee, so your login has two portals.", "hi": "आप प्रबंध समिति में एक सीट रखते हैं, इसलिए आपके लॉगिन में दो पोर्टल हैं।"},
    "header.owner_portal_desc": {"en": "Your flat: your gate pass (QR), dues, polls and votes.", "hi": "आपका फ्लैट: आपका गेट पास (क्यूआर), बकाया, पोल और वोट।"},
    "header.admin_portal_desc": {"en": "Society work as an office-bearer. You can switch any time by clicking the portal name in the header.", "hi": "कार्यवाहक के रूप में सोसाइटी का काम। आप कभी भी हेडर में पोर्टल नाम पर क्लिक करके स्विच कर सकते हैं।"},

    # ── Common actions ──
    "common.save": {"en": "Save", "hi": "सेव करें"},
    "common.cancel": {"en": "Cancel", "hi": "रद्द करें"},
    "common.close": {"en": "Close", "hi": "बंद करें"},
    "common.submit": {"en": "Submit", "hi": "जमा करें"},
    "common.delete": {"en": "Delete", "hi": "हटाएं"},
    "common.edit": {"en": "Edit", "hi": "संपादित करें"},
    "common.back": {"en": "Back", "hi": "वापस"},
    "common.next": {"en": "Next", "hi": "अगला"},
    "common.search": {"en": "Search…", "hi": "खोजें…"},
    "common.loading": {"en": "Loading…", "hi": "लोड हो रहा है…"},
    "common.required": {"en": "Required", "hi": "आवश्यक"},
    "common.optional": {"en": "Optional", "hi": "वैकल्पिक"},
    "common.error": {"en": "Error", "hi": "त्रुटि"},
    "common.success": {"en": "Success", "hi": "सफलता"},
    "common.warning": {"en": "Warning", "hi": "चेतावनी"},
    "common.info": {"en": "Information", "hi": "सूचना"},

    # ── Portals ──
    "portal.admin": {"en": "Admin Portal", "hi": "एडमिन पोर्टल"},
    "portal.owner": {"en": "Owner Portal", "hi": "मालिक पोर्टल"},
    "portal.vendor": {"en": "Vendor Portal", "hi": "विक्रेता पोर्टल"},
    "portal.security": {"en": "Security Portal", "hi": "सुरक्षा पोर्टल"},
    "portal.accountant": {"en": "Accountant Portal", "hi": "लेखाकार पोर्टल"},
    "portal.supervisor": {"en": "Supervisor Portal", "hi": "पर्यवेक्षक पोर्टल"},
    "portal.staff": {"en": "Staff Portal", "hi": "कर्मचारी पोर्टल"},
    "portal.auditor": {"en": "Auditor Portal", "hi": "लेखा परीक्षक पोर्टल"},
    "portal.master": {"en": "Master Admin", "hi": "मास्टर एडमिन"},
    "portal.adviser": {"en": "Adviser Portal", "hi": "सलाहकार पोर्टल"},

    # ── Tabs (per portal) ──
    "tab.dashboard": {"en": "Dashboard", "hi": "डैशबोर्ड"},
    "tab.financials": {"en": "Financials", "hi": "वित्त"},
    "tab.members": {"en": "Members", "hi": "सदस्य"},
    "tab.channels": {"en": "Channels", "hi": "चैनल"},
    "tab.assets": {"en": "Assets", "hi": "संपत्तियां"},
    "tab.events": {"en": "Events", "hi": "कार्यक्रम"},
    "tab.concerns": {"en": "Concerns", "hi": "शिकायतें"},
    "tab.polls": {"en": "Polls", "hi": "मतदान"},
    "tab.bills_paid": {"en": "Bills Paid", "hi": "भुगतान किए गए बिल"},
    "tab.visitor_pass": {"en": "Visitor Pass", "hi": "आगंतुक पास"},
    "tab.settings": {"en": "Settings", "hi": "सेटिंग्स"},
    "tab.passes": {"en": "Passes", "hi": "पास"},
    "tab.pass_evaluation": {"en": "Pass Eval", "hi": "पास मूल्यांकन"},
    "tab.evaluate_pass": {"en": "Evaluate Pass", "hi": "पास मूल्यांकन"},
    "tab.attendance": {"en": "Attendance", "hi": "उपस्थिति"},
    "tab.receipts": {"en": "Receipts", "hi": "रसीदें"},
    "tab.users": {"en": "Users", "hi": "उपयोगकर्ता"},
    "tab.enrolled": {"en": "Enrolled", "hi": "नामांकित"},
    "tab.team_logins": {"en": "Team Logins", "hi": "टीम लॉगिन"},
    "tab.registers": {"en": "Registers", "hi": "रजिस्टर"},
    "tab.customize": {"en": "Customize", "hi": "अनुकूलित"},
    "tab.expenses": {"en": "Expenses", "hi": "खर्च"},
    "tab.dues": {"en": "Dues", "hi": "बकाया"},
    "tab.cashbook": {"en": "Cashbook", "hi": "रोकड़ बही"},
    "tab.tds_gst": {"en": "TDS & GST", "hi": "टीडीएस और जीएसटी"},
    "tab.gate_security": {"en": "Gate & Security", "hi": "गेट और सुरक्षा"},
    "tab.my_access": {"en": "My access", "hi": "मेरी पहुंच"},
    "tab.verify": {"en": "Verify", "hi": "सत्यापित करें"},
    "tab.books": {"en": "Books", "hi": "खाताबही"},
    "tab.societies": {"en": "Societies", "hi": "सोसाइटियां"},
    "tab.onboarding": {"en": "Onboarding", "hi": "ऑनबोर्डिंग"},
    "tab.rwa_compliance_india": {"en": "RWA Compliance- INDIA", "hi": "RWA अनुपालन - भारत"},
    "tab.rwa_compliance_up": {"en": "RWA Compliance (UP)", "hi": "RWA अनुपालन (यूपी)"},
    "tab.aoa_rule_editor": {"en": "AOA Rule Editor", "hi": "एओए नियम संपादक"},
    "tab.tests": {"en": "Tests", "hi": "परीक्षण"},

    # ── Sidebar ──
    "sidebar.account_settings": {"en": "Account Settings", "hi": "खाता सेटिंग्स"},
    "sidebar.logout": {"en": "Logout", "hi": "लॉगआउट"},
    "sidebar.menu": {"en": "Menu", "hi": "मेनू"},
    "sidebar.open_menu": {"en": "Open menu", "hi": "मेनू खोलें"},
    "sidebar.show_qr": {"en": "Show my QR code", "hi": "मेरा क्यूआर कोड दिखाएं"},

    # ── Header ──
    "header.search_span": {"en": "Search", "hi": "खोजें"},
    "header.notifications_btn": {"en": "Notifications", "hi": "अधिसूचनाएं"},
    "header.committee_status": {"en": "My committee status", "hi": "मेरी समिति की स्थिति"},
    "header.in_office": {"en": "In office", "hi": "कार्यालय में"},

    # ── Modals ──
    "modal.email_document": {"en": "Email this document", "hi": "यह दस्तावेज़ ईमेल करें"},
    "modal.send_to": {"en": "Send to", "hi": "भेजें"},
    "modal.pdf_attached": {"en": "The document is attached as a PDF.", "hi": "दस्तावेज़ पीडीएफ के रूप में संलग्न है।"},
    "modal.cancel": {"en": "Cancel", "hi": "रद्द करें"},
    "modal.send": {"en": "Send", "hi": "भेजें"},

    # ── Bulk enroll ──
    "bulk_enroll.title": {"en": "Bulk Enroll", "hi": "बल्क नामांकन"},
    "bulk_enroll.download_template": {"en": "Download Excel Template", "hi": "एक्सेल टेम्पलेट डाउनलोड करें"},
    "bulk_enroll.drag_drop": {"en": "Drag & drop or click to select an Excel file", "hi": "एक्सेल फ़ाइल खींचें और छोड़ें या चुनने के लिए क्लिक करें"},
    "bulk_enroll.upload_record": {"en": "Upload record", "hi": "रिकॉर्ड अपलोड करें"},

    # ── Router / misc ──
    "router.please_log_in": {"en": "Please log in", "hi": "कृपया लॉगिन करें"},
    "btn.new_receipt": {"en": "New Receipt", "hi": "नई रसीद"},
    "btn.new_expense": {"en": "New Expense", "hi": "नया खर्च"},
    "btn.new": {"en": "New", "hi": "नया"},

    # ── KPI groups ──
    "group.financials": {"en": "Financials", "hi": "वित्त"},
    "group.channels": {"en": "Channels", "hi": "चैनल"},
    "group.pass_evaluation": {"en": "Pass Evaluation", "hi": "पास मूल्यांकन"},

    # ── KPI titles ──
    "kpi.total_receivables": {"en": "Total Receivables", "hi": "कुल प्राप्य राशि"},
    "kpi.overdue_dues": {"en": "Overdue Dues", "hi": "बकाया देय"},
    "kpi.advance_credits": {"en": "Advance Credits", "hi": "अग्रिम क्रेडिट"},
    "kpi.alert_channels": {"en": "Alert Channels", "hi": "अलर्ट चैनल"},
    "kpi.active_channels": {"en": "Active Channels", "hi": "सक्रिय चैनल"},
    "kpi.pending_gate_approvals": {"en": "Pending Gate Approvals", "hi": "लंबित गेट अनुमोदन"},
    "kpi.ptl_to_scan": {"en": "PTL to Scan", "hi": "स्कैन के लिए पीटीएल"},

    # ── Errors / toasts ──
    "toast.new_notification": {"en": "You have a new notification.", "hi": "आपके पास एक नई सूचना है।"},
    "error.generic": {"en": "Something went wrong. Please try again.", "hi": "कुछ गलत हो गया। कृपया पुनः प्रयास करें।"},
    "error.db_unavailable": {"en": "Database connection temporarily unavailable. Please try again shortly.", "hi": "डेटाबेस कनेक्शन अस्थायी रूप से अनुपलब्ध है। कृपया कुछ देर बाद पुनः प्रयास करें।"},
    "error.not_found": {"en": "Not found", "hi": "मिल नहीं रहा"},
    "error.access_denied": {"en": "You don't have permission to access this resource.", "hi": "आपके पास इस संसाधन तक पहुंचने की अनुमति नहीं है।"},

    # ── Privacy ──
    "privacy.title": {"en": "Your privacy", "hi": "आपकी गोपनीयता"},
    "privacy.opt_announcements": {"en": "Send me society announcements by push notification and email (optional)", "hi": "मुझे सोसाइटी की घोषणाएं पुश सूचना और ईमेल द्वारा भेजें (वैकल्पिक)"},
    "privacy.accept": {"en": "I have read this", "hi": "मैंने इसे पढ़ लिया है"},
    "privacy.rights_title": {"en": "Privacy & data rights", "hi": "गोपनीयता और डेटा अधिकार"},

    # ── Language switcher ──
    "lang.label": {"en": "Language", "hi": "भाषा"},
    "lang.switching": {"en": "Switching language…", "hi": "भाषा बदली जा रही है…"},
    # ── Plain language ──
    "plain.toggle": {"en": "Plain language", "hi": "साधारण भाषा"},
    "plain.toggle_off": {"en": "Accounting terms", "hi": "लेखांकन शब्द"},
    "plain.sundry_debtors": {"en": "Money owners owe the society (unpaid dues).", "hi": "वह राशि जो मालिक सोसाइटी को देते हैं (अदा न किया गया बकाया)।"},
    "plain.sundry_creditors": {"en": "Money the society owes vendors.", "hi": "वह राशि जो सोसाइटी विक्रेताओं को देती है।"},
    "plain.rcm": {"en": "Reverse Charge — the society pays GST instead of the vendor.", "hi": "रिवर्स चार्ज — विक्रेता के बजाय सोसाइटी जीएसटी का भुगतान करती है।"},
    "plain.tds": {"en": "Tax Deducted at Source — tax kept back when paying vendors.", "hi": "स्रोत पर कर कटौती — विक्रेताओं को भुगतान करते समय रोका गया कर।"},
    "plain.undivided_interest": {"en": "Each flat's share of the building (used to split bills).", "hi": "इमारत में प्रत्येक फ्लैट का हिस्सा (बिल विभाजित करने के लिए उपयोग किया जाता है)।"},
    "plain.fy_lock": {"en": "A closed financial year that can no longer be edited.", "hi": "एक बंद वित्तीय वर्ष जिसे अब संपादित नहीं किया जा सकता।"},
    "plain.correcting_journal": {"en": "A new entry that fixes an old mistake without erasing it.", "hi": "एक नई प्रविष्टि जो पुरानी गलती को मिटाए बिना सुधारती है।"},
    "kpi.sundry_debtors": {"en": "Sundry Debtors", "hi": "विविध ऋणी"},
    "kpi.sundry_creditors": {"en": "Sundry Creditors", "hi": "विविध लेनदार"},
    "kpi.rcm": {"en": "Reverse Charge (RCM)", "hi": "रिवर्स चार्ज (आरसीएम)"},
    "kpi.tds": {"en": "TDS", "hi": "टीडीएस"},
    "kpi.undivided_interest": {"en": "Undivided Interest", "hi": "अविभाजित हित"},
    "kpi.fy_lock": {"en": "Financial Year Lock", "hi": "वित्तीय वर्ष लॉक"},
    "kpi.correcting_journal": {"en": "Correcting Journal", "hi": "सुधार जर्नल"},
    "kpi.drill": {"en": "Click to drill into {label}", "hi": "{label} पर ड्रिल करें"},

    # ── Offline / gate ──
    "gate.offline": {"en": "Offline — scans are queued and will sync when you reconnect.", "hi": "ऑफलाइन — स्कैन कतारबद्ध हैं और पुनः कनेक्ट होने पर सिंक हो जाएंगे।"},
    "gate.online": {"en": "Online", "hi": "ऑनलाइन"},
    "gate.pass_list": {"en": "Gate Pass List", "hi": "गेट पास सूची"},
    "gate.scan": {"en": "Scan", "hi": "स्कैन करें"},

    # ── Gate pass evaluation / QR scanner ──
    "page.gate_pass_eval.title": {"en": "Gate Pass Evaluation", "hi": "गेट पास मूल्यांकन"},
    "page.gate_pass_eval.subtitle": {"en": "Tap Entry IN or Exit OUT, then show the QR code to the camera", "hi": "अंदर (IN) या बाहर (OUT) दबाएं, फिर कैमरे के लिए QR कोड दिखाएं"},
    "qr.scanner": {"en": "QR Scanner", "hi": "क्यूआर स्कैनर"},
    "qr.live": {"en": "LIVE", "hi": "लाइव"},
    "qr.entry_in": {"en": "Entry IN", "hi": "अंदर (IN)"},
    "qr.exit_out": {"en": "Exit OUT", "hi": "बाहर (OUT)"},
    "qr.scan_nfc": {"en": "Scan NFC (Patrol)", "hi": "NFC स्कैन करें (पैट्रोल)"},
    "qr.stop": {"en": "Stop", "hi": "रोकें"},
    "qr.flip": {"en": "Flip", "hi": "फ्लिप"},
    "qr.light": {"en": "Light", "hi": "लाइट"},
    "qr.torch_on": {"en": "ON", "hi": "ON"},
    "qr.emergency": {"en": "EMERGENCY", "hi": "आपातकाल"},
    "qr.call_admin": {"en": "Call Admin", "hi": "एडमिन को कॉल करें"},
    "qr.recent_scans": {"en": "Recent Scans", "hi": "हाल के स्कैन"},
    "qr.no_scans_yet": {"en": "No scans yet", "hi": "अभी तक कोई स्कैन नहीं"},
    "qr.manual_entry": {"en": "Manual QR Entry", "hi": "मैनुअल क्यूआर प्रविष्टि"},
    "qr.manual_subtitle": {"en": "paste a QR payload if the camera isn't available", "hi": "यदि कैमरा उपलब्ध नहीं है तो क्यूआर पेलोड पेस्ट करें"},
    "qr.manual_placeholder": {"en": "e.g. 1-CON-13", "hi": "जैसे 1-CON-13"},
    "qr.look_up": {"en": "Look Up", "hi": "जांचें"},
    "qr.contact_admin": {"en": "Contact Admin", "hi": "एडमिन से संपर्क करें"},
    "qr.call_now": {"en": "Call Now", "hi": "अभी कॉल करें"},
    "qr.camera_off": {"en": "Camera off", "hi": "कैमरा बंद"},
    "qr.requesting_camera": {"en": "Requesting camera...", "hi": "कैमरा का अनुरोध कर रहा है..."},
    "qr.scanning_entry": {"en": "Scanning for ENTRY IN...", "hi": "Entry IN के लिए स्कैन कर रहा है..."},
    "qr.scanning_exit": {"en": "Scanning for EXIT OUT...", "hi": "Exit OUT के लिए स्कैन कर रहा है..."},
    "qr.scanning": {"en": "Scanning...", "hi": "स्कैन कर रहा है..."},
    "qr.qr_detecting_location": {"en": "QR detected — fetching location...", "hi": "QR मिला — स्थान प्राप्त कर रहा है..."},
    "qr.qr_validating": {"en": "QR detected — validating...", "hi": "QR मिला — सत्यापित कर रहा है..."},
    "qr.scanner_busy": {"en": "Scanner busy — resuming in {wait}s", "hi": "स्कैनर व्यस्त — {wait}s में फिर से शुरू हो रहा है"},
    "qr.session_expired": {"en": "Session expired — please log in again", "hi": "सेशन समाप्त हो गया — कृपया दोबारा लॉगिन करें"},
    "qr.no_network": {"en": "No network connection — scan paused", "hi": "नेटवर्क कनेक्शन नहीं — स्कैन रोक दिया गया"},
    "qr.retrying": {"en": "{error} — retrying ({count}/{max})", "hi": "{error} — पुनः प्रयास हो रहा है ({count}/{max})"},
    "qr.scanner_stopped": {"en": "Scanner stopped — {error}", "hi": "स्कैनर रुक गया — {error}"},
    "qr.torch_unsupported": {"en": "Torch not supported", "hi": "टॉर्च समर्थित नहीं"},
    "qr.torch_unavailable": {"en": "Torch unavailable", "hi": "टॉर्च उपलब्ध नहीं"},
    "qr.no_camera": {"en": "No camera found", "hi": "कोई कैमरा नहीं मिला"},
    "qr.camera_permission_denied": {"en": "Camera permission denied", "hi": "कैमरे की अनुमति मना की गई"},
    "qr.camera_busy": {"en": "Camera busy", "hi": "कैमरा व्यस्त"},
    "qr.error_prefix": {"en": "Error: ", "hi": "त्रुटि: "},
    "qr.flip_back": {"en": "Back", "hi": "बैक"},
    "qr.flip_front": {"en": "Front", "hi": "फ्रंट"},
    "qr.valid": {"en": "Valid", "hi": "मान्य"},
    "qr.not_found": {"en": "Not Found", "hi": "न मिला"},
    "qr.pending_owner_approval": {"en": "Pending Owner Approval", "hi": "मालिक की अनुमति लंबित"},
    "qr.admitted": {"en": "Admitted", "hi": "प्रवेश प्राप्त"},
    "qr.concern_not_found": {"en": "Concern not found.", "hi": "शिकायत नहीं मिली।"},
    "qr.not_authorized": {"en": "Not authorized.", "hi": "अधिकार नहीं है।"},
    "qr.no_society_selected": {"en": "No society selected", "hi": "कोई सोसाइटी चुनी नहीं गई"},
    "qr.no_admin_contact": {"en": "No admin contact found", "hi": "कोई एडमिन संपर्क नहीं मिला"},
    "qr.admin_contact_error": {"en": "Unable to load the admin contact. Please try again.", "hi": "एडमिन संपर्क लोड नहीं कर सका। कृपया पुनः प्रयास करें।"},
    "qr.found": {"en": "Found — {name}", "hi": "मिला — {name}"},
    "qr.valid_toast": {"en": "Valid — {name}", "hi": "मान्य — {name}"},
    "qr.owner_notified": {"en": "Owner notified — {msg}", "hi": "मालिक को सूचना दी गई — {msg}"},
    "qr.emergency_sent": {"en": "🚨 EMERGENCY ALERT SENT TO ALL", "hi": "🚨 आपातकालीन अलर्ट सभी को भेज दिया गया"},
    "qr.nfc_unsupported": {"en": "Web NFC is not supported. Please use the QR scanner instead.", "hi": "वेब NFC समर्थित नहीं है। कृपया क्यूआर स्कैनर का उपयोग करें।"},
    "qr.nfc_read_error": {"en": "Error reading NFC tag.", "hi": "NFC टैग पढ़ने में त्रुटि।"},
    "qr.nfc_start_error": {"en": "Error starting NFC scan: {error}", "hi": "NFC स्कैन शुरू करने में त्रुटि: {error}"},
    "qr.nfc_unsupported_device": {"en": "Web NFC is not supported on this device/browser. Please use Chrome on Android.", "hi": "इस डिवाइस/ब्राउज़र पर वेब NFC समर्थित नहीं है। कृपया Android पर Chrome का उपयोग करें।"},
    "qr.nfc_write_success": {"en": "✅ Successfully wrote patrol code to NFC tag!", "hi": "✅ पैट्रोल कोड NFC टैग पर सफलतापूर्वक लिख दिया गया!"},
    "qr.nfc_write_error": {"en": "❌ Error writing NFC tag", "hi": "❌ NFC टैग पर लिखने में त्रुटि"},
}

DEFAULT_STRINGS = {k: v["en"] for k, v in STRINGS.items()}

# ── KPI card labels ───────────────────────────────────────────────────────────
# Keyed by the English title used in card_catalogue.KPI_CARDS (and in the
# register-generated cards from drilldown.curated.REGISTERS). Dashboard
# cards, the Customize palette and the global search all render through
# kpi_title()/kpi_group() so the label stays in one translation table.
KPI_TITLES: dict[str, dict[str, str]] = {
    "Active Tenants": {"en": "Active Tenants", "hi": "सक्रिय किरायेदार"},
    "Loans Outstanding": {"en": "Loans Outstanding", "hi": "बकाया ऋण"},
    "Admission Fees Pending": {"en": "Admission Fees Pending", "hi": "लंबित प्रवेश शुल्क"},
    "Audits Pending": {"en": "Audits Pending", "hi": "लंबित ऑडिट"},
    "Cut-offs In Progress": {"en": "Cut-offs In Progress", "hi": "चालू सेवा विच्छेद"},
    "Total Receivables": {"en": "Total Receivables", "hi": "कुल प्राप्त राशि"},
    "PTL to Scan": {"en": "PTL to Scan", "hi": "स्कैन के लिए पीटीएल"},
    "Alert Channels": {"en": "Alert Channels", "hi": "अलर्ट चैनल"},
    "Active Channels": {"en": "Active Channels", "hi": "सक्रिय चैनल"},
    "Pending Gate Approvals": {"en": "Pending Gate Approvals", "hi": "लंबित गेट अनुमोदन"},
    "Pending Channel Alerts": {"en": "Pending Channel Alerts", "hi": "लंबित चैनल अलर्ट"},
    "Disposed Assets": {"en": "Disposed Assets", "hi": "निपटाई गई संपत्तियाँ"},
    "Overdue Dues": {"en": "Overdue Dues", "hi": "बकाया देय"},
    "Advance Credits": {"en": "Advance Credits", "hi": "अग्रिम क्रेडिट"},
    "To Do Tasks": {"en": "To Do Tasks", "hi": "कार्य सूची"},
    "Receipts Pending Confirmation": {"en": "Receipts Pending Confirmation", "hi": "रसीदों की पुष्टि लंबित"},
    "Apts With Dues": {"en": "Apts With Dues", "hi": "बकाया वाले फ्लैट"},
    "Apts Dues Clear": {"en": "Apts Dues Clear", "hi": "फ्लैट बकाया साफ़"},
    "Issued NOCs": {"en": "Issued NOCs", "hi": "जारी NOCs"},
    "Total Payables": {"en": "Total Payables", "hi": "कुल देय राशि"},
    "Security Salary Due": {"en": "Security Salary Due", "hi": "सुरक्षाकर्मी वेतन बकाया"},
    "Security Salary Paid": {"en": "Security Salary Paid", "hi": "सुरक्षाकर्मी वेतन भुगतान"},
    "Security Bonus Due": {"en": "Security Bonus Due", "hi": "सुरक्षा बोनस बकाया"},
    "Receipts (Month)": {"en": "Receipts (Month)", "hi": "रसीदें (मासिक)"},
    "Receipts (All)": {"en": "Receipts (All)", "hi": "रसीदें (सभी)"},
    "Expenses (Month)": {"en": "Expenses (Month)", "hi": "खर्च (मासिक)"},
    "Payables (This Month)": {"en": "Payables (This Month)", "hi": "देय (इस महीने)"},
    "Receivables (This Month)": {"en": "Receivables (This Month)", "hi": "प्राप्त (इस महीने)"},
    "Expenses (All-Time)": {"en": "Expenses (All-Time)", "hi": "खर्च (सभी समय)"},
    "Current Balance": {"en": "Current Balance", "hi": "वर्तमान शेष"},
    "Cash in Hand": {"en": "Cash in Hand", "hi": "हाथ में नकद"},
    "Apartments": {"en": "Apartments", "hi": "फ्लैट"},
    "Vendors": {"en": "Vendors", "hi": "विक्रेता"},
    "Vendors w/ Pass": {"en": "Vendors w/ Pass", "hi": "पास के साथ विक्रेता"},
    "Security Staff": {"en": "Security Staff", "hi": "सुरक्षाकर्मी"},
    "Accountant": {"en": "Accountant", "hi": "लेखाकार"},
    "Supervisors": {"en": "Supervisors", "hi": "पर्यवेक्षक"},
    "Staff": {"en": "Staff", "hi": "कर्मचारी"},
    "Auditors": {"en": "Auditors", "hi": "लेखा परीक्षक"},
    "Committee Bearers": {"en": "Committee Bearers", "hi": "समिति सदस्य"},
    "On Duty Now": {"en": "On Duty Now", "hi": "अभी ऑन ड्यूटी"},
    "Off Duty": {"en": "Off Duty", "hi": "ऑफ ड्यूटी"},
    "Shifts Unpaid": {"en": "Shifts Unpaid", "hi": "अदा न हुए शिफ्ट"},
    "Upcoming Events": {"en": "Upcoming Events", "hi": "आने वाले कार्यक्रम"},
    "Tickets Bought": {"en": "Tickets Bought", "hi": "खरीदे गए टिकट"},
    "Open Concerns": {"en": "Open Concerns", "hi": "खुली शिकायतें"},
    "Not Closed Concerns": {"en": "Not Closed Concerns", "hi": "बंद न हुई शिकायतें"},
    "Total Concerns": {"en": "Total Concerns", "hi": "कुल शिकायतें"},
    "Assigned To Me": {"en": "Assigned To Me", "hi": "मुझे असाइन किए गए"},
    "Needs Triage": {"en": "Needs Triage", "hi": "ट्रेजी की आवश्यकता"},
    "Invited": {"en": "Invited", "hi": "आमंत्रित"},
    "Resolved": {"en": "Resolved", "hi": "सुलझा हुआ"},
    "Total Polls": {"en": "Total Polls", "hi": "कुल मतदान"},
    "Active Polls": {"en": "Active Polls", "hi": "सक्रिय मतदान"},
    "Gate Logs Today": {"en": "Gate Logs Today", "hi": "आज के गेट लॉग"},
    "Active Assets": {"en": "Active Assets", "hi": "सक्रिय संपत्तियां"},
    "Assets at Cost": {"en": "Assets at Cost", "hi": "लागत मूल्य की संपत्तियां"},
    "Calc Start Date": {"en": "Calc Start Date", "hi": "गणना प्रारंभ तिथि"},
    "Plan Expires": {"en": "Plan Expires", "hi": "योजना समाप्ति"},
    "Accounts": {"en": "Accounts", "hi": "खाते"},
    "Open Ledger": {"en": "Open Ledger", "hi": "खुला लेजर"},
    "Open Cashbook": {"en": "Open Cashbook", "hi": "खुली रोकड़ बही"},
    "FY Closing Report": {"en": "FY Closing Report", "hi": "वित्तीय वर्ष समापन रिपोर्ट"},
    "6 Statements": {"en": "6 Statements", "hi": "6 विवरण"},
    "Fund Management": {"en": "Fund Management", "hi": "निधि प्रबंधन"},
    "UP AOA Compliance": {"en": "UP AOA Compliance", "hi": "यूपी एओए अनुपालन"},
    "Apt Charge Rules": {"en": "Apt Charge Rules", "hi": "फ्लैट चार्ज नियम"},
    "Vendor Charge Rules": {"en": "Vendor Charge Rules", "hi": "विक्रेता चार्ज नियम"},
    "Compliance Settings": {"en": "Compliance Settings", "hi": "अनुपालन सेटिंग्स"},
    "Patrol Locations": {"en": "Patrol Locations", "hi": "पैट्रोल स्थान"},
    "TDS Rates": {"en": "TDS Rates", "hi": "टीडीएस दरें"},
    "Re-issue QR": {"en": "Re-issue QR", "hi": "पुनः जारी क्यूआर"},
    "Total Societies": {"en": "Total Societies", "hi": "कुल सोसाइटियां"},
    "Small Communities (1-50) • ₹19,950/mo": {"en": "Small Communities (1-50) • ₹19,950/mo", "hi": "छोटे समुदाय (1-50) • ₹19,950/माह"},
    "Mid-sized Societies (51-100) • ₹34,900/mo": {"en": "Mid-sized Societies (51-100) • ₹34,900/mo", "hi": "मध्यम समुदाय (51-100) • ₹34,900/माह"},
    "Growing Societies (101-150) • ₹44,850/mo": {"en": "Growing Societies (101-150) • ₹44,850/mo", "hi": "बढ़ती सोसाइटियां (101-150) • ₹44,850/माह"},
    "Large Societies (>150) • ₹58,000/mo": {"en": "Large Societies (>150) • ₹58,000/mo", "hi": "बड़ी सोसाइटियां (>150) • ₹58,000/माह"},
    "Expired Plans": {"en": "Expired Plans", "hi": "समाप्त योजनाएं"},
    "Expiring Soon": {"en": "Expiring Soon", "hi": "जल्द समाप्त होने वाले"},
    "My Pending Dues": {"en": "My Pending Dues", "hi": "मेरा लंबित बकाया"},
    "Attendance QR": {"en": "Attendance QR", "hi": "उपस्थिति क्यूआर"},
    "Member Since": {"en": "Member Since", "hi": "सदस्य से"},
    "My Overdue Dues": {"en": "My Overdue Dues", "hi": "मेरा बकाया"},
    "My Payments": {"en": "My Payments", "hi": "मेरे भुगतान"},
    "Maintenance Rules": {"en": "Maintenance Rules", "hi": "रखरखाव नियम"},
    "Apartment Members": {"en": "Apartment Members", "hi": "फ्लैट सदस्य"},
    "My Transactions": {"en": "My Transactions", "hi": "मेरे लेन-देन"},
    "Shifts Active": {"en": "Shifts Active", "hi": "सक्रिय शिफ्ट"},
    "Receipts-in-hand": {"en": "Receipts-in-hand", "hi": "हाथ में रसीदें"},
    "Joined": {"en": "Joined", "hi": "जुड़े हुए"},
    "Salary per Shift": {"en": "Salary per Shift", "hi": "शिफ्ट प्रति वेतन"},
    "Registered": {"en": "Registered", "hi": "पंजित"},
    "Pass Expiry": {"en": "Pass Expiry", "hi": "पास समाप्ति"},
    "Security Pending Pays": {"en": "Security Pending Pays", "hi": "सुरक्षा का लंबित भुगतान"},
    "Shifts (Month)": {"en": "Shifts (Month)", "hi": "शिफ्ट (मासिक)"},
    "Shifts Rostered (Upcoming)": {"en": "Shifts Rostered (Upcoming)", "hi": "शिफ्ट अंतिम (आने वाले)"},
    "Maintenance Due": {"en": "Maintenance Due", "hi": "रखरखाव बकाया"},
    "Late Fees Due": {"en": "Late Fees Due", "hi": "देरी से हुए शुल्क बकाया"},
    "Vendor Payables": {"en": "Vendor Payables", "hi": "विक्रेता को देय"},
    "AMC Expenses": {"en": "AMC Expenses", "hi": "AMC खर्च"},
    "Interest Accrued": {"en": "Interest Accrued", "hi": "जमा हुआ ब्याज"},
    "Apt Other Charges": {"en": "Apt Other Charges", "hi": "फ्लैट के अन्य चार्ज"},
    "Vendor Pass Income": {"en": "Vendor Pass Income", "hi": "विक्रेता पास आय"},
    "Vendor Other Charges": {"en": "Vendor Other Charges", "hi": "विक्रेता के अन्य चार्ज"},
    "Security Pay Records": {"en": "Security Pay Records", "hi": "सुरक्षा भुगतान रिकॉर्ड"},
    "Salary Paid (Month)": {"en": "Salary Paid (Month)", "hi": "वेतन भुगतान (मासिक)"},
    "My Receipts": {"en": "My Receipts", "hi": "मेरी रसीदें"},
    "Completed Shifts": {"en": "Completed Shifts", "hi": "पूरी हुई शिफ्ट"},
    "Presumed Visitors": {"en": "Presumed Visitors", "hi": "मान्य माने गए आगंतुक"},
    "Pending Bus Alerts": {"en": "Pending Bus Alerts", "hi": "लंबित बस अलर्ट"},
    "Pending Taxi Alerts": {"en": "Pending Taxi Alerts", "hi": "लंबित टैक्सी अलर्ट"},
    "First Apt Added": {"en": "First Apt Added", "hi": "पहला फ्लैट जोड़ा"},
}

KPI_GROUPS: dict[str, dict[str, str]] = {
    "Financials": {"en": "Financials", "hi": "वित्त"},
    "Pass Evaluation": {"en": "Pass Evaluation", "hi": "पास मूल्यांकन"},
    "Channels": {"en": "Channels", "hi": "चैनल"},
    "Tasks": {"en": "Tasks", "hi": "कार्य"},
    "Society Dashboard": {"en": "Society Dashboard", "hi": "सोसाइटी डैशबोर्ड"},
    "Enrolled Members": {"en": "Enrolled Members", "hi": "नामांकित सदस्य"},
    "Passes": {"en": "Passes", "hi": "पास"},
    "Users": {"en": "Users", "hi": "उपयोगकर्ता"},
    "Events": {"en": "Events", "hi": "कार्यक्रम"},
    "Concerns": {"en": "Concerns", "hi": "शिकायतें"},
    "Polls": {"en": "Polls", "hi": "मतदान"},
    "Assets": {"en": "Assets", "hi": "संपत्तियां"},
    "Settings": {"en": "Settings", "hi": "सेटिंग्स"},
    "Society Overview": {"en": "Society Overview", "hi": "सोसाइटी अवलोकन"},
    "Members": {"en": "Members", "hi": "सदस्य"},
    "Receipts": {"en": "Receipts", "hi": "रसीदें"},
    "Registers": {"en": "Registers", "hi": "रजिस्टर"},
}


def kpi_title(card_id: str, lang: str = DEFAULT_LANG) -> str:
    """Translated display title for a KPI card id."""
    from app.dash_apps.pages.card_catalogue import KPI_CARDS

    cfg = KPI_CARDS.get(card_id, {})
    title = cfg.get("title", card_id)
    entry = KPI_TITLES.get(title)
    if entry:
        return entry.get(lang) or entry.get("en") or title
    return title


def kpi_group(card_id: str, lang: str = DEFAULT_LANG) -> str:
    """Translated display group for a KPI card id."""
    from app.dash_apps.pages.card_catalogue import KPI_CARDS

    cfg = KPI_CARDS.get(card_id, {})
    group = cfg.get("group", "")
    entry = KPI_GROUPS.get(group)
    if entry:
        return entry.get(lang) or entry.get("en") or group
    return group


#: QR/camera UI strings for the clientside camera callback. Call
#: qr_i18n(lang) to get {key: translated} for the active language.
QR_I18N_KEYS = [
    key for key in STRINGS if key.startswith("qr.") or key.startswith("page.gate_pass_eval")
]


def qr_i18n(lang: str = DEFAULT_LANG) -> dict[str, str]:
    return {key: STRINGS[key].get(lang) or STRINGS[key].get("en") or key
            for key in QR_I18N_KEYS}


def t(key: str, lang: str = DEFAULT_LANG) -> str:
    """Translate ``key`` into ``lang`` (falls back to English, then the key)."""
    entry = STRINGS.get(key)
    if entry is None:
        return key
    return entry.get(lang) or entry.get(DEFAULT_LANG) or key


def detect_language() -> str:
    """Resolve the user's preferred language from request context."""
    # 1. query param ?lang=xx (also sets the cookie via /i18n/set-language)
    lang = request.args.get(QUERY_PARAM)
    if lang in LANGUAGES:
        return lang
    # 2. cookie eh_lang
    cookie = request.cookies.get(COOKIE_NAME)
    if cookie in LANGUAGES:
        return cookie
    # 3. Accept-Language header
    best = request.accept_languages.best_match(list(LANGUAGES.keys()))
    if best:
        return best
    return DEFAULT_LANG


def language_name(lang: str) -> str:
    """Human-readable name for a language code."""
    return LANGUAGES.get(lang, lang)


# ── Phrase table: English source text -> Hindi, for layouts that write their text inline ─────────
PHRASES_HI: dict[str, str] = {
    'Select Your Society': 'अपनी सोसाइटी चुनें',
    'Choose your society to continue': 'जारी रखने के लिए अपनी सोसाइटी चुनें',
    'Search or select society…': 'सोसाइटी खोजें या चुनें…',
    'Remember my society': 'मेरी सोसाइटी याद रखें',
    'Continue': 'जारी रखें',
    'Master Admin Login': 'मास्टर एडमिन लॉगिन',
    'Admin email': 'एडमिन ईमेल',
    'Admin password': 'एडमिन पासवर्ड',
    'Login as Master Admin': 'मास्टर एडमिन के रूप में लॉगिन करें',
    'Back to society selection': 'सोसाइटी चयन पर वापस जाएं',
    'Email address': 'ईमेल पता',
    'Password': 'पासवर्ड',
    'PIN': 'पिन',
    'Pattern': 'पैटर्न',
    'Enter your email': 'अपना ईमेल लिखें',
    'Enter your password': 'अपना पासवर्ड लिखें',
    'Show password': 'पासवर्ड दिखाएं',
    'Show PIN': 'पिन दिखाएं',
    'Forgot password?': 'पासवर्ड भूल गए?',
    'Login': 'लॉगिन करें',
    'Login with PIN': 'पिन से लॉगिन करें',
    'Login with Pattern': 'पैटर्न से लॉगिन करें',
    '4-6 digit PIN': '4 से 6 अंकों का पिन',
    'Remember this device (lets you sign in here with a PIN or pattern)': 'यह डिवाइस याद रखें (फिर यहां पिन या पैटर्न से साइन इन कर सकेंगे)',
    'Draw your pattern to sign in': 'साइन इन करने के लिए अपना पैटर्न बनाएं',
    'No pattern drawn': 'अभी कोई पैटर्न नहीं',
    'Clear': 'साफ़ करें',
    'Privacy questions or complaints: ': 'निजता से जुड़े सवाल या शिकायत: ',
    'Reset Password': 'पासवर्ड रीसेट करें',
    "Enter your email and we'll send instructions if an account exists.": 'अपना ईमेल लिखें। खाता होने पर हम निर्देश भेजेंगे।',
    'Your email address': 'आपका ईमेल पता',
    'Cancel': 'रद्द करें',
    'Send Reset Token': 'रीसेट कोड भेजें',
    'Enter New Password': 'नया पासवर्ड डालें',
    'Reset token': 'रीसेट कोड',
    'Token from your email': 'ईमेल में आया कोड',
    'New password': 'नया पासवर्ड',
    'At least 8 characters': 'कम से कम 8 अक्षर',
    'Confirm new password': 'नया पासवर्ड दोबारा लिखें',
    'Repeat the new password': 'नया पासवर्ड दोबारा लिखें',
    'Home': 'होम',
    'Dashboard': 'डैशबोर्ड',
    'Members': 'सदस्य',
    'Owner Dashboard': 'मालिक डैशबोर्ड',
    'My Account': 'मेरा खाता',
    'click any card to view details': 'विवरण के लिए कार्ड दबाएं',
    'Click any KPI card above to explore →': 'विवरण के लिए ऊपर कोई कार्ड दबाएं →',
    'Visitor Pass': 'आगंतुक पास',
    'Owner Visitor Pass': 'आगंतुक पास',
    'Pre-register guests and generate gate-entry QR passes': 'मेहमान पहले से दर्ज करें और गेट के लिए QR पास बनाएं',
    'Register a New Visitor': 'नया आगंतुक दर्ज करें',
    'Visitor Name *': 'आगंतुक का नाम *',
    'Full name of the visitor': 'आगंतुक का पूरा नाम',
    'Mobile': 'मोबाइल',
    'Purpose': 'आने का कारण',
    'e.g. dinner, maintenance, courier': 'जैसे भोजन, मरम्मत, कूरियर',
    'Pass validity': 'पास कब तक चलेगा',
    'One-time (one entry and exit)': 'एक बार (एक प्रवेश और निकास)',
    'Day pass (re-entry on the visit date)': 'दिन का पास (उसी दिन दोबारा प्रवेश)',
    'Period pass (re-entry between two dates)': 'अवधि पास (दो तारीखों के बीच दोबारा प्रवेश)',
    'Valid until (period only)': 'कब तक मान्य (केवल अवधि पास)',
    'Vehicle Number': 'वाहन नंबर',
    'MH 01 AB 1234 (optional)': 'UP 16 AB 1234 (वैकल्पिक)',
    'Visit Date': 'आने की तारीख',
    'Time From': 'समय से',
    'Time To': 'समय तक',
    'Create Pass': 'पास बनाएं',
    'Today’s visitors': 'आज के आगंतुक',
    'Upcoming': 'आने वाले',
    'Inside now': 'अभी अंदर',
    'All passes': 'सभी पास',
    'Select a card to see its passes.': 'पास देखने के लिए कार्ड दबाएं।',
    'Visitor': 'आगंतुक',
    'Vehicle': 'वाहन',
    'Date / Time': 'तारीख / समय',
    'Status': 'स्थिति',
    'Gate pass': 'गेट पास',
    'Action': 'कार्रवाई',
    'Stop': 'रोकें',
    'Pending': 'लंबित',
    'Approved': 'स्वीकृत',
    'Denied': 'अस्वीकृत',
    'Entered': 'अंदर',
    'Exited': 'बाहर गए',
    'Account Settings': 'खाता सेटिंग्स',
    'Current password': 'मौजूदा पासवर्ड',
    'Update password': 'पासवर्ड बदलें',
    'At least 8 characters. Changing it removes your PIN and pattern and untrusts all devices.': 'कम से कम 8 अक्षर। पासवर्ड बदलने पर पिन, पैटर्न और याद रखे गए डिवाइस हट जाते हैं।',
    'Remove PIN and pattern, and untrust all devices': 'पिन और पैटर्न हटाएं, सभी डिवाइस भूलें',
    'Privacy & data rights': 'निजता और डेटा अधिकार',
    'Logout': 'लॉगआउट',
    'Set your new password': 'अपना नया पासवर्ड बनाएं',
    'Temporary password you were given': 'आपको दिया गया अस्थायी पासवर्ड',
    'Plain-language guide': 'आसान भाषा में शब्द',
}


def current_language() -> str:
    """The request's language; English outside a request (jobs, tests)."""
    return detect_language() if has_request_context() else DEFAULT_LANG


def tr(text: str, lang: str | None = None) -> str:
    """Hindi for ``text`` when Hindi is selected; otherwise, or if untranslated, ``text`` itself."""
    return PHRASES_HI.get(text, text) if (lang or current_language()) == "hi" else text

PHRASES_HI.setdefault('No scans yet', STRINGS['qr.no_scans_yet']['hi'])
PHRASES_HI.setdefault('Pass Eval', STRINGS['tab.pass_evaluation']['hi'])
