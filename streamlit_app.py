import base64
import re
from datetime import datetime

import gspread
import pandas as pd
import plotly.express as px
import streamlit as st
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from google.oauth2.service_account import Credentials

# -------------------------------------------------
# 1. PAGE CONFIG & APP PASSWORD ("1234" DEFAULT)
# -------------------------------------------------
st.set_page_config(
    page_title="Narpavi Money Tracker",
    page_icon="💰",
    layout="wide",
    initial_sidebar_state="expanded",
)

APP_PASSWORD = str(st.secrets.get("APP_PASSWORD", "1234")).strip()

if "authenticated" not in st.session_state:
    st.session_state.authenticated = False

if not st.session_state.authenticated:
    st.markdown(
        """
        <div style="background:#facc15;padding:14px;border-radius:8px;margin-bottom:16px;"></div>
        """,
        unsafe_allow_html=True,
    )
    st.markdown("## 🔒 Narpavi Money Tracker - Login")
    entered_pin = st.text_input(
        "Enter App PIN / Password",
        type="password",
        placeholder="Enter 1234",
    )
    if st.button("Unlock App", type="primary"):
        if entered_pin.strip() == APP_PASSWORD:
            st.session_state.authenticated = True
            st.rerun()
        else:
            st.error("Invalid PIN / Password. Try 1234.")
    st.stop()


# -------------------------------------------------
# 2. CLEAN PEM PRIVATE KEY & GOOGLE SHEETS CLIENT
# -------------------------------------------------
def normalize_pem_key(raw_key: str) -> str:
    """Cleans base64 body of PEM private key so invalid symbols never break loading."""
    if not raw_key:
        raise ValueError("private_key is empty in Streamlit Secrets.")

    key = str(raw_key).strip().strip('"').strip("'")
    key = key.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\r\n", "\n").replace("\r", "\n")

    begin_tag = "-----BEGIN PRIVATE KEY-----"
    end_tag = "-----END PRIVATE KEY-----"

    if begin_tag in key and end_tag in key:
        body = key.split(begin_tag, 1)[1].split(end_tag, 1)[0]
    else:
        body = key.replace(begin_tag, "").replace(end_tag, "")

    # Keep only valid base64 characters (A-Z, a-z, 0-9, +, /, =)
    b64_clean = re.sub(r"[^A-Za-z0-9+/=]", "", body)
    # Fix padding if needed
    rem = len(b64_clean) % 4
    if rem:
        b64_clean += "=" * (4 - rem)

    # Validate decode once to give clear message if key itself was truncated
    try:
        base64.b64decode(b64_clean, validate=True)
    except Exception as exc:
        raise ValueError(
            "Your private_key in Streamlit Secrets looks incomplete/corrupted. "
            "Please paste the complete 'private_key' from your downloaded JSON file."
        ) from exc

    wrapped_body = "\n".join(b64_clean[i : i + 64] for i in range(0, len(b64_clean), 64))
    return f"{begin_tag}\n{wrapped_body}\n{end_tag}\n"


@st.cache_resource
def get_gsheet_client():
    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    raw_sa = st.secrets["gcp_service_account"]
    creds_dict = dict(raw_sa)
    if "private_key" in creds_dict:
        creds_dict["private_key"] = normalize_pem_key(creds_dict["private_key"])

    creds = Credentials.from_service_account_info(creds_dict, scopes=scopes)
    return gspread.authorize(creds)


def get_sheet_id() -> str:
    if "SHEET_ID" in st.secrets and str(st.secrets["SHEET_ID"]).strip():
        return str(st.secrets["SHEET_ID"]).strip()
    if "sheet_id" in st.secrets and str(st.secrets["sheet_id"]).strip():
        return str(st.secrets["sheet_id"]).strip()
    raise KeyError("SHEET_ID")


def read_worksheet_df(spreadsheet, title: str) -> pd.DataFrame:
    try:
        ws = spreadsheet.worksheet(title)
        records = ws.get_all_records()
        return pd.DataFrame(records)
    except gspread.WorksheetNotFound:
        return pd.DataFrame()


@st.cache_data(ttl=60)
def load_all_data():
    client = get_gsheet_client()
    sh = client.open_by_key(get_sheet_id())

    txns_df = read_worksheet_df(sh, "Transactions")
    cats_df = read_worksheet_df(sh, "Categories")
    accts_df = read_worksheet_df(sh, "Accounts")
    budgets_df = read_worksheet_df(sh, "Budgets")
    rems_df = read_worksheet_df(sh, "Reminders")

    if not txns_df.empty:
        for col in ["Date", "date"]:
            if col in txns_df.columns:
                txns_df["Date"] = pd.to_datetime(txns_df[col], errors="coerce")
                break
        for amt_col in ["Amount", "amount"]:
            if amt_col in txns_df.columns:
                txns_df["Amount"] = (
                    txns_df[amt_col]
                    .astype(str)
                    .str.replace(",", "", regex=False)
                    .str.replace("₹", "", regex=False)
                    .str.strip()
                )
                txns_df["Amount"] = pd.to_numeric(txns_df["Amount"], errors="coerce").fillna(0.0)
                break

    return txns_df, cats_df, accts_df, budgets_df, rems_df


# -------------------------------------------------
# 3. LOAD DATA & SIDEBAR CONTROLS
# -------------------------------------------------
try:
    txns_df, cats_df, accts_df, budgets_df, rems_df = load_all_data()
except Exception as e:
    st.error(f"Connection / Data Load Error: {e}")
    st.stop()

with st.sidebar:
    st.markdown("### 💰 Narpavi Money Tracker")
    if st.button("🔄 Refresh Data"):
        st.cache_data.clear()
        st.rerun()
    if st.button("🔒 Lock App"):
        st.session_state.authenticated = False
        st.rerun()

    st.divider()
    st.markdown("#### Filters")

    filtered_df = txns_df.copy()
    if not filtered_df.empty:
        if "Type" in filtered_df.columns:
            types = sorted(filtered_df["Type"].dropna().astype(str).unique().tolist())
            selected_types = st.multiselect("Type", types, default=types)
            if selected_types:
                filtered_df = filtered_df[filtered_df["Type"].astype(str).isin(selected_types)]

        if "Cashbook" in filtered_df.columns:
            books = sorted(filtered_df["Cashbook"].dropna().astype(str).unique().tolist())
            selected_books = st.multiselect("Cashbook", books, default=books)
            if selected_books:
                filtered_df = filtered_df[filtered_df["Cashbook"].astype(str).isin(selected_books)]

        if "Date" in filtered_df.columns and filtered_df["Date"].notna().any():
            min_d = filtered_df["Date"].min().date()
            max_d = filtered_df["Date"].max().date()
            date_range = st.date_input("Date Range", value=(min_d, max_d), min_value=min_d, max_value=max_d)
            if isinstance(date_range, tuple) and len(date_range) == 2:
                start_d, end_d = date_range
                filtered_df = filtered_df[
                    (filtered_df["Date"].dt.date >= start_d) & (filtered_df["Date"].dt.date <= end_d)
                ]


# -------------------------------------------------
# 4. MAIN DASHBOARD KPIs & ADD TRANSACTION
# -------------------------------------------------
st.markdown(
    """
    <div style="background:linear-gradient(90deg,#facc15,#fde047);padding:14px 20px;border-radius:10px;margin-bottom:18px;">
        <h2 style="margin:0;color:#111827;">💰 Narpavi Money Tracker</h2>
    </div>
    """,
    unsafe_allow_html=True,
)

total_income = 0.0
total_expense = 0.0

if not filtered_df.empty and "Amount" in filtered_df.columns and "Type" in filtered_df.columns:
    total_income = filtered_df.loc[
        filtered_df["Type"].astype(str).str.lower() == "income", "Amount"
    ].sum()
    total_expense = filtered_df.loc[
        filtered_df["Type"].astype(str).str.lower() == "expense", "Amount"
    ].sum()

net_balance = total_income - total_expense

c1, c2, c3 = st.columns(3)
c1.metric("Total Income", f"₹ {total_income:,.2f}")
c2.metric("Total Expense", f"₹ {total_expense:,.2f}")
c3.metric("Net Balance", f"₹ {net_balance:,.2f}")

st.divider()

with st.expander("➕ Add New Transaction", expanded=False):
    with st.form("add_txn_form", clear_on_submit=True):
        f1, f2, f3 = st.columns(3)
        txn_date = f1.date_input("Date", value=datetime.today().date())
        txn_type = f2.selectbox("Type", ["Expense", "Income", "Transfer"])

        cat_options = []
        if not cats_df.empty and "Category" in cats_df.columns:
            cat_options = sorted(cats_df["Category"].dropna().astype(str).unique().tolist())
        txn_category = f3.selectbox(
            "Category",
            cat_options if cat_options else ["EB bill", "Petrol", "Grocery", "Salary", "Rent", "Other"],
        )

        f4, f5, f6 = st.columns(3)
        txn_amount = f4.number_input("Amount", min_value=0.0, step=10.0, format="%.2f")

        book_options = []
        if not accts_df.empty and "Cashbook" in accts_df.columns:
            book_options = sorted(accts_df["Cashbook"].dropna().astype(str).unique().tolist())
        txn_cashbook = f5.selectbox(
            "Cashbook",
            book_options if book_options else ["Personal Cashbook"],
        )
        txn_created_by = f6.text_input("Created By", value="Ganesh Kumar")
        txn_notes = st.text_input("Notes / Description", placeholder="Optional notes")

        submitted = st.form_submit_button("Save to Google Sheet", type="primary")
        if submitted:
            if txn_amount <= 0:
                st.warning("Please enter an amount greater than 0.")
            else:
                try:
                    client = get_gsheet_client()
                    ws = client.open_by_key(get_sheet_id()).worksheet("Transactions")
                    existing_rows = len(ws.get_all_values())
                    new_txn_id = f"TXN-{1000 + max(existing_rows, 1)}"
                    row = [
                        new_txn_id,
                        txn_date.strftime("%Y-%m-%d"),
                        txn_type,
                        txn_category,
                        txn_amount,
                        txn_notes,
                        txn_cashbook,
                        "",
                        txn_created_by,
                    ]
                    ws.append_row(row, value_input_option="USER_ENTERED")
                    st.cache_data.clear()
                    st.success(f"Saved {new_txn_id} to Google Sheet!")
                    st.rerun()
                except Exception as save_err:
                    st.error(f"Could not save transaction: {save_err}")


# -------------------------------------------------
# 5. CHARTS & RECENT TRANSACTIONS
# -------------------------------------------------
tab_overview, tab_table, tab_calendar = st.tabs(
    ["📊 Charts & Summary", "📋 Transactions Table", "📅 Daily Summary"]
)

with tab_overview:
    if filtered_df.empty:
        st.info("No transactions match the current filter.")
    else:
        ch1, ch2 = st.columns(2)
        exp_df = filtered_df[filtered_df.get("Type", pd.Series(dtype=str)).astype(str).str.lower() == "expense"]
        if not exp_df.empty and "Category" in exp_df.columns and "Amount" in exp_df.columns:
            cat_group = exp_df.groupby("Category", as_index=False)["Amount"].sum()
            fig_pie = px.pie(cat_group, values="Amount", names="Category", title="Expense by Category")
            ch1.plotly_chart(fig_pie, use_container_width=True)
        else:
            ch1.info("No expense data available for chart.")

        if "Date" in filtered_df.columns and "Amount" in filtered_df.columns:
            daily_group = (
                filtered_df.dropna(subset=["Date"])
                .groupby(filtered_df["Date"].dt.date, as_index=False)["Amount"]
                .sum()
                .rename(columns={"Date": "Day"})
            )
            if not daily_group.empty:
                fig_bar = px.bar(daily_group, x="Day", y="Amount", title="Daily Transaction Trend")
                ch2.plotly_chart(fig_bar, use_container_width=True)
            else:
                ch2.info("No valid dates available for daily trend.")

with tab_table:
    if filtered_df.empty:
        st.info("No records found.")
    else:
        display_df = filtered_df.copy()
        if "Date" in display_df.columns:
            display_df["Date"] = display_df["Date"].dt.strftime("%Y-%m-%d")
        st.dataframe(display_df, use_container_width=True, hide_index=True)

with tab_calendar:
    if filtered_df.empty or "Date" not in filtered_df.columns or "Amount" not in filtered_df.columns:
        st.info("No date-wise data available.")
    else:
        cal_df = filtered_df.dropna(subset=["Date"]).copy()
        cal_df["Day"] = cal_df["Date"].dt.strftime("%Y-%m-%d")
        pivot_cols = ["Day", "Type", "Amount"] if "Type" in cal_df.columns else ["Day", "Amount"]
        summary_df = cal_df[pivot_cols].groupby([c for c in pivot_cols if c != "Amount"], as_index=False)["Amount"].sum()
        st.dataframe(summary_df.sort_values("Day", ascending=False), use_container_width=True, hide_index=True)
