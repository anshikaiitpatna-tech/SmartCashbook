"""Automated verification suite for Smart e-Cashbook & Automated BRS (Khagaria)."""

from __future__ import annotations

import io
import os
import sqlite3
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

for _k in ("CLERK_PASSWORD", "AO_PASSWORD", "ADMIN_PASSWORD"):
    os.environ[_k] = "test-pass-123"

import db
import matching
import reports
import seed_data


@pytest.fixture()
def temp_db(tmp_path: Path) -> Path:
    db_path = tmp_path / "test_khagaria.db"
    seed_data.reset_and_seed(db_path)
    return db_path


def test_auth_and_seed_counts(temp_db: Path) -> None:
    assert db.authenticate_user(temp_db, "clerk_khagaria", "test-pass-123") is not None
    assert db.authenticate_user(temp_db, "ao_khagaria", "test-pass-123") is not None
    assert db.authenticate_user(temp_db, "admin_khagaria", "test-pass-123") is not None
    assert db.authenticate_user(temp_db, "clerk_khagaria", "wrongpass") is None

    entries = db.list_cashbook_entries(temp_db, "2026-27")
    assert len(entries) >= 20
    assert any(e["status"] == "PENDING" for e in entries)
    assert any(e["status"] == "DRAFT" for e in entries)


def test_maker_checker_lock_correction_and_immutable_audit(temp_db: Path) -> None:
    # Clerk creates draft and submits
    eid = db.create_cashbook_entry(
        temp_db,
        {
            "fy_label": "2026-27",
            "txn_date": "2026-12-15",
            "voucher_no": "VCH-TEST-001",
            "account_head": db.ACCOUNT_HEADS[0],
            "fund_source": db.FUND_SOURCES[0],
            "narration": "Test Printer Purchase",
            "txn_type": "PAYMENT",
            "mode_column": "BANK",
            "payment_submode": "NEFT",
            "party_name": "Test Vendor",
            "utr_no": "SBINH26121599999",
            "gross_amount": 50000.0,
            "tds_amount": 1000.0,
        },
        actor_username="clerk_khagaria",
        actor_role="CLERK",
        submit_immediately=True,
    )

    # Clerk cannot approve
    with pytest.raises(PermissionError):
        db.review_cashbook_entry(temp_db, eid, "APPROVED", "clerk_khagaria", "CLERK")

    # Accounts Officer approves -> locks entry
    db.review_cashbook_entry(temp_db, eid, "APPROVED", "ao_khagaria", "ACCOUNTS_OFFICER", "OK")

    with pytest.raises(PermissionError):
        db.update_cashbook_entry(
            temp_db,
            eid,
            {
                "txn_date": "2026-12-15",
                "voucher_no": "VCH-TEST-001",
                "account_head": db.ACCOUNT_HEADS[0],
                "fund_source": db.FUND_SOURCES[0],
                "narration": "Tampered",
                "txn_type": "PAYMENT",
                "mode_column": "BANK",
                "gross_amount": 100.0,
            },
            "admin_khagaria",
            "ADMIN",
        )

    with pytest.raises(PermissionError):
        db.delete_draft_entry(temp_db, eid, "admin_khagaria", "ADMIN")

    # Post-approval correction works & links to original
    corr_id = db.create_cashbook_entry(
        temp_db,
        {
            "fy_label": "2026-27",
            "txn_date": "2026-12-15",
            "voucher_no": "VCH-TEST-001-ADJ",
            "account_head": db.ACCOUNT_HEADS[0],
            "fund_source": db.FUND_SOURCES[0],
            "narration": "Partial refund",
            "txn_type": "RECEIPT",
            "mode_column": "BANK",
            "gross_amount": 2000.0,
            "entry_kind": "CORRECTION",
            "parent_entry_id": eid,
            "correction_reason": "Vendor credit note received",
        },
        "clerk_khagaria",
        "CLERK",
        submit_immediately=True,
    )
    assert corr_id > eid

    # Audit log is immutable via SQLite triggers
    with db.db_session(temp_db) as conn:
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("UPDATE audit_log SET summary = 'tampered' WHERE id = 1")
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("DELETE FROM audit_log WHERE id = 1")


def test_period_lock_blocks_regular_entries(temp_db: Path) -> None:
    # 2026-06 is LOCKED in seeded data
    with pytest.raises(PermissionError):
        db.create_cashbook_entry(
            temp_db,
            {
                "fy_label": "2026-27",
                "txn_date": "2026-06-15",
                "voucher_no": "VCH-LOCKED-TEST",
                "account_head": db.ACCOUNT_HEADS[0],
                "fund_source": db.FUND_SOURCES[0],
                "narration": "Backdated regular entry",
                "txn_type": "PAYMENT",
                "mode_column": "CASH",
                "gross_amount": 500.0,
            },
            "clerk_khagaria",
            "CLERK",
        )


def test_allotment_vs_receipt_separation_and_balances(temp_db: Path) -> None:
    allot_summary = db.get_allotment_vs_receipt_summary(temp_db, "2026-27")
    assert len(allot_summary) >= 4
    est = next(
        r
        for r in allot_summary
        if r["account_head"].startswith("2053") and r["fund_source"].startswith("State Plan")
    )
    assert est["sanctioned_allotment"] == 2500000.0
    assert est["actual_receipts"] < est["sanctioned_allotment"]

    entries, bal_summary = db.get_cashbook_with_balances(temp_db, "2026-27", include_pending=False)
    assert bal_summary["opening_cash"] == 45000.0
    assert bal_summary["opening_bank"] == 1850000.0
    assert len(entries) > 0
    assert entries[-1]["running_cash_balance"] == bal_summary["closing_cash"]
    assert entries[-1]["running_bank_balance"] == bal_summary["closing_bank"]


def test_assisted_matching_tiers_and_no_auto_confirm(temp_db: Path) -> None:
    suggested = db.list_matches(temp_db, "2026-27", statuses=["SUGGESTED"])
    tiers = {m["match_tier"] for m in suggested}
    assert "EXACT" in tiers
    assert "TOLERANCE" in tiers
    # Ensure PFMS26110588009 (Exact UTR) and SBINH26111911011 (Gross vs Net Tolerance) remain SUGGESTED until confirmed
    assert all(m["status"] == "SUGGESTED" for m in suggested)
    assert all(bool(m["match_reason"]) for m in suggested)

    # Test CSV import standardisation
    raw_df = pd.read_csv(io.StringIO(seed_data.get_sample_import_csv()))
    mapping = matching.guess_column_mapping(list(raw_df.columns))
    std_lines, std_errs = matching.standardise_dataframe(raw_df, mapping)
    assert len(std_errs) == 0
    assert len(std_lines) == 3
    assert std_lines[0]["txn_date"] == "2026-12-12"
    assert std_lines[0]["utr_no"] == "SBINH26121277020"


def test_exceptions_stale_cheque_brs_and_exports(temp_db: Path) -> None:
    exceptions = matching.build_exception_queue(temp_db, "2026-27", as_of_date="2026-12-15")
    exc_types = {e["exception_type"] for e in exceptions}
    assert "STALE_CHEQUE" in exc_types
    assert "UNRECORDED_BANK_CHARGE" in exc_types
    assert "UNRECORDED_BANK_INTEREST" in exc_types
    assert "POTENTIAL_DUPLICATE" in exc_types

    brs = reports.generate_brs(temp_db, "2026-27", as_of_date="2026-12-15")
    assert brs["counts"]["stale_cheques_count"] >= 1
    # Mathematical reconciliation check: Cashbook + BRS adjustments == Bank Statement Closing
    assert brs["unresolved_difference"] == 0.0

    # Verify exports produce valid non-empty bytes
    df_brs = pd.DataFrame(brs["summary_lines"])
    csv_b = reports.dataframe_to_csv_bytes(df_brs)
    xlsx_b = reports.build_excel_workbook_bytes({"BRS": df_brs}, "BRS Test")
    pdf_b = reports.build_brs_pdf_bytes(brs, exceptions)
    html_s = reports.build_printable_html_report("BRS", "Test", df_brs)

    assert len(csv_b) > 50
    assert xlsx_b[:2] == b"PK"
    assert pdf_b[:4] == b"%PDF"
    assert "District Administration, Khagaria" in html_s


def _voucher(temp_db: Path, no: str, date_: str = "2026-12-10") -> int:
    data = {"txn_date": date_, "voucher_no": no, "account_head": db.ACCOUNT_HEADS[0], "fund_source": db.FUND_SOURCES[0],
            "narration": "x", "txn_type": "PAYMENT", "mode_column": "BANK", "gross_amount": 100.0}
    return db.create_cashbook_entry(temp_db, data, "admin_khagaria", "ADMIN", submit_immediately=True)


def test_regressions(temp_db: Path) -> None:
    eid = _voucher(temp_db, "REG-1")
    with pytest.raises(PermissionError):
        db.review_cashbook_entry(temp_db, eid, "APPROVED", "admin_khagaria", "ADMIN")
    with pytest.raises(ValueError):
        _voucher(temp_db, "reg-1")

    line = {"txn_date": "2026-12-11", "narration": "SMS CHARGE", "debit_amount": 17.7}
    assert db.insert_bank_statement_batch(temp_db, "2026-27", "b", "CSV", "f", [line, dict(line)], "a", "ADMIN")[1] == 2
    assert db.insert_bank_statement_batch(temp_db, "2026-27", "b", "CSV", "f", [line, dict(line)], "a", "ADMIN")[1] == 0

    matching.run_assisted_matching(temp_db, "2026-27")
    first = db.list_matches(temp_db, "2026-27", statuses=["SUGGESTED"])[0]["match_group_id"]
    db.decide_match_group(temp_db, "2026-27", first, "CONFIRMED", "a", "ADMIN")
    matching.run_assisted_matching(temp_db, "2026-27")
    assert first not in {m["match_group_id"] for m in db.list_matches(temp_db, "2026-27", statuses=["SUGGESTED"])}
    with pytest.raises(ValueError):
        db.decide_match_group(temp_db, "2026-27", first, "REJECTED", "a", "ADMIN")
