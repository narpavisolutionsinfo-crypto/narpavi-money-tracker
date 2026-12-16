import base64
import calendar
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
    page_title="Narpavi Money & Family Life Hub",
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
        <div style="background:linear-gradient(90deg,#f59e0b,#facc15,#10b981);padding:18px 22px;border-radius:14px;margin-bottom:16px;">
            <h2 style="margin:0;color:#0f172a;font-weight:800;">🔐 Narpavi Money & Family Life Hub</h2>
            <p style="margin:4px 0 0 0;color:#1e293b;font-weight:600;">Money • Reminders • Family Nutrition • Calendar • Projects</p>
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
        ws = sh.add_worksheet(title=sheet_title, rows=300, cols=max(len(headers) + 2, 12))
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
    meals_df = read_worksheet_df(sh, "Meal_Log")
    family_df = read_worksheet_df(sh, "Family_Members")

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
        (meals_df, ["Grams", "Protein_g", "Fiber_g", "Calories_kcal"]),
        (family_df, ["Age", "Height_cm", "Weight_kg"]),
    ]:
        if not df.empty:
            for c in cols:
                if c in df.columns:
                    df[c] = clean_currency_series(df[c])

    if not rems_df.empty and "Due_Date" in rems_df.columns:
        rems_df["Due_Date_dt"] = pd.to_datetime(rems_df["Due_Date"], errors="coerce")

    if not cal_df.empty and "Date" in cal_df.columns:
        cal_df["Date_dt"] = pd.to_datetime(cal_df["Date"], errors="coerce")

    if not meals_df.empty and "Date" in meals_df.columns:
        meals_df["Date_dt"] = pd.to_datetime(meals_df["Date"], errors="coerce")

    return (
        txns_df,
        cats_df,
        accts_df,
        budgets_df,
        rems_df,
        cal_df,
        health_df,
        proj_df,
        blood_df,
        meals_df,
        family_df,
    )


def calc_targets(weight_kg: float, activity_level: str):
    mult_map = {"Light / Desk": 0.9, "Moderate Walk": 1.1, "Active / Workout": 1.4}
    steps_map = {"Light / Desk": 7000, "Moderate Walk": 9000, "Active / Workout": 11000}
    mult = mult_map.get(activity_level, 1.1)
    protein_g = round(weight_kg * mult, 1)
    fiber_g = 30.0
    kcal_target = round(weight_kg * (26.0 if activity_level == "Light / Desk" else 30.0 if activity_level == "Moderate Walk" else 34.0), 0)
    water_l = round((weight_kg * 0.033) + (0.4 if activity_level == "Active / Workout" else 0.0), 2)
    steps = steps_map.get(activity_level, 9000)
    return protein_g, fiber_g, kcal_target, water_l, steps


def make_food_card_html(item: dict) -> str:
    art_type = item.get("Art", "veg")
    bg = item["Bg"]
    accent = item["Accent"]
    name = item["Name"]
    p = item["Protein_100g"]
    f = item["Fiber_100g"]
    k = item["Kcal_100g"]
    ben = item["Benefits"]

    if art_type == "greens":
        svg = (
            f'<svg width="68" height="68" viewBox="0 0 68 68">'
            f'<rect width="68" height="68" rx="14" fill="{accent}" opacity="0.16"/>'
            f'<path d="M16 48 C18 24, 38 14, 52 16 C50 32, 38 48, 16 48 Z" fill="{accent}"/>'
            f'<path d="M18 46 L46 20" stroke="#ffffff" stroke-width="2.5" stroke-linecap="round"/>'
            f'</svg>'
        )
    elif art_type == "nonveg":
        svg = (
            f'<svg width="68" height="68" viewBox="0 0 68 68">'
            f'<rect width="68" height="68" rx="14" fill="{accent}" opacity="0.16"/>'
            f'<ellipse cx="36" cy="34" rx="16" ry="11" fill="{accent}"/>'
            f'<rect x="14" y="31" width="12" height="6" rx="3" fill="#fde68a" stroke="{accent}" stroke-width="1.5"/>'
            f'<circle cx="13" cy="30" r="3.5" fill="#fef3c7" stroke="{accent}" stroke-width="1.5"/>'
            f'<circle cx="13" cy="38" r="3.5" fill="#fef3c7" stroke="{accent}" stroke-width="1.5"/>'
            f'</svg>'
        )
    elif art_type == "dish":
        svg = (
            f'<svg width="68" height="68" viewBox="0 0 68 68">'
            f'<rect width="68" height="68" rx="14" fill="{accent}" opacity="0.16"/>'
            f'<path d="M14 34 H54 C54 46, 45 52, 34 52 C23 52, 14 46, 14 34 Z" fill="{accent}"/>'
            f'<ellipse cx="34" cy="34" rx="20" ry="5" fill="#fef08a"/>'
            f'</svg>'
        )
    else:
        svg = (
            f'<svg width="68" height="68" viewBox="0 0 68 68">'
            f'<rect width="68" height="68" rx="14" fill="{accent}" opacity="0.16"/>'
            f'<circle cx="34" cy="36" r="15" fill="{accent}"/>'
            f'<path d="M34 21 C34 14, 42 12, 46 15" stroke="#15803d" stroke-width="3" fill="none" stroke-linecap="round"/>'
            f'<circle cx="29" cy="32" r="3" fill="#ffffff" opacity="0.45"/>'
            f'</svg>'
        )

    return (
        f'<div style="background:{bg};border:2px solid {accent};border-radius:14px;padding:12px 14px;margin-bottom:12px;">'
        f'<div style="display:flex;gap:12px;align-items:center;">'
        f'<div style="flex-shrink:0;">{svg}</div>'
        f'<div style="flex:1;min-width:0;">'
        f'<div style="font-size:16px;font-weight:800;color:#0f172a;line-height:1.25;">{name}</div>'
        f'<div style="margin-top:6px;font-size:13px;font-weight:700;color:#0f172a;">'
        f'<span style="background:#ffffff;padding:2px 8px;border-radius:6px;border:1px solid {accent};margin-right:6px;">Protein: {p}g</span>'
        f'<span style="background:#ffffff;padding:2px 8px;border-radius:6px;border:1px solid {accent};margin-right:6px;">Fiber: {f}g</span>'
        f'<span style="background:#ffffff;padding:2px 8px;border-radius:6px;border:1px solid {accent};">{k} kcal</span>'
        f'</div>'
        f'</div>'
        f'</div>'
        f'<div style="margin-top:8px;font-size:13px;font-weight:600;color:#1e293b;">{ben}</div>'
        f'</div>'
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
        meals_df,
        family_df,
    ) = load_all_data()
except Exception as e:
    st.error(f"Connection / Data Load Error: {e}")
    st.stop()

with st.sidebar:
    st.markdown(
        """
        <div style="background:linear-gradient(135deg,#1d4ed8,#0ea5e9);padding:12px 14px;border-radius:12px;color:white;margin-bottom:10px;">
            <div style="font-size:17px;font-weight:800;">💎 Narpavi Hub</div>
            <div style="font-size:12px;opacity:0.92;">Money • Family Diet • Calendar</div>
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
        <h2 style="margin:0;color:#0f172a;font-weight:800;font-size:22px;">💰 Narpavi Money, Family Diet & Calendar Hub</h2>
        <p style="margin:4px 0 0 0;color:#0f172a;font-size:13px;font-weight:600;">Month & Year Filter • Category View • Morning/Lunch/Dinner Deficit • Family Batch Log • Calendar</p>
    </div>
    """,
    unsafe_allow_html=True,
)

# Year, Month, Category & Cashbook Filter Bar
filtered_df = txns_df.copy()
if not filtered_df.empty:
    f_col1, f_col2, f_col3, f_col4 = st.columns(4)

    years_avail = ["All"] + sorted(
        [y for y in filtered_df.get("Year", pd.Series(dtype=str)).dropna().unique().tolist() if y and y != "<NA>"],
        reverse=True,
    )
    sel_year = f_col1.selectbox("📅 Year", years_avail, index=0)
    if sel_year != "All" and "Year" in filtered_df.columns:
        filtered_df = filtered_df[filtered_df["Year"] == sel_year]

    months_avail = ["All"] + sorted(
        [m for m in filtered_df.get("Month", pd.Series(dtype=str)).dropna().unique().tolist() if m and m != "NaT"],
        reverse=True,
    )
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
# 4. BOLD KPI CARDS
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
    <div style="background:linear-gradient(135deg,#bbf7d0,#4ade80);padding:12px 14px;border-radius:12px;border-left:6px solid #15803d;margin-bottom:8px;">
        <div style="font-size:12px;color:#052e16;font-weight:800;">📈 TOTAL INCOME</div>
        <div style="font-size:21px;color:#052e16;font-weight:900;">₹ {total_income:,.2f}</div>
    </div>
    """,
    unsafe_allow_html=True,
)
k2.markdown(
    f"""
    <div style="background:linear-gradient(135deg,#fecaca,#f87171);padding:12px 14px;border-radius:12px;border-left:6px solid #b91c1c;margin-bottom:8px;">
        <div style="font-size:12px;color:#450a0a;font-weight:800;">📉 TOTAL EXPENSE</div>
        <div style="font-size:21px;color:#450a0a;font-weight:900;">₹ {total_expense:,.2f}</div>
    </div>
    """,
    unsafe_allow_html=True,
)
k3.markdown(
    f"""
    <div style="background:linear-gradient(135deg,#bfdbfe,#60a5fa);padding:12px 14px;border-radius:12px;border-left:6px solid #1d4ed8;margin-bottom:8px;">
        <div style="font-size:12px;color:#172554;font-weight:800;">💳 NET BALANCE</div>
        <div style="font-size:21px;color:#172554;font-weight:900;">₹ {net_balance:,.2f}</div>
    </div>
    """,
    unsafe_allow_html=True,
)
k4.markdown(
    f"""
    <div style="background:linear-gradient(135deg,#fde68a,#fbbf24);padding:12px 14px;border-radius:12px;border-left:6px solid #b45309;margin-bottom:8px;">
        <div style="font-size:12px;color:#451a03;font-weight:800;">🔔 REMINDERS</div>
        <div style="font-size:21px;color:#451a03;font-weight:900;">{rem_count} Items</div>
    </div>
    """,
    unsafe_allow_html=True,
)


# -------------------------------------------------
# FOOD DATABASE (TN VEG + NON-VEG + DAILY DISHES)
# -------------------------------------------------
food_items = [
    # Tamil Nadu Vegetables & Greens (per 100g)
    {"Name": "Pachai Pattani (Green Peas)", "Group": "Veg", "Art": "veg", "Protein_100g": 7.3, "Fiber_100g": 6.3, "Kcal_100g": 81, "Bg": "#dcfce7", "Accent": "#15803d", "Benefits": "High plant protein & fiber; great for poriyal, masala & kootu."},
    {"Name": "Murungai Keerai (Drumstick Leaves)", "Group": "Veg", "Art": "greens", "Protein_100g": 6.4, "Fiber_100g": 8.2, "Kcal_100g": 67, "Bg": "#d1fae5", "Accent": "#047857", "Benefits": "Rich in iron, calcium & fiber; ideal for soup, poriyal & kootu."},
    {"Name": "Agathi Keerai", "Group": "Veg", "Art": "greens", "Protein_100g": 8.0, "Fiber_100g": 8.6, "Kcal_100g": 71, "Bg": "#dcfce7", "Accent": "#166534", "Benefits": "High protein & fiber greens; great for traditional meals."},
    {"Name": "Palak Keerai (Spinach)", "Group": "Veg", "Art": "greens", "Protein_100g": 2.1, "Fiber_100g": 3.5, "Kcal_100g": 26, "Bg": "#ecfdf5", "Accent": "#059669", "Benefits": "Iron, folate & low calories; great for kootu, dal & soup."},
    {"Name": "Avarakkai (Broad/Cluster Beans)", "Group": "Veg", "Art": "veg", "Protein_100g": 3.6, "Fiber_100g": 4.8, "Kcal_100g": 40, "Bg": "#f0fdf4", "Accent": "#16a34a", "Benefits": "Good fiber & plant protein for everyday poriyal."},
    {"Name": "Pudalangai (Snake Gourd)", "Group": "Veg", "Art": "veg", "Protein_100g": 1.0, "Fiber_100g": 2.2, "Kcal_100g": 17, "Bg": "#f7fee7", "Accent": "#65a30d", "Benefits": "Light, hydrating vegetable; great for kootu with moong dal."},
    {"Name": "Pagarkai (Bitter Gourd)", "Group": "Veg", "Art": "veg", "Protein_100g": 1.6, "Fiber_100g": 2.8, "Kcal_100g": 25, "Bg": "#ecfccb", "Accent": "#4d7c0f", "Benefits": "Fiber & micronutrients; best lightly sautéed with minimal oil."},
    {"Name": "Kathirikkai (Brinjal)", "Group": "Veg", "Art": "veg", "Protein_100g": 1.5, "Fiber_100g": 3.0, "Kcal_100g": 25, "Bg": "#f3e8ff", "Accent": "#7e22ce", "Benefits": "Antioxidants & fiber; suits sambar, poriyal & gravy."},
    {"Name": "Vendakkai (Okra / Bhindi)", "Group": "Veg", "Art": "veg", "Protein_100g": 2.1, "Fiber_100g": 3.2, "Kcal_100g": 30, "Bg": "#fef9c3", "Accent": "#ca8a04", "Benefits": "Fiber supports digestion; cook dry-fry/poriyal with low oil."},
    {"Name": "Carrot", "Group": "Veg", "Art": "veg", "Protein_100g": 1.0, "Fiber_100g": 3.0, "Kcal_100g": 41, "Bg": "#ffedd5", "Accent": "#ea580c", "Benefits": "Beta-carotene (Vitamin A) & fiber; good raw or in poriyal/kootu."},
    {"Name": "Cauliflower & Broccoli", "Group": "Veg", "Art": "veg", "Protein_100g": 2.5, "Fiber_100g": 2.6, "Kcal_100g": 28, "Bg": "#e0f2fe", "Accent": "#0284c7", "Benefits": "Low calorie, vitamin C & fiber; great steamed or stir-fried."},
    {"Name": "Surakkai (Bottle Gourd)", "Group": "Veg", "Art": "veg", "Protein_100g": 0.5, "Fiber_100g": 2.1, "Kcal_100g": 12, "Bg": "#f0f9ff", "Accent": "#0369a1", "Benefits": "High water content & light digestion; great for kootu/soup."},
    # Non-Veg Items (per 100g)
    {"Name": "Chicken Breast (Cooked)", "Group": "Non-Veg", "Art": "nonveg", "Protein_100g": 31.0, "Fiber_100g": 0.0, "Kcal_100g": 165, "Bg": "#fee2e2", "Accent": "#dc2626", "Benefits": "Leanest high-protein non-veg; ideal grilled, boiled, or pepper-roasted."},
    {"Name": "Chicken Thigh / Leg (Cooked)", "Group": "Non-Veg", "Art": "nonveg", "Protein_100g": 26.0, "Fiber_100g": 0.0, "Kcal_100g": 209, "Bg": "#ffedd5", "Accent": "#ea580c", "Benefits": "High protein & rich taste; trim excess fat & avoid deep frying."},
    {"Name": "Mutton / Goat Lean (Cooked)", "Group": "Non-Veg", "Art": "nonveg", "Protein_100g": 25.5, "Fiber_100g": 0.0, "Kcal_100g": 195, "Bg": "#fce7f3", "Accent": "#db2777", "Benefits": "High protein, iron & B12; enjoy lean cuts in moderation."},
    {"Name": "Fish (Vanjaram / Rohu / Pomfret)", "Group": "Non-Veg", "Art": "nonveg", "Protein_100g": 21.5, "Fiber_100g": 0.0, "Kcal_100g": 135, "Bg": "#e0f2fe", "Accent": "#0284c7", "Benefits": "Complete protein + omega-3 fatty acids; great in kuzhambu or pan-seared."},
    {"Name": "Prawns (Cooked)", "Group": "Non-Veg", "Art": "nonveg", "Protein_100g": 24.0, "Fiber_100g": 0.0, "Kcal_100g": 110, "Bg": "#ffe4e6", "Accent": "#e11d48", "Benefits": "High protein & low fat; great in light masala/tawa style."},
    {"Name": "Crab (Cooked)", "Group": "Non-Veg", "Art": "nonveg", "Protein_100g": 18.0, "Fiber_100g": 0.0, "Kcal_100g": 120, "Bg": "#fef3c7", "Accent": "#d97706", "Benefits": "Protein, zinc & minerals; great in rasam/curry."},
    {"Name": "Whole Egg (Boiled, per 100g)", "Group": "Non-Veg", "Art": "nonveg", "Protein_100g": 13.0, "Fiber_100g": 0.0, "Kcal_100g": 155, "Bg": "#fef9c3", "Accent": "#ca8a04", "Benefits": "~6.3g protein per egg + choline & vitamin D."},
    # Common Staples / Dishes (per 100g)
    {"Name": "Cooked Rice (White / Boiled)", "Group": "Dish", "Art": "dish", "Protein_100g": 2.7, "Fiber_100g": 0.4, "Kcal_100g": 130, "Bg": "#fefce8", "Accent": "#eab308", "Benefits": "Quick energy carb; pair with dal, sambar & veggies for balance."},
    {"Name": "Chapati / Phulka (Wheat)", "Group": "Dish", "Art": "dish", "Protein_100g": 8.5, "Fiber_100g": 3.8, "Kcal_100g": 240, "Bg": "#ffedd5", "Accent": "#c2410c", "Benefits": "Higher fiber & protein than plain rice; pairs well with sabzi/dal."},
    {"Name": "Cooked Toor / Moong Dal", "Group": "Dish", "Art": "dish", "Protein_100g": 7.6, "Fiber_100g": 5.0, "Kcal_100g": 118, "Bg": "#fef3c7", "Accent": "#d97706", "Benefits": "Everyday protein + fiber staple for lunch/dinner."},
]


# -------------------------------------------------
# 5. MAIN TABS
# -------------------------------------------------
(
    tab_money,
    tab_rems,
    tab_health,
    tab_calendar,
    tab_family,
    tab_projects,
    tab_sheets,
) = st.tabs(
    [
        "💸 Money & Category",
        "🔔 Reminders",
        "🥗 Morning/Lunch/Dinner & Foods",
        "📆 Calendar View",
        "👨‍👩‍👧‍👦 Family Members",
        "🏗️ Projects & Rent",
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
        if "Month" in filtered_df.columns and "Type" in filtered_df.columns and "Amount" in filtered_df.columns:
            st.markdown("#### 🗓️ Month-Wise Summary")
            m_piv = (
                filtered_df.pivot_table(index="Month", columns="Type", values="Amount", aggfunc="sum", fill_value=0.0)
                .reset_index()
                .sort_values("Month", ascending=False)
            )
            st.dataframe(m_piv, use_container_width=True, hide_index=True)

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


# --- TAB 2: REMINDERS ---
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
                <div style="background:{badge_bg};border-left:6px solid {badge_border};padding:12px 14px;border-radius:10px;margin-bottom:8px;">
                    <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;">
                        <strong style="font-size:15px;font-weight:800;color:#0f172a;">📌 {r.get('Title', '')} <span style="font-size:12px;font-weight:700;color:#334155;">[{r.get('Category', '')} • {r.get('Frequency', '')}]</span></strong>
                        <span style="font-weight:800;color:#0f172a;font-size:13px;">{amt_display} • {days_msg}</span>
                    </div>
                    <div style="font-size:12px;font-weight:600;color:#1e293b;margin-top:4px;">
                        Due: <b>{r.get('Due_Date', '')}</b> | Status: <b>{status_str}</b> | {r.get('Notes', '')}
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )


# --- TAB 3: MORNING / LUNCH / DINNER NUTRITION, DEFICIT & FOOD GALLERY ---
with tab_health:
    st.markdown("### 🥗 Today's Morning / Lunch / Dinner Nutrition & Deficit Tracker")

    # Build member list (Self + Family_Members sheet)
    members_profile = [
        {"Name": "Self (Ganesh)", "Height_cm": 170.0, "Weight_kg": 70.0, "Activity": "Moderate Walk"}
    ]
    if not family_df.empty and "Name" in family_df.columns:
        for _, fm in family_df.iterrows():
            nm = str(fm.get("Name", "")).strip()
            if nm:
                w_val = float(fm.get("Weight_kg", 65.0)) or 65.0
                h_val = float(fm.get("Height_cm", 165.0)) or 165.0
                act_val = str(fm.get("Activity_Level", "Moderate Walk")).strip() or "Moderate Walk"
                members_profile.append({"Name": nm, "Height_cm": h_val, "Weight_kg": w_val, "Activity": act_val})

    member_names = [m["Name"] for m in members_profile]

    sel_member_view = st.selectbox("👤 View Today's Nutrition & Deficit For", member_names, index=0)
    active_prof = next(m for m in members_profile if m["Name"] == sel_member_view)

    p_target, f_target, k_target, w_target, s_target = calc_targets(
        active_prof["Weight_kg"], active_prof["Activity"]
    )

    today_str = date.today().strftime("%Y-%m-%d")
    today_meals = pd.DataFrame()
    if not meals_df.empty:
        tmp_m = meals_df.copy()
        if "Date" in tmp_m.columns:
            tmp_m["Date_str"] = tmp_m["Date"].astype(str).str[:10]
            tmp_m = tmp_m[tmp_m["Date_str"] == today_str]
        if "Member" in tmp_m.columns:
            tmp_m = tmp_m[tmp_m["Member"].astype(str) == sel_member_view]
        today_meals = tmp_m

    got_protein = round(float(today_meals["Protein_g"].sum()), 1) if not today_meals.empty and "Protein_g" in today_meals.columns else 0.0
    got_fiber = round(float(today_meals["Fiber_g"].sum()), 1) if not today_meals.empty and "Fiber_g" in today_meals.columns else 0.0
    got_kcal = round(float(today_meals["Calories_kcal"].sum()), 0) if not today_meals.empty and "Calories_kcal" in today_meals.columns else 0.0

    need_protein = round(max(p_target - got_protein, 0.0), 1)
    need_fiber = round(max(f_target - got_fiber, 0.0), 1)
    need_kcal = round(max(k_target - got_kcal, 0.0), 0)

    n1, n2, n3, n4 = st.columns(4)
    n1.markdown(
        f"""
        <div style="background:#dcfce7;border-left:6px solid #16a34a;padding:12px 14px;border-radius:12px;">
            <div style="font-size:12px;font-weight:800;color:#052e16;">💪 PROTEIN ({sel_member_view})</div>
            <div style="font-size:19px;font-weight:900;color:#052e16;">Got {got_protein}g / {p_target}g</div>
            <div style="font-size:13px;font-weight:800;color:#b91c1c;">Pathala / Need: {need_protein}g</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    n2.markdown(
        f"""
        <div style="background:#e0f2fe;border-left:6px solid #0284c7;padding:12px 14px;border-radius:12px;">
            <div style="font-size:12px;font-weight:800;color:#0c4a6e;">🌾 FIBER TODAY</div>
            <div style="font-size:19px;font-weight:900;color:#0c4a6e;">Got {got_fiber}g / {f_target}g</div>
            <div style="font-size:13px;font-weight:800;color:#b91c1c;">Pathala / Need: {need_fiber}g</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    n3.markdown(
        f"""
        <div style="background:#fef3c7;border-left:6px solid #d97706;padding:12px 14px;border-radius:12px;">
            <div style="font-size:12px;font-weight:800;color:#451a03;">🔥 CALORIES TODAY</div>
            <div style="font-size:19px;font-weight:900;color:#451a03;">Got {got_kcal:.0f} / {k_target:.0f} kcal</div>
            <div style="font-size:13px;font-weight:800;color:#b91c1c;">Pathala / Need: {need_kcal:.0f} kcal</div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    n4.markdown(
        f"""
        <div style="background:#f3e8ff;border-left:6px solid #7e22ce;padding:12px 14px;border-radius:12px;">
            <div style="font-size:12px;font-weight:800;color:#3b0764;">💧 WATER & WALK TARGET</div>
            <div style="font-size:18px;font-weight:900;color:#3b0764;">{w_target:.2f} L • {s_target:,} steps</div>
            <div style="font-size:12px;font-weight:700;color:#581c87;">Wt {active_prof['Weight_kg']}kg • Ht {active_prof['Height_cm']}cm</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    st.write("")
    st.markdown("#### 🍽️ Log Morning / Lunch / Dinner Food (Single or All Family Members)")
    with st.form("meal_log_form", clear_on_submit=True):
        m1, m2, m3, m4 = st.columns(4)
        meal_date = m1.date_input("Date", value=date.today())
        meal_slot = m2.selectbox("Meal Time", ["Morning", "Lunch", "Dinner"])
        food_choice_name = m3.selectbox("Select Food", [f["Name"] for f in food_items])
        qty_grams = m4.number_input("Quantity (Grams)", min_value=10, max_value=1500, value=150, step=10)

        mf1, mf2 = st.columns(2)
        apply_to_all = mf1.checkbox("👨‍👩‍👧‍👦 Same Food & Qty for ALL Family Members (Auto-Update All)", value=True)
        selected_single_member = mf2.selectbox("Or Select Single Member (if unchecked)", member_names, index=0)

        if st.form_submit_button("💾 Save Meal & Calculate Nutrition", type="primary"):
            f_obj = next(x for x in food_items if x["Name"] == food_choice_name)
            factor = qty_grams / 100.0
            p_val = round(f_obj["Protein_100g"] * factor, 2)
            f_val = round(f_obj["Fiber_100g"] * factor, 2)
            k_val = round(f_obj["Kcal_100g"] * factor, 1)

            targets_to_save = member_names if apply_to_all else [selected_single_member]
            headers = ["Date", "Meal", "Member", "Food_Item", "Grams", "Protein_g", "Fiber_g", "Calories_kcal"]
            try:
                for mem_n in targets_to_save:
                    append_to_sheet_fast(
                        "Meal_Log",
                        headers,
                        [
                            meal_date.strftime("%Y-%m-%d"),
                            meal_slot,
                            mem_n,
                            food_choice_name,
                            int(qty_grams),
                            p_val,
                            f_val,
                            k_val,
                        ],
                    )
                st.cache_data.clear()
                st.success(f"✅ Saved {meal_slot}: {food_choice_name} ({qty_grams}g) for {len(targets_to_save)} member(s)!")
                st.rerun()
            except Exception as m_err:
                st.error(f"Could not save meal: {m_err}")

    if not today_meals.empty:
        st.markdown(f"#### 📋 Today's Logged Meals ({sel_member_view})")
        show_m = today_meals.drop(columns=["Date_dt", "Date_str"], errors="ignore")
        st.dataframe(show_m, use_container_width=True, hide_index=True)

    st.divider()
    st.markdown("#### 🎨 Tamil Nadu Vegetables, Greens & Non-Veg Visual Guide (Per 100g)")
    filter_group = st.radio("Filter Food Cards", ["All", "Veg & Greens", "Non-Veg", "Dishes"], horizontal=True)

    shown_foods = food_items
    if filter_group == "Veg & Greens":
        shown_foods = [x for x in food_items if x["Group"] == "Veg"]
    elif filter_group == "Non-Veg":
        shown_foods = [x for x in food_items if x["Group"] == "Non-Veg"]
    elif filter_group == "Dishes":
        shown_foods = [x for x in food_items if x["Group"] == "Dish"]

    for i in range(0, len(shown_foods), 2):
        cols = st.columns(2)
        for j, item in enumerate(shown_foods[i : i + 2]):
            with cols[j]:
                st.markdown(make_food_card_html(item), unsafe_allow_html=True)


# --- TAB 4: CALENDAR VIEW (DAY-WISE NUTRITION & MONEY) ---
with tab_calendar:
    st.markdown("### 📆 Calendar View (Day-Wise Nutrition & Activity)")
    cal_c1, cal_c2 = st.columns(2)
    cal_year = cal_c1.number_input("Calendar Year", min_value=2024, max_value=2030, value=date.today().year, step=1)
    cal_month = cal_c2.selectbox("Calendar Month", list(range(1, 13)), index=date.today().month - 1)

    month_days = calendar.monthcalendar(int(cal_year), int(cal_month))
    day_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

    # Map meals per day
    meal_day_map = {}
    if not meals_df.empty and "Date_dt" in meals_df.columns:
        sub_m = meals_df.dropna(subset=["Date_dt"])
        sub_m = sub_m[(sub_m["Date_dt"].dt.year == int(cal_year)) & (sub_m["Date_dt"].dt.month == int(cal_month))]
        for d_val, grp in sub_m.groupby(sub_m["Date_dt"].dt.day):
            p_sum = round(float(grp["Protein_g"].sum()), 1) if "Protein_g" in grp.columns else 0.0
            m_list = ", ".join(grp["Meal"].astype(str).unique().tolist()) if "Meal" in grp.columns else ""
            meal_day_map[int(d_val)] = {"protein": p_sum, "meals": m_list, "count": len(grp)}

    hdr_cols = st.columns(7)
    for idx, d_lbl in enumerate(day_names):
        hdr_cols[idx].markdown(
            f"<div style='text-align:center;font-weight:800;background:#1e293b;color:white;padding:6px;border-radius:8px;'>{d_lbl}</div>",
            unsafe_allow_html=True,
        )

    for week in month_days:
        w_cols = st.columns(7)
        for idx, day_num in enumerate(week):
            if day_num == 0:
                w_cols[idx].markdown("<div style='height:82px;background:#f8fafc;border-radius:8px;margin-top:4px;'></div>", unsafe_allow_html=True)
            else:
                info = meal_day_map.get(day_num)
                if info:
                    tile_bg = "#dcfce7"
                    tile_border = "#16a34a"
                    body_txt = f"<b>{info['protein']}g Protein</b><br><span style='font-size:11px;'>{info['meals']}</span>"
                else:
                    tile_bg = "#ffffff"
                    tile_border = "#cbd5e1"
                    body_txt = "<span style='font-size:11px;color:#64748b;'>No meal logged</span>"

                w_cols[idx].markdown(
                    f"""
                    <div style="min-height:82px;background:{tile_bg};border:2px solid {tile_border};border-radius:10px;padding:6px 8px;margin-top:4px;">
                        <div style="font-weight:900;color:#0f172a;font-size:14px;">{day_num}</div>
                        <div style="color:#0f172a;font-size:12px;margin-top:2px;">{body_txt}</div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )


# --- TAB 5: FAMILY MEMBERS DETAILS & TARGETS ---
with tab_family:
    st.markdown("### 👨‍👩‍👧‍👦 Family Members Profiles & Individual Nutrition Targets")

    with st.expander("➕ Add Family Member", expanded=True):
        with st.form("add_family_form", clear_on_submit=True):
            fm1, fm2, fm3, fm4 = st.columns(4)
            fm_name = fm1.text_input("Member Name", placeholder="e.g., Priya / Karthik / Amma")
            fm_age = fm2.number_input("Age", min_value=1, max_value=110, value=30, step=1)
            fm_ht = fm3.number_input("Height (cm)", min_value=50.0, max_value=230.0, value=160.0, step=1.0)
            fm_wt = fm4.number_input("Weight (kg)", min_value=10.0, max_value=200.0, value=58.0, step=0.5)

            fm5, fm6 = st.columns(2)
            fm_act = fm5.selectbox("Activity Level", ["Light / Desk", "Moderate Walk", "Active / Workout"], index=1)
            fm_notes = fm6.text_input("Diet / Notes", placeholder="e.g., Veg only / High protein")

            if st.form_submit_button("💾 Save Family Member", type="primary"):
                if not fm_name.strip():
                    st.warning("Please enter member name.")
                else:
                    try:
                        append_to_sheet_fast(
                            "Family_Members",
                            ["Name", "Age", "Height_cm", "Weight_kg", "Activity_Level", "Notes"],
                            [fm_name.strip(), int(fm_age), fm_ht, fm_wt, fm_act, fm_notes.strip()],
                        )
                        st.cache_data.clear()
                        st.success(f"✅ Added {fm_name.strip()} to Family_Members!")
                        st.rerun()
                    except Exception as fm_err:
                        st.error(f"Could not save family member: {fm_err}")

    target_rows = []
    for prof in members_profile:
        pt, ft, kt, wt, stp = calc_targets(prof["Weight_kg"], prof["Activity"])
        target_rows.append(
            {
                "Member": prof["Name"],
                "Height_cm": prof["Height_cm"],
                "Weight_kg": prof["Weight_kg"],
                "Activity": prof["Activity"],
                "Protein_Target_g": pt,
                "Fiber_Target_g": ft,
                "Calories_Target": kt,
                "Water_Target_L": wt,
                "Steps_Target": stp,
            }
        )
    st.dataframe(pd.DataFrame(target_rows), use_container_width=True, hide_index=True)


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
            p_notes = p_notes = st.text_input("Full History / Details", placeholder="Materials, labour, receipt no, rent details")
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
            "Meal_Log",
            "Family_Members",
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
        "Meal_Log": meals_df,
        "Family_Members": family_df,
        "Projects_Rent": proj_df,
        "Blood_Donations": blood_df,
    }
    chosen_df = sheet_map.get(sheet_choice, pd.DataFrame())
    if chosen_df.empty:
        st.info(f"{sheet_choice} is currently empty or not yet created.")
    else:
        clean_disp = chosen_df.drop(columns=["Date_dt", "Due_Date_dt", "Year", "Month"], errors="ignore")
        st.dataframe(clean_disp, use_container_width=True, hide_index=True)
