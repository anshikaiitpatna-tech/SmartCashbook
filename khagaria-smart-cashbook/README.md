# Smart e-Cashbook and Automated Bank Reconciliation System (Khagaria)

**स्मार्ट ई-रोकड़ बही एवं स्वचालित बैंक समाधान प्रणाली — जिला प्रशासन, खगड़िया (Problem Statement 5)**

An offline-capable prototype built with **Python, Streamlit, SQLite, and Pandas/NumPy** for District Administration, Khagaria. It connects to **zero external bank APIs** and executes **no real financial transactions**.

---

## Project Structure

- `app.py` — Streamlit UI with bilingual (English + Hindi) headers, role-based access, Maker-Checker controls, Cashbook, Allotments, Advances, Bank Import/Matching, BRS, and Audit Log.
- `db.py` — SQLite schema, PBKDF2-HMAC-SHA256 authentication, Maker-Checker locking, monthly period locks, immutable `audit_log` (protected by SQLite `BEFORE UPDATE`/`BEFORE DELETE` triggers), allotments, advances, and double-column balance calculations.
- `matching.py` — CSV/Excel/Manual/PDF-fallback bank statement parser, column-mapping auto-guesser, UTR-first assisted matching engine (`EXACT`, `TOLERANCE`, `POTENTIAL` tiers with human-readable match reasons), and exception/stale-cheque detection.
- `reports.py` — Bank Reconciliation Statement (BRS) generator, daily closing balance report, CSV/Excel/Printable HTML/ReportLab PDF exports.
- `seed_data.py` — Auto-seeding FY 2026–27 synthetic Khagaria dataset with realistic edge cases + one-click Reset/Re-Seed support.
- `run_app.bat` / `run_app.sh` — Single-click startup scripts.
- `tests/test_core.py` — Automated `pytest` verification suite.

---

## Quick Start

### Option 1: One-Click Startup
- **Windows:** Double-click `run_app.bat`
- **Linux / macOS:** Run `chmod +x run_app.sh && ./run_app.sh`

### Option 2: Terminal
```bash
pip install -r requirements.txt
streamlit run app.py
```

The app automatically creates and seeds `khagaria_cashbook.db` on first launch.

---

## Accounts

Three fixed users: `clerk_khagaria`, `ao_khagaria`, `admin_khagaria`. Before starting the app, set `CLERK_PASSWORD`, `AO_PASSWORD` and `ADMIN_PASSWORD` (8+ characters each). Optionally set `CASHBOOK_DB_PATH` to a file on a persistent disk. Nobody can approve their own voucher or allotment.

---

## Pre-Seeded Demo Scenarios & Edge Cases (FY 2026–27)

1. **Opening Balances & Period Locks:** Approved Opening Cash (`₹45,000.00`) and Opening Bank (`₹18,50,000.00`); April–October 2026 `LOCKED`, November 2026–March 2027 `OPEN`.
2. **Allotment vs. Receipt Separation:** Sanctioned LoCs across Establishment, SDRF, 15th Finance Commission, Health, and Social Welfare tracked separately from actual funds received.
3. **Gross vs. Net & TDS/GST-TDS:** Relief supply voucher (`₹2,50,000` Gross -> `₹5,000` TDS + `₹5,000` GST-TDS -> `₹2,40,000` Net) plus a live Nov 2026 Gross-vs-Net discrepancy (`₹1,00,000` Bank vs `₹98,000` Cashbook Net) in Assisted Matching.
4. **Stale Cheque (> 90 days) & Unpresented Cheque:** Cheque `441082` (`₹38,500`, dated `2026-08-18`) flagged as `STALE_CHEQUE` in Exceptions & BRS; Cheque `441105` (`₹64,000`, dated `2026-11-25`) shown as normal Unpresented Cheque.
5. **Unrecorded Bank Charges & Interest:** Bank SMS/NEFT/Folio charges (`₹590`, `₹236`) and Quarterly SB Interest (`₹14,820`) flagged with 1-click Draft Cashbook Voucher creation.
6. **Duplicate-Looking Entries & NEFT Reversal:** Back-to-back ₹15,000 stationery payments flagged as `POTENTIAL_DUPLICATE`; NEFT bounce/reversal pair (`₹42,000`) surfaced in the Exception Queue.
7. **Staff & Agency Advances:** Settled, Partial, Recent, and Overdue (`>90 days`) advances with ageing buckets.
8. **Post-Approval Correction Workflow:** `VCH-2026-013-ADJ` linked to locked `VCH-2026-013` with immutable Audit Log tracking.

---

## Running Tests

```bash
pytest -v
```
