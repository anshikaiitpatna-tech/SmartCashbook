"""Synthetic Demo Dataset Seeder for District Administration, Khagaria.

Demo mode: auto-seeds on first run and supports one-click Reset / Re-seed.
Production mode: creates schema + three bootstrap accounts only (no synthetic transactions).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List

import config
import db
import matching


USER_ENV = {"clerk_khagaria": "CLERK_PASSWORD", "ao_khagaria": "AO_PASSWORD", "admin_khagaria": "ADMIN_PASSWORD"}


def _password(env: str) -> str:
    value = os.environ.get(env, "")
    if len(value) < 8:
        raise RuntimeError(f"Set the {env} environment variable (at least 8 characters).")
    return value


def reset_and_seed(db_path: Path | str = db.DEFAULT_DB_PATH) -> None:
    """Wipe and re-create a clean SQLite database populated with realistic Khagaria demo data.

    Only available in demo mode.
    """
    if config.is_production():
        raise PermissionError("Reset & Re-Seed is disabled in production mode.")
    for env in USER_ENV.values():
        _password(env)  # check before wiping anything
    p = Path(db_path)
    if p.exists():
        p.unlink()
    db.init_db(p)
    seed_demo_data(p)


def seed_bootstrap_users(db_path: Path | str = db.DEFAULT_DB_PATH) -> None:
    """Create the three initial accounts from env-var passwords (only if they do not exist)."""
    with db.db_session(db_path) as conn:
        for username, env, full_name, role, designation in (
            ("clerk_khagaria", "CLERK_PASSWORD", "Accounts Clerk", "CLERK", "Accounts Clerk (Nazarat / Maker)"),
            ("ao_khagaria", "AO_PASSWORD", "Accounts Officer", "ACCOUNTS_OFFICER", "Accounts Officer (Checker)"),
            ("admin_khagaria", "ADMIN_PASSWORD", "District Nazarat Officer", "ADMIN", "District Nazarat Officer (Admin)"),
        ):
            exists = conn.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone()
            if exists:
                continue
            db.create_user(conn, username, full_name, role, designation, _password(env))


def ensure_seeded(db_path: Path | str = db.DEFAULT_DB_PATH) -> bool:
    """Initialize DB. In demo mode seed full dataset if empty; in production only bootstrap users.

    Never overwrites passwords of existing users.
    Returns True if a fresh seed/bootstrap was performed.
    """
    for env in USER_ENV.values():
        _password(env)
    db.init_db(db_path)
    users = db.list_users(db_path, include_inactive=True)
    if users:
        # Existing DB: ensure bootstrap accounts exist but do NOT overwrite passwords
        seed_bootstrap_users(db_path)
        return False

    # Fresh database
    if config.is_demo():
        seed_demo_data(db_path)
    else:
        seed_bootstrap_users(db_path)
    return True


def seed_demo_data(db_path: Path | str = db.DEFAULT_DB_PATH) -> None:
    """Populate realistic FY 2026-27 data for District Administration, Khagaria."""
    fy = "2026-27"
    opening_cash = 45000.00
    opening_bank = 1850000.00

    with db.db_session(db_path) as conn:
        # 1. Users (PBKDF2-HMAC-SHA256 hashed passwords)
        db.create_user(
            conn,
            "clerk_khagaria",
            "Ramesh Kumar (रमेश कुमार)",
            "CLERK",
            "Accounts Clerk (Nazarat / Maker)",
            _password("CLERK_PASSWORD"),
        )
        db.create_user(
            conn,
            "ao_khagaria",
            "Sunita Verma (सुनीता वर्मा)",
            "ACCOUNTS_OFFICER",
            "Accounts Officer (Checker)",
            _password("AO_PASSWORD"),
        )
        db.create_user(
            conn,
            "admin_khagaria",
            "Rajeshwari Prasad (राजेश्वरी प्रसाद)",
            "ADMIN",
            "District Nazarat Officer (Admin)",
            _password("ADMIN_PASSWORD"),
        )

        # 2. Financial Year & Approved Opening Balances
        conn.execute(
            """
            INSERT INTO fy_config (
                fy_label, start_date, end_date, opening_cash, opening_bank,
                bank_name, bank_account_no, ifsc_code, office_name, is_approved, approved_by, approved_at, is_closed
            ) VALUES (?, '2026-04-01', '2027-03-31', ?, ?, ?, ?, ?, ?, 1, 'ao_khagaria', '2026-04-01 10:15:00', 0)
            """,
            (
                fy,
                opening_cash,
                opening_bank,
                "State Bank of India, Khagaria Main Branch",
                "30841290045",
                "SBIN0000112",
                "District Administration, Khagaria",
            ),
        )

        # 3. Monthly Period Locks (Apr-Oct 2026 LOCKED; Nov 2026 - Mar 2027 OPEN)
        locked_months = {"2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09", "2026-10"}
        for ym, mlabel in db.fy_months_for(fy):
            is_locked = ym in locked_months
            conn.execute(
                """
                INSERT INTO period_locks (fy_label, period_ym, month_label, status, locked_by, locked_at, remarks)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    fy,
                    ym,
                    mlabel,
                    "LOCKED" if is_locked else "OPEN",
                    "ao_khagaria" if is_locked else None,
                    f"{ym}-28 17:30:00" if is_locked else None,
                    "Monthly accounts closed & certified" if is_locked else "Active accounting period",
                ),
            )

        db.log_audit(
            conn,
            "ao_khagaria",
            "ACCOUNTS_OFFICER",
            "APPROVE_OPENING_BALANCES",
            "fy_config",
            fy,
            f"Approved FY {fy} Opening Balances (Cash ₹{opening_cash:,.2f}, Bank ₹{opening_bank:,.2f})",
            new_values={"opening_cash": opening_cash, "opening_bank": opening_bank},
            event_time="2026-04-01 10:15:00",
        )

        # 4. Budget Allotments / LoC (separate from actual receipts)
        allotment_rows = [
            ("LOC/EST/2026/01", "2026-04-05", db.ACCOUNT_HEADS[0], db.FUND_SOURCES[0], 2500000.00, "Establishment annual LoC"),
            ("LOC/SDRF/2026/07", "2026-07-12", db.ACCOUNT_HEADS[3], db.FUND_SOURCES[2], 5000000.00, "Flood relief contingency"),
            ("LOC/15FC/2026/03", "2026-05-20", db.ACCOUNT_HEADS[5], db.FUND_SOURCES[3], 1200000.00, "15th FC tied grant"),
            ("LOC/HEALTH/2026/02", "2026-06-01", db.ACCOUNT_HEADS[1], db.FUND_SOURCES[1], 800000.00, "PHC medicine procurement"),
            ("LOC/SW/2026/04", "2026-08-15", db.ACCOUNT_HEADS[2], db.FUND_SOURCES[0], 450000.00, "Social welfare pensions support"),
        ]
        for sanc, sdate, head, fund, amt, rem in allotment_rows:
            conn.execute(
                """
                INSERT INTO allotments (
                    fy_label, sanction_no, sanction_date, account_head, fund_source,
                    sanctioned_amount, remarks, status, created_by, approved_by, approved_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'APPROVED', 'clerk_khagaria', 'ao_khagaria', ?, ?)
                """,
                (fy, sanc, sdate, head, fund, amt, rem, f"{sdate} 11:00:00", f"{sdate} 10:00:00"),
            )

        # 5. Cashbook entries — realistic mix
        entries: List[Dict[str, Any]] = [
            # Opening-period receipts
            {"txn_date": "2026-04-08", "voucher_no": "VCH-2026-001", "account_head": db.ACCOUNT_HEADS[0], "fund_source": db.FUND_SOURCES[0],
             "narration": "State Plan LoC credit — Establishment", "txn_type": "RECEIPT", "mode_column": "BANK", "payment_submode": "NEFT",
             "party_name": "Treasury Khagaria", "utr_no": "SBINH26040810001", "gross_amount": 1250000.0, "status": "APPROVED"},
            {"txn_date": "2026-05-22", "voucher_no": "VCH-2026-002", "account_head": db.ACCOUNT_HEADS[5], "fund_source": db.FUND_SOURCES[3],
             "narration": "15th FC grant receipt", "txn_type": "RECEIPT", "mode_column": "BANK", "payment_submode": "NEFT",
             "party_name": "Finance Dept Bihar", "utr_no": "SBINH26052210002", "gross_amount": 600000.0, "status": "APPROVED"},
            {"txn_date": "2026-07-15", "voucher_no": "VCH-2026-003", "account_head": db.ACCOUNT_HEADS[3], "fund_source": db.FUND_SOURCES[2],
             "narration": "SDRF flood relief fund transfer", "txn_type": "RECEIPT", "mode_column": "BANK", "payment_submode": "RTGS",
             "party_name": "Disaster Management Authority", "utr_no": "SBINH26071510003", "gross_amount": 2500000.0, "status": "APPROVED"},
            # Payments
            {"txn_date": "2026-04-20", "voucher_no": "VCH-2026-004", "account_head": db.ACCOUNT_HEADS[0], "fund_source": db.FUND_SOURCES[0],
             "narration": "Office stationery & consumables", "txn_type": "PAYMENT", "mode_column": "BANK", "payment_submode": "NEFT",
             "party_name": "Khagaria Stationery Mart", "utr_no": "SBINH26042020001", "gross_amount": 15000.0, "status": "APPROVED"},
            {"txn_date": "2026-04-22", "voucher_no": "VCH-2026-005", "account_head": db.ACCOUNT_HEADS[0], "fund_source": db.FUND_SOURCES[0],
             "narration": "Office stationery (second bill — potential duplicate)", "txn_type": "PAYMENT", "mode_column": "BANK", "payment_submode": "NEFT",
             "party_name": "Khagaria Stationery Mart", "utr_no": "SBINH26042220002", "gross_amount": 15000.0, "status": "APPROVED"},
            {"txn_date": "2026-06-10", "voucher_no": "VCH-2026-006", "account_head": db.ACCOUNT_HEADS[1], "fund_source": db.FUND_SOURCES[1],
             "narration": "PHC medicine procurement — Q1", "txn_type": "PAYMENT", "mode_column": "BANK", "payment_submode": "PFMS",
             "party_name": "Bihar Medical Services Corp", "utr_no": "PFMS26061088001", "gross_amount": 180000.0, "tds_amount": 1800.0, "status": "APPROVED"},
            {"txn_date": "2026-08-05", "voucher_no": "VCH-2026-007", "account_head": db.ACCOUNT_HEADS[3], "fund_source": db.FUND_SOURCES[2],
             "narration": "Relief supply distribution — flood affected blocks", "txn_type": "PAYMENT", "mode_column": "BANK", "payment_submode": "NEFT",
             "party_name": "Relief Supplier Consortium", "utr_no": "SBINH26080530001", "gross_amount": 250000.0,
             "tds_amount": 5000.0, "gst_tds_amount": 5000.0, "status": "APPROVED"},
            {"txn_date": "2026-08-18", "voucher_no": "VCH-2026-008", "account_head": db.ACCOUNT_HEADS[0], "fund_source": db.FUND_SOURCES[0],
             "narration": "Vehicle hire for district inspection (stale cheque scenario)", "txn_type": "PAYMENT", "mode_column": "BANK", "payment_submode": "CHEQUE",
             "party_name": "Sharma Travels", "cheque_no": "441082", "gross_amount": 38500.0, "status": "APPROVED"},
            {"txn_date": "2026-09-12", "voucher_no": "VCH-2026-009", "account_head": db.ACCOUNT_HEADS[2], "fund_source": db.FUND_SOURCES[0],
             "narration": "Social welfare contingency disbursement", "txn_type": "PAYMENT", "mode_column": "CASH", "payment_submode": "CASH",
             "party_name": "Block Welfare Officer", "gross_amount": 12000.0, "status": "APPROVED"},
            {"txn_date": "2026-10-03", "voucher_no": "VCH-2026-010", "account_head": db.ACCOUNT_HEADS[5], "fund_source": db.FUND_SOURCES[3],
             "narration": "Capital works advance to contractor", "txn_type": "PAYMENT", "mode_column": "BANK", "payment_submode": "RTGS",
             "party_name": "M/s Koshi Builders", "utr_no": "SBINH26100340001", "gross_amount": 350000.0, "status": "APPROVED"},
            {"txn_date": "2026-11-05", "voucher_no": "VCH-2026-011", "account_head": db.ACCOUNT_HEADS[0], "fund_source": db.FUND_SOURCES[0],
             "narration": "PFMS salary / establishment payment", "txn_type": "PAYMENT", "mode_column": "BANK", "payment_submode": "PFMS",
             "party_name": "PFMS Batch Nov", "utr_no": "PFMS26110588009", "gross_amount": 420000.0, "status": "APPROVED"},
            {"txn_date": "2026-11-19", "voucher_no": "VCH-2026-012", "account_head": db.ACCOUNT_HEADS[0], "fund_source": db.FUND_SOURCES[0],
             "narration": "AMC computer systems — gross vs net edge case", "txn_type": "PAYMENT", "mode_column": "BANK", "payment_submode": "NEFT",
             "party_name": "Maurya Computer Systems", "utr_no": "SBINH26111911011", "gross_amount": 100000.0, "tds_amount": 2000.0, "status": "APPROVED"},
            {"txn_date": "2026-11-25", "voucher_no": "VCH-2026-013", "account_head": db.ACCOUNT_HEADS[0], "fund_source": db.FUND_SOURCES[0],
             "narration": "Office equipment purchase (unpresented cheque)", "txn_type": "PAYMENT", "mode_column": "BANK", "payment_submode": "CHEQUE",
             "party_name": "Bihar Office Solutions", "cheque_no": "441105", "gross_amount": 64000.0, "status": "APPROVED"},
            {"txn_date": "2026-11-28", "voucher_no": "VCH-2026-014", "account_head": db.ACCOUNT_HEADS[0], "fund_source": db.FUND_SOURCES[0],
             "narration": "NEFT to vendor — later reversed", "txn_type": "PAYMENT", "mode_column": "BANK", "payment_submode": "NEFT",
             "party_name": "Quick Supplies Co", "utr_no": "SBINH26112855001", "gross_amount": 42000.0, "status": "APPROVED"},
            {"txn_date": "2026-12-02", "voucher_no": "VCH-2026-015", "account_head": db.ACCOUNT_HEADS[0], "fund_source": db.FUND_SOURCES[5],
             "narration": "NEFT reversal / bounce credit", "txn_type": "RECEIPT", "mode_column": "BANK", "payment_submode": "NEFT",
             "party_name": "Quick Supplies Co", "utr_no": "SBINH26120255002", "gross_amount": 42000.0, "status": "APPROVED"},
            {"txn_date": "2026-12-05", "voucher_no": "VCH-2026-016", "account_head": db.ACCOUNT_HEADS[0], "fund_source": db.FUND_SOURCES[0],
             "narration": "Cash withdrawal for contingent expenses", "txn_type": "PAYMENT", "mode_column": "BANK", "payment_submode": "CASH",
             "party_name": "Self", "utr_no": "", "gross_amount": 20000.0, "status": "APPROVED"},
            {"txn_date": "2026-12-05", "voucher_no": "VCH-2026-017", "account_head": db.ACCOUNT_HEADS[0], "fund_source": db.FUND_SOURCES[0],
             "narration": "Cash deposit of contingency remainder", "txn_type": "RECEIPT", "mode_column": "CASH", "payment_submode": "CASH",
             "party_name": "Nazarat", "gross_amount": 5000.0, "status": "APPROVED"},
            # Pending / Draft
            {"txn_date": "2026-12-10", "voucher_no": "VCH-2026-018", "account_head": db.ACCOUNT_HEADS[1], "fund_source": db.FUND_SOURCES[1],
             "narration": "Pending PHC consumables bill", "txn_type": "PAYMENT", "mode_column": "BANK", "payment_submode": "NEFT",
             "party_name": "MediCare Distributors", "utr_no": "SBINH26121066001", "gross_amount": 27500.0, "status": "PENDING"},
            {"txn_date": "2026-12-12", "voucher_no": "VCH-2026-019", "account_head": db.ACCOUNT_HEADS[0], "fund_source": db.FUND_SOURCES[0],
             "narration": "Draft — printer cartridge order", "txn_type": "PAYMENT", "mode_column": "BANK", "payment_submode": "NEFT",
             "party_name": "IT Supplies Khagaria", "utr_no": "", "gross_amount": 8500.0, "status": "DRAFT"},
            {"txn_date": "2026-12-14", "voucher_no": "VCH-2026-020", "account_head": db.ACCOUNT_HEADS[3], "fund_source": db.FUND_SOURCES[2],
             "narration": "Pending relief transport hire", "txn_type": "PAYMENT", "mode_column": "BANK", "payment_submode": "NEFT",
             "party_name": "Koshi Transport", "utr_no": "SBINH26121477001", "gross_amount": 45000.0, "status": "PENDING"},
        ]

        cb_ids: Dict[str, int] = {}
        for e in entries:
            amounts = db._compute_amounts(e)
            status = e.get("status", "APPROVED")
            is_locked = 1 if status == "APPROVED" else 0
            ts = f"{e['txn_date']} 12:00:00"
            cur = conn.execute(
                """
                INSERT INTO cashbook_entries (
                    fy_label, txn_date, voucher_no, account_head, fund_source, narration,
                    txn_type, mode_column, payment_submode, party_name, utr_no, cheque_no,
                    gross_amount, tds_amount, gst_tds_amount, security_deposit,
                    other_deductions, deductions_amount, net_amount,
                    entry_kind, status, is_locked, created_by, created_at, submitted_at,
                    reviewed_by, reviewed_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, 'NORMAL', ?, ?, 'clerk_khagaria', ?, ?, ?, ?, ?)
                """,
                (
                    fy, e["txn_date"], e["voucher_no"], e["account_head"], e["fund_source"], e["narration"],
                    e["txn_type"], e["mode_column"], e.get("payment_submode", "NEFT"), e.get("party_name", ""),
                    e.get("utr_no", ""), e.get("cheque_no", ""),
                    amounts["gross_amount"], amounts["tds_amount"], amounts["gst_tds_amount"],
                    amounts["deductions_amount"], amounts["net_amount"],
                    status, is_locked, ts,
                    ts if status != "DRAFT" else None,
                    "ao_khagaria" if status == "APPROVED" else None,
                    ts if status == "APPROVED" else None,
                    ts,
                ),
            )
            cb_ids[e["voucher_no"]] = int(cur.lastrowid)

        # Post-approval correction for VCH-2026-013
        corr = {
            "txn_date": "2026-12-08", "voucher_no": "VCH-2026-013-ADJ", "account_head": db.ACCOUNT_HEADS[0],
            "fund_source": db.FUND_SOURCES[0], "narration": "Partial refund / credit note on equipment",
            "txn_type": "RECEIPT", "mode_column": "BANK", "payment_submode": "NEFT", "party_name": "Bihar Office Solutions",
            "utr_no": "SBINH26120899001", "gross_amount": 4000.0,
        }
        amounts = db._compute_amounts(corr)
        conn.execute(
            """
            INSERT INTO cashbook_entries (
                fy_label, txn_date, voucher_no, account_head, fund_source, narration,
                txn_type, mode_column, payment_submode, party_name, utr_no, cheque_no,
                gross_amount, tds_amount, gst_tds_amount, security_deposit,
                other_deductions, deductions_amount, net_amount,
                entry_kind, parent_entry_id, correction_reason, status, is_locked,
                created_by, created_at, submitted_at, reviewed_by, reviewed_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, 0, 0, 0, 0, ?, ?, 'CORRECTION', ?, ?, 'APPROVED', 1,
                'clerk_khagaria', ?, ?, 'ao_khagaria', ?, ?)
            """,
            (
                fy, corr["txn_date"], corr["voucher_no"], corr["account_head"], corr["fund_source"], corr["narration"],
                corr["txn_type"], corr["mode_column"], corr["payment_submode"], corr["party_name"], corr["utr_no"],
                amounts["gross_amount"], amounts["deductions_amount"], amounts["net_amount"],
                cb_ids["VCH-2026-013"], "Vendor credit note received",
                f"{corr['txn_date']} 14:00:00", f"{corr['txn_date']} 14:00:00", f"{corr['txn_date']} 15:00:00", f"{corr['txn_date']} 15:00:00",
            ),
        )

        # Advances
        advances = [
            ("ADV-2026-001", "2026-05-10", "Ravi Sharma", "Block Development Officer", "Flood survey advance",
             db.ACCOUNT_HEADS[3], db.FUND_SOURCES[2], 25000.0, 25000.0, "2026-06-30", "SETTLED", "2026-06-20"),
            ("ADV-2026-002", "2026-09-01", "Priya Sinha", "Junior Engineer", "Site inspection advance",
             db.ACCOUNT_HEADS[5], db.FUND_SOURCES[3], 15000.0, 8000.0, "2026-10-15", "PARTIAL", "2026-10-10"),
            ("ADV-2026-003", "2026-11-20", "Anil Kumar", "Nazir", "Contingent cash advance",
             db.ACCOUNT_HEADS[0], db.FUND_SOURCES[0], 10000.0, 0.0, "2026-12-20", "OPEN", None),
            ("ADV-2026-004", "2026-07-01", "M/s Field Agency", "Agency", "Relief distribution advance (overdue)",
             db.ACCOUNT_HEADS[3], db.FUND_SOURCES[2], 50000.0, 10000.0, "2026-08-15", "PARTIAL", "2026-08-01"),
        ]
        for code, idate, staff, desig, purpose, head, fund, issued, adj, due, status, last_adj in advances:
            conn.execute(
                """
                INSERT INTO advances (
                    advance_code, fy_label, issue_date, staff_or_agency, designation, purpose,
                    account_head, fund_source, issued_amount, adjusted_amount, due_date, status,
                    last_adjustment_date, remarks, created_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', 'clerk_khagaria', ?)
                """,
                (code, fy, idate, staff, desig, purpose, head, fund, issued, adj, due, status, last_adj, f"{idate} 10:00:00"),
            )

        # Bank statement lines (partial — enough for matching demos)
        conn.execute(
            """
            INSERT INTO bank_statements (fy_label, batch_name, source_type, file_name, imported_by, imported_at, row_count)
            VALUES (?, 'Seed SBI Nov-Dec 2026', 'SEED', 'seed_sbi.csv', 'admin_khagaria', '2026-12-11 15:00:00', 0)
            """,
            (fy,),
        )
        batch_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

        bank_lines = [
            {"txn_date": "2026-11-05", "narration": "PFMS SALARY BATCH NOV PFMS26110588009", "utr_no": "PFMS26110588009",
             "debit": 420000.0, "credit": 0.0, "confirm": True, "cb_key": "VCH-2026-011"},
            {"txn_date": "2026-11-19", "narration": "TO NEFT MAURYA COMPUTER SYSTEMS SBINH26111911011", "utr_no": "SBINH26111911011",
             "debit": 100000.0, "credit": 0.0, "confirm": False, "cb_key": "VCH-2026-012"},  # gross vs net
            {"txn_date": "2026-11-28", "narration": "TO NEFT QUICK SUPPLIES SBINH26112855001", "utr_no": "SBINH26112855001",
             "debit": 42000.0, "credit": 0.0, "confirm": False, "cb_key": "VCH-2026-014"},
            {"txn_date": "2026-12-02", "narration": "BY NEFT REVERSAL QUICK SUPPLIES SBINH26120255002", "utr_no": "SBINH26120255002",
             "debit": 0.0, "credit": 42000.0, "confirm": False, "cb_key": "VCH-2026-015"},
            {"txn_date": "2026-12-01", "narration": "SMS CHARGES NOV 2026", "utr_no": "", "debit": 590.0, "credit": 0.0, "confirm": False, "cb_key": None},
            {"txn_date": "2026-12-01", "narration": "FOLIO / MIN BAL CHARGES", "utr_no": "", "debit": 236.0, "credit": 0.0, "confirm": False, "cb_key": None},
            {"txn_date": "2026-12-01", "narration": "QUARTERLY SB INTEREST CREDIT", "utr_no": "", "debit": 0.0, "credit": 14820.0, "confirm": False, "cb_key": None},
            {"txn_date": "2026-12-12", "narration": "TO NEFT MAURYA COMPUTER SYSTEMS SBINH26121277020", "utr_no": "SBINH26121277020",
             "debit": 81600.0, "credit": 0.0, "confirm": False, "cb_key": None},
        ]
        confirm_pairs = []
        import hashlib
        for ln in bank_lines:
            debit = ln["debit"]
            credit = ln["credit"]
            direction = "CREDIT" if credit > 0 else "DEBIT"
            amt = credit if credit > 0 else debit
            row_hash_src = f"{fy}|{ln['txn_date']}|{direction}|{amt:.2f}|{ln['utr_no']}|{ln['narration'][:80]}"
            row_hash = hashlib.sha256(row_hash_src.encode()).hexdigest()[:24]
            cur_line = conn.execute(
                """
                INSERT INTO bank_statement_lines (
                    batch_id, fy_label, txn_date, value_date, narration, utr_no, cheque_no,
                    debit_amount, credit_amount, balance_amount, txn_direction, amount, row_hash, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, '', ?, ?, NULL, ?, ?, ?, '2026-12-11 15:00:00')
                """,
                (batch_id, fy, ln["txn_date"], ln["txn_date"], ln["narration"], ln["utr_no"], debit, credit, direction, amt, row_hash),
            )
            bk_id = int(cur_line.lastrowid)
            if ln["confirm"] and ln["cb_key"]:
                confirm_pairs.append((cb_ids[ln["cb_key"]], bk_id, ln["utr_no"], amt))

        conn.execute("UPDATE bank_statements SET row_count = ? WHERE id = ?", (len(bank_lines), batch_id))

        for g_idx, (cb_id, bk_id, ref, amt) in enumerate(confirm_pairs, start=1):
            conn.execute(
                """
                INSERT INTO reconciliation_matches (
                    fy_label, cashbook_entry_id, bank_line_id, match_group_id,
                    match_tier, confidence_score, match_reason, status, amount_diff,
                    confirmed_by, confirmed_at, remarks, created_at
                ) VALUES (?, ?, ?, ?, 'EXACT', 0.99, ?, 'CONFIRMED', 0.0, 'ao_khagaria', '2026-12-11 16:00:00', 'Pre-reconciled seeded item', '2026-12-11 15:45:00')
                """,
                (fy, cb_id, bk_id, f"SEED-CONF-{g_idx:03d}", f"Exact Reference ({ref}) & Amount ₹{amt:,.2f}"),
            )

        db.log_audit(
            conn,
            "admin_khagaria",
            "ADMIN",
            "SEED_DEMO_DATASET",
            "system",
            fy,
            f"Initialized District Administration Khagaria demo dataset for FY {fy} with realistic edge cases.",
            event_time="2026-12-11 16:05:00",
        )

    matching.run_assisted_matching(db_path, fy_label=fy)


def get_sample_import_csv() -> str:
    """Return a sample SBI-style CSV string for testing the Bank Statement Import UI."""
    return (
        "Txn Date,Value Date,Description,Ref No./Cheque No.,Debit,Credit,Balance\n"
        "12/12/2026,12/12/2026,TO NEFT MAURYA COMPUTER SYSTEMS SBINH26121277020,SBINH26121277020,81600.00,,10178194.00\n"
        "13/12/2026,13/12/2026,BY CLG 882104 KOSHI MOTORS AUCTION DEPOSIT,882104,,75000.00,10253194.00\n"
        "14/12/2026,14/12/2026,TO NEFT TDS CHALLAN MAURYA AMC,SBINH26121477021,3400.00,,10249794.00\n"
    )
