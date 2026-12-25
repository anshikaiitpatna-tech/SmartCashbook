# Smart e-Cashbook and Automated Bank Reconciliation System (Khagaria)

**स्मार्ट ई-रोकड़ बही एवं स्वचालित बैंक समाधान प्रणाली — जिला प्रशासन, खगड़िया**

Offline-capable prototype: **Python, Streamlit, SQLite, Pandas**.
**No external bank APIs. No real financial transactions.** Single-office SQLite database.

## Project structure

- `app.py` — Streamlit UI (role-based, bilingual toggle, FY selector)
- `db.py` — Schema, auth, maker-checker, locks, FY rollover, backup/restore
- `matching.py` — Bank parsers (SBI/PNB/BoB/Union/Gramin layouts), assisted matching
- `reports.py` — BRS, exports (CSV/Excel/PDF/HTML)
- `seed_data.py` — Demo seed / production bootstrap
- `config.py` — `CASHBOOK_MODE` = production | demo
- `translations.py` — English / Hindi UI strings
- `tests/` — pytest suite + bank fixtures
- `USER_GUIDE.md` — Hindi + English operator guide
- `screenshots/` — Placeholder for UI screenshots

## Setup (Windows)

1. Install Python 3.11+ and add to PATH.
2. Open a terminal in this folder.
3. `pip install -r requirements.txt`
4. Set passwords (min 8 characters each):

```bat
set CLERK_PASSWORD=your-clerk-pass
set AO_PASSWORD=your-ao-pass
set ADMIN_PASSWORD=your-admin-pass
```

5. Optional: `set CASHBOOK_DB_PATH=D:\cashbook\khagaria.db`
6. Optional: `set CASHBOOK_MODE=demo` for synthetic dataset (default **production**).
7. Double-click `run_app.bat` or run `streamlit run app.py`.

### Linux / macOS

```bash
export CLERK_PASSWORD=... AO_PASSWORD=... ADMIN_PASSWORD=...
# export CASHBOOK_MODE=demo
chmod +x run_app.sh && ./run_app.sh
```

## Production vs Demo

| | Production (default) | Demo |
|--|----------------------|------|
| Seed | Schema + 3 bootstrap users only | Full FY 2026-27 synthetic data |
| First run | Admin office/bank/FY setup screen | Ready to explore |
| Reset & Re-Seed | Hidden / blocked | Admin control |

Env-var passwords create the initial three accounts only; **existing user passwords are never overwritten on startup**.

## Security

- Maker cannot approve own voucher/allotment.
- Unique voucher numbers per FY; locked months block entries.
- Match decisions only on SUGGESTED rows; audit log append-only.
- Passwords: PBKDF2-HMAC-SHA256; never written to the audit log.

## Offline

No network required after `pip install`. Bank statements import from local CSV/Excel only.

## Limitations (prototype)

- Not connected to any real bank or PFMS/IFMS.
- Single-office SQLite (not multi-PC concurrent write design).
- PDF import is best-effort offline text extraction.
- Validate with your accounts team before production reliance.

## Tests

```bash
export CASHBOOK_MODE=demo CLERK_PASSWORD=test-pass-123 AO_PASSWORD=test-pass-123 ADMIN_PASSWORD=test-pass-123
pytest -v
```
