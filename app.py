"""Smart e-Cashbook and Automated Bank Reconciliation System (Streamlit UI).

Problem Statement 5 — District Administration, Khagaria (जिला प्रशासन, खगड़िया)
Offline-capable prototype built with Python, Streamlit, SQLite, and Pandas/NumPy.
"""

from __future__ import annotations

import io
import tempfile
from datetime import date
import html
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

import config
import db
import matching
import reports
import seed_data
import translations as tr

st.set_page_config(
    page_title="Smart e-Cashbook & BRS — Khagaria",
    page_icon="🏛️",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Initialize DB (production: empty schema + bootstrap users; demo: full seed)
try:
    seed_data.ensure_seeded(db.DEFAULT_DB_PATH)
except RuntimeError as exc:
    st.error(str(exc))
    st.stop()


def _active_fy() -> str:
    labels = db.list_fy_labels(db.DEFAULT_DB_PATH)
    if not labels:
        return ""
    if "fy_label" not in st.session_state or st.session_state["fy_label"] not in labels:
        st.session_state["fy_label"] = labels[0]
    return st.session_state["fy_label"]


def _as_of(fy_label: str) -> str:
    cfg = db.get_fy_config(db.DEFAULT_DB_PATH, fy_label) or {}
    start = cfg.get("start_date") or "2026-04-01"
    end = cfg.get("end_date") or "2027-03-31"
    today = date.today().isoformat()
    if today < start:
        return start
    if today > end:
        return end
    return today

st.markdown(
    """
    <style>
    .khagaria-banner {
        background: linear-gradient(90deg, #1b365d 0%, #274c77 100%);
        color: #ffffff;
        padding: 14px 20px;
        border-radius: 10px;
        margin-bottom: 14px;
    }
    .khagaria-banner h2 { margin: 0; font-size: 1.35rem; color: #ffffff; }
    .khagaria-banner p { margin: 4px 0 0; font-size: 0.9rem; color: #dbeafe; }
    .tier-exact { background: #dcfce7; color: #166534; padding: 2px 8px; border-radius: 999px; font-weight: 700; font-size: 0.8rem; }
    .tier-tol { background: #fef9c3; color: #854d0e; padding: 2px 8px; border-radius: 999px; font-weight: 700; font-size: 0.8rem; }
    .tier-pot { background: #ffedd5; color: #9a3412; padding: 2px 8px; border-radius: 999px; font-weight: 700; font-size: 0.8rem; }
    .role-pill { background: #e0f2fe; color: #075985; padding: 3px 10px; border-radius: 999px; font-weight: 600; font-size: 0.82rem; display: inline-block; }
    @media (max-width: 768px) {
      div[data-testid="stHorizontalBlock"] { flex-direction: column !important; }
      .stButton > button { width: 100% !important; min-height: 2.8rem; font-size: 1rem; }
      .stTextInput input, .stNumberInput input, .stSelectbox div { font-size: 1rem !important; }
    }
    </style>
    """,
    unsafe_allow_html=True,
)


def get_current_user() -> Optional[Dict[str, Any]]:
    return st.session_state.get("current_user")


def set_current_user(user: Dict[str, Any]) -> None:
    st.session_state["current_user"] = {
        "id": user["id"],
        "username": user["username"],
        "full_name": user["full_name"],
        "role": user["role"],
        "designation": user.get("designation", ""),
    }


def render_login_sidebar() -> Optional[Dict[str, Any]]:
    """Render sidebar auth, language, FY selector, and navigation."""
    with st.sidebar:
        lang = st.session_state.get("lang", "en")
        tr.set_lang(lang)
        mode_label = tr.t("mode_demo") if config.is_demo() else tr.t("mode_production")
        st.markdown("### 🏛️ जिला प्रशासन, खगड़िया")
        st.caption(f"Smart e-Cashbook · {mode_label}")
        lang_choice = st.radio(tr.t("language"), ["English", "हिन्दी"], horizontal=True, index=0 if lang == "en" else 1)
        new_lang = "hi" if lang_choice == "हिन्दी" else "en"
        if new_lang != lang:
            st.session_state["lang"] = new_lang
            tr.set_lang(new_lang)
            st.rerun()
        st.divider()

        user = get_current_user()
        if not user:
            st.info("Sign in with your username and password." if tr.get_lang() == "en" else "अपने उपयोगकर्ता नाम और पासवर्ड से लॉग इन करें।")
            with st.form("login_form"):
                uname = st.text_input(tr.t("username"))
                pwd = st.text_input(tr.t("password"), type="password")
                submitted = st.form_submit_button(f"🔐 {tr.t('sign_in')}", type="primary")
                if submitted:
                    authed = db.authenticate_user(db.DEFAULT_DB_PATH, uname.strip().lower(), pwd)
                    if authed:
                        set_current_user(authed)
                        st.rerun()
                    else:
                        st.error(tr.t("invalid_login"))
            return None

        st.markdown(
            f"**👤 {user['full_name']}**\n\n"
            f"<span class='role-pill'>{db.ROLES.get(user['role'], user['role'])}</span>",
            unsafe_allow_html=True,
        )
        st.caption(user.get("designation", ""))

        if st.button(f"🚪 {tr.t('sign_out')}"):
            st.session_state.pop("current_user", None)
            st.rerun()

        # FY selector (all years viewable; closed years read-only in practice)
        labels = db.list_fy_labels(db.DEFAULT_DB_PATH)
        if labels:
            current = _active_fy()
            idx = labels.index(current) if current in labels else 0
            chosen = st.selectbox(tr.t("fy_selector"), labels, index=idx, key="fy_select_box")
            if chosen != current:
                st.session_state["fy_label"] = chosen
                st.rerun()

        st.divider()
        nav_items = [
            f"📊 {tr.t('nav_dashboard')}",
            f"📒 {tr.t('nav_cashbook')}",
            f"🏛️ {tr.t('nav_periods')}",
            f"💼 {tr.t('nav_advances')}",
            f"🏦 {tr.t('nav_bank')}",
            f"⚠️ {tr.t('nav_brs')}",
            f"🛡️ {tr.t('nav_admin')}",
        ]
        nav = st.radio("Navigation / मुख्य मेनू", nav_items, key="main_nav")
        return user, nav


def render_banner(user: Dict[str, Any]) -> None:
    cfg = db.get_fy_config(db.DEFAULT_DB_PATH, _active_fy()) or {}
    acct = db.mask_account_no(str(cfg.get("bank_account_no", "")))
    office = html.escape(str(cfg.get("office_name") or "District Administration, Khagaria"))
    st.markdown(
        f"""
        <div class="khagaria-banner">
            <h2>Smart e-Cashbook & BRS — {office}</h2>
            <p>FY: <b>{_active_fy()}</b> | Bank: <b>{html.escape(str(cfg.get('bank_name', '')))}</b> (A/c: <code>{html.escape(acct)}</code>) | Role: <b>{user['role']}</b></p>
        </div>
        """,
        unsafe_allow_html=True,
    )


def page_dashboard(user: Dict[str, Any]) -> None:
    _, summary = db.get_cashbook_with_balances(db.DEFAULT_DB_PATH, fy_label=_active_fy(), include_pending=False)
    all_entries = db.list_cashbook_entries(db.DEFAULT_DB_PATH, fy_label=_active_fy())
    pending_entries = [e for e in all_entries if e["status"] == "PENDING"]
    draft_entries = [e for e in all_entries if e["status"] == "DRAFT"]

    allot_summary = db.get_allotment_vs_receipt_summary(db.DEFAULT_DB_PATH, fy_label=_active_fy())
    total_allotment = sum(r["sanctioned_allotment"] for r in allot_summary)
    total_receipts = sum(r["actual_receipts"] for r in allot_summary)
    total_exp = sum(r["net_expenditure"] for r in allot_summary)

    exceptions = matching.build_exception_queue(db.DEFAULT_DB_PATH, fy_label=_active_fy(), as_of_date=_as_of(_active_fy()))
    open_exc = [e for e in exceptions if e["resolution_status"] == "OPEN"]
    stale_chq = [e for e in open_exc if e["exception_type"] == "STALE_CHEQUE"]
    suggested_matches = db.list_matches(db.DEFAULT_DB_PATH, fy_label=_active_fy(), statuses=["SUGGESTED"])
    advances = db.list_advances_with_ageing(db.DEFAULT_DB_PATH, fy_label=_active_fy(), as_of_date=_as_of(_active_fy()))
    overdue_adv = [a for a in advances if a["pending_balance"] > 0 and a["ageing_days"] > 90]

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("💵 Cash Balance / नकद शेष", reports.format_inr(summary["closing_cash"]), f"Opening: {reports.format_inr(summary['opening_cash'])}")
    c2.metric("🏦 Cashbook Bank Balance / बैंक शेष", reports.format_inr(summary["closing_bank"]), f"Opening: {reports.format_inr(summary['opening_bank'])}")
    c3.metric("📜 Sanctioned Allotment / स्वीकृत आवंटन", reports.format_inr(total_allotment), f"Actual Received: {reports.format_inr(total_receipts)}")
    c4.metric("💸 Net Expenditure / शुद्ध व्यय", reports.format_inr(total_exp), f"Avail. Cash: {reports.format_inr(total_receipts - total_exp)}")

    c5, c6, c7, c8 = st.columns(4)
    c5.metric("⏳ Pending Approvals / लंबित स्वीकृति", len(pending_entries), f"Drafts: {len(draft_entries)}")
    c6.metric("🤖 Assisted Match Suggestions", len({m["match_group_id"] for m in suggested_matches}), "Require staff review")
    c7.metric("⚠️ Open Exceptions / अपवाद", len(open_exc), f"Stale Cheques (>90d): {len(stale_chq)}")
    c8.metric("🧾 Overdue Advances (>90d)", len(overdue_adv), f"Total Advances: {len(advances)}")

    st.divider()
    col_l, col_r = st.columns(2)
    with col_l:
        st.subheader("Allotment vs Actual Receipt vs Expenditure (आवंटन बनाम प्राप्ति एवं व्यय)")
        if allot_summary:
            df_allot = pd.DataFrame(allot_summary)
            df_allot["Short Head"] = df_allot["account_head"].str.split("-").str[0].str.strip()
            melted = df_allot.melt(
                id_vars=["Short Head"],
                value_vars=["sanctioned_allotment", "actual_receipts", "net_expenditure"],
                var_name="Category",
                value_name="Amount (₹)",
            )
            melted["Category"] = melted["Category"].map(
                {
                    "sanctioned_allotment": "Sanctioned Allotment",
                    "actual_receipts": "Actual Funds Received",
                    "net_expenditure": "Net Expenditure",
                }
            )
            fig = px.bar(
                melted,
                x="Short Head",
                y="Amount (₹)",
                color="Category",
                barmode="group",
                color_discrete_sequence=["#1b365d", "#0f766e", "#d97706"],
            )
            fig.update_layout(height=340, margin=dict(l=10, r=10, t=20, b=10))
            st.plotly_chart(fig, width="stretch")

    with col_r:
        st.subheader("Daily Cash & Bank Balance Trend (दैनिक शेष प्रवृत्ति)")
        daily_df = reports.get_daily_closing_balances(db.DEFAULT_DB_PATH, fy_label=_active_fy())
        if not daily_df.empty and "Bank Closing Balance (₹)" in daily_df.columns:
            fig2 = go.Figure()
            fig2.add_trace(
                go.Scatter(
                    x=daily_df["Date / दिनांक"],
                    y=daily_df["Bank Closing Balance (₹)"],
                    mode="lines+markers",
                    name="Bank Balance (₹)",
                    line=dict(color="#1b365d", width=2.5),
                )
            )
            fig2.add_trace(
                go.Scatter(
                    x=daily_df["Date / दिनांक"],
                    y=daily_df["Cash Closing Balance (₹)"],
                    mode="lines+markers",
                    name="Cash Balance (₹)",
                    line=dict(color="#059669", width=2),
                )
            )
            fig2.update_layout(height=340, margin=dict(l=10, r=10, t=20, b=10))
            st.plotly_chart(fig2, width="stretch")

    st.subheader("Quick Action Checklist / त्वरित कार्य सूची")
    if pending_entries and user["role"] in ("ACCOUNTS_OFFICER", "ADMIN"):
        st.warning(f"You have **{len(pending_entries)}** cashbook voucher(s) waiting for Checker Approval in **Digital Cashbook → Drafts & Approvals**.")
    if stale_chq:
        st.error(f"**{len(stale_chq)} Stale Cheque(s)** (>90 days unpresented) detected in **Exceptions, Stale Cheques & BRS**.")
    if suggested_matches:
        st.info(f"**{len({m['match_group_id'] for m in suggested_matches})}** assisted match suggestion(s) ready for staff confirmation in **Bank Import & Matching**.")


def page_cashbook(user: Dict[str, Any]) -> None:
    st.header("📒 Digital Cashbook — Cash & Bank Columns (डिजिटल रोकड़ बही)")
    tab_ledger, tab_new, tab_approvals, tab_corr = st.tabs(
        [
            "📖 Ledger & Daily Closing / बही खाता",
            "➕ New Entry / नई प्रविष्टि",
            "✅ Drafts & Maker-Checker Approvals",
            "🔁 Post-Approval Correction / संशोधन प्रविष्टि",
        ]
    )

    with tab_ledger:
        f1, f2, f3, f4 = st.columns([1.2, 1.2, 1.5, 1.2])
        include_pending = f1.checkbox("Include Draft/Pending (Provisional)", value=False)
        mode_filter = f2.selectbox("Mode / स्तंभ", ["ALL", "CASH", "BANK"])
        head_filter = f3.selectbox("Account Head / लेखा शीर्ष", ["ALL"] + db.ACCOUNT_HEADS)
        search_txt = f4.text_input("Search Voucher / UTR / Party", "")

        entries, summary = db.get_cashbook_with_balances(db.DEFAULT_DB_PATH, fy_label=_active_fy(), include_pending=include_pending)
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Opening Cash / प्रारंभिक नकद", reports.format_inr(summary["opening_cash"]))
        m2.metric("Closing Cash / अंतिम नकद", reports.format_inr(summary["closing_cash"]))
        m3.metric("Opening Bank / प्रारंभिक बैंक", reports.format_inr(summary["opening_bank"]))
        m4.metric("Closing Bank / अंतिम बैंक", reports.format_inr(summary["closing_bank"]))

        filtered = entries
        if mode_filter != "ALL":
            filtered = [e for e in filtered if e["mode_column"] == mode_filter]
        if head_filter != "ALL":
            filtered = [e for e in filtered if e["account_head"] == head_filter]
        if search_txt.strip():
            q = search_txt.strip().lower()
            filtered = [
                e
                for e in filtered
                if q in e["voucher_no"].lower()
                or q in e["narration"].lower()
                or q in (e.get("utr_no") or "").lower()
                or q in (e.get("party_name") or "").lower()
                or q in (e.get("cheque_no") or "").lower()
            ]

        if filtered:
            df_show = pd.DataFrame(filtered)[
                [
                    "id",
                    "txn_date",
                    "voucher_no",
                    "entry_kind",
                    "status",
                    "txn_type",
                    "mode_column",
                    "payment_submode",
                    "party_name",
                    "narration",
                    "utr_no",
                    "cheque_no",
                    "gross_amount",
                    "deductions_amount",
                    "net_amount",
                    "cash_receipt",
                    "cash_payment",
                    "running_cash_balance",
                    "bank_receipt",
                    "bank_payment",
                    "running_bank_balance",
                    "doc_ref",
                ]
            ]
            df_show.columns = [
                "ID",
                "Date / दिनांक",
                "Voucher No / वाउचर",
                "Kind",
                "Status",
                "Type / प्रकार",
                "Column",
                "Submode",
                "Party / पक्षकार",
                "Narration / विवरण",
                "UTR Ref",
                "Cheque No",
                "Gross (₹)",
                "Deductions (₹)",
                "Net (₹)",
                "Cash Rcpt",
                "Cash Pay",
                "Cash Bal",
                "Bank Rcpt",
                "Bank Pay",
                "Bank Bal",
                "Doc Ref",
            ]
            st.dataframe(df_show, width="stretch", hide_index=True)

            daily_df = reports.get_daily_closing_balances(db.DEFAULT_DB_PATH, fy_label=_active_fy(), include_pending=include_pending)
            with st.expander("📅 Daily Closing Balances (Cash + Bank) / दैनिक अंतिम शेष"):
                st.dataframe(daily_df, width="stretch", hide_index=True)

            e1, e2, e3 = st.columns(3)
            e1.download_button(
                "⬇️ Download Cashbook CSV",
                data=reports.dataframe_to_csv_bytes(df_show),
                file_name="khagaria_cashbook_ledger.csv",
                mime="text/csv",
            )
            e2.download_button(
                "⬇️ Download Cashbook Excel (.xlsx)",
                data=reports.build_excel_workbook_bytes(
                    {"Cashbook Ledger": df_show, "Daily Closing": daily_df},
                    "Digital Cashbook (Cash + Bank Columns)",
                ),
                file_name="khagaria_cashbook_ledger.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
            e3.download_button(
                "🖨️ Printable HTML Report",
                data=reports.build_printable_html_report(
                    "Digital Cashbook / डिजिटल रोकड़ बही",
                    f"FY {_active_fy()} | Closing Cash: {reports.format_inr(summary['closing_cash'])} | Closing Bank: {reports.format_inr(summary['closing_bank'])}",
                    df_show,
                    [
                        ("Opening Cash", reports.format_inr(summary["opening_cash"])),
                        ("Closing Cash", reports.format_inr(summary["closing_cash"])),
                        ("Opening Bank", reports.format_inr(summary["opening_bank"])),
                        ("Closing Bank", reports.format_inr(summary["closing_bank"])),
                    ],
                ).encode("utf-8"),
                file_name="khagaria_cashbook_printable.html",
                mime="text/html",
            )
        else:
            st.info("No cashbook entries match the current filters.")

    with tab_new:
        st.subheader("Record New Receipt / Payment Voucher (नई प्राप्ति / भुगतान प्रविष्टि)")
        st.caption("Clerk (Maker) creates Draft or submits for Accounts Officer (Checker) approval. Approved entries are locked.")

        advances = db.list_advances_with_ageing(db.DEFAULT_DB_PATH, fy_label=_active_fy(), as_of_date=_as_of(_active_fy()))
        adv_choices = {"None / कोई नहीं": None}
        for a in advances:
            adv_choices[f"{a['advance_code']} — {a['staff_or_agency']} (Pending ₹{a['pending_balance']:,.2f})"] = a["id"]

        col_a, col_b, col_c = st.columns(3)
        txn_date = col_a.date_input("Transaction Date / दिनांक", value=TODAY)
        voucher_no = col_b.text_input("Voucher / Ref No. / वाउचर सं.", value=db.next_voucher_no(db.DEFAULT_DB_PATH, _active_fy()))
        txn_type = col_c.selectbox("Transaction Type / प्रकार", ["PAYMENT", "RECEIPT"])

        col_d, col_e, col_f = st.columns(3)
        mode_column = col_d.selectbox("Mode / स्तंभ", ["BANK", "CASH"])
        submode_opts = ["CASH"] if mode_column == "CASH" else ["NEFT", "RTGS", "PFMS", "CHEQUE", "BANK_CHARGE", "BANK_INTEREST"]
        payment_submode = col_e.selectbox("Payment Sub-mode", submode_opts)
        party_name = col_f.text_input("Party / Payee / पक्षकार का नाम", placeholder="e.g., M/s Kosi Suppliers")

        col_g, col_h = st.columns(2)
        account_head = col_g.selectbox("Account Head / लेखा शीर्ष", db.ACCOUNT_HEADS)
        fund_source = col_h.selectbox("Fund Source / निधि स्रोत", db.FUND_SOURCES)

        narration = st.text_area("Description / Narration / विवरण", placeholder="Clear voucher narration in English or Hindi...")

        col_u1, col_u2, col_u3 = st.columns(3)
        utr_no = col_u1.text_input("UTR / PFMS Ref No.", placeholder="e.g., SBINH26121500099")
        cheque_no = col_u2.text_input("Cheque No. / चेक सं.", placeholder="e.g., 441120")
        doc_ref = col_u3.text_input("Supporting Doc Ref / संलग्न दस्तावेज़ सं.", placeholder="e.g., BILL-2026-412")

        st.markdown("##### Amount & Statutory Recoveries (सकल राशि एवं कटौती)")
        a1, a2, a3, a4, a5 = st.columns(5)
        gross_amount = a1.number_input("Gross Amount (₹)", min_value=0.0, value=10000.0, step=500.0)
        tds_amount = a2.number_input("TDS (₹)", min_value=0.0, value=0.0, step=100.0)
        gst_tds_amount = a3.number_input("GST-TDS (₹)", min_value=0.0, value=0.0, step=100.0)
        security_deposit = a4.number_input("Security Deposit (₹)", min_value=0.0, value=0.0, step=100.0)
        other_ded = a5.number_input("Other Recovery (₹)", min_value=0.0, value=0.0, step=100.0)

        total_ded = round(tds_amount + gst_tds_amount + security_deposit + other_ded, 2)
        net_amt = round(gross_amount - total_ded, 2)
        st.info(f"**Computed Net Cash/Bank Outflow/Inflow (शुद्ध राशि):** {reports.format_inr(net_amt)}  |  Total Deductions: {reports.format_inr(total_ded)}")

        col_adv, col_file = st.columns(2)
        adv_sel = col_adv.selectbox("Linked Advance ID (Optional)", list(adv_choices.keys()))
        uploaded_doc = col_file.file_uploader("Attach Supporting Document Reference (Optional PDF/JPG/PNG)", type=["pdf", "png", "jpg", "jpeg"])

        b1, b2 = st.columns(2)
        save_draft = b1.button("💾 Save as Draft / ड्राफ्ट सहेजें")
        submit_now = b2.button("📤 Save & Submit for Checker Approval", type="primary")

        if save_draft or submit_now:
            if not narration.strip() or not voucher_no.strip():
                st.error("Voucher No. and Narration are required.")
            elif net_amt < 0:
                st.error("Deductions cannot exceed Gross Amount.")
            else:
                try:
                    new_id = db.create_cashbook_entry(
                        db.DEFAULT_DB_PATH,
                        {
                            "fy_label": _active_fy(),
                            "txn_date": txn_date.strftime("%Y-%m-%d"),
                            "voucher_no": voucher_no,
                            "account_head": account_head,
                            "fund_source": fund_source,
                            "narration": narration,
                            "txn_type": txn_type,
                            "mode_column": mode_column,
                            "payment_submode": payment_submode,
                            "party_name": party_name,
                            "utr_no": utr_no,
                            "cheque_no": cheque_no,
                            "gross_amount": gross_amount,
                            "tds_amount": tds_amount,
                            "gst_tds_amount": gst_tds_amount,
                            "security_deposit": security_deposit,
                            "other_deductions": other_ded,
                            "doc_ref": doc_ref,
                            "doc_filename": uploaded_doc.name if uploaded_doc else "",
                            "advance_id": adv_choices[adv_sel],
                        },
                        actor_username=user["username"],
                        actor_role=user["role"],
                        submit_immediately=submit_now,
                    )
                    st.success(f"Entry #{new_id} ({voucher_no}) saved as {'PENDING APPROVAL' if submit_now else 'DRAFT'}!")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Blocked: {exc}")

    with tab_approvals:
        st.subheader("Maker-Checker Queue (निर्माता-जांचकर्ता अनुमोदन कतार)")
        all_rows = db.list_cashbook_entries(db.DEFAULT_DB_PATH, fy_label=_active_fy())
        drafts_rej = [r for r in all_rows if r["status"] in ("DRAFT", "REJECTED")]
        pending = [r for r in all_rows if r["status"] == "PENDING"]

        st.markdown(f"#### 1. Pending Checker Approval ({len(pending)})")
        if not pending:
            st.success("No entries pending approval.")
        for row in pending:
            with st.container(border=True):
                c_info, c_act = st.columns([2.5, 1.5])
                with c_info:
                    st.markdown(
                        f"**{row['voucher_no']}** (`{row['entry_kind']}`) — {row['txn_date']} | "
                        f"**{row['txn_type']} / {row['mode_column']}** | Net: **{reports.format_inr(row['net_amount'])}** "
                        f"(Gross: {reports.format_inr(row['gross_amount'])}, Ded: {reports.format_inr(row['deductions_amount'])})"
                    )
                    st.caption(f"Head: {row['account_head']} | Party: {row['party_name']} | UTR/Chq: {row['utr_no'] or row['cheque_no'] or '-'} | By: {row['created_by']}")
                    st.write(row["narration"])
                    if row["correction_reason"]:
                        st.info(f"Correction Reason (Parent ID #{row['parent_entry_id']}): {row['correction_reason']}")
                with c_act:
                    if user["role"] in ("ACCOUNTS_OFFICER", "ADMIN"):
                        rem = st.text_input("Review Remarks", key=f"rem_{row['id']}", placeholder="Mandatory if rejecting")
                        ba, br = st.columns(2)
                        if ba.button("✅ Approve & Lock", key=f"app_{row['id']}", type="primary"):
                            try:
                                db.review_cashbook_entry(db.DEFAULT_DB_PATH, row["id"], "APPROVED", user["username"], user["role"], rem)
                                st.success(f"Approved & Locked {row['voucher_no']}!")
                                st.rerun()
                            except Exception as exc:
                                st.error(str(exc))
                        if br.button("❌ Reject", key=f"rej_{row['id']}"):
                            try:
                                db.review_cashbook_entry(db.DEFAULT_DB_PATH, row["id"], "REJECTED", user["username"], user["role"], rem)
                                st.warning(f"Rejected {row['voucher_no']}.")
                                st.rerun()
                            except Exception as exc:
                                st.error(str(exc))
                    else:
                        st.info("Switch to **Accounts Officer** or **Admin** role in sidebar to Approve/Reject.")

        st.markdown(f"#### 2. Drafts & Rejected Entries ({len(drafts_rej)}) — Editable by Maker")
        if not drafts_rej:
            st.caption("No drafts or rejected entries.")
        for row in drafts_rej:
            with st.expander(f"[{row['status']}] {row['voucher_no']} — {row['txn_date']} — Net {reports.format_inr(row['net_amount'])}"):
                if row["status"] == "REJECTED" and row["review_remarks"]:
                    st.error(f"Rejected by {row['reviewed_by']}: {row['review_remarks']}")
                new_narr = st.text_input("Narration", value=row["narration"], key=f"dnarr_{row['id']}")
                new_utr = st.text_input("UTR Ref", value=row["utr_no"], key=f"dutr_{row['id']}")
                new_gross = st.number_input("Gross Amount (₹)", min_value=0.0, value=float(row["gross_amount"]), key=f"dgross_{row['id']}")
                b_up, b_sub, b_del = st.columns(3)
                if b_up.button("Update Draft", key=f"dup_{row['id']}"):
                    try:
                        upd = dict(row)
                        upd["narration"] = new_narr
                        upd["utr_no"] = new_utr
                        upd["gross_amount"] = new_gross
                        db.update_cashbook_entry(db.DEFAULT_DB_PATH, row["id"], upd, user["username"], user["role"], submit_immediately=False)
                        st.success("Draft updated.")
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))
                if b_sub.button("📤 Submit for Approval", key=f"dsub_{row['id']}", type="primary"):
                    try:
                        db.submit_cashbook_entry(db.DEFAULT_DB_PATH, row["id"], user["username"], user["role"])
                        st.success("Submitted to Checker queue.")
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))
                if b_del.button("🗑️ Delete Draft", key=f"ddel_{row['id']}"):
                    try:
                        db.delete_draft_entry(db.DEFAULT_DB_PATH, row["id"], user["username"], user["role"])
                        st.warning("Draft deleted.")
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))

    with tab_corr:
        st.subheader("Post-Approval Correction / Adjustment Entry (स्वीकृत प्रविष्टि संशोधन)")
        st.info(
            "Once an entry is **APPROVED**, it is permanently **LOCKED** (`is_locked = 1`). "
            "Any adjustment or reversal must be posted as a linked **Correction / Adjustment Entry**, "
            "which goes through Maker-Checker approval and logs Who, When, and What Changed in the immutable Audit Log."
        )
        approved = db.list_cashbook_entries(db.DEFAULT_DB_PATH, fy_label=_active_fy(), statuses=["APPROVED"])
        if not approved:
            st.warning("No approved entries available.")
            return
        options = {
            f"#{e['id']} | {e['voucher_no']} | {e['txn_date']} | {e['txn_type']}/{e['mode_column']} | Net {reports.format_inr(e['net_amount'])}": e
            for e in approved
        }
        sel_label = st.selectbox("Select Approved (Locked) Original Entry", list(options.keys()))
        orig = options[sel_label]
        st.code(
            f"Original Locked Entry #{orig['id']} | Voucher: {orig['voucher_no']} | Date: {orig['txn_date']} | "
            f"{orig['txn_type']} ({orig['mode_column']}) | Gross: ₹{orig['gross_amount']:,.2f} | Net: ₹{orig['net_amount']:,.2f}\n"
            f"Narration: {orig['narration']}",
            language="text",
        )

        with st.form("correction_form"):
            c1, c2, c3 = st.columns(3)
            corr_date = c1.date_input("Correction Posting Date", value=TODAY)
            corr_vch = c2.text_input("Correction Voucher No.", value=f"{orig['voucher_no']}-ADJ")
            corr_type = c3.selectbox(
                "Adjustment Type",
                ["RECEIPT" if orig["txn_type"] == "PAYMENT" else "PAYMENT", orig["txn_type"]],
                help="Opposite type reverses/reduces the original entry; same type adds a shortfall.",
            )
            corr_amt = st.number_input("Adjustment Net Amount (₹)", min_value=0.01, value=min(float(orig["net_amount"]), 1000.0), step=100.0)
            corr_reason = st.text_area("Mandatory Reason for Correction / संशोधन का कारण", placeholder="Explain why this approved entry requires adjustment...")
            submit_corr = st.form_submit_button("🔁 Submit Correction Entry for Approval", type="primary")
            if submit_corr:
                if not corr_reason.strip():
                    st.error("Correction reason is mandatory.")
                else:
                    try:
                        new_id = db.create_cashbook_entry(
                            db.DEFAULT_DB_PATH,
                            {
                                "fy_label": _active_fy(),
                                "txn_date": corr_date.strftime("%Y-%m-%d"),
                                "voucher_no": corr_vch,
                                "account_head": orig["account_head"],
                                "fund_source": orig["fund_source"],
                                "narration": f"Correction/Adjustment against {orig['voucher_no']}: {corr_reason.strip()}",
                                "txn_type": corr_type,
                                "mode_column": orig["mode_column"],
                                "payment_submode": orig["payment_submode"],
                                "party_name": orig["party_name"],
                                "utr_no": "",
                                "cheque_no": "",
                                "gross_amount": corr_amt,
                                "tds_amount": 0.0,
                                "gst_tds_amount": 0.0,
                                "security_deposit": 0.0,
                                "other_deductions": 0.0,
                                "doc_ref": f"ADJ-OF-{orig['voucher_no']}",
                                "entry_kind": "CORRECTION",
                                "parent_entry_id": orig["id"],
                                "correction_reason": corr_reason.strip(),
                            },
                            actor_username=user["username"],
                            actor_role=user["role"],
                            submit_immediately=True,
                        )
                        st.success(f"Correction Entry #{new_id} ({corr_vch}) created and submitted for Checker approval!")
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))


def page_periods_allotments(user: Dict[str, Any]) -> None:
    st.header("🏛️ Opening Balances, Period Control & Budget Allotments (आवंटन एवं अवधि नियंत्रण)")
    t1, t2, t3 = st.tabs(
        [
            "💰 Opening Balances / प्रारंभिक शेष",
            "🔒 Monthly Period Locks / मासिक अवधि लॉक",
            "📑 Budget Allotments vs Receipts / आवंटन बनाम प्राप्ति",
        ]
    )

    with t1:
        cfg = db.get_fy_config(db.DEFAULT_DB_PATH, _active_fy())
        st.subheader(f"Financial Year {_active_fy()} (April 2026 – March 2027)")
        if cfg["is_approved"]:
            st.success(f"Opening Balances **APPROVED & LOCKED** by `{cfg['approved_by']}` on `{cfg['approved_at']}`.")
        else:
            st.warning("Opening balances are pending approval.")

        with st.form("ob_form"):
            c1, c2 = st.columns(2)
            op_cash = c1.number_input("Opening Cash Balance (₹)", min_value=0.0, value=float(cfg["opening_cash"]), step=1000.0)
            op_bank = c2.number_input("Opening Bank Balance (₹)", min_value=0.0, value=float(cfg["opening_bank"]), step=1000.0)
            b1, b2, b3 = st.columns(3)
            bname = b1.text_input("Bank Name", value=cfg["bank_name"])
            bacc = b2.text_input("Bank Account No.", value=cfg["bank_account_no"])
            bifsc = b3.text_input("IFSC Code", value=cfg["ifsc_code"])
            save_ob = st.form_submit_button("Save & Approve Opening Balances (Admin/Officer)")
            if save_ob:
                try:
                    db.update_opening_balances(
                        db.DEFAULT_DB_PATH,
                        _active_fy(),
                        op_cash,
                        op_bank,
                        bname,
                        bacc,
                        bifsc,
                        approve=True,
                        actor_username=user["username"],
                        actor_role=user["role"],
                    )
                    st.success("Opening balances updated and logged.")
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))

    with t2:
        st.subheader("Monthly Period Control (OPEN vs LOCKED)")
        st.caption("Regular Cashbook additions/edits are blocked in LOCKED periods. Only authorised Correction entries are permitted.")
        locks = db.list_period_locks(db.DEFAULT_DB_PATH, _active_fy())
        df_locks = pd.DataFrame(locks)[["period_ym", "month_label", "status", "locked_by", "locked_at", "remarks"]]
        df_locks.columns = ["Period", "Month / माह", "Status", "Locked By", "Locked At", "Remarks"]
        st.dataframe(df_locks, width="stretch", hide_index=True)

        if user["role"] in ("ACCOUNTS_OFFICER", "ADMIN"):
            c1, c2, c3 = st.columns([1.5, 1, 2])
            sel_ym = c1.selectbox("Select Month", [l["period_ym"] for l in locks])
            new_st = c2.selectbox("Set Status", ["LOCKED", "OPEN"])
            rem = c3.text_input("Lock/Unlock Remarks", value="Monthly reconciliation reviewed")
            if st.button("Apply Period Status", type="primary"):
                try:
                    db.set_period_lock(db.DEFAULT_DB_PATH, _active_fy(), sel_ym, new_st, user["username"], user["role"], rem)
                    st.success(f"Period {sel_ym} set to {new_st}.")
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))
        else:
            st.info("Only Accounts Officer or Admin can lock or unlock accounting months.")

    with t3:
        st.subheader("Budget Allotment / LoC Register vs Actual Funds Received")
        st.caption("Sanctioned Budget Allotments (LoC) are kept strictly separate from Actual Cash/Bank Receipts.")
        summary_rows = db.get_allotment_vs_receipt_summary(db.DEFAULT_DB_PATH, _active_fy())
        if summary_rows:
            df_sum = pd.DataFrame(summary_rows)
            df_sum_disp = df_sum[
                [
                    "account_head",
                    "fund_source",
                    "sanctioned_allotment",
                    "actual_receipts",
                    "net_expenditure",
                    "unreleased_allotment",
                    "available_allotment_balance",
                    "available_cash_balance",
                ]
            ].copy()
            df_sum_disp.columns = [
                "Account Head / लेखा शीर्ष",
                "Fund Source / निधि स्रोत",
                "Sanctioned Allotment (₹)",
                "Actual Received (₹)",
                "Net Expenditure (₹)",
                "Unreleased LoC (₹)",
                "Avail. Allotment (₹)",
                "Avail. Cash Balance (₹)",
            ]
            st.dataframe(df_sum_disp, width="stretch", hide_index=True)

        with st.expander("➕ Record New Budget Allotment / LoC Sanction"):
            with st.form("allot_form"):
                a1, a2, a3 = st.columns(3)
                s_no = a1.text_input("Sanction / LoC No.", placeholder="LOC/2026-27/MISC/25")
                s_dt = a2.date_input("Sanction Date", value=TODAY)
                s_amt = a3.number_input("Sanctioned Amount (₹)", min_value=1.0, value=500000.0, step=10000.0)
                a4, a5 = st.columns(2)
                s_head = a4.selectbox("Account Head", db.ACCOUNT_HEADS, key="al_head")
                s_src = a5.selectbox("Fund Source", db.FUND_SOURCES, key="al_src")
                s_rem = st.text_input("Sanction Remarks")
                if st.form_submit_button("Save Sanction / Allotment", type="primary"):
                    if not s_no.strip():
                        st.error("Sanction No. is required.")
                    else:
                        try:
                            db.create_allotment(
                                db.DEFAULT_DB_PATH,
                                {
                                    "fy_label": _active_fy(),
                                    "sanction_no": s_no,
                                    "sanction_date": s_dt.strftime("%Y-%m-%d"),
                                    "account_head": s_head,
                                    "fund_source": s_src,
                                    "sanctioned_amount": s_amt,
                                    "remarks": s_rem,
                                },
                                actor_username=user["username"],
                                actor_role=user["role"],
                                approve_now=False,
                            )
                            st.success("Allotment recorded.")
                            st.rerun()
                        except Exception as exc:
                            st.error(str(exc))

        st.markdown("#### Detailed Sanction Register")
        allots = db.list_allotments(db.DEFAULT_DB_PATH, _active_fy())
        for al in allots:
            if al["status"] == "PENDING" and user["role"] in ("ACCOUNTS_OFFICER", "ADMIN"):
                col1, col2 = st.columns([3, 1])
                col1.warning(f"Pending Sanction: **{al['sanction_no']}** | {al['account_head']} | ₹{al['sanctioned_amount']:,.2f} — {al['remarks']}")
                if col2.button("✅ Approve Sanction", key=f"app_al_{al['id']}"):
                    db.approve_allotment(db.DEFAULT_DB_PATH, al["id"], "APPROVED", user["username"], user["role"])
                    st.rerun()
        if allots:
            df_al = pd.DataFrame(allots)[["sanction_no", "sanction_date", "account_head", "fund_source", "sanctioned_amount", "status", "approved_by", "remarks"]]
            st.dataframe(df_al, width="stretch", hide_index=True)


def page_advances(user: Dict[str, Any]) -> None:
    st.header("💼 Advances & Adjustments Register (अग्रिम एवं समायोजन पंजिका)")
    as_of = st.date_input("Ageing Reference Date", value=TODAY).strftime("%Y-%m-%d")
    adv_list = db.list_advances_with_ageing(db.DEFAULT_DB_PATH, _active_fy(), as_of_date=as_of)

    tot_issued = sum(a["issued_amount"] for a in adv_list)
    tot_adj = sum(a["adjusted_amount"] for a in adv_list)
    tot_pend = sum(a["pending_balance"] for a in adv_list)
    overdue_cnt = sum(1 for a in adv_list if a["pending_balance"] > 0 and a["ageing_days"] > 90)

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Total Advances Issued", reports.format_inr(tot_issued))
    k2.metric("Total Adjusted / Settled", reports.format_inr(tot_adj))
    k3.metric("Pending Adjustment Balance", reports.format_inr(tot_pend))
    k4.metric("Overdue (>90 Days)", overdue_cnt)

    if adv_list:
        df_adv = pd.DataFrame(adv_list)[
            [
                "advance_code",
                "issue_date",
                "staff_or_agency",
                "designation",
                "purpose",
                "linked_voucher_no",
                "issued_amount",
                "adjusted_amount",
                "pending_balance",
                "ageing_days",
                "ageing_bucket",
                "status",
            ]
        ]
        df_adv.columns = [
            "Advance ID",
            "Issue Date",
            "Staff / Agency",
            "Designation",
            "Purpose",
            "Voucher No",
            "Issued (₹)",
            "Adjusted (₹)",
            "Pending (₹)",
            "Ageing Days",
            "Bucket",
            "Status",
        ]
        st.dataframe(df_adv, width="stretch", hide_index=True)

    c1, c2 = st.columns(2)
    with c1:
        with st.expander("➕ Issue / Register New Advance"):
            with st.form("new_adv_form"):
                code = st.text_input("Advance Code", value=f"ADV-2026-{len(adv_list)+1:03d}")
                staff = st.text_input("Staff / Agency Name")
                desig = st.text_input("Designation / Office")
                purp = st.text_input("Purpose")
                i_dt = st.date_input("Issue Date", value=TODAY)
                d_dt = st.date_input("Due Date for Adjustment", value=date(2027, 1, 31))
                amt = st.number_input("Issued Amount (₹)", min_value=1.0, value=25000.0, step=1000.0)
                vno = st.text_input("Linked Payment Voucher No.")
                ah = st.selectbox("Account Head", db.ACCOUNT_HEADS, key="adv_ah")
                fs = st.selectbox("Fund Source", db.FUND_SOURCES, key="adv_fs")
                if st.form_submit_button("Register Advance", type="primary"):
                    if not staff.strip() or not purp.strip():
                        st.error("Staff/Agency and Purpose are required.")
                    else:
                        try:
                            db.create_advance(
                                db.DEFAULT_DB_PATH,
                                {
                                    "advance_code": code,
                                    "fy_label": _active_fy(),
                                    "issue_date": i_dt.strftime("%Y-%m-%d"),
                                    "due_date": d_dt.strftime("%Y-%m-%d"),
                                    "staff_or_agency": staff,
                                    "designation": desig,
                                    "purpose": purp,
                                    "account_head": ah,
                                    "fund_source": fs,
                                    "linked_voucher_no": vno,
                                    "issued_amount": amt,
                                },
                                user["username"],
                                user["role"],
                            )
                            st.success(f"Advance {code} registered.")
                            st.rerun()
                        except Exception as exc:
                            st.error(str(exc))

    with c2:
        open_adv = [a for a in adv_list if a["pending_balance"] > 0]
        with st.expander("🧾 Record Advance Adjustment / Settlement"):
            if not open_adv:
                st.success("All advances are settled!")
            else:
                with st.form("adj_adv_form"):
                    sel_a = st.selectbox(
                        "Select Open/Partial Advance",
                        open_adv,
                        format_func=lambda x: f"{x['advance_code']} — {x['staff_or_agency']} (Pending ₹{x['pending_balance']:,.2f})",
                    )
                    adj_dt = st.date_input("Adjustment Date", value=TODAY)
                    adj_vch = st.text_input("Adjustment / UC Voucher No.", value=f"ADJ-2026-{len(db.list_advance_adjustments(db.DEFAULT_DB_PATH))+1:03d}")
                    adj_amt = st.number_input("Amount Adjusted (₹)", min_value=1.0, max_value=float(sel_a["pending_balance"]), value=float(sel_a["pending_balance"]))
                    adj_rem = st.text_input("UC / Bill Verification Remarks")
                    if st.form_submit_button("Record Adjustment", type="primary"):
                        try:
                            db.record_advance_adjustment(
                                db.DEFAULT_DB_PATH,
                                sel_a["id"],
                                adj_dt.strftime("%Y-%m-%d"),
                                adj_vch,
                                adj_amt,
                                adj_rem,
                                user["username"],
                                user["role"],
                            )
                            st.success("Adjustment recorded!")
                            st.rerun()
                        except Exception as exc:
                            st.error(str(exc))

    hist = db.list_advance_adjustments(db.DEFAULT_DB_PATH)
    if hist:
        with st.expander("Adjustment History Log"):
            st.dataframe(pd.DataFrame(hist), width="stretch", hide_index=True)


def page_bank_matching(user: Dict[str, Any]) -> None:
    st.header("🏦 Bank Statement Import & UTR-First Assisted Matching (बैंक मिलान)")
    t_imp, t_assist, t_manual, t_view = st.tabs(
        [
            "📥 Import Statement (CSV/Excel/PDF/Text)",
            "🤖 Assisted Matching Queue (UTR-First)",
            "🔗 Manual Linking",
            "📄 Imported Bank Lines & Confirmed Matches",
        ]
    )

    with t_imp:
        st.subheader("Import Bank Statement Offline (बैंक विवरण आयात करें)")
        layout_key = st.selectbox(
            "Bank layout",
            list(matching.BANK_LAYOUTS.keys()),
            format_func=lambda k: matching.BANK_LAYOUTS[k]["label"],
        )
        src_mode = st.radio(
            "Input Source",
            ["Upload CSV / Excel", "Upload Structured PDF (Fallback)", "Paste Text / Load Sample CSV"],
            horizontal=True,
        )
        raw_df = pd.DataFrame()
        src_type = "CSV"
        fname = "manual_input.csv"

        if src_mode == "Upload CSV / Excel":
            up = st.file_uploader("Choose CSV or Excel (.xlsx/.xls) Bank Statement", type=["csv", "xlsx", "xls"])
            if up is not None:
                fname = up.name
                if up.name.lower().endswith(".csv"):
                    raw_df = pd.read_csv(up)
                    src_type = "CSV"
                else:
                    xl = pd.ExcelFile(up)
                    sheet = st.selectbox("Select Excel Sheet", xl.sheet_names)
                    raw_df = xl.parse(sheet)
                    src_type = "EXCEL"
        elif src_mode == "Upload Structured PDF (Fallback)":
            up_pdf = st.file_uploader("Upload Bank Statement PDF", type=["pdf"])
            if up_pdf is not None:
                fname = up_pdf.name
                src_type = "PDF"
                raw_df, msg = matching.extract_table_from_pdf_bytes(up_pdf.read())
                if raw_df.empty:
                    st.warning(msg)
                else:
                    st.info(msg)
        else:
            c_load, _ = st.columns([1, 2])
            if c_load.button("📋 Load Sample SBI CSV for Demo"):
                st.session_state["sample_csv_text"] = seed_data.get_sample_import_csv()
            pasted = st.text_area(
                "Paste CSV / Tab / Pipe-delimited statement lines",
                value=st.session_state.get("sample_csv_text", ""),
                height=160,
            )
            if pasted.strip():
                try:
                    raw_df = matching.parse_pasted_statement_text(pasted)
                    src_type = "MANUAL"
                except Exception as exc:
                    st.error(f"Could not parse pasted text: {exc}")

        if not raw_df.empty:
            st.markdown("##### 1. Raw Preview & Interactive Column Mapping")
            st.dataframe(raw_df.head(8), width="stretch", hide_index=True)

            cols = ["(None)"] + [str(c) for c in raw_df.columns]
            guess = matching.guess_column_mapping([str(c) for c in raw_df.columns])

            def idx_of(k: str) -> int:
                g = guess.get(k)
                return cols.index(g) if g in cols else 0

            m1, m2, m3, m4, m5 = st.columns(5)
            map_date = m1.selectbox("Txn Date *", cols, index=idx_of("txn_date"))
            map_narr = m2.selectbox("Narration / Particulars *", cols, index=idx_of("narration"))
            map_utr = m3.selectbox("UTR / Ref Column", cols, index=idx_of("utr_no"))
            map_chq = m4.selectbox("Cheque No Column", cols, index=idx_of("cheque_no"))
            map_bal = m5.selectbox("Balance Column", cols, index=idx_of("balance"))

            m6, m7, m8, m9 = st.columns(4)
            map_dr = m6.selectbox("Debit / Withdrawal", cols, index=idx_of("debit"))
            map_cr = m7.selectbox("Credit / Deposit", cols, index=idx_of("credit"))
            map_amt = m8.selectbox("Single Amount Col (if no Dr/Cr)", cols, index=idx_of("amount"))
            map_drcr = m9.selectbox("Dr/Cr Indicator Col", cols, index=idx_of("drcr"))

            mapping = {
                "txn_date": None if map_date == "(None)" else map_date,
                "value_date": None,
                "narration": None if map_narr == "(None)" else map_narr,
                "utr_no": None if map_utr == "(None)" else map_utr,
                "cheque_no": None if map_chq == "(None)" else map_chq,
                "debit": None if map_dr == "(None)" else map_dr,
                "credit": None if map_cr == "(None)" else map_cr,
                "amount": None if map_amt == "(None)" else map_amt,
                "drcr": None if map_drcr == "(None)" else map_drcr,
                "balance": None if map_bal == "(None)" else map_bal,
            }

            if mapping["txn_date"] and mapping["narration"]:
                try:
                    std_lines, std_errs = matching.standardise_dataframe(raw_df, mapping)
                    if std_errs:
                        st.error(f"{len(std_errs)} row(s) have unparseable dates — fix mapping or the source file.")
                        st.dataframe(pd.DataFrame(std_errs), hide_index=True)
                    st.markdown(f"##### 2. Standardised Preview ({len(std_lines)} valid rows)")
                    if std_lines:
                        st.dataframe(pd.DataFrame(std_lines).head(15), width="stretch", hide_index=True)
                        batch_label = st.text_input("Batch Name / विवरण", value=f"Import {fname} ({date.today().isoformat()})")
                        if st.button("✅ Import Standardised Statement & Run Matching", type="primary"):
                            bid, ins, skip = db.insert_bank_statement_batch(
                                db.DEFAULT_DB_PATH,
                                _active_fy(),
                                batch_label,
                                src_type,
                                fname,
                                std_lines,
                                user["username"],
                                user["role"],
                            )
                            matching.run_assisted_matching(db.DEFAULT_DB_PATH, _active_fy())
                            st.success(f"Batch #{bid} imported: {ins} new line(s), {skip} duplicate(s) skipped. Assisted Matching refreshed!")
                            st.rerun()
                except Exception as exc:
                    st.error(f"Mapping error: {exc}")

    with t_assist:
        st.subheader("UTR-First Assisted Matching Suggestions (सहायक मिलान सुझाव)")
        st.info(
            "**Strict Reconciliation Rule:** No uncertain or potential match is ever auto-finalised. "
            "Review the **Tier** (`EXACT`, `TOLERANCE`, `POTENTIAL`) and **Match Reason**, then explicitly **Confirm** or **Reject**."
        )
        c_run, c_tier = st.columns([1.2, 2])
        if c_run.button("🔄 Re-run Assisted Matching Engine", type="primary"):
            matching.run_assisted_matching(db.DEFAULT_DB_PATH, _active_fy())
            st.success("Assisted matching suggestions refreshed.")
            st.rerun()

        tier_filter = c_tier.multiselect("Filter Tiers", ["EXACT", "TOLERANCE", "POTENTIAL"], default=["EXACT", "TOLERANCE", "POTENTIAL"])

        suggested = db.list_matches(db.DEFAULT_DB_PATH, _active_fy(), statuses=["SUGGESTED"])
        grouped: Dict[str, List[Dict[str, Any]]] = {}
        for m in suggested:
            if m["match_tier"] in tier_filter:
                grouped.setdefault(m["match_group_id"], []).append(m)

        if not grouped:
            st.success("No pending match suggestions in the selected tier(s).")
        else:
            for gid, rows in grouped.items():
                first = rows[0]
                tier = first["match_tier"]
                badge_cls = "tier-exact" if tier == "EXACT" else ("tier-tol" if tier == "TOLERANCE" else "tier-pot")
                with st.container(border=True):
                    st.markdown(
                        f"<span class='{badge_cls}'>{tier}</span> &nbsp; **Group `{gid}`** | "
                        f"Confidence: **{first['confidence_score']:.0%}** | Net Diff: **{reports.format_inr(first['amount_diff'])}**",
                        unsafe_allow_html=True,
                    )
                    st.markdown(f"**Match Reason:** {first['match_reason']}")

                    col_cb, col_bk = st.columns(2)
                    seen_cb = set()
                    seen_bk = set()
                    with col_cb:
                        st.markdown("**Cashbook Side (रोकड़ बही):**")
                        for r in rows:
                            if r["cashbook_entry_id"] and r["cashbook_entry_id"] not in seen_cb:
                                seen_cb.add(r["cashbook_entry_id"])
                                st.write(
                                    f"- `{r['cb_voucher_no']}` ({r['cb_date']}) | {r['cb_txn_type']} | "
                                    f"Net **{reports.format_inr(r['cb_net'])}** (Gross {reports.format_inr(r['cb_gross'])}) | "
                                    f"UTR: `{r['cb_utr'] or '-'}` Chq: `{r['cb_cheque'] or '-'}`"
                                )
                                st.caption(f"  {r['cb_party']} — {r['cb_narration']}")
                    with col_bk:
                        st.markdown("**Bank Statement Side (बैंक विवरण):**")
                        for r in rows:
                            if r["bank_line_id"] and r["bank_line_id"] not in seen_bk:
                                seen_bk.add(r["bank_line_id"])
                                st.write(
                                    f"- `BK-{r['bank_line_id']}` ({r['bk_date']}) | {r['bk_direction']} | "
                                    f"Amt **{reports.format_inr(r['bk_amount'])}** | "
                                    f"UTR: `{r['bk_utr'] or '-'}` Chq: `{r['bk_cheque'] or '-'}`"
                                )
                                st.caption(f"  {r['bk_narration']}")

                    b1, b2, _ = st.columns([1, 1, 3])
                    if b1.button("✅ Confirm Match", key=f"conf_{gid}", type="primary"):
                        db.decide_match_group(db.DEFAULT_DB_PATH, _active_fy(), gid, "CONFIRMED", user["username"], user["role"])
                        st.success(f"Confirmed {gid}.")
                        st.rerun()
                    if b2.button("❌ Reject", key=f"rej_{gid}"):
                        db.decide_match_group(db.DEFAULT_DB_PATH, _active_fy(), gid, "REJECTED", user["username"], user["role"], "Rejected by staff")
                        st.warning(f"Rejected {gid}.")
                        st.rerun()

    with t_manual:
        st.subheader("Manual 1-to-1 or Many-to-Many Reconciliation Link")
        all_cb = db.list_cashbook_entries(db.DEFAULT_DB_PATH, _active_fy(), statuses=["APPROVED"], mode_column="BANK")
        all_bk = db.list_bank_lines(db.DEFAULT_DB_PATH, _active_fy())
        confirmed = db.list_matches(db.DEFAULT_DB_PATH, _active_fy(), statuses=["CONFIRMED"])
        conf_cb = {m["cashbook_entry_id"] for m in confirmed if m["cashbook_entry_id"]}
        conf_bk = {m["bank_line_id"] for m in confirmed if m["bank_line_id"]}

        un_cb = [c for c in all_cb if c["id"] not in conf_cb]
        un_bk = [b for b in all_bk if b["id"] not in conf_bk]

        if not un_cb or not un_bk:
            st.info("Need at least one unmatched approved Cashbook Bank entry and one unmatched Bank Statement line.")
        else:
            c1, c2 = st.columns(2)
            sel_cb = c1.multiselect(
                "Select Cashbook Entry/Entries",
                un_cb,
                format_func=lambda c: f"{c['voucher_no']} ({c['txn_date']}) | {c['txn_type']} {reports.format_inr(c['net_amount'])} | {c['narration'][:40]}",
            )
            sel_bk = c2.multiselect(
                "Select Bank Statement Line(s)",
                un_bk,
                format_func=lambda b: f"BK-{b['id']} ({b['txn_date']}) | {b['txn_direction']} {reports.format_inr(b['amount'])} | {b['narration'][:40]}",
            )
            man_reason = st.text_input("Reason / Verification Note", placeholder="e.g., Consolidated batch / TDS variance verified with challan")
            if sel_cb and sel_bk:
                cb_tot = sum(float(c["net_amount"]) for c in sel_cb)
                bk_tot = sum(float(b["amount"]) for b in sel_bk)
                st.caption(f"Selected Cashbook Net Total: {reports.format_inr(cb_tot)} | Selected Bank Total: {reports.format_inr(bk_tot)} | Diff: {reports.format_inr(cb_tot - bk_tot)}")
            if st.button("🔗 Confirm Manual Match", type="primary"):
                try:
                    gid = db.create_manual_match(
                        db.DEFAULT_DB_PATH,
                        _active_fy(),
                        [c["id"] for c in sel_cb],
                        [b["id"] for b in sel_bk],
                        man_reason,
                        user["username"],
                        user["role"],
                    )
                    st.success(f"Manual match {gid} confirmed!")
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))

    with t_view:
        st.subheader("Confirmed Reconciliation Matches & Imported Bank Lines")
        confirmed = db.list_matches(db.DEFAULT_DB_PATH, _active_fy(), statuses=["CONFIRMED"])
        if confirmed:
            df_c = pd.DataFrame(confirmed)[
                ["match_group_id", "match_tier", "cb_voucher_no", "cb_date", "cb_net", "bk_date", "bk_amount", "amount_diff", "match_reason", "confirmed_by"]
            ]
            st.dataframe(df_c, width="stretch", hide_index=True)
        bk_lines = db.list_bank_lines(db.DEFAULT_DB_PATH, _active_fy())
        with st.expander(f"All Imported Bank Statement Lines ({len(bk_lines)})"):
            if bk_lines:
                st.dataframe(pd.DataFrame(bk_lines)[["id", "txn_date", "narration", "utr_no", "cheque_no", "debit_amount", "credit_amount", "balance_amount"]], width="stretch", hide_index=True)


def page_brs_exceptions(user: Dict[str, Any]) -> None:
    st.header("⚠️ Exception Queue, Stale Cheques & BRS (अपवाद एवं बैंक समाधान विवरण)")

    c1, c2, c3 = st.columns([1.2, 1.2, 1.8])
    as_of_dt = c1.date_input("BRS As-of Date / समाधान दिनांक", value=TODAY).strftime("%Y-%m-%d")
    use_override = c2.checkbox("Override Bank Closing Balance?", value=False)
    override_val = c3.number_input("Manual Bank Statement Closing (₹)", min_value=0.0, value=0.0, step=1000.0, disabled=not use_override)

    brs = reports.generate_brs(
        db.DEFAULT_DB_PATH,
        fy_label=_active_fy(),
        as_of_date=as_of_dt,
        bank_closing_override=override_val if use_override else None,
    )
    exceptions = matching.build_exception_queue(db.DEFAULT_DB_PATH, fy_label=_active_fy(), as_of_date=as_of_dt)

    tab_brs, tab_exc = st.tabs(
        [
            "📑 Bank Reconciliation Statement (BRS)",
            f"🚨 Exception Queue & Stale Cheques ({len([e for e in exceptions if e['resolution_status'] == 'OPEN'])} Open)",
        ]
    )

    with tab_brs:
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Cashbook Bank Balance", reports.format_inr(brs["cashbook_bank_balance"]))
        m2.metric("Computed Reconciled Balance", reports.format_inr(brs["reconciled_bank_balance"]))
        m3.metric("Actual Bank Statement Balance", reports.format_inr(brs["actual_bank_balance"]))
        m4.metric("Unresolved Difference", reports.format_inr(brs["unresolved_difference"]))

        st.caption(f"Bank Balance Source: {brs['bank_balance_source']} | Matched CB Entries: {brs['counts']['matched_cb_bank']}/{brs['counts']['total_cb_bank']} | Stale Cheques (>90d): {brs['counts']['stale_cheques_count']}")

        df_brs = pd.DataFrame(brs["summary_lines"])
        st.dataframe(df_brs, width="stretch", hide_index=True)

        # Detailed Schedules
        det = brs["details"]
        d1, d2 = st.columns(2)
        with d1:
            with st.expander(f"🔴 Stale Cheques >90 Days ({len(det['stale_cheques'])})", expanded=bool(det["stale_cheques"])):
                if det["stale_cheques"]:
                    st.dataframe(pd.DataFrame(det["stale_cheques"]), width="stretch", hide_index=True)
                else:
                    st.caption("None.")
            with st.expander(f"🕒 Unpresented Cheques <=90 Days ({len(det['unpresented_cheques'])})"):
                if det["unpresented_cheques"]:
                    st.dataframe(pd.DataFrame(det["unpresented_cheques"]), width="stretch", hide_index=True)
                else:
                    st.caption("None.")
            with st.expander(f"📥 Uncredited Cashbook Receipts ({len(det['uncredited_cb_receipts'])})"):
                if det["uncredited_cb_receipts"]:
                    st.dataframe(pd.DataFrame(det["uncredited_cb_receipts"]), width="stretch", hide_index=True)
                else:
                    st.caption("None.")
        with d2:
            with st.expander(f"💸 Unrecorded Bank Charges ({len(det['unrecorded_bank_charges'])})", expanded=bool(det["unrecorded_bank_charges"])):
                if det["unrecorded_bank_charges"]:
                    st.dataframe(pd.DataFrame(det["unrecorded_bank_charges"]), width="stretch", hide_index=True)
                else:
                    st.caption("None.")
            with st.expander(f"💰 Unrecorded Bank Interest ({len(det['unrecorded_bank_interest'])})", expanded=bool(det["unrecorded_bank_interest"])):
                if det["unrecorded_bank_interest"]:
                    st.dataframe(pd.DataFrame(det["unrecorded_bank_interest"]), width="stretch", hide_index=True)
                else:
                    st.caption("None.")
            with st.expander(f"⚖️ Confirmed Match Variances ({len(det['confirmed_variances'])})"):
                if det["confirmed_variances"]:
                    st.dataframe(pd.DataFrame(det["confirmed_variances"]), width="stretch", hide_index=True)
                else:
                    st.caption("None.")

        df_exc = pd.DataFrame(exceptions) if exceptions else pd.DataFrame([{"Info": "No exceptions"}])
        b1, b2, b3, b4 = st.columns(4)
        b1.download_button(
            "⬇️ BRS CSV",
            data=reports.dataframe_to_csv_bytes(df_brs),
            file_name=f"khagaria_brs_{as_of_dt}.csv",
            mime="text/csv",
        )
        b2.download_button(
            "⬇️ BRS + Exceptions Excel (.xlsx)",
            data=reports.build_excel_workbook_bytes(
                {"BRS Summary": df_brs, "Exceptions": df_exc},
                f"Bank Reconciliation Statement (As of {as_of_dt})",
            ),
            file_name=f"khagaria_brs_{as_of_dt}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        b3.download_button(
            "📄 Printable BRS PDF",
            data=reports.build_brs_pdf_bytes(brs, exceptions),
            file_name=f"khagaria_brs_{as_of_dt}.pdf",
            mime="application/pdf",
        )
        b4.download_button(
            "🖨️ Printable BRS HTML",
            data=reports.build_printable_html_report(
                "Bank Reconciliation Statement (BRS) / बैंक समाधान विवरण",
                f"As of Date: {as_of_dt} | Bank: {brs['bank_name']} (A/c: {brs['bank_account_no']})",
                df_brs,
                [
                    ("Cashbook Bank Balance", reports.format_inr(brs["cashbook_bank_balance"])),
                    ("Reconciled Balance", reports.format_inr(brs["reconciled_bank_balance"])),
                    ("Bank Statement Balance", reports.format_inr(brs["actual_bank_balance"])),
                    ("Unresolved Difference", reports.format_inr(brs["unresolved_difference"])),
                ],
            ).encode("utf-8"),
            file_name=f"khagaria_brs_{as_of_dt}.html",
            mime="text/html",
        )

    with tab_exc:
        st.subheader("Exception Queue & Actionable Resolution (अपवाद प्रबंधन)")
        all_types = sorted({e["exception_type"] for e in exceptions})
        f1, f2 = st.columns(2)
        sel_types = f1.multiselect("Filter Exception Types", all_types, default=all_types)
        show_resolved = f2.checkbox("Show Resolved / Reviewed Items", value=True)

        vis_exc = [
            e
            for e in exceptions
            if e["exception_type"] in sel_types and (show_resolved or e["resolution_status"] == "OPEN")
        ]

        if vis_exc:
            df_e_show = pd.DataFrame(vis_exc)[
                ["exception_type", "severity", "source", "txn_date", "ref_no", "particulars", "amount", "details", "resolution_status", "resolution_notes"]
            ]
            st.dataframe(df_e_show, width="stretch", hide_index=True)

            e_dl1, e_dl2 = st.columns(2)
            e_dl1.download_button(
                "⬇️ Download Exceptions CSV",
                data=reports.dataframe_to_csv_bytes(df_e_show),
                file_name=f"khagaria_exceptions_{as_of_dt}.csv",
                mime="text/csv",
            )
            e_dl2.download_button(
                "⬇️ Download Exceptions Excel (.xlsx)",
                data=reports.build_excel_workbook_bytes({"Exceptions Report": df_e_show}, f"Exceptions Report ({as_of_dt})"),
                file_name=f"khagaria_exceptions_{as_of_dt}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )

            st.markdown("#### Quick Exception Actions")
            for idx, ex in enumerate(vis_exc):
                if ex["resolution_status"] != "OPEN":
                    continue
                with st.container(border=True):
                    st.markdown(f"**[{ex['severity']}] {ex['exception_type']}** | Date: `{ex['txn_date']}` | Amount: **{reports.format_inr(ex['amount'])}** | Ref: `{ex['ref_no']}`")
                    st.write(ex["details"])
                    c_btn1, c_btn2, c_note = st.columns([1.4, 1.2, 2.4])
                    note_val = c_note.text_input("Resolution Note", key=f"ex_note_{idx}", placeholder="Action note...")

                    # 1-click Draft Cashbook Entry for Unrecorded Bank Charges or Interest
                    if ex["exception_type"] in ("UNRECORDED_BANK_CHARGE", "UNRECORDED_BANK_INTEREST"):
                        is_int = ex["exception_type"] == "UNRECORDED_BANK_INTEREST"
                        if c_btn1.button("📝 Create Draft Cashbook Voucher", key=f"ex_cb_{idx}", type="primary"):
                            try:
                                vno = f"VCH-BK-{ex['raw_id']:03d}"
                                new_cb_id = db.create_cashbook_entry(
                                    db.DEFAULT_DB_PATH,
                                    {
                                        "fy_label": _active_fy(),
                                        "txn_date": ex["txn_date"],
                                        "voucher_no": vno,
                                        "account_head": db.ACCOUNT_HEADS[0],
                                        "fund_source": db.FUND_SOURCES[5],
                                        "narration": f"Auto-drafted from Bank Statement: {ex['particulars']}",
                                        "txn_type": "RECEIPT" if is_int else "PAYMENT",
                                        "mode_column": "BANK",
                                        "payment_submode": "BANK_INTEREST" if is_int else "BANK_CHARGE",
                                        "party_name": "State Bank of India, Khagaria",
                                        "utr_no": ex["ref_no"],
                                        "cheque_no": "",
                                        "gross_amount": ex["amount"],
                                        "tds_amount": 0.0,
                                        "gst_tds_amount": 0.0,
                                        "security_deposit": 0.0,
                                        "other_deductions": 0.0,
                                        "doc_ref": f"BK-LINE-{ex['raw_id']}",
                                    },
                                    actor_username=user["username"],
                                    actor_role=user["role"],
                                    submit_immediately=True,
                                )
                                db.resolve_exception(
                                    db.DEFAULT_DB_PATH,
                                    _active_fy(),
                                    ex["item_key"],
                                    ex["exception_type"],
                                    f"DRAFTED_VOUCHER #{new_cb_id}",
                                    note_val or f"Created {vno} for Checker approval",
                                    user["username"],
                                    user["role"],
                                )
                                st.success(f"Created Cashbook entry #{new_cb_id} ({vno}) & submitted for approval!")
                                st.rerun()
                            except Exception as exc_err:
                                st.error(str(exc_err))
                    else:
                        if c_btn1.button("✔️ Mark Reviewed / Follow-up", key=f"ex_rev_{idx}"):
                            db.resolve_exception(
                                db.DEFAULT_DB_PATH,
                                _active_fy(),
                                ex["item_key"],
                                ex["exception_type"],
                                "REVIEWED",
                                note_val or "Reviewed by staff",
                                user["username"],
                                user["role"],
                            )
                            st.success("Marked reviewed.")
                            st.rerun()

                    if c_btn2.button("🚫 Dismiss / Non-Issue", key=f"ex_dis_{idx}"):
                        db.resolve_exception(
                            db.DEFAULT_DB_PATH,
                            _active_fy(),
                            ex["item_key"],
                            ex["exception_type"],
                            "DISMISSED",
                            note_val or "Verified non-issue",
                            user["username"],
                            user["role"],
                        )
                        st.info("Exception dismissed with audit log.")
                        st.rerun()
        else:
            st.success("No exceptions match the selected filter.")



def page_first_run_setup(user: Dict[str, Any]) -> None:
    """Production first-run: Admin enters office/bank/FY/opening balances."""
    st.header(f"🏁 {tr.t('first_run_title')}")
    st.info("No financial year is configured yet. Complete this setup to begin using the cashbook.")
    if user["role"] != "ADMIN":
        st.warning("Only Admin can complete first-run setup. Please sign in as admin.")
        return
    with st.form("first_run_form"):
        office = st.text_input(tr.t("office_name"), value="District Administration, Khagaria")
        bank = st.text_input(tr.t("bank_name"), value="State Bank of India")
        acct = st.text_input(tr.t("account_no"), value="")
        ifsc = st.text_input(tr.t("ifsc"), value="")
        fy = st.text_input(tr.t("fy_selector"), value="2026-27", help="Format YYYY-YY e.g. 2026-27")
        oc = st.number_input(tr.t("opening_cash"), min_value=0.0, value=0.0, step=100.0)
        ob = st.number_input(tr.t("opening_bank"), min_value=0.0, value=0.0, step=100.0)
        submitted = st.form_submit_button(tr.t("save_setup"), type="primary")
        if submitted:
            try:
                db.create_fy_config(
                    db.DEFAULT_DB_PATH, fy.strip(), oc, ob, bank, acct, ifsc, office,
                    user["username"], user["role"], approve=False,
                )
                st.session_state["fy_label"] = fy.strip()
                st.success("Office setup saved. Opening balances are pending AO/Admin approval.")
                st.rerun()
            except Exception as exc:
                st.error(str(exc))


def page_admin(user: Dict[str, Any]) -> None:
    st.header(f"🛡️ {tr.t('nav_admin')}")
    st.caption(tr.t("help_admin"))
    tabs = ["📋 Audit Log", "🔑 " + tr.t("change_password")]
    if user["role"] == "ADMIN":
        tabs += ["👥 " + tr.t("nav_users"), "💾 Backup & Restore", "📅 " + tr.t("new_fy")]
        if config.is_demo():
            tabs.append("🔄 Demo Reset")
    tab_objs = st.tabs(tabs)

    with tab_objs[0]:
        st.subheader("Immutable Audit Trail")
        logs = db.list_audit_logs(db.DEFAULT_DB_PATH, limit=300)
        if logs:
            df_log = pd.DataFrame(logs)
            st.dataframe(
                df_log[["id", "event_time", "actor_username", "actor_role", "action", "table_name", "record_id", "summary"]],
                width="stretch", hide_index=True,
            )
        else:
            st.info("No audit events yet.")

    with tab_objs[1]:
        with st.form("change_pw_form"):
            old_pw = st.text_input(tr.t("old_password"), type="password")
            new_pw = st.text_input(tr.t("new_password"), type="password")
            new_pw2 = st.text_input("Confirm new password", type="password")
            if st.form_submit_button(tr.t("change_password"), type="primary"):
                if new_pw != new_pw2:
                    st.error("New passwords do not match.")
                else:
                    try:
                        db.change_own_password(db.DEFAULT_DB_PATH, user["username"], old_pw, new_pw)
                        st.success("Password changed.")
                    except Exception as exc:
                        st.error(str(exc))

    if user["role"] != "ADMIN":
        return

    with tab_objs[2]:
        st.subheader(tr.t("nav_users"))
        users = db.list_users(db.DEFAULT_DB_PATH, include_inactive=True)
        st.dataframe(pd.DataFrame(users), width="stretch", hide_index=True)
        with st.form("create_user_form"):
            st.markdown(f"**{tr.t('create_user')}**")
            cu_user = st.text_input("Username")
            cu_name = st.text_input("Full name")
            cu_role = st.selectbox("Role", ["CLERK", "ACCOUNTS_OFFICER", "ADMIN"])
            cu_desig = st.text_input("Designation")
            cu_pw = st.text_input("Password (8+)", type="password")
            if st.form_submit_button(tr.t("create_user"), type="primary"):
                try:
                    db.admin_create_user(db.DEFAULT_DB_PATH, cu_user, cu_name, cu_role, cu_desig, cu_pw, user["username"], user["role"])
                    st.success(f"Created user {cu_user}")
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))
        st.markdown("**Activate / Deactivate / Reset password**")
        unames = [u["username"] for u in users]
        if unames:
            target = st.selectbox("User", unames)
            c1, c2, c3 = st.columns(3)
            if c1.button("Activate"):
                try:
                    db.set_user_active(db.DEFAULT_DB_PATH, target, True, user["username"], user["role"])
                    st.success("Activated"); st.rerun()
                except Exception as exc:
                    st.error(str(exc))
            if c2.button("Deactivate"):
                try:
                    db.set_user_active(db.DEFAULT_DB_PATH, target, False, user["username"], user["role"])
                    st.success("Deactivated"); st.rerun()
                except Exception as exc:
                    st.error(str(exc))
            rp = c3.text_input("New password for reset", type="password")
            if st.button("Reset password"):
                try:
                    db.admin_reset_password(db.DEFAULT_DB_PATH, target, rp, user["username"], user["role"])
                    st.success("Password reset")
                except Exception as exc:
                    st.error(str(exc))

    with tab_objs[3]:
        st.subheader("Backup & Restore")
        if st.button(tr.t("download_backup"), type="primary"):
            tmp = Path(tempfile.mkdtemp()) / "khagaria_cashbook_backup.db"
            db.backup_database(db.DEFAULT_DB_PATH, tmp)
            st.download_button("Save backup file", data=tmp.read_bytes(), file_name=tmp.name, mime="application/octet-stream")
        if st.button(tr.t("export_excel")):
            sheets = {
                "cashbook": pd.DataFrame(db.list_cashbook_entries(db.DEFAULT_DB_PATH, fy_label=_active_fy())),
                "allotments": pd.DataFrame(db.list_allotments(db.DEFAULT_DB_PATH, fy_label=_active_fy())),
                "advances": pd.DataFrame(db.list_advances_with_ageing(db.DEFAULT_DB_PATH, fy_label=_active_fy())),
                "bank_lines": pd.DataFrame(db.list_bank_lines(db.DEFAULT_DB_PATH, fy_label=_active_fy())),
                "audit": pd.DataFrame(db.list_audit_logs(db.DEFAULT_DB_PATH, limit=5000)),
            }
            xbytes = reports.build_excel_workbook_bytes(sheets, f"Cashbook {_active_fy()}")
            st.download_button("Download Excel", data=xbytes, file_name=f"cashbook_export_{_active_fy()}.xlsx",
                               mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        st.divider()
        up = st.file_uploader("Upload backup .db to restore", type=["db", "sqlite"])
        confirm = st.checkbox(tr.t("confirm_restore"), value=False)
        if st.button(tr.t("restore_backup"), type="primary", disabled=not (up and confirm)):
            try:
                tmp = Path(tempfile.mkdtemp()) / "uploaded.db"
                tmp.write_bytes(up.read())
                ok, msg = db.validate_cashbook_db(tmp)
                if not ok:
                    st.error(msg)
                else:
                    db.restore_database(tmp, db.DEFAULT_DB_PATH, user["username"], user["role"])
                    st.session_state.pop("current_user", None)
                    st.success("Database restored. Please sign in again.")
                    st.rerun()
            except Exception as exc:
                st.error(str(exc))

    with tab_objs[4]:
        st.subheader(tr.t("new_fy"))
        st.caption("Creates the next FY, carries closing balances as unapproved opening balances, and carries unsettled advances. Old FY stays viewable.")
        if st.button(tr.t("new_fy") + " now", type="primary"):
            try:
                new_fy = db.rollover_financial_year(db.DEFAULT_DB_PATH, _active_fy(), user["username"], user["role"])
                st.session_state["fy_label"] = new_fy
                st.success(f"Opened {new_fy}. Opening balances need AO/Admin approval.")
                st.rerun()
            except Exception as exc:
                st.error(str(exc))

    if config.is_demo() and len(tab_objs) > 5:
        with tab_objs[5]:
            st.subheader("One-Click Reset / Re-Seed (Demo only)")
            confirm_reset = st.checkbox("Yes, reset database and re-seed demo dataset", value=False)
            if st.button("Reset & Re-Seed Demo Data", type="primary", disabled=not confirm_reset):
                seed_data.reset_and_seed(db.DEFAULT_DB_PATH)
                st.session_state.pop("current_user", None)
                st.success("Database reset and freshly seeded!")
                st.rerun()


def main() -> None:
    res = render_login_sidebar()
    if res is None:
        st.markdown(
            """
            <div class="khagaria-banner">
                <h2>Smart e-Cashbook & Automated Bank Reconciliation System — District Administration, Khagaria</h2>
                <p>स्मार्ट ई-रोकड़ बही एवं स्वचालित बैंक समाधान प्रणाली — जिला प्रशासन, खगड़िया</p>
            </div>
            """,
            unsafe_allow_html=True,
        )
        st.info("Please sign in from the left sidebar.")
        return

    user, nav = res

    if not db.is_setup_complete(db.DEFAULT_DB_PATH):
        page_first_run_setup(user)
        return

    render_banner(user)

    if "Dashboard" in nav or "डैशबोर्ड" in nav:
        page_dashboard(user)
    elif "Cashbook" in nav or "रोकड़" in nav:
        page_cashbook(user)
    elif "Periods" in nav or "आवंटन" in nav or "Opening" in nav:
        page_periods_allotments(user)
    elif "Advances" in nav or "अग्रिम" in nav:
        page_advances(user)
    elif "Bank" in nav or "बैंक" in nav:
        page_bank_matching(user)
    elif "Exceptions" in nav or "BRS" in nav:
        page_brs_exceptions(user)
    else:
        page_admin(user)


if __name__ == "__main__":
    main()
