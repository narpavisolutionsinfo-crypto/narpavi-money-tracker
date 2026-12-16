import streamlit as st
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import gspread
from google.oauth2.service_account import Credentials
from datetime import datetime, date
import calendar

# --- PAGE CONFIG ---
st.set_page_config(
    page_title="Narpavi Money Tracker",
    page_icon="💰",
    layout="wide",
    initial_sidebar_state="expanded"
)

# --- CUSTOM COLOURFUL CSS ---
st.markdown("""
<style>
    .main { background-color: #FAFAFA; }
    .stApp header { background-color: #FFD600; }
    div[data-testid="metric-container"] {
        background: linear-gradient(135deg, #FFFDE7 0%, #FFF9C4 100%);
        border-left: 6px solid #FFB300;
        padding: 15px;
        border-radius: 12px;
        box-shadow: 0 2px 6px rgba(0,0,0,0.08);
    }
    .cal-box-over {
        background-color: #FFEBEE;
        border: 1.5px solid #EF5350;
        border-radius: 10px;
        padding: 8px;
        text-align: center;
        min-height: 85px;
    }
    .cal-box-ok {
        background-color: #E8F5E9;
        border: 1.5px solid #66BB6A;
        border-radius: 10px;
        padding: 8px;
        text-align: center;
        min-height: 85px;
    }
    .cal-box-empty {
        background-color: #F5F5F5;
        border: 1px solid #E0E0E0;
        border-radius: 10px;
        padding: 8px;
        text-align: center;
        min-height: 85px;
    }
</style>
""", unsafe_allow_html=True)

# --- SIMPLE PASSWORD PROTECTION ---
def check_password():
    if "authenticated" not in st.session_state:
        st.session_state.authenticated = False
    if not st.session_state.authenticated:
        st.markdown("## 🔐 Narpavi Money Tracker - Login")
        pwd = st.text_input("Enter App PIN / Password", type="password")
        if st.button("Unlock App", type="primary"):
            if pwd == st.secrets.get("APP_PASSWORD", "1234"):
                st.session_state.authenticated = True
                st.rerun()
            else:
                st.error("Wrong PIN! Try again.")
        st.stop()

check_password()

# --- GOOGLE SHEETS CONNECTION ---
@st.cache_resource
def get_gsheet_client():
    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive"
    ]
    creds_dict = dict(st.secrets["gcp_service_account"])
    creds = Credentials.from_service_account_info(creds_dict, scopes=scopes)
    return gspread.authorize(creds)

SHEET_ID = st.secrets["SHEET_ID"]

@st.cache_data(ttl=30)
def load_all_data():
    client = get_gsheet_client()
    sh = client.open_by_key(SHEET_ID)
    txns = pd.DataFrame(sh.worksheet("Transactions").get_all_records())
    cats = pd.DataFrame(sh.worksheet("Categories").get_all_records())
    accts = pd.DataFrame(sh.worksheet("Accounts").get_all_records())
    budgets = pd.DataFrame(sh.worksheet("Budgets").get_all_records())
    rems = pd.DataFrame(sh.worksheet("Reminders").get_all_records())
    return txns, cats, accts, budgets, rems

def add_transaction_to_sheet(row_data):
    client = get_gsheet_client()
    sh = client.open_by_key(SHEET_ID)
    ws = sh.worksheet("Transactions")
    ws.append_row(row_data, value_input_option="USER_ENTERED")
    st.cache_data.clear()

txns_df, cats_df, accts_df, budgets_df, rems_df = load_all_data()

if not txns_df.empty:
    txns_df["Date"] = pd.to_datetime(txns_df["Date"], errors="coerce")
    txns_df["Amount"] = pd.to_numeric(txns_df["Amount"], errors="coerce").fillna(0)

# --- HEADER & SIDEBAR ---
st.title("💰 Narpavi Money Tracker")
st.caption("Synced Live with Google Sheet & AppSheet | Lifetime Free Cloud App")

with st.sidebar:
    st.header("⚙️ Filters & Controls")
    if st.button("🔄 Sync Latest Data"):
        st.cache_data.clear()
        st.rerun()

    selected_year = st.selectbox("Year", [2026, 2025, 2027], index=0)
    selected_month = st.selectbox(
        "Month",
        list(range(1, 13)),
        index=2,
        format_func=lambda m: calendar.month_name[m]
    )
    cashbooks = ["All"] + (txns_df["Cashbook"].dropna().unique().tolist() if not txns_df.empty else ["Personal Cashbook"])
    selected_cashbook = st.selectbox("Cashbook", cashbooks)
    monthly_budget = st.number_input("Monthly Budget (₹)", min_value=1000, value=28000, step=500)

days_in_month = calendar.monthrange(selected_year, selected_month)[1]
daily_budget_limit = round(monthly_budget / days_in_month, 2)

# Filter transactions for selected month
if not txns_df.empty:
    mask = (txns_df["Date"].dt.year == selected_year) & (txns_df["Date"].dt.month == selected_month)
    if selected_cashbook != "All":
        mask = mask & (txns_df["Cashbook"] == selected_cashbook)
    month_df = txns_df[mask].copy()
else:
    month_df = pd.DataFrame(columns=["Transaction_ID", "Date", "Type", "Category", "Sub_Note", "Amount", "From_Account", "To_Account", "Cashbook"])

total_expense = month_df[month_df["Type"] == "Expense"]["Amount"].sum()
total_income = month_df[month_df["Type"] == "Income"]["Amount"].sum()
net_balance = total_income - total_expense
remaining_budget = monthly_budget - total_expense

# --- TOP KPI CARDS ---
k1, k2, k3, k4 = st.columns(4)
k1.metric("💸 Total Expenses", f"₹{total_expense:,.0f}")
k2.metric("💵 Total Income", f"₹{total_income:,.0f}")
k3.metric("⚖️ Net Balance", f"₹{net_balance:,.0f}")
k4.metric("🎯 Budget Left", f"₹{remaining_budget:,.0f}", f"Daily Limit: ₹{daily_budget_limit}")

st.divider()

# --- MAIN TABS ---
tab_cal, tab_add, tab_charts, tab_accts, tab_rem = st.tabs([
    "📅 Calendar View",
    "➕ Add Entry",
    "📊 Colourful Charts",
    "🏦 Accounts & Ledger",
    "🔔 Reminders"
])

# === TAB 1: CALENDAR VIEW ===
with tab_cal:
    st.subheader(f"📅 {calendar.month_name[selected_month]} {selected_year} — Daily Budget Calendar")
    st.info(f"**Average Daily Budget:** ₹{daily_budget_limit:,.2f}  |  🟥 Over Budget  |  🟩 Within Budget")

    cal_matrix = calendar.monthcalendar(selected_year, selected_month)
    day_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    cols_header = st.columns(7)
    for idx, d_name in enumerate(day_names):
        cols_header[idx].markdown(f"**<center>{d_name}</center>**", unsafe_allow_html=True)

    for week in cal_matrix:
        cols = st.columns(7)
        for idx, day_num in enumerate(week):
            with cols[idx]:
                if day_num == 0:
                    st.markdown("<div class='cal-box-empty'></div>", unsafe_allow_html=True)
                else:
                    day_txns = month_df[month_df["Date"].dt.day == day_num]
                    d_exp = day_txns[day_txns["Type"] == "Expense"]["Amount"].sum()
                    d_inc = day_txns[day_txns["Type"] == "Income"]["Amount"].sum()

                    if d_exp > daily_budget_limit:
                        box_class = "cal-box-over"
                    elif d_exp > 0 or d_inc > 0:
                        box_class = "cal-box-ok"
                    else:
                        box_class = "cal-box-empty"

                    inc_html = f"<div style='color:#2E7D32;font-size:12px;font-weight:bold;'>+₹{d_inc:,.0f}</div>" if d_inc > 0 else ""
                    exp_html = f"<div style='color:#C62828;font-size:12px;font-weight:bold;'>-₹{d_exp:,.0f}</div>" if d_exp > 0 else ""

                    st.markdown(
                        f"<div class='{box_class}'><b>{day_num}</b>{inc_html}{exp_html}</div>",
                        unsafe_allow_html=True
                    )

# === TAB 2: ADD ENTRY (SYNCS TO GOOGLE SHEET + APPSHEET) ===
with tab_add:
    st.subheader("➕ Add New Transaction (Updates Both Streamlit & AppSheet)")
    txn_type = st.radio("Transaction Type", ["Expense", "Income", "Transfer"], horizontal=True)

    with st.form("entry_form", clear_on_submit=True):
        c1, c2 = st.columns(2)
        entry_date = c1.date_input("Date", value=date.today())
        amount = c2.number_input("Amount (₹)", min_value=1.0, step=10.0)

        if not cats_df.empty:
            filtered_cats = cats_df[cats_df["Type"] == txn_type]["Category_Name"].tolist()
        else:
            filtered_cats = ["Grocery", "Petrol", "Gold seetu", "Ceettu", "Trichy shop rent", "Salary"]

        category = c1.selectbox("Category", filtered_cats if filtered_cats else ["General"])
        sub_note = c2.text_input("Notes / Description (e.g., cbe two wheeler, trichy)")

        acct_list = accts_df["Account_Name"].tolist() if not accts_df.empty else ["Cash", "Bank Account", "Credit Card"]
        from_acct = c1.selectbox("From Account", [""] + acct_list, index=1 if txn_type != "Income" else 0)
        to_acct = c2.selectbox("To Account", [""] + acct_list, index=2 if txn_type != "Expense" else 0)

        cashbook_val = c1.selectbox("Cashbook", ["Personal Cashbook", "Split Cashbook", "Business Cashbook"])
        created_by = c2.text_input("Created By", value="Ganesh Kumar")

        submitted = st.form_submit_button("💾 Save Transaction", type="primary")
        if submitted:
            new_id = f"TXN-{int(datetime.now().timestamp())}"
            new_row = [
                new_id,
                entry_date.strftime("%Y-%m-%d"),
                txn_type,
                category,
                sub_note,
                float(amount),
                from_acct,
                to_acct,
                cashbook_val,
                "",
                created_by
            ]
            add_transaction_to_sheet(new_row)
            st.success(f"✅ Saved {txn_type} of ₹{amount:,.0f} ({category})! Synced with Google Sheet & AppSheet.")
            st.rerun()

# === TAB 3: COLOURFUL CHARTS ===
with tab_charts:
    st.subheader("📊 Visual Analytics")
    ch1, ch2 = st.columns(2)

    exp_only = month_df[month_df["Type"] == "Expense"]
    if not exp_only.empty:
        cat_summary = exp_only.groupby("Category", as_index=False)["Amount"].sum().sort_values("Amount", ascending=False)
        fig_donut = px.pie(
            cat_summary,
            values="Amount",
            names="Category",
            hole=0.5,
            title="Expense Breakdown by Category",
            color_discrete_sequence=px.colors.qualitative.Bold
        )
        ch1.plotly_chart(fig_donut, use_container_width=True)

        daily_trend = exp_only.groupby(exp_only["Date"].dt.day, as_index=False)["Amount"].sum()
        daily_trend.columns = ["Day", "Spent"]
        fig_bar = px.bar(
            daily_trend,
            x="Day",
            y="Spent",
            title="Daily Spending vs Daily Budget Limit",
            color="Spent",
            color_continuous_scale=["#66BB6A", "#FFA726", "#EF5350"]
        )
        fig_bar.add_hline(y=daily_budget_limit, line_dash="dash", line_color="red", annotation_text="Daily Limit")
        ch2.plotly_chart(fig_bar, use_container_width=True)
    else:
        st.warning("No expense entries found for this month.")

# === TAB 4: ACCOUNTS & LEDGER ===
with tab_accts:
    st.subheader("🏦 Live Account Balances")
    if not accts_df.empty:
        st.dataframe(accts_df[["Account_Name", "Cashbook_Group", "Opening_Balance", "Current_Balance", "Account_Type"]], use_container_width=True)

    st.subheader("📜 Recent Transactions Ledger")
    if not month_df.empty:
        st.dataframe(month_df.sort_values("Date", ascending=False), use_container_width=True)

# === TAB 5: REMINDERS ===
with tab_rem:
    st.subheader("🔔 Upcoming Bills & Rent Collection Reminders")
    if not rems_df.empty:
        rems_df["Due_Date_dt"] = pd.to_datetime(rems_df["Due_Date"], errors="coerce")
        today_dt = pd.to_datetime(date.today())
        rems_df["Alert"] = rems_df.apply(
            lambda r: "🚨 DUE SOON" if pd.notnull(r["Due_Date_dt"]) and (r["Due_Date_dt"] - today_dt).days <= int(r.get("Reminder_Days_Before", 3)) else "✅ Upcoming",
            axis=1
        )
        st.dataframe(rems_df[["Alert", "Title", "Type", "Category", "Expected_Amount", "Due_Date", "Frequency", "Status", "Notes"]], use_container_width=True)
