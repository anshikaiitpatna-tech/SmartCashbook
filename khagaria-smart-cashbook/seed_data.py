"""Synthetic Demo Dataset Seeder for District Administration, Khagaria.

Auto-seeds on first run and supports one-click Reset / Re-seed with realistic
accounting scenarios and reconciliation edge cases (FY 2026-27).
"""

from __future__ import annotations

import os
from pathlib import Path
import os
from typing import Any, Dict, List

import db
import matching


USER_ENV = {"clerk_khagaria": "CLERK_PASSWORD", "ao_khagaria": "AO_PASSWORD", "admin_khagaria": "ADMIN_PASSWORD"}


def _password(env: str) -> str:
    value = os.environ.get(env, "")
    if len(value) < 8:
        raise RuntimeError(f"Set the {env} environment variable (at least 8 characters).")
    return value


def reset_and_seed(db_path: Path | str = db.DEFAULT_DB_PATH) -> None:
    """Wipe and re-create a clean SQLite database populated with realistic Khagaria demo data."""
    for env in USER_ENV.values():
        _password(env)  # check before wiping anything
    p = Path(db_path)
    if p.exists():
        p.unlink()
    db.init_db(p)
    seed_demo_data(p)


def ensure_seeded(db_path: Path | str = db.DEFAULT_DB_PATH) -> bool:
    """Initialize DB and seed demo data only if the database has no users yet.

    Returns True if fresh seed was performed.
    """
    for env in USER_ENV.values():
        _password(env)
    db.init_db(db_path)
    users = db.list_users(db_path)
    if users:
        # keep the fixed accounts in step with the configured passwords
        with db.db_session(db_path) as conn:
            for username, env in USER_ENV.items():
                pw_hash, salt = db.hash_password(_password(env))
                conn.execute("UPDATE users SET password_hash = ?, salt = ? WHERE username = ?", (pw_hash, salt, username))
        return False
    seed_demo_data(db_path)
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
                bank_name, bank_account_no, ifsc_code, is_approved, approved_by, approved_at
            ) VALUES (?, '2026-04-01', '2027-03-31', ?, ?, ?, ?, ?, 1, 'ao_khagaria', '2026-04-01 10:15:00')
            """,
            (
                fy,
                opening_cash,
                opening_bank,
                "State Bank of India, Khagaria Main Branch",
                "30841290045",
                "SBIN0000112",
            ),
        )

        # 3. Monthly Period Locks (Apr-Oct 2026 LOCKED; Nov 2026 - Mar 2027 OPEN)
        locked_months = {"2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09", "2026-10"}
        for ym, mlabel in db.FY_MONTHS:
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
            ("LOC/2026-27/EST/01", "2026-04-03", db.ACCOUNT_HEADS[0], db.FUND_SOURCES[0], 2500000.00, "Annual Establishment & Office Contingency LoC", "APPROVED"),
            ("LOC/2026-27/SDRF/04", "2026-06-05", db.ACCOUNT_HEADS[3], db.FUND_SOURCES[2], 6000000.00, "Kosi-Bagmati Flood Preparedness & Relief Sanction", "APPROVED"),
            ("LOC/2026-27/15FC/09", "2026-08-12", db.ACCOUNT_HEADS[4], db.FUND_SOURCES[3], 4000000.00, "15th Finance Commission Tied & Untied Allocation", "APPROVED"),
            ("LOC/2026-27/HLT/14", "2026-10-08", db.ACCOUNT_HEADS[1], db.FUND_SOURCES[1], 1500000.00, "PHC Cold Chain & Emergency Health Sanction", "APPROVED"),
            ("LOC/2026-27/SOC/18", "2026-11-01", db.ACCOUNT_HEADS[2], db.FUND_SOURCES[0], 1200000.00, "Social Security Pension & Camp Outreach Sanction", "APPROVED"),
            ("LOC/2026-27/PWD/22", "2026-12-10", db.ACCOUNT_HEADS[5], db.FUND_SOURCES[4], 500000.00, "Collectorate Record Room Digitisation Civil Work", "PENDING"),
        ]
        for s_no, s_dt, head, src, amt, rem, st in allotment_rows:
            conn.execute(
                """
                INSERT INTO allotments (
                    fy_label, sanction_no, sanction_date, account_head, fund_source,
                    sanctioned_amount, remarks, status, created_by, approved_by, approved_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'clerk_khagaria', ?, ?, ?)
                """,
                (
                    fy,
                    s_no,
                    s_dt,
                    head,
                    src,
                    amt,
                    rem,
                    st,
                    "ao_khagaria" if st == "APPROVED" else None,
                    f"{s_dt} 16:00:00" if st == "APPROVED" else None,
                    f"{s_dt} 11:00:00",
                ),
            )

        # 5. Staff & Agency Advances
        advances_seed = [
            ("ADV-2026-001", "2026-05-12", "BDO Office, Alauli", "Block Development Officer", "Pre-monsoon flood relief camp setup & boats", db.ACCOUNT_HEADS[3], db.FUND_SOURCES[2], "VCH-2026-003", 150000.00, 150000.00, "2026-07-15", "SETTLED", "2026-07-20", "Full UC & vouchers submitted"),
            ("ADV-2026-002", "2026-08-25", "Shri Manoj Thakur", "Nazir Sadar, Khagaria", "District Independence Day & Public Grievance Camp", db.ACCOUNT_HEADS[0], db.FUND_SOURCES[0], "VCH-2026-008", 80000.00, 0.00, "2026-09-30", "OPEN", None, "Pending bill adjustment (>90 days overdue)"),
            ("ADV-2026-003", "2026-09-22", "Executive Engineer, RWD Khagaria", "Executing Agency", "Emergency anti-erosion & embankment repair", db.ACCOUNT_HEADS[3], db.FUND_SOURCES[2], "VCH-2026-011", 200000.00, 125000.00, "2026-11-30", "PARTIAL", "2026-11-10", "First running bill ₹1.25L adjusted; balance ₹75k awaited"),
            ("ADV-2026-004", "2026-11-28", "District Election Cell", "Deputy Election Officer", "Special Summary Revision booth logistics", db.ACCOUNT_HEADS[0], db.FUND_SOURCES[0], "VCH-2026-021", 60000.00, 0.00, "2027-01-15", "OPEN", None, "Within due date"),
        ]
        adv_ids: Dict[str, int] = {}
        for code, idt, staff, desig, purp, head, src, vno, iss, adj, due, st, ladj, rem in advances_seed:
            cur = conn.execute(
                """
                INSERT INTO advances (
                    advance_code, fy_label, issue_date, staff_or_agency, designation, purpose,
                    account_head, fund_source, linked_voucher_no, issued_amount, adjusted_amount,
                    due_date, status, last_adjustment_date, remarks, created_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'clerk_khagaria', ?)
                """,
                (code, fy, idt, staff, desig, purp, head, src, vno, iss, adj, due, st, ladj, rem, f"{idt} 12:00:00"),
            )
            adv_ids[code] = int(cur.lastrowid)

        conn.execute(
            """
            INSERT INTO advance_adjustments (advance_id, adj_date, voucher_no, amount_adjusted, remarks, created_by, created_at)
            VALUES (?, '2026-07-20', 'ADJ-2026-001', 150000.00, 'Final UC & muster roll verified by Nazarat', 'clerk_khagaria', '2026-07-20 15:00:00')
            """,
            (adv_ids["ADV-2026-001"],),
        )
        conn.execute(
            """
            INSERT INTO advance_adjustments (advance_id, adj_date, voucher_no, amount_adjusted, remarks, created_by, created_at)
            VALUES (?, '2026-11-10', 'ADJ-2026-002', 125000.00, 'Partial MB & material vouchers submitted', 'clerk_khagaria', '2026-11-10 14:30:00')
            """,
            (adv_ids["ADV-2026-003"],),
        )

        # 6. Cashbook Entries (Cash + Bank Columns, Gross/Deductions/Net, Maker-Checker & Corrections)
        def add_cb(
            txn_date: str,
            voucher_no: str,
            head: str,
            src: str,
            narr: str,
            txn_type: str,
            mode: str,
            submode: str,
            party: str,
            utr: str,
            chq: str,
            gross: float,
            tds: float,
            gst_tds: float,
            sec: float,
            doc_ref: str,
            adv_code: str | None = None,
            entry_kind: str = "NORMAL",
            parent_id: int | None = None,
            corr_reason: str = "",
            status: str = "APPROVED",
        ) -> int:
            ded = round(tds + gst_tds + sec, 2)
            net = round(gross - ded, 2)
            locked = 1 if status == "APPROVED" else 0
            cur = conn.execute(
                """
                INSERT INTO cashbook_entries (
                    fy_label, txn_date, voucher_no, account_head, fund_source, narration,
                    txn_type, mode_column, payment_submode, party_name, utr_no, cheque_no,
                    gross_amount, tds_amount, gst_tds_amount, security_deposit, other_deductions,
                    deductions_amount, net_amount, doc_ref, doc_filename, advance_id,
                    entry_kind, parent_entry_id, correction_reason, status, is_locked,
                    created_by, created_at, submitted_at, reviewed_by, reviewed_at, review_remarks, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0.0, ?, ?, ?, '', ?, ?, ?, ?, ?, ?, 'clerk_khagaria', ?, ?, ?, ?, ?, ?)
                """,
                (
                    fy, txn_date, voucher_no, head, src, narr,
                    txn_type, mode, submode, party, utr.upper(), chq,
                    gross, tds, gst_tds, sec, ded, net, doc_ref,
                    adv_ids[adv_code] if adv_code else None,
                    entry_kind, parent_id, corr_reason, status, locked,
                    f"{txn_date} 11:00:00",
                    f"{txn_date} 11:30:00" if status != "DRAFT" else None,
                    "ao_khagaria" if status in ("APPROVED", "REJECTED") else None,
                    f"{txn_date} 16:30:00" if status in ("APPROVED", "REJECTED") else None,
                    "Verified with voucher & supporting bill" if status == "APPROVED" else "",
                    f"{txn_date} 16:30:00",
                ),
            )
            return int(cur.lastrowid)

        cb_ids: Dict[str, int] = {}
        # April - October (Locked months)
        cb_ids["V01"] = add_cb("2026-04-05", "VCH-2026-001", db.ACCOUNT_HEADS[0], db.FUND_SOURCES[5], "RTI & Copying Fee Cash Collection", "RECEIPT", "CASH", "CASH", "Public Counter", "", "", 20000.00, 0, 0, 0, "REC-REG-01")
        cb_ids["V02"] = add_cb("2026-04-10", "VCH-2026-002", db.ACCOUNT_HEADS[0], db.FUND_SOURCES[0], "Treasury LoC Release — 2053 Establishment Q1-Q2", "RECEIPT", "BANK", "RTGS", "District Treasury Khagaria", "SBINR26041099101", "", 1800000.00, 0, 0, 0, "LOC/2026-27/EST/01")
        cb_ids["V03"] = add_cb("2026-05-12", "VCH-2026-003", db.ACCOUNT_HEADS[3], db.FUND_SOURCES[2], "Flood Preparedness Advance to BDO Alauli (ADV-2026-001)", "PAYMENT", "BANK", "NEFT", "BDO Office, Alauli", "SBINH26051211002", "", 150000.00, 0, 0, 0, "SAN-FL-02", adv_code="ADV-2026-001")
        cb_ids["V04"] = add_cb("2026-06-10", "VCH-2026-004", db.ACCOUNT_HEADS[0], db.FUND_SOURCES[0], "District Control Room Contingency & Fuel (Cash)", "PAYMENT", "CASH", "CASH", "Nazir Contingency", "", "", 12500.00, 0, 0, 0, "SUB-VCH-09")
        cb_ids["V05"] = add_cb("2026-06-18", "VCH-2026-005", db.ACCOUNT_HEADS[3], db.FUND_SOURCES[2], "SDRF Flood Relief Grant Tranche-I Received via PFMS", "RECEIPT", "BANK", "PFMS", "Disaster Mgmt Dept, Bihar", "PFMS26061877003", "", 4500000.00, 0, 0, 0, "LOC/2026-27/SDRF/04")
        cb_ids["V06"] = add_cb("2026-07-05", "VCH-2026-006", db.ACCOUNT_HEADS[3], db.FUND_SOURCES[2], "Supply of Relief Tarpaulins & Life Jackets (Gross ₹2.5L less TDS/GST-TDS)", "PAYMENT", "BANK", "NEFT", "M/s Kosi Relief Suppliers", "SBINH26070533004", "", 250000.00, 5000.00, 5000.00, 0, "BILL-KRS-114")
        cb_ids["V07"] = add_cb("2026-07-12", "VCH-2026-007", db.ACCOUNT_HEADS[6], db.FUND_SOURCES[2], "Remittance of TDS & GST-TDS Challan for Kosi Relief Suppliers", "PAYMENT", "BANK", "NEFT", "Income Tax & GST Portal", "SBINH26071233005", "", 10000.00, 0, 0, 0, "CHALLAN-TDS-07")
        cb_ids["V08"] = add_cb("2026-08-18", "VCH-2026-008", db.ACCOUNT_HEADS[0], db.FUND_SOURCES[0], "Stationery & Printed Registers Supply (Cheque 441082 — Stale >90d)", "PAYMENT", "BANK", "CHEQUE", "Bihar Stationery Depot", "", "441082", 38500.00, 0, 0, 0, "BILL-BSD-44")
        cb_ids["V09"] = add_cb("2026-08-25", "VCH-2026-009", db.ACCOUNT_HEADS[0], db.FUND_SOURCES[0], "Cash/Bank Advance to Nazir Sadar for Grievance Camp (ADV-2026-002)", "PAYMENT", "BANK", "NEFT", "Shri Manoj Thakur, Nazir", "SBINH26082544001", "", 80000.00, 0, 0, 0, "SAN-CAMP-18", adv_code="ADV-2026-002")
        cb_ids["V10"] = add_cb("2026-09-08", "VCH-2026-010", db.ACCOUNT_HEADS[4], db.FUND_SOURCES[3], "15th Finance Commission Grant Released to Khagaria", "RECEIPT", "BANK", "PFMS", "Panchayati Raj Dept, Bihar", "PFMS26090844006", "", 2200000.00, 0, 0, 0, "LOC/2026-27/15FC/09")
        cb_ids["V11"] = add_cb("2026-09-22", "VCH-2026-011", db.ACCOUNT_HEADS[3], db.FUND_SOURCES[2], "Emergency Embankment Repair Advance to EE RWD (ADV-2026-003)", "PAYMENT", "BANK", "RTGS", "Executive Engineer, RWD Khagaria", "SBINH26092255007", "", 200000.00, 0, 0, 0, "SAN-RWD-31", adv_code="ADV-2026-003")
        cb_ids["V12"] = add_cb("2026-10-14", "VCH-2026-012", db.ACCOUNT_HEADS[1], db.FUND_SOURCES[1], "Procurement of Essential Flood Medical Kits", "PAYMENT", "BANK", "NEFT", "Ganga Medical Agency", "SBINH26101466008", "", 120000.00, 0, 0, 0, "BILL-GMA-89")
        cb_ids["V13"] = add_cb("2026-10-20", "VCH-2026-013", db.ACCOUNT_HEADS[0], db.FUND_SOURCES[0], "Camp TA/DA Cash Disbursement to Block Teams", "PAYMENT", "CASH", "CASH", "Block Camp Staff", "", "", 18000.00, 0, 0, 0, "MUSTER-102")

        # Post-approval Correction Entry (linked to locked VCH-2026-013, posted in Open Nov period)
        cb_ids["V13_CORR"] = add_cb(
            "2026-11-03",
            "VCH-2026-013-ADJ",
            db.ACCOUNT_HEADS[0],
            db.FUND_SOURCES[0],
            "Adjustment: Refund of excess Camp TA/DA cash disbursement against VCH-2026-013",
            "RECEIPT",
            "CASH",
            "CASH",
            "Block Camp Staff",
            "",
            "",
            3000.00,
            0,
            0,
            0,
            "CORR-NOTE-01",
            entry_kind="CORRECTION",
            parent_id=cb_ids["V13"],
            corr_reason="Excess ₹3,000 TA/DA refunded by camp supervisor after October period lock",
        )
        db.log_audit(
            conn,
            "clerk_khagaria",
            "CLERK",
            "CREATE_CORRECTION_ENTRY",
            "cashbook_entries",
            cb_ids["V13_CORR"],
            "Created Correction Entry VCH-2026-013-ADJ linked to locked VCH-2026-013 (Cash Refund ₹3,000.00)",
            old_values={"parent_voucher": "VCH-2026-013", "parent_amount": 18000.00},
            new_values={"correction_voucher": "VCH-2026-013-ADJ", "refund_amount": 3000.00},
            event_time="2026-11-03 11:05:00",
        )

        # November - December (Open months — includes live matching & exception edge cases)
        cb_ids["V14"] = add_cb("2026-11-05", "VCH-2026-014", db.ACCOUNT_HEADS[1], db.FUND_SOURCES[1], "CSS Health Mission Grant Received (Pending Match Demo)", "RECEIPT", "BANK", "PFMS", "State Health Society Bihar", "PFMS26110588009", "", 1000000.00, 0, 0, 0, "LOC/2026-27/HLT/14")
        cb_ids["V15"] = add_cb("2026-11-12", "VCH-2026-015", db.ACCOUNT_HEADS[4], db.FUND_SOURCES[3], "Rural Culvert Repair Bill — Gross ₹3.00L less TDS ₹6k & GST-TDS ₹6k", "PAYMENT", "BANK", "NEFT", "M/s Khagaria Infra Works", "SBINH26111299010", "", 300000.00, 6000.00, 6000.00, 0, "BILL-KIW-201")
        cb_ids["V16"] = add_cb("2026-11-18", "VCH-2026-016", db.ACCOUNT_HEADS[0], db.FUND_SOURCES[5], "Nazarat Copying & Auction Misc Cash Receipts", "RECEIPT", "CASH", "CASH", "Nazarat Counter", "", "", 15000.00, 0, 0, 0, "REC-REG-18")
        cb_ids["V17"] = add_cb("2026-11-19", "VCH-2026-017", db.ACCOUNT_HEADS[2], db.FUND_SOURCES[0], "Camp Tent & Lighting Vendor (CB Net ₹98k vs Bank Gross ₹1.00L edge case)", "PAYMENT", "BANK", "NEFT", "Seema Tent House", "SBINH26111911011", "", 100000.00, 2000.00, 0.0, 0, "BILL-STH-32")
        cb_ids["V18"] = add_cb("2026-11-25", "VCH-2026-018", db.ACCOUNT_HEADS[0], db.FUND_SOURCES[0], "Election & Grievance Form Printing (Unpresented Cheque 441105)", "PAYMENT", "BANK", "CHEQUE", "Patna Digital Printers", "", "441105", 64000.00, 0, 0, 0, "BILL-PDP-77")
        cb_ids["V19"] = add_cb("2026-11-28", "VCH-2026-019", db.ACCOUNT_HEADS[0], db.FUND_SOURCES[0], "Special Summary Revision Logistics Advance (ADV-2026-004)", "PAYMENT", "BANK", "NEFT", "District Election Cell", "SBINH26112822012", "", 60000.00, 0, 0, 0, "SAN-ELEC-04", adv_code="ADV-2026-004")

        # Duplicate-looking entries (Dec 1 & Dec 2)
        cb_ids["V20"] = add_cb("2026-12-01", "VCH-2026-020", db.ACCOUNT_HEADS[0], db.FUND_SOURCES[0], "Office Stationery & Toner Supply - Sadar Branch", "PAYMENT", "BANK", "CHEQUE", "Vikash Book Depot", "", "441109", 15000.00, 0, 0, 0, "BILL-VBD-12")
        cb_ids["V21"] = add_cb("2026-12-02", "VCH-2026-021", db.ACCOUNT_HEADS[0], db.FUND_SOURCES[0], "Office Stationery & Toner Supply - Sadar Branch", "PAYMENT", "BANK", "NEFT", "Vikash Book Depot", "SBINH26120200015", "", 15000.00, 0, 0, 0, "BILL-VBD-12-DUP")

        # Uncredited receipt (Dec 9)
        cb_ids["V22"] = add_cb("2026-12-09", "VCH-2026-022", db.ACCOUNT_HEADS[0], db.FUND_SOURCES[5], "District Vehicle Auction Deposit Cheque Deposited (Pending Credit)", "RECEIPT", "BANK", "CHEQUE", "M/s Koshi Motors", "", "882104", 75000.00, 0, 0, 0, "AUC-DEP-09")

        # Maker-Checker Pending & Draft entries for live review
        add_cb("2026-12-12", "VCH-2026-023", db.ACCOUNT_HEADS[0], db.FUND_SOURCES[0], "Annual AMC & Server Maintenance for e-Office", "PAYMENT", "BANK", "NEFT", "Maurya Computer Systems", "SBINH26121277020", "", 85000.00, 1700.00, 1700.00, 0, "INV-MCS-2026", status="PENDING")
        add_cb("2026-12-14", "VCH-2026-024", db.ACCOUNT_HEADS[0], db.FUND_SOURCES[0], "Generator Diesel for Collectorate Main Block (Cash Draft)", "PAYMENT", "CASH", "CASH", "Khagaria Fuel Point", "", "", 4500.00, 0, 0, 0, "MEMO-904", status="DRAFT")

        # 7. Bank Statement Lines (Batch 1: Apr–Dec 2026) with exact running balance
        raw_bk_lines: List[Dict[str, Any]] = [
            {"txn_date": "2026-04-10", "narration": "BY RTGS TREASURY LOC RELEASE 2053 SBINR26041099101", "utr_no": "SBINR26041099101", "cheque_no": "", "debit_amount": 0.0, "credit_amount": 1800000.00, "cb_key": "V02", "confirm": True},
            {"txn_date": "2026-05-12", "narration": "TO NEFT BDO OFFICE ALAULI SBINH26051211002", "utr_no": "SBINH26051211002", "cheque_no": "", "debit_amount": 150000.00, "credit_amount": 0.0, "cb_key": "V03", "confirm": True},
            {"txn_date": "2026-06-18", "narration": "BY PFMS SDRF FLOOD RELIEF GRANT PFMS26061877003", "utr_no": "PFMS26061877003", "cheque_no": "", "debit_amount": 0.0, "credit_amount": 4500000.00, "cb_key": "V05", "confirm": True},
            {"txn_date": "2026-07-05", "narration": "TO NEFT KOSI RELIEF SUPPLIERS SBINH26070533004", "utr_no": "SBINH26070533004", "cheque_no": "", "debit_amount": 240000.00, "credit_amount": 0.0, "cb_key": "V06", "confirm": True},
            {"txn_date": "2026-07-12", "narration": "TO NEFT CBDT GST-TDS CHALLAN SBINH26071233005", "utr_no": "SBINH26071233005", "cheque_no": "", "debit_amount": 10000.00, "credit_amount": 0.0, "cb_key": "V07", "confirm": True},
            {"txn_date": "2026-08-25", "narration": "TO NEFT MANOJ THAKUR NAZIR SBINH26082544001", "utr_no": "SBINH26082544001", "cheque_no": "", "debit_amount": 80000.00, "credit_amount": 0.0, "cb_key": "V09", "confirm": True},
            {"txn_date": "2026-09-08", "narration": "BY PFMS 15TH FINANCE COMMISSION PFMS26090844006", "utr_no": "PFMS26090844006", "cheque_no": "", "debit_amount": 0.0, "credit_amount": 2200000.00, "cb_key": "V10", "confirm": True},
            {"txn_date": "2026-09-22", "narration": "TO RTGS EE RWD KHAGARIA SBINH26092255007", "utr_no": "SBINH26092255007", "cheque_no": "", "debit_amount": 200000.00, "credit_amount": 0.0, "cb_key": "V11", "confirm": True},
            {"txn_date": "2026-10-14", "narration": "TO NEFT GANGA MEDICAL AGENCY SBINH26101466008", "utr_no": "SBINH26101466008", "cheque_no": "", "debit_amount": 120000.00, "credit_amount": 0.0, "cb_key": "V12", "confirm": True},
            # Nov/Dec left for live Assisted Matching & Exception Queue demo!
            {"txn_date": "2026-11-05", "narration": "BY PFMS STATE HEALTH SOCIETY BIHAR PFMS26110588009", "utr_no": "PFMS26110588009", "cheque_no": "", "debit_amount": 0.0, "credit_amount": 1000000.00, "cb_key": None, "confirm": False},
            {"txn_date": "2026-11-13", "narration": "TO NEFT KHAGARIA INFRA WORKS REF 99010", "utr_no": "", "cheque_no": "", "debit_amount": 288000.00, "credit_amount": 0.0, "cb_key": None, "confirm": False},
            {"txn_date": "2026-11-19", "narration": "TO NEFT SEEMA TENT HOUSE SBINH26111911011", "utr_no": "SBINH26111911011", "cheque_no": "", "debit_amount": 100000.00, "credit_amount": 0.0, "cb_key": None, "confirm": False},
            {"txn_date": "2026-11-28", "narration": "TO NEFT DEPUTY ELECTION OFFICER SBINH26112822012", "utr_no": "SBINH26112822012", "cheque_no": "", "debit_amount": 60000.00, "credit_amount": 0.0, "cb_key": "V19", "confirm": True},
            {"txn_date": "2026-12-03", "narration": "TO CLG 441109 VIKASH BOOK DEPOT", "utr_no": "", "cheque_no": "441109", "debit_amount": 15000.00, "credit_amount": 0.0, "cb_key": "V20", "confirm": True},
            # NEFT Bounce / Reversal Pair
            {"txn_date": "2026-12-04", "narration": "TO NEFT SHIVAM TRADERS SBINH26120412345", "utr_no": "SBINH26120412345", "cheque_no": "", "debit_amount": 42000.00, "credit_amount": 0.0, "cb_key": None, "confirm": False},
            {"txn_date": "2026-12-05", "narration": "BY NEFT RETURN REVERSAL INVALID IFSC SBINH26120412345", "utr_no": "SBINH26120412345", "cheque_no": "", "debit_amount": 0.0, "credit_amount": 42000.00, "cb_key": None, "confirm": False},
            # Unrecorded Bank Charges & Interest
            {"txn_date": "2026-12-06", "narration": "SMS ALERT & NEFT CHARGES Q3 + GST", "utr_no": "", "cheque_no": "", "debit_amount": 590.00, "credit_amount": 0.0, "cb_key": None, "confirm": False},
            {"txn_date": "2026-12-08", "narration": "BY QUARTERLY SB INTEREST CREDIT Q3 FY26-27", "utr_no": "", "cheque_no": "", "debit_amount": 0.0, "credit_amount": 14820.00, "cb_key": None, "confirm": False},
            {"txn_date": "2026-12-10", "narration": "CHEQUE BOOK FOLIO CHARGES", "utr_no": "", "cheque_no": "", "debit_amount": 236.00, "credit_amount": 0.0, "cb_key": None, "confirm": False},
        ]

        running_bk = opening_bank
        for ln in raw_bk_lines:
            running_bk = round(running_bk + ln["credit_amount"] - ln["debit_amount"], 2)
            ln["balance_amount"] = running_bk

        cur_batch = conn.execute(
            """
            INSERT INTO bank_statements (fy_label, batch_name, source_type, file_name, imported_by, imported_at, row_count)
            VALUES (?, 'SBI Khagaria Statement (Apr–Dec 2026)', 'SEED', 'sbi_khagaria_apr_dec_2026.csv', 'clerk_khagaria', '2026-12-11 10:30:00', ?)
            """,
            (fy, len(raw_bk_lines)),
        )
        batch_id = int(cur_batch.lastrowid)

        confirm_pairs = []
        for idx, ln in enumerate(raw_bk_lines, start=1):
            direction = "CREDIT" if ln["credit_amount"] > 0 else "DEBIT"
            amt = ln["credit_amount"] if ln["credit_amount"] > 0 else ln["debit_amount"]
            cur_line = conn.execute(
                """
                INSERT INTO bank_statement_lines (
                    batch_id, fy_label, txn_date, value_date, narration, utr_no, cheque_no,
                    debit_amount, credit_amount, balance_amount, txn_direction, amount, row_hash, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '2026-12-11 10:30:00')
                """,
                (
                    batch_id,
                    fy,
                    ln["txn_date"],
                    ln["txn_date"],
                    ln["narration"],
                    ln["utr_no"],
                    ln["cheque_no"],
                    ln["debit_amount"],
                    ln["credit_amount"],
                    ln["balance_amount"],
                    direction,
                    amt,
                    f"SEED-BK-{idx:04d}",
                ),
            )
            bk_id = int(cur_line.lastrowid)
            if ln["confirm"] and ln["cb_key"]:
                confirm_pairs.append((cb_ids[ln["cb_key"]], bk_id, ln["utr_no"] or ln["cheque_no"], amt))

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

    # Pre-populate Assisted Matching suggestions for remaining unmatched Nov/Dec items
    matching.run_assisted_matching(db_path, fy_label=fy)


def get_sample_import_csv() -> str:
    """Return a sample SBI-style CSV string for testing the Bank Statement Import UI."""
    return (
        "Txn Date,Value Date,Description,Ref No./Cheque No.,Debit,Credit,Balance\n"
        "12/12/2026,12/12/2026,TO NEFT MAURYA COMPUTER SYSTEMS SBINH26121277020,SBINH26121277020,81600.00,,10178194.00\n"
        "13/12/2026,13/12/2026,BY CLG 882104 KOSHI MOTORS AUCTION DEPOSIT,882104,,75000.00,10253194.00\n"
        "14/12/2026,14/12/2026,TO NEFT TDS CHALLAN MAURYA AMC,SBINH26121477021,3400.00,,10249794.00\n"
    )
