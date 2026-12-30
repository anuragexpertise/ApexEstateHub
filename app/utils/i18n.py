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

from flask import request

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
    "tab.attendance": {"en": "Attendance", "hi": "उपस्थिति"},
    "tab.receipts": {"en": "Receipts", "hi": "रसीदें"},
    "tab.users": {"en": "Users", "hi": "उपयोगकर्ता"},
    "tab.enrolled": {"en": "Enrolled", "hi": "नामांकित"},
    "tab.team_logins": {"en": "Team Logins", "hi": "टीम लॉगिन"},
    "tab.registers": {"en": "Registers", "hi": "रजिस्टर"},
    "tab.committee_digest": {"en": "Committee Digest", "hi": "समिति सारांश"},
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

    # ── Committee digest ──
    "digest.title": {"en": "Committee Digest", "hi": "समिति सारांश"},
    "digest.subtitle": {"en": "One-screen view of what needs your attention this week.", "hi": "इस सप्ताह आपके ध्यान की आवश्यकता वाली चीज़ों का एक-स्क्रीन दृश्य।"},
    "digest.overdue_dues": {"en": "Overdue Dues", "hi": "बकाया देय"},
    "digest.open_concerns": {"en": "Open Concerns", "hi": "खुली शिकायतें"},
    "digest.pending_journals": {"en": "Pending Journals", "hi": "लंबित जर्नल"},
    "digest.upcoming_events": {"en": "Upcoming Events", "hi": "आने वाले कार्यक्रम"},
    "digest.nothing": {"en": "Nothing needs your attention right now.", "hi": "अभी आपके ध्यान की कोई आवश्यकता नहीं है।"},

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

    # ── Offline / gate ──
    "gate.offline": {"en": "Offline — scans are queued and will sync when you reconnect.", "hi": "ऑफलाइन — स्कैन कतारबद्ध हैं और पुनः कनेक्ट होने पर सिंक हो जाएंगे।"},
    "gate.online": {"en": "Online", "hi": "ऑनलाइन"},
    "gate.pass_list": {"en": "Gate Pass List", "hi": "गेट पास सूची"},
    "gate.scan": {"en": "Scan", "hi": "स्कैन करें"},
}

DEFAULT_STRINGS = {k: v["en"] for k, v in STRINGS.items()}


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
