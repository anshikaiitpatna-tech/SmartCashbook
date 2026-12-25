"""UI strings — English and Hindi. Toggle applies everywhere via t()."""

from __future__ import annotations

from typing import Dict

STRINGS: Dict[str, Dict[str, str]] = {
    "app_title": {
        "en": "Smart e-Cashbook & Automated BRS — Khagaria",
        "hi": "स्मार्ट ई-रोकड़ बही एवं स्वचालित बैंक समाधान — खगड़िया",
    },
    "sign_in": {"en": "Sign In", "hi": "लॉग इन करें"},
    "sign_out": {"en": "Sign Out", "hi": "लॉग आउट"},
    "username": {"en": "Username", "hi": "उपयोगकर्ता नाम"},
    "password": {"en": "Password", "hi": "पासवर्ड"},
    "invalid_login": {"en": "Invalid username or password (or account inactive).", "hi": "गलत उपयोगकर्ता नाम / पासवर्ड (या खाता निष्क्रिय)।"},
    "nav_dashboard": {"en": "Dashboard", "hi": "डैशबोर्ड"},
    "nav_cashbook": {"en": "Digital Cashbook", "hi": "डिजिटल रोकड़ बही"},
    "nav_periods": {"en": "Opening, Periods & Allotments", "hi": "शेष, अवधि एवं आवंटन"},
    "nav_advances": {"en": "Advances & Adjustments", "hi": "अग्रिम एवं समायोजन"},
    "nav_bank": {"en": "Bank Import & Matching", "hi": "बैंक आयात एवं मिलान"},
    "nav_brs": {"en": "Exceptions, Stale Cheques & BRS", "hi": "अपवाद, बासी चेक एवं BRS"},
    "nav_admin": {"en": "Admin, Audit & Backup", "hi": "प्रशासन, ऑडिट एवं बैकअप"},
    "nav_users": {"en": "User Management", "hi": "उपयोगकर्ता प्रबंधन"},
    "help_dashboard": {
        "en": "Overview of balances, pending approvals, exceptions and match suggestions.",
        "hi": "शेष राशि, लंबित अनुमोदन, अपवाद और मिलान सुझावों का अवलोकन।",
    },
    "help_cashbook": {
        "en": "Record receipts and payments. Clerk creates; Accounts Officer approves. Locked months cannot accept new entries.",
        "hi": "प्राप्ति और भुगतान दर्ज करें। लिपिक बनाता है; लेखा पदाधिकारी अनुमोदित करता है। लॉक माह में नई प्रविष्टि नहीं हो सकती।",
    },
    "help_bank": {
        "en": "Import bank statements (CSV/Excel), map columns, then confirm assisted matches. No auto-confirmation.",
        "hi": "बैंक स्टेटमेंट आयात करें, कॉलम मैप करें, फिर सुझाए गए मिलान की पुष्टि करें। स्वतः पुष्टि नहीं होती।",
    },
    "help_admin": {
        "en": "Audit log, user management, backup/restore, and (demo only) reset data.",
        "hi": "ऑडिट लॉग, उपयोगकर्ता प्रबंधन, बैकअप/रिस्टोर, और (केवल डेमो) डेटा रीसेट।",
    },
    "fy_selector": {"en": "Financial Year", "hi": "वित्तीय वर्ष"},
    "language": {"en": "Language", "hi": "भाषा"},
    "first_run_title": {
        "en": "First-run setup — Office details",
        "hi": "पहली बार सेटअप — कार्यालय विवरण",
    },
    "office_name": {"en": "Office name", "hi": "कार्यालय का नाम"},
    "bank_name": {"en": "Bank name", "hi": "बैंक का नाम"},
    "account_no": {"en": "Account number", "hi": "खाता संख्या"},
    "ifsc": {"en": "IFSC code", "hi": "IFSC कोड"},
    "opening_cash": {"en": "Opening cash balance", "hi": "प्रारंभिक नकद शेष"},
    "opening_bank": {"en": "Opening bank balance", "hi": "प्रारंभिक बैंक शेष"},
    "save_setup": {"en": "Save office setup", "hi": "कार्यालय सेटअप सहेजें"},
    "change_password": {"en": "Change my password", "hi": "अपना पासवर्ड बदलें"},
    "old_password": {"en": "Current password", "hi": "वर्तमान पासवर्ड"},
    "new_password": {"en": "New password (8+ chars)", "hi": "नया पासवर्ड (8+ अक्षर)"},
    "create_user": {"en": "Create user", "hi": "उपयोगकर्ता बनाएँ"},
    "download_backup": {"en": "Download SQLite backup", "hi": "SQLite बैकअप डाउनलोड करें"},
    "export_excel": {"en": "Export all data to Excel", "hi": "सभी डेटा Excel में निर्यात करें"},
    "restore_backup": {"en": "Restore from backup", "hi": "बैकअप से पुनर्स्थापित करें"},
    "confirm_restore": {"en": "I understand this will replace the current database", "hi": "मैं समझता/समझती हूँ कि यह वर्तमान डेटाबेस बदल देगा"},
    "new_fy": {"en": "Open new Financial Year", "hi": "नया वित्तीय वर्ष खोलें"},
    "mode_production": {"en": "Production mode", "hi": "प्रोडक्शन मोड"},
    "mode_demo": {"en": "Demo mode", "hi": "डेमो मोड"},
}

_lang = "en"


def set_lang(lang: str) -> None:
    global _lang
    _lang = "hi" if lang == "hi" else "en"


def get_lang() -> str:
    return _lang


def t(key: str) -> str:
    entry = STRINGS.get(key) or {}
    return entry.get(_lang) or entry.get("en") or key
