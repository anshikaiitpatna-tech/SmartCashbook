"""Bank Statement Parser, Standardiser, and UTR-First Assisted Matching Engine.

District Administration, Khagaria — Offline rule-based reconciliation engine.
Supports CSV, Excel, manual/pasted text, and basic structured PDF extraction.
"""

from __future__ import annotations

import io
import re
import uuid
import zlib
from datetime import date, datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

import db

BANK_CHARGE_KEYWORDS = (
    "SMS",
    "CHG",
    "CHARGE",
    "CHARGES",
    "FEE",
    "FOLIO",
    "COMM",
    "COMMISSION",
    "MIN BAL",
    "AMC",
    "PENALTY",
    "GST ON CHG",
)

BANK_INTEREST_KEYWORDS = (
    "INTEREST",
    "INT CR",
    "INT.PD",
    "SB INT",
    "CR INT",
    "FLEXI INT",
    "MOD INT",
)


# Bank layout configs: small entries so a new bank is just another dict.
BANK_LAYOUTS = {
    "generic": {
        "label": "Generic / Auto-detect",
        "skip_patterns": [
            r"opening\s*balance", r"closing\s*balance", r"brought\s*forward",
            r"carried\s*forward", r"page\s*\d+", r"statement\s*summary",
            r"account\s*summary", r"total\s*(debit|credit|withdrawal|deposit)",
        ],
    },
    "sbi": {
        "label": "State Bank of India (SBI)",
        "skip_patterns": [
            r"opening\s*balance", r"closing\s*balance", r"brought\s*forward",
            r"account\s*statement", r"branch\s*code", r"page\s*\d+\s*of",
        ],
    },
    "pnb": {
        "label": "Punjab National Bank (PNB)",
        "skip_patterns": [
            r"opening\s*balance", r"closing\s*balance", r"b/f", r"c/f", r"page\s*no",
        ],
    },
    "bob": {
        "label": "Bank of Baroda",
        "skip_patterns": [
            r"opening\s*balance", r"closing\s*balance", r"balance\s*brought", r"balance\s*carried",
        ],
    },
    "union": {
        "label": "Union Bank of India",
        "skip_patterns": [
            r"opening\s*balance", r"closing\s*balance", r"page\s*\d+",
        ],
    },
    "gramin": {
        "label": "Gramin / Regional Rural Bank",
        "skip_patterns": [
            r"opening\s*balance", r"closing\s*balance", r"b/f", r"c/f", r"account\s*summary",
        ],
    },
}


def skip_summary_rows(df, layout_key: str = "generic"):
    """Drop header/footer/account-summary rows using layout skip patterns."""
    import re as _re
    layout = BANK_LAYOUTS.get(layout_key) or BANK_LAYOUTS["generic"]
    patterns = [_re.compile(p, _re.IGNORECASE) for p in layout.get("skip_patterns", [])]
    if not patterns or df.empty:
        return df

    def _row_is_noise(row):
        text = " ".join(str(v) for v in row.values if v is not None and str(v).strip() not in ("", "nan"))
        return any(p.search(text) for p in patterns)

    mask = df.apply(_row_is_noise, axis=1)
    return df.loc[~mask].reset_index(drop=True)


def load_statement_file(file_bytes: bytes, filename: str, sheet_name=None, layout_key: str = "generic"):
    """Load CSV/Excel bytes into a DataFrame. Returns (df, sheet_names, source_type)."""
    name = (filename or "").lower()
    if name.endswith((".xlsx", ".xls")):
        xl = pd.ExcelFile(io.BytesIO(file_bytes))
        sheets = list(xl.sheet_names)
        chosen = sheet_name if sheet_name in sheets else sheets[0]
        df = xl.parse(chosen, dtype=str)
        df = skip_summary_rows(df, layout_key)
        return df, sheets, "EXCEL"
    text = file_bytes.decode("utf-8", errors="replace")
    lines = text.splitlines()
    start = 0
    for i, line in enumerate(lines):
        if line.count(",") >= 2 or line.count("\t") >= 2:
            start = i
            break
    cleaned = "\n".join(lines[start:])
    df = pd.read_csv(io.StringIO(cleaned), dtype=str)
    df = skip_summary_rows(df, layout_key)
    return df, [], "CSV"


def parse_date_str(val: Any) -> Optional[str]:
    """Normalise varied Indian/ISO date formats to YYYY-MM-DD."""
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return None
    if isinstance(val, (datetime, pd.Timestamp)):
        return val.strftime("%Y-%m-%d")
    if isinstance(val, date):
        return val.strftime("%Y-%m-%d")
    text = str(val).strip()
    if not text or text.lower() in ("nan", "nat", "none", "-"):
        return None
    text = re.sub(r"\s+", " ", text)
    for fmt in (
        "%Y-%m-%d",
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%d.%m.%Y",
        "%d-%b-%Y",
        "%d %b %Y",
        "%d-%B-%Y",
        "%d %B %Y",
        "%d/%m/%y",
        "%d-%m-%y",
        "%Y/%m/%d",
    ):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    parsed = pd.to_datetime(text, dayfirst=True, errors="coerce")
    if pd.notna(parsed):
        return parsed.strftime("%Y-%m-%d")
    return None


def parse_amount_val(val: Any) -> float:
    """Parse currency strings like '₹1,25,000.50 Cr' or '(450.00)' into float."""
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return 0.0
    if isinstance(val, (int, float, np.number)):
        return round(abs(float(val)), 2)
    text = str(val).strip()
    if not text or text.lower() in ("nan", "none", "-", "--", "nil"):
        return 0.0
    text = text.replace("₹", "").replace("Rs.", "").replace("Rs", "").replace("INR", "")
    text = re.sub(r"\b(CR|DR)\b", "", text, flags=re.IGNORECASE)
    text = text.replace(",", "").replace("(", "").replace(")", "").strip()
    try:
        return round(abs(float(text)), 2)
    except ValueError:
        m = re.search(r"[-+]?\d+(?:\.\d+)?", text)
        return round(abs(float(m.group(0))), 2) if m else 0.0


def extract_utr_from_text(text: str) -> str:
    """Extract UTR / NEFT / RTGS / PFMS / IMPS reference tokens from narration."""
    if not text:
        return ""
    upper = text.upper()
    patterns = [
        r"\b((?:SBIN|PUNB|CNRB|BKID|BARB|UCBA|CBIN|HDFC|ICIC|UTIB|IDIB|MAHB)[A-Z0-9]{8,18})\b",
        r"\b(PFMS[A-Z0-9]{6,18})\b",
        r"\b(?:UTR|NEFT|RTGS|IMPS|REF|TXN)[\s:/#-]*([A-Z0-9]{10,22})\b",
        r"/([A-Z]{4}[A-Z0-9]{8,18})/",
    ]
    for pat in patterns:
        m = re.search(pat, upper)
        if m:
            candidate = m.group(1).strip()
            if any(ch.isdigit() for ch in candidate) and len(candidate) >= 8:
                return candidate
    return ""


def extract_cheque_from_text(text: str) -> str:
    """Extract 5-8 digit cheque / instrument number from narration."""
    if not text:
        return ""
    upper = text.upper()
    patterns = [
        r"\b(?:CHQ|CHEQUE|INST|CLG)[\s.:/#-]*(?:NO[\s.:/#-]*)?(\d{5,8})\b",
        r"\bTO\s+CLG\s+(\d{5,8})\b",
    ]
    for pat in patterns:
        m = re.search(pat, upper)
        if m:
            return m.group(1).strip()
    return ""


def guess_column_mapping(columns: List[str]) -> Dict[str, Optional[str]]:
    """Auto-suggest bank statement column mappings from header names."""
    norm = {c: re.sub(r"[^a-z0-9]+", " ", str(c).lower()).strip() for c in columns}

    def find_col(candidates: Tuple[str, ...]) -> Optional[str]:
        for cand in candidates:
            for orig, low in norm.items():
                if low == cand or cand in low:
                    return orig
        return None

    return {
        "txn_date": find_col(("txn date", "transaction date", "tran date", "posting date", "date")),
        "value_date": find_col(("value date", "val date")),
        "narration": find_col(("narration", "particulars", "description", "remarks", "details")),
        "utr_no": find_col(("utr", "utr no", "ref no", "reference", "txn ref", "cheque ref")),
        "cheque_no": find_col(("cheque", "chq no", "chq", "instrument", "inst no")),
        "debit": find_col(("debit", "withdrawal", "dr amt", "paid out", "withdrawal amt")),
        "credit": find_col(("credit", "deposit", "cr amt", "paid in", "deposit amt")),
        "amount": find_col(("amount", "txn amount", "amt")),
        "drcr": find_col(("dr cr", "cr dr", "type", "drcr", "direction")),
        "balance": find_col(("balance", "closing bal", "running bal", "bal")),
    }


def standardise_dataframe(
    df: pd.DataFrame,
    mapping: Dict[str, Optional[str]],
    *,
    strict_dates: bool = True,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Convert a mapped raw DataFrame into standardised bank statement line dicts.

    Returns (valid_lines, errors). Unparseable dates are listed in errors when strict_dates=True.
    """
    lines: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    date_col = mapping.get("txn_date")
    narr_col = mapping.get("narration")
    if not date_col or not narr_col:
        raise ValueError("Mapping must specify at least Transaction Date and Narration columns.")

    for idx, row in df.iterrows():
        row_num = int(idx) + 1 if isinstance(idx, (int, float)) else idx
        raw_date_val = row.get(date_col)
        txn_date = parse_date_str(raw_date_val)
        if not txn_date:
            if strict_dates and raw_date_val is not None and str(raw_date_val).strip() not in ("", "nan", "None", "-"):
                errors.append({"row": row_num, "field": "txn_date", "value": str(raw_date_val), "error": "Unparseable date"})
            continue
        narration = str(row.get(narr_col) or "").strip()
        if not narration or narration.lower() in ("nan", "none"):
            narration = "Bank Statement Entry"

        val_date = parse_date_str(row.get(mapping["value_date"])) if mapping.get("value_date") else txn_date
        raw_utr = str(row.get(mapping["utr_no"]) or "").strip() if mapping.get("utr_no") else ""
        if raw_utr.lower() in ("nan", "none", "-", ""):
            raw_utr = ""
        utr_no = (raw_utr.upper() if raw_utr else extract_utr_from_text(narration))

        raw_chq = str(row.get(mapping["cheque_no"]) or "").strip() if mapping.get("cheque_no") else ""
        if raw_chq.lower() in ("nan", "none", "-", ""):
            raw_chq = ""
        raw_chq = re.sub(r"\.0$", "", raw_chq)
        cheque_no = raw_chq if raw_chq else extract_cheque_from_text(narration)

        debit = 0.0
        credit = 0.0
        if mapping.get("debit") or mapping.get("credit"):
            if mapping.get("debit"):
                debit = parse_amount_val(row.get(mapping["debit"]))
            if mapping.get("credit"):
                credit = parse_amount_val(row.get(mapping["credit"]))
        if debit <= 0 and credit <= 0 and mapping.get("amount"):
            amt = parse_amount_val(row.get(mapping["amount"]))
            drcr_val = str(row.get(mapping.get("drcr")) or "").strip().upper() if mapping.get("drcr") else ""
            raw_amt_str = str(row.get(mapping["amount"]) or "").upper()
            if "CR" in drcr_val or "CREDIT" in drcr_val or "CR" in raw_amt_str:
                credit = amt
            else:
                debit = amt

        if debit <= 0 and credit <= 0:
            continue

        bal = None
        if mapping.get("balance"):
            raw_bal = row.get(mapping["balance"])
            if raw_bal is not None and str(raw_bal).strip().lower() not in ("", "nan", "none", "-"):
                bal = parse_amount_val(raw_bal)
                b = str(raw_bal).strip().upper()
                if b.startswith(("-", "(")) or b.endswith("DR"):
                    bal = -bal

        lines.append(
            {
                "txn_date": txn_date,
                "value_date": val_date or txn_date,
                "narration": narration,
                "utr_no": utr_no,
                "cheque_no": cheque_no,
                "debit_amount": round(debit, 2),
                "credit_amount": round(credit, 2),
                "balance_amount": bal,
                "txn_direction": "CREDIT" if credit > 0 else "DEBIT",
                "amount": round(credit if credit > 0 else debit, 2),
            }
        )
    return lines, errors


def parse_pasted_statement_text(raw_text: str) -> pd.DataFrame:
    """Parse pasted CSV/TSV/pipe-delimited bank statement text into a DataFrame."""
    cleaned = raw_text.strip()
    if not cleaned:
        return pd.DataFrame()
    sample_line = cleaned.splitlines()[0]
    sep = ","
    if "\t" in sample_line:
        sep = "\t"
    elif "|" in sample_line:
        sep = "|"
    elif ";" in sample_line:
        sep = ";"
    return pd.read_csv(io.StringIO(cleaned), sep=sep)


def _parse_text_lines_to_df(lines: List[str]) -> pd.DataFrame:
    """Heuristic parser turning extracted statement text lines into a structured DataFrame."""
    date_re = re.compile(r"^(\d{2}[/-]\d{2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2}|\d{2}-[A-Za-z]{3}-\d{4})\b")
    num_re = re.compile(r"\b\d{1,3}(?:,\d{2,3})*(?:\.\d{1,2})\b|\b\d+\.\d{2}\b")
    rows = []
    for line in lines:
        s = re.sub(r"\s+", " ", line).strip()
        m = date_re.match(s)
        if not m:
            continue
        dt_str = m.group(1)
        rest = s[m.end() :].strip()
        nums = num_re.findall(rest)
        if not nums:
            continue
        narr = num_re.sub("", rest).strip(" -|")
        utr = extract_utr_from_text(s)
        chq = extract_cheque_from_text(s)
        upper_s = s.upper()
        amt = parse_amount_val(nums[0])
        bal = parse_amount_val(nums[-1]) if len(nums) >= 2 else None
        is_credit = any(k in upper_s for k in (" CR", "CREDIT", "BY ", "INT", "DEP"))
        rows.append(
            {
                "Txn Date": dt_str,
                "Narration": narr or s,
                "UTR/Ref": utr,
                "Cheque No": chq,
                "Debit": 0.0 if is_credit else amt,
                "Credit": amt if is_credit else 0.0,
                "Balance": bal,
            }
        )
    return pd.DataFrame(rows)


def extract_table_from_pdf_bytes(file_bytes: bytes) -> Tuple[pd.DataFrame, str]:
    """Attempt structured table/text extraction from a bank statement PDF offline.

    Tries `pdfplumber`, then `pypdf`/`PyPDF2`, then a pure-Python PDF stream fallback.
    """
    try:
        import pdfplumber  # type: ignore

        all_tables: List[pd.DataFrame] = []
        all_lines: List[str] = []
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            for page in pdf.pages:
                tables = page.extract_tables() or []
                for tbl in tables:
                    if len(tbl) >= 2:
                        headers = [str(h or f"col_{i}").strip() for i, h in enumerate(tbl[0])]
                        all_tables.append(pd.DataFrame(tbl[1:], columns=headers))
                txt = page.extract_text() or ""
                all_lines.extend(txt.splitlines())
        if all_tables:
            return pd.concat(all_tables, ignore_index=True), "Extracted structured tables via pdfplumber."
        df = _parse_text_lines_to_df(all_lines)
        if not df.empty:
            return df, "Extracted statement rows from PDF text via pdfplumber."
    except ImportError:
        pass
    except Exception as exc:
        return pd.DataFrame(), f"pdfplumber extraction failed: {exc}"

    for mod_name in ("pypdf", "PyPDF2"):
        try:
            mod = __import__(mod_name)
            reader = mod.PdfReader(io.BytesIO(file_bytes))
            lines = []
            for p in reader.pages:
                lines.extend((p.extract_text() or "").splitlines())
            df = _parse_text_lines_to_df(lines)
            if not df.empty:
                return df, f"Extracted statement rows via {mod_name}."
        except ImportError:
            continue
        except Exception:
            continue

    # Pure-Python fallback for uncompressed or FlateDecode PDF content streams
    extracted_strings: List[str] = []
    chunks = [file_bytes]
    for m in re.finditer(rb"stream[\r\n]+(.*?)[\r\n]+endstream", file_bytes, flags=re.DOTALL):
        raw_stream = m.group(1)
        try:
            chunks.append(zlib.decompress(raw_stream))
        except Exception:
            chunks.append(raw_stream)

    for chunk in chunks:
        for text_m in re.finditer(rb"\(([^()\\]{3,200})\)\s*Tj", chunk):
            try:
                extracted_strings.append(text_m.group(1).decode("latin-1", errors="ignore"))
            except Exception:
                pass
        for arr_m in re.finditer(rb"\[(.*?)\]\s*TJ", chunk, flags=re.DOTALL):
            parts = re.findall(rb"\(([^()\\]+)\)", arr_m.group(1))
            if parts:
                joined = "".join(p.decode("latin-1", errors="ignore") for p in parts)
                if len(joined.strip()) >= 3:
                    extracted_strings.append(joined)

    # Also check raw ASCII lines if user uploaded a plain text / simple PDF
    if not extracted_strings:
        extracted_strings = file_bytes.decode("latin-1", errors="ignore").splitlines()

    df = _parse_text_lines_to_df(extracted_strings)
    if not df.empty:
        return df, "Extracted statement lines using offline built-in PDF text parser."
    return pd.DataFrame(), (
        "Could not extract structured tables from this PDF (scanned/image PDF or unsupported encoding). "
        "Please export CSV/Excel from your bank portal or paste statement lines in Manual/Text mode."
    )


def _narration_similarity(a: str, b: str) -> float:
    """Blend SequenceMatcher ratio with meaningful token Jaccard overlap."""
    a_clean = re.sub(r"[^A-Z0-9\s]", " ", (a or "").upper()).strip()
    b_clean = re.sub(r"[^A-Z0-9\s]", " ", (b or "").upper()).strip()
    if not a_clean or not b_clean:
        return 0.0
    seq = SequenceMatcher(None, a_clean, b_clean).ratio()
    stop = {"TO", "BY", "FROM", "FOR", "AND", "THE", "OF", "NEFT", "RTGS", "IMPS", "CHQ", "NO", "CR", "DR", "PVT", "LTD"}
    tok_a = {t for t in a_clean.split() if len(t) >= 3 and t not in stop}
    tok_b = {t for t in b_clean.split() if len(t) >= 3 and t not in stop}
    if tok_a and tok_b:
        jacc = len(tok_a & tok_b) / len(tok_a | tok_b)
        return round(max(seq, 0.5 * seq + 0.5 * jacc), 3)
    return round(seq, 3)


def _norm_ref(val: Optional[str]) -> str:
    return re.sub(r"[^A-Z0-9]", "", (val or "").upper())


def _is_direction_compatible(cb_txn_type: str, bk_direction: str) -> bool:
    return (cb_txn_type == "PAYMENT" and bk_direction == "DEBIT") or (
        cb_txn_type == "RECEIPT" and bk_direction == "CREDIT"
    )


def run_assisted_matching(db_path: Path | str, fy_label: str = "2026-27") -> List[Dict[str, Any]]:
    """Run UTR-first rule-based assisted matching and store SUGGESTED matches.

    Strict rule: NEVER auto-confirms uncertain/potential matches; all generated
    matches start as SUGGESTED and require explicit staff confirmation.
    """
    all_cb = db.list_cashbook_entries(db_path, fy_label=fy_label, statuses=["APPROVED"], mode_column="BANK")
    all_bk = db.list_bank_lines(db_path, fy_label=fy_label)
    confirmed = db.list_matches(db_path, fy_label=fy_label, statuses=["CONFIRMED"])

    confirmed_cb_ids = {m["cashbook_entry_id"] for m in confirmed if m["cashbook_entry_id"]}
    confirmed_bk_ids = {m["bank_line_id"] for m in confirmed if m["bank_line_id"]}

    unmatched_cb = [c for c in all_cb if c["id"] not in confirmed_cb_ids]
    unmatched_bk = [b for b in all_bk if b["id"] not in confirmed_bk_ids]

    candidates: List[Dict[str, Any]] = []

    # 1. Pairwise 1-to-1 scoring (UTR-first, Cheque, Gross-vs-Net, Date/Narration)
    for cb in unmatched_cb:
        cb_dt = date.fromisoformat(cb["txn_date"])
        cb_utr = _norm_ref(cb.get("utr_no"))
        cb_chq = _norm_ref(cb.get("cheque_no"))
        cb_net = float(cb["net_amount"])
        cb_gross = float(cb["gross_amount"])
        cb_ded = float(cb["deductions_amount"])
        cb_text = f"{cb.get('party_name', '')} {cb.get('narration', '')}"

        for bk in unmatched_bk:
            if not _is_direction_compatible(cb["txn_type"], bk["txn_direction"]):
                continue
            bk_dt = date.fromisoformat(bk["txn_date"])
            days_diff = (bk_dt - cb_dt).days
            abs_days = abs(days_diff)
            bk_utr = _norm_ref(bk.get("utr_no")) or _norm_ref(extract_utr_from_text(bk["narration"]))
            bk_chq = _norm_ref(bk.get("cheque_no")) or _norm_ref(extract_cheque_from_text(bk["narration"]))
            bk_amt = float(bk["amount"])
            sim = _narration_similarity(cb_text, bk["narration"])

            utr_exact = bool(cb_utr and bk_utr and cb_utr == bk_utr)
            utr_partial = bool(cb_utr and bk_utr and not utr_exact and (cb_utr[-8:] == bk_utr[-8:] or cb_utr in bk_utr or bk_utr in cb_utr))
            chq_exact = bool(cb_chq and bk_chq and cb_chq.lstrip("0") == bk_chq.lstrip("0"))

            net_diff = round(cb_net - bk_amt, 2)
            gross_diff = round(cb_gross - bk_amt, 2)
            exact_net = abs(net_diff) <= 0.01
            exact_gross = abs(gross_diff) <= 0.01 and cb_ded > 0.01

            tier = None
            score = 0.0
            reason = ""
            amt_diff = net_diff

            if utr_exact and exact_net:
                tier = "EXACT"
                score = 0.99 if abs_days <= 3 else 0.96
                reason = f"Exact UTR match ({cb_utr}) & Exact Net Amount ₹{cb_net:,.2f} (Date diff: {days_diff:+d}d)"
            elif chq_exact and exact_net and 0 <= days_diff <= 10:
                tier = "EXACT"
                score = 0.96
                reason = f"Exact Cheque No ({cb_chq}) & Exact Net Amount ₹{cb_net:,.2f} cleared in {days_diff}d"
            elif utr_exact and exact_gross:
                tier = "TOLERANCE"
                score = 0.91
                amt_diff = round(cb_net - bk_amt, 2)
                reason = (
                    f"Exact UTR ({cb_utr}), but Bank settled GROSS ₹{cb_gross:,.2f} vs Cashbook Net ₹{cb_net:,.2f} "
                    f"(Deductions ₹{cb_ded:,.2f})"
                )
            elif utr_exact and not exact_net:
                tier = "TOLERANCE"
                score = 0.88
                reason = f"Exact UTR ({cb_utr}) with amount variance of ₹{abs(net_diff):,.2f} (CB Net ₹{cb_net:,.2f} vs Bank ₹{bk_amt:,.2f})"
            elif chq_exact and exact_net and 10 < days_diff <= 90:
                tier = "TOLERANCE"
                score = 0.90
                reason = f"Cheque No ({cb_chq}) & Exact Amount ₹{cb_net:,.2f} cleared after {days_diff} days"
            elif exact_gross and abs_days <= 5 and (sim >= 0.30 or utr_partial):
                tier = "TOLERANCE"
                score = 0.84
                amt_diff = round(cb_net - bk_amt, 2)
                reason = (
                    f"Gross-vs-Net / TDS candidate: Bank ₹{bk_amt:,.2f} matches Cashbook Gross ₹{cb_gross:,.2f} "
                    f"(Cashbook Net ₹{cb_net:,.2f}, Recoveries ₹{cb_ded:,.2f}; Narration sim {sim:.0%})"
                )
            elif exact_net and abs_days <= 5 and (sim >= 0.42 or utr_partial):
                tier = "TOLERANCE"
                score = round(0.80 + 0.12 * sim, 3)
                reason = (
                    f"Exact Net Amount ₹{cb_net:,.2f} within {abs_days}d window + "
                    f"{'Partial Ref & ' if utr_partial else ''}Narration/Party similarity ({sim:.0%})"
                )
            elif exact_net and abs_days <= 15 and sim >= 0.25:
                tier = "POTENTIAL"
                score = round(0.65 + 0.15 * sim, 3)
                reason = f"Exact Amount ₹{cb_net:,.2f} across wider {abs_days}d window (Narration sim {sim:.0%})"
            elif abs_days <= 7 and sim >= 0.48 and abs(net_diff) <= max(500.0, 0.03 * max(cb_net, 1.0)):
                tier = "POTENTIAL"
                score = round(0.60 + 0.20 * sim, 3)
                reason = f"Similar narration ({sim:.0%}) within {abs_days}d, minor amount diff ₹{abs(net_diff):,.2f}"

            if tier:
                candidates.append(
                    {
                        "kind": "1TO1",
                        "cb_ids": [cb["id"]],
                        "bk_ids": [bk["id"]],
                        "tier": tier,
                        "score": score,
                        "reason": reason,
                        "amount_diff": amt_diff,
                    }
                )

    # 2. One-to-Many / Gross + TDS Challan Split Detection
    # Case 2A: 1 Cashbook voucher (with deductions > 0) = 1 Bank Net debit + 1 Bank Deduction/TDS debit within ±10 days
    for cb in unmatched_cb:
        if float(cb["deductions_amount"]) <= 0.01:
            continue
        cb_dt = date.fromisoformat(cb["txn_date"])
        cb_net = float(cb["net_amount"])
        cb_ded = float(cb["deductions_amount"])
        cb_gross = float(cb["gross_amount"])

        same_dir_bk = [
            b
            for b in unmatched_bk
            if _is_direction_compatible(cb["txn_type"], b["txn_direction"])
            and abs((date.fromisoformat(b["txn_date"]) - cb_dt).days) <= 10
        ]
        net_bks = [b for b in same_dir_bk if abs(float(b["amount"]) - cb_net) <= 0.01]
        ded_bks = [b for b in same_dir_bk if abs(float(b["amount"]) - cb_ded) <= 0.01]
        for b1 in net_bks:
            for b2 in ded_bks:
                if b1["id"] == b2["id"]:
                    continue
                candidates.append(
                    {
                        "kind": "1TOMANY",
                        "cb_ids": [cb["id"]],
                        "bk_ids": [b1["id"], b2["id"]],
                        "tier": "POTENTIAL",
                        "score": 0.78,
                        "reason": (
                            f"One-to-Many Gross-vs-Net split: Cashbook Gross ₹{cb_gross:,.2f} = "
                            f"Bank Net ₹{b1['amount']:,.2f} + Deduction/TDS ₹{b2['amount']:,.2f}"
                        ),
                        "amount_diff": 0.0,
                    }
                )

    # Case 2B: 1 Cashbook entry = sum of 2 unmatched Bank lines (same direction, within ±4 days)
    for cb in unmatched_cb:
        cb_dt = date.fromisoformat(cb["txn_date"])
        cb_net = float(cb["net_amount"])
        nearby_bk = [
            b
            for b in unmatched_bk
            if _is_direction_compatible(cb["txn_type"], b["txn_direction"])
            and abs((date.fromisoformat(b["txn_date"]) - cb_dt).days) <= 4
            and float(b["amount"]) < cb_net
        ]
        n = len(nearby_bk)
        for i in range(n):
            for j in range(i + 1, n):
                b1, b2 = nearby_bk[i], nearby_bk[j]
                if abs((float(b1["amount"]) + float(b2["amount"])) - cb_net) <= 0.01:
                    sim1 = _narration_similarity(cb["narration"], b1["narration"])
                    sim2 = _narration_similarity(cb["narration"], b2["narration"])
                    if max(sim1, sim2) >= 0.25:
                        candidates.append(
                            {
                                "kind": "1TOMANY",
                                "cb_ids": [cb["id"]],
                                "bk_ids": [b1["id"], b2["id"]],
                                "tier": "POTENTIAL",
                                "score": 0.74,
                                "reason": (
                                    f"One-to-Many split: Cashbook Net ₹{cb_net:,.2f} matches 2 bank lines "
                                    f"(₹{b1['amount']:,.2f} + ₹{b2['amount']:,.2f})"
                                ),
                                "amount_diff": 0.0,
                            }
                        )

    # Case 2C: 2 Cashbook entries = 1 Bank batch line (within ±4 days)
    for bk in unmatched_bk:
        bk_dt = date.fromisoformat(bk["txn_date"])
        bk_amt = float(bk["amount"])
        nearby_cb = [
            c
            for c in unmatched_cb
            if _is_direction_compatible(c["txn_type"], bk["txn_direction"])
            and abs((date.fromisoformat(c["txn_date"]) - bk_dt).days) <= 4
            and float(c["net_amount"]) < bk_amt
        ]
        m = len(nearby_cb)
        for i in range(m):
            for j in range(i + 1, m):
                c1, c2 = nearby_cb[i], nearby_cb[j]
                if abs((float(c1["net_amount"]) + float(c2["net_amount"])) - bk_amt) <= 0.01:
                    sim1 = _narration_similarity(c1["narration"], bk["narration"])
                    sim2 = _narration_similarity(c2["narration"], bk["narration"])
                    if max(sim1, sim2) >= 0.25:
                        candidates.append(
                            {
                                "kind": "MANYTO1",
                                "cb_ids": [c1["id"], c2["id"]],
                                "bk_ids": [bk["id"]],
                                "tier": "POTENTIAL",
                                "score": 0.73,
                                "reason": (
                                    f"Many-to-One consolidated bank entry: Bank ₹{bk_amt:,.2f} = "
                                    f"{c1['voucher_no']} (₹{c1['net_amount']:,.2f}) + {c2['voucher_no']} (₹{c2['net_amount']:,.2f})"
                                ),
                                "amount_diff": 0.0,
                            }
                        )

    tier_rank = {"EXACT": 3, "TOLERANCE": 2, "POTENTIAL": 1}
    candidates.sort(key=lambda x: (tier_rank[x["tier"]], x["score"]), reverse=True)

    used_cb = set()
    used_bk = set()
    selected_rows: List[Dict[str, Any]] = []
    group_counter = 1

    for cand in candidates:
        cb_set = set(cand["cb_ids"])
        bk_set = set(cand["bk_ids"])
        if (cb_set & used_cb) or (bk_set & used_bk):
            continue
        used_cb.update(cb_set)
        used_bk.update(bk_set)
        group_id = f"SUG-{cand['tier'][:3]}-{uuid.uuid4().hex[:8]}"
        group_counter += 1
        for cb_id in cand["cb_ids"]:
            for bk_id in cand["bk_ids"]:
                selected_rows.append(
                    {
                        "cashbook_entry_id": cb_id,
                        "bank_line_id": bk_id,
                        "match_group_id": group_id,
                        "match_tier": cand["tier"],
                        "confidence_score": cand["score"],
                        "match_reason": cand["reason"],
                        "amount_diff": cand["amount_diff"],
                        "remarks": cand["kind"],
                    }
                )

    db.save_match_suggestions(db_path, fy_label, selected_rows)
    return db.list_matches(db_path, fy_label=fy_label, statuses=["SUGGESTED"])


def build_exception_queue(
    db_path: Path | str,
    fy_label: str = "2026-27",
    as_of_date: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Identify unmatched items, stale cheques (>90d), unrecorded bank items, variances & duplicates."""
    as_of_date = as_of_date or date.today().isoformat()
    ref_dt = date.fromisoformat(as_of_date)
    all_cb = [
        c
        for c in db.list_cashbook_entries(db_path, fy_label=fy_label, statuses=["APPROVED"], mode_column="BANK")
        if c["txn_date"] <= as_of_date
    ]
    all_bk = [b for b in db.list_bank_lines(db_path, fy_label=fy_label) if b["txn_date"] <= as_of_date]
    matches = db.list_matches(db_path, fy_label=fy_label, statuses=["CONFIRMED", "SUGGESTED"])
    resolutions = db.list_exception_resolutions(db_path, fy_label=fy_label)

    confirmed_cb_ids = {m["cashbook_entry_id"] for m in matches if m["status"] == "CONFIRMED" and m["cashbook_entry_id"]}
    confirmed_bk_ids = {m["bank_line_id"] for m in matches if m["status"] == "CONFIRMED" and m["bank_line_id"]}

    exceptions: List[Dict[str, Any]] = []

    def add_exc(
        item_key: str,
        exc_type: str,
        severity: str,
        source: str,
        txn_date: str,
        ref_no: str,
        particulars: str,
        amount: float,
        details: str,
        raw_id: int,
        direction: str = "",
    ) -> None:
        res = resolutions.get((item_key, exc_type))
        exceptions.append(
            {
                "item_key": item_key,
                "exception_type": exc_type,
                "severity": severity,
                "source": source,
                "txn_date": txn_date,
                "ref_no": ref_no,
                "particulars": particulars,
                "amount": round(float(amount), 2),
                "direction": direction,
                "details": details,
                "raw_id": raw_id,
                "resolution_status": res["action_taken"] if res else "OPEN",
                "resolution_notes": res["notes"] if res else "",
                "resolved_by": res["resolved_by"] if res else "",
            }
        )

    # 1. Unmatched Cashbook Bank Entries & Stale Cheques (>90 days)
    for cb in all_cb:
        if cb["id"] in confirmed_cb_ids:
            continue
        age_days = max(0, (ref_dt - date.fromisoformat(cb["txn_date"])).days)
        is_cheque = cb["payment_submode"] == "CHEQUE" or bool(cb["cheque_no"])
        if cb["txn_type"] == "PAYMENT" and is_cheque and age_days > 90:
            add_exc(
                f"CB:{cb['id']}",
                "STALE_CHEQUE",
                "HIGH",
                "Cashbook",
                cb["txn_date"],
                cb["cheque_no"] or cb["voucher_no"],
                f"{cb['voucher_no']} | {cb['party_name'] or cb['narration']}",
                cb["net_amount"],
                f"Cheque #{cb['cheque_no']} issued {age_days} days ago (> 90 days / 3 months) and still unpresented.",
                cb["id"],
                "PAYMENT",
            )
        elif cb["txn_type"] == "PAYMENT" and is_cheque:
            add_exc(
                f"CB:{cb['id']}",
                "UNPRESENTED_CHEQUE",
                "MEDIUM",
                "Cashbook",
                cb["txn_date"],
                cb["cheque_no"] or cb["voucher_no"],
                f"{cb['voucher_no']} | {cb['party_name'] or cb['narration']}",
                cb["net_amount"],
                f"Cheque #{cb['cheque_no']} issued ({age_days} days old), awaiting presentation at bank.",
                cb["id"],
                "PAYMENT",
            )
        elif cb["txn_type"] == "RECEIPT":
            add_exc(
                f"CB:{cb['id']}",
                "UNMATCHED_CASHBOOK_RECEIPT",
                "MEDIUM",
                "Cashbook",
                cb["txn_date"],
                cb["utr_no"] or cb["voucher_no"],
                f"{cb['voucher_no']} | {cb['narration']}",
                cb["net_amount"],
                f"Cashbook bank receipt ({age_days}d old) not yet matched in Bank Statement.",
                cb["id"],
                "RECEIPT",
            )
        else:
            add_exc(
                f"CB:{cb['id']}",
                "UNMATCHED_CASHBOOK_PAYMENT",
                "MEDIUM",
                "Cashbook",
                cb["txn_date"],
                cb["utr_no"] or cb["voucher_no"],
                f"{cb['voucher_no']} | {cb['party_name'] or cb['narration']}",
                cb["net_amount"],
                f"Cashbook {cb['payment_submode']} payment ({age_days}d old) not yet matched in Bank Statement.",
                cb["id"],
                "PAYMENT",
            )

    # 2. Unmatched Bank Lines (Unrecorded Charges / Interest / Other)
    for bk in all_bk:
        if bk["id"] in confirmed_bk_ids:
            continue
        upper_n = bk["narration"].upper()
        if bk["txn_direction"] == "DEBIT" and any(k in upper_n for k in BANK_CHARGE_KEYWORDS):
            add_exc(
                f"BK:{bk['id']}",
                "UNRECORDED_BANK_CHARGE",
                "HIGH",
                "Bank Statement",
                bk["txn_date"],
                bk["utr_no"] or f"BK-{bk['id']}",
                bk["narration"],
                bk["amount"],
                "Bank debit charge/fee not recorded in Cashbook. Create Draft Payment voucher for Maker-Checker approval.",
                bk["id"],
                "DEBIT",
            )
        elif bk["txn_direction"] == "CREDIT" and any(k in upper_n for k in BANK_INTEREST_KEYWORDS):
            add_exc(
                f"BK:{bk['id']}",
                "UNRECORDED_BANK_INTEREST",
                "HIGH",
                "Bank Statement",
                bk["txn_date"],
                bk["utr_no"] or f"BK-{bk['id']}",
                bk["narration"],
                bk["amount"],
                "Bank interest credit not recorded in Cashbook. Create Draft Receipt voucher for Maker-Checker approval.",
                bk["id"],
                "CREDIT",
            )
        else:
            add_exc(
                f"BK:{bk['id']}",
                "UNMATCHED_BANK_LINE",
                "HIGH",
                "Bank Statement",
                bk["txn_date"],
                bk["utr_no"] or bk["cheque_no"] or f"BK-{bk['id']}",
                bk["narration"],
                bk["amount"],
                f"Unmatched Bank {bk['txn_direction']} not linked to any approved Cashbook entry.",
                bk["id"],
                bk["txn_direction"],
            )

    # 3. Amount / Gross-vs-Net Variances on Matches
    seen_groups = set()
    for m in matches:
        if abs(float(m["amount_diff"])) > 0.01 and m["match_group_id"] not in seen_groups:
            seen_groups.add(m["match_group_id"])
            add_exc(
                f"MATCH:{m['match_group_id']}",
                "AMOUNT_GROSS_NET_DIFF",
                "HIGH" if m["status"] == "CONFIRMED" else "MEDIUM",
                "Reconciliation",
                m["cb_date"] or m["bk_date"],
                m["cb_voucher_no"] or m["match_group_id"],
                f"{m['cb_voucher_no']} vs Bank {m['bk_narration']}",
                abs(float(m["amount_diff"])),
                f"[{m['status']}] {m['match_reason']} (Net diff: ₹{float(m['amount_diff']):+,.2f})",
                m["id"],
                "VARIANCE",
            )

    # 4. Potential Duplicates (Cashbook and Bank Statement)
    all_cb_non_rej = [
        c
        for c in db.list_cashbook_entries(db_path, fy_label=fy_label, statuses=["APPROVED", "PENDING", "DRAFT"])
        if c["txn_date"] <= as_of_date and c["entry_kind"] != "CORRECTION"
    ]
    for i in range(len(all_cb_non_rej)):
        for j in range(i + 1, len(all_cb_non_rej)):
            a, b = all_cb_non_rej[i], all_cb_non_rej[j]
            if a["txn_type"] != b["txn_type"] or a["mode_column"] != b["mode_column"]:
                continue
            if abs(float(a["net_amount"]) - float(b["net_amount"])) > 0.01:
                continue
            ddiff = abs((date.fromisoformat(b["txn_date"]) - date.fromisoformat(a["txn_date"])).days)
            if ddiff <= 3:
                sim = _narration_similarity(a["narration"], b["narration"])
                if sim >= 0.45 or (a["party_name"] and a["party_name"] == b["party_name"]):
                    add_exc(
                        f"DUP:CB:{a['id']}:{b['id']}",
                        "POTENTIAL_DUPLICATE",
                        "MEDIUM",
                        "Cashbook",
                        b["txn_date"],
                        f"{a['voucher_no']} / {b['voucher_no']}",
                        f"{a['voucher_no']} ({a['txn_date']}) & {b['voucher_no']} ({b['txn_date']}): {b['narration']}",
                        b["net_amount"],
                        f"Two {b['txn_type']} entries of identical Net ₹{b['net_amount']:,.2f} within {ddiff}d (Narration sim {sim:.0%}). Verify not duplicate.",
                        b["id"],
                        b["txn_type"],
                    )

    for i in range(len(all_bk)):
        for j in range(i + 1, len(all_bk)):
            a, b = all_bk[i], all_bk[j]
            if a["txn_direction"] != b["txn_direction"]:
                continue
            if abs(float(a["amount"]) - float(b["amount"])) > 0.01:
                continue
            ddiff = abs((date.fromisoformat(b["txn_date"]) - date.fromisoformat(a["txn_date"])).days)
            if ddiff <= 2 and _narration_similarity(a["narration"], b["narration"]) >= 0.65:
                add_exc(
                    f"DUP:BK:{a['id']}:{b['id']}",
                    "POTENTIAL_DUPLICATE",
                    "MEDIUM",
                    "Bank Statement",
                    b["txn_date"],
                    b["utr_no"] or f"BK-{a['id']}/{b['id']}",
                    f"Bank lines #{a['id']} ({a['txn_date']}) & #{b['id']} ({b['txn_date']}): {b['narration']}",
                    b["amount"],
                    f"Duplicate-looking bank {b['txn_direction']} of ₹{b['amount']:,.2f} within {ddiff}d.",
                    b["id"],
                    b["txn_direction"],
                )

    sev_rank = {"HIGH": 3, "MEDIUM": 2, "LOW": 1}
    exceptions.sort(key=lambda x: (0 if x["resolution_status"] == "OPEN" else 1, -sev_rank.get(x["severity"], 0), x["txn_date"]))
    return exceptions
