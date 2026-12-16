import base64
import re
from datetime import date, datetime

import gspread
import pandas as pd
import plotly.express as px
import streamlit as st
from google.oauth2.service_account import Credentials

# -------------------------------------------------
# 1. PAGE CONFIG & APP PASSWORD ("1234" DEFAULT)
# -------------------------------------------------
st.set_page_config(
    page_title="Narpavi Money & Life Tracker",
    page_icon="💰",
    layout="wide",
    initial_sidebar_state="collapsed",
)

APP_PASSWORD = str(st.secrets.get("APP_PASSWORD", "1234")).strip()

if "authenticated" not in st.session_state:
    st.session_state.authenticated = False

if not st.session_state.authenticated:
    st.markdown(
        """
        <div style="background:linear-gradient(90deg,#f59e0b,#facc15,#10b981);padding:16px 20px;border-radius:14px;margin-bottom:16px;">
            <h2 style="margin:0;color:#0f172a;">🔐 Narpavi Money & Life Tracker</h2>
            <p style="margin:4px 0 0 0;color:#1e293b;font-weight:500;">Mobile & Laptop Lifetime-Free Finance, Reminders, Health & Projects Hub</p>
        </div>
        """,
        unsafe_allow_html=True,
    )
    entered_pin = st.text_input("Enter App PIN / Password", type="password", placeholder="Enter 1234")
    if st.button("Unlock App", type="primary"):
        if entered_pin.strip() == APP_PASSWORD:
            st.session_state.authenticated = True
            st.rerun()
        else:
            st.error("Invalid PIN / Password. Try 1234.")
    st.stop()


# -------------------------------------------------
# 2. PEM KEY NORMALIZER & CACHED GOOGLE SHEETS CLIENT
# -------------------------------------------------
def normalize_pem_key(raw_key: str) -> str:
    if not raw_key:
        raise ValueError("private_key is empty in Streamlit Secrets.")

    key = str(raw_key).strip().strip('"').strip("'")
    key = (
        key.replace("\\r\\n", "\n")
        .replace("\\n", "\n")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
    )

    begin_tag = "-----BEGIN PRIVATE KEY-----"
    end_tag = "-----END PRIVATE KEY-----"

    if begin_tag in key and end_tag in key:
        body = key.split(begin_tag, 1)[1].split(end_tag, 1)[0]
    else:
        body = key.replace(begin_tag, "").replace(end_tag, "")

    b64_clean = re.sub(r"[^A-Za-z0-9+/=]", "", body)
    rem = len(b64_clean) % 4
    if rem:
        b64_clean += "=" * (4 - rem)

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


@st.cache_resource
def get_spreadsheet():
    sheet_id = None
    for k in ["SHEET_ID", "sheet_id"]:
        if k in st.secrets and str(st.secrets[k]).strip():
            sheet_id = str(st.secrets[k]).strip()
            break
    if not sheet_id:
        raise KeyError("SHEET_ID")
    return get_gsheet_client().open_by_key(sheet_id)


def clean_currency_series(series: pd.Series) -> pd.Series:
    cleaned = (
        series.astype(str)
        .str.replace("₹", "", regex=False)
        .str.replace(",", "", regex=False)
        .str.replace("%", "", regex=False)
        .str.strip()
    )
    return pd.to_numeric(cleaned, errors="coerce").fillna(0.0)


def read_worksheet_df(spreadsheet, title: str) -> pd.DataFrame:
    try:
        ws = spreadsheet.worksheet(title)
        records = ws.get_all_records()
        return pd.DataFrame(records)
    except gspread.WorksheetNotFound:
        return pd.DataFrame()


def append_to_sheet_fast(sheet_title: str, headers: list, row_values: list):
    sh = get_spreadsheet()
    try:
        ws = sh.worksheet(sheet_title)
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(title=sheet_title, rows=200, cols=max(len(headers) + 2, 10))
        ws.append_row(headers, value_input_option="USER_ENTERED")
    ws.append_row(row_values, value_input_option="USER_ENTERED")


@st.cache_data(ttl=600)
def load_all_data():
    sh = get_spreadsheet()
    txns_df = read_worksheet_df(sh, "Transactions")
    cats_df = read_worksheet_df(sh, "Categories")
    accts_df = read_worksheet_df(sh, "Accounts")
    budgets_df = read_worksheet_df(sh, "Budgets")
    rems_df = read_worksheet_df(sh, "Reminders")
    cal_df = read_worksheet_df(sh, "Daily_Calendar_Summary")
    health_df = read_worksheet_df(sh, "Health_Log")
    proj_df = read_worksheet_df(sh, "Projects_Rent")
    blood_df = read_worksheet_df(sh, "Blood_Donations")

    if not txns_df.empty:
        for col in ["Date", "date"]:
            if col in txns_df.columns:
                txns_df["Date"] = pd.to_datetime(txns_df[col], errors="coerce")
                break
        for amt_col in ["Amount", "amount"]:
            if amt_col in txns_df.columns:
                txns_df["Amount"] = clean_currency_series(txns_df[amt_col])
                break
        if "Date" in txns_df.columns:
            txns_df["Year"] = txns_df["Date"].dt.year.astype("Int64").astype(str)
            txns_df["Month"] = txns_df["Date"].dt.to_period("M").astype(str)

    for df, cols in [
        (accts_df, ["Opening_Balance", "Current_Balance"]),
        (cats_df, ["Monthly_Limit"]),
        (budgets_df, ["Monthly_Budget", "Daily_Budget_Limit", "Total_Spent", "Total_Income", "Remaining_Budget"]),
        (rems_df, ["Expected_Amount", "Reminder_Days_Before"]),
        (cal_df, ["Total_Expense", "Total_Income", "Daily_Budget"]),
        (proj_df, ["Amount"]),
    ]:
        if not df.empty:
            for c in cols:
                if c in df.columns:
                    df[c] = clean_currency_series(df[c])

    if not rems_df.empty and "Due_Date" in rems_df.columns:
        rems_df["Due_Date_dt"] = pd.to_datetime(rems_df["Due_Date"], errors="coerce")

    if not cal_df.empty and "Date" in cal_df.columns:
        cal_df["Date_dt"] = pd.to_datetime(cal_df["Date"], errors="coerce")

    return txns_df, cats_df, accts_df, budgets_df, rems_df, cal_df, health_df, proj_df, blood_df


def make_food_badge_svg(title: str, tag: str, bg_hex: str, accent_hex: str) -> str:
    safe_title = title.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")[:18]
    safe_tag = tag.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")[:22]
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="100%" height="78" viewBox="0 0 240 78">'
        f'<rect x="0" y="0" width="240" height="78" rx="12" fill="{bg_hex}" stroke="{accent_hex}" stroke-width="2"/>'
        f'<circle cx="34" cy="39" r="20" fill="{accent_hex}" opacity="0.18"/>'
        f'<circle cx="34" cy="39" r="10" fill="{accent_hex}"/>'
        f'<text x="64" y="34" font-family="Arial, sans-serif" font-size="14" font-weight="bold" fill="#0f172a">{safe_title}</text>'
        f'<text x="64" y="54" font-family="Arial, sans-serif" font-size="11" fill="#334155">{safe_tag}</text>'
        f'</svg>'
    )


# -------------------------------------------------
# 3. LOAD DATA & SIDEBAR / TOP FILTERS
# -------------------------------------------------
try:
    (
        txns_df,
        cats_df,
        accts_df,
        budgets_df,
        rems_df,
        cal_df,
        health_df,
        proj_df,
        blood_df,
    ) = load_all_data()
except Exception as e:
    st.error(f"Connection / Data Load Error: {e}")
    st.stop()

with st.sidebar:
    st.markdown(
        """
        <div style="background:linear-gradient(135deg,#1d4ed8,#0ea5e9);padding:12px 14px;border-radius:12px;color:white;margin-bottom:10px;">
            <div style="font-size:17px;font-weight:700;">💎 Narpavi Tracker</div>
            <div style="font-size:12px;opacity:0.92;">Year • Month • Category • Health</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    sb1, sb2 = st.columns(2)
    if sb1.button("🔄 Sync", use_container_width=True):
        st.cache_data.clear()
        st.rerun()
    if sb2.button("🔒 Lock", use_container_width=True):
        st.session_state.authenticated = False
        st.rerun()

st.markdown(
    """
    <div style="background:linear-gradient(90deg,#f59e0b 0%,#facc15 48%,#10b981 100%);padding:14px 18px;border-radius:14px;margin-bottom:12px;">
        <h2 style="margin:0;color:#0f172a;font-size:22px;">💰 Narpavi Money & Daily Life Hub</h2>
        <p style="margin:3px 0 0 0;color:#1e293b;font-size:13px;">Year & Month Filter • Category View • Reminders • TN Veg & Non-Veg Nutrition • Savings & Projects</p>
    </div>
    """,
    unsafe_allow_html=True,
)

# Year, Month, Category & Cashbook Filter Bar (Mobile & Desktop Friendly)
filtered_df = txns_df.copy()
if not filtered_df.empty:
    f_col1, f_col2, f_col3, f_col4 = st.columns(4)

    years_avail = ["All"] + sorted([y for y in filtered_df.get("Year", pd.Series(dtype=str)).dropna().unique().tolist() if y and y != "<NA>"], reverse=True)
    sel_year = f_col1.selectbox("📅 Year", years_avail, index=0)
    if sel_year != "All" and "Year" in filtered_df.columns:
        filtered_df = filtered_df[filtered_df["Year"] == sel_year]

    months_avail = ["All"] + sorted([m for m in filtered_df.get("Month", pd.Series(dtype=str)).dropna().unique().tolist() if m and m != "NaT"], reverse=True)
    sel_month = f_col2.selectbox("🗓️ Month", months_avail, index=0)
    if sel_month != "All" and "Month" in filtered_df.columns:
        filtered_df = filtered_df[filtered_df["Month"] == sel_month]

    cats_avail = ["All"] + sorted(filtered_df.get("Category", pd.Series(dtype=str)).dropna().astype(str).unique().tolist())
    sel_cat = f_col3.selectbox("🏷️ Category", cats_avail, index=0)
    if sel_cat != "All" and "Category" in filtered_df.columns:
        filtered_df = filtered_df[filtered_df["Category"].astype(str) == sel_cat]

    books_avail = ["All"] + sorted(filtered_df.get("Cashbook", pd.Series(dtype=str)).dropna().astype(str).unique().tolist())
    sel_book = f_col4.selectbox("💼 Cashbook", books_avail, index=0)
    if sel_book != "All" and "Cashbook" in filtered_df.columns:
        filtered_df = filtered_df[filtered_df["Cashbook"].astype(str) == sel_book]


# -------------------------------------------------
# 4. COLOURFUL KPI CARDS
# -------------------------------------------------
total_income = 0.0
total_expense = 0.0
if not filtered_df.empty and "Amount" in filtered_df.columns and "Type" in filtered_df.columns:
    total_income = filtered_df.loc[filtered_df["Type"].astype(str).str.lower() == "income", "Amount"].sum()
    total_expense = filtered_df.loc[filtered_df["Type"].astype(str).str.lower() == "expense", "Amount"].sum()

net_balance = total_income - total_expense
rem_count = len(rems_df) if not rems_df.empty else 0

k1, k2, k3, k4 = st.columns(4)
k1.markdown(
    f"""
    <div style="background:linear-gradient(135deg,#dcfce7,#86efac);padding:12px 14px;border-radius:12px;border-left:6px solid #16a34a;margin-bottom:8px;">
        <div style="font-size:12px;color:#14532d;font-weight:700;">📈 TOTAL INCOME</div>
        <div style="font-size:21px;color:#052e16;font-weight:800;">₹ {total_income:,.2f}</div>
    </div>
    """,
    unsafe_allow_html=True,
)
k2.markdown(
    f"""
    <div style="background:linear-gradient(135deg,#fee2e2,#fca5a5);padding:12px 14px;border-radius:12px;border-left:6px solid #dc2626;margin-bottom:8px;">
        <div style="font-size:12px;color:#7f1d1d;font-weight:700;">📉 TOTAL EXPENSE</div>
        <div style="font-size:21px;color:#450a0a;font-weight:800;">₹ {total_expense:,.2f}</div>
    </div>
    """,
    unsafe_allow_html=True,
)
k3.markdown(
    f"""
    <div style="background:linear-gradient(135deg,#dbeafe,#93c5fd);padding:12px 14px;border-radius:12px;border-left:6px solid #2563eb;margin-bottom:8px;">
        <div style="font-size:12px;color:#1e3a8a;font-weight:700;">💳 NET BALANCE</div>
        <div style="font-size:21px;color:#172554;font-weight:800;">₹ {net_balance:,.2f}</div>
    </div>
    """,
    unsafe_allow_html=True,
)
k4.markdown(
    f"""
    <div style="background:linear-gradient(135deg,#fef3c7,#fde68a);padding:12px 14px;border-radius:12px;border-left:6px solid #d97706;margin-bottom:8px;">
        <div style="font-size:12px;color:#78350f;font-weight:700;">🔔 REMINDERS</div>
        <div style="font-size:21px;color:#451a03;font-weight:800;">{rem_count} Items</div>
    </div>
    """,
    unsafe_allow_html=True,
)


# -------------------------------------------------
# 5. MAIN MODULES
# -------------------------------------------------
(
    tab_money,
    tab_rems,
    tab_health,
    tab_savings,
    tab_charity,
    tab_projects,
    tab_sheets,
) = st.tabs(
    [
        "💸 Money & Category",
        "🔔 Reminders",
        "🥗 TN Veg & Non-Veg Diet",
        "🏦 Savings & Maintenance",
        "❤️ Donations & Blood",
        "🏗️ Construction & Rent",
        "📊 Sheets Data",
    ]
)

# --- TAB 1: MONEY, MONTH/YEAR & CATEGORY ---
with tab_money:
    with st.expander("➕ Add New Transaction (Saves to Google Sheet)", expanded=False):
        with st.form("add_txn_form", clear_on_submit=True):
            f1, f2, f3 = st.columns(3)
            txn_date = f1.date_input("Date", value=date.today())
            txn_type = f2.selectbox("Type", ["Expense", "Income", "Transfer"])

            cat_options = []
            if not cats_df.empty and "Category_Name" in cats_df.columns:
                cat_options = sorted(cats_df["Category_Name"].dropna().astype(str).unique().tolist())

            txn_category = f3.selectbox(
                "Category",
                cat_options
                if cat_options
                else [
                    "EB bill",
                    "Petrol",
                    "Grocery",
                    "Recharge",
                    "Taxes",
                    "Donations",
                    "Maintenance",
                    "FD",
                    "Gold seetu",
                    "Trichy shop rent",
                    "Trichy House rent",
                ],
            )

            f4, f5, f6 = st.columns(3)
            txn_amount = f4.number_input("Amount (₹)", min_value=0.0, step=10.0, format="%.2f")
            book_options = []
            if not accts_df.empty and "Cashbook_Group" in accts_df.columns:
                book_options = sorted(accts_df["Cashbook_Group"].dropna().astype(str).unique().tolist())
            txn_cashbook = f5.selectbox(
                "Cashbook",
                book_options if book_options else ["Personal Cashbook", "Split Cashbook", "Business Cashbook"],
            )
            txn_created_by = f6.text_input("Created By", value="Ganesh Kumar")

            f7, f8 = st.columns(2)
            from_acct = f7.text_input("From Account", value="Bank Account" if txn_type != "Income" else "")
            to_acct = f8.text_input("To Account", value="Bank Account" if txn_type == "Income" else "")
            txn_notes = st.text_input("Sub Note", placeholder="Details / note")

            if st.form_submit_button("💾 Save to Google Sheet", type="primary"):
                if txn_amount <= 0:
                    st.warning("Please enter an amount greater than 0.")
                else:
                    try:
                        sh = get_spreadsheet()
                        ws = sh.worksheet("Transactions")
                        id_col_len = len(ws.col_values(1))
                        new_txn_id = f"TXN-{1000 + max(id_col_len, 1)}"
                        row = [
                            new_txn_id,
                            txn_date.strftime("%Y-%m-%d"),
                            txn_type,
                            txn_category,
                            txn_notes,
                            txn_amount,
                            from_acct,
                            to_acct,
                            txn_cashbook,
                            "",
                            txn_created_by,
                        ]
                        ws.append_row(row, value_input_option="USER_ENTERED")
                        st.cache_data.clear()
                        st.success(f"✅ Saved {new_txn_id}!")
                        st.rerun()
                    except Exception as save_err:
                        st.error(f"Could not save transaction: {save_err}")

    if filtered_df.empty:
        st.info("No transactions match the selected Year/Month/Category filter.")
    else:
        # Month-wise summary table
        if "Month" in filtered_df.columns and "Type" in filtered_df.columns and "Amount" in filtered_df.columns:
            st.markdown("#### 🗓️ Month-Wise Summary")
            m_piv = (
                filtered_df.pivot_table(
                    index="Month",
                    columns="Type",
                    values="Amount",
                    aggfunc="sum",
                    fill_value=0.0,
                )
                .reset_index()
                .sort_values("Month", ascending=False)
            )
            st.dataframe(m_piv, use_container_width=True, hide_index=True)

        # Category-wise summary table & charts
        c_left, c_right = st.columns(2)
        exp_df = filtered_df[filtered_df.get("Type", pd.Series(dtype=str)).astype(str).str.lower() == "expense"]
        if not exp_df.empty and "Category" in exp_df.columns and "Amount" in exp_df.columns:
            cat_group = exp_df.groupby("Category", as_index=False)["Amount"].sum().sort_values("Amount", ascending=False)
            fig_pie = px.pie(cat_group, values="Amount", names="Category", title="🎨 Expense by Category", hole=0.35)
            c_left.plotly_chart(fig_pie, use_container_width=True)
            c_left.dataframe(cat_group, use_container_width=True, hide_index=True)
        else:
            c_left.info("No expense rows in current selection.")

        if "Date" in filtered_df.columns and "Amount" in filtered_df.columns:
            daily_group = (
                filtered_df.dropna(subset=["Date"])
                .groupby([filtered_df["Date"].dt.date, "Type"], as_index=False)["Amount"]
                .sum()
                .rename(columns={"Date": "Day"})
            )
            if not daily_group.empty:
                fig_bar = px.bar(
                    daily_group,
                    x="Day",
                    y="Amount",
                    color="Type" if "Type" in daily_group.columns else None,
                    barmode="group",
                    title="📊 Daily Income / Expense / Transfer",
                )
                c_right.plotly_chart(fig_bar, use_container_width=True)

        st.markdown("#### 📋 Filtered Transactions")
        disp_txns = filtered_df.drop(columns=["Year", "Month"], errors="ignore").copy()
        if "Date" in disp_txns.columns:
            disp_txns["Date"] = disp_txns["Date"].dt.strftime("%Y-%m-%d")
        st.dataframe(disp_txns, use_container_width=True, hide_index=True)


# --- TAB 2: REMINDERS (CATEGORY FILTER + COLOUR CARDS) ---
with tab_rems:
    st.markdown("### 🔔 Reminders Hub (Recharge, Taxes, Birthdays, Bills, Rent & Health)")

    with st.expander("➕ Add New Reminder", expanded=False):
        with st.form("add_rem_form", clear_on_submit=True):
            r1, r2, r3 = st.columns(3)
            rem_title = r1.text_input("Reminder Title", placeholder="e.g., Birthday / Tax / Recharge")
            rem_type = r2.selectbox("Type", ["Expense", "Income", "Health", "Personal", "Tax", "Birthday"])
            rem_cat = r3.selectbox(
                "Category",
                [
                    "Recharge",
                    "Taxes",
                    "Birthday",
                    "EB bill",
                    "Gold seetu",
                    "Ceettu",
                    "Trichy shop rent",
                    "Trichy House rent",
                    "Health & Diet",
                    "Maintenance",
                    "Other",
                ],
            )
            r4, r5, r6 = st.columns(3)
            rem_amt = r4.number_input("Expected Amount (₹)", min_value=0.0, step=50.0, format="%.2f")
            rem_due = r5.date_input("Due Date", value=date.today())
            rem_freq = r6.selectbox("Frequency", ["One-Time", "Daily", "Weekly", "Monthly", "Bi-Monthly", "Yearly"])
            r7, r8 = st.columns(2)
            rem_days_before = r7.number_input("Remind Days Before", min_value=0, max_value=60, value=2)
            rem_notes = r8.text_input("Notes", placeholder="Details")

            if st.form_submit_button("💾 Add Reminder", type="primary"):
                if not rem_title.strip():
                    st.warning("Please enter a Reminder Title.")
                else:
                    try:
                        sh = get_spreadsheet()
                        ws = sh.worksheet("Reminders")
                        next_num = len(ws.col_values(1))
                        rem_id = f"REM-{next_num:02d}"
                        append_to_sheet_fast(
                            "Reminders",
                            [
                                "Reminder_ID",
                                "Title",
                                "Type",
                                "Category",
                                "Expected_Amount",
                                "Due_Date",
                                "Frequency",
                                "Reminder_Days_Before",
                                "Status",
                                "Notes",
                            ],
                            [
                                rem_id,
                                rem_title.strip(),
                                rem_type,
                                rem_cat,
                                rem_amt,
                                rem_due.strftime("%Y-%m-%d"),
                                rem_freq,
                                int(rem_days_before),
                                "Pending",
                                rem_notes.strip(),
                            ],
                        )
                        st.cache_data.clear()
                        st.success(f"✅ Added reminder {rem_id}!")
                        st.rerun()
                    except Exception as rem_err:
                        st.error(f"Could not save reminder: {rem_err}")

    if rems_df.empty:
        st.info("No reminders found yet.")
    else:
        rem_cats = ["All"] + sorted(rems_df.get("Category", pd.Series(dtype=str)).dropna().astype(str).unique().tolist())
        sel_rem_cat = st.selectbox("Filter Reminders by Category", rem_cats, index=0)
        view_rems = rems_df if sel_rem_cat == "All" else rems_df[rems_df["Category"].astype(str) == sel_rem_cat]

        today_ts = pd.Timestamp(date.today())
        for _, r in view_rems.iterrows():
            due_val = r.get("Due_Date_dt", pd.NaT)
            status_str = str(r.get("Status", "Pending"))
            badge_bg = "#fef3c7"
            badge_border = "#f59e0b"
            days_msg = ""

            if pd.notna(due_val):
                diff_days = (due_val.normalize() - today_ts.normalize()).days
                if diff_days < 0:
                    badge_bg = "#fee2e2"
                    badge_border = "#ef4444"
                    days_msg = f"Overdue {abs(diff_days)}d"
                elif diff_days == 0:
                    badge_bg = "#ffedd5"
                    badge_border = "#f97316"
                    days_msg = "Due Today!"
                else:
                    badge_bg = "#dcfce7"
                    badge_border = "#22c55e"
                    days_msg = f"In {diff_days}d"

            amt_val = float(r.get("Expected_Amount", 0.0))
            amt_display = f"₹ {amt_val:,.2f}" if amt_val > 0 else "Event / Goal"
            st.markdown(
                f"""
                <div style="background:{badge_bg};border-left:6px solid {badge_border};padding:10px 14px;border-radius:10px;margin-bottom:8px;">
                    <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;">
                        <strong style="font-size:14px;color:#0f172a;">📌 {r.get('Title', '')} <span style="font-size:12px;color:#334155;">[{r.get('Category', '')} • {r.get('Frequency', '')}]</span></strong>
                        <span style="font-weight:700;color:#0f172a;font-size:13px;">{amt_display} • {days_msg}</span>
                    </div>
                    <div style="font-size:12px;color:#1e293b;margin-top:3px;">
                        Due: <b>{r.get('Due_Date', '')}</b> | Status: <b>{status_str}</b> | {r.get('Notes', '')}
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )


# --- TAB 3: HEALTH, TN VEGETABLES & NON-VEG NUTRITION ---
with tab_health:
    st.markdown("### 🥗 Health Calculator, Tamil Nadu Vegetables & Non-Veg Nutrition")

    h1, h2, h3 = st.columns(3)
    height_cm = h1.number_input("Height (cm)", min_value=100.0, max_value=230.0, value=170.0, step=1.0)
    weight_kg = h2.number_input("Weight (kg)", min_value=30.0, max_value=200.0, value=70.0, step=0.5)
    activity_level = h3.selectbox("Activity Level", ["Light / Desk", "Moderate Walk", "Active / Workout"], index=1)

    height_m = height_cm / 100.0
    bmi = weight_kg / (height_m * height_m) if height_m > 0 else 0.0
    protein_mult = {"Light / Desk": 0.9, "Moderate Walk": 1.1, "Active / Workout": 1.4}[activity_level]
    target_protein_g = round(weight_kg * protein_mult, 1)
    steps_target = {"Light / Desk": 7000, "Moderate Walk": 9000, "Active / Workout": 11000}[activity_level]
    water_liters = round((weight_kg * 0.033) + (0.4 if activity_level == "Active / Workout" else 0.0), 2)

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("BMI", f"{bmi:.1f}", "Target 18.5–24.9")
    m2.metric("Daily Protein", f"{target_protein_g} g", f"{protein_mult}g/kg")
    m3.metric("Daily Steps", f"{steps_target:,}", "Walk goal")
    m4.metric("Daily Water", f"{water_liters:.2f} L", "~33ml/kg")

    st.divider()
    st.markdown("#### 🌿 Tamil Nadu Vegetables & 🍗 Non-Veg Nutrition (Per 100g)")

    tn_veg_items = [
        {"Name": "Pachai Pattani (Green Peas)", "Group": "Veg", "Protein_100g": 7.3, "Fiber_100g": 6.3, "Kcal_100g": 81, "Bg": "#dcfce7", "Accent": "#15803d", "Benefits": "High plant protein & fiber; great for poriyal, masala & kootu."},
        {"Name": "Murungai Keerai (Drumstick Leaves)", "Group": "Veg", "Protein_100g": 6.4, "Fiber_100g": 8.2, "Kcal_100g": 67, "Bg": "#d1fae5", "Accent": "#047857", "Benefits": "Rich in iron, calcium & fiber; ideal for soup, poriyal & kootu."},
        {"Name": "Agathi Keerai", "Group": "Veg", "Protein_100g": 8.0, "Fiber_100g": 8.6, "Kcal_100g": 71, "Bg": "#dcfce7", "Accent": "#166534", "Benefits": "High protein & fiber greens; good for periodic traditional meals."},
        {"Name": "Palak Keerai (Spinach)", "Group": "Veg", "Protein_100g": 2.1, "Fiber_100g": 3.5, "Kcal_100g": 26, "Bg": "#ecfdf5", "Accent": "#059669", "Benefits": "Iron, folate & low calories; great for kootu, dal & soup."},
        {"Name": "Avarakkai (Broad/Cluster Beans)", "Group": "Veg", "Protein_100g": 3.6, "Fiber_100g": 4.8, "Kcal_100g": 40, "Bg": "#f0fdf4", "Accent": "#16a34a", "Benefits": "Good fiber & plant protein for everyday poriyal."},
        {"Name": "Pudalangai (Snake Gourd)", "Group": "Veg", "Protein_100g": 1.0, "Fiber_100g": 2.2, "Kcal_100g": 17, "Bg": "#f7fee7", "Accent": "#65a30d", "Benefits": "Light, hydrating vegetable; great for kootu with moong dal."},
        {"Name": "Pagarkai (Bitter Gourd)", "Group": "Veg", "Protein_100g": 1.6, "Fiber_100g": 2.8, "Kcal_100g": 25, "Bg": "#ecfccb", "Accent": "#4d7c0f", "Benefits": "Fiber & micronutrients; best lightly sautéed with minimal oil."},
        {"Name": "Kathirikkai (Brinjal)", "Group": "Veg", "Protein_100g": 1.5, "Fiber_100g": 3.0, "Kcal_100g": 25, "Bg": "#f3e8ff", "Accent": "#7e22ce", "Benefits": "Antioxidants & fiber; suits sambar, poriyal & gravy."},
        {"Name": "Vendakkai (Okra / Bhindi)", "Group": "Veg", "Protein_100g": 2.1, "Fiber_100g": 3.2, "Kcal_100g": 30, "Bg": "#fef9c3", "Accent": "#ca8a04", "Benefits": "Mucilage fiber supports digestion; cook dry-fry/poriyal with low oil."},
        {"Name": "Carrot", "Group": "Veg", "Protein_100g": 1.0, "Fiber_100g": 3.0, "Kcal_100g": 41, "Bg": "#ffedd5", "Accent": "#ea580c", "Benefits": "Beta-carotene (Vitamin A) & fiber; good raw or in poriyal/kootu."},
        {"Name": "Cauliflower & Broccoli", "Group": "Veg", "Protein_100g": 2.5, "Fiber_100g": 2.6, "Kcal_100g": 28, "Bg": "#e0f2fe", "Accent": "#0284c7", "Benefits": "Low calorie, vitamin C & fiber; great steamed or stir-fried."},
        {"Name": "Surakkai (Bottle Gourd)", "Group": "Veg", "Protein_100g": 0.5, "Fiber_100g": 2.1, "Kcal_100g": 12, "Bg": "#f0f9ff", "Accent": "#0369a1", "Benefits": "Very high water content & light digestion; great for kootu/soup."},
    ]

    non_veg_items = [
        {"Name": "Chicken Breast (Cooked)", "Group": "Non-Veg", "Protein_100g": 31.0, "Fiber_100g": 0.0, "Kcal_100g": 165, "Bg": "#fee2e2", "Accent": "#dc2626", "Benefits": "Leanest high-protein non-veg; ideal grilled, boiled, or pepper-roasted."},
        {"Name": "Chicken Thigh / Leg (Cooked)", "Group": "Non-Veg", "Protein_100g": 26.0, "Fiber_100g": 0.0, "Kcal_100g": 209, "Bg": "#ffedd5", "Accent": "#ea580c", "Benefits": "Rich flavor & good protein; trim excess fat & avoid deep frying."},
        {"Name": "Mutton / Goat Lean (Cooked)", "Group": "Non-Veg", "Protein_100g": 25.5, "Fiber_100g": 0.0, "Kcal_100g": 195, "Bg": "#fce7f3", "Accent": "#db2777", "Benefits": "High protein, iron & B12; enjoy lean cuts in moderation."},
        {"Name": "Fish (Vanjaram / Rohu / Pomfret)", "Group": "Non-Veg", "Protein_100g": 21.5, "Fiber_100g": 0.0, "Kcal_100g": 135, "Bg": "#e0f2fe", "Accent": "#0284c7", "Benefits": "Complete protein + omega-3 fatty acids; great in kuzhambu or pan-seared."},
        {"Name": "Prawns (Cooked)", "Group": "Non-Veg", "Protein_100g": 24.0, "Fiber_100g": 0.0, "Kcal_100g": 110, "Bg": "#ffe4e6", "Accent": "#e11d48", "Benefits": "High protein & low fat; great in light masala/tawa style."},
        {"Name": "Crab (Cooked)", "Group": "Non-Veg", "Protein_100g": 18.0, "Fiber_100g": 0.0, "Kcal_100g": 120, "Bg": "#fef3c7", "Accent": "#d97706", "Benefits": "Protein, zinc & minerals; great in traditional nandu rasam/curry."},
        {"Name": "Whole Egg (Boiled, ~100g / 2 eggs)", "Group": "Non-Veg", "Protein_100g": 13.0, "Fiber_100g": 0.0, "Kcal_100g": 155, "Bg": "#fef9c3", "Accent": "#ca8a04", "Benefits": "~6.3g protein per large egg + choline & vitamin D; easy daily protein."},
    ]

    all_foods = tn_veg_items + non_veg_items
    food_names = [f"{item['Name']} ({item['Group']})" for item in all_foods]

    calc_c1, calc_c2, calc_c3 = st.columns(3)
    sel_food_label = calc_c1.selectbox("⚖️ Select Food Item", food_names)
    grams_input = calc_c2.number_input("Quantity (Grams)", min_value=10, max_value=1000, value=100, step=10)
    chosen_food = next(item for item in all_foods if f"{item['Name']} ({item['Group']})" == sel_food_label)
    factor = grams_input / 100.0
    calc_protein = round(chosen_food["Protein_100g"] * factor, 1)
    calc_fiber = round(chosen_food["Fiber_100g"] * factor, 1)
    calc_kcal = round(chosen_food["Kcal_100g"] * factor, 0)
    calc_c3.info(f"**{grams_input}g** → Protein: **{calc_protein}g** | Fiber: **{calc_fiber}g** | Energy: **{calc_kcal:.0f} kcal**")

    veg_tab, nonveg_tab = st.tabs(["🥦 Tamil Nadu Vegetables (Images & Nutrition)", "🍗 Non-Veg Foods (Images & Nutrition)"])

    with veg_tab:
        for i in range(0, len(tn_veg_items), 3):
            cols = st.columns(3)
            for j, item in enumerate(tn_veg_items[i : i + 3]):
                with cols[j]:
                    svg_badge = make_food_badge_svg(
                        item["Name"],
                        f"P:{item['Protein_100g']}g • F:{item['Fiber_100g']}g • {item['Kcal_100g']}kcal",
                        item["Bg"],
                        item["Accent"],
                    )
                    st.markdown(svg_badge, unsafe_allow_html=True)
                    st.caption(item["Benefits"])

    with nonveg_tab:
        for i in range(0, len(non_veg_items), 3):
            cols = st.columns(3)
            for j, item in enumerate(non_veg_items[i : i + 3]):
                with cols[j]:
                    svg_badge = make_food_badge_svg(
                        item["Name"],
                        f"P:{item['Protein_100g']}g • F:{item['Fiber_100g']}g • {item['Kcal_100g']}kcal",
                        item["Bg"],
                        item["Accent"],
                    )
                    st.markdown(svg_badge, unsafe_allow_html=True)
                    st.caption(item["Benefits"])

    st.markdown("#### 🍳 Healthy Cooking & Daily Diet Plan")
    dc1, dc2 = st.columns(2)
    with dc1:
        st.markdown(
            """
            <div style="background:#f0fdf4;border-left:5px solid #16a34a;padding:12px 14px;border-radius:10px;">
                <h4 style="margin:0 0 6px 0;color:#14532d;">🥗 Daily Diet & Food Habits</h4>
                <ul style="margin:0;color:#1e293b;padding-left:18px;">
                    <li><b>Morning:</b> Warm water + soaked nuts/seeds + brisk walk.</li>
                    <li><b>Breakfast:</b> Millet/idli/dosa/oats + sambar/dal/egg/sprouts.</li>
                    <li><b>Lunch:</b> Controlled rice/chapati + dal/legumes + veg poriyal/kootu + curd.</li>
                    <li><b>Evening:</b> Fruit / green tea / roasted chana.</li>
                    <li><b>Dinner:</b> Light early dinner (millet/chapati + veggie/soup).</li>
                </ul>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with dc2:
        st.markdown(
            """
            <div style="background:#eff6ff;border-left:5px solid #2563eb;padding:12px 14px;border-radius:10px;">
                <h4 style="margin:0 0 6px 0;color:#1e3a8a;">🔥 Healthy Cooking Rules</h4>
                <ul style="margin:0;color:#1e293b;padding-left:18px;">
                    <li>Use minimal oil; steam, pressure-cook, or lightly sauté instead of deep frying.</li>
                    <li>Pair high-fiber vegetables with protein (dal, egg, fish, chicken, paneer).</li>
                    <li>Drink water steadily across the day and keep sugar/packaged snacks low.</li>
                </ul>
            </div>
            """,
            unsafe_allow_html=True,
        )

    with st.expander("📝 Log Today's Health, Steps & Water", expanded=False):
        with st.form("health_log_form", clear_on_submit=True):
            hl1, hl2, hl3, hl4 = st.columns(4)
            h_date = hl1.date_input("Date", value=date.today())
            h_water = hl2.number_input("Water (Liters)", min_value=0.0, max_value=10.0, value=water_liters, step=0.25)
            h_steps = hl3.number_input("Steps", min_value=0, max_value=50000, value=steps_target, step=500)
            h_protein = hl4.number_input("Protein (g)", min_value=0.0, max_value=250.0, value=target_protein_g, step=5.0)
            h_notes = st.text_input("Food & Diet Notes", placeholder="e.g., Murungai keerai, low oil")
            if st.form_submit_button("💾 Save Health Log", type="primary"):
                try:
                    append_to_sheet_fast(
                        "Health_Log",
                        ["Date", "Height_cm", "Weight_kg", "Water_Liters", "Walking_Steps", "Protein_g", "Food_Notes"],
                        [h_date.strftime("%Y-%m-%d"), height_cm, weight_kg, h_water, int(h_steps), h_protein, h_notes.strip()],
                    )
                    st.cache_data.clear()
                    st.success("✅ Saved health log!")
                    st.rerun()
                except Exception as h_err:
                    st.error(f"Could not save health log: {h_err}")

    if not health_df.empty:
        st.dataframe(health_df, use_container_width=True, hide_index=True)


# --- TAB 4: SAVINGS, INVESTMENTS & MAINTENANCE ---
with tab_savings:
    st.markdown("### 🏦 Savings, Investments & Maintenance Tracker")
    sav_keywords = "fd|gold|seetu|ceettu|share|market|maint|repair|insur|saving"
    sav_txns = pd.DataFrame()
    if not txns_df.empty and "Category" in txns_df.columns:
        sav_txns = txns_df[txns_df["Category"].astype(str).str.lower().str.contains(sav_keywords, na=False)]

    if sav_txns.empty:
        st.info("No Savings/Investment/Maintenance transactions found yet.")
    else:
        sav_sum = sav_txns.groupby("Category", as_index=False)["Amount"].sum().sort_values("Amount", ascending=False)
        st.dataframe(sav_sum, use_container_width=True, hide_index=True)
        disp_sav = sav_txns.copy()
        if "Date" in disp_sav.columns:
            disp_sav["Date"] = disp_sav["Date"].dt.strftime("%Y-%m-%d")
        st.dataframe(disp_sav.drop(columns=["Year", "Month"], errors="ignore"), use_container_width=True, hide_index=True)


# --- TAB 5: DONATIONS & BLOOD DONATION ---
with tab_charity:
    st.markdown("### ❤️ Donations, Charity & Blood Donation Tracker")
    donation_txns = pd.DataFrame()
    if not txns_df.empty and "Category" in txns_df.columns:
        donation_txns = txns_df[txns_df["Category"].astype(str).str.lower().str.contains("donat|charit", na=False)]

    total_donated_amt = donation_txns["Amount"].sum() if not donation_txns.empty and "Amount" in donation_txns.columns else 0.0
    blood_count = len(blood_df) if not blood_df.empty else 0

    dc1, dc2 = st.columns(2)
    dc1.metric("Recorded Donations", f"₹ {total_donated_amt:,.2f}")
    dc2.metric("Blood / Charity Log Entries", f"{blood_count}")

    with st.expander("➕ Log Blood Donation or Charity Entry", expanded=False):
        with st.form("blood_form", clear_on_submit=True):
            b1, b2, b3 = st.columns(3)
            b_date = b1.date_input("Date", value=date.today())
            b_type = b2.selectbox("Record Type", ["Blood Donation", "Charity / Help"])
            b_val = b3.text_input("Units / Amount", placeholder="e.g., 1 Unit or ₹500")
            b_place = st.text_input("Hospital / Camp / Cause", placeholder="e.g., Camp / Child welfare")
            b_notes = st.text_input("Notes", placeholder="Optional notes")
            if st.form_submit_button("💾 Save Record", type="primary"):
                try:
                    append_to_sheet_fast(
                        "Blood_Donations",
                        ["Date", "Type", "Units_Or_Amount", "Location_Or_Cause", "Notes"],
                        [b_date.strftime("%Y-%m-%d"), b_type, b_val.strip(), b_place.strip(), b_notes.strip()],
                    )
                    st.cache_data.clear()
                    st.success("✅ Saved record!")
                    st.rerun()
                except Exception as b_err:
                    st.error(f"Could not save: {b_err}")

    if not donation_txns.empty:
        st.dataframe(donation_txns.drop(columns=["Year", "Month"], errors="ignore"), use_container_width=True, hide_index=True)
    if not blood_df.empty:
        st.dataframe(blood_df, use_container_width=True, hide_index=True)


# --- TAB 6: CONSTRUCTION / PROJECTS & RENT ---
with tab_projects:
    st.markdown("### 🏗️ Construction / Project History & Rent Management")
    with st.expander("➕ Add Construction Milestone or Rent Entry", expanded=False):
        with st.form("proj_rent_form", clear_on_submit=True):
            p1, p2, p3 = st.columns(3)
            p_date = p1.date_input("Date", value=date.today())
            p_mod = p2.selectbox("Module", ["Construction", "Rent"])
            p_prop = p3.text_input("Project / Property Name", placeholder="e.g., New House / Trichy Shop / Trichy House")
            p4, p5, p6 = st.columns(3)
            p_stage = p4.text_input("Stage / Tenant Name", placeholder="e.g., Foundation / Slab / Tenant Name")
            p_amt = p5.number_input("Amount (₹)", min_value=0.0, step=500.0, format="%.2f")
            p_status = p6.selectbox("Status", ["Completed", "Collected", "In Progress", "Pending"])
            p_notes = st.text_input("Full History / Details", placeholder="Materials, labour, receipt no, rent details")
            if st.form_submit_button("💾 Save to Projects_Rent", type="primary"):
                try:
                    rec_id = f"PR-{int(datetime.now().timestamp())}"
                    append_to_sheet_fast(
                        "Projects_Rent",
                        ["Record_ID", "Date", "Module_Type", "Project_Or_Property", "Stage_Or_Tenant", "Amount", "Status", "Notes"],
                        [
                            rec_id,
                            p_date.strftime("%Y-%m-%d"),
                            p_mod,
                            p_prop.strip(),
                            p_stage.strip(),
                            p_amt,
                            p_status,
                            p_notes.strip(),
                        ],
                    )
                    st.cache_data.clear()
                    st.success(f"✅ Saved {rec_id}!")
                    st.rerun()
                except Exception as p_err:
                    st.error(f"Could not save: {p_err}")

    if not proj_df.empty:
        st.dataframe(proj_df, use_container_width=True, hide_index=True)
    else:
        st.info("Add entries above to track construction stages and rent history.")


# --- TAB 7: ALL SHEETS EXPLORER ---
with tab_sheets:
    st.markdown("### 📊 All Sheets Explorer")
    sheet_choice = st.selectbox(
        "Select Worksheet",
        [
            "Transactions",
            "Categories",
            "Accounts",
            "Budgets",
            "Reminders",
            "Daily_Calendar_Summary",
            "Health_Log",
            "Projects_Rent",
            "Blood_Donations",
        ],
    )
    sheet_map = {
        "Transactions": txns_df,
        "Categories": cats_df,
        "Accounts": accts_df,
        "Budgets": budgets_df,
        "Reminders": rems_df,
        "Daily_Calendar_Summary": cal_df,
        "Health_Log": health_df,
        "Projects_Rent": proj_df,
        "Blood_Donations": blood_df,
    }
    chosen_df = sheet_map.get(sheet_choice, pd.DataFrame())
    if chosen_df.empty:
        st.info(f"{sheet_choice} is currently empty or not yet created.")
    else:
        clean_disp = chosen_df.drop(columns=["Date_dt", "Due_Date_dt", "Year", "Month"], errors="ignore")
        st.dataframe(clean_disp, use_container_width=True, hide_index=True)
