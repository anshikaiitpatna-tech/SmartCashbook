"""Tests for production mode, users, backup, FY rollover, and bank layouts."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

for _k in ("CLERK_PASSWORD", "AO_PASSWORD", "ADMIN_PASSWORD"):
    os.environ[_k] = "test-pass-123"

import config
import db
import matching
import seed_data


FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture()
def demo_db(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setenv("CASHBOOK_MODE", "demo")
    # reload mode
    db_path = tmp_path / "demo.db"
    seed_data.reset_and_seed(db_path)
    return db_path


@pytest.fixture()
def prod_db(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setenv("CASHBOOK_MODE", "production")
    db_path = tmp_path / "prod.db"
    # force production path
    import importlib
    importlib.reload(config)
    seed_data.ensure_seeded(db_path)
    return db_path


def test_production_start_has_no_transactions(prod_db: Path) -> None:
    users = db.list_users(prod_db, include_inactive=True)
    assert len(users) == 3
    assert db.list_fy_labels(prod_db) == []
    # no cashbook rows possible without FY; table empty
    with db.db_session(prod_db) as conn:
        n = conn.execute("SELECT COUNT(*) AS c FROM cashbook_entries").fetchone()["c"]
    assert n == 0


def test_demo_still_seeds_transactions(demo_db: Path) -> None:
    entries = db.list_cashbook_entries(demo_db, "2026-27")
    assert len(entries) >= 20


def test_inactive_user_cannot_login(demo_db: Path) -> None:
    db.set_user_active(demo_db, "clerk_khagaria", False, "admin_khagaria", "ADMIN")
    assert db.authenticate_user(demo_db, "clerk_khagaria", "test-pass-123") is None
    db.set_user_active(demo_db, "clerk_khagaria", True, "admin_khagaria", "ADMIN")
    assert db.authenticate_user(demo_db, "clerk_khagaria", "test-pass-123") is not None


def test_password_change(demo_db: Path) -> None:
    db.change_own_password(demo_db, "clerk_khagaria", "test-pass-123", "new-pass-456")
    assert db.authenticate_user(demo_db, "clerk_khagaria", "test-pass-123") is None
    assert db.authenticate_user(demo_db, "clerk_khagaria", "new-pass-456") is not None
    with pytest.raises(PermissionError):
        db.change_own_password(demo_db, "clerk_khagaria", "wrong-old", "another-pass")


def test_ensure_seeded_does_not_overwrite_passwords(demo_db: Path, monkeypatch) -> None:
    db.change_own_password(demo_db, "clerk_khagaria", "test-pass-123", "changed-pass-99")
    monkeypatch.setenv("CLERK_PASSWORD", "test-pass-123")
    seed_data.ensure_seeded(demo_db)
    # still the changed password
    assert db.authenticate_user(demo_db, "clerk_khagaria", "changed-pass-99") is not None


def test_backup_and_restore_validation(demo_db: Path, tmp_path: Path) -> None:
    bak = tmp_path / "backup.db"
    db.backup_database(demo_db, bak)
    ok, msg = db.validate_cashbook_db(bak)
    assert ok, msg
    bad = tmp_path / "bad.db"
    bad.write_text("not a database")
    ok2, _ = db.validate_cashbook_db(bad)
    assert not ok2
    # restore into a new path
    live = tmp_path / "live.db"
    db.backup_database(demo_db, live)
    db.restore_database(bak, live, "admin_khagaria", "ADMIN")
    assert db.authenticate_user(live, "admin_khagaria", "test-pass-123") is not None


def test_fy_rollover_carries_balances(demo_db: Path) -> None:
    _, summary = db.get_cashbook_with_balances(demo_db, "2026-27", include_pending=False)
    new_fy = db.rollover_financial_year(demo_db, "2026-27", "admin_khagaria", "ADMIN")
    assert new_fy == "2027-28"
    cfg = db.get_fy_config(demo_db, new_fy)
    assert cfg is not None
    assert cfg["opening_cash"] == summary["closing_cash"]
    assert cfg["opening_bank"] == summary["closing_bank"]
    assert cfg["is_approved"] == 0
    old = db.get_fy_config(demo_db, "2026-27")
    assert old["is_closed"] == 1
    # unsettled advances carried
    adv = db.list_advances_with_ageing(demo_db, new_fy)
    assert len(adv) >= 1


def test_bank_layouts_sbi_pnb_bob() -> None:
    # SBI
    raw = (FIXTURES / "sbi_sample.csv").read_bytes()
    df, _, src = matching.load_statement_file(raw, "sbi_sample.csv", layout_key="sbi")
    assert src == "CSV"
    assert len(df) >= 3  # opening/closing skipped
    mapping = matching.guess_column_mapping(list(df.columns))
    lines, errors = matching.standardise_dataframe(df, mapping)
    assert len(errors) == 0
    assert len(lines) >= 3
    assert lines[0]["txn_date"] == "2026-12-12"

    # PNB with dd-MMM-yyyy
    raw = (FIXTURES / "pnb_sample.csv").read_bytes()
    df, _, _ = matching.load_statement_file(raw, "pnb.csv", layout_key="pnb")
    mapping = matching.guess_column_mapping(list(df.columns))
    lines, errors = matching.standardise_dataframe(df, mapping)
    assert any(l["txn_date"] == "2026-12-05" for l in lines)

    # BoB with single Amount + Dr/Cr and a bad date row
    raw = (FIXTURES / "bob_sample.csv").read_bytes()
    df, _, _ = matching.load_statement_file(raw, "bob.csv", layout_key="bob")
    mapping = matching.guess_column_mapping(list(df.columns))
    # force amount/drcr mapping if guess misses
    if not mapping.get("amount"):
        mapping["amount"] = "Amount"
    if not mapping.get("drcr"):
        mapping["drcr"] = "Dr/Cr"
    if not mapping.get("txn_date"):
        mapping["txn_date"] = "Date"
    if not mapping.get("narration"):
        mapping["narration"] = "Narration"
    lines, errors = matching.standardise_dataframe(df, mapping, strict_dates=True)
    assert len(errors) >= 1
    assert any(e["error"] == "Unparseable date" for e in errors)
    assert any(l["txn_direction"] == "DEBIT" for l in lines)
    assert any(l["txn_direction"] == "CREDIT" for l in lines)


def test_admin_create_user(demo_db: Path) -> None:
    db.admin_create_user(
        demo_db, "new_clerk", "New Clerk", "CLERK", "Clerk", "securepass1",
        "admin_khagaria", "ADMIN",
    )
    assert db.authenticate_user(demo_db, "new_clerk", "securepass1") is not None
    with pytest.raises(PermissionError):
        db.admin_create_user(
            demo_db, "x", "X", "CLERK", "d", "securepass1", "clerk_khagaria", "CLERK",
        )


def test_reset_blocked_in_production(prod_db: Path, monkeypatch) -> None:
    monkeypatch.setenv("CASHBOOK_MODE", "production")
    import importlib
    importlib.reload(config)
    with pytest.raises(PermissionError):
        seed_data.reset_and_seed(prod_db)
