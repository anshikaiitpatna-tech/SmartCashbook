"""BRS Generation, Daily Closing Balances, Exceptions Report, and Exports.

District Administration, Khagaria — Bilingual (English + Hindi) reporting
for Cashbook, Bank Reconciliation Statement (BRS), Exceptions, Allotments, and Advances.
"""

from __future__ import annotations

import html
import io
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
import pandas as pd
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

import db
import matching


def format_inr(amount: float) -> str:
    """Format float in Indian currency style (e.g. ₹12,34,567.89)."""
    neg = amount < 0
    val = abs(float(amount))
    whole, dec = f"{val:.2f}".split(".")
    if len(whole) > 3:
        last3 = whole[-3:]
        rest = whole[:-3]
        groups = []
        while len(rest) > 2:
            groups.append(rest[-2:])
            rest = rest[:-2]
        if rest:
            groups.append(rest)
        formatted_whole = ",".join(reversed(groups)) + "," + last3
    else:
        formatted_whole = whole
    sign = "-" if neg else ""
    return f"{sign}₹{formatted_whole}.{dec}"


def get_daily_closing_balances(
    db_path: Path | str,
    fy_label: str = "2026-27",
    include_pending: bool = False,
) -> pd.DataFrame:
    """Compute day-by-day Cash and Bank receipts, payments, and closing balances."""
    entries, summary = db.get_cashbook_with_balances(db_path, fy_label=fy_label, include_pending=include_pending)
    if not entries:
        return pd.DataFrame(
            [
                {
                    "Date / दिनांक": "Opening",
                    "Cash Receipts": 0.0,
                    "Cash Payments": 0.0,
                    "Cash Closing Balance": summary["opening_cash"],
                    "Bank Receipts": 0.0,
                    "Bank Payments": 0.0,
                    "Bank Closing Balance": summary["opening_bank"],
                    "Total Closing Balance": round(summary["opening_cash"] + summary["opening_bank"], 2),
                }
            ]
        )

    df = pd.DataFrame(entries)
    grouped = (
        df.groupby("txn_date", sort=True)
        .agg(
            cash_receipt=("cash_receipt", "sum"),
            cash_payment=("cash_payment", "sum"),
            cash_closing=("running_cash_balance", "last"),
            bank_receipt=("bank_receipt", "sum"),
            bank_payment=("bank_payment", "sum"),
            bank_closing=("running_bank_balance", "last"),
            total_closing=("total_running_balance", "last"),
            voucher_count=("id", "count"),
        )
        .reset_index()
    )
    grouped.rename(
        columns={
            "txn_date": "Date / दिनांक",
            "cash_receipt": "Cash Receipts (₹)",
            "cash_payment": "Cash Payments (₹)",
            "cash_closing": "Cash Closing Balance (₹)",
            "bank_receipt": "Bank Receipts (₹)",
            "bank_payment": "Bank Payments (₹)",
            "bank_closing": "Bank Closing Balance (₹)",
            "total_closing": "Total Closing (₹)",
            "voucher_count": "Vouchers",
        },
        inplace=True,
    )
    return grouped


def generate_brs(
    db_path: Path | str,
    fy_label: str = "2026-27",
    as_of_date: Optional[str] = None,
    bank_closing_override: Optional[float] = None,
) -> Dict[str, Any]:
    """Generate complete Bank Reconciliation Statement (BRS) as of `as_of_date`."""
    as_of_date = as_of_date or date.today().isoformat()
    cfg = db.get_fy_config(db_path, fy_label) or {
        "opening_cash": 0.0,
        "opening_bank": 0.0,
        "bank_name": "SBI Khagaria",
        "bank_account_no": "",
        "ifsc_code": "",
    }
    _, cb_summary = db.get_cashbook_with_balances(db_path, fy_label=fy_label, include_pending=False, upto_date=as_of_date)
    cashbook_bank_balance = cb_summary["closing_bank"]

    all_cb = [
        c
        for c in db.list_cashbook_entries(db_path, fy_label=fy_label, statuses=["APPROVED"], mode_column="BANK")
        if c["txn_date"] <= as_of_date
    ]
    all_bk = [b for b in db.list_bank_lines(db_path, fy_label=fy_label) if b["txn_date"] <= as_of_date]
    matches = db.list_matches(db_path, fy_label=fy_label, statuses=["CONFIRMED"])

    cb_by_id = {c["id"]: c for c in all_cb}
    bk_by_id = {b["id"]: b for b in all_bk}
    # a match counts only if every item in its group is dated on or before as_of_date
    late_groups = {
        m["match_group_id"]
        for m in matches
        if m["cashbook_entry_id"] not in cb_by_id or m["bank_line_id"] not in bk_by_id
    }
    matches = [m for m in matches if m["match_group_id"] not in late_groups]
    confirmed_cb_ids = {m["cashbook_entry_id"] for m in matches}
    confirmed_bk_ids = {m["bank_line_id"] for m in matches}

    # Compute Bank Statement Closing Balance
    bk_credits = sum(float(b["amount"]) for b in all_bk if b["txn_direction"] == "CREDIT")
    bk_debits = sum(float(b["amount"]) for b in all_bk if b["txn_direction"] == "DEBIT")
    computed_bank_balance = round(float(cfg["opening_bank"]) + bk_credits - bk_debits, 2)

    latest_stmt_bal = None
    for b in reversed(all_bk):
        if b.get("balance_amount") is not None:
            latest_stmt_bal = round(float(b["balance_amount"]), 2)
            break

    if bank_closing_override is not None:
        actual_bank_balance = round(float(bank_closing_override), 2)
        bank_balance_source = "Manual Bank Closing Override"
    elif latest_stmt_bal is not None:
        actual_bank_balance = latest_stmt_bal
        bank_balance_source = "Latest Bank Statement Running Balance"
    else:
        actual_bank_balance = computed_bank_balance
        bank_balance_source = "Computed from Opening Bank + Statement Credits - Debits"

    ref_dt = date.fromisoformat(as_of_date)

    unpresented_cheques: List[Dict[str, Any]] = []
    stale_cheques: List[Dict[str, Any]] = []
    unmatched_cb_payments: List[Dict[str, Any]] = []
    uncredited_cb_receipts: List[Dict[str, Any]] = []

    for cb in all_cb:
        if cb["id"] in confirmed_cb_ids:
            continue
        age_days = max(0, (ref_dt - date.fromisoformat(cb["txn_date"])).days)
        is_cheque = cb["payment_submode"] == "CHEQUE" or bool(cb["cheque_no"])
        item = {
            "id": cb["id"],
            "date": cb["txn_date"],
            "ref": cb["cheque_no"] or cb["utr_no"] or cb["voucher_no"],
            "voucher_no": cb["voucher_no"],
            "party": cb.get("party_name") or "",
            "narration": cb["narration"],
            "amount": round(float(cb["net_amount"]), 2),
            "age_days": age_days,
        }
        if cb["txn_type"] == "PAYMENT":
            if is_cheque and age_days > 90:
                stale_cheques.append(item)
            elif is_cheque:
                unpresented_cheques.append(item)
            else:
                unmatched_cb_payments.append(item)
        else:
            uncredited_cb_receipts.append(item)

    unrecorded_bank_interest: List[Dict[str, Any]] = []
    other_unmatched_bank_credits: List[Dict[str, Any]] = []
    unrecorded_bank_charges: List[Dict[str, Any]] = []
    other_unmatched_bank_debits: List[Dict[str, Any]] = []

    for bk in all_bk:
        if bk["id"] in confirmed_bk_ids:
            continue
        upper_n = bk["narration"].upper()
        item = {
            "id": bk["id"],
            "date": bk["txn_date"],
            "ref": bk["utr_no"] or bk["cheque_no"] or f"BK-{bk['id']}",
            "narration": bk["narration"],
            "amount": round(float(bk["amount"]), 2),
        }
        if bk["txn_direction"] == "CREDIT":
            if any(k in upper_n for k in matching.BANK_INTEREST_KEYWORDS):
                unrecorded_bank_interest.append(item)
            else:
                other_unmatched_bank_credits.append(item)
        else:
            if any(k in upper_n for k in matching.BANK_CHARGE_KEYWORDS):
                unrecorded_bank_charges.append(item)
            else:
                other_unmatched_bank_debits.append(item)

    # Confirmed match group variances (bk_signed - cb_signed)
    groups: Dict[str, Dict[str, Any]] = {}
    for m in matches:
        gid = m["match_group_id"]
        if gid not in groups:
            groups[gid] = {"cb_ids": set(), "bk_ids": set(), "reason": m["match_reason"]}
        if m["cashbook_entry_id"] in cb_by_id:
            groups[gid]["cb_ids"].add(m["cashbook_entry_id"])
        if m["bank_line_id"] in bk_by_id:
            groups[gid]["bk_ids"].add(m["bank_line_id"])

    confirmed_variances: List[Dict[str, Any]] = []
    total_confirmed_variance = 0.0
    for gid, g in groups.items():
        if not g["cb_ids"] or not g["bk_ids"]:
            continue
        cb_signed = sum(
            float(cb_by_id[cid]["net_amount"]) * (1 if cb_by_id[cid]["txn_type"] == "RECEIPT" else -1)
            for cid in g["cb_ids"]
        )
        bk_signed = sum(
            float(bk_by_id[bid]["amount"]) * (1 if bk_by_id[bid]["txn_direction"] == "CREDIT" else -1)
            for bid in g["bk_ids"]
        )
        var = round(bk_signed - cb_signed, 2)
        if abs(var) > 0.01:
            total_confirmed_variance = round(total_confirmed_variance + var, 2)
            confirmed_variances.append(
                {
                    "group_id": gid,
                    "reason": g["reason"],
                    "cb_signed": round(cb_signed, 2),
                    "bk_signed": round(bk_signed, 2),
                    "variance": var,
                }
            )

    sum_unpresented_chq = round(sum(x["amount"] for x in unpresented_cheques), 2)
    sum_stale_chq = round(sum(x["amount"] for x in stale_cheques), 2)
    sum_unmatched_cb_pay = round(sum(x["amount"] for x in unmatched_cb_payments), 2)
    sum_uncredited_rec = round(sum(x["amount"] for x in uncredited_cb_receipts), 2)

    sum_bank_interest = round(sum(x["amount"] for x in unrecorded_bank_interest), 2)
    sum_other_bk_cr = round(sum(x["amount"] for x in other_unmatched_bank_credits), 2)
    sum_bank_charges = round(sum(x["amount"] for x in unrecorded_bank_charges), 2)
    sum_other_bk_dr = round(sum(x["amount"] for x in other_unmatched_bank_debits), 2)

    total_add = round(
        sum_unpresented_chq
        + sum_stale_chq
        + sum_unmatched_cb_pay
        + sum_bank_interest
        + sum_other_bk_cr,
        2,
    )
    total_less = round(
        sum_uncredited_rec + sum_bank_charges + sum_other_bk_dr,
        2,
    )
    reconciled_bank_balance = round(cashbook_bank_balance + total_add - total_less + total_confirmed_variance, 2)
    unresolved_difference = round(actual_bank_balance - reconciled_bank_balance, 2)

    summary_lines = [
        {
            "Particulars (English / हिन्दी)": "Balance as per Cashbook — Bank Column / रोकड़ बही (बैंक स्तंभ) के अनुसार शेष",
            "Sign": "Base",
            "Amount (₹)": cashbook_bank_balance,
        },
        {
            "Particulars (English / हिन्दी)": "Add: Cheques issued but not yet presented (<= 90 days) / जारी किए गए परंतु अप्रस्तुत चेक",
            "Sign": "(+) Add",
            "Amount (₹)": sum_unpresented_chq,
        },
        {
            "Particulars (English / हिन्दी)": "Add: Stale Cheques (> 90 days unpresented) / अवधि-पार (Stale) चेक (> 90 दिन)",
            "Sign": "(+) Add",
            "Amount (₹)": sum_stale_chq,
        },
        {
            "Particulars (English / हिन्दी)": "Add: Other Cashbook Payments (NEFT/RTGS) not debited in Bank / बैंक में नामे न हुए भुगतान",
            "Sign": "(+) Add",
            "Amount (₹)": sum_unmatched_cb_pay,
        },
        {
            "Particulars (English / हिन्दी)": "Add: Bank Interest credited by Bank, unrecorded in Cashbook / बैंक द्वारा जमा ब्याज",
            "Sign": "(+) Add",
            "Amount (₹)": sum_bank_interest,
        },
        {
            "Particulars (English / हिन्दी)": "Add: Other Direct Bank Credits unrecorded in Cashbook / बैंक में सीधे जमा राशियाँ",
            "Sign": "(+) Add",
            "Amount (₹)": sum_other_bk_cr,
        },
        {
            "Particulars (English / हिन्दी)": "Less: Receipts / Cheques deposited in Cashbook, not yet credited by Bank / बैंक में जमा न हुई प्राप्तियां",
            "Sign": "(-) Less",
            "Amount (₹)": -sum_uncredited_rec,
        },
        {
            "Particulars (English / हिन्दी)": "Less: Bank Charges / Fees debited by Bank, unrecorded in Cashbook / बैंक शुल्क एवं कटौतियाँ",
            "Sign": "(-) Less",
            "Amount (₹)": -sum_bank_charges,
        },
        {
            "Particulars (English / हिन्दी)": "Less: Other Direct Bank Debits unrecorded in Cashbook / बैंक द्वारा अन्य सीधे नामे",
            "Sign": "(-) Less",
            "Amount (₹)": -sum_other_bk_dr,
        },
        {
            "Particulars (English / हिन्दी)": "Net Confirmed Match Amount Variances (Gross-vs-Net / Rounding) / मिलान अंतर",
            "Sign": "(+/-)",
            "Amount (₹)": total_confirmed_variance,
        },
        {
            "Particulars (English / हिन्दी)": "Computed Reconciled Bank Balance / परिकलित बैंक समाधान शेष",
            "Sign": "(=)",
            "Amount (₹)": reconciled_bank_balance,
        },
        {
            "Particulars (English / हिन्दी)": "Actual Balance as per Bank Statement / बैंक विवरण के अनुसार वास्तविक शेष",
            "Sign": "Stmt",
            "Amount (₹)": actual_bank_balance,
        },
        {
            "Particulars (English / हिन्दी)": "Unresolved Difference (Bank Stmt - Reconciled) / अनसुलझा अंतर",
            "Sign": "Diff",
            "Amount (₹)": unresolved_difference,
        },
    ]

    return {
        "fy_label": fy_label,
        "as_of_date": as_of_date,
        "bank_name": cfg["bank_name"],
        "bank_account_no": cfg["bank_account_no"],
        "ifsc_code": cfg["ifsc_code"],
        "bank_balance_source": bank_balance_source,
        "cashbook_bank_balance": cashbook_bank_balance,
        "reconciled_bank_balance": reconciled_bank_balance,
        "actual_bank_balance": actual_bank_balance,
        "computed_bank_balance": computed_bank_balance,
        "unresolved_difference": unresolved_difference,
        "summary_lines": summary_lines,
        "details": {
            "unpresented_cheques": unpresented_cheques,
            "stale_cheques": stale_cheques,
            "unmatched_cb_payments": unmatched_cb_payments,
            "uncredited_cb_receipts": uncredited_cb_receipts,
            "unrecorded_bank_interest": unrecorded_bank_interest,
            "other_unmatched_bank_credits": other_unmatched_bank_credits,
            "unrecorded_bank_charges": unrecorded_bank_charges,
            "other_unmatched_bank_debits": other_unmatched_bank_debits,
            "confirmed_variances": confirmed_variances,
        },
        "counts": {
            "total_cb_bank": len(all_cb),
            "matched_cb_bank": len(confirmed_cb_ids),
            "total_bk_lines": len(all_bk),
            "matched_bk_lines": len(confirmed_bk_ids),
            "stale_cheques_count": len(stale_cheques),
        },
    }


def dataframe_to_csv_bytes(df: pd.DataFrame) -> bytes:
    """Export a DataFrame as UTF-8-SIG CSV bytes (Excel-friendly for Hindi text)."""
    return df.to_csv(index=False).encode("utf-8-sig")


def build_excel_workbook_bytes(sheets: Dict[str, pd.DataFrame], title_banner: str) -> bytes:
    """Create a styled multi-sheet Excel (.xlsx) workbook in memory."""
    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    header_fill = PatternFill(start_color="1B365D", end_color="1B365D", fill_type="solid")
    banner_fill = PatternFill(start_color="E8EEF5", end_color="E8EEF5", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True, size=10)
    banner_font = Font(color="1B365D", bold=True, size=12)

    for sheet_name, df in sheets.items():
        ws = wb.create_sheet(title=sheet_name[:31])
        ws.cell(row=1, column=1, value=f"District Administration, Khagaria (जिला प्रशासन, खगड़िया) — {title_banner}")
        ws.cell(row=1, column=1).font = banner_font
        ws.cell(row=1, column=1).fill = banner_fill

        cols = list(df.columns) if not df.empty else ["Info"]
        for c_idx, col_name in enumerate(cols, start=1):
            cell = ws.cell(row=3, column=c_idx, value=str(col_name))
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

        if df.empty:
            ws.cell(row=4, column=1, value="No records available.")
        else:
            for r_idx, row in enumerate(df.itertuples(index=False), start=4):
                for c_idx, val in enumerate(row, start=1):
                    cell = ws.cell(row=r_idx, column=c_idx, value=val)
                    if isinstance(val, (int, float)):
                        cell.number_format = "#,##0.00"

        for col in ws.columns:
            max_len = 12
            col_letter = col[0].column_letter
            for cell in col[2:]:
                v = str(cell.value or "")
                max_len = max(max_len, min(len(v) + 3, 45))
            ws.column_dimensions[col_letter].width = max_len

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_brs_pdf_bytes(brs: Dict[str, Any], exceptions: List[Dict[str, Any]]) -> bytes:
    """Generate a clean printable PDF containing BRS summary and top Exceptions."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), topMargin=24, bottomMargin=24, leftMargin=28, rightMargin=28)
    styles = getSampleStyleSheet()
    story = []

    story.append(
        Paragraph(
            f"<b>District Administration, Khagaria — Bank Reconciliation Statement (BRS)</b>",
            styles["Title"],
        )
    )
    story.append(
        Paragraph(
            f"FY: {html.escape(brs['fy_label'])} | As of Date: {html.escape(brs['as_of_date'])} | "
            f"Bank: {html.escape(brs['bank_name'])} (A/c: {html.escape(brs['bank_account_no'])})",
            styles["Normal"],
        )
    )
    story.append(Spacer(1, 12))

    table_data = [["Particulars", "Sign", "Amount (INR)"]]
    for row in brs["summary_lines"]:
        # Strip non-ASCII Devanagari in ReportLab Helvetica fallback so PDF renders cleanly without missing glyphs
        eng_only = row["Particulars (English / हिन्दी)"].split("/")[0].strip()
        table_data.append([eng_only, row["Sign"], format_inr(row["Amount (₹)"]).replace("₹", "Rs. ")])

    t = Table(table_data, colWidths=[460, 70, 140])
    t.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1B365D")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                ("ALIGN", (1, 1), (1, -1), "CENTER"),
                ("ALIGN", (2, 1), (2, -1), "RIGHT"),
                ("BACKGROUND", (0, -3), (-1, -1), colors.HexColor("#EEF3F8")),
                ("FONTNAME", (0, -3), (-1, -1), "Helvetica-Bold"),
            ]
        )
    )
    story.append(t)
    story.append(Spacer(1, 14))

    story.append(Paragraph(f"<b>Open & Flagged Exceptions ({len(exceptions)} items)</b>", styles["Heading2"]))
    exc_data = [["Type", "Severity", "Date", "Ref No", "Amount (INR)", "Details"]]
    for ex in exceptions[:25]:
        exc_data.append(
            [
                ex["exception_type"],
                ex["severity"],
                ex["txn_date"],
                str(ex["ref_no"])[:20],
                format_inr(ex["amount"]).replace("₹", "Rs. "),
                str(ex["details"])[:85],
            ]
        )
    if len(exc_data) == 1:
        exc_data.append(["NONE", "-", "-", "-", "Rs. 0.00", "No exceptions."])

    et = Table(exc_data, colWidths=[125, 55, 70, 85, 95, 290])
    et.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#7A1C1C")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                ("ALIGN", (4, 1), (4, -1), "RIGHT"),
            ]
        )
    )
    story.append(et)
    doc.build(story)
    return buf.getvalue()


def build_printable_html_report(
    title_hi_en: str,
    subtitle: str,
    df: pd.DataFrame,
    extra_metrics: Optional[List[Tuple[str, str]]] = None,
) -> str:
    """Create a standalone printable bilingual HTML report (Ctrl+P / Save as PDF friendly)."""
    metrics_html = ""
    if extra_metrics:
        cards = "".join(
            f"<div class='card'><div class='lbl'>{html.escape(k)}</div><div class='val'>{html.escape(v)}</div></div>"
            for k, v in extra_metrics
        )
        metrics_html = f"<div class='cards'>{cards}</div>"

    table_html = df.to_html(index=False, classes="rpt-table", border=0) if not df.empty else "<p>No records.</p>"
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>{html.escape(title_hi_en)}</title>
<style>
  body {{ font-family: 'Segoe UI', Tahoma, Arial, sans-serif; margin: 24px; color: #1f2937; }}
  .hdr {{ border-bottom: 3px solid #1b365d; padding-bottom: 10px; margin-bottom: 16px; }}
  .hdr h1 {{ margin: 0; font-size: 20px; color: #1b365d; }}
  .hdr p {{ margin: 4px 0 0; font-size: 13px; color: #4b5563; }}
  .cards {{ display: flex; flex-wrap: wrap; gap: 12px; margin-bottom: 16px; }}
  .card {{ background: #f3f6fa; border: 1px solid #d1dbe8; border-radius: 6px; padding: 10px 14px; min-width: 170px; }}
  .card .lbl {{ font-size: 11px; color: #4b5563; }}
  .card .val {{ font-size: 16px; font-weight: 700; color: #1b365d; margin-top: 2px; }}
  table.rpt-table {{ width: 100%; border-collapse: collapse; font-size: 12px; }}
  table.rpt-table th {{ background: #1b365d; color: #fff; padding: 7px 8px; text-align: left; }}
  table.rpt-table td {{ border-bottom: 1px solid #e5e7eb; padding: 6px 8px; vertical-align: top; }}
  table.rpt-table tr:nth-child(even) td {{ background: #f9fafb; }}
  @media print {{ body {{ margin: 8px; }} }}
</style>
</head>
<body>
  <div class="hdr">
    <h1>District Administration, Khagaria (जिला प्रशासन, खगड़िया) — {html.escape(title_hi_en)}</h1>
    <p>{html.escape(subtitle)}</p>
  </div>
  {metrics_html}
  {table_html}
</body>
</html>"""
