"""Database layer for Smart e-Cashbook & Automated Bank Reconciliation System.

District Administration, Khagaria — SQLite persistence, role-based access,
maker-checker locking, period controls, immutable audit trail, and ledger queries.
"""

from __future__ import annotations

import hashlib
import os
import re
import hmac
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

DEFAULT_DB_PATH = Path(os.environ.get("CASHBOOK_DB_PATH") or Path(__file__).resolve().parent / "khagaria_cashbook.db")

ROLES = {
    "CLERK": "Clerk (Maker) / लिपिक",
    "ACCOUNTS_OFFICER": "Accounts Officer (Checker) / लेखा पदाधिकारी",
    "ADMIN": "Admin / प्रशासक",
}

ACCOUNT_HEADS = [
    "2053 - District Administration (Establishment / स्थापना)",
    "2210 - Medical & Public Health (चिकित्सा एवं स्वास्थ्य)",
    "2235 - Social Security & Welfare (सामाजिक सुरक्षा एवं कल्याण)",
    "2245 - Relief on Account of Natural Calamities (आपदा राहत / SDRF)",
    "2501 - Special Programmes for Rural Development (ग्रामीण विकास)",
    "4059 - Capital Outlay on Public Works (लोक निर्माण पूंजीगत)",
    "8443 - Civil Deposits & Recoveries (सिविल जमा एवं कटौती)",
]

FUND_SOURCES = [
    "State Plan (राज्य योजना)",
    "Central Sponsored Scheme (केंद्र प्रायोजित योजना)",
    "SDRF / Disaster Management (आपदा प्रबंधन)",
    "15th Finance Commission (15वां वित्त आयोग)",
    "District Untied / Mineral Fund (जिला अनाबद्ध निधि)",
    "Own / Misc Receipts & Deposits (विविध प्राप्तियां)",
]

PAYMENT_SUBMODES = [
    "NEFT",
    "RTGS",
    "PFMS",
    "CHEQUE",
    "CASH",
    "BANK_CHARGE",
    "BANK_INTEREST",
]

MONTH_LABELS_EN_HI = {
    1: ("January", "जनवरी"),
    2: ("February", "फरवरी"),
    3: ("March", "मार्च"),
    4: ("April", "अप्रैल"),
    5: ("May", "मई"),
    6: ("June", "जून"),
    7: ("July", "जुलाई"),
    8: ("August", "अगस्त"),
    9: ("September", "सितंबर"),
    10: ("October", "अक्टूबर"),
    11: ("November", "नवंबर"),
    12: ("December", "दिसंबर"),
}


def fy_months_for(fy_label: str) -> List[Tuple[str, str]]:
    """Return (YYYY-MM, bilingual label) for the 12 months of a financial year like '2026-27'."""
    try:
        start_year = int(fy_label.split("-")[0])
    except (ValueError, IndexError):
        start_year = 2026
    months: List[Tuple[str, str]] = []
    for m in range(4, 13):
        en, hi = MONTH_LABELS_EN_HI[m]
        months.append((f"{start_year}-{m:02d}", f"{en} {start_year} / {hi} {start_year}"))
    for m in range(1, 4):
        en, hi = MONTH_LABELS_EN_HI[m]
        y = start_year + 1
        months.append((f"{y}-{m:02d}", f"{en} {y} / {hi} {y}"))
    return months


# Backwards-compatible default (demo FY)
FY_MONTHS = fy_months_for("2026-27")


def next_fy_label(fy_label: str) -> str:
    """'2026-27' -> '2027-28'."""
    start = int(fy_label.split("-")[0])
    return f"{start + 1}-{str(start + 2)[-2:]}"


def fy_date_range(fy_label: str) -> Tuple[str, str]:
    start = int(fy_label.split("-")[0])
    return f"{start}-04-01", f"{start + 1}-03-31"


def mask_account_no(acct: str) -> str:
    """Show only last 4 digits in UI."""
    s = (acct or "").strip()
    if len(s) <= 4:
        return s
    return ("*" * (len(s) - 4)) + s[-4:]


def now_iso() -> str:
    """Return local ISO timestamp without microseconds."""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def hash_password(password: str, salt: Optional[str] = None) -> Tuple[str, str]:
    """Hash password with PBKDF2-HMAC-SHA256 and a random hex salt."""
    if salt is None:
        salt = os.urandom(16).hex()
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return dk.hex(), salt


def verify_password(password: str, password_hash: str, salt: str) -> bool:
    """Constant-time verification of a password against stored PBKDF2 hash."""
    computed, _ = hash_password(password, salt)
    return hmac.compare_digest(computed, password_hash)


def get_connection(db_path: Path | str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Open a SQLite connection with foreign keys and Row factory enabled."""
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


@contextmanager
def db_session(db_path: Path | str = DEFAULT_DB_PATH):
    """Context manager yielding a connection that commits or rolls back cleanly."""
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Path | str = DEFAULT_DB_PATH) -> None:
    """Create all tables, indexes, and immutability triggers if they do not exist."""
    with db_session(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                full_name TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('CLERK', 'ACCOUNTS_OFFICER', 'ADMIN')),
                designation TEXT NOT NULL DEFAULT '',
                password_hash TEXT NOT NULL,
                salt TEXT NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS fy_config (
                fy_label TEXT PRIMARY KEY,
                start_date TEXT NOT NULL,
                end_date TEXT NOT NULL,
                opening_cash REAL NOT NULL DEFAULT 0.0,
                opening_bank REAL NOT NULL DEFAULT 0.0,
                bank_name TEXT NOT NULL DEFAULT 'State Bank of India, Khagaria Main Branch',
                bank_account_no TEXT NOT NULL DEFAULT '30841290045',
                ifsc_code TEXT NOT NULL DEFAULT 'SBIN0000112',
                office_name TEXT NOT NULL DEFAULT 'District Administration, Khagaria',
                is_approved INTEGER NOT NULL DEFAULT 0,
                approved_by TEXT,
                approved_at TEXT,
                is_closed INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS period_locks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fy_label TEXT NOT NULL,
                period_ym TEXT NOT NULL,
                month_label TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'OPEN' CHECK(status IN ('OPEN', 'LOCKED')),
                locked_by TEXT,
                locked_at TEXT,
                remarks TEXT DEFAULT '',
                UNIQUE(fy_label, period_ym),
                FOREIGN KEY(fy_label) REFERENCES fy_config(fy_label) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS allotments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fy_label TEXT NOT NULL,
                sanction_no TEXT NOT NULL,
                sanction_date TEXT NOT NULL,
                account_head TEXT NOT NULL,
                fund_source TEXT NOT NULL,
                sanctioned_amount REAL NOT NULL CHECK(sanctioned_amount >= 0),
                remarks TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'DRAFT' CHECK(status IN ('DRAFT', 'PENDING', 'APPROVED', 'REJECTED')),
                created_by TEXT NOT NULL,
                approved_by TEXT,
                approved_at TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY(fy_label) REFERENCES fy_config(fy_label) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS cashbook_entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fy_label TEXT NOT NULL,
                txn_date TEXT NOT NULL,
                voucher_no TEXT NOT NULL,
                account_head TEXT NOT NULL,
                fund_source TEXT NOT NULL,
                narration TEXT NOT NULL,
                txn_type TEXT NOT NULL CHECK(txn_type IN ('RECEIPT', 'PAYMENT')),
                mode_column TEXT NOT NULL CHECK(mode_column IN ('CASH', 'BANK')),
                payment_submode TEXT NOT NULL DEFAULT 'NEFT',
                party_name TEXT DEFAULT '',
                utr_no TEXT DEFAULT '',
                cheque_no TEXT DEFAULT '',
                gross_amount REAL NOT NULL CHECK(gross_amount >= 0),
                tds_amount REAL NOT NULL DEFAULT 0.0 CHECK(tds_amount >= 0),
                gst_tds_amount REAL NOT NULL DEFAULT 0.0 CHECK(gst_tds_amount >= 0),
                security_deposit REAL NOT NULL DEFAULT 0.0 CHECK(security_deposit >= 0),
                other_deductions REAL NOT NULL DEFAULT 0.0 CHECK(other_deductions >= 0),
                deductions_amount REAL NOT NULL DEFAULT 0.0 CHECK(deductions_amount >= 0),
                net_amount REAL NOT NULL CHECK(net_amount >= 0),
                doc_ref TEXT DEFAULT '',
                doc_filename TEXT DEFAULT '',
                advance_id INTEGER,
                entry_kind TEXT NOT NULL DEFAULT 'NORMAL' CHECK(entry_kind IN ('NORMAL', 'CORRECTION')),
                parent_entry_id INTEGER,
                correction_reason TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'DRAFT' CHECK(status IN ('DRAFT', 'PENDING', 'APPROVED', 'REJECTED')),
                is_locked INTEGER NOT NULL DEFAULT 0,
                created_by TEXT NOT NULL,
                created_at TEXT NOT NULL,
                submitted_at TEXT,
                reviewed_by TEXT,
                reviewed_at TEXT,
                review_remarks TEXT DEFAULT '',
                updated_at TEXT NOT NULL,
                FOREIGN KEY(fy_label) REFERENCES fy_config(fy_label) ON DELETE CASCADE,
                FOREIGN KEY(parent_entry_id) REFERENCES cashbook_entries(id)
            );

            CREATE TABLE IF NOT EXISTS advances (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                advance_code TEXT NOT NULL UNIQUE,
                fy_label TEXT NOT NULL,
                issue_date TEXT NOT NULL,
                staff_or_agency TEXT NOT NULL,
                designation TEXT DEFAULT '',
                purpose TEXT NOT NULL,
                account_head TEXT NOT NULL,
                fund_source TEXT NOT NULL,
                linked_voucher_no TEXT DEFAULT '',
                issued_amount REAL NOT NULL CHECK(issued_amount > 0),
                adjusted_amount REAL NOT NULL DEFAULT 0.0 CHECK(adjusted_amount >= 0),
                due_date TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'OPEN' CHECK(status IN ('OPEN', 'PARTIAL', 'SETTLED')),
                last_adjustment_date TEXT,
                remarks TEXT DEFAULT '',
                created_by TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(fy_label) REFERENCES fy_config(fy_label) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS advance_adjustments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                advance_id INTEGER NOT NULL,
                adj_date TEXT NOT NULL,
                voucher_no TEXT NOT NULL,
                amount_adjusted REAL NOT NULL CHECK(amount_adjusted > 0),
                remarks TEXT DEFAULT '',
                created_by TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(advance_id) REFERENCES advances(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS bank_statements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fy_label TEXT NOT NULL,
                batch_name TEXT NOT NULL,
                source_type TEXT NOT NULL,
                file_name TEXT DEFAULT '',
                imported_by TEXT NOT NULL,
                imported_at TEXT NOT NULL,
                row_count INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY(fy_label) REFERENCES fy_config(fy_label) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS bank_statement_lines (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                batch_id INTEGER NOT NULL,
                fy_label TEXT NOT NULL,
                txn_date TEXT NOT NULL,
                value_date TEXT,
                narration TEXT NOT NULL,
                utr_no TEXT DEFAULT '',
                cheque_no TEXT DEFAULT '',
                debit_amount REAL NOT NULL DEFAULT 0.0 CHECK(debit_amount >= 0),
                credit_amount REAL NOT NULL DEFAULT 0.0 CHECK(credit_amount >= 0),
                balance_amount REAL,
                txn_direction TEXT NOT NULL CHECK(txn_direction IN ('DEBIT', 'CREDIT')),
                amount REAL NOT NULL CHECK(amount >= 0),
                row_hash TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY(batch_id) REFERENCES bank_statements(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS reconciliation_matches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fy_label TEXT NOT NULL,
                cashbook_entry_id INTEGER,
                bank_line_id INTEGER,
                match_group_id TEXT NOT NULL,
                match_tier TEXT NOT NULL CHECK(match_tier IN ('EXACT', 'TOLERANCE', 'POTENTIAL', 'MANUAL')),
                confidence_score REAL NOT NULL DEFAULT 0.0,
                match_reason TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'SUGGESTED' CHECK(status IN ('SUGGESTED', 'CONFIRMED', 'REJECTED')),
                amount_diff REAL NOT NULL DEFAULT 0.0,
                confirmed_by TEXT,
                confirmed_at TEXT,
                remarks TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY(cashbook_entry_id) REFERENCES cashbook_entries(id) ON DELETE CASCADE,
                FOREIGN KEY(bank_line_id) REFERENCES bank_statement_lines(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS exception_resolutions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fy_label TEXT NOT NULL,
                item_key TEXT NOT NULL,
                exception_type TEXT NOT NULL,
                action_taken TEXT NOT NULL,
                notes TEXT DEFAULT '',
                resolved_by TEXT NOT NULL,
                resolved_at TEXT NOT NULL,
                UNIQUE(fy_label, item_key, exception_type)
            );

            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_time TEXT NOT NULL,
                actor_username TEXT NOT NULL,
                actor_role TEXT NOT NULL,
                action TEXT NOT NULL,
                table_name TEXT NOT NULL,
                record_id TEXT NOT NULL,
                summary TEXT NOT NULL,
                old_values_json TEXT DEFAULT '{}',
                new_values_json TEXT DEFAULT '{}'
            );

            CREATE TRIGGER IF NOT EXISTS audit_log_no_update
            BEFORE UPDATE ON audit_log
            BEGIN
                SELECT RAISE(ABORT, 'Audit log is immutable and cannot be updated.');
            END;

            CREATE TRIGGER IF NOT EXISTS audit_log_no_delete
            BEFORE DELETE ON audit_log
            BEGIN
                SELECT RAISE(ABORT, 'Audit log is immutable and cannot be deleted.');
            END;

            CREATE INDEX IF NOT EXISTS idx_cb_fy_date ON cashbook_entries(fy_label, txn_date);
            CREATE UNIQUE INDEX IF NOT EXISTS ux_cb_voucher ON cashbook_entries(fy_label, voucher_no COLLATE NOCASE);
            CREATE INDEX IF NOT EXISTS idx_cb_status ON cashbook_entries(status);
            CREATE INDEX IF NOT EXISTS idx_bk_fy_date ON bank_statement_lines(fy_label, txn_date);
            CREATE INDEX IF NOT EXISTS idx_match_status ON reconciliation_matches(fy_label, status);
            CREATE INDEX IF NOT EXISTS idx_audit_time ON audit_log(event_time);
            """
        )
        # Lightweight migrations for older databases
        cols = {r[1] for r in conn.execute("PRAGMA table_info(fy_config)").fetchall()}
        if "office_name" not in cols:
            conn.execute(
                "ALTER TABLE fy_config ADD COLUMN office_name TEXT NOT NULL DEFAULT 'District Administration, Khagaria'"
            )
        if "is_closed" not in cols:
            conn.execute("ALTER TABLE fy_config ADD COLUMN is_closed INTEGER NOT NULL DEFAULT 0")
        user_cols = {r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
        if "is_active" not in user_cols:
            conn.execute("ALTER TABLE users ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1")


def log_audit(
    conn: sqlite3.Connection,
    actor_username: str,
    actor_role: str,
    action: str,
    table_name: str,
    record_id: Any,
    summary: str,
    old_values: Optional[Dict[str, Any]] = None,
    new_values: Optional[Dict[str, Any]] = None,
    event_time: Optional[str] = None,
) -> None:
    """Append an immutable entry to the audit_log table."""
    conn.execute(
        """
        INSERT INTO audit_log (
            event_time, actor_username, actor_role, action, table_name,
            record_id, summary, old_values_json, new_values_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            event_time or now_iso(),
            actor_username,
            actor_role,
            action,
            table_name,
            str(record_id),
            summary,
            json.dumps(old_values or {}, default=str, ensure_ascii=False),
            json.dumps(new_values or {}, default=str, ensure_ascii=False),
        ),
    )


def create_user(
    conn: sqlite3.Connection,
    username: str,
    full_name: str,
    role: str,
    designation: str,
    password: str,
) -> int:
    """Create a user with PBKDF2-HMAC-SHA256 hashed password."""
    pw_hash, salt = hash_password(password)
    cur = conn.execute(
        """
        INSERT INTO users (username, full_name, role, designation, password_hash, salt, is_active, created_at)
        VALUES (?, ?, ?, ?, ?, ?, 1, ?)
        """,
        (username.strip().lower(), full_name.strip(), role, designation.strip(), pw_hash, salt, now_iso()),
    )
    return int(cur.lastrowid)


def authenticate_user(db_path: Path | str, username: str, password: str) -> Optional[Dict[str, Any]]:
    """Verify username and password, returning user dict or None."""
    with db_session(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ? AND is_active = 1",
            (username.strip().lower(),),
        ).fetchone()
        if not row:
            return None
        if verify_password(password, row["password_hash"], row["salt"]):
            return dict(row)
        return None


def list_users(db_path: Path | str, include_inactive: bool = False) -> List[Dict[str, Any]]:
    """Return users (excluding password hashes). By default only active users."""
    with db_session(db_path) as conn:
        if include_inactive:
            rows = conn.execute(
                "SELECT id, username, full_name, role, designation, is_active, created_at FROM users ORDER BY id"
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, username, full_name, role, designation, is_active, created_at FROM users WHERE is_active = 1 ORDER BY id"
            ).fetchall()
        return [dict(r) for r in rows]


def set_user_active(
    db_path: Path | str,
    username: str,
    is_active: bool,
    actor_username: str,
    actor_role: str,
) -> None:
    """Activate or deactivate a user (Admin only)."""
    if actor_role != "ADMIN":
        raise PermissionError("Only Admin can activate or deactivate users.")
    with db_session(db_path) as conn:
        row = conn.execute("SELECT * FROM users WHERE username = ?", (username.strip().lower(),)).fetchone()
        if not row:
            raise ValueError(f"User '{username}' not found.")
        if row["username"] == actor_username and not is_active:
            raise PermissionError("You cannot deactivate your own account.")
        conn.execute(
            "UPDATE users SET is_active = ? WHERE username = ?",
            (1 if is_active else 0, username.strip().lower()),
        )
        log_audit(
            conn,
            actor_username,
            actor_role,
            "USER_ACTIVATE" if is_active else "USER_DEACTIVATE",
            "users",
            username.strip().lower(),
            f"{'Activated' if is_active else 'Deactivated'} user {username.strip().lower()}",
            old_values={"is_active": row["is_active"]},
            new_values={"is_active": 1 if is_active else 0},
        )


def admin_create_user(
    db_path: Path | str,
    username: str,
    full_name: str,
    role: str,
    designation: str,
    password: str,
    actor_username: str,
    actor_role: str,
) -> int:
    """Admin creates a new user. Password is never written to the audit log."""
    if actor_role != "ADMIN":
        raise PermissionError("Only Admin can create users.")
    if role not in ("CLERK", "ACCOUNTS_OFFICER", "ADMIN"):
        raise ValueError("Invalid role.")
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters.")
    uname = username.strip().lower()
    if not uname or not full_name.strip():
        raise ValueError("Username and full name are required.")
    with db_session(db_path) as conn:
        existing = conn.execute("SELECT 1 FROM users WHERE username = ?", (uname,)).fetchone()
        if existing:
            raise ValueError(f"Username '{uname}' already exists.")
        uid = create_user(conn, uname, full_name, role, designation, password)
        log_audit(
            conn,
            actor_username,
            actor_role,
            "CREATE_USER",
            "users",
            uname,
            f"Created user {uname} with role {role}",
            old_values={},
            new_values={"username": uname, "full_name": full_name.strip(), "role": role, "designation": designation.strip()},
        )
        return uid


def admin_reset_password(
    db_path: Path | str,
    username: str,
    new_password: str,
    actor_username: str,
    actor_role: str,
) -> None:
    """Admin resets another user's password. Password is never audited."""
    if actor_role != "ADMIN":
        raise PermissionError("Only Admin can reset passwords.")
    if len(new_password) < 8:
        raise ValueError("Password must be at least 8 characters.")
    with db_session(db_path) as conn:
        row = conn.execute("SELECT * FROM users WHERE username = ?", (username.strip().lower(),)).fetchone()
        if not row:
            raise ValueError(f"User '{username}' not found.")
        pw_hash, salt = hash_password(new_password)
        conn.execute(
            "UPDATE users SET password_hash = ?, salt = ? WHERE username = ?",
            (pw_hash, salt, username.strip().lower()),
        )
        log_audit(
            conn,
            actor_username,
            actor_role,
            "RESET_PASSWORD",
            "users",
            username.strip().lower(),
            f"Admin reset password for user {username.strip().lower()}",
            old_values={},
            new_values={},
        )


def change_own_password(
    db_path: Path | str,
    username: str,
    old_password: str,
    new_password: str,
) -> None:
    """User changes their own password after verifying the old one."""
    if len(new_password) < 8:
        raise ValueError("New password must be at least 8 characters.")
    with db_session(db_path) as conn:
        row = conn.execute("SELECT * FROM users WHERE username = ?", (username.strip().lower(),)).fetchone()
        if not row:
            raise ValueError("User not found.")
        if not verify_password(old_password, row["password_hash"], row["salt"]):
            raise PermissionError("Current password is incorrect.")
        pw_hash, salt = hash_password(new_password)
        conn.execute(
            "UPDATE users SET password_hash = ?, salt = ? WHERE username = ?",
            (pw_hash, salt, username.strip().lower()),
        )
        log_audit(
            conn,
            username.strip().lower(),
            row["role"],
            "CHANGE_PASSWORD",
            "users",
            username.strip().lower(),
            f"User {username.strip().lower()} changed their own password",
            old_values={},
            new_values={},
        )


def get_setting(db_path: Path | str, key: str, default: str = "") -> str:
    with db_session(db_path) as conn:
        row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default


def set_setting(db_path: Path | str, key: str, value: str) -> None:
    with db_session(db_path) as conn:
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def list_fy_labels(db_path: Path | str) -> List[str]:
    with db_session(db_path) as conn:
        rows = conn.execute("SELECT fy_label FROM fy_config ORDER BY start_date DESC").fetchall()
        return [r["fy_label"] for r in rows]


def is_setup_complete(db_path: Path | str) -> bool:
    """True when at least one FY exists (production first-run done or demo seeded)."""
    return bool(list_fy_labels(db_path))


def create_fy_config(
    db_path: Path | str,
    fy_label: str,
    opening_cash: float,
    opening_bank: float,
    bank_name: str,
    bank_account_no: str,
    ifsc_code: str,
    office_name: str,
    actor_username: str,
    actor_role: str,
    approve: bool = False,
) -> None:
    """Create a new financial year with period locks (all OPEN). Opening balances need AO/Admin approval unless approve=True."""
    start_date, end_date = fy_date_range(fy_label)
    ts = now_iso()
    with db_session(db_path) as conn:
        existing = conn.execute("SELECT 1 FROM fy_config WHERE fy_label = ?", (fy_label,)).fetchone()
        if existing:
            raise ValueError(f"Financial year {fy_label} already exists.")
        conn.execute(
            """
            INSERT INTO fy_config (
                fy_label, start_date, end_date, opening_cash, opening_bank,
                bank_name, bank_account_no, ifsc_code, office_name,
                is_approved, approved_by, approved_at, is_closed
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (
                fy_label,
                start_date,
                end_date,
                round(float(opening_cash), 2),
                round(float(opening_bank), 2),
                bank_name.strip(),
                bank_account_no.strip(),
                ifsc_code.strip().upper(),
                office_name.strip(),
                1 if approve else 0,
                actor_username if approve else None,
                ts if approve else None,
            ),
        )
        for ym, mlabel in fy_months_for(fy_label):
            conn.execute(
                """
                INSERT INTO period_locks (fy_label, period_ym, month_label, status, locked_by, locked_at, remarks)
                VALUES (?, ?, ?, 'OPEN', NULL, NULL, 'Active accounting period')
                """,
                (fy_label, ym, mlabel),
            )
        log_audit(
            conn,
            actor_username,
            actor_role,
            "CREATE_FY",
            "fy_config",
            fy_label,
            f"Created FY {fy_label} with opening cash ₹{float(opening_cash):,.2f}, bank ₹{float(opening_bank):,.2f}",
            new_values={
                "fy_label": fy_label,
                "opening_cash": opening_cash,
                "opening_bank": opening_bank,
                "office_name": office_name,
            },
        )


def rollover_financial_year(
    db_path: Path | str,
    from_fy: str,
    actor_username: str,
    actor_role: str,
) -> str:
    """Create next FY, carry closing balances as unapproved opening, carry open advances. Old FY becomes viewable (is_closed=1)."""
    if actor_role != "ADMIN":
        raise PermissionError("Only Admin can open a new financial year.")
    new_fy = next_fy_label(from_fy)
    if new_fy in list_fy_labels(db_path):
        raise ValueError(f"Financial year {new_fy} already exists.")
    _, summary = get_cashbook_with_balances(db_path, from_fy, include_pending=False)
    cfg = get_fy_config(db_path, from_fy)
    if not cfg:
        raise ValueError(f"Source FY {from_fy} not found.")
    create_fy_config(
        db_path,
        new_fy,
        opening_cash=summary["closing_cash"],
        opening_bank=summary["closing_bank"],
        bank_name=cfg["bank_name"],
        bank_account_no=cfg["bank_account_no"],
        ifsc_code=cfg["ifsc_code"],
        office_name=cfg.get("office_name") or "District Administration, Khagaria",
        actor_username=actor_username,
        actor_role=actor_role,
        approve=False,
    )
    ts = now_iso()
    with db_session(db_path) as conn:
        conn.execute("UPDATE fy_config SET is_closed = 1 WHERE fy_label = ?", (from_fy,))
        open_advances = conn.execute(
            "SELECT * FROM advances WHERE fy_label = ? AND status IN ('OPEN', 'PARTIAL')",
            (from_fy,),
        ).fetchall()
        for adv in open_advances:
            remaining = float(adv["issued_amount"]) - float(adv["adjusted_amount"])
            if remaining <= 0:
                continue
            new_code = f"{adv['advance_code']}-C/{new_fy[-2:]}"
            conn.execute(
                """
                INSERT INTO advances (
                    advance_code, fy_label, issue_date, staff_or_agency, designation, purpose,
                    account_head, fund_source, linked_voucher_no, issued_amount, adjusted_amount,
                    due_date, status, last_adjustment_date, remarks, created_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0, ?, 'OPEN', NULL, ?, ?, ?)
                """,
                (
                    new_code,
                    new_fy,
                    adv["issue_date"],
                    adv["staff_or_agency"],
                    adv["designation"],
                    adv["purpose"],
                    adv["account_head"],
                    adv["fund_source"],
                    adv["linked_voucher_no"],
                    remaining,
                    adv["due_date"],
                    f"Carried from {from_fy} ({adv['advance_code']})",
                    actor_username,
                    ts,
                ),
            )
        log_audit(
            conn,
            actor_username,
            actor_role,
            "FY_ROLLOVER",
            "fy_config",
            new_fy,
            f"Rolled over {from_fy} → {new_fy}; opening cash ₹{summary['closing_cash']:,.2f}, bank ₹{summary['closing_bank']:,.2f}; carried {len(open_advances)} unsettled advance(s)",
            new_values={"from_fy": from_fy, "to_fy": new_fy, "opening_cash": summary["closing_cash"], "opening_bank": summary["closing_bank"]},
        )
    return new_fy


def backup_database(db_path: Path | str, dest_path: Path | str) -> Path:
    """Consistent SQLite backup using the backup API (not a raw file copy)."""
    src = Path(db_path)
    dest = Path(dest_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    src_conn = get_connection(src)
    try:
        dest_conn = sqlite3.connect(str(dest))
        try:
            src_conn.backup(dest_conn)
        finally:
            dest_conn.close()
    finally:
        src_conn.close()
    return dest


def validate_cashbook_db(file_path: Path | str) -> Tuple[bool, str]:
    """Return (ok, message) after checking that the file is a valid cashbook database."""
    p = Path(file_path)
    if not p.exists() or p.stat().st_size < 100:
        return False, "File is missing or too small to be a valid database."
    try:
        conn = sqlite3.connect(str(p))
        try:
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            required = {"users", "fy_config", "cashbook_entries", "audit_log", "period_locks"}
            missing = required - tables
            if missing:
                return False, f"Not a cashbook database — missing tables: {', '.join(sorted(missing))}"
            conn.execute("SELECT COUNT(*) FROM users").fetchone()
            return True, "Valid cashbook database."
        finally:
            conn.close()
    except sqlite3.Error as exc:
        return False, f"Invalid SQLite file: {exc}"


def restore_database(
    backup_path: Path | str,
    db_path: Path | str,
    actor_username: str,
    actor_role: str,
) -> None:
    """Replace live DB with a validated backup. Logs to the *new* DB after restore."""
    if actor_role != "ADMIN":
        raise PermissionError("Only Admin can restore a backup.")
    ok, msg = validate_cashbook_db(backup_path)
    if not ok:
        raise ValueError(msg)
    live = Path(db_path)
    bak = Path(backup_path)
    # Write via backup API into a temp then swap
    tmp = live.with_suffix(".restore_tmp")
    if tmp.exists():
        tmp.unlink()
    src_conn = sqlite3.connect(str(bak))
    try:
        dst_conn = sqlite3.connect(str(tmp))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
    finally:
        src_conn.close()
    if live.exists():
        live.unlink()
    tmp.rename(live)
    with db_session(live) as conn:
        log_audit(
            conn,
            actor_username,
            actor_role,
            "RESTORE_BACKUP",
            "system",
            "database",
            f"Restored database from uploaded backup ({bak.name})",
            new_values={"backup_name": bak.name},
        )


def get_fy_config(db_path: Path | str, fy_label: str = "2026-27") -> Optional[Dict[str, Any]]:
    """Return Financial Year opening balance & bank configuration."""
    with db_session(db_path) as conn:
        row = conn.execute("SELECT * FROM fy_config WHERE fy_label = ?", (fy_label,)).fetchone()
        return dict(row) if row else None


def update_opening_balances(
    db_path: Path | str,
    fy_label: str,
    opening_cash: float,
    opening_bank: float,
    bank_name: str,
    bank_account_no: str,
    ifsc_code: str,
    approve: bool,
    actor_username: str,
    actor_role: str,
    office_name: Optional[str] = None,
) -> None:
    """Update FY opening balances (only Accounts Officer/Admin can approve)."""
    if actor_role not in ("ACCOUNTS_OFFICER", "ADMIN"):
        raise PermissionError("Only Accounts Officer or Admin can change Opening Balances.")
    with db_session(db_path) as conn:
        old = conn.execute("SELECT * FROM fy_config WHERE fy_label = ?", (fy_label,)).fetchone()
        if not old:
            raise ValueError(f"Financial year {fy_label} not found.")
        old_dict = dict(old)
        if old_dict["is_approved"] and actor_role != "ADMIN":
            raise PermissionError("Opening balances are already approved and locked. Admin override required.")
        approved_by = actor_username if approve else old_dict["approved_by"]
        approved_at = now_iso() if approve else old_dict["approved_at"]
        is_approved = 1 if approve else old_dict["is_approved"]
        office = (office_name if office_name is not None else old_dict.get("office_name") or "").strip()
        conn.execute(
            """
            UPDATE fy_config
            SET opening_cash = ?, opening_bank = ?, bank_name = ?,
                bank_account_no = ?, ifsc_code = ?, office_name = ?, is_approved = ?,
                approved_by = ?, approved_at = ?
            WHERE fy_label = ?
            """,
            (
                round(float(opening_cash), 2),
                round(float(opening_bank), 2),
                bank_name.strip(),
                bank_account_no.strip(),
                ifsc_code.strip().upper(),
                office,
                is_approved,
                approved_by,
                approved_at,
                fy_label,
            ),
        )
        new_dict = dict(conn.execute("SELECT * FROM fy_config WHERE fy_label = ?", (fy_label,)).fetchone())
        log_audit(
            conn,
            actor_username,
            actor_role,
            "UPDATE_OPENING_BALANCES",
            "fy_config",
            fy_label,
            f"Updated opening balances (Cash: ₹{opening_cash:,.2f}, Bank: ₹{opening_bank:,.2f}, Approved={bool(is_approved)})",
            old_values=old_dict,
            new_values=new_dict,
        )


def list_period_locks(db_path: Path | str, fy_label: str = "2026-27") -> List[Dict[str, Any]]:
    """Return monthly period lock statuses for an FY."""
    with db_session(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM period_locks WHERE fy_label = ? ORDER BY period_ym ASC",
            (fy_label,),
        ).fetchall()
        return [dict(r) for r in rows]


def set_period_lock(
    db_path: Path | str,
    fy_label: str,
    period_ym: str,
    status: str,
    actor_username: str,
    actor_role: str,
    remarks: str = "",
) -> None:
    """Lock or unlock a monthly accounting period (Accounts Officer / Admin only)."""
    if actor_role not in ("ACCOUNTS_OFFICER", "ADMIN"):
        raise PermissionError("Only Accounts Officer or Admin can lock or unlock periods.")
    if status not in ("OPEN", "LOCKED"):
        raise ValueError("Period status must be OPEN or LOCKED.")
    with db_session(db_path) as conn:
        old = conn.execute(
            "SELECT * FROM period_locks WHERE fy_label = ? AND period_ym = ?",
            (fy_label, period_ym),
        ).fetchone()
        if not old:
            raise ValueError(f"Period {period_ym} not found for FY {fy_label}.")
        old_dict = dict(old)
        conn.execute(
            """
            UPDATE period_locks
            SET status = ?, locked_by = ?, locked_at = ?, remarks = ?
            WHERE fy_label = ? AND period_ym = ?
            """,
            (
                status,
                actor_username if status == "LOCKED" else None,
                now_iso() if status == "LOCKED" else None,
                remarks.strip(),
                fy_label,
                period_ym,
            ),
        )
        new_dict = dict(
            conn.execute(
                "SELECT * FROM period_locks WHERE fy_label = ? AND period_ym = ?",
                (fy_label, period_ym),
            ).fetchone()
        )
        log_audit(
            conn,
            actor_username,
            actor_role,
            f"PERIOD_{status}",
            "period_locks",
            f"{fy_label}:{period_ym}",
            f"Changed period {period_ym} status from {old_dict['status']} to {status}",
            old_values=old_dict,
            new_values=new_dict,
        )


def is_date_in_locked_period(conn: sqlite3.Connection, fy_label: str, txn_date: str) -> Tuple[bool, str]:
    """Check whether YYYY-MM-DD falls in a LOCKED period."""
    period_ym = str(txn_date)[:7]
    row = conn.execute(
        "SELECT status, month_label FROM period_locks WHERE fy_label = ? AND period_ym = ?",
        (fy_label, period_ym),
    ).fetchone()
    if row and row["status"] == "LOCKED":
        return True, f"{period_ym} ({row['month_label']})"
    return False, period_ym


def _compute_amounts(data: Dict[str, Any]) -> Dict[str, float]:
    gross = round(float(data.get("gross_amount", 0.0) or 0.0), 2)
    tds = round(float(data.get("tds_amount", 0.0) or 0.0), 2)
    gst_tds = round(float(data.get("gst_tds_amount", 0.0) or 0.0), 2)
    sec = round(float(data.get("security_deposit", 0.0) or 0.0), 2)
    other = round(float(data.get("other_deductions", 0.0) or 0.0), 2)
    deductions = round(tds + gst_tds + sec + other, 2)
    if deductions > gross:
        raise ValueError(f"Total deductions (₹{deductions:,.2f}) cannot exceed Gross Amount (₹{gross:,.2f}).")
    net = round(gross - deductions, 2)
    return {
        "gross_amount": gross,
        "tds_amount": tds,
        "gst_tds_amount": gst_tds,
        "security_deposit": sec,
        "other_deductions": other,
        "deductions_amount": deductions,
        "net_amount": net,
    }


def _check_voucher_free(conn: sqlite3.Connection, fy_label: str, voucher_no: str, entry_id: int = 0) -> None:
    if conn.execute(
        "SELECT 1 FROM cashbook_entries WHERE fy_label = ? AND voucher_no = ? COLLATE NOCASE AND id != ?",
        (fy_label, voucher_no.strip(), entry_id),
    ).fetchone():
        raise ValueError(f"Voucher number {voucher_no.strip()} already exists.")


def next_voucher_no(db_path: Path | str, fy_label: str = "2026-27") -> str:
    """Highest VCH-YYYY-NNN for this FY (including deleted ones in the audit log) plus one."""
    year_prefix = fy_label.split("-")[0]
    pattern = re.compile(rf"VCH-{year_prefix}-(\d+)")
    with db_session(db_path) as conn:
        texts = [
            r[0]
            for r in conn.execute(
                "SELECT voucher_no FROM cashbook_entries WHERE fy_label = ? UNION ALL SELECT summary FROM audit_log",
                (fy_label,),
            )
        ]
    nums = [int(n) for t in texts for n in pattern.findall(t or "")]
    return f"VCH-{year_prefix}-{max(nums, default=0) + 1:03d}"


def create_cashbook_entry(
    db_path: Path | str,
    data: Dict[str, Any],
    actor_username: str,
    actor_role: str,
    submit_immediately: bool = False,
) -> int:
    """Create a DRAFT or PENDING cashbook entry, enforcing period locks."""
    fy_label = data.get("fy_label", "2026-27")
    entry_kind = data.get("entry_kind", "NORMAL")
    parent_entry_id = data.get("parent_entry_id")
    correction_reason = (data.get("correction_reason") or "").strip()

    if entry_kind == "CORRECTION":
        if not parent_entry_id:
            raise ValueError("Correction / Adjustment entry must link to an original entry.")
        if not correction_reason:
            raise ValueError("Correction / Adjustment entry requires a clear reason.")

    amounts = _compute_amounts(data)
    status = "PENDING" if submit_immediately else "DRAFT"
    ts = now_iso()

    with db_session(db_path) as conn:
        locked, period_desc = is_date_in_locked_period(conn, fy_label, data["txn_date"])
        if locked:
            raise PermissionError(
                f"Period {period_desc} is LOCKED. Date the entry (or correction) in an open period."
            )
        if entry_kind == "CORRECTION" and parent_entry_id:
            parent = conn.execute("SELECT id, status, voucher_no FROM cashbook_entries WHERE id = ?", (parent_entry_id,)).fetchone()
            if not parent:
                raise ValueError(f"Parent entry ID {parent_entry_id} not found.")
            if parent["status"] != "APPROVED":
                raise ValueError("Correction entries can only be linked to APPROVED entries.")

        _check_voucher_free(conn, fy_label, data["voucher_no"])

        cur = conn.execute(
            """
            INSERT INTO cashbook_entries (
                fy_label, txn_date, voucher_no, account_head, fund_source, narration,
                txn_type, mode_column, payment_submode, party_name, utr_no, cheque_no,
                gross_amount, tds_amount, gst_tds_amount, security_deposit,
                other_deductions, deductions_amount, net_amount,
                doc_ref, doc_filename, advance_id,
                entry_kind, parent_entry_id, correction_reason,
                status, is_locked, created_by, created_at, submitted_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)
            """,
            (
                fy_label,
                data["txn_date"],
                data["voucher_no"].strip(),
                data["account_head"],
                data["fund_source"],
                data["narration"].strip(),
                data["txn_type"],
                data["mode_column"],
                data.get("payment_submode", "NEFT"),
                (data.get("party_name") or "").strip(),
                (data.get("utr_no") or "").strip().upper(),
                (data.get("cheque_no") or "").strip(),
                amounts["gross_amount"],
                amounts["tds_amount"],
                amounts["gst_tds_amount"],
                amounts["security_deposit"],
                amounts["other_deductions"],
                amounts["deductions_amount"],
                amounts["net_amount"],
                (data.get("doc_ref") or "").strip(),
                (data.get("doc_filename") or "").strip(),
                data.get("advance_id") or None,
                entry_kind,
                parent_entry_id,
                correction_reason,
                status,
                actor_username,
                ts,
                ts if submit_immediately else None,
                ts,
            ),
        )
        new_id = int(cur.lastrowid)
        new_row = dict(conn.execute("SELECT * FROM cashbook_entries WHERE id = ?", (new_id,)).fetchone())
        action_name = "CREATE_CORRECTION_ENTRY" if entry_kind == "CORRECTION" else "CREATE_CASHBOOK_ENTRY"
        log_audit(
            conn,
            actor_username,
            actor_role,
            action_name,
            "cashbook_entries",
            new_id,
            f"Created {entry_kind} {data['txn_type']} ({data['mode_column']}) voucher {data['voucher_no']} for Net ₹{amounts['net_amount']:,.2f} [{status}]",
            old_values={},
            new_values=new_row,
        )
        return new_id


def update_cashbook_entry(
    db_path: Path | str,
    entry_id: int,
    data: Dict[str, Any],
    actor_username: str,
    actor_role: str,
    submit_immediately: bool = False,
) -> None:
    """Update a DRAFT or REJECTED entry. Strictly blocks editing APPROVED/LOCKED entries."""
    amounts = _compute_amounts(data)
    with db_session(db_path) as conn:
        old = conn.execute("SELECT * FROM cashbook_entries WHERE id = ?", (entry_id,)).fetchone()
        if not old:
            raise ValueError(f"Cashbook entry {entry_id} not found.")
        old_dict = dict(old)
        if old_dict["is_locked"] == 1 or old_dict["status"] == "APPROVED":
            raise PermissionError(
                f"Voucher {old_dict['voucher_no']} is APPROVED and LOCKED. Direct edits are prohibited; create a Correction / Adjustment Entry instead."
            )
        if old_dict["status"] == "PENDING" and actor_role == "CLERK":
            raise PermissionError("Entry is pending Checker review and cannot be edited by Maker unless rejected.")

        locked, period_desc = is_date_in_locked_period(conn, old_dict["fy_label"], data["txn_date"])
        if locked:
            raise PermissionError(f"Period {period_desc} is LOCKED. Cannot move or edit regular entry into a locked period.")

        _check_voucher_free(conn, old_dict["fy_label"], data["voucher_no"], entry_id)
        new_status = "PENDING" if submit_immediately else "DRAFT"
        ts = now_iso()
        conn.execute(
            """
            UPDATE cashbook_entries
            SET txn_date = ?, voucher_no = ?, account_head = ?, fund_source = ?, narration = ?,
                txn_type = ?, mode_column = ?, payment_submode = ?, party_name = ?,
                utr_no = ?, cheque_no = ?,
                gross_amount = ?, tds_amount = ?, gst_tds_amount = ?, security_deposit = ?,
                other_deductions = ?, deductions_amount = ?, net_amount = ?,
                doc_ref = ?, doc_filename = ?, advance_id = ?,
                status = ?, submitted_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                data["txn_date"],
                data["voucher_no"].strip(),
                data["account_head"],
                data["fund_source"],
                data["narration"].strip(),
                data["txn_type"],
                data["mode_column"],
                data.get("payment_submode", "NEFT"),
                (data.get("party_name") or "").strip(),
                (data.get("utr_no") or "").strip().upper(),
                (data.get("cheque_no") or "").strip(),
                amounts["gross_amount"],
                amounts["tds_amount"],
                amounts["gst_tds_amount"],
                amounts["security_deposit"],
                amounts["other_deductions"],
                amounts["deductions_amount"],
                amounts["net_amount"],
                (data.get("doc_ref") or "").strip(),
                (data.get("doc_filename") or "").strip(),
                data.get("advance_id") or None,
                new_status,
                ts if submit_immediately else old_dict["submitted_at"],
                ts,
                entry_id,
            ),
        )
        new_dict = dict(conn.execute("SELECT * FROM cashbook_entries WHERE id = ?", (entry_id,)).fetchone())
        log_audit(
            conn,
            actor_username,
            actor_role,
            "UPDATE_CASHBOOK_ENTRY",
            "cashbook_entries",
            entry_id,
            f"Updated draft/rejected voucher {data['voucher_no']} (status -> {new_status})",
            old_values=old_dict,
            new_values=new_dict,
        )


def delete_draft_entry(
    db_path: Path | str,
    entry_id: int,
    actor_username: str,
    actor_role: str,
) -> None:
    """Delete only a DRAFT or REJECTED entry. APPROVED/LOCKED entries can never be deleted."""
    with db_session(db_path) as conn:
        old = conn.execute("SELECT * FROM cashbook_entries WHERE id = ?", (entry_id,)).fetchone()
        if not old:
            raise ValueError(f"Cashbook entry {entry_id} not found.")
        old_dict = dict(old)
        if old_dict["is_locked"] == 1 or old_dict["status"] == "APPROVED":
            raise PermissionError("APPROVED / LOCKED entries cannot be deleted.")
        if old_dict["status"] == "PENDING" and actor_role == "CLERK":
            raise PermissionError("Submitted entries awaiting approval cannot be deleted by Clerk.")
        conn.execute("DELETE FROM cashbook_entries WHERE id = ?", (entry_id,))
        log_audit(
            conn,
            actor_username,
            actor_role,
            "DELETE_DRAFT_ENTRY",
            "cashbook_entries",
            entry_id,
            f"Deleted {old_dict['status']} voucher {old_dict['voucher_no']}",
            old_values=old_dict,
            new_values={},
        )


def submit_cashbook_entry(
    db_path: Path | str,
    entry_id: int,
    actor_username: str,
    actor_role: str,
) -> None:
    """Submit a DRAFT or REJECTED entry to the Checker queue."""
    with db_session(db_path) as conn:
        old = conn.execute("SELECT * FROM cashbook_entries WHERE id = ?", (entry_id,)).fetchone()
        if not old:
            raise ValueError(f"Entry {entry_id} not found.")
        old_dict = dict(old)
        if old_dict["status"] not in ("DRAFT", "REJECTED"):
            raise ValueError(f"Only DRAFT or REJECTED entries can be submitted (current: {old_dict['status']}).")
        ts = now_iso()
        conn.execute(
            "UPDATE cashbook_entries SET status = 'PENDING', submitted_at = ?, updated_at = ? WHERE id = ?",
            (ts, ts, entry_id),
        )
        new_dict = dict(conn.execute("SELECT * FROM cashbook_entries WHERE id = ?", (entry_id,)).fetchone())
        log_audit(
            conn,
            actor_username,
            actor_role,
            "SUBMIT_CASHBOOK_ENTRY",
            "cashbook_entries",
            entry_id,
            f"Submitted voucher {old_dict['voucher_no']} for Checker approval",
            old_values=old_dict,
            new_values=new_dict,
        )


def review_cashbook_entry(
    db_path: Path | str,
    entry_id: int,
    decision: str,
    actor_username: str,
    actor_role: str,
    remarks: str = "",
) -> None:
    """Checker (Accounts Officer / Admin) approves or rejects a PENDING/DRAFT entry.

    APPROVAL locks the entry (`is_locked = 1`) permanently from direct edits.
    """
    if actor_role not in ("ACCOUNTS_OFFICER", "ADMIN"):
        raise PermissionError("Only Accounts Officer (Checker) or Admin can approve or reject entries.")
    if decision not in ("APPROVED", "REJECTED"):
        raise ValueError("Decision must be APPROVED or REJECTED.")
    if decision == "REJECTED" and not remarks.strip():
        raise ValueError("Rejection requires remarks explaining the reason.")

    with db_session(db_path) as conn:
        old = conn.execute("SELECT * FROM cashbook_entries WHERE id = ?", (entry_id,)).fetchone()
        if not old:
            raise ValueError(f"Entry {entry_id} not found.")
        old_dict = dict(old)
        if old_dict["status"] == "APPROVED":
            raise ValueError("Entry is already APPROVED and locked.")
        if old_dict["status"] != "PENDING":
            raise ValueError(f"Cannot review entry with status {old_dict['status']}.")

        if old_dict["created_by"] == actor_username:
            raise PermissionError("Maker-Checker: you cannot review a voucher you created.")

        locked, period_desc = is_date_in_locked_period(conn, old_dict["fy_label"], old_dict["txn_date"])
        if locked:
            raise PermissionError(
                f"Cannot approve regular entry dated {old_dict['txn_date']} because period {period_desc} is LOCKED."
            )

        ts = now_iso()
        is_locked = 1 if decision == "APPROVED" else 0
        conn.execute(
            """
            UPDATE cashbook_entries
            SET status = ?, is_locked = ?, reviewed_by = ?, reviewed_at = ?, review_remarks = ?, updated_at = ?
            WHERE id = ?
            """,
            (decision, is_locked, actor_username, ts, remarks.strip(), ts, entry_id),
        )
        new_dict = dict(conn.execute("SELECT * FROM cashbook_entries WHERE id = ?", (entry_id,)).fetchone())
        log_audit(
            conn,
            actor_username,
            actor_role,
            f"{decision}_CASHBOOK_ENTRY",
            "cashbook_entries",
            entry_id,
            f"{decision} voucher {old_dict['voucher_no']} (Net ₹{old_dict['net_amount']:,.2f})"
            + (f" — {remarks.strip()}" if remarks.strip() else ""),
            old_values=old_dict,
            new_values=new_dict,
        )


def list_cashbook_entries(
    db_path: Path | str,
    fy_label: str = "2026-27",
    statuses: Optional[Iterable[str]] = None,
    mode_column: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Fetch cashbook entries ordered chronologically."""
    sql = "SELECT * FROM cashbook_entries WHERE fy_label = ?"
    params: List[Any] = [fy_label]
    if statuses:
        st_list = list(statuses)
        placeholders = ",".join("?" for _ in st_list)
        sql += f" AND status IN ({placeholders})"
        params.extend(st_list)
    if mode_column:
        sql += " AND mode_column = ?"
        params.append(mode_column)
    sql += " ORDER BY txn_date ASC, id ASC"
    with db_session(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]


def get_cashbook_with_balances(
    db_path: Path | str,
    fy_label: str = "2026-27",
    include_pending: bool = False,
    upto_date: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, float]]:
    """Compute running Cash and Bank balances for every ledger entry.

    Approved entries always contribute; drafts/pending are included only when
    `include_pending=True` (provisional view).
    """
    cfg = get_fy_config(db_path, fy_label)
    if not cfg:
        return [], {"opening_cash": 0.0, "opening_bank": 0.0, "closing_cash": 0.0, "closing_bank": 0.0}

    statuses = ["APPROVED", "PENDING", "DRAFT"] if include_pending else ["APPROVED"]
    entries = list_cashbook_entries(db_path, fy_label=fy_label, statuses=statuses)

    running_cash = float(cfg["opening_cash"])
    running_bank = float(cfg["opening_bank"])
    enriched: List[Dict[str, Any]] = []

    for row in entries:
        if upto_date and row["txn_date"] > upto_date:
            continue
        delta = float(row["net_amount"]) if row["txn_type"] == "RECEIPT" else -float(row["net_amount"])
        cash_in = float(row["net_amount"]) if (row["mode_column"] == "CASH" and row["txn_type"] == "RECEIPT") else 0.0
        cash_out = float(row["net_amount"]) if (row["mode_column"] == "CASH" and row["txn_type"] == "PAYMENT") else 0.0
        bank_in = float(row["net_amount"]) if (row["mode_column"] == "BANK" and row["txn_type"] == "RECEIPT") else 0.0
        bank_out = float(row["net_amount"]) if (row["mode_column"] == "BANK" and row["txn_type"] == "PAYMENT") else 0.0

        if row["mode_column"] == "CASH":
            running_cash = round(running_cash + delta, 2)
        else:
            running_bank = round(running_bank + delta, 2)

        item = dict(row)
        item["cash_receipt"] = round(cash_in, 2)
        item["cash_payment"] = round(cash_out, 2)
        item["bank_receipt"] = round(bank_in, 2)
        item["bank_payment"] = round(bank_out, 2)
        item["running_cash_balance"] = running_cash
        item["running_bank_balance"] = running_bank
        item["total_running_balance"] = round(running_cash + running_bank, 2)
        enriched.append(item)

    summary = {
        "opening_cash": round(float(cfg["opening_cash"]), 2),
        "opening_bank": round(float(cfg["opening_bank"]), 2),
        "closing_cash": running_cash,
        "closing_bank": running_bank,
        "total_closing": round(running_cash + running_bank, 2),
    }
    return enriched, summary


def create_allotment(
    db_path: Path | str,
    data: Dict[str, Any],
    actor_username: str,
    actor_role: str,
    approve_now: bool = False,
) -> int:
    """Record a Budget Allotment / LoC / Sanction separately from actual cash receipts."""
    if approve_now:
        raise PermissionError("Maker-Checker: a second person must approve an allotment.")
    status = "APPROVED" if approve_now else "PENDING"
    ts = now_iso()
    with db_session(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO allotments (
                fy_label, sanction_no, sanction_date, account_head, fund_source,
                sanctioned_amount, remarks, status, created_by, approved_by, approved_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data.get("fy_label", "2026-27"),
                data["sanction_no"].strip(),
                data["sanction_date"],
                data["account_head"],
                data["fund_source"],
                round(float(data["sanctioned_amount"]), 2),
                (data.get("remarks") or "").strip(),
                status,
                actor_username,
                actor_username if approve_now else None,
                ts if approve_now else None,
                ts,
            ),
        )
        new_id = int(cur.lastrowid)
        log_audit(
            conn,
            actor_username,
            actor_role,
            "CREATE_ALLOTMENT",
            "allotments",
            new_id,
            f"Recorded sanction {data['sanction_no']} for ₹{float(data['sanctioned_amount']):,.2f} ({status})",
            old_values={},
            new_values=data,
        )
        return new_id


def approve_allotment(
    db_path: Path | str,
    allotment_id: int,
    decision: str,
    actor_username: str,
    actor_role: str,
) -> None:
    """Approve or reject a pending budget allotment."""
    if actor_role not in ("ACCOUNTS_OFFICER", "ADMIN"):
        raise PermissionError("Only Accounts Officer or Admin can approve allotments.")
    if decision not in ("APPROVED", "REJECTED"):
        raise ValueError("Decision must be APPROVED or REJECTED.")
    with db_session(db_path) as conn:
        old = conn.execute("SELECT * FROM allotments WHERE id = ?", (allotment_id,)).fetchone()
        if not old:
            raise ValueError("Allotment not found.")
        old_dict = dict(old)
        if old_dict["status"] != "PENDING":
            raise ValueError("Only PENDING allotments can be approved or rejected.")
        if old_dict["created_by"] == actor_username:
            raise PermissionError("Maker-Checker: you cannot review an allotment you created.")
        conn.execute(
            "UPDATE allotments SET status = ?, approved_by = ?, approved_at = ? WHERE id = ?",
            (decision, actor_username, now_iso(), allotment_id),
        )
        log_audit(
            conn,
            actor_username,
            actor_role,
            f"{decision}_ALLOTMENT",
            "allotments",
            allotment_id,
            f"{decision} allotment {old_dict['sanction_no']} (₹{old_dict['sanctioned_amount']:,.2f})",
            old_values=old_dict,
            new_values={"status": decision},
        )


def list_allotments(db_path: Path | str, fy_label: str = "2026-27") -> List[Dict[str, Any]]:
    """Return all allotment / LoC entries for an FY."""
    with db_session(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM allotments WHERE fy_label = ? ORDER BY sanction_date ASC, id ASC",
            (fy_label,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_allotment_vs_receipt_summary(db_path: Path | str, fy_label: str = "2026-27") -> List[Dict[str, Any]]:
    """Aggregate Budget Allotment vs Actual Receipts vs Expenditure vs Available Balances by Head & Fund Source."""
    with db_session(db_path) as conn:
        allot_rows = conn.execute(
            """
            SELECT account_head, fund_source, SUM(sanctioned_amount) AS sanctioned_allotment
            FROM allotments
            WHERE fy_label = ? AND status = 'APPROVED'
            GROUP BY account_head, fund_source
            """,
            (fy_label,),
        ).fetchall()

        cb_rows = conn.execute(
            """
            SELECT account_head, fund_source,
                   SUM(CASE WHEN txn_type = 'RECEIPT' THEN net_amount ELSE 0 END) AS actual_receipts,
                   SUM(CASE WHEN txn_type = 'PAYMENT' THEN net_amount ELSE 0 END) AS net_expenditure,
                   SUM(CASE WHEN txn_type = 'PAYMENT' THEN gross_amount ELSE 0 END) AS gross_expenditure
            FROM cashbook_entries
            WHERE fy_label = ? AND status = 'APPROVED'
            GROUP BY account_head, fund_source
            """,
            (fy_label,),
        ).fetchall()

    combined: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for r in allot_rows:
        key = (r["account_head"], r["fund_source"])
        combined[key] = {
            "account_head": r["account_head"],
            "fund_source": r["fund_source"],
            "sanctioned_allotment": round(float(r["sanctioned_allotment"] or 0.0), 2),
            "actual_receipts": 0.0,
            "net_expenditure": 0.0,
            "gross_expenditure": 0.0,
        }
    for r in cb_rows:
        key = (r["account_head"], r["fund_source"])
        if key not in combined:
            combined[key] = {
                "account_head": r["account_head"],
                "fund_source": r["fund_source"],
                "sanctioned_allotment": 0.0,
                "actual_receipts": 0.0,
                "net_expenditure": 0.0,
                "gross_expenditure": 0.0,
            }
        combined[key]["actual_receipts"] = round(float(r["actual_receipts"] or 0.0), 2)
        combined[key]["net_expenditure"] = round(float(r["net_expenditure"] or 0.0), 2)
        combined[key]["gross_expenditure"] = round(float(r["gross_expenditure"] or 0.0), 2)

    results = []
    for item in sorted(combined.values(), key=lambda x: (x["account_head"], x["fund_source"])):
        allot = item["sanctioned_allotment"]
        rec = item["actual_receipts"]
        exp = item["net_expenditure"]
        item["unreleased_allotment"] = round(allot - rec, 2)
        item["available_allotment_balance"] = round(allot - exp, 2)
        item["available_cash_balance"] = round(rec - exp, 2)
        results.append(item)
    return results


def create_advance(
    db_path: Path | str,
    data: Dict[str, Any],
    actor_username: str,
    actor_role: str,
) -> int:
    """Create a staff/agency advance record."""
    if float(data["issued_amount"]) <= 0:
        raise ValueError("Advance amount must be greater than zero.")
    ts = now_iso()
    with db_session(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO advances (
                advance_code, fy_label, issue_date, staff_or_agency, designation,
                purpose, account_head, fund_source, linked_voucher_no,
                issued_amount, adjusted_amount, due_date, status, remarks,
                created_by, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0, ?, 'OPEN', ?, ?, ?)
            """,
            (
                data["advance_code"].strip().upper(),
                data.get("fy_label", "2026-27"),
                data["issue_date"],
                data["staff_or_agency"].strip(),
                (data.get("designation") or "").strip(),
                data["purpose"].strip(),
                data["account_head"],
                data["fund_source"],
                (data.get("linked_voucher_no") or "").strip(),
                round(float(data["issued_amount"]), 2),
                data["due_date"],
                (data.get("remarks") or "").strip(),
                actor_username,
                ts,
            ),
        )
        new_id = int(cur.lastrowid)
        log_audit(
            conn,
            actor_username,
            actor_role,
            "CREATE_ADVANCE",
            "advances",
            new_id,
            f"Issued advance {data['advance_code']} to {data['staff_or_agency']} for ₹{float(data['issued_amount']):,.2f}",
            old_values={},
            new_values=data,
        )
        return new_id


def record_advance_adjustment(
    db_path: Path | str,
    advance_id: int,
    adj_date: str,
    voucher_no: str,
    amount_adjusted: float,
    remarks: str,
    actor_username: str,
    actor_role: str,
) -> int:
    """Record a partial or full adjustment against an advance."""
    amt = round(float(amount_adjusted), 2)
    if amt <= 0:
        raise ValueError("Adjustment amount must be greater than zero.")
    with db_session(db_path) as conn:
        adv = conn.execute("SELECT * FROM advances WHERE id = ?", (advance_id,)).fetchone()
        if not adv:
            raise ValueError("Advance not found.")
        adv_dict = dict(adv)
        pending = round(float(adv_dict["issued_amount"]) - float(adv_dict["adjusted_amount"]), 2)
        if amt > pending + 0.01:
            raise ValueError(f"Adjustment (₹{amt:,.2f}) exceeds pending balance (₹{pending:,.2f}).")

        cur = conn.execute(
            """
            INSERT INTO advance_adjustments (advance_id, adj_date, voucher_no, amount_adjusted, remarks, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (advance_id, adj_date, voucher_no.strip(), amt, remarks.strip(), actor_username, now_iso()),
        )
        new_adjusted = round(float(adv_dict["adjusted_amount"]) + amt, 2)
        new_status = "SETTLED" if new_adjusted >= float(adv_dict["issued_amount"]) - 0.01 else "PARTIAL"
        conn.execute(
            "UPDATE advances SET adjusted_amount = ?, status = ?, last_adjustment_date = ? WHERE id = ?",
            (new_adjusted, new_status, adj_date, advance_id),
        )
        log_audit(
            conn,
            actor_username,
            actor_role,
            "ADJUST_ADVANCE",
            "advances",
            advance_id,
            f"Adjusted ₹{amt:,.2f} against {adv_dict['advance_code']} (Voucher: {voucher_no}) -> {new_status}",
            old_values={"adjusted_amount": adv_dict["adjusted_amount"], "status": adv_dict["status"]},
            new_values={"adjusted_amount": new_adjusted, "status": new_status, "voucher_no": voucher_no},
        )
        return int(cur.lastrowid)


def list_advances_with_ageing(
    db_path: Path | str,
    fy_label: str = "2026-27",
    as_of_date: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """List advances with pending balance and ageing days as of `as_of_date`."""
    ref_dt = date.fromisoformat(as_of_date) if as_of_date else date.today()
    with db_session(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM advances WHERE fy_label = ? ORDER BY issue_date ASC, id ASC",
            (fy_label,),
        ).fetchall()
    result = []
    for r in rows:
        item = dict(r)
        pending = round(float(item["issued_amount"]) - float(item["adjusted_amount"]), 2)
        issue_dt = date.fromisoformat(item["issue_date"])
        age_days = max(0, (ref_dt - issue_dt).days)
        item["pending_balance"] = pending
        item["ageing_days"] = age_days if pending > 0 else 0
        if pending <= 0:
            item["ageing_bucket"] = "Settled"
        elif age_days <= 30:
            item["ageing_bucket"] = "0–30 Days"
        elif age_days <= 90:
            item["ageing_bucket"] = "31–90 Days"
        else:
            item["ageing_bucket"] = ">90 Days (Overdue)"
        result.append(item)
    return result


def list_advance_adjustments(db_path: Path | str, advance_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """List advance adjustment history."""
    with db_session(db_path) as conn:
        if advance_id is not None:
            rows = conn.execute(
                "SELECT * FROM advance_adjustments WHERE advance_id = ? ORDER BY adj_date DESC, id DESC",
                (advance_id,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM advance_adjustments ORDER BY adj_date DESC, id DESC").fetchall()
        return [dict(r) for r in rows]


def insert_bank_statement_batch(
    db_path: Path | str,
    fy_label: str,
    batch_name: str,
    source_type: str,
    file_name: str,
    lines: List[Dict[str, Any]],
    actor_username: str,
    actor_role: str,
) -> Tuple[int, int, int]:
    """Import standardised bank statement lines, skipping exact duplicates by row_hash.

    Returns `(batch_id, inserted_count, skipped_duplicates)`.
    """
    ts = now_iso()
    with db_session(db_path) as conn:
        existing_hashes = {
            r["row_hash"]
            for r in conn.execute("SELECT row_hash FROM bank_statement_lines WHERE fy_label = ?", (fy_label,)).fetchall()
            if r["row_hash"]
        }
        cur = conn.execute(
            """
            INSERT INTO bank_statements (fy_label, batch_name, source_type, file_name, imported_by, imported_at, row_count)
            VALUES (?, ?, ?, ?, ?, ?, 0)
            """,
            (fy_label, batch_name.strip(), source_type, file_name, actor_username, ts),
        )
        batch_id = int(cur.lastrowid)
        inserted = 0
        skipped = 0
        seen: Dict[str, int] = {}
        for line in lines:
            debit = round(float(line.get("debit_amount", 0.0) or 0.0), 2)
            credit = round(float(line.get("credit_amount", 0.0) or 0.0), 2)
            if debit > 0 and credit == 0:
                direction = "DEBIT"
                amount = debit
            elif credit > 0 and debit == 0:
                direction = "CREDIT"
                amount = credit
            else:
                direction = line.get("txn_direction") or ("CREDIT" if credit >= debit else "DEBIT")
                amount = round(max(debit, credit), 2)
            if amount <= 0:
                continue

            row_hash_src = (
                f"{fy_label}|{line['txn_date']}|{direction}|{amount:.2f}|"
                f"{(line.get('utr_no') or '').strip().upper()}|{(line.get('cheque_no') or '').strip()}|"
                f"{line['narration'].strip().upper()[:80]}"
            )
            if line.get("balance_amount") is not None:
                row_hash_src += f"|{float(line['balance_amount']):.2f}"
            # identical rows within one file are separate transactions
            seen[row_hash_src] = seen.get(row_hash_src, 0) + 1
            if seen[row_hash_src] > 1:
                row_hash_src += f"|#{seen[row_hash_src]}"
            row_hash = hashlib.sha256(row_hash_src.encode("utf-8")).hexdigest()[:24]
            if row_hash in existing_hashes:
                skipped += 1
                continue
            existing_hashes.add(row_hash)

            conn.execute(
                """
                INSERT INTO bank_statement_lines (
                    batch_id, fy_label, txn_date, value_date, narration, utr_no, cheque_no,
                    debit_amount, credit_amount, balance_amount, txn_direction, amount, row_hash, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch_id,
                    fy_label,
                    line["txn_date"],
                    line.get("value_date") or line["txn_date"],
                    line["narration"].strip(),
                    (line.get("utr_no") or "").strip().upper(),
                    (line.get("cheque_no") or "").strip(),
                    debit,
                    credit,
                    float(line["balance_amount"]) if line.get("balance_amount") is not None else None,
                    direction,
                    amount,
                    row_hash,
                    ts,
                ),
            )
            inserted += 1

        conn.execute("UPDATE bank_statements SET row_count = ? WHERE id = ?", (inserted, batch_id))
        log_audit(
            conn,
            actor_username,
            actor_role,
            "IMPORT_BANK_STATEMENT",
            "bank_statements",
            batch_id,
            f"Imported bank statement '{batch_name}' ({source_type}): {inserted} new lines, {skipped} duplicates skipped",
            old_values={},
            new_values={"batch_id": batch_id, "inserted": inserted, "skipped": skipped},
        )
        return batch_id, inserted, skipped


def list_bank_lines(db_path: Path | str, fy_label: str = "2026-27") -> List[Dict[str, Any]]:
    """Return all imported bank statement lines ordered chronologically."""
    with db_session(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM bank_statement_lines WHERE fy_label = ? ORDER BY txn_date ASC, id ASC",
            (fy_label,),
        ).fetchall()
        return [dict(r) for r in rows]


def list_bank_batches(db_path: Path | str, fy_label: str = "2026-27") -> List[Dict[str, Any]]:
    """Return bank statement import batches."""
    with db_session(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM bank_statements WHERE fy_label = ? ORDER BY id DESC",
            (fy_label,),
        ).fetchall()
        return [dict(r) for r in rows]


def list_matches(
    db_path: Path | str,
    fy_label: str = "2026-27",
    statuses: Optional[Iterable[str]] = None,
) -> List[Dict[str, Any]]:
    """Return reconciliation matches joined with basic cashbook & bank details."""
    sql = """
        SELECT m.*,
               c.txn_date AS cb_date, c.voucher_no AS cb_voucher_no, c.narration AS cb_narration,
               c.txn_type AS cb_txn_type, c.utr_no AS cb_utr, c.cheque_no AS cb_cheque,
               c.gross_amount AS cb_gross, c.deductions_amount AS cb_deductions, c.net_amount AS cb_net,
               c.party_name AS cb_party,
               b.txn_date AS bk_date, b.narration AS bk_narration, b.txn_direction AS bk_direction,
               b.utr_no AS bk_utr, b.cheque_no AS bk_cheque, b.amount AS bk_amount
        FROM reconciliation_matches m
        LEFT JOIN cashbook_entries c ON m.cashbook_entry_id = c.id
        LEFT JOIN bank_statement_lines b ON m.bank_line_id = b.id
        WHERE m.fy_label = ?
    """
    params: List[Any] = [fy_label]
    if statuses:
        st_list = list(statuses)
        sql += f" AND m.status IN ({','.join('?' for _ in st_list)})"
        params.extend(st_list)
    sql += " ORDER BY m.status ASC, m.confidence_score DESC, m.id ASC"
    with db_session(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]


def save_match_suggestions(
    db_path: Path | str,
    fy_label: str,
    suggestions: List[Dict[str, Any]],
) -> int:
    """Replace stale SUGGESTED matches with freshly computed suggestions (never touching CONFIRMED/REJECTED)."""
    ts = now_iso()
    with db_session(db_path) as conn:
        conn.execute(
            "DELETE FROM reconciliation_matches WHERE fy_label = ? AND status = 'SUGGESTED'",
            (fy_label,),
        )
        rejected_pairs = {
            (r["cashbook_entry_id"], r["bank_line_id"])
            for r in conn.execute(
                "SELECT cashbook_entry_id, bank_line_id FROM reconciliation_matches WHERE fy_label = ? AND status = 'REJECTED'",
                (fy_label,),
            ).fetchall()
        }
        inserted = 0
        for s in suggestions:
            pair = (s.get("cashbook_entry_id"), s.get("bank_line_id"))
            if pair in rejected_pairs:
                continue
            conn.execute(
                """
                INSERT INTO reconciliation_matches (
                    fy_label, cashbook_entry_id, bank_line_id, match_group_id,
                    match_tier, confidence_score, match_reason, status,
                    amount_diff, remarks, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'SUGGESTED', ?, ?, ?)
                """,
                (
                    fy_label,
                    s.get("cashbook_entry_id"),
                    s.get("bank_line_id"),
                    s["match_group_id"],
                    s["match_tier"],
                    float(s.get("confidence_score", 0.0)),
                    s["match_reason"],
                    round(float(s.get("amount_diff", 0.0)), 2),
                    s.get("remarks", ""),
                    ts,
                ),
            )
            inserted += 1
        return inserted


def decide_match_group(
    db_path: Path | str,
    fy_label: str,
    match_group_id: str,
    decision: str,
    actor_username: str,
    actor_role: str,
    remarks: str = "",
) -> int:
    """Explicitly confirm or reject all rows belonging to a match_group_id."""
    if decision not in ("CONFIRMED", "REJECTED"):
        raise ValueError("Match decision must be CONFIRMED or REJECTED.")
    ts = now_iso()
    with db_session(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM reconciliation_matches WHERE fy_label = ? AND match_group_id = ? AND status = 'SUGGESTED'",
            (fy_label, match_group_id),
        ).fetchall()
        if not rows:
            raise ValueError(f"Match group {match_group_id} not found.")
        conn.execute(
            """
            UPDATE reconciliation_matches
            SET status = ?, confirmed_by = ?, confirmed_at = ?, remarks = COALESCE(NULLIF(?, ''), remarks)
            WHERE fy_label = ? AND match_group_id = ? AND status = 'SUGGESTED'
            """,
            (decision, actor_username, ts, remarks.strip(), fy_label, match_group_id),
        )
        if decision == "CONFIRMED":
            cb_ids = [r["cashbook_entry_id"] for r in rows if r["cashbook_entry_id"]]
            bk_ids = [r["bank_line_id"] for r in rows if r["bank_line_id"]]
            if cb_ids:
                conn.execute(
                    f"DELETE FROM reconciliation_matches WHERE fy_label = ? AND status = 'SUGGESTED' AND cashbook_entry_id IN ({','.join('?' for _ in cb_ids)})",
                    [fy_label, *cb_ids],
                )
            if bk_ids:
                conn.execute(
                    f"DELETE FROM reconciliation_matches WHERE fy_label = ? AND status = 'SUGGESTED' AND bank_line_id IN ({','.join('?' for _ in bk_ids)})",
                    [fy_label, *bk_ids],
                )
        log_audit(
            conn,
            actor_username,
            actor_role,
            f"MATCH_{decision}",
            "reconciliation_matches",
            match_group_id,
            f"{decision} match group {match_group_id}: {rows[0]['match_reason']}",
            old_values={"status": rows[0]["status"]},
            new_values={"status": decision, "remarks": remarks.strip()},
        )
        return len(rows)


def create_manual_match(
    db_path: Path | str,
    fy_label: str,
    cashbook_ids: List[int],
    bank_line_ids: List[int],
    reason: str,
    actor_username: str,
    actor_role: str,
) -> str:
    """Create and explicitly confirm a manual 1-to-1 or many-to-many reconciliation match."""
    if not cashbook_ids or not bank_line_ids:
        raise ValueError("Select at least one Cashbook entry and one Bank line to match.")
    ts = now_iso()
    group_id = f"MAN-{datetime.now().strftime('%Y%m%d%H%M%S%f')[:18]}"
    with db_session(db_path) as conn:
        cb_sum = conn.execute(
            f"SELECT COALESCE(SUM(net_amount), 0) AS s FROM cashbook_entries WHERE id IN ({','.join('?' for _ in cashbook_ids)})",
            cashbook_ids,
        ).fetchone()["s"]
        bk_sum = conn.execute(
            f"SELECT COALESCE(SUM(amount), 0) AS s FROM bank_statement_lines WHERE id IN ({','.join('?' for _ in bank_line_ids)})",
            bank_line_ids,
        ).fetchone()["s"]
        diff = round(float(cb_sum) - float(bk_sum), 2)

        for table, column, ids in (("cashbook_entries", "cashbook_entry_id", cashbook_ids), ("bank_statement_lines", "bank_line_id", bank_line_ids)):
            marks = ",".join("?" for _ in ids)
            if conn.execute(f"SELECT 1 FROM reconciliation_matches WHERE status = 'CONFIRMED' AND {column} IN ({marks})", ids).fetchone():
                raise ValueError("A selected item is already matched.")
        cbs = conn.execute(f"SELECT * FROM cashbook_entries WHERE id IN ({','.join('?' for _ in cashbook_ids)})", cashbook_ids).fetchall()
        bks = conn.execute(f"SELECT * FROM bank_statement_lines WHERE id IN ({','.join('?' for _ in bank_line_ids)})", bank_line_ids).fetchall()
        if len(cbs) != len(set(cashbook_ids)) or len(bks) != len(set(bank_line_ids)):
            raise ValueError("A selected item was not found.")
        if any(c["status"] != "APPROVED" or c["mode_column"] != "BANK" for c in cbs):
            raise ValueError("Only APPROVED bank-column vouchers can be matched.")
        directions = {"CREDIT" if c["txn_type"] == "RECEIPT" else "DEBIT" for c in cbs} | {b["txn_direction"] for b in bks}
        if len(directions) != 1:
            raise ValueError("Receipts match only bank credits, and payments only bank debits.")

        for cb_id in cashbook_ids:
            for bk_id in bank_line_ids:
                conn.execute(
                    """
                    INSERT INTO reconciliation_matches (
                        fy_label, cashbook_entry_id, bank_line_id, match_group_id,
                        match_tier, confidence_score, match_reason, status,
                        amount_diff, confirmed_by, confirmed_at, remarks, created_at
                    ) VALUES (?, ?, ?, ?, 'MANUAL', 1.0, ?, 'CONFIRMED', ?, ?, ?, 'Manual link by staff', ?)
                    """,
                    (fy_label, cb_id, bk_id, group_id, reason.strip() or "Manual reconciliation", diff, actor_username, ts, ts),
                )
        conn.execute(
            f"DELETE FROM reconciliation_matches WHERE fy_label = ? AND status = 'SUGGESTED' AND (cashbook_entry_id IN ({','.join('?' for _ in cashbook_ids)}) OR bank_line_id IN ({','.join('?' for _ in bank_line_ids)}))",
            [fy_label, *cashbook_ids, *bank_line_ids],
        )
        log_audit(
            conn,
            actor_username,
            actor_role,
            "MANUAL_MATCH_CONFIRMED",
            "reconciliation_matches",
            group_id,
            f"Manually matched CB {cashbook_ids} with Bank {bank_line_ids} (diff ₹{diff:,.2f}): {reason}",
            old_values={},
            new_values={"cashbook_ids": cashbook_ids, "bank_line_ids": bank_line_ids, "diff": diff},
        )
        return group_id


def resolve_exception(
    db_path: Path | str,
    fy_label: str,
    item_key: str,
    exception_type: str,
    action_taken: str,
    notes: str,
    actor_username: str,
    actor_role: str,
) -> None:
    """Record a staff review / resolution action on an exception queue item."""
    ts = now_iso()
    with db_session(db_path) as conn:
        conn.execute(
            """
            INSERT INTO exception_resolutions (fy_label, item_key, exception_type, action_taken, notes, resolved_by, resolved_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(fy_label, item_key, exception_type)
            DO UPDATE SET action_taken = excluded.action_taken, notes = excluded.notes,
                          resolved_by = excluded.resolved_by, resolved_at = excluded.resolved_at
            """,
            (fy_label, item_key, exception_type, action_taken, notes.strip(), actor_username, ts),
        )
        log_audit(
            conn,
            actor_username,
            actor_role,
            "RESOLVE_EXCEPTION",
            "exception_resolutions",
            item_key,
            f"Marked exception {exception_type} ({item_key}) as '{action_taken}': {notes.strip()}",
            old_values={},
            new_values={"action_taken": action_taken, "notes": notes.strip()},
        )


def list_exception_resolutions(db_path: Path | str, fy_label: str = "2026-27") -> Dict[Tuple[str, str], Dict[str, Any]]:
    """Return dict keyed by (item_key, exception_type) of recorded exception resolutions."""
    with db_session(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM exception_resolutions WHERE fy_label = ?",
            (fy_label,),
        ).fetchall()
        return {(r["item_key"], r["exception_type"]): dict(r) for r in rows}


def list_audit_logs(db_path: Path | str, limit: int = 300) -> List[Dict[str, Any]]:
    """Return newest audit log entries first."""
    with db_session(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]
