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
    initial_sidebar_state="expanded",
)

APP_PASSWORD = str(st.secrets.get("APP_PASSWORD", "1234")).strip()

if "authenticated" not in st.session_state:
    st.session_state.authenticated = False

if not st.session_state.authenticated:
    st.markdown(
        """
        <div style="background:linear-gradient(90deg,#f59e0b,#facc15,#10b981);padding:16px 22px;border-radius:12px;margin-bottom:18px;">
            <h2 style="margin:0;color:#0f172a;">🔐 Narpavi Money & Life Tracker</h2>
            <p style="margin:4px 0 0 0;color:#1e293b;font-weight:500;">Secure Personal Finance, Reminders, Health & Property Hub</p>
        </div>
        """,
        unsafe_allow_html=True,
    )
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
# 2. PEM KEY NORMALIZER & GOOGLE SHEETS CLIENT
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


def get_sheet_id() -> str:
    for k in ["SHEET_ID", "sheet_id"]:
        if k in st.secrets and str(st.secrets[k]).strip():
            return str(st.secrets[k]).strip()
    raise KeyError("SHEET_ID")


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


def append_to_sheet_safe(sheet_title: str, headers: list, row_values: list):
    client = get_gsheet_client()
    sh = client.open_by_key(get_sheet_id())
    try:
        ws = sh.worksheet(sheet_title)
        existing = ws.get_all_values()
        if not existing:
            ws.append_row(headers, value_input_option="USER_ENTERED")
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(title=sheet_title, rows=200, cols=max(len(headers) + 2, 10))
        ws.append_row(headers, value_input_option="USER_ENTERED")
    ws.append_row(row_values, value_input_option="USER_ENTERED")


@st.cache_data(ttl=60)
def load_all_data():
    client = get_gsheet_client()
    sh = client.open_by_key(get_sheet_id())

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


# -------------------------------------------------
# 3. LOAD DATA & SIDEBAR CONTROLS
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
        <div style="background:linear-gradient(135deg,#1d4ed8,#0ea5e9);padding:12px 14px;border-radius:10px;color:white;margin-bottom:10px;">
            <div style="font-size:18px;font-weight:700;">💎 Narpavi Tracker</div>
            <div style="font-size:12px;opacity:0.9;">Money • Reminders • Health • Projects</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    col_s1, col_s2 = st.columns(2)
    if col_s1.button("🔄 Sync", use_container_width=True):
        st.cache_data.clear()
        st.rerun()
    if col_s2.button("🔒 Lock", use_container_width=True):
        st.session_state.authenticated = False
        st.rerun()

    st.divider()
    st.markdown("#### 🎯 Transaction Filters")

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
# 4. TOP BANNER & KPI CARDS
# -------------------------------------------------
st.markdown(
    """
    <div style="background:linear-gradient(90deg,#f59e0b 0%,#facc15 50%,#34d399 100%);padding:16px 22px;border-radius:14px;margin-bottom:16px;box-shadow:0 4px 12px rgba(0,0,0,0.08);">
        <h2 style="margin:0;color:#0f172a;">💰 Narpavi Money & Daily Life Command Center</h2>
        <p style="margin:4px 0 0 0;color:#1e293b;font-size:14px;">Live Google Sheet Sync • Colorful Analytics • Reminders • Health & Diet • Construction & Rent</p>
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
pending_rems = len(rems_df) if not rems_df.empty else 0

k1, k2, k3, k4 = st.columns(4)
k1.markdown(
    f"""
    <div style="background:linear-gradient(135deg,#dcfce7,#86efac);padding:14px;border-radius:12px;border-left:6px solid #16a34a;">
        <div style="font-size:13px;color:#14532d;font-weight:600;">📈 Total Income</div>
        <div style="font-size:24px;color:#052e16;font-weight:800;">₹ {total_income:,.2f}</div>
    </div>
    """,
    unsafe_allow_html=True,
)
k2.markdown(
    f"""
    <div style="background:linear-gradient(135deg,#fee2e2,#fca5a5);padding:14px;border-radius:12px;border-left:6px solid #dc2626;">
        <div style="font-size:13px;color:#7f1d1d;font-weight:600;">📉 Total Expense</div>
        <div style="font-size:24px;color:#450a0a;font-weight:800;">₹ {total_expense:,.2f}</div>
    </div>
    """,
    unsafe_allow_html=True,
)
k3.markdown(
    f"""
    <div style="background:linear-gradient(135deg,#dbeafe,#93c5fd);padding:14px;border-radius:12px;border-left:6px solid #2563eb;">
        <div style="font-size:13px;color:#1e3a8a;font-weight:600;">💳 Net Balance</div>
        <div style="font-size:24px;color:#172554;font-weight:800;">₹ {net_balance:,.2f}</div>
    </div>
    """,
    unsafe_allow_html=True,
)
k4.markdown(
    f"""
    <div style="background:linear-gradient(135deg,#fef3c7,#fde68a);padding:14px;border-radius:12px;border-left:6px solid #d97706;">
        <div style="font-size:13px;color:#78350f;font-weight:600;">🔔 Active Reminders</div>
        <div style="font-size:24px;color:#451a03;font-weight:800;">{pending_rems} Items</div>
    </div>
    """,
    unsafe_allow_html=True,
)

st.write("")

# -------------------------------------------------
# 5. MAIN MULTI-MODULE TABS
# -------------------------------------------------
(
    tab_money,
    tab_rems,
    tab_health,
    tab_charity,
    tab_projects,
    tab_sheets,
) = st.tabs(
    [
        "💸 Money & Charts",
        "🔔 Reminders Hub",
        "🥗 Health, Diet & Cooking",
        "❤️ Donations & Blood",
        "🏗️ Construction & Rent",
        "📊 All Sheets Explorer",
    ]
)

# --- TAB 1: MONEY & CHARTS ---
with tab_money:
    with st.expander("➕ Add New Transaction (Saves Directly to Google Sheet)", expanded=False):
        with st.form("add_txn_form", clear_on_submit=True):
            f1, f2, f3 = st.columns(3)
            txn_date = f1.date_input("Date", value=date.today())
            txn_type = f2.selectbox("Type", ["Expense", "Income", "Transfer"])

            cat_options = []
            if not cats_df.empty and "Category_Name" in cats_df.columns:
                cat_options = sorted(cats_df["Category_Name"].dropna().astype(str).unique().tolist())
            elif not cats_df.empty and "Category" in cats_df.columns:
                cat_options = sorted(cats_df["Category"].dropna().astype(str).unique().tolist())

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
            txn_notes = st.text_input("Sub Note / Description", placeholder="e.g., Recharge, Tax, Rent, Maintenance")

            submitted = st.form_submit_button("💾 Save to Google Sheet", type="primary")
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
                        st.success(f"✅ Saved {new_txn_id} to Transactions sheet!")
                        st.rerun()
                    except Exception as save_err:
                        st.error(f"Could not save transaction: {save_err}")

    if filtered_df.empty:
        st.info("No transactions match the current filter.")
    else:
        c_left, c_right = st.columns(2)
        exp_df = filtered_df[filtered_df.get("Type", pd.Series(dtype=str)).astype(str).str.lower() == "expense"]
        if not exp_df.empty and "Category" in exp_df.columns and "Amount" in exp_df.columns:
            cat_group = exp_df.groupby("Category", as_index=False)["Amount"].sum()
            fig_pie = px.pie(
                cat_group,
                values="Amount",
                names="Category",
                title="🎨 Expense Breakdown by Category",
                hole=0.35,
            )
            c_left.plotly_chart(fig_pie, use_container_width=True)
        else:
            c_left.info("No expense rows available for chart.")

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
                    title="📊 Daily Income vs Expense vs Transfer",
                )
                c_right.plotly_chart(fig_bar, use_container_width=True)

        st.markdown("#### 📋 Transactions Ledger")
        disp_txns = filtered_df.copy()
        if "Date" in disp_txns.columns:
            disp_txns["Date"] = disp_txns["Date"].dt.strftime("%Y-%m-%d")
        st.dataframe(disp_txns, use_container_width=True, hide_index=True)

        if not cal_df.empty:
            st.markdown("#### 📅 Daily Calendar Summary (Sheet)")
            disp_cal = cal_df.drop(columns=["Date_dt"], errors="ignore")
            st.dataframe(disp_cal, use_container_width=True, hide_index=True)


# --- TAB 2: REMINDERS HUB ---
with tab_rems:
    st.markdown("### 🔔 All Reminders (Recharge, Taxes, Birthdays, Bills, Rent, Diet & Checkups)")
    st.caption("Covers Recharge, Taxes, Birthdays, Bills, Rent, Walking/Diet checkups & custom reminders.")

    with st.expander("➕ Add New Reminder to Google Sheet", expanded=False):
        with st.form("add_rem_form", clear_on_submit=True):
            r1, r2, r3 = st.columns(3)
            rem_title = r1.text_input("Reminder Title", placeholder="e.g., Birthday / Income Tax / Mobile Recharge")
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
            rem_notes = r8.text_input("Notes", placeholder="Details / person name / plan details")

            if st.form_submit_button("💾 Add Reminder", type="primary"):
                if not rem_title.strip():
                    st.warning("Please enter a Reminder Title.")
                else:
                    try:
                        client = get_gsheet_client()
                        ws = client.open_by_key(get_sheet_id()).worksheet("Reminders")
                        next_num = len(ws.get_all_values())
                        rem_id = f"REM-{next_num:02d}"
                        append_to_sheet_safe(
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
        st.info("No reminders found in Reminders sheet yet.")
    else:
        today_ts = pd.Timestamp(date.today())
        for _, r in rems_df.iterrows():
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
                    days_msg = f"Overdue by {abs(diff_days)} day(s)"
                elif diff_days == 0:
                    badge_bg = "#ffedd5"
                    badge_border = "#f97316"
                    days_msg = "Due Today!"
                else:
                    badge_bg = "#dcfce7"
                    badge_border = "#22c55e"
                    days_msg = f"Due in {diff_days} day(s)"

            amt_display = f"₹ {float(r.get('Expected_Amount', 0.0)):,.2f}" if float(r.get("Expected_Amount", 0.0)) > 0 else "Personal / Event"
            st.markdown(
                f"""
                <div style="background:{badge_bg};border-left:6px solid {badge_border};padding:12px 16px;border-radius:10px;margin-bottom:10px;">
                    <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;">
                        <strong style="font-size:16px;color:#0f172a;">📌 {r.get('Title', '')} <span style="font-size:13px;color:#334155;">({r.get('Category', '')} • {r.get('Frequency', '')})</span></strong>
                        <span style="font-weight:700;color:#0f172a;">{amt_display} • {days_msg}</span>
                    </div>
                    <div style="font-size:13px;color:#1e293b;margin-top:4px;">
                        Due Date: <b>{r.get('Due_Date', '')}</b> | Status: <b>{status_str}</b> | Notes: {r.get('Notes', '')}
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )


# --- TAB 3: HEALTH, DIET, VEGETABLES & HEALTHY COOKING ---
with tab_health:
    st.markdown("### 🥗 Personal Health, Protein, Walking Steps, Water Intake & Healthy Cooking")

    h1, h2, h3 = st.columns(3)
    height_cm = h1.number_input("Height (cm)", min_value=100.0, max_value=230.0, value=170.0, step=1.0)
    weight_kg = h2.number_input("Weight (kg)", min_value=30.0, max_value=200.0, value=70.0, step=0.5)
    activity_level = h3.selectbox(
        "Activity Level",
        ["Light / Desk", "Moderate Walk", "Active / Workout"],
        index=1,
    )

    height_m = height_cm / 100.0
    bmi = weight_kg / (height_m * height_m) if height_m > 0 else 0.0

    protein_mult = {"Light / Desk": 0.9, "Moderate Walk": 1.1, "Active / Workout": 1.4}[activity_level]
    target_protein_g = round(weight_kg * protein_mult, 1)

    steps_target = {"Light / Desk": 7000, "Moderate Walk": 9000, "Active / Workout": 11000}[activity_level]
    water_liters = round((weight_kg * 0.033) + (0.4 if activity_level == "Active / Workout" else 0.0), 2)

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("BMI", f"{bmi:.1f}", "Healthy: 18.5–24.9")
    m2.metric("Daily Protein Target", f"{target_protein_g} g", f"{protein_mult}g / kg")
    m3.metric("Daily Walking Target", f"{steps_target:,} steps", "Brisk / Steady walk")
    m4.metric("Daily Water Target", f"{water_liters:.2f} L", "~33 ml / kg")

    st.divider()

    st.markdown("#### 🥦 Vegetables Nutrition Guide (Protein, Fiber & Benefits per 100g)")
    veggies_data = [
        {
            "Vegetable": "🌿 Drumstick Leaves (Murungai Keerai)",
            "Protein_g": 6.4,
            "Fiber_g": 2.0,
            "Benefits": "High iron, calcium & antioxidants; supports immunity and digestion.",
        },
        {
            "Vegetable": "🟢 Green Peas (Pachai Pattani)",
            "Protein_g": 7.2,
            "Fiber_g": 5.5,
            "Benefits": "Strong plant protein & fiber combo; keeps full longer and supports gut health.",
        },
        {
            "Vegetable": "🥬 Spinach / Palak (Keerai)",
            "Protein_g": 2.9,
            "Fiber_g": 3.5,
            "Benefits": "Rich in iron, folate & vitamins; low calorie and good for blood/energy.",
        },
        {
            "Vegetable": "🥦 Broccoli",
            "Protein_g": 2.8,
            "Fiber_g": 2.6,
            "Benefits": "Packed with vitamin C, fiber & plant compounds; great for weight & heart health.",
        },
        {
            "Vegetable": "🥕 Carrots",
            "Protein_g": 1.0,
            "Fiber_g": 3.0,
            "Benefits": "High beta-carotene (Vitamin A) & fiber; supports eye health and digestion.",
        },
        {
            "Vegetable": "🫛 Green Beans (Avarakkai / Beans)",
            "Protein_g": 1.8,
            "Fiber_g": 3.3,
            "Benefits": "Light, high-fiber vegetable that pairs easily with dal, poriyal, or stir-fry.",
        },
    ]
    veg_df = pd.DataFrame(veggies_data)
    st.dataframe(veg_df, use_container_width=True, hide_index=True)

    st.markdown("#### 🍳 Healthy Cooking Ideas & Daily Diet Plan")
    c_diet1, c_diet2 = st.columns(2)
    with c_diet1:
        st.markdown(
            """
            <div style="background:#f0fdf4;border-left:5px solid #16a34a;padding:14px;border-radius:10px;">
                <h4 style="margin-top:0;color:#14532d;">🥗 Sample Balanced Day Plan</h4>
                <ul style="margin-bottom:0;color:#1e293b;">
                    <li><b>Morning:</b> 2 glasses water + soaked almonds/seeds + light walk.</li>
                    <li><b>Breakfast:</b> Millet/oats/dosa + sambar/dal/egg/sprouts for morning protein.</li>
                    <li><b>Lunch:</b> Controlled rice/chapati + 1 katori dal/legumes + vegetable poriyal/kootu + curd.</li>
                    <li><b>Evening:</b> Green tea / fruit + handful of roasted chana/nuts.</li>
                    <li><b>Dinner:</b> Light early dinner (chapati/millet + veggie soup/sabzi) for easy digestion.</li>
                </ul>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with c_diet2:
        st.markdown(
            """
            <div style="background:#eff6ff;border-left:5px solid #2563eb;padding:14px;border-radius:10px;">
                <h4 style="margin-top:0;color:#1e3a8a;">🔥 Healthy Cooking Rules</h4>
                <ul style="margin-bottom:0;color:#1e293b;">
                    <li><b>Low Oil & Steam/Sauté:</b> Use minimal cold-pressed oil; steam or lightly sauté vegetables so nutrients stay intact.</li>
                    <li><b>Protein + Fiber Pairing:</b> Combine vegetables with dal, chana, paneer, tofu, or egg/fish to stay full without excess calories.</li>
                    <li><b>Smart Salt & Sugar:</b> Keep packaged snacks & sugary drinks low; hydrate steadily across the day.</li>
                    <li><b>Consistent Routine:</b> Even 20–30 mins of daily walking adds up to strong weekly stamina.</li>
                </ul>
            </div>
            """,
            unsafe_allow_html=True,
        )

    with st.expander("📝 Log Today's Health, Steps & Water to Google Sheet", expanded=False):
        with st.form("health_log_form", clear_on_submit=True):
            hl1, hl2, hl3, hl4 = st.columns(4)
            h_date = hl1.date_input("Date", value=date.today())
            h_water = hl2.number_input("Water Drunk (Liters)", min_value=0.0, max_value=10.0, value=water_liters, step=0.25)
            h_steps = hl3.number_input("Walking Steps", min_value=0, max_value=50000, value=steps_target, step=500)
            h_protein = hl4.number_input("Protein Eaten (g)", min_value=0.0, max_value=250.0, value=target_protein_g, step=5.0)
            h_notes = st.text_input("Diet & Food Habits Notes", placeholder="e.g., Murungai keerai poriyal, no outside fried food")

            if st.form_submit_button("💾 Save Health Log", type="primary"):
                try:
                    append_to_sheet_safe(
                        "Health_Log",
                        ["Date", "Height_cm", "Weight_kg", "Water_Liters", "Walking_Steps", "Protein_g", "Food_Notes"],
                        [
                            h_date.strftime("%Y-%m-%d"),
                            height_cm,
                            weight_kg,
                            h_water,
                            int(h_steps),
                            h_protein,
                            h_notes.strip(),
                        ],
                    )
                    st.cache_data.clear()
                    st.success("✅ Saved health log to Health_Log sheet!")
                    st.rerun()
                except Exception as h_err:
                    st.error(f"Could not save health log: {h_err}")

    if not health_df.empty:
        st.dataframe(health_df, use_container_width=True, hide_index=True)


# --- TAB 4: DONATIONS & BLOOD DONATION ---
with tab_charity:
    st.markdown("### ❤️ Donations, Charity & Blood Donation Tracker")

    donation_txns = pd.DataFrame()
    if not txns_df.empty and "Category" in txns_df.columns:
        donation_txns = txns_df[txns_df["Category"].astype(str).str.lower().str.contains("donat|charit", na=False)]

    total_donated_amt = donation_txns["Amount"].sum() if not donation_txns.empty and "Amount" in donation_txns.columns else 0.0
    blood_count = len(blood_df) if not blood_df.empty else 0

    dc1, dc2 = st.columns(2)
    dc1.metric("Total Recorded Donations (Transactions)", f"₹ {total_donated_amt:,.2f}")
    dc2.metric("Logged Blood / Charity Records", f"{blood_count} Entries")

    with st.expander("➕ Log Blood Donation or Charity Entry", expanded=False):
        with st.form("blood_form", clear_on_submit=True):
            b1, b2, b3 = st.columns(3)
            b_date = b1.date_input("Date", value=date.today())
            b_type = b2.selectbox("Record Type", ["Blood Donation", "Charity / Help"])
            b_val = b3.text_input("Units / Amount", placeholder="e.g., 1 Unit or ₹500")
            b_place = st.text_input("Hospital / Camp / Cause", placeholder="e.g., Salem GH / Child welfare")
            b_notes = st.text_input("Notes", placeholder="Optional notes")

            if st.form_submit_button("💾 Save Record", type="primary"):
                try:
                    append_to_sheet_safe(
                        "Blood_Donations",
                        ["Date", "Type", "Units_Or_Amount", "Location_Or_Cause", "Notes"],
                        [b_date.strftime("%Y-%m-%d"), b_type, b_val.strip(), b_place.strip(), b_notes.strip()],
                    )
                    st.cache_data.clear()
                    st.success("✅ Saved to Blood_Donations sheet!")
                    st.rerun()
                except Exception as b_err:
                    st.error(f"Could not save: {b_err}")

    if not donation_txns.empty:
        st.markdown("#### 🧾 Donations from Transactions Sheet")
        st.dataframe(donation_txns, use_container_width=True, hide_index=True)

    if not blood_df.empty:
        st.markdown("#### 🩸 Blood & Charity Log Sheet")
        st.dataframe(blood_df, use_container_width=True, hide_index=True)


# --- TAB 5: HOUSE CONSTRUCTION / PROJECTS & RENT ---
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

            p_notes = st.text_input("Full History / Details", placeholder="Materials, labour, receipt no, month rent details")

            if st.form_submit_button("💾 Save to Projects_Rent", type="primary"):
                try:
                    rec_id = f"PR-{int(datetime.now().timestamp())}"
                    append_to_sheet_safe(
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

    rent_txns = pd.DataFrame()
    if not txns_df.empty and "Category" in txns_df.columns:
        rent_txns = txns_df[txns_df["Category"].astype(str).str.lower().str.contains("rent", na=False)]

    if not rent_txns.empty:
        st.markdown("#### 🏠 Rent Entries from Transactions Sheet")
        st.dataframe(rent_txns, use_container_width=True, hide_index=True)

    if not proj_df.empty:
        st.markdown("#### 🧱 Construction & Rent History (Projects_Rent Sheet)")
        st.dataframe(proj_df, use_container_width=True, hide_index=True)
    else:
        st.info("Add entries above to track complete house construction stages and rent history.")


# --- TAB 6: ALL SHEETS EXPLORER ---
with tab_sheets:
    st.markdown("### 📊 Complete Google Sheet Data Explorer")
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
        st.info(f"{sheet_choice} is currently empty or not yet created in the sheet.")
    else:
        clean_disp = chosen_df.drop(columns=["Date_dt", "Due_Date_dt"], errors="ignore")
        st.dataframe(clean_disp, use_container_width=True, hide_index=True)
