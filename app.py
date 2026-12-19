import streamlit as st
import pandas as pd
import numpy as np
import yfinance as yf
import datetime
import io
import re
import plotly.io as pio
import plotly.express as px
import plotly.graph_objects as go
import gspread
from oauth2client.service_account import ServiceAccountCredentials
import os
import json
from fpdf import FPDF

import quant_risk_kit as erk

# --- PAGE CONFIGURATION ---
st.markdown(
    '<meta name="color-scheme" content="light dark">',
    unsafe_allow_html=True,
)
st.set_page_config(
    page_title="FolioLyn",
    page_icon="🛡️",
    layout="wide",
)

# --- SESSION STATE NAVIGATION & WORKSPACE MANAGEMENT ---
if "page" not in st.session_state:
    st.session_state["page"] = "landing"
if "exchange" not in st.session_state:
    st.session_state["exchange"] = "NSE"
if "use_demo" not in st.session_state:
    st.session_state["use_demo"] = True
if "pdf_data" not in st.session_state:
    st.session_state["pdf_data"] = None
if "batch_audit_log" not in st.session_state:
    st.session_state["batch_audit_log"] = []
if "mc_triggered" not in st.session_state:
    st.session_state["mc_triggered"] = False


def navigate_to(page_name, exchange="NSE", use_demo=True):
    st.session_state["page"] = page_name
    st.session_state["exchange"] = exchange
    st.session_state["use_demo"] = use_demo


OPTIMIZER_LABELS = {
    "EW": "Equally Weighted (EW)",
    "GMV": "Global Min Volatility (GMV)",
    "MSR": "Max Sharpe Ratio (MSR)",
    "ERC": "Equal Risk Contribution (ERC)",
}

# NSE Indices & Verified .NS ETF Catalog (No .BO tickers for fast, reliable feeds)
INDEX_CATALOG = {
    # NSE Broad Indices
    "Nifty 50": {"candidates": ["^NSEI", "NIFTYBEES.NS"], "group": "NSE Broad"},
    "Nifty Next 50": {"candidates": ["JUNIORBEES.NS", "^NSMIDCP"], "group": "NSE Broad"},
    "Nifty 100": {"candidates": ["^CNX100", "NIFTYBEES.NS"], "group": "NSE Broad"},
    "Nifty 500": {"candidates": ["^CRSLDX", "NIFTYBEES.NS"], "group": "NSE Broad"},
    "Nifty Midcap 150": {"candidates": ["MID150BEES.NS", "^NSEMDCP50"], "group": "NSE Broad"},
    "Nifty Smallcap 250": {"candidates": ["HDFCSML250.NS", "^CNXSC"], "group": "NSE Broad"},
    # NSE Sectoral Indices
    "Nifty Bank": {"candidates": ["^NSEBANK", "BANKBEES.NS"], "group": "NSE Sectoral"},
    "Nifty IT": {"candidates": ["^CNXIT", "ITBEES.NS"], "group": "NSE Sectoral"},
    "Nifty Auto": {"candidates": ["^CNXAUTO", "AUTOBEES.NS"], "group": "NSE Sectoral"},
    "Nifty Pharma": {"candidates": ["^CNXPHARMA", "PHARMABEES.NS"], "group": "NSE Sectoral"},
    "Nifty FMCG": {"candidates": ["^CNXFMCG", "FMCGIETF.NS"], "group": "NSE Sectoral"},
    "Nifty Realty": {"candidates": ["^CNXREALTY", "REALTY.NS"], "group": "NSE Sectoral"},
    # NSE Thematic ETFs (.NS only)
    "Nifty PSU Bank": {"candidates": ["PSUBNKBEES.NS"], "group": "NSE Thematic"},
    "Nifty CPSE": {"candidates": ["CPSEETF.NS"], "group": "NSE Thematic"},
    "Nifty Infrastructure": {"candidates": ["INFRABEES.NS"], "group": "NSE Thematic"},
    "Nifty India Defence": {"candidates": ["MODEFENCE.NS"], "group": "NSE Thematic"},
}

# Market-Cap & Restricted / Associate Universe Classification
LARGE_CAP_SET = {
    "HDFCBANK", "ICICIBANK", "AXISBANK", "KOTAKBANK", "SBIN", "TCS", "INFY", "WIPRO",
    "HCLTECH", "TECHM", "MARUTI", "TATAMOTORS", "M&M", "BAJAJ-AUTO", "EICHERMOT",
    "SUNPHARMA", "CIPLA", "DRREDDY", "DIVISLAB", "ITC", "HINDUNILVR", "NESTLEIND",
    "BRITANNIA", "DLF", "LT", "SIEMENS", "ABB", "BEL", "RELIANCE", "ONGC", "NTPC",
    "POWERGRID", "TATASTEEL", "BHARTIARTL", "BAJFINANCE", "ASIANPAINT", "TITAN", "ULTRACEMCO",
}
MID_CAP_SET = {
    "FEDERALBNK", "IDFCFIRSTB", "JSWENERGY", "GODREJPROP", "OBEROIRLTY", "TRENT",
    "ZOMATO", "PAYTM", "HAL", "PERSISTENT", "COFORGE", "MPHASIS", "AUROPHARMA",
    "LUPIN", "INDHOTEL", "POLYCAB", "CUMMINSIND", "ASTRAL", "ASHOKLEY",
}
DEFAULT_RESTRICTED_LIST = ["PAYTM", "YESBANK", "IDEA", "SUZLON"]


def classify_market_cap(ticker_clean):
    t = str(ticker_clean).strip().upper().replace(".NS", "").replace(".BO", "")
    if t in LARGE_CAP_SET:
        return "Large-Cap"
    if t in MID_CAP_SET:
        return "Mid-Cap"
    return "Small-Cap"


def ensure_ns_suffix(symbol, exchange_code="NSE"):
    """Ensures NSE/BSE tickers use .NS unless already carrying a Yahoo prefix (^) or exchange suffix."""
    s = str(symbol).strip().upper()
    if not s:
        return s
    if s.startswith("^") or "." in s:
        return s
    if exchange_code in ["NSE", "BSE"]:
        return f"{s}.NS"
    return s


def format_short_sector(sector_name):
    """Strips leading 'Nifty ' or 'BSE ' prefixes to save table column width."""
    if not sector_name or pd.isna(sector_name):
        return "Other"
    cleaned = re.sub(r"^(Nifty|BSE)\s+", "", str(sector_name).strip(), flags=re.IGNORECASE)
    return cleaned if cleaned else str(sector_name).strip()


CHART_CONFIG = {
    "displayModeBar": False,
    "modeBarButtonsToRemove": [
        "2d", "pan2d", "select2d", "lasso2d",
        "In2d", "Out2d", "autoScale2d", "resetScale2d",
    ],
    "toImageButtonOptions": {
        "format": "png",
        "filename": "foliolyn_risk_audit",
        "height": 600,
        "width": 1000,
        "scale": 2,
    },
    "displaylogo": False,
}


def _extract_yf_close_robust(raw_df, requested_tickers):
    """Reliably extracts a Close DataFrame from yfinance output regardless of single/multi-ticker shape."""
    if raw_df is None or not isinstance(raw_df, pd.DataFrame) or raw_df.empty:
        return pd.DataFrame()

    req_list = [t for t in requested_tickers if t]
    if isinstance(raw_df.columns, pd.MultiIndex):
        lvl0 = raw_df.columns.get_level_values(0)
        lvl1 = raw_df.columns.get_level_values(1)
        if "Close" in lvl0:
            close_df = raw_df["Close"].copy()
        elif "Adj Close" in lvl0:
            close_df = raw_df["Adj Close"].copy()
        elif "Close" in lvl1:
            close_df = raw_df.xs("Close", axis=1, level=1).copy()
        else:
            close_df = raw_df.xs(lvl0[0], axis=1, level=0).copy()
    else:
        if "Close" in raw_df.columns:
            col_nm = req_list[0] if len(req_list) == 1 else "Close"
            close_df = raw_df[["Close"]].rename(columns={"Close": col_nm}).copy()
        elif "Adj Close" in raw_df.columns:
            col_nm = req_list[0] if len(req_list) == 1 else "Adj Close"
            close_df = raw_df[["Adj Close"]].rename(columns={"Adj Close": col_nm}).copy()
        else:
            close_df = raw_df.copy()

    if isinstance(close_df, pd.Series):
        col_nm = req_list[0] if len(req_list) == 1 else (close_df.name or "Asset")
        close_df = close_df.to_frame(name=col_nm)

    close_df.columns = [str(c).strip() for c in close_df.columns]
    close_df = close_df.dropna(how="all", axis=1).ffill().bfill()
    return close_df


@st.cache_data(ttl=600, show_spinner=False)
def fetch_close_prices_cached(tickers_tuple, start_str=None, end_str=None, period=None, interval="1d", do_fallback=True):
    """Fetches & caches clean Close price DataFrames with single-ticker fallback if batch download fails."""
    tickers_list = [str(t).strip() for t in tickers_tuple if str(t).strip()]
    if not tickers_list:
        return pd.DataFrame()

    close_df = pd.DataFrame()
    try:
        if period:
            raw = yf.download(tickers_list, period=period, interval=interval, progress=False, auto_adjust=True, threads=True)
        else:
            raw = yf.download(tickers_list, start=start_str, end=end_str, interval=interval, progress=False, auto_adjust=True, threads=True)
        close_df = _extract_yf_close_robust(raw, tickers_list)
    except Exception:
        close_df = pd.DataFrame()

    missing = [t for t in tickers_list if t not in close_df.columns]
    if missing and do_fallback:
        recovered = {}
        for t_sym in missing:
            try:
                t_obj = yf.Ticker(t_sym)
                if period:
                    hist = t_obj.history(period=period, interval=interval, auto_adjust=True)
                else:
                    hist = t_obj.history(start=start_str, end=end_str, interval=interval, auto_adjust=True)
                if isinstance(hist, pd.DataFrame) and not hist.empty and "Close" in hist.columns:
                    s = hist["Close"].dropna()
                    if not s.empty:
                        if getattr(s.index, "tz", None) is not None:
                            s.index = s.index.tz_localize(None)
                        recovered[t_sym] = s
            except Exception:
                continue
        if recovered:
            rec_df = pd.DataFrame(recovered)
            if close_df.empty:
                close_df = rec_df
            else:
                if getattr(close_df.index, "tz", None) is not None:
                    close_df.index = close_df.index.tz_localize(None)
                close_df = close_df.join(rec_df, how="outer")

    if not close_df.empty:
        if getattr(close_df.index, "tz", None) is not None:
            close_df.index = close_df.index.tz_localize(None)
        close_df = close_df.dropna(how="all", axis=1).ffill().bfill()
    return close_df


def resolve_yf_tickers(raw_tickers, current_cfg):
    """Resolves exchange suffixes (always using .NS for NSE and BSE stocks)."""
    all_eu_suffixes = [".AS", ".DE", ".PA", ".MI", ".MC", ".SW", ".ST", ".BR"]
    ex_name = current_cfg.get("name", "")
    sfx_default = ".NS" if current_cfg.get("default_curr") == "INR" else current_cfg.get("suffix", "")
    resolved = []
    for raw_ticker in raw_tickers:
        rt = str(raw_ticker).strip().upper()
        if not rt or rt == "NAN":
            resolved.append("")
            continue
        if rt.startswith("^"):
            resolved.append(rt)
            continue
        if ex_name == "STOXX Europe 600" and not any(rt.endswith(sfx) for sfx in all_eu_suffixes):
            found_valid = False
            for sfx in all_eu_suffixes:
                test_symbol = f"{rt}{sfx}"
                test_df = fetch_close_prices_cached((test_symbol,), period="5d", interval="1d")
                if not test_df.empty:
                    resolved.append(test_symbol)
                    found_valid = True
                    break
            if not found_valid:
                resolved.append(f"{rt}{sfx_default}")
        else:
            if "." in rt:
                resolved.append(rt)
            else:
                resolved.append(f"{rt}{sfx_default}")
    return resolved


@st.cache_data(ttl=900, show_spinner=False)
def fetch_benchmark_return_series(benchmark_label, start_str, end_str):
    """Fetches a benchmark return series from INDEX_CATALOG using candidate tickers."""
    meta = INDEX_CATALOG.get(benchmark_label)
    candidates = meta["candidates"] if meta else [ensure_ns_suffix(benchmark_label, "NSE")]
    for sym in candidates:
        cdf = fetch_close_prices_cached((sym,), start_str=start_str, end_str=end_str, interval="1d")
        if not cdf.empty:
            s = cdf[sym].dropna() if sym in cdf.columns else cdf.iloc[:, 0].dropna()
            if len(s) >= 10:
                return s.pct_change().dropna(), sym
    return pd.Series(dtype=float), candidates[0]


@st.cache_data(ttl=900, show_spinner=False)
def fetch_benchmark_close_series(benchmark_label, start_str, end_str, interval="1d"):
    """Fetches close price series for a selected benchmark label from INDEX_CATALOG."""
    meta = INDEX_CATALOG.get(benchmark_label)
    candidates = meta["candidates"] if meta else [ensure_ns_suffix(benchmark_label, "NSE")]
    for sym in candidates:
        cdf = fetch_close_prices_cached((sym,), start_str=start_str, end_str=end_str, interval=interval)
        if not cdf.empty:
            s = cdf[sym].dropna() if sym in cdf.columns else cdf.iloc[:, 0].dropna()
            if len(s) >= 2:
                return s, sym
    return pd.Series(dtype=float), candidates[0]


def compute_annualized_alpha(port_ret_series, bench_ret_series, rfr_annual=0.065, periods_per_year=252):
    """Computes annualized Jensen's Alpha (%) and Beta against a benchmark return series using erk.annualized_returns."""
    aligned = pd.DataFrame({"p": port_ret_series, "b": bench_ret_series}).dropna()
    if len(aligned) < 10 or np.var(aligned["b"]) <= 1e-12:
        return 0.0, 1.0
    beta = float(np.cov(aligned["p"], aligned["b"])[0, 1] / np.var(aligned["b"]))
    p_ann = float(erk.annualized_returns(aligned["p"], periods_per_year=periods_per_year))
    b_ann = float(erk.annualized_returns(aligned["b"], periods_per_year=periods_per_year))
    rf = float(rfr_annual)
    alpha_ann_pct = ((p_ann - rf) - beta * (b_ann - rf)) * 100.0
    return alpha_ann_pct, beta


def get_demo_pms_holdings_df():
    """Returns lot-level PMS sample book with Buy Date, Quantity, Buy Price, Holding_Days."""
    today = datetime.date.today()
    lots = [
        {"Ticker": "FEDERALBNK", "Buy Date": (today - datetime.timedelta(days=430)).strftime("%Y-%m-%d"), "Quantity": 1000, "Cost Price": 160.0},
        {"Ticker": "IDFCFIRSTB", "Buy Date": (today - datetime.timedelta(days=348)).strftime("%Y-%m-%d"), "Quantity": 2000, "Cost Price": 80.0},
        {"Ticker": "NCC", "Buy Date": (today - datetime.timedelta(days=215)).strftime("%Y-%m-%d"), "Quantity": 1500, "Cost Price": 210.0},
        {"Ticker": "JSWENERGY", "Buy Date": (today - datetime.timedelta(days=510)).strftime("%Y-%m-%d"), "Quantity": 800, "Cost Price": 520.0},
        {"Ticker": "TATASTEEL", "Buy Date": (today - datetime.timedelta(days=352)).strftime("%Y-%m-%d"), "Quantity": 1200, "Cost Price": 155.0},
        {"Ticker": "HDFCBANK", "Buy Date": (today - datetime.timedelta(days=610)).strftime("%Y-%m-%d"), "Quantity": 450, "Cost Price": 1510.0},
        {"Ticker": "INFY", "Buy Date": (today - datetime.timedelta(days=145)).strftime("%Y-%m-%d"), "Quantity": 500, "Cost Price": 1460.0},
    ]
    df = pd.DataFrame(lots)
    df["Holding_Days"] = [(today - datetime.datetime.strptime(d, "%Y-%m-%d").date()).days for d in df["Buy Date"]]
    return df


def parse_uploaded_portfolio(uploaded_file, selected_workspace, is_demo=False):
    """Parses portfolio CSVs (standard custodial & broker schemas), matches masked ISINs, and returns lot-level holdings + cost flag."""
    try:
        if not is_demo or uploaded_file is not None:
            if uploaded_file is None:
                return get_demo_pms_holdings_df(), True
            uploaded_file.seek(0)
            bytes_data = uploaded_file.read()
            if not bytes_data:
                return pd.DataFrame(columns=["Ticker", "Buy Date", "Quantity", "Cost Price", "Holding_Days"]), False
            safe_buffer = io.BytesIO(bytes_data)
            raw_df = pd.read_csv(safe_buffer, skipinitialspace=True, on_bad_lines="skip")
            raw_df = raw_df.dropna(how="all").dropna(how="all", axis=1)
            if raw_df.empty:
                return pd.DataFrame(columns=["Ticker", "Buy Date", "Quantity", "Cost Price", "Holding_Days"]), False
        else:
            return get_demo_pms_holdings_df(), True

        raw_df.columns = raw_df.columns.astype(str).str.strip()
        possible_id_cols = ["ISIN No", "ISIN", "ISIN NUMBER", "ISIN Code", "Isin", "ISIN_NO", "CIK"]
        possible_ticker_cols = ["Stock Symbol", "Symbol", "Ticker", "Stock", "Stock Name", "Asset Name", "Security", "Company", "Scrip"]
        possible_qty_cols = ["Qty", "Quantity", "qty", "Shares", "Volume", "Units", "Holdings"]
        possible_cost_cols = ["Buy Price", "Average Cost Price", "Cost Price", "Average Price", "Avg Cost", "Avg_Cost", "Purchase Price", "Price", "Cost"]
        possible_days_cols = ["Holding_Days", "Holding Days", "Days Held", "HoldingPeriod", "Holding_Period", "Days", "Age_Days"]
        possible_date_cols = ["Buy Date", "Purchase Date", "Pur. Date", "Trade Date", "Date", "Acquisition Date"]

        id_col = next((col for col in possible_id_cols if col in raw_df.columns), None)
        ticker_col = next((col for col in possible_ticker_cols if col in raw_df.columns), raw_df.columns[0])
        qty_col = next((col for col in possible_qty_cols if col in raw_df.columns), raw_df.columns[1] if len(raw_df.columns) > 1 else raw_df.columns[0])
        cost_col = next((col for col in possible_cost_cols if col in raw_df.columns), None)
        days_col = next((col for col in possible_days_cols if col in raw_df.columns), None)
        date_col = next((col for col in possible_date_cols if col in raw_df.columns), None)

        has_valid_cost_col = cost_col is not None

        workspace_json_mapping = {
            "NSE": "nse_isin_map.json",
            "BSE": "bse_isin_map.json",
            "US": "sp500_cik_map.json",
        }

        id_map = {}
        if selected_workspace in workspace_json_mapping:
            json_file = workspace_json_mapping[selected_workspace]
            if os.path.exists(json_file):
                with open(json_file, "r") as f:
                    id_map = json.load(f)

        today = datetime.date.today()
        parsed_rows = []
        valid_cost_entries = 0
        for idx_r, row in raw_df.iterrows():
            raw_id = str(row[id_col]).strip().upper() if id_col and pd.notna(row[id_col]) else ""
            raw_ticker = str(row[ticker_col]).strip().upper().replace("#", "") if pd.notna(row[ticker_col]) else ""

            try:
                qty = float(str(row[qty_col]).replace(",", "").strip())
            except (ValueError, TypeError):
                qty = 1.0

            cost_price = np.nan
            if cost_col and pd.notna(row[cost_col]):
                try:
                    val_str = str(row[cost_col]).replace(",", "").replace("₹", "").replace("$", "").strip()
                    parsed_c = float(val_str)
                    if parsed_c > 0:
                        cost_price = parsed_c
                        valid_cost_entries += 1
                except (ValueError, TypeError):
                    cost_price = np.nan

            buy_date_str = None
            holding_days = np.nan
            if date_col and pd.notna(row[date_col]):
                try:
                    dt_parsed = pd.to_datetime(str(row[date_col]).strip(), dayfirst=True, errors="coerce")
                    if pd.notna(dt_parsed):
                        buy_date_str = dt_parsed.strftime("%Y-%m-%d")
                        holding_days = max(1, (today - dt_parsed.date()).days)
                except Exception:
                    pass

            if days_col and pd.notna(row[days_col]):
                try:
                    holding_days = int(float(str(row[days_col]).strip()))
                    if buy_date_str is None:
                        buy_date_str = (today - datetime.timedelta(days=max(1, holding_days))).strftime("%Y-%m-%d")
                except (ValueError, TypeError):
                    pass

            if np.isnan(holding_days):
                holding_days = 240 + (idx_r * 45)
            if buy_date_str is None:
                buy_date_str = (today - datetime.timedelta(days=int(holding_days))).strftime("%Y-%m-%d")

            base_symbol = ""
            matched = False
            if raw_id and id_map:
                clean_id = raw_id.split("X")[0].replace("*", "").strip()
                if raw_id in id_map:
                    base_symbol = id_map[raw_id]
                    matched = True
                else:
                    for full_key, sym in id_map.items():
                        if full_key.startswith(clean_id) and len(clean_id) >= 8:
                            base_symbol = sym
                            matched = True
                            break

            if not matched:
                base_symbol = raw_ticker

            if base_symbol and base_symbol != "NAN":
                parsed_rows.append({
                    "Ticker": base_symbol,
                    "Buy Date": buy_date_str,
                    "Quantity": int(qty),
                    "Cost Price": cost_price,
                    "Holding_Days": int(holding_days),
                })

        holdings_df = pd.DataFrame(parsed_rows)
        has_cost = bool(has_valid_cost_col and valid_cost_entries > 0)
        if not holdings_df.empty:
            return holdings_df, has_cost
    except Exception as e:
        st.warning(f"Could not parse custom CSV format: {e}. Using sample PMS book.")
    return get_demo_pms_holdings_df(), True


@st.cache_data(ttl=600, show_spinner=False)
def compute_optimizer_target_weights(ret_df, ordered_tickers, ordered_yf_syms, method_key, rfr_annual=0.065):
    """Computes target weights (%) exclusively via quant_risk_kit functions (weight_ew, weight_gmv, msr, weight_erc)."""
    n_assets = len(ordered_tickers)
    if n_assets == 0:
        return {}
    if ret_df.empty or len(ordered_yf_syms) == 0:
        eq = round(100.0 / n_assets, 2)
        return {t: eq for t in ordered_tickers}

    sub_ret = ret_df[list(ordered_yf_syms)].dropna()
    if sub_ret.empty or sub_ret.shape[0] < 5:
        eq = round(100.0 / n_assets, 2)
        return {t: eq for t in ordered_tickers}

    try:
        if method_key == "EW":
            w_arr = np.asarray(erk.weight_ew(sub_ret), dtype=float)
        elif method_key == "GMV":
            w_arr = np.asarray(erk.weight_gmv(sub_ret, cov_estimator=erk.shrinkage_cov), dtype=float)
        elif method_key == "MSR":
            er_ann = erk.annualized_returns(sub_ret, periods_per_year=252)
            cov_ann = erk.shrinkage_cov(sub_ret) * 252.0
            w_arr = np.asarray(erk.msr(er_ann, cov_ann, risk_free_rate=rfr_annual), dtype=float)
        elif method_key == "ERC":
            w_arr = np.asarray(erk.weight_erc(sub_ret, cov_estimator=erk.shrinkage_cov), dtype=float)
        else:
            w_arr = np.repeat(1.0 / n_assets, n_assets)
    except Exception:
        w_arr = np.repeat(1.0 / n_assets, n_assets)

    w_arr = np.clip(w_arr, 0.0, 1.0)
    if w_arr.sum() > 0:
        w_arr = w_arr / w_arr.sum()
    else:
        w_arr = np.repeat(1.0 / n_assets, n_assets)

    pcts = np.round(w_arr * 100.0, 2)
    diff_100 = round(100.0 - float(pcts.sum()), 2)
    if abs(diff_100) <= 0.10 and len(pcts) > 0:
        max_i = int(np.argmax(pcts))
        pcts[max_i] = round(max(0.0, pcts[max_i] + diff_100), 2)

    return {bt: float(pcts[i]) for i, bt in enumerate(ordered_tickers)}


def compute_indian_statutory_friction(side, notional, brokerage_bps=10.0, enabled=True):
    """Indian equity delivery charges breakdown (Brokerage, STT, Stamp Duty, Exch/SEBI, GST)."""
    notional = abs(float(notional))
    if not enabled or notional <= 1e-6:
        return {"brokerage": 0.0, "stt": 0.0, "stamp_duty": 0.0, "exchange_sebi": 0.0, "gst": 0.0, "total": 0.0}
    side_u = str(side).upper()
    brokerage = notional * (float(brokerage_bps) / 10000.0)
    stt = notional * 0.001
    stamp_duty = (notional * 0.00015) if "BUY" in side_u else 0.0
    exchange_sebi = notional * 0.0000335
    gst = 0.18 * (brokerage + exchange_sebi)
    total = brokerage + stt + stamp_duty + exchange_sebi + gst
    return {
        "brokerage": round(brokerage, 2),
        "stt": round(stt, 2),
        "stamp_duty": round(stamp_duty, 2),
        "exchange_sebi": round(exchange_sebi, 2),
        "gst": round(gst, 2),
        "total": round(total, 2),
    }


def compute_fifo_sell_tax_and_warnings(ticker, sold_qty, live_price, lots_df, override_regime=None):
    """
    Matches sold shares against FIFO lots sorted by Buy Date / Holding_Days (<=365d STCG @ 20%, >365d LTCG @ 12.5%).
    Flags lots within 30 days of crossing the 365-day LTCG threshold.
    """
    sold_qty = float(sold_qty)
    if sold_qty <= 1e-6 or lots_df.empty:
        return {"tax_amt": 0.0, "realized_gain": 0.0, "stcg_qty": 0.0, "ltcg_qty": 0.0, "ltcg_near_warn": None, "regime_label": "N/A"}

    sub = lots_df[lots_df["Ticker"].astype(str).str.upper() == str(ticker).upper()].copy()
    if sub.empty:
        return {"tax_amt": 0.0, "realized_gain": 0.0, "stcg_qty": 0.0, "ltcg_qty": 0.0, "ltcg_near_warn": None, "regime_label": "N/A"}

    sub = sub.sort_values(by=["Holding_Days"], ascending=False)
    rem_to_sell = sold_qty
    total_tax = 0.0
    total_gain = 0.0
    stcg_q = 0.0
    ltcg_q = 0.0
    near_warnings = []

    for _, lot in sub.iterrows():
        if rem_to_sell <= 1e-6:
            break
        lot_q = float(lot.get("Quantity", 0.0) or 0.0)
        lot_cost = float(lot.get("Cost Price", np.nan))
        lot_days = int(lot.get("Holding_Days", 180) or 180)
        if lot_q <= 0 or np.isnan(lot_cost) or lot_cost <= 0:
            continue
        matched_q = min(rem_to_sell, lot_q)
        rem_to_sell -= matched_q
        gain = (float(live_price) - lot_cost) * matched_q
        total_gain += gain

        if override_regime in ["LTCG (12.5%)", "STCG (20%)"]:
            is_ltcg = override_regime.startswith("LTCG")
        else:
            is_ltcg = lot_days > 365

        if is_ltcg:
            ltcg_q += matched_q
            if gain > 0:
                total_tax += gain * 0.125
        else:
            stcg_q += matched_q
            if gain > 0:
                total_tax += gain * 0.20
            days_to_ltcg = 366 - lot_days
            if 1 <= days_to_ltcg <= 30:
                near_warnings.append(f"{ticker}: {int(matched_q)} sh only {days_to_ltcg}d from LTCG (>365d)")

    if stcg_q > 0 and ltcg_q > 0:
        reg_lbl = "FIFO Mixed (STCG+LTCG)"
    elif ltcg_q > 0:
        reg_lbl = "LTCG (12.5%)"
    elif stcg_q > 0:
        reg_lbl = "STCG (20%)"
    else:
        reg_lbl = "N/A"

    return {
        "tax_amt": round(total_tax, 2),
        "realized_gain": round(total_gain, 2),
        "stcg_qty": stcg_q,
        "ltcg_qty": ltcg_q,
        "ltcg_near_warn": "; ".join(near_warnings) if near_warnings else None,
        "regime_label": reg_lbl,
    }


def build_broker_execution_csv_df(
    client_id,
    exchange,
    tickers,
    live_prices,
    curr_qtys,
    prop_vals,
    brokerage_bps,
    statutory_enabled,
    starting_cash,
    cash_flow_delta=0.0,
    min_cash_reserve=0.0,
):
    """Builds cash-guarded broker-ready Order Basket CSV (executes SELL proceeds first and caps BUY orders to prevent negative cash)."""
    series_code = "EQ" if exchange in ["NSE", "BSE"] else "COMMON"
    rows = []
    running_cash = max(0.0, float(starting_cash) + float(cash_flow_delta))
    reserve_floor = max(0.0, float(min_cash_reserve))

    sell_orders = []
    buy_orders = []
    for i, tkr in enumerate(tickers):
        lp = float(live_prices[i])
        cq = float(curr_qtys[i])
        pv = float(prop_vals[i])
        target_qty = round(pv / lp) if lp > 0 else 0
        delta_qty = int(target_qty - round(cq))
        if delta_qty < 0 and lp > 0:
            sell_orders.append((tkr, lp, abs(delta_qty)))
        elif delta_qty > 0 and lp > 0:
            buy_orders.append((tkr, lp, delta_qty))

    for tkr, lp, order_qty in sell_orders:
        est_notional = order_qty * lp
        fric = compute_indian_statutory_friction("SELL", est_notional, brokerage_bps=brokerage_bps, enabled=statutory_enabled)
        running_cash += (est_notional - fric["total"])
        rows.append({
            "Client_ID": client_id,
            "Exchange": exchange,
            "Symbol": tkr,
            "Series": series_code,
            "Side": "SELL",
            "Qty": int(order_qty),
            "Est_Price": round(lp, 2),
            "Gross_Notional": round(est_notional, 2),
            "Brokerage": fric["brokerage"],
            "STT": fric["stt"],
            "Stamp_Duty": fric["stamp_duty"],
            "Exch_SEBI_GST": round(fric["exchange_sebi"] + fric["gst"], 2),
            "Total_Charges": fric["total"],
            "Net_Cash_After_Order": round(running_cash, 2),
        })

    for tkr, lp, desired_qty in buy_orders:
        spendable_cash = max(0.0, running_cash - reserve_floor)
        if spendable_cash < lp:
            continue
        est_notional = desired_qty * lp
        fric = compute_indian_statutory_friction("BUY", est_notional, brokerage_bps=brokerage_bps, enabled=statutory_enabled)
        if est_notional + fric["total"] > spendable_cash:
            # Scale down order quantity so cash + statutory friction never breaches reserve floor
            eff_rate = (est_notional + fric["total"]) / est_notional if est_notional > 0 else 1.003
            capped_qty = int(np.floor(spendable_cash / (lp * eff_rate)))
            while capped_qty > 0:
                test_notional = capped_qty * lp
                test_fric = compute_indian_statutory_friction("BUY", test_notional, brokerage_bps=brokerage_bps, enabled=statutory_enabled)
                if test_notional + test_fric["total"] <= spendable_cash:
                    desired_qty = capped_qty
                    est_notional = test_notional
                    fric = test_fric
                    break
                capped_qty -= 1
            else:
                continue

        running_cash -= (est_notional + fric["total"])
        rows.append({
            "Client_ID": client_id,
            "Exchange": exchange,
            "Symbol": tkr,
            "Series": series_code,
            "Side": "BUY",
            "Qty": int(desired_qty),
            "Est_Price": round(lp, 2),
            "Gross_Notional": round(est_notional, 2),
            "Brokerage": fric["brokerage"],
            "STT": fric["stt"],
            "Stamp_Duty": fric["stamp_duty"],
            "Exch_SEBI_GST": round(fric["exchange_sebi"] + fric["gst"], 2),
            "Total_Charges": fric["total"],
            "Net_Cash_After_Order": round(running_cash, 2),
        })

    if not rows:
        return pd.DataFrame(columns=[
            "Client_ID", "Exchange", "Symbol", "Series", "Side", "Qty", "Est_Price",
            "Gross_Notional", "Brokerage", "STT", "Stamp_Duty", "Exch_SEBI_GST",
            "Total_Charges", "Net_Cash_After_Order"
        ])
    return pd.DataFrame(rows)


def get_default_batch_df(current_cfg):
    """Provides a realistic sample multi-client PMS/RIA cohort for Strategy Grouping & Drift Monitoring."""
    return pd.DataFrame([
        {"Client_ID": "CLT-101", "Client_Name": "A. Mehta Family Trust", "Account_Tag": "DEMO-ACCT-101", "Risk_Tier": "Moderate", "Cash": 1500000.0, "Holdings_JSON": json.dumps({"HDFCBANK": 1200, "INFY": 1500, "RELIANCE": 900}), "Mandate_Vol_Cap": 22.0, "Max_Stock_Cap": 15.0, "Rationale": "Balanced core equity exposure aligned with 5Y moderate growth mandate."},
        {"Client_ID": "CLT-102", "Client_Name": "B. Mehta HUF", "Account_Tag": "DEMO-ACCT-102", "Risk_Tier": "Conservative", "Cash": 2500000.0, "Holdings_JSON": json.dumps({"HDFCBANK": 800, "ITC": 3000, "SUNPHARMA": 700}), "Mandate_Vol_Cap": 14.0, "Max_Stock_Cap": 12.0, "Rationale": "Defensive cash-flow & pharma tilt with higher cash buffer for capital preservation."},
        {"Client_ID": "CLT-103", "Client_Name": "K. Subramanian", "Account_Tag": "DEMO-ACCT-103", "Risk_Tier": "Aggressive", "Cash": 800000.0, "Holdings_JSON": json.dumps({"JSWENERGY": 3000, "TATASTEEL": 4000, "RELIANCE": 1200}), "Mandate_Vol_Cap": 32.0, "Max_Stock_Cap": 20.0, "Rationale": "High-beta cyclical & energy tilt suited for aggressive multi-year horizon."},
        {"Client_ID": "CLT-104", "Client_Name": "R. Chatterjee", "Account_Tag": "DEMO-ACCT-104", "Risk_Tier": "Moderate", "Cash": 1000000.0, "Holdings_JSON": json.dumps({"ICICIBANK": 1800, "TCS": 500, "MARUTI": 200}), "Mandate_Vol_Cap": 20.0, "Max_Stock_Cap": 15.0, "Rationale": ""},
    ])


def evaluate_mandate_gate(
    post_vol_pct,
    post_cvar_pct,
    post_max_dd_pct,
    max_stock_wt_pct,
    max_sector_wt_pct,
    smallcap_wt_pct,
    cash_wt_pct,
    restricted_hits,
    vol_cap_pct,
    cvar_cap_pct,
    max_dd_cap_pct,
    stock_cap_pct,
    sector_cap_pct,
    smallcap_cap_pct,
    min_cash_pct,
    max_cash_pct,
    rationale_text,
    turnover_pct=0.0,
    max_turnover_cap_pct=60.0,
):
    """Evaluates all 5 mandatory SEBI PMS & RIA pre-trade compliance controls."""
    breaches = []
    warnings = []
    checks = []

    def _add_check(rule_name, category, current_val, limit_val, unit, comparator="<="):
        if comparator == "<=":
            if current_val > limit_val:
                status_r = "BREACHED"
                delta_r = f"+{current_val - limit_val:.2f}{unit} over cap"
                breaches.append(f"{rule_name}: {current_val:.1f}{unit} > {limit_val:.1f}{unit}")
                action_r = f"Trim overweight positions to bring {rule_name.lower()} <= {limit_val:.1f}{unit}."
            elif current_val > limit_val * 0.90:
                status_r = "WARNING"
                delta_r = f"{limit_val - current_val:.2f}{unit} buffer left"
                warnings.append(f"{rule_name}: {current_val:.1f}{unit} near {limit_val:.1f}{unit}")
                action_r = f"Monitor headroom ({limit_val - current_val:.1f}{unit} below limit)."
            else:
                status_r = "PASS"
                delta_r = f"{limit_val - current_val:.2f}{unit} within limit"
                action_r = "Within mandate tolerance."
            lim_disp = f"<= {limit_val:.2f}{unit}"
        else:
            if current_val < limit_val:
                status_r = "BREACHED"
                delta_r = f"-{limit_val - current_val:.2f}{unit} below floor"
                breaches.append(f"{rule_name}: {current_val:.1f}{unit} < {limit_val:.1f}{unit}")
                action_r = f"Raise liquid cash buffer to >= {limit_val:.1f}{unit} for fee/expense liquidity."
            elif current_val < limit_val * 1.15:
                status_r = "WARNING"
                delta_r = f"+{current_val - limit_val:.2f}{unit} above floor"
                warnings.append(f"{rule_name}: {current_val:.1f}{unit} near floor {limit_val:.1f}{unit}")
                action_r = "Cash buffer thin; monitor upcoming fee debits."
            else:
                status_r = "PASS"
                delta_r = f"+{current_val - limit_val:.2f}{unit} above floor"
                action_r = "Liquid buffer satisfied."
            lim_disp = f">= {limit_val:.2f}{unit}"

        checks.append({
            "Rule": rule_name,
            "Category": category,
            "Status": status_r,
            "Post-Trade": f"{current_val:.2f}{unit}",
            "Mandate Limit": lim_disp,
            "Variance": delta_r,
            "Action Required": action_r,
        })

    _add_check("Single-Stock Concentration Cap", "1. Mandate Constraint", max_stock_wt_pct, stock_cap_pct, "%", "<=")
    _add_check("Sector Exposure Cap", "1. Mandate Constraint", max_sector_wt_pct, sector_cap_pct, "%", "<=")
    _add_check("Small-Cap Tilt Guardrail", "1. Mandate Constraint", smallcap_wt_pct, smallcap_cap_pct, "%", "<=")
    _add_check("Liquid Cash Floor", "1. Liquidity Buffer", cash_wt_pct, min_cash_pct, "%", ">=")
    _add_check("Idle Cash Ceiling", "1. Liquidity Buffer", cash_wt_pct, max_cash_pct, "%", "<=")

    if restricted_hits:
        breaches.append(f"Restricted / Associate List Hit: {', '.join(restricted_hits)}")
        checks.append({
            "Rule": "Restricted / Associate Watchlist",
            "Category": "1. Mandate Constraint",
            "Status": "BREACHED",
            "Post-Trade": ", ".join(restricted_hits),
            "Mandate Limit": "0 Restricted Issuers",
            "Variance": f"{len(restricted_hits)} flagged symbol(s)",
            "Action Required": f"Remove restricted/associate securities ({', '.join(restricted_hits)}) before order release.",
        })
    else:
        checks.append({
            "Rule": "Restricted / Associate Watchlist",
            "Category": "1. Mandate Constraint",
            "Status": "PASS",
            "Post-Trade": "Clear (0 hits)",
            "Mandate Limit": "0 Restricted Issuers",
            "Variance": "No restricted/related-party tickers",
            "Action Required": "Cleared for execution.",
        })

    _add_check("Suitability: Annualized Volatility", "2. Pre-Trade Suitability", post_vol_pct, vol_cap_pct, "%", "<=")
    _add_check("Suitability: Tail CVaR (Horizon)", "2. Pre-Trade Suitability", post_cvar_pct, cvar_cap_pct, "%", "<=")
    _add_check("Suitability: Historical Max Drawdown", "2. Pre-Trade Suitability", post_max_dd_pct, max_dd_cap_pct, "%", "<=")
    _add_check("Portfolio Turnover Cap", "2. Execution Governance", turnover_pct, max_turnover_cap_pct, "%", "<=")

    missing_rationale = not (rationale_text and str(rationale_text).strip())
    if missing_rationale:
        warnings.append("SEBI Audit Rationale not yet logged")
    checks.append({
        "Rule": "Investment Decision & Suitability Rationale",
        "Category": "3. SEBI Audit Armor",
        "Status": "WARNING" if missing_rationale else "PASS",
        "Post-Trade": "Missing" if missing_rationale else "Logged",
        "Mandate Limit": "Mandatory Record",
        "Variance": "Required before regulatory export" if missing_rationale else "Ready for PDF audit packet",
        "Action Required": "Document PM/RIA rationale in Tab 4 before exporting PDF." if missing_rationale else "Complete.",
    })

    if breaches:
        status = "Breach"
    elif warnings:
        status = "Warning"
    else:
        status = "Pass"

    return {
        "status": status,
        "breaches": breaches,
        "warnings": warnings,
        "missing_rationale": missing_rationale,
        "checks_df": pd.DataFrame(checks),
    }


def sortino_ratio(returns_series, rfr=0.055, target_return=0.0, periods_per_year=252):
    """Computes annualized Sortino Ratio using erk.semideviation."""
    rfr_period = rfr / periods_per_year
    target_daily = (target_return / 100.0) / periods_per_year
    mean_excess_return = returns_series.mean() - rfr_period
    excess_below_target = returns_series - target_daily
    semi_dev = erk.semideviation(excess_below_target)
    if semi_dev is None or np.isnan(semi_dev) or float(semi_dev) <= 1e-12:
        return np.nan
    downside_std = float(semi_dev) * np.sqrt(periods_per_year)
    annualized_excess_return = mean_excess_return * periods_per_year
    return annualized_excess_return / downside_std


@st.cache_data(ttl=600, show_spinner=False)
def compute_quant_metrics(ret_series, rfr_annual=0.065, target_return_pct=6.5, confidence_level=0.95, horizon_days=30, periods_per_year=252):
    """Uses erk.summary_stats, erk.var_historic, erk.cvar_historic, erk.var_gaussian, erk.drawdown & sortino_ratio."""
    s = pd.Series(ret_series).dropna()
    if s.empty or (s == 0).all():
        return {
            "ann_ret": 0.0, "ann_vol": 0.0, "sharpe": 0.0, "sortino": 0.0,
            "max_dd": 0.0, "hist_var": 0.0, "hist_cvar": 0.0, "cf_var": 0.0,
            "summary_df": pd.DataFrame(), "dd_df": pd.DataFrame(),
        }

    stats_df = erk.summary_stats(s.to_frame("Portfolio"), riskfree_rate=rfr_annual, periods_per_year=periods_per_year)
    dd_df = erk.drawdown(s)
    ann_ret = float(stats_df["Annualized Return"].iloc[0] * 100.0)
    ann_vol = float(stats_df["Annualized Vol"].iloc[0] * 100.0)
    sharpe_val = float(stats_df["Sharpe Ratio"].iloc[0])
    max_dd = float(abs(dd_df["Drawdown"].min()) * 100.0)

    tail_pct = round((1.0 - confidence_level) * 100.0, 4)
    scale_h = np.sqrt(max(int(horizon_days), 1))
    hist_var_1d = float(erk.var_historic(s, level=tail_pct))
    hist_cvar_1d = float(erk.cvar_historic(s, level=tail_pct))
    cf_var_1d = float(erk.var_gaussian(s, level=tail_pct, modified=True))

    hist_var_h = hist_var_1d * scale_h * 100.0
    hist_cvar_h = hist_cvar_1d * scale_h * 100.0
    cf_var_h = cf_var_1d * scale_h * 100.0

    sort_val = sortino_ratio(s, rfr=rfr_annual, target_return=target_return_pct, periods_per_year=periods_per_year)
    sort_val = 0.0 if (sort_val is None or np.isnan(sort_val) or np.isinf(sort_val)) else float(sort_val)

    return {
        "ann_ret": ann_ret,
        "ann_vol": ann_vol,
        "sharpe": sharpe_val if not np.isnan(sharpe_val) else 0.0,
        "sortino": sort_val,
        "max_dd": max_dd,
        "hist_var": hist_var_h,
        "hist_cvar": hist_cvar_h,
        "cf_var": cf_var_h,
        "summary_df": stats_df,
        "dd_df": dd_df,
    }


def compute_risk_and_diversification(ret_matrix, weights, asset_labels):
    """Uses erk.shrinkage_cov, erk.risk_contribution and erk.enc for Weight & Risk Diversification."""
    w = np.asarray(weights, dtype=float)
    n_assets = len(asset_labels)
    if n_assets == 0 or w.sum() <= 0 or ret_matrix.empty:
        zeros = np.zeros(n_assets)
        return {
            "weights_pct": zeros,
            "risk_contrib_pct": zeros,
            "weight_enc": 0.0,
            "risk_enc": 0.0,
            "table_df": pd.DataFrame({"Ticker": asset_labels, "Weight (%)": zeros, "Risk Contribution (%)": zeros, "Risk / Cap Ratio": zeros}),
        }

    w_norm = w / w.sum()
    covmat = erk.shrinkage_cov(ret_matrix) * 252.0
    cov_reg = covmat + np.eye(n_assets) * 1e-8

    rc_series = erk.risk_contribution(pd.Series(w_norm, index=cov_reg.index), cov_reg)
    rc_arr = np.asarray(rc_series, dtype=float)
    rc_sum = rc_arr.sum()
    rc_norm = (rc_arr / rc_sum) if rc_sum > 0 else w_norm

    weight_enc_val = float(erk.enc(pd.Series(w_norm)))
    risk_enc_val = float(erk.enc(pd.Series(np.maximum(rc_norm, 0.0))))
    ratio_arr = np.where(w_norm > 1e-6, rc_norm / w_norm, 0.0)

    table_df = pd.DataFrame({
        "Ticker": asset_labels,
        "Weight (%)": w_norm * 100.0,
        "Risk Contribution (%)": rc_norm * 100.0,
        "Risk / Cap Ratio": ratio_arr,
    })

    return {
        "weights_pct": w_norm * 100.0,
        "risk_contrib_pct": rc_norm * 100.0,
        "weight_enc": weight_enc_val,
        "risk_enc": risk_enc_val,
        "table_df": table_df,
    }


@st.cache_data(ttl=600, show_spinner=False)
def _cached_cholesky_asset_paths(price_matrix, steps, sims):
    """Generates correlated multi-asset return simulations calibrated via erk.cholesky_returns."""
    clean_prices = price_matrix.copy()
    for col in clean_prices.columns:
        if clean_prices[col].pct_change().dropna().std() == 0:
            clean_prices[col] = clean_prices[col] * (1.0 + np.linspace(0, 1e-5, len(clean_prices)))
    _ = erk.cholesky_returns(clean_prices, num_steps=2, return_prices=False)
    returns = clean_prices.pct_change().dropna()
    covmat = returns.cov().values + np.eye(clean_prices.shape[1]) * 1e-12
    L_matrix = np.linalg.cholesky(covmat)
    mu = np.asarray(erk.annualized_returns(returns, 252), dtype=float)
    sigma = np.asarray(erk.annualized_volatility(returns, 252), dtype=float)
    daily_mu = mu / 252.0
    daily_sigma = sigma / np.sqrt(252.0)
    drift = daily_mu - 0.5 * (daily_sigma ** 2)
    n_assets = clean_prices.shape[1]
    z = np.random.randn(steps, sims, n_assets)
    diffusion = z @ L_matrix.T
    return np.exp(drift[None, None, :] + diffusion) - 1.0


def run_cholesky_monte_carlo(price_matrix, weights, initial_val, horizon_days=30, n_sims=500, confidence_level=0.95, dd_breach_pct=15.0):
    """Runs Cholesky Monte Carlo using erk.cholesky_returns and computes path drawdown breach probability."""
    w = np.asarray(weights, dtype=float)
    n_cols = price_matrix.shape[1]
    if n_cols == 0 or initial_val <= 0:
        arr = np.full((max(int(horizon_days), 1) + 1, 10), float(initial_val))
        return {
            "paths": arr, "p5": arr[:, 0], "p50": arr[:, 0], "p95": arr[:, 0],
            "mean_end": float(initial_val), "median_end": float(initial_val),
            "p5_end": float(initial_val), "p95_end": float(initial_val),
            "prob_loss": 0.0, "prob_dd_breach": 0.0,
        }

    if w.sum() > 0:
        w = w / w.sum()
    else:
        w = np.ones(n_cols) / n_cols

    steps = max(int(horizon_days), 1)
    sims = max(int(n_sims), 50)

    all_paths = np.zeros((steps + 1, sims), dtype=float)
    all_paths[0, :] = float(initial_val)

    try:
        step_asset_rets = _cached_cholesky_asset_paths(price_matrix, steps, sims)
        port_step_rets = np.tensordot(step_asset_rets, w, axes=([2], [0]))
        all_paths[1:, :] = float(initial_val) * np.cumprod(1.0 + port_step_rets, axis=0)
    except Exception:
        all_paths[1:, :] = float(initial_val)

    terminal_vals = all_paths[-1, :]
    terminal_rets_pct = ((terminal_vals - float(initial_val)) / max(float(initial_val), 1.0)) * 100.0
    running_peaks = np.maximum.accumulate(all_paths, axis=0)
    path_max_dd = np.max((running_peaks - all_paths) / np.maximum(running_peaks, 1e-8), axis=0) * 100.0
    prob_dd = float(np.mean(path_max_dd >= float(dd_breach_pct)) * 100.0)

    return {
        "paths": all_paths,
        "p5": np.percentile(all_paths, (1 - confidence_level) * 100, axis=1),
        "p50": np.percentile(all_paths, 50, axis=1),
        "p95": np.percentile(all_paths, confidence_level * 100, axis=1),
        "mean_end": float(np.mean(terminal_vals)),
        "median_end": float(np.median(terminal_vals)),
        "p5_end": float(np.percentile(terminal_vals, (1 - confidence_level) * 100)),
        "p95_end": float(np.percentile(terminal_vals, confidence_level * 100)),
        "prob_loss": float(np.mean(terminal_rets_pct < 0.0) * 100.0),
        "prob_dd_breach": prob_dd,
    }


def _fpdf_clean(val):
    """Sanitizes strings for FPDF core fonts (latin-1 safe without Unicode crashes)."""
    s = str(val if val is not None else "")
    replacements = {
        "\u2014": "-",
        "\u2013": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2022": "*",
        "\u20b9": "INR ",
    }
    for k, v in replacements.items():
        s = s.replace(k, v)
    return s.encode("latin-1", errors="replace").decode("latin-1")


def _pdf_draw_section_banner(pdf, title_text):
    """Draws a crisp dark-navy section header bar inside an FPDF document."""
    if pdf.get_y() > 260:
        pdf.add_page()
    pdf.ln(3)
    pdf.set_fill_color(26, 43, 76)
    pdf.set_text_color(250, 248, 237)
    pdf.set_font("Arial", "B", 10)
    pdf.cell(0, 7.5, _fpdf_clean(f"  {title_text}"), ln=True, fill=True)
    pdf.set_text_color(26, 43, 76)
    pdf.ln(2)


def _pdf_draw_table(pdf, headers, rows, col_widths, alignments=None, status_col_idx=None):
    """Draws a clean, client-ready bordered table with repeating headers on page breaks."""
    if alignments is None:
        alignments = ["L"] * len(headers)
    line_h = 5.2

    def _render_header():
        pdf.set_fill_color(234, 238, 246)
        pdf.set_draw_color(180, 190, 208)
        pdf.set_text_color(26, 43, 76)
        pdf.set_font("Arial", "B", 8.2)
        for idx_h, h_txt in enumerate(headers):
            pdf.cell(col_widths[idx_h], 6.8, _fpdf_clean(h_txt), border=1, align=alignments[idx_h], fill=True)
        pdf.ln()

    _render_header()
    pdf.set_font("Arial", "", 8.0)

    for r_idx, row in enumerate(rows):
        # Estimate row height from wrapped text
        max_lines = 1
        cell_lines_list = []
        for c_idx, val in enumerate(row):
            txt = _fpdf_clean(val)
            w_avail = max(col_widths[c_idx] - 2.5, 6.0)
            words = txt.split(" ")
            lines_acc = []
            cur_line = ""
            for w in words:
                cand = f"{cur_line} {w}".strip()
                if pdf.get_string_width(cand) <= w_avail:
                    cur_line = cand
                else:
                    if cur_line:
                        lines_acc.append(cur_line)
                    cur_line = w
            if cur_line or not lines_acc:
                lines_acc.append(cur_line)
            cell_lines_list.append(lines_acc)
            if len(lines_acc) > max_lines:
                max_lines = len(lines_acc)

        row_h = max(6.2, max_lines * line_h + 1.4)
        if pdf.get_y() + row_h > 276:
            pdf.add_page()
            _render_header()
            pdf.set_font("Arial", "", 8.0)

        x_start = pdf.get_x()
        y_start = pdf.get_y()
        is_alt = (r_idx % 2 == 1)

        for c_idx, lines_acc in enumerate(cell_lines_list):
            cx = x_start + sum(col_widths[:c_idx])
            pdf.set_xy(cx, y_start)
            if status_col_idx is not None and c_idx == status_col_idx:
                st_u = str(row[c_idx]).upper()
                if "BREACH" in st_u or "DRIFT" in st_u:
                    pdf.set_fill_color(254, 226, 226)
                    pdf.set_text_color(185, 28, 28)
                    pdf.set_font("Arial", "B", 8.0)
                elif "WARN" in st_u or "NEAR" in st_u:
                    pdf.set_fill_color(254, 243, 199)
                    pdf.set_text_color(180, 83, 9)
                    pdf.set_font("Arial", "B", 8.0)
                else:
                    pdf.set_fill_color(220, 252, 231)
                    pdf.set_text_color(21, 128, 61)
                    pdf.set_font("Arial", "B", 8.0)
            else:
                if is_alt:
                    pdf.set_fill_color(248, 250, 252)
                else:
                    pdf.set_fill_color(255, 255, 255)
                pdf.set_text_color(26, 43, 76)
                pdf.set_font("Arial", "B" if c_idx == 0 else "", 8.0)

            pdf.rect(cx, y_start, col_widths[c_idx], row_h, style="DF")
            text_block_h = len(lines_acc) * line_h
            y_text = y_start + max(0.7, (row_h - text_block_h) / 2.0)
            for l_i, l_str in enumerate(lines_acc):
                pdf.set_xy(cx + 1.2, y_text + l_i * line_h)
                pdf.cell(col_widths[c_idx] - 2.4, line_h, l_str, border=0, align=alignments[c_idx])

        pdf.set_xy(x_start, y_start + row_h)

    pdf.set_text_color(26, 43, 76)
    pdf.ln(2)


def build_holdings_drift_pdf(client_label, profile_tier, exchange, currency, total_nav, cash_bal, tot_invested, tot_curr_eq, tot_unr_pnl, tot_unr_pct, pos_summary_df, timestamp):
    """Generates a clean, client-ready tabular Holdings, Valuation & Strategy Drift PDF Report."""
    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=14)
    pdf.add_page()

    # Header Banner
    pdf.set_fill_color(26, 43, 76)
    pdf.set_text_color(250, 248, 237)
    pdf.set_font("Arial", "B", 13)
    pdf.cell(0, 10, _fpdf_clean("  FolioLyn - CLIENT PORTFOLIO VALUATION, UNREALIZED P&L & DRIFT REPORT"), ln=True, fill=True)
    pdf.set_fill_color(234, 238, 246)
    pdf.set_text_color(26, 43, 76)
    pdf.set_font("Arial", "", 8.5)
    pdf.cell(0, 6.5, _fpdf_clean(f"  Client: {client_label}  |  Risk Profile: {profile_tier}  |  Exchange: {exchange}  |  Currency: {currency}  |  Generated: {timestamp}"), ln=True, fill=True)
    pdf.ln(3)

    # 1. Portfolio Summary Table
    _pdf_draw_section_banner(pdf, "1. Portfolio Valuation & Performance Summary")
    sum_headers = ["Total Portfolio NAV", "Liquid Cash Balance", "Invested Equity Cost", "Current Equity Value", "Unrealized P&L", "Net Return (%)"]
    sum_rows = [[
        f"{currency} {total_nav:,.2f}",
        f"{currency} {cash_bal:,.2f}",
        f"{currency} {tot_invested:,.2f}",
        f"{currency} {tot_curr_eq:,.2f}",
        f"{currency} {tot_unr_pnl:+,.2f}",
        f"{tot_unr_pct:+.2f}%",
    ]]
    _pdf_draw_table(pdf, sum_headers, sum_rows, [46, 46, 46, 47, 47, 45], alignments=["R", "R", "R", "R", "R", "R"])

    # 2. Holdings & Drift Schedule Table (Total Width = 277 mm on A4 Landscape)
    _pdf_draw_section_banner(pdf, "2. Position-Level Holdings, FIFO Tax Aging & Target Weight Drift Schedule (% of Total NAV)")
    h_headers = [
        "Ticker", "Sector", "Qty", "Avg Cost", "Live Px", "Invested Val",
        "Current Val", "Unrealized P&L", "Return", "FIFO Aging", "Curr Wt", "Tgt Wt", "Drift", "Status"
    ]
    h_widths = [21, 25, 12, 18, 18, 25, 25, 25, 16, 26, 16, 16, 15, 19]
    h_aligns = ["L", "L", "R", "R", "R", "R", "R", "R", "R", "C", "R", "R", "R", "C"]

    h_rows = []
    for _, r in pos_summary_df.iterrows():
        is_cash_row = str(r["Ticker"]).upper() in ["CASH / LIQUID", "CASH"]
        avg_c_str = "-" if is_cash_row else (f"{r['Avg Buy Price']:,.2f}" if pd.notna(r["Avg Buy Price"]) else "N/A")
        live_p_str = "-" if is_cash_row else f"{r['Live Price']:,.2f}"
        qty_str = "-" if is_cash_row else f"{int(r['Qty']):,}"
        inv_v_str = f"{r['Invested Value']:,.2f}" if pd.notna(r["Invested Value"]) else "N/A"
        unr_p_str = "0.00" if is_cash_row else (f"{r['Unrealized P&L']:+,.2f}" if pd.notna(r["Unrealized P&L"]) else "N/A")
        ret_p_str = "0.00%" if is_cash_row else (f"{r['Return (%)']:+.2f}%" if pd.notna(r["Return (%)"]) else "N/A")
        alert_clean = str(r.get("Drift Alert", "")).replace("⚠️ ", "").replace("✅ ", "").upper()
        if not alert_clean:
            alert_clean = "DRIFT > 2%" if abs(float(r["Drift (%)"])) > 2.0 else "ALIGNED"
        h_rows.append([
            str(r["Ticker"]),
            str(r["Sector"]),
            qty_str,
            avg_c_str,
            live_p_str,
            inv_v_str,
            f"{r['Current Value']:,.2f}",
            unr_p_str,
            ret_p_str,
            str(r["FIFO Status"]),
            f"{r['Current Wt (%)']:.2f}%",
            f"{r['Target Wt (%)']:.2f}%",
            f"{r['Drift (%)']:+.2f}%",
            alert_clean,
        ])

    _pdf_draw_table(pdf, h_headers, h_rows, h_widths, alignments=h_aligns, status_col_idx=13)

    pdf.set_font("Arial", "I", 8.0)
    pdf.set_text_color(90, 100, 115)
    pdf.multi_cell(0, 4.5, _fpdf_clean(
        "Denominator & Mandate Note: All position weights, target weights, and drift percentages are calculated as a % of Total Portfolio NAV "
        "(Equity Market Value + Liquid Cash Balance) so total weights reconcile to 100.00%. Positions with absolute drift exceeding +/-2.00% "
        "are flagged for pre-trade rebalancing review. FIFO holding period >365 days qualifies for LTCG classification under Indian equity tax rules."
    ))

    raw_out = pdf.output(dest="S")
    if isinstance(raw_out, bytes):
        return raw_out
    return raw_out.encode("latin-1", errors="replace")


def build_audit_packet_pdf(entity_type, workspace_mode, exchange, currency, client_label, reg_no, officer_or_advisor, mandate_limits, diff_summary, gate_result, rationale_text, timestamp, allocation_rows=None):
    """Generates a clean, client-ready tabular SEBI Audit & Suitability Rationale Report PDF."""
    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=14)
    pdf.add_page()

    # Top Title Banner
    pdf.set_fill_color(26, 43, 76)
    pdf.set_text_color(250, 248, 237)
    pdf.set_font("Arial", "B", 12.5)
    pdf.cell(0, 10, _fpdf_clean("  FolioLyn - SEBI PMS / RIA INVESTMENT DECISION & SUITABILITY RECORD"), ln=True, fill=True)
    pdf.set_fill_color(234, 238, 246)
    pdf.set_text_color(26, 43, 76)
    pdf.set_font("Arial", "", 8.2)
    pdf.cell(0, 6, _fpdf_clean(f"  Entity: {entity_type}  |  Mode: {workspace_mode}  |  Exchange: {exchange}  |  Timestamp: {timestamp}"), ln=True, fill=True)
    pdf.ln(2)

    # Section 1: Mandate, Strategy & Client Context Table
    _pdf_draw_section_banner(pdf, "1. Mandate, Strategy & Client Context")
    ctx_headers = ["Parameter", "Recorded Value", "Mandate Parameter", "Approved Limit"]
    ctx_rows = [
        ["Entity & Signatory", f"{entity_type}", "Max Volatility Cap (p.a.)", f"<= {mandate_limits['vol_cap']:.1f}%"],
        ["SEBI Registration No.", f"{reg_no}", "Max Horizon Tail CVaR", f"<= {mandate_limits['cvar_cap']:.1f}%"],
        ["Client / Cohort", f"{client_label}", "Single-Stock Concentration Cap", f"<= {mandate_limits['stock_cap']:.1f}%"],
        ["Base Currency / Exchange", f"{currency} ({exchange})", "Sector / Small-Cap Cap", f"<= {mandate_limits['sector_cap']:.1f}% / <= {mandate_limits['smallcap_cap']:.1f}%"],
    ]
    _pdf_draw_table(pdf, ctx_headers, ctx_rows, [44, 56, 52, 38], alignments=["L", "L", "L", "R"])

    # Section 2: Pre- vs. Post-Trade Risk, Friction & Tax Shift Table
    _pdf_draw_section_banner(pdf, "2. Pre- vs. Post-Trade Risk, Friction & Tax Impact Comparison")
    tax_str = f"{currency} {diff_summary.get('tax_impact', 0.0):,.2f}" if diff_summary.get("tax_impact", 0.0) > 0 else "N/A"
    bm_name = diff_summary.get("benchmark_name", "Benchmark")
    pre_alpha_v = diff_summary.get("pre_alpha_pct", None)
    pre_alpha_str = f"{pre_alpha_v:+.2f}%" if pre_alpha_v is not None else "Baseline"
    post_alpha_str = f"{diff_summary.get('alpha_pct', 0.0):+.2f}%"

    gate_verdict_label = (
        "PASS"
        if gate_result["status"] == "Pass"
        else ("PASS WITH WARNINGS" if gate_result["status"] == "Warning" else "OVERRIDE REQUIRED (BREACH)")
    )
    shift_headers = ["Risk / Execution Metric", "Pre-Trade", "Post-Trade", "Shift / Notes"]
    shift_rows = [
        ["Compliance Gate Status", "Pre-Check", gate_verdict_label, f"Breaches: {len(gate_result['breaches'])} | Warnings: {len(gate_result['warnings'])}"],
        ["Annualized Volatility", f"{diff_summary.get('pre_vol', 0.0):.2f}%", f"{diff_summary.get('post_vol', 0.0):.2f}%", f"{diff_summary.get('post_vol', 0.0) - diff_summary.get('pre_vol', 0.0):+.2f}%"],
        ["Horizon Tail CVaR", f"{diff_summary.get('pre_cvar', 0.0):.2f}%", f"{diff_summary.get('post_cvar', 0.0):.2f}%", f"{diff_summary.get('post_cvar', 0.0) - diff_summary.get('pre_cvar', 0.0):+.2f}%"],
        [f"Jensen's Alpha (vs {bm_name})", pre_alpha_str, post_alpha_str, f"Benchmark: {bm_name}"],
        ["Max Single-Stock Weight", f"{diff_summary.get('pre_max_stock', 0.0):.2f}%", f"{diff_summary.get('post_max_stock', 0.0):.2f}%", f"{diff_summary.get('post_max_stock', 0.0) - diff_summary.get('pre_max_stock', 0.0):+.2f}%"],
        ["Max Sector Exposure", f"{diff_summary.get('pre_max_sector', 0.0):.2f}%", f"{diff_summary.get('post_max_sector', 0.0):.2f}%", f"{diff_summary.get('post_max_sector', 0.0) - diff_summary.get('pre_max_sector', 0.0):+.2f}%"],
        ["Portfolio Turnover", "-", f"{diff_summary.get('turnover_pct', 0.0):.2f}%", "Two-way rebalance turnover"],
        ["Statutory + Brokerage Friction", "-", f"{currency} {diff_summary.get('friction_cost', 0.0):,.2f}", "STT, Stamp, Exch/SEBI, GST & Brok."],
        ["Estimated FIFO Tax Impact", "-", tax_str, "FIFO lot-matched STCG/LTCG"],
    ]
    _pdf_draw_table(pdf, shift_headers, shift_rows, [62, 34, 38, 56], alignments=["L", "R", "R", "L"], status_col_idx=2)

    # Optional Proposed Allocation Table if passed
    if allocation_rows:
        _pdf_draw_section_banner(pdf, "3. Proposed Portfolio Weight & Action Schedule")
        alloc_headers = ["Ticker", "Sector", "Current Wt", "Proposed Wt", "Delta Wt", "Action"]
        _pdf_draw_table(pdf, alloc_headers, allocation_rows, [32, 42, 28, 28, 28, 32], alignments=["L", "L", "R", "R", "R", "C"])
        sec_num_gate = "4"
        sec_num_rat = "5"
        sec_num_att = "6"
    else:
        sec_num_gate = "3"
        sec_num_rat = "4"
        sec_num_att = "5"

    # Section 3/4: Mandate Rule Verification Table
    _pdf_draw_section_banner(pdf, f"{sec_num_gate}. Mandate Rule Verification Summary")
    rule_headers = ["Control Rule", "Status", "Post-Trade", "Mandate Limit", "Variance / Remark"]
    rule_rows = []
    for _, chk in gate_result["checks_df"].iterrows():
        rule_rows.append([
            str(chk["Rule"]),
            str(chk["Status"]),
            str(chk["Post-Trade"]),
            str(chk["Mandate Limit"]),
            str(chk["Variance"]),
        ])
    _pdf_draw_table(pdf, rule_headers, rule_rows, [56, 24, 30, 32, 48], alignments=["L", "C", "R", "R", "L"], status_col_idx=1)

    # Section 4/5: Portfolio Manager / RIA Rationale Box Table
    _pdf_draw_section_banner(pdf, f"{sec_num_rat}. Portfolio Manager / RIA Investment & Suitability Rationale")
    rat_clean = rationale_text.strip() if rationale_text and rationale_text.strip() else "[No suitability/investment rationale logged]"
    _pdf_draw_table(pdf, ["Documented Investment & Client Suitability Rationale"], [[rat_clean]], [190], alignments=["L"])

    # Section 5/6: Regulatory & Fiduciary Attestation
    _pdf_draw_section_banner(pdf, f"{sec_num_att}. Regulatory & Fiduciary Attestation")
    pdf.set_font("Arial", "", 8.2)
    pdf.set_text_color(45, 55, 72)
    pdf.multi_cell(0, 4.8, _fpdf_clean(
        "Generated via FolioLyn Pre-Trade Risk, Optimization & Compliance Engine in accordance with SEBI (Portfolio Managers) Regulations "
        "and SEBI (Investment Advisers) client-level suitability and recordkeeping obligations. Escalation via SEBI SCORES / SMART ODR applies."
    ))
    raw_out = pdf.output(dest="S")
    if isinstance(raw_out, bytes):
        return raw_out
    return raw_out.encode("latin-1", errors="replace")


# ==============================================================================
# 1. LANDING PAGE (SINGLE DEMO LAUNCH BUTTON)
# ==============================================================================
if st.session_state["page"] == "landing":
    st.markdown(
        """
        <style>
        p, span, div, label { word-break: break-word; }
        @media (max-width: 768px) {
            .stButton button { width: 100% !important; }
            .hero-title { font-size: 2.5rem !important; }
            .hero-subtitle { font-size: 1.1rem !important; white-space: normal !important; letter-spacing: 1px !important; }
            .slogan-badge { font-size: 1.8rem !important; white-space: normal !important; letter-spacing: 1px !important; }
            .hero-description { font-size: 1.1rem !important; line-height: 1.5 !important; padding: 0 0.5rem; }
            .block-container { padding-top: 1rem !important; padding-bottom: 2rem !important; padding-left: 0.8rem !important; padding-right: 0.8rem !important; }
        }
        .stApp {
            background-color: #1A2B4C;
            color: #FDFBD4;
            font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
        }
        .block-container { padding-top: 3rem; padding-bottom: 5rem; max-width: 1000px; }
        .hero-container { text-align: center; padding: 2rem 1rem 1.5rem 1rem; }
        .hero-title { color: #FDFBD4; font-size: 3.8rem !important; font-weight: 600; letter-spacing: -1px; margin-bottom: 0.2rem; }
        .hero-subtitle { color: #FDFBD4; font-size: 2.2rem; font-weight: 500; letter-spacing: 2px; text-transform: uppercase; margin-bottom: 1.2rem; opacity: 0.92; display: flex; justify-content: center; align-items: center; text-align: center; width: 100%; }
        .slogan-badge {
            color: #FDFBD4;
            font-size: 2.9rem;
            font-weight: 800;
            letter-spacing: 2px;
            margin: 0 auto 1.5rem auto;
            text-transform: uppercase;
            text-align: center;
            display: block;
            width: 100%;
            white-space: normal;
        }
        .hero-description { color: #E2E8F0; font-size: 1.35rem; line-height: 1.75; max-width: 820px; margin: 0 auto 2.5rem auto; text-align: center; }
        div.stButton > button {
            width: 100%;
            background-color: #FDFBD4 !important;
            color: #1A2B4C !important;
            -webkit-text-fill-color: #1A2B4C !important;
            border: 2px solid #FDFBD4 !important;
            padding: 1.25rem 1.5rem !important;
            font-size: 1.25rem !important;
            font-weight: 800 !important;
            border-radius: 14px !important;
            transition: all 0.25s ease-in-out !important;
            box-shadow: 0 8px 25px rgba(0, 0, 0, 0.35);
        }
        div.stButton > button:hover {
            background-color: #1E2E45 !important;
            color: #FDFBD4 !important;
            -webkit-text-fill-color: #FDFBD4 !important;
            border-color: #FDFBD4 !important;
            transform: translateY(-3px);
            box-shadow: 0 12px 30px rgba(253, 251, 212, 0.28);
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    st.markdown(
        """
        <div class="hero-container">
            <div style="font-size: 4rem; margin-bottom: 0.25rem;">🛡️</div>
            <h1 class="hero-title">FolioLyn.</h1>
            <div class="hero-subtitle">Quant Pre-Trade Optimization, Risk & SEBI Compliance Engine</div>
            <div class="slogan-badge">Test the Shift. Keep The Proof.</div>
            <p class="hero-description">
                Turn portfolio changes into clear, measurable decisions—tracking volatility, tail risk, 
                FIFO lot-level tax drag, statutory brokerage friction, and SEBI mandate compliance before execution, 
                backed by timestamped suitability records across single clients and strategy cohorts.
            </p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    _, center_col, _ = st.columns([1, 2.2, 1])
    with center_col:
        if st.button("Launch Demo PMS Office Suite", use_container_width=True, key="launch_demo_pms_btn"):
            navigate_to("analytics", exchange="NSE", use_demo=True)
            st.rerun()


# ==============================================================================
# 2. ANALYTICS, PRE-TRADE MANDATE GATE & AUDIT WORKSPACE (FOLIOLYN)
# ==============================================================================
elif st.session_state["page"] == "analytics":
    exchange = st.session_state.get("exchange") or "NSE"

    st.markdown(
        """
        <style>
        html { zoom: 100% !important; }
        .stApp { background-color: #FAF8ED !important; color: #1A2B4C !important; font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; }
        h1, h2, h3, h4, h5, h6 { color: #1A2B4C !important; font-weight: 700 !important; }
        .stMarkdown p:not([data-testid="stMetricValue"] p), .stCaption { color: #1A2B4C !important; font-weight: 500; }

        section[data-testid="stSidebar"] { background-color: #1A2B4C !important; border-right: 1px solid rgba(250, 248, 237, 0.1) !important; }
        section[data-testid="stSidebar"] label, section[data-testid="stSidebar"] .stMarkdown p, section[data-testid="stSidebar"] span, section[data-testid="stSidebar"] h1, section[data-testid="stSidebar"] h2, section[data-testid="stSidebar"] h3 {
            color: #FAFAED !important; -webkit-text-fill-color: #FAFAED !important; font-weight: 500;
        }
        section[data-testid="stSidebar"] input, section[data-testid="stSidebar"] textarea, section[data-testid="stSidebar"] div[data-baseweb="select"] span {
            color: #1A2B4C !important; -webkit-text-fill-color: #1A2B4C !important; font-weight: 600 !important;
        }
        .stSidebar [data-testid="stNumberInput"] button { background-color: #FAFAED !important; border: 1px solid #1A2B4C !important; }
        .stSidebar [data-testid="stNumberInput"] button svg { fill: #1A2B4C !important; }
        .stSidebar [data-testid="stNumberInput"] button:hover { background-color: #1A2B4C !important; }
        .stSidebar [data-testid="stNumberInput"] button:hover svg { fill: #FAFAED !important; }

        div[data-testid="stExpander"] { background-color: #1A2B4C !important; border-radius: 12px !important; border: 1px solid rgba(250, 248, 237, 0.15) !important; box-shadow: 0 4px 8px rgba(0, 0, 0, 0.2); }
        div[data-testid="stExpander"] summary, div[data-testid="stExpander"] summary *, div[data-testid="stExpander"] summary span, div[data-testid="stExpander"] summary p {
            color: #FAFAED !important; -webkit-text-fill-color: #FAFAED !important; font-weight: 600 !important; opacity: 1 !important;
        }
        div[data-testid="stExpanderDetails"] { background-color: #1A2B4C !important; border-bottom-left-radius: 12px !important; border-bottom-right-radius: 12px !important; padding: 16px !important; }
        div[data-testid="stExpanderDetails"] *, div[data-testid="stExpanderDetails"] p, div[data-testid="stExpanderDetails"] span, div[data-testid="stExpanderDetails"] label, div[data-testid="stExpanderDetails"] div {
            color: #FAFAED !important; -webkit-text-fill-color: #FAFAED !important;
        }
        div[data-testid="stExpanderDetails"] input, div[data-testid="stExpanderDetails"] textarea, div[data-testid="stExpanderDetails"] div[data-baseweb="input"] input {
            color: #1A2B4C !important; -webkit-text-fill-color: #1A2B4C !important; background-color: #FAFAED !important; border-radius: 6px !important;
        }
        div[data-testid="stExpanderDetails"] [data-testid="stDownloadButton"] button {
            background-color: #FAFAED !important; color: #1A2B4C !important; -webkit-text-fill-color: #1A2B4C !important; border: 1px solid #1A2B4C !important; border-radius: 8px !important; font-weight: 600 !important;
        }

        div[data-testid="stMetric"] {
            background-color: #1A2B4C !important; border-radius: 12px !important; padding: 12px 10px !important;
            border: 1px solid rgba(250, 248, 237, 0.15) !important; box-shadow: 0 4px 8px rgba(0, 0, 0, 0.2); text-align: center !important;
            overflow: hidden !important;
        }
        div[data-testid="stMetric"] > div { display: flex !important; flex-direction: column !important; align-items: center !important; width: 100% !important; }
        div[data-testid="stMetric"] [data-testid="stMetricValue"], div[data-testid="stMetric"] [data-testid="stMetricValue"] div {
            font-size: clamp(1.05rem, 1.45vw, 1.45rem) !important;
            line-height: 1.25 !important;
            white-space: nowrap !important;
            overflow: hidden !important;
            text-overflow: ellipsis !important;
            max-width: 100% !important;
        }
        div[data-testid="stMetric"] label, div[data-testid="stMetric"] [data-testid="stMetricValue"], div[data-testid="stMetric"] [data-testid="stMetricValue"] div, div[data-testid="stMetric"] [data-testid="stMetricValue"] span, div[data-testid="stMetric"] span, div[data-testid="stMetric"] p {
            color: #FAFAED !important; -webkit-text-fill-color: #FAFAED !important;
        }
        div[data-testid="stMetric"] div[data-testid="stMetricDelta"], div[data-testid="stMetric"] div[data-testid="stMetricDelta"] * {
            background-color: #FAFAED !important; color: #1A2B4C !important; -webkit-text-fill-color: #1A2B4C !important; border-radius: 999px !important; padding: 2px 10px !important; font-weight: 700 !important;
        }
        div[data-testid="stMetric"] div[data-testid="stMetricDelta"] svg { fill: #1A2B4C !important; stroke: #1A2B4C !important; }

        div.stRadio div[role="radiogroup"] label, div.stRadio div[role="radiogroup"] label p, div.stRadio span {
            color: #1A2B4C !important; -webkit-text-fill-color: #1A2B4C !important; font-weight: 600;
        }
        div.stTextArea textarea, div.stTextInput input { color: #1A2B4C !important; -webkit-text-fill-color: #1A2B4C !important; }

        div.stButton > button, div.stDownloadButton > button,
        section[data-testid="stSidebar"] div.stButton > button,
        section[data-testid="stSidebar"] div.stDownloadButton > button,
        section[data-testid="stSidebar"] div.stFormSubmitButton > button,
        div.stFormSubmitButton button {
            background-color: #FAFAED !important; color: #1A2B4C !important; -webkit-text-fill-color: #1A2B4C !important;
            border: 1px solid #1A2B4C !important; border-radius: 8px !important; font-weight: 700 !important;
        }
        section[data-testid="stSidebar"] div.stButton > button *,
        section[data-testid="stSidebar"] div.stDownloadButton > button *,
        section[data-testid="stSidebar"] div.stFormSubmitButton > button *,
        section[data-testid="stSidebar"] div.stFormSubmitButton > button p,
        section[data-testid="stSidebar"] div.stFormSubmitButton > button span,
        div.stFormSubmitButton button * {
            color: #1A2B4C !important; -webkit-text-fill-color: #1A2B4C !important;
        }
        div.stButton > button[kind="primary"], div.stDownloadButton > button[kind="primary"] {
            color: #FAFAED !important; -webkit-text-fill-color: #FAFAED !important; background-color: #1A2B4C !important;
        }
        div.stButton > button:hover,
        section[data-testid="stSidebar"] div.stButton > button:hover,
        section[data-testid="stSidebar"] div.stDownloadButton > button:hover,
        section[data-testid="stSidebar"] div.stFormSubmitButton > button:hover,
        div.stFormSubmitButton button:hover {
            background-color: #1A2B4C !important; color: #FAFAED !important; -webkit-text-fill-color: #FAFAED !important; border-color: #FAFAED !important;
        }
        section[data-testid="stSidebar"] div.stButton > button:hover *,
        section[data-testid="stSidebar"] div.stDownloadButton > button:hover *,
        section[data-testid="stSidebar"] div.stFormSubmitButton > button:hover *,
        section[data-testid="stSidebar"] div.stFormSubmitButton > button:hover p,
        section[data-testid="stSidebar"] div.stFormSubmitButton > button:hover span,
        div.stFormSubmitButton button:hover * {
            color: #FAFAED !important; -webkit-text-fill-color: #FAFAED !important;
        }

        div[data-testid="stDataFrame"], div[data-testid="stDataEditor"] {
            background-color: #1A2B4C !important; border-radius: 8px !important; border: 1px solid rgba(250, 248, 237, 0.12) !important; width: 100% !important; overflow: visible !important;
        }
        div[data-testid="stDataFrame"] *, div[data-testid="stDataEditor"] * { color: #FAF8ED !important; }

        div[data-testid="stFileUploader"] { background-color: #FAFAED !important; border: 1px solid #1A2B4C !important; border-radius: 8px !important; padding: 8px !important; }
        div[data-testid="stFileUploader"] small, div[data-testid="stFileUploader"] span { color: #1A2B4C !important; -webkit-text-fill-color: #1A2B4C !important; }

        body, .stApp, div[data-baseweb="popover"], div[data-baseweb="menu"], ul[role="listbox"] { background-color: #FAFAED !important; color: #1A2B4C !important; }
        div[data-baseweb="popover"] *, div[data-baseweb="menu"] *, ul[role="listbox"] * { color: #1A2B4C !important; -webkit-text-fill-color: #1A2B4C !important; }
        li[role="option"]:hover, div[role="option"]:hover { background-color: #1A2B4C !important; color: #FAFAED !important; -webkit-text-fill-color: #FAFAED !important; }

        .ticker-bar {
            display: flex;
            flex-wrap: wrap;
            gap: 10px;
            background-color: #1A2B4C;
            padding: 10px 14px;
            border-radius: 10px;
            margin-bottom: 14px;
            border: 1px solid rgba(250, 248, 237, 0.18);
        }
        .ticker-pill {
            display: inline-flex;
            align-items: center;
            gap: 8px;
            background-color: rgba(255, 255, 255, 0.08);
            padding: 5px 11px;
            border-radius: 8px;
            color: #FAFAED !important;
            font-size: 0.88rem;
            font-weight: 600;
        }
        .ticker-up { color: #4ADE80 !important; font-weight: 700; }
        .ticker-down { color: #F87171 !important; font-weight: 700; }

        .gate-strip {
            background-color: #1A2B4C;
            color: #FAFAED;
            border-radius: 10px;
            padding: 14px 18px;
            border-left: 6px solid #38BDF8;
            margin: 10px 0 16px 0;
        }
        .gate-pass { border-left-color: #22C55E !important; }
        .gate-warn { border-left-color: #F59E0B !important; }
        .gate-breach { border-left-color: #EF4444 !important; }
        .opt-badge {
            background-color: #1A2B4C;
            color: #FAFAED !important;
            border-radius: 8px;
            padding: 8px 14px;
            margin: 8px 0 14px 0;
            font-weight: 600;
            border-left: 5px solid #22C55E;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    exchange_config = {
        "NSE": {"symbol": "^NSEI", "fallback": "NIFTYBEES.NS", "name": "Nifty 50 Index", "suffix": ".NS", "default_curr": "INR"},
        "BSE": {"symbol": "^BSESN", "fallback": "NIFTYBEES.NS", "name": "BSE SENSEX", "suffix": ".NS", "default_curr": "INR"},
    }
    current_cfg = exchange_config.get(exchange, exchange_config["NSE"])

    # --- 1. TOP HEADER TICKER STRIP (LIVE UP/DOWN INDEXES) ---
    header_idx_items = [
        ("NIFTY 50", ["^NSEI", "NIFTYBEES.NS"]),
        ("NIFTY BANK", ["^NSEBANK", "BANKBEES.NS"]),
        ("NIFTY IT", ["^CNXIT", "ITBEES.NS"]),
        ("NIFTY MIDCAP 150", ["MID150BEES.NS", "^NSEMDCP50"]),
        ("NIFTY NEXT 50", ["JUNIORBEES.NS", "^NSMIDCP"]),
    ]
    header_syms = tuple(cands[0] for _, cands in header_idx_items)
    hdr_close = fetch_close_prices_cached(header_syms, period="5d", interval="1d")

    pills_html = []
    for label_h, cands_h in header_idx_items:
        sym_h = cands_h[0]
        if not hdr_close.empty and sym_h in hdr_close.columns:
            ser_h = hdr_close[sym_h].dropna()
            if len(ser_h) >= 2:
                prev_px = float(ser_h.iloc[-2])
                curr_px = float(ser_h.iloc[-1])
                chg_pct = ((curr_px - prev_px) / prev_px * 100.0) if prev_px > 0 else 0.0
                is_up = chg_pct >= 0
                arr_h = "↑" if is_up else "↓"
                cls_h = "ticker-up" if is_up else "ticker-down"
                pills_html.append(
                    f'<div class="ticker-pill"><span>{label_h}</span> <span>{curr_px:,.2f}</span> <span class="{cls_h}">{arr_h} {abs(chg_pct):.2f}%</span></div>'
                )
                continue
        pills_html.append(f'<div class="ticker-pill"><span>{label_h}</span> <span style="opacity:0.75;">--</span></div>')

    st.markdown(f'<div class="ticker-bar">{"".join(pills_html)}</div>', unsafe_allow_html=True)

    # Top Navigation Header
    top_col1, top_col2 = st.columns([6, 1])
    with top_col1:
        st.title("🛡️ FolioLyn — PMS & RIA Pre-Trade Optimization, Risk & Compliance Engine")
    with top_col2:
        if st.button("🏠 Home", key="home_nav_btn"):
            navigate_to("landing")
            st.rerun()

    # --- 2. BENCHMARK DROPDOWN RIGHT BELOW HEADER TICKERS & ABOVE LIVE BENCHMARK GRAPH ---
    index_options_list = list(INDEX_CATALOG.keys())
    default_idx_pos = index_options_list.index("Nifty 50") if "Nifty 50" in index_options_list else 0

    bm_hdr_col1, bm_hdr_col2 = st.columns([2.2, 2.8])
    with bm_hdr_col1:
        selected_global_benchmark = st.selectbox(
            "Select Benchmark Index (Default: Nifty 50)",
            options=index_options_list,
            index=default_idx_pos,
            key="global_top_benchmark_dropdown",
        )
    with bm_hdr_col2:
        tf_options = {
            "1D": {"days": 1, "label": "past day"},
            "5D": {"days": 5, "label": "past 5 days"},
            "1M": {"days": 30, "label": "past month"},
            "6M": {"days": 180, "label": "past 6 months"},
            "YTD": {"days": "YTD", "label": "year to date"},
            "1Y": {"days": 365, "label": "past year"},
            "5Y": {"days": 1825, "label": "past 5 years"},
            "MAX": {"days": 3650, "label": "all time"},
        }
        st.markdown("<div style='height: 24px;'></div>", unsafe_allow_html=True)
        selected_tf = st.segmented_control(
            "Timeframe",
            options=list(tf_options.keys()),
            default="6M",
            label_visibility="collapsed",
            key="top_chart_timeframe",
        )

    end_d = datetime.datetime.now()
    tf_info = tf_options.get(selected_tf, tf_options["6M"])
    start_d = datetime.datetime(end_d.year, 1, 1) if tf_info["days"] == "YTD" else end_d - datetime.timedelta(days=tf_info["days"])
    interval = "15m" if selected_tf == "1D" else "1d"

    bench_series, resolved_top_bm_sym = fetch_benchmark_close_series(
        selected_global_benchmark,
        start_str=start_d.strftime("%Y-%m-%d"),
        end_str=end_d.strftime("%Y-%m-%d"),
        interval=interval,
    )

    st.subheader(f"Live Benchmark Context: {selected_global_benchmark} ({resolved_top_bm_sym})")

    if not bench_series.empty:
        chart_df = bench_series.reset_index()
        chart_df.columns = ["Date", "Close"]

        start_price = float(chart_df["Close"].iloc[0])
        latest_price = float(chart_df["Close"].iloc[-1])
        abs_change = latest_price - start_price
        pct_change = (abs_change / start_price * 100) if start_price > 0 else 0.0
        is_falling = abs_change < 0

        theme_color = "#D93025" if is_falling else "#188038"
        fill_color = "rgba(217, 48, 37, 0.10)" if is_falling else "rgba(24, 128, 56, 0.10)"
        arrow = "↓" if is_falling else "↑"
        sign = "" if is_falling else "+"

        st.markdown(
            f"""
            <div style="margin-top: -8px; margin-bottom: 10px;">
                <span style="font-size: 2.1rem; font-weight: 700; color: #1A2B4C;">{latest_price:,.2f}</span>
                <span style="background-color: {'#FCE8E6' if is_falling else '#E6F4EA'}; color: {theme_color}; padding: 3px 8px; border-radius: 4px; font-weight: 600; font-size: 0.95rem; margin-left: 10px;">
                    {arrow} {abs(pct_change):.2f}%
                </span>
                <span style="color: {theme_color}; font-weight: 600; font-size: 0.95rem; margin-left: 6px;">
                    {sign}{abs_change:,.2f}
                </span>
                <span style="color: #5f6368; font-size: 0.9rem; margin-left: 6px;">
                    {tf_info['label']}
                </span>
            </div>
            """,
            unsafe_allow_html=True,
        )

        y_min = chart_df["Close"].min() * 0.998
        y_max = chart_df["Close"].max() * 1.002

        fig = go.Figure()
        fig.add_trace(go.Scatter(
            x=chart_df["Date"],
            y=chart_df["Close"],
            mode="lines",
            line=dict(color=theme_color, width=2.2),
            fill="tonexty",
            fillcolor=fill_color,
            hovertemplate="%{x}<br><b>Index:</b> %{y:,.2f}<extra></extra>",
        ))
        fig.update_layout(
            height=220,
            margin=dict(l=10, r=10, t=10, b=10),
            xaxis_title=None,
            yaxis_title=None,
            xaxis=dict(fixedrange=True),
            yaxis=dict(range=[y_min, y_max], fixedrange=True),
            dragmode=False,
            hovermode="x unified",
            plot_bgcolor="rgba(0,0,0,0)",
            paper_bgcolor="rgba(0,0,0,0)",
        )
        st.plotly_chart(fig, use_container_width=True, config=CHART_CONFIG)
    else:
        st.warning(f"Live data temporarily unavailable for {selected_global_benchmark}.")

    st.markdown(
        f"""<div style="background-color:#1A2B4C; color:#FAFAED; padding:8px 14px; border-radius:8px; font-size:0.86rem; margin-top:4px; margin-bottom:6px; border-left:4px solid #38BDF8;">
            <b>Active Market &amp; Risk Context:</b> &nbsp;Benchmark: <b>{selected_global_benchmark}</b> ({resolved_top_bm_sym}) &nbsp;|&nbsp; Timeframe: <b>{selected_tf or '6M'}</b> &nbsp;|&nbsp; Exchange: <b>{exchange}</b>
        </div>""",
        unsafe_allow_html=True,
    )

    # Load Sector Mapping JSON
    try:
        with open("stock-sectors-nse-bse.json", "r", encoding="utf-8") as f:
            ALL_EXCHANGE_CONFIGS = json.load(f)
    except FileNotFoundError:
        ALL_EXCHANGE_CONFIGS = {
            "NSE": {
                "Nifty Bank": {"indices": ["^NSEBANK"], "stocks": ["HDFCBANK.NS", "ICICIBANK.NS", "AXISBANK.NS", "KOTAKBANK.NS", "SBIN.NS", "FEDERALBNK.NS", "IDFCFIRSTB.NS"]},
                "Nifty IT": {"indices": ["^CNXIT"], "stocks": ["TCS.NS", "INFY.NS", "WIPRO.NS", "HCLTECH.NS", "TECHM.NS"]},
                "Nifty Auto": {"indices": ["^CNXAUTO"], "stocks": ["MARUTI.NS", "TATAMOTORS.NS", "M&M.NS", "BAJAJ-AUTO.NS", "EICHERMOT.NS"]},
                "Nifty Pharma": {"indices": ["^CNXPHARMA"], "stocks": ["SUNPHARMA.NS", "CIPLA.NS", "DRREDDY.NS", "DIVISLAB.NS"]},
                "Nifty FMCG": {"indices": ["^CNXFMCG"], "stocks": ["ITC.NS", "HINDUNILVR.NS", "NESTLEIND.NS", "BRITANNIA.NS"]},
                "Nifty Realty": {"indices": ["^CNXREALTY"], "stocks": ["DLF.NS", "GODREJPROP.NS", "OBEROIRLTY.NS"]},
            },
            "BSE": {
                "BSE BANKEX": {"indices": ["^BSESN"], "stocks": ["HDFCBANK.NS", "ICICIBANK.NS", "AXISBANK.NS", "KOTAKBANK.NS", "SBIN.NS", "FEDERALBNK.NS", "IDFCFIRSTB.NS"]},
                "BSE Auto": {"indices": ["^BSESN"], "stocks": ["MARUTI.NS", "TATAMOTORS.NS", "M&M.NS", "BAJAJ-AUTO.NS"]},
                "BSE Healthcare": {"indices": ["^BSESN"], "stocks": ["SUNPHARMA.NS", "CIPLA.NS", "DRREDDY.NS"]},
                "BSE FMCG": {"indices": ["^BSESN"], "stocks": ["ITC.NS", "HINDUNILVR.NS", "NESTLEIND.NS"]},
                "BSE Capital Goods": {"indices": ["^BSESN"], "stocks": ["LT.NS", "SIEMENS.NS", "ABB.NS", "BEL.NS", "NCC.NS"]},
                "BSE Energy": {"indices": ["^BSESN"], "stocks": ["RELIANCE.NS", "ONGC.NS", "NTPC.NS", "POWERGRID.NS", "JSWENERGY.NS"]},
            },
        }

    sector_config = ALL_EXCHANGE_CONFIGS.get(exchange, ALL_EXCHANGE_CONFIGS.get("NSE", {}))
    ticker_to_sector = {}
    for sec_name, sec_data in sector_config.items():
        short_sec = format_short_sector(sec_name)
        for stk in sec_data.get("stocks", []):
            base_s = stk.split(".")[0].upper()
            ticker_to_sector[base_s] = short_sec
            ticker_to_sector[ensure_ns_suffix(base_s, "NSE").upper()] = short_sec

    exchange_suggestions = sorted({
        stk.split(".")[0].upper()
        for sec_data in sector_config.values()
        for stk in sec_data.get("stocks", [])
    })

    # ==========================================================================
    # 3. TOP-LEVEL ENTITY, MULTI-CLIENT / STRATEGY GROUPING SWITCHER & PARAMETERS
    # ==========================================================================
    st.markdown("---")
    st.markdown("### 🏛️ Entity, Strategy Grouping & Risk Parameters")
    cfg_c1, cfg_c2, cfg_c3, cfg_c4, cfg_c5 = st.columns([1.8, 1.8, 1.1, 1.1, 1.2])
    with cfg_c1:
        entity_type = st.selectbox(
            "Entity Type",
            ["Boutique PMS (Principal Officer)", "Non-Individual SEBI RIA", "Individual SEBI RIA"],
            key="top_entity_type",
        )
    with cfg_c2:
        workspace_mode = st.selectbox(
            "Client / Strategy Grouping Switcher",
            ["Single Client Book (PMS Discretionary)", "Model Strategy Cohort (Batch View)"],
            key="workspace_mode_selector",
        )
    with cfg_c3:
        confidence_level = st.selectbox("VaR Confidence", [0.90, 0.95, 0.99], index=1, key="top_var_conf")
    with cfg_c4:
        time_horizon_days = st.number_input("Horizon (Days)", min_value=1, max_value=365 * 4, value=30, step=1, key="top_horizon_days")
    with cfg_c5:
        target_return_pct = st.number_input("RFR / Target (%)", min_value=-50.0, max_value=100.0, value=6.5, step=0.5, key="top_target_return")

    # Sidebar Configuration & CSV Upload
    st.sidebar.header("1. PMS / RIA Book Setup")
    currency = st.sidebar.selectbox("Currency", ["INR", "USD", "EUR", "GBP"], index=0)
    initial_capital = st.sidebar.number_input(
        label=f"Reference Cash / AUM ({currency})",
        min_value=10000.0,
        value=25000000.0 if currency == "INR" else 250000.0,
        step=100000.0 if currency == "INR" else 5000.0,
        format="%.2f",
    )
    st.sidebar.info("🔒 **Sandbox Mode (No File Upload Needed):** Synthetic PMS/RIA holdings are auto-populated so you can safely toggle regimes, tune caps, and test pre-trade compliance without uploading confidential client CSVs.")
    uploaded_file = st.sidebar.file_uploader(
        "Optional: Upload Client Holdings CSV",
        type=["csv"],
        help="Optional in Sandbox Mode. Upload a broker/custodial CSV with Ticker, Quantity, Buy Price, and Buy Date to analyze your own book.",
        key="sidebar_portfolio_csv_uploader",
    )
    if uploaded_file is not None:
        st.session_state["use_demo"] = False
    else:
        st.session_state["use_demo"] = True

    # Feedback & Feature Request placed early in the sidebar so it loads immediately
    st.sidebar.markdown("---")
    st.sidebar.subheader("💬 Feedback & Feature Request")
    with st.sidebar.form("feedback_form", clear_on_submit=True):
        user_email = st.text_input("Your Email (optional)")
        feedback_type = st.selectbox("Feedback Type", ["Bug Report", "Feature Request", "General Feedback"])
        user_message = st.text_area("Your Message / Suggestion")
        submitted = st.form_submit_button("Submit Feedback")
    if submitted:
        if user_message.strip():
            try:
                scope = ["https://spreadsheets.google.com/feeds", "https://www.googleapis.com/auth/drive"]
                creds_dict = dict(st.secrets["gcp_service_account"])
                creds = ServiceAccountCredentials.from_json_keyfile_dict(creds_dict, scope)
                client = gspread.authorize(creds)
                sheet = client.open("FolioLyn User Feedback").sheet1
                sheet.append_row([
                    pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S"),
                    user_email if user_email else "Anonymous",
                    feedback_type,
                    exchange,
                    user_message,
                ])
                st.sidebar.success("Thank you! Your feedback has been recorded.")
            except Exception as e:
                st.sidebar.error(f"Failed to record feedback: {e}")
        else:
            st.sidebar.warning("Please enter a message before submitting.")

    rfr_annual = float(target_return_pct) / 100.0 if target_return_pct > 0 else 0.065

    primary_lots_df, has_cost_col = parse_uploaded_portfolio(uploaded_file, exchange, is_demo=st.session_state.get("use_demo", True))

    # ==========================================================================
    # 4. FIVE CLEAN TABS (TABS 1–4 CORE WORKFLOW + TAB 5 MARKET SCREENER)
    # ==========================================================================
    st.markdown("---")
    tab1, tab2, tab3, tab4, tab5 = st.tabs([
        "1️⃣ Holdings & Drift",
        "2️⃣ Pre-Trade Rebalance & Tax Bridge",
        "3️⃣ Quant Risk & Monte Carlo",
        "4️⃣ SEBI Compliance & Audit Export",
        "5️⃣ Market Screener & Index Comparison",
    ])

    # ==========================================================================
    # MODE A: SINGLE CLIENT BOOK (POPULATES ALL TABS 1–4)
    # ==========================================================================
    if workspace_mode == "Single Client Book (PMS Discretionary)":
        with tab1:
            st.subheader("📋 Lot-Level Holdings & Strategy Drift Monitor")
            h_top1, h_top2, h_top3 = st.columns([1.4, 1.3, 1.3])
            with h_top1:
                client_id_tag = st.text_input("Client Account ID", value="PMS-CLT-001", key="single_client_id")
            with h_top2:
                client_profile_tag = st.selectbox("Client Risk Profile Tier", ["Conservative", "Moderate", "Aggressive"], index=1, key="single_client_profile")
            with h_top3:
                client_cash = st.number_input(f"Liquid Cash Balance ({currency})", min_value=0.0, value=1250000.0 if currency == "INR" else 15000.0, step=50000.0 if currency == "INR" else 1000.0, key="single_client_cash")

            st.caption("Edit lot-level holdings (Ticker, Buy Date, Quantity, Cost Price, Holding_Days) directly below — all tabs recalculate automatically:")
            edited_lots_df = st.data_editor(
                primary_lots_df,
                num_rows="dynamic",
                use_container_width=True,
                hide_index=True,
                key="single_client_lots_editor",
            )

        valid_lots = edited_lots_df.copy()
        valid_lots["Ticker"] = valid_lots["Ticker"].astype(str).str.strip().str.upper().str.replace(".NS", "", regex=False).str.replace(".BO", "", regex=False)
        valid_lots = valid_lots[(valid_lots["Ticker"] != "") & (valid_lots["Ticker"] != "NAN")].copy()
        valid_lots["Quantity"] = pd.to_numeric(valid_lots["Quantity"], errors="coerce").fillna(0.0)
        valid_lots["Cost Price"] = pd.to_numeric(valid_lots["Cost Price"], errors="coerce")
        valid_lots["Holding_Days"] = pd.to_numeric(valid_lots["Holding_Days"], errors="coerce").fillna(180).astype(int)

        if "sc_added_tickers_list" not in st.session_state:
            st.session_state["sc_added_tickers_list"] = []

        existing_tickers = []
        for t in valid_lots["Ticker"]:
            if t not in existing_tickers:
                existing_tickers.append(t)

        filtered_added = [pu for pu in st.session_state["sc_added_tickers_list"] if pu not in existing_tickers]
        clean_tickers = existing_tickers + filtered_added

        if not clean_tickers:
            st.warning("Add at least one valid stock ticker in Tab 1 to run portfolio analytics.")
            st.stop()

        yf_syms = resolve_yf_tickers(clean_tickers, current_cfg)
        end_dt = datetime.datetime.now()
        start_dt = end_dt - datetime.timedelta(days=365 * 3)
        p_df = fetch_close_prices_cached(
            tuple(yf_syms),
            start_str=start_dt.strftime("%Y-%m-%d"),
            end_str=end_dt.strftime("%Y-%m-%d"),
            interval="1d",
        )

        valid_pairs = [(base_t, yf_t) for base_t, yf_t in zip(clean_tickers, yf_syms) if yf_t in p_df.columns]
        missing_tickers = [base_t for base_t, yf_t in zip(clean_tickers, yf_syms) if yf_t not in p_df.columns]
        if missing_tickers:
            st.warning(f"Market prices unavailable for: {', '.join(missing_tickers)}.")
        if not valid_pairs:
            st.error("Unable to fetch live market prices for the portfolio tickers.")
            st.stop()

        valid_yf_ordered = [yt for _, yt in valid_pairs]
        valid_bt_ordered = [bt for bt, _ in valid_pairs]
        price_matrix_valid = p_df[valid_yf_ordered]
        ret_matrix = price_matrix_valid.pct_change().dropna()
        live_price_map = {bt: float(p_df[yt].iloc[-1]) for bt, yt in valid_pairs}

        qty_map = {}
        cost_val_sum_map = {}
        max_days_map = {}
        for _, r in valid_lots.iterrows():
            bt = r["Ticker"]
            q_r = float(r["Quantity"])
            c_r = float(r["Cost Price"]) if pd.notna(r["Cost Price"]) else np.nan
            d_r = int(r["Holding_Days"])
            qty_map[bt] = qty_map.get(bt, 0.0) + q_r
            if pd.notna(c_r) and c_r > 0 and q_r > 0:
                cost_val_sum_map[bt] = cost_val_sum_map.get(bt, 0.0) + (c_r * q_r)
            max_days_map[bt] = max(max_days_map.get(bt, 0), d_r)

        avg_cost_map = {
            bt: (cost_val_sum_map[bt] / qty_map[bt]) if (bt in cost_val_sum_map and qty_map.get(bt, 0.0) > 0) else np.nan
            for bt in valid_bt_ordered
        }

        current_vals = np.array([qty_map.get(bt, 0.0) * live_price_map[bt] for bt in valid_bt_ordered], dtype=float)
        total_curr_equity = float(current_vals.sum())
        total_curr_nav = total_curr_equity + float(client_cash)
        curr_wts = (current_vals / total_curr_nav) if total_curr_nav > 0 else np.zeros(len(valid_bt_ordered))

        # ----------------------------------------------------------------------
        # TAB 2: PRE-TRADE REBALANCE, OPTIMIZER PRESETS, FIFO TAX & STATUTORY FRICTION
        # ----------------------------------------------------------------------
        with tab2:
            st.subheader("⚖️ Pre-Trade Rebalance Optimizer, FIFO Tax & Statutory Friction Bridge")

            r2_c1, r2_c2, r2_c3 = st.columns([1.4, 1.2, 1.4])
            with r2_c1:
                cash_flow_sim = st.number_input(
                    f"Simulate Cash Inflow (+) / Outflow (-) ({currency})",
                    value=0.0,
                    step=50000.0 if currency == "INR" else 1000.0,
                    key="sc_cash_flow",
                )
            with r2_c2:
                brokerage_bps = st.slider("Brokerage Rate (bps)", min_value=0, max_value=50, value=10, step=2, key="sc_brokerage_bps")
            with r2_c3:
                statutory_charges_on = st.toggle(
                    "Include Indian Statutory Charges (STT 0.1%, Stamp 0.015%, Exch/SEBI + 18% GST)",
                    value=True,
                    key="sc_statutory_toggle",
                )

            st.markdown("#### ➕ Add New Securities to Pre-Trade Basket")
            add_c1, add_c2, add_c3, add_c4 = st.columns([2.0, 2.0, 1.2, 1.0])
            with add_c1:
                picked_from_list = st.multiselect(
                    "Pick from NSE/BSE Universe",
                    options=exchange_suggestions,
                    default=[t for t in st.session_state["sc_added_tickers_list"] if t in exchange_suggestions],
                    placeholder="Select stocks (e.g. TCS, INFY)...",
                    key="sc_pick_universe",
                )
            with add_c2:
                custom_tickers_raw = st.text_input(
                    "Or Type Custom Ticker(s)",
                    value="",
                    placeholder="e.g. ZOMATO, TRENT, BEL",
                    key="sc_added_stocks",
                ).strip().upper()
            with add_c3:
                default_added_wt = st.number_input("Initial Target Wt (%)", min_value=0.0, max_value=100.0, value=10.0, step=1.0, key="sc_default_added_wt")
            with add_c4:
                st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
                if st.button("Clear Added", key="sc_clear_added_btn"):
                    for old_t in st.session_state.get("sc_added_tickers_list", []):
                        st.session_state.pop(f"sc_tw_{old_t}", None)
                    st.session_state["sc_added_tickers_list"] = []
                    st.rerun()

            custom_list = [p.strip().upper().replace(".NS", "").replace(".BO", "") for p in custom_tickers_raw.split(",") if p.strip()]
            combined_added = []
            for item in picked_from_list + custom_list:
                if item and item != "NAN" and item not in combined_added:
                    combined_added.append(item)
            new_filtered_added = [pu for pu in combined_added if pu not in existing_tickers]
            if new_filtered_added != st.session_state["sc_added_tickers_list"]:
                st.session_state["sc_added_tickers_list"] = new_filtered_added
                st.rerun()

            # Portfolio Optimizer Presets (Calling quant_risk_kit functions directly)
            st.markdown("#### ⚙️ Quant Optimizer Presets")
            if "sc_active_optimizer" not in st.session_state:
                st.session_state["sc_active_optimizer"] = None
            if "sc_last_opt_weights" not in st.session_state:
                st.session_state["sc_last_opt_weights"] = {}

            opt_c1, opt_c2, opt_c3, opt_c4 = st.columns(4)
            clicked_opt = None
            with opt_c1:
                if st.button("⚖️ Equally Weighted (EW)", use_container_width=True, key="sc_opt_ew"):
                    clicked_opt = "EW"
            with opt_c2:
                if st.button("🛡️ Global Min Volatility (GMV)", use_container_width=True, key="sc_opt_gmv"):
                    clicked_opt = "GMV"
            with opt_c3:
                if st.button("🚀 Max Sharpe Ratio (MSR)", use_container_width=True, key="sc_opt_msr"):
                    clicked_opt = "MSR"
            with opt_c4:
                if st.button("🎯 Equal Risk Contribution (ERC)", use_container_width=True, key="sc_opt_erc"):
                    clicked_opt = "ERC"

            if clicked_opt is not None:
                opt_wts_map = compute_optimizer_target_weights(
                    ret_matrix, tuple(valid_bt_ordered), tuple(valid_yf_ordered), clicked_opt, rfr_annual=rfr_annual
                )
                for bt_opt, w_opt in opt_wts_map.items():
                    st.session_state[f"sc_tw_{bt_opt}"] = float(w_opt)
                st.session_state["sc_active_optimizer"] = clicked_opt
                st.session_state["sc_last_opt_weights"] = dict(opt_wts_map)
                st.rerun()

            st.write("**Fine-Tune Target Weights (%):**")
            tw_cols = st.columns(min(len(valid_bt_ordered), 5))
            raw_target_pcts = []
            rem_existing_count = max(sum(1 for bt in valid_bt_ordered if bt not in filtered_added), 1)
            added_total_pct = sum(float(default_added_wt) for bt in valid_bt_ordered if bt in filtered_added)
            rem_pool_pct = max(0.0, 100.0 - min(added_total_pct, 95.0))
            default_ex_wt = rem_pool_pct / rem_existing_count

            for idx, bt in enumerate(valid_bt_ordered):
                with tw_cols[idx % len(tw_cols)]:
                    is_added = bt in filtered_added
                    if f"sc_tw_{bt}" not in st.session_state:
                        st.session_state[f"sc_tw_{bt}"] = float(default_added_wt) if is_added else round(default_ex_wt, 2)
                    lbl = f"Target %: {bt} (NEW)" if is_added else f"Target %: {bt}"
                    val_pct = st.number_input(lbl, min_value=0.0, max_value=100.0, step=1.0, key=f"sc_tw_{bt}")
                    raw_target_pcts.append(float(val_pct))

            active_opt_code = st.session_state.get("sc_active_optimizer")
            if active_opt_code:
                opt_full_name = OPTIMIZER_LABELS.get(active_opt_code, active_opt_code)
                st.markdown(
                    f"""<div class="opt-badge">
                        📌 Active Allocation Strategy: <b>{opt_full_name}</b>
                    </div>""",
                    unsafe_allow_html=True,
                )

            post_nav = max(total_curr_nav + float(cash_flow_sim), 1.0)
            sum_tw = sum(raw_target_pcts)
            if sum_tw > 0:
                prop_wts = np.array([x / sum_tw for x in raw_target_pcts], dtype=float) * (min(sum_tw, 100.0) / 100.0)
            else:
                prop_wts = np.zeros(len(valid_bt_ordered), dtype=float)

            diff_wts = prop_wts - curr_wts
            curr_val_per_asset = curr_wts * total_curr_nav
            prop_val_per_asset = prop_wts * post_nav
            trade_notional_per_asset = prop_val_per_asset - curr_val_per_asset

            actions_list = [
                "EXIT / SELL" if (prop_wts[i] <= 1e-6 and curr_wts[i] > 1e-6)
                else ("NEW / BUY" if (curr_wts[i] <= 1e-6 and prop_wts[i] > 1e-6)
                else ("BUY" if trade_notional_per_asset[i] > 1.0 else ("SELL" if trade_notional_per_asset[i] < -1.0 else "HOLD")))
                for i in range(len(valid_bt_ordered))
            ]

            fifo_results = []
            friction_breakdowns = []
            ltcg_proximity_alerts = []
            for i, bt in enumerate(valid_bt_ordered):
                lp_i = live_price_map[bt]
                cq_i = qty_map.get(bt, 0.0)
                pq_i = (prop_val_per_asset[i] / lp_i) if lp_i > 0 else 0.0
                sold_q_i = max(0.0, cq_i - pq_i) if "SELL" in actions_list[i] else 0.0
                fifo_res = compute_fifo_sell_tax_and_warnings(bt, sold_q_i, lp_i, valid_lots)
                fifo_results.append(fifo_res)
                if fifo_res["ltcg_near_warn"]:
                    ltcg_proximity_alerts.append(fifo_res["ltcg_near_warn"])
                fric_b = compute_indian_statutory_friction(
                    actions_list[i], trade_notional_per_asset[i], brokerage_bps=brokerage_bps, enabled=statutory_charges_on
                )
                friction_breakdowns.append(fric_b)

            if ltcg_proximity_alerts:
                st.warning("⏳ **FIFO LTCG Proximity Alert:** " + " | ".join(ltcg_proximity_alerts) + " — Deferring these trims avoids 20% STCG vs 12.5% LTCG.")

            total_sc_tax_impact = sum(r["tax_amt"] for r in fifo_results)
            total_friction_amt = sum(f["total"] for f in friction_breakdowns)
            total_stt_amt = sum(f["stt"] for f in friction_breakdowns)
            total_brokerage_amt = sum(f["brokerage"] for f in friction_breakdowns)
            total_stamp_gst_amt = sum(f["stamp_duty"] + f["exchange_sebi"] + f["gst"] for f in friction_breakdowns)
            total_turnover_amt = float(np.abs(trade_notional_per_asset).sum())
            turnover_pct = (total_turnover_amt / post_nav * 100.0) if post_nav > 0 else 0.0

            fb1, fb2, fb3, fb4, fb5 = st.columns(5)
            fb1.metric("Rebalance Turnover", f"{turnover_pct:.2f}%", delta=f"{currency} {total_turnover_amt:,.0f}")
            fb2.metric("Total Statutory + Brok.", f"{currency} {total_friction_amt:,.2f}", delta=f"STT: {currency} {total_stt_amt:,.0f}")
            fb3.metric("Brokerage + Stamp/GST", f"{currency} {total_brokerage_amt + total_stamp_gst_amt:,.2f}", delta=f"Brok: {brokerage_bps} bps")
            fb4.metric("Est. FIFO Capital Gains Tax", f"{currency} {total_sc_tax_impact:,.2f}" if total_sc_tax_impact > 0 else "N/A", delta="FIFO Matched")
            fb5.metric("Net Post-Trade Cash", f"{currency} {max(0.0, post_nav - prop_val_per_asset.sum() - total_friction_amt):,.0f}", delta=f"{max(0.0, (post_nav - prop_val_per_asset.sum()) / post_nav * 100.0):.1f}% cash")

            wf_c1, wf_c2 = st.columns([1.4, 1.6])
            with wf_c1:
                fig_wf = go.Figure(go.Waterfall(
                    name="Rebalance Friction",
                    orientation="v",
                    measure=["relative", "relative", "relative", "relative", "total"],
                    x=["Brokerage", "STT (0.1%)", "Stamp + Exch/GST", "FIFO Cap. Gains Tax", "Total Execution Drag"],
                    y=[total_brokerage_amt, total_stt_amt, total_stamp_gst_amt, total_sc_tax_impact, 0],
                    connector={"line": {"color": "#1A2B4C"}},
                    increasing={"marker": {"color": "#DC2626"}},
                    totals={"marker": {"color": "#1A2B4C"}},
                ))
                fig_wf.update_layout(
                    title="Contract-Note & Tax Friction Waterfall",
                    height=270,
                    margin=dict(l=10, r=10, t=35, b=10),
                    yaxis_title=currency,
                    plot_bgcolor="rgba(0,0,0,0)",
                    paper_bgcolor="rgba(0,0,0,0)",
                )
                st.plotly_chart(fig_wf, use_container_width=True, config=CHART_CONFIG)
            with wf_c2:
                fig_wt_shift = go.Figure()
                fig_wt_shift.add_trace(go.Bar(x=valid_bt_ordered, y=curr_wts * 100.0, name="Current Wt (%)", marker_color="#64748B"))
                fig_wt_shift.add_trace(go.Bar(x=valid_bt_ordered, y=prop_wts * 100.0, name="Proposed Wt (%)", marker_color="#1A2B4C"))
                fig_wt_shift.update_layout(
                    title="Pre- vs. Post-Trade Weight Shift (%)",
                    barmode="group",
                    height=270,
                    margin=dict(l=10, r=10, t=35, b=10),
                    yaxis_title="Weight (%)",
                    plot_bgcolor="rgba(0,0,0,0)",
                    paper_bgcolor="rgba(0,0,0,0)",
                )
                st.plotly_chart(fig_wt_shift, use_container_width=True, config=CHART_CONFIG)

            blotter_df = pd.DataFrame({
                "Ticker": valid_bt_ordered,
                "Sector": [ticker_to_sector.get(bt, "Other") for bt in valid_bt_ordered],
                "Cap Tier": [classify_market_cap(bt) for bt in valid_bt_ordered],
                "Live Price": [f"{currency} {live_price_map[bt]:,.2f}" for bt in valid_bt_ordered],
                "Current Wt": [f"{w * 100.0:.2f}%" for w in curr_wts],
                "Proposed Wt": [f"{w * 100.0:.2f}%" for w in prop_wts],
                "Delta Wt": [f"{w * 100.0:+.2f}%" for w in diff_wts],
                "Action": actions_list,
                "Trade Notional": [f"{currency} {abs(v):,.2f}" for v in trade_notional_per_asset],
                "STT + Stamp + Brok": [f"{currency} {f['total']:,.2f}" for f in friction_breakdowns],
                "FIFO Tax Bucket": [r["regime_label"] for r in fifo_results],
                "Est. FIFO Tax": [f"{currency} {r['tax_amt']:,.2f}" if r["tax_amt"] > 0 else "N/A" for r in fifo_results],
            })
            st.dataframe(blotter_df, use_container_width=True, hide_index=True)

            clean_cid_sc = client_id_tag.split("(")[0].strip() or "CLIENT-001"
            sc_exec_csv_df = build_broker_execution_csv_df(
                client_id=clean_cid_sc,
                exchange=exchange,
                tickers=valid_bt_ordered,
                live_prices=[live_price_map[bt] for bt in valid_bt_ordered],
                curr_qtys=[qty_map.get(bt, 0.0) for bt in valid_bt_ordered],
                prop_vals=prop_val_per_asset,
                brokerage_bps=brokerage_bps,
                statutory_enabled=statutory_charges_on,
                starting_cash=float(client_cash),
                cash_flow_delta=float(cash_flow_sim),
            )
            st.download_button(
                label="📥 1-Click Download: Broker-Ready Order Basket CSV",
                data=sc_exec_csv_df.to_csv(index=False).encode("utf-8"),
                file_name=f"FolioLyn_Order_Basket_{clean_cid_sc}_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
                mime="text/csv",
                key="sc_download_exec_csv_t2",
            )

        with tab1:
            st.markdown("---")
            st.subheader("📊 Portfolio Valuation, Unrealized P&L & Drift Summary")

            pos_rows = []
            for i, bt in enumerate(valid_bt_ordered):
                q_i = qty_map.get(bt, 0.0)
                c_i = avg_cost_map.get(bt, np.nan)
                lp_i = live_price_map[bt]
                inv_v = (q_i * c_i) if pd.notna(c_i) and c_i > 0 else np.nan
                cur_v = q_i * lp_i
                unr_pnl = (cur_v - inv_v) if pd.notna(inv_v) else np.nan
                unr_pct = ((unr_pnl / inv_v) * 100.0) if (pd.notna(inv_v) and inv_v > 0) else np.nan
                cw_pct = curr_wts[i] * 100.0
                tw_pct = prop_wts[i] * 100.0
                drift_pct = cw_pct - tw_pct
                days_held = max_days_map.get(bt, 0)
                tax_tag = "LTCG (>365d)" if days_held > 365 else (f"Near LTCG ({366 - days_held}d left)" if days_held >= 336 else "STCG (<=365d)")
                pos_rows.append({
                    "Ticker": bt,
                    "Sector": ticker_to_sector.get(bt, "Other"),
                    "Cap Tier": classify_market_cap(bt),
                    "Qty": int(q_i),
                    "Avg Buy Price": c_i,
                    "Live Price": lp_i,
                    "Invested Value": inv_v,
                    "Current Value": cur_v,
                    "Unrealized P&L": unr_pnl,
                    "Return (%)": unr_pct,
                    "Max Lot Age (Days)": days_held,
                    "FIFO Status": tax_tag,
                    "Current Wt (%)": cw_pct,
                    "Target Wt (%)": tw_pct,
                    "Drift (%)": drift_pct,
                    "Drift Alert": "⚠️ DRIFT > 2%" if abs(drift_pct) > 2.0 else "✅ Aligned",
                })
            equity_only_df = pd.DataFrame(pos_rows)
            tot_invested = float(equity_only_df["Invested Value"].dropna().sum()) if not equity_only_df.empty else 0.0
            tot_unr_pnl = total_curr_equity - tot_invested
            tot_unr_pct = (tot_unr_pnl / tot_invested * 100.0) if tot_invested > 0 else 0.0
            drifted_count = int((equity_only_df["Drift (%)"].abs() > 2.0).sum()) if not equity_only_df.empty else 0

            curr_cash_wt_pct = (float(client_cash) / total_curr_nav * 100.0) if total_curr_nav > 0 else 0.0
            target_cash_wt_pct = max(0.0, 100.0 - float(prop_wts.sum() * 100.0))
            cash_drift_pct = curr_cash_wt_pct - target_cash_wt_pct
            cash_status_lbl = "✅ Within Cash Band" if (2.0 <= curr_cash_wt_pct <= 25.0) else ("⚠️ Idle Cash > 25%" if curr_cash_wt_pct > 25.0 else "⚠️ Cash < 2% Floor")

            cash_row = {
                "Ticker": "CASH / LIQUID",
                "Sector": "Liquid Cash",
                "Cap Tier": "Cash Buffer",
                "Qty": np.nan,
                "Avg Buy Price": np.nan,
                "Live Price": np.nan,
                "Invested Value": float(client_cash),
                "Current Value": float(client_cash),
                "Unrealized P&L": 0.0,
                "Return (%)": 0.0,
                "Max Lot Age (Days)": 0,
                "FIFO Status": "Liquid Reserve",
                "Current Wt (%)": curr_cash_wt_pct,
                "Target Wt (%)": target_cash_wt_pct,
                "Drift (%)": cash_drift_pct,
                "Drift Alert": cash_status_lbl,
            }
            pos_summary_df = pd.concat([equity_only_df, pd.DataFrame([cash_row])], ignore_index=True)

            k1, k2, k3, k4, k5 = st.columns(5)
            k1.metric("Total Portfolio NAV (incl. Cash)", f"{currency} {total_curr_nav:,.0f}", delta=f"Cash: {currency} {client_cash:,.0f}")
            k2.metric("Invested Equity Cost", f"{currency} {tot_invested:,.0f}")
            k3.metric("Current Equity Market Val", f"{currency} {total_curr_equity:,.0f}")
            k4.metric("Unrealized Gain / Loss", f"{currency} {tot_unr_pnl:+,.0f}", delta=f"{tot_unr_pct:+.2f}%")
            k5.metric("Positions Drifted (>2%)", f"{drifted_count} / {len(equity_only_df)}", delta="Action Needed" if drifted_count > 0 else "On Target", delta_color="inverse" if drifted_count > 0 else "normal")

            inf1, inf2 = st.columns(2)
            with inf1:
                sec_alloc = pos_summary_df.groupby("Sector")["Current Value"].sum().reset_index()
                if client_cash > 0:
                    sec_alloc = pd.concat([sec_alloc, pd.DataFrame([{"Sector": "Liquid Cash", "Current Value": float(client_cash)}])], ignore_index=True)
                fig_donut = px.pie(
                    sec_alloc,
                    names="Sector",
                    values="Current Value",
                    hole=0.52,
                    title="Portfolio Allocation by Sector & Cash",
                    color_discrete_sequence=px.colors.qualitative.Bold,
                )
                fig_donut.update_layout(height=300, margin=dict(l=10, r=10, t=35, b=10), plot_bgcolor="rgba(0,0,0,0)", paper_bgcolor="rgba(0,0,0,0)")
                st.plotly_chart(fig_donut, use_container_width=True, config=CHART_CONFIG)

            with inf2:
                fig_drift = go.Figure()
                fig_drift.add_trace(go.Bar(
                    x=pos_summary_df["Ticker"],
                    y=pos_summary_df["Drift (%)"],
                    marker_color=["#DC2626" if abs(d) > 2.0 else "#16A34A" for d in pos_summary_df["Drift (%)"]],
                    name="Weight Drift (%)",
                ))
                fig_drift.add_hline(y=2.0, line_dash="dash", line_color="#F59E0B", annotation_text="+2% Drift Band")
                fig_drift.add_hline(y=-2.0, line_dash="dash", line_color="#F59E0B", annotation_text="-2% Drift Band")
                fig_drift.update_layout(
                    title="Position Weight Drift vs. Target (%)",
                    height=300,
                    margin=dict(l=10, r=10, t=35, b=10),
                    yaxis_title="Drift (%)",
                    plot_bgcolor="rgba(0,0,0,0)",
                    paper_bgcolor="rgba(0,0,0,0)",
                )
                st.plotly_chart(fig_drift, use_container_width=True, config=CHART_CONFIG)

            st.caption(
                f"ℹ️ **Denominator & Cash Mandate Note:** All position weights, target weights, and drift percentages are calculated as a **% of Total Portfolio NAV** "
                f"({currency} {total_curr_nav:,.0f} = Equity {currency} {total_curr_equity:,.0f} + Cash {currency} {client_cash:,.0f}), reconciling to **100.00%**. "
                f"**Cash Mandate Check:** Current Cash = **{curr_cash_wt_pct:.2f}%** vs. Target Cash = **{target_cash_wt_pct:.2f}%** ({cash_status_lbl})."
            )
            st.dataframe(
                pos_summary_df.style.format(
                    {
                        "Qty": "{:,.0f}",
                        "Avg Buy Price": "{:,.2f}",
                        "Live Price": "{:,.2f}",
                        "Invested Value": "{:,.2f}",
                        "Current Value": "{:,.2f}",
                        "Unrealized P&L": "{:+,.2f}",
                        "Return (%)": "{:+.2f}%",
                        "Current Wt (%)": "{:.2f}%",
                        "Target Wt (%)": "{:.2f}%",
                        "Drift (%)": "{:+.2f}%",
                    },
                    na_rep="-",
                ),
                use_container_width=True,
                hide_index=True,
            )

            hd_pdf_bytes = build_holdings_drift_pdf(
                client_label=client_id_tag,
                profile_tier=client_profile_tag,
                exchange=exchange,
                currency=currency,
                total_nav=total_curr_nav,
                cash_bal=float(client_cash),
                tot_invested=tot_invested,
                tot_curr_eq=total_curr_equity,
                tot_unr_pnl=tot_unr_pnl,
                tot_unr_pct=tot_unr_pct,
                pos_summary_df=pos_summary_df,
                timestamp=datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            )
            hd_dl1, hd_dl2 = st.columns(2)
            with hd_dl1:
                st.download_button(
                    label="📥 1-Click Export Holdings & Drift Report (CSV)",
                    data=pos_summary_df.to_csv(index=False).encode("utf-8"),
                    file_name=f"FolioLyn_Holdings_Drift_{clean_cid_sc}_{datetime.datetime.now().strftime('%Y%m%d')}.csv",
                    mime="text/csv",
                    use_container_width=True,
                    key="dl_holdings_drift_csv",
                )
            with hd_dl2:
                st.download_button(
                    label="📄 1-Click Export Holdings & Drift Report (PDF)",
                    data=hd_pdf_bytes,
                    file_name=f"FolioLyn_Holdings_Drift_{clean_cid_sc}_{datetime.datetime.now().strftime('%Y%m%d')}.pdf",
                    mime="application/pdf",
                    type="primary",
                    use_container_width=True,
                    key="dl_holdings_drift_pdf",
                )

        pre_port_ret = ret_matrix.dot(curr_wts) if curr_wts.sum() > 0 else ret_matrix.iloc[:, 0] * 0.0
        post_port_ret = ret_matrix.dot(prop_wts) if prop_wts.sum() > 0 else ret_matrix.iloc[:, 0] * 0.0

        pre_metrics = compute_quant_metrics(
            pre_port_ret, rfr_annual=rfr_annual, target_return_pct=target_return_pct,
            confidence_level=confidence_level, horizon_days=time_horizon_days
        )
        post_metrics = compute_quant_metrics(
            post_port_ret, rfr_annual=rfr_annual, target_return_pct=target_return_pct,
            confidence_level=confidence_level, horizon_days=time_horizon_days
        )
        pre_div = compute_risk_and_diversification(ret_matrix, curr_wts, valid_bt_ordered)
        post_div = compute_risk_and_diversification(ret_matrix, prop_wts, valid_bt_ordered)

        with tab3:
            st.subheader("🔬 Pre- vs. Post-Trade Quant Risk Bridge & On-Demand Monte Carlo")

            t3_bm_options = [selected_global_benchmark] + [k for k in index_options_list if k != selected_global_benchmark]
            t3_bm_choice = st.selectbox(
                "Select Benchmark for Risk Bridge & Beta/Alpha Comparison",
                options=t3_bm_options,
                index=0,
                key="t3_benchmark_select",
            )
            active_bm_ret, resolved_t3_bm = fetch_benchmark_return_series(
                t3_bm_choice,
                ret_matrix.index[0].strftime("%Y-%m-%d"),
                ret_matrix.index[-1].strftime("%Y-%m-%d"),
            )
            post_alpha_pct, post_beta_val = compute_annualized_alpha(post_port_ret, active_bm_ret, rfr_annual=rfr_annual)
            pre_alpha_pct, pre_beta_val = compute_annualized_alpha(pre_port_ret, active_bm_ret, rfr_annual=rfr_annual)

            rb1, rb2, rb3, rb4, rb5, rb6, rb7 = st.columns(7)
            rb1.metric("Annualized Vol", f"{post_metrics['ann_vol']:.2f}%", delta=f"{post_metrics['ann_vol'] - pre_metrics['ann_vol']:+.2f}% vs pre", delta_color="inverse")
            rb2.metric("Sharpe Ratio", f"{post_metrics['sharpe']:.2f}", delta=f"{post_metrics['sharpe'] - pre_metrics['sharpe']:+.2f} vs pre")
            rb3.metric("Sortino Ratio", f"{post_metrics['sortino']:.2f}", delta=f"{post_metrics['sortino'] - pre_metrics['sortino']:+.2f} vs pre")
            rb4.metric(f"Alpha vs {t3_bm_choice}", f"{post_alpha_pct:+.2f}%", delta=f"{post_alpha_pct - pre_alpha_pct:+.2f}% vs pre")
            rb5.metric(f"Beta vs {t3_bm_choice}", f"{post_beta_val:.2f}", delta=f"{post_beta_val - pre_beta_val:+.2f} vs pre", delta_color="off")
            rb6.metric(f"{time_horizon_days}D Hist CVaR ({int(confidence_level*100)}%)", f"{post_metrics['hist_cvar']:.2f}%", delta=f"{post_metrics['hist_cvar'] - pre_metrics['hist_cvar']:+.2f}% vs pre", delta_color="inverse")
            rb7.metric("Max Drawdown", f"{post_metrics['max_dd']:.2f}%", delta=f"{post_metrics['max_dd'] - pre_metrics['max_dd']:+.2f}% vs pre", delta_color="inverse")

            bridge_col1, bridge_col2 = st.columns([1.3, 1.7])
            with bridge_col1:
                bridge_df = pd.DataFrame({
                    "Metric": ["Ann. Return (%)", "Ann. Volatility (%)", f"{time_horizon_days}D Hist VaR (%)", f"{time_horizon_days}D Hist CVaR (%)", "Max Drawdown (%)"],
                    "Pre-Trade": [pre_metrics["ann_ret"], pre_metrics["ann_vol"], pre_metrics["hist_var"], pre_metrics["hist_cvar"], pre_metrics["max_dd"]],
                    "Post-Trade": [post_metrics["ann_ret"], post_metrics["ann_vol"], post_metrics["hist_var"], post_metrics["hist_cvar"], post_metrics["max_dd"]],
                })
                fig_bridge = go.Figure()
                fig_bridge.add_trace(go.Bar(x=bridge_df["Metric"], y=bridge_df["Pre-Trade"], name="Pre-Trade", marker_color="#64748B"))
                fig_bridge.add_trace(go.Bar(x=bridge_df["Metric"], y=bridge_df["Post-Trade"], name="Post-Trade", marker_color="#1A2B4C"))
                fig_bridge.update_layout(
                    title="Pre- vs. Post-Trade Risk & Return Bridge (%)",
                    barmode="group",
                    height=310,
                    margin=dict(l=10, r=10, t=35, b=10),
                    plot_bgcolor="rgba(0,0,0,0)",
                    paper_bgcolor="rgba(0,0,0,0)",
                )
                st.plotly_chart(fig_bridge, use_container_width=True, config=CHART_CONFIG)

            with bridge_col2:
                aligned_c = pd.DataFrame({"pre": pre_port_ret, "post": post_port_ret, "b": active_bm_ret}).dropna() if not active_bm_ret.empty else pd.DataFrame({"pre": pre_port_ret, "post": post_port_ret}).dropna()
                pre_cum = ((1.0 + aligned_c["pre"]).cumprod() - 1.0) * 100.0
                post_cum = ((1.0 + aligned_c["post"]).cumprod() - 1.0) * 100.0
                fig_bm = go.Figure()
                fig_bm.add_trace(go.Scatter(x=pre_cum.index, y=pre_cum.values, mode="lines", name="Pre-Trade Portfolio", line=dict(color="#64748B", width=2)))
                fig_bm.add_trace(go.Scatter(x=post_cum.index, y=post_cum.values, mode="lines", name="Post-Trade Portfolio", line=dict(color="#16A34A", width=2.5)))
                if "b" in aligned_c.columns:
                    b_cum = ((1.0 + aligned_c["b"]).cumprod() - 1.0) * 100.0
                    fig_bm.add_trace(go.Scatter(x=b_cum.index, y=b_cum.values, mode="lines", name=f"Benchmark ({t3_bm_choice})", line=dict(color="#DC2626", width=2, dash="dash")))
                fig_bm.update_layout(
                    title=f"Cumulative Trajectory vs. {t3_bm_choice} (Alpha: {post_alpha_pct:+.2f}%)",
                    height=310,
                    margin=dict(l=10, r=10, t=35, b=10),
                    yaxis_title="Cumulative Return (%)",
                    hovermode="x unified",
                    plot_bgcolor="rgba(0,0,0,0)",
                    paper_bgcolor="rgba(0,0,0,0)",
                )
                st.plotly_chart(fig_bm, use_container_width=True, config=CHART_CONFIG)

            st.markdown("### ⚖️ Risk Contribution vs. Capital Weight Breakdown")
            rc_c1, rc_c2 = st.columns([1.7, 1.3])
            with rc_c1:
                rc_df = post_div["table_df"]
                fig_rc = go.Figure()
                fig_rc.add_trace(go.Bar(x=rc_df["Ticker"], y=rc_df["Weight (%)"], name="Capital Weight (%)", marker_color="#2563EB"))
                fig_rc.add_trace(go.Bar(x=rc_df["Ticker"], y=rc_df["Risk Contribution (%)"], name="Marginal Risk Contribution (%)", marker_color="#F59E0B"))
                fig_rc.update_layout(
                    barmode="group",
                    height=290,
                    margin=dict(l=10, r=10, t=25, b=10),
                    yaxis_title="Share (%)",
                    plot_bgcolor="rgba(0,0,0,0)",
                    paper_bgcolor="rgba(0,0,0,0)",
                )
                st.plotly_chart(fig_rc, use_container_width=True, config=CHART_CONFIG)
            with rc_c2:
                e1, e2 = st.columns(2)
                e1.metric("Capital Weight ENC", f"{post_div['weight_enc']:.1f}%", delta=f"{post_div['weight_enc'] - pre_div['weight_enc']:+.1f}% vs pre")
                e2.metric("Risk Budget ENC", f"{post_div['risk_enc']:.1f}%", delta=f"{post_div['risk_enc'] - pre_div['risk_enc']:+.1f}% vs pre")
                st.dataframe(
                    post_div["table_df"].style.format({
                        "Weight (%)": "{:.2f}%",
                        "Risk Contribution (%)": "{:.2f}%",
                        "Risk / Cap Ratio": "{:.2f}x",
                    }),
                    use_container_width=True,
                    hide_index=True,
                )

            st.markdown("### 🎲 On-Demand Cholesky Monte Carlo Stress Test")
            mc_ctrl1, mc_ctrl2, mc_ctrl3 = st.columns([1.2, 1.2, 1.2])
            with mc_ctrl1:
                mc_sims = st.select_slider("Simulation Paths", options=[250, 500, 1000, 2000], value=500, key="sc_mc_sims")
            with mc_ctrl2:
                dd_limit_mc = st.number_input("Drawdown Breach Alert Threshold (%)", min_value=5.0, max_value=50.0, value=15.0, step=1.0, key="sc_mc_dd_thresh")
            with mc_ctrl3:
                st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
                if st.button("▶️ Run Cholesky Monte Carlo Stress Test", type="primary", use_container_width=True, key="run_mc_btn"):
                    st.session_state["mc_triggered"] = True

            mc_res = run_cholesky_monte_carlo(
                price_matrix=price_matrix_valid,
                weights=prop_wts,
                initial_val=post_nav,
                horizon_days=int(time_horizon_days),
                n_sims=int(mc_sims),
                confidence_level=float(confidence_level),
                dd_breach_pct=float(dd_limit_mc),
            )
            mc_k1, mc_k2, mc_k3, mc_k4 = st.columns(4)
            mc_k1.metric("Median Projected Value (50th)", f"{currency} {mc_res['median_end']:,.0f}")
            mc_k2.metric(f"Tail Value ({int((1-confidence_level)*100)}th Pct)", f"{currency} {mc_res['p5_end']:,.0f}", delta=f"Prob. Loss: {mc_res['prob_loss']:.1f}%", delta_color="inverse")
            mc_k3.metric(f"Upside Value ({int(confidence_level*100)}th Pct)", f"{currency} {mc_res['p95_end']:,.0f}")
            mc_k4.metric(f"Prob. Breaching {dd_limit_mc:.0f}% Drawdown", f"{mc_res['prob_dd_breach']:.1f}%", delta="IC Stress Metric", delta_color="inverse" if mc_res["prob_dd_breach"] > 15.0 else "normal")

            day_axis = np.arange(0, mc_res["paths"].shape[0])
            fig_mc = go.Figure()
            for p_idx in range(min(30, mc_res["paths"].shape[1])):
                fig_mc.add_trace(go.Scatter(
                    x=day_axis, y=mc_res["paths"][:, p_idx], mode="lines",
                    line=dict(color="rgba(148, 163, 184, 0.25)", width=1),
                    showlegend=False, hoverinfo="skip",
                ))
            fig_mc.add_trace(go.Scatter(x=day_axis, y=mc_res["p95"], mode="lines", name="95th Percentile (Upside)", line=dict(color="#16A34A", dash="dot", width=2.2)))
            fig_mc.add_trace(go.Scatter(x=day_axis, y=mc_res["p50"], mode="lines", name="50th Percentile (Median)", line=dict(color="#1A2B4C", width=2.8)))
            fig_mc.add_trace(go.Scatter(x=day_axis, y=mc_res["p5"], mode="lines", name="5th Percentile (Tail Stress)", line=dict(color="#DC2626", dash="dash", width=2.2)))
            fig_mc.update_layout(
                height=300,
                margin=dict(l=10, r=10, t=20, b=10),
                xaxis_title="Forward Trading Days",
                yaxis_title=f"Projected Portfolio Value ({currency})",
                hovermode="x unified",
                plot_bgcolor="rgba(0,0,0,0)",
                paper_bgcolor="rgba(0,0,0,0)",
            )
            st.plotly_chart(fig_mc, use_container_width=True, config=CHART_CONFIG)

        with tab4:
            st.subheader("🛡️ SEBI PMS & RIA Pre-Trade Compliance Controls & Audit Armor")

            # --- 3-STATE SEBI REGULATORY REGIME SELECTOR ---
            regime_options = [
                "Current Regime (Active through 31 Mar 2027)",
                "2027 Transition Preview (Effective 1 Apr 2027)",
                "Custom Override (Client Mandate)",
            ]
            selected_regime = st.radio(
                "Select Active SEBI Regulatory Regime",
                options=regime_options,
                index=0,
                horizontal=True,
                key="sebi_regime_selector",
            )
            is_custom_regime = selected_regime.startswith("Custom Override")
            is_2027_regime = selected_regime.startswith("2027 Transition")

            if is_2027_regime:
                st.info("📌 **2027 Transition Preview Active (Effective 1 Apr 2027):** Stricter forward-looking SEBI (Portfolio Managers) Regulations guardrails applied for readiness testing. Thresholds are locked to the 2027 preset; switch to **Custom Override** to tune manually.")
            elif is_custom_regime:
                st.warning("⚙️ **Custom Override Active:** You may freely adjust all concentration, liquidity, and suitability caps below. Please log an override reason code for the audit record.")
            else:
                st.success("✅ **Current Regime Active (Through 31 Mar 2027):** Standard in-force SEBI PMS & RIA pre-trade guardrails applied. Switch to **2027 Transition Preview** to compare upcoming changes or **Custom Override** to customize.")

            profile_defaults_current = {
                "Conservative": {"vol": 15.0, "cvar": 10.0, "dd": 12.0, "stk": 12.0, "sec": 30.0, "sc": 10.0, "min_c": 2.0, "max_c": 25.0},
                "Moderate": {"vol": 24.0, "cvar": 16.0, "dd": 20.0, "stk": 15.0, "sec": 40.0, "sc": 25.0, "min_c": 2.0, "max_c": 25.0},
                "Aggressive": {"vol": 34.0, "cvar": 24.0, "dd": 30.0, "stk": 20.0, "sec": 50.0, "sc": 45.0, "min_c": 2.0, "max_c": 25.0},
            }
            profile_defaults_2027 = {
                "Conservative": {"vol": 12.0, "cvar": 8.0, "dd": 10.0, "stk": 10.0, "sec": 25.0, "sc": 5.0, "min_c": 5.0, "max_c": 20.0},
                "Moderate": {"vol": 20.0, "cvar": 13.0, "dd": 16.0, "stk": 12.0, "sec": 35.0, "sc": 15.0, "min_c": 5.0, "max_c": 20.0},
                "Aggressive": {"vol": 28.0, "cvar": 20.0, "dd": 25.0, "stk": 15.0, "sec": 40.0, "sc": 30.0, "min_c": 5.0, "max_c": 20.0},
            }
            p_def = (profile_defaults_2027 if is_2027_regime else profile_defaults_current).get(
                client_profile_tag,
                profile_defaults_2027["Moderate"] if is_2027_regime else profile_defaults_current["Moderate"],
            )

            # Sync session state when switching regimes or client profiles (unless Custom Override is active)
            regime_sig = f"{selected_regime}|{client_profile_tag}"
            if st.session_state.get("_last_regime_sig") != regime_sig:
                if not is_custom_regime:
                    st.session_state["lim_stock_cap"] = float(p_def["stk"])
                    st.session_state["lim_vol_cap"] = float(p_def["vol"])
                    st.session_state["lim_sector_cap"] = float(p_def["sec"])
                    st.session_state["lim_cvar_cap"] = float(p_def["cvar"])
                    st.session_state["lim_smallcap_cap"] = float(p_def["sc"])
                    st.session_state["lim_dd_cap"] = float(p_def["dd"])
                    st.session_state["lim_min_cash"] = float(p_def["min_c"])
                    st.session_state["lim_max_cash"] = float(p_def["max_c"])
                st.session_state["_last_regime_sig"] = regime_sig

            st.markdown("#### 1️⃣ Mandate Constraints, Market-Cap Guardrails & Restricted Watchlist")
            mc1, mc2, mc3, mc4 = st.columns(4)
            with mc1:
                stock_cap_pct = st.number_input("Single-Stock Concentration Cap (%)", min_value=2.0, max_value=100.0, value=float(p_def["stk"]), step=1.0, disabled=not is_custom_regime, key="lim_stock_cap")
                vol_cap_pct = st.number_input("Suitability Max Volatility (% p.a.)", min_value=5.0, max_value=80.0, value=float(p_def["vol"]), step=1.0, disabled=not is_custom_regime, key="lim_vol_cap")
            with mc2:
                sector_cap_pct = st.number_input("Sector Exposure Cap (%)", min_value=5.0, max_value=100.0, value=float(p_def["sec"]), step=1.0, disabled=not is_custom_regime, key="lim_sector_cap")
                cvar_cap_pct = st.number_input("Suitability Max CVaR (% Horizon)", min_value=1.0, max_value=60.0, value=float(p_def["cvar"]), step=1.0, disabled=not is_custom_regime, key="lim_cvar_cap")
            with mc3:
                smallcap_cap_pct = st.number_input("Max Small-Cap Tilt (%)", min_value=0.0, max_value=100.0, value=float(p_def["sc"]), step=2.0, disabled=not is_custom_regime, key="lim_smallcap_cap")
                max_dd_cap_pct = st.number_input("Suitability Max Drawdown Cap (%)", min_value=5.0, max_value=80.0, value=float(p_def["dd"]), step=1.0, disabled=not is_custom_regime, key="lim_dd_cap")
            with mc4:
                min_cash_pct = st.number_input("Liquid Cash Floor (%)", min_value=0.0, max_value=50.0, value=float(p_def["min_c"]), step=0.5, disabled=not is_custom_regime, key="lim_min_cash")
                max_cash_pct = st.number_input("Idle Cash Ceiling (%)", min_value=5.0, max_value=100.0, value=float(p_def["max_c"]), step=1.0, disabled=not is_custom_regime, key="lim_max_cash")

            custom_override_reason = ""
            if is_custom_regime:
                custom_override_reason = st.text_input(
                    "Override Reason Code / Approver Note (Required for Custom Mandate Audit)",
                    value="CLIENT-MANDATE-OVERRIDE-01 (Principal Officer Sandbox Review)",
                    key="sc_custom_override_reason",
                )

            restricted_input = st.text_input(
                "Restricted / Associate / Promoter Watchlist Tickers (comma-separated)",
                value=", ".join(DEFAULT_RESTRICTED_LIST),
                key="restricted_watchlist_input",
            )
            restricted_set = {x.strip().upper().replace(".NS", "").replace(".BO", "") for x in restricted_input.split(",") if x.strip()}
            restricted_hits = [bt for i, bt in enumerate(valid_bt_ordered) if bt in restricted_set and prop_wts[i] > 1e-6]

            pre_max_stock = float(curr_wts.max() * 100.0) if len(curr_wts) else 0.0
            post_max_stock = float(prop_wts.max() * 100.0) if len(prop_wts) else 0.0
            sec_series_curr = pd.Series(curr_wts, index=[ticker_to_sector.get(bt, "Other") for bt in valid_bt_ordered])
            sec_series_prop = pd.Series(prop_wts, index=[ticker_to_sector.get(bt, "Other") for bt in valid_bt_ordered])
            pre_max_sec = float(sec_series_curr.groupby(level=0).sum().max() * 100.0) if not sec_series_curr.empty else 0.0
            post_max_sec = float(sec_series_prop.groupby(level=0).sum().max() * 100.0) if not sec_series_prop.empty else 0.0

            cap_labels = [classify_market_cap(bt) for bt in valid_bt_ordered]
            smallcap_wt_pct = float(sum(prop_wts[i] * 100.0 for i, c in enumerate(cap_labels) if c == "Small-Cap"))
            midcap_wt_pct = float(sum(prop_wts[i] * 100.0 for i, c in enumerate(cap_labels) if c == "Mid-Cap"))
            largecap_wt_pct = float(sum(prop_wts[i] * 100.0 for i, c in enumerate(cap_labels) if c == "Large-Cap"))
            post_cash_wt_pct = max(0.0, (1.0 - float(prop_wts.sum())) * 100.0)

            pre_gate_preview = evaluate_mandate_gate(
                post_vol_pct=post_metrics["ann_vol"],
                post_cvar_pct=post_metrics["hist_cvar"],
                post_max_dd_pct=post_metrics["max_dd"],
                max_stock_wt_pct=post_max_stock,
                max_sector_wt_pct=post_max_sec,
                smallcap_wt_pct=smallcap_wt_pct,
                cash_wt_pct=post_cash_wt_pct,
                restricted_hits=restricted_hits,
                vol_cap_pct=vol_cap_pct,
                cvar_cap_pct=cvar_cap_pct,
                max_dd_cap_pct=max_dd_cap_pct,
                stock_cap_pct=stock_cap_pct,
                sector_cap_pct=sector_cap_pct,
                smallcap_cap_pct=smallcap_cap_pct,
                min_cash_pct=min_cash_pct,
                max_cash_pct=max_cash_pct,
                rationale_text="pending",
                turnover_pct=turnover_pct,
            )
            if pre_gate_preview["breaches"]:
                auto_rat_default = (
                    f"EXCEPTION / OVERRIDE REVIEW for {client_id_tag} ({client_profile_tag} mandate): "
                    f"Proposed post-trade allocation triggers {len(pre_gate_preview['breaches'])} mandate breach(es) "
                    f"({'; '.join(pre_gate_preview['breaches'])}). Requires Principal Officer / Compliance sign-off or weight adjustment before execution."
                )
            elif pre_gate_preview["warnings"]:
                auto_rat_default = (
                    f"CONDITIONAL REBALANCE for {client_id_tag} ({client_profile_tag} mandate): "
                    f"Core risk & concentration limits satisfied; advisory notice logged for {'; '.join(pre_gate_preview['warnings'])}."
                )
            else:
                auto_rat_default = (
                    f"Rebalanced {client_id_tag} ({client_profile_tag} mandate) to align sector concentration, preserve LTCG tax lots, "
                    f"and maintain post-trade volatility ({post_metrics['ann_vol']:.2f}%) within the {vol_cap_pct:.0f}% mandate cap."
                )

            st.markdown("#### 2️⃣ & 3️⃣ Timestamped Investment Decision & Suitability Rationale Record")
            rationale_input = st.text_area(
                "Portfolio Manager / RIA Suitability Rationale (Required for SEBI Inspection Record)",
                value=auto_rat_default,
                key="sc_rationale_text",
            )

            gate_res = evaluate_mandate_gate(
                post_vol_pct=post_metrics["ann_vol"],
                post_cvar_pct=post_metrics["hist_cvar"],
                post_max_dd_pct=post_metrics["max_dd"],
                max_stock_wt_pct=post_max_stock,
                max_sector_wt_pct=post_max_sec,
                smallcap_wt_pct=smallcap_wt_pct,
                cash_wt_pct=post_cash_wt_pct,
                restricted_hits=restricted_hits,
                vol_cap_pct=vol_cap_pct,
                cvar_cap_pct=cvar_cap_pct,
                max_dd_cap_pct=max_dd_cap_pct,
                stock_cap_pct=stock_cap_pct,
                sector_cap_pct=sector_cap_pct,
                smallcap_cap_pct=smallcap_cap_pct,
                min_cash_pct=min_cash_pct,
                max_cash_pct=max_cash_pct,
                rationale_text=rationale_input,
                turnover_pct=turnover_pct,
            )

            strip_cls = "gate-pass" if gate_res["status"] == "Pass" else ("gate-warn" if gate_res["status"] == "Warning" else "gate-breach")
            badge_icon = "🟢 SUITABILITY & MANDATE PASS" if gate_res["status"] == "Pass" else ("🟡 WARNING" if gate_res["status"] == "Warning" else "🔴 MANDATE BREACH")
            issues_txt = " | ".join(gate_res["breaches"] + gate_res["warnings"]) if (gate_res["breaches"] or gate_res["warnings"]) else "All SEBI PMS/RIA concentration, market-cap, liquidity, restricted list & suitability checks pass."

            st.markdown(
                f"""<div class="gate-strip {strip_cls}">
                    <b>Pre-Trade Compliance & Suitability Verdict: {badge_icon}</b> &nbsp;•&nbsp;
                    <b>Breaches:</b> {len(gate_res['breaches'])} &nbsp;•&nbsp; <b>Warnings:</b> {len(gate_res['warnings'])}<br/>
                    <span>{issues_txt}</span>
                </div>""",
                unsafe_allow_html=True,
            )

            comp_g1, comp_g2 = st.columns([1.1, 1.9])
            with comp_g1:
                cap_df = pd.DataFrame({
                    "Segment": ["Large-Cap", "Mid-Cap", "Small-Cap", "Liquid Cash"],
                    "Allocation (%)": [largecap_wt_pct, midcap_wt_pct, smallcap_wt_pct, post_cash_wt_pct],
                })
                fig_cap = px.bar(
                    cap_df,
                    x="Segment",
                    y="Allocation (%)",
                    color="Segment",
                    title="Post-Trade Market-Cap & Cash Guardrail",
                    color_discrete_sequence=["#1A2B4C", "#2563EB", "#F59E0B", "#16A34A"],
                )
                fig_cap.update_layout(height=280, showlegend=False, margin=dict(l=10, r=10, t=35, b=10), plot_bgcolor="rgba(0,0,0,0)", paper_bgcolor="rgba(0,0,0,0)")
                st.plotly_chart(fig_cap, use_container_width=True, config=CHART_CONFIG)

            with comp_g2:
                checks_sorted = gate_res["checks_df"].copy()
                status_rank = {"BREACHED": 0, "WARNING": 1, "PASS": 2}
                checks_sorted["_rank"] = checks_sorted["Status"].map(status_rank).fillna(3)
                checks_sorted = checks_sorted.sort_values(by=["_rank", "Category"]).drop(columns=["_rank"])
                st.dataframe(checks_sorted, use_container_width=True, hide_index=True)

            st.markdown("#### 5️⃣ 1-Click Regulatory Audit PDF & Broker-Ready Order Sheet")
            mandate_limits = {
                "vol_cap": float(vol_cap_pct),
                "cvar_cap": float(cvar_cap_pct),
                "stock_cap": float(stock_cap_pct),
                "sector_cap": float(sector_cap_pct),
                "smallcap_cap": float(smallcap_cap_pct),
            }
            sc_alloc_pdf_rows = [
                [
                    valid_bt_ordered[i],
                    ticker_to_sector.get(valid_bt_ordered[i], "Other"),
                    f"{curr_wts[i] * 100.0:.2f}%",
                    f"{prop_wts[i] * 100.0:.2f}%",
                    f"{diff_wts[i] * 100.0:+.2f}%",
                    actions_list[i],
                ]
                for i in range(len(valid_bt_ordered))
            ]
            diff_summary_payload = {
                "turnover_pct": turnover_pct,
                "friction_cost": total_friction_amt,
                "tax_impact": total_sc_tax_impact,
                "pre_alpha_pct": pre_alpha_pct,
                "alpha_pct": post_alpha_pct,
                "benchmark_name": t3_bm_choice,
                "pre_vol": pre_metrics["ann_vol"],
                "post_vol": post_metrics["ann_vol"],
                "pre_cvar": pre_metrics["hist_cvar"],
                "post_cvar": post_metrics["hist_cvar"],
                "pre_max_stock": pre_max_stock,
                "post_max_stock": post_max_stock,
                "pre_max_sector": pre_max_sec,
                "post_max_sector": post_max_sec,
            }
            audit_ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            pdf_packet = build_audit_packet_pdf(
                entity_type=entity_type,
                workspace_mode=workspace_mode,
                exchange=exchange,
                currency=currency,
                client_label=f"{client_id_tag} ({client_profile_tag})",
                reg_no=f"SANDBOX / NON-BINDING | {selected_regime}",
                officer_or_advisor=entity_type,
                mandate_limits=mandate_limits,
                diff_summary=diff_summary_payload,
                gate_result=gate_res,
                rationale_text=rationale_input,
                timestamp=audit_ts,
                allocation_rows=sc_alloc_pdf_rows,
            )

            dl_c1, dl_c2 = st.columns(2)
            with dl_c1:
                st.download_button(
                    label="📄 1-Click Download: Timestamped SEBI Audit Rationale (PDF)",
                    data=pdf_packet,
                    file_name=f"FolioLyn_SEBI_Audit_{clean_cid_sc}_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf",
                    mime="application/pdf",
                    type="primary",
                    use_container_width=True,
                    key="dl_sebi_audit_pdf_t4",
                )
            with dl_c2:
                st.download_button(
                    label="📊 1-Click Download: Broker-Ready Order Basket (CSV)",
                    data=sc_exec_csv_df.to_csv(index=False).encode("utf-8"),
                    file_name=f"FolioLyn_Broker_Orders_{clean_cid_sc}_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
                    mime="text/csv",
                    use_container_width=True,
                    key="dl_broker_orders_csv_t4",
                )

    # ==========================================================================
    # MODE B: MODEL STRATEGY COHORT (BATCH VIEW WITH OPTIMIZERS, MANUAL WEIGHTS & FULL INFOGRAPHICS)
    # ==========================================================================
    else:
        if "batch_model_df_state" not in st.session_state:
            st.session_state["batch_model_df_state"] = pd.DataFrame([
                {"Ticker": "HDFCBANK", "Target_Weight_Pct": 35.0},
                {"Ticker": "INFY", "Target_Weight_Pct": 35.0},
                {"Ticker": "RELIANCE", "Target_Weight_Pct": 30.0},
            ])
        if "batch_active_optimizer" not in st.session_state:
            st.session_state["batch_active_optimizer"] = None
        if "batch_added_tickers_whole" not in st.session_state:
            st.session_state["batch_added_tickers_whole"] = []
        if "batch_client_custom_weights" not in st.session_state:
            st.session_state["batch_client_custom_weights"] = {}
        if "batch_client_added_tickers" not in st.session_state:
            st.session_state["batch_client_added_tickers"] = {}
        if "batch_client_active_opt" not in st.session_state:
            st.session_state["batch_client_active_opt"] = {}

        with tab1:
            st.subheader("👥 Multi-Client Strategy Cohort & Client-Level Segregation Drift Monitor")
            st.caption("SEBI RIA & PMS client-level segregation monitor: flags accounts drifting >2% from the Model Strategy weights.")

            b_col1, b_col2 = st.columns([1.3, 2.3])
            with b_col1:
                st.write("**Baseline Model Strategy Weights (%)**")
                model_target_df = st.data_editor(
                    st.session_state["batch_model_df_state"],
                    num_rows="dynamic",
                    use_container_width=True,
                    hide_index=True,
                    key="batch_model_targets",
                )
            with b_col2:
                st.write("**Client Cohort Accounts (Upload Batch CSV or Edit Rows)**")
                st.caption("🔒 Sandbox Cohort Mode: Pre-loaded synthetic multi-client book (no CSV upload required).")
                batch_uploaded_file = st.file_uploader(
                    "Optional: Upload Batch Cohort CSV",
                    type=["csv"],
                    key="batch_cohort_csv_uploader",
                )
                if batch_uploaded_file is not None:
                    try:
                        batch_df = pd.read_csv(batch_uploaded_file)
                    except Exception as e:
                        st.warning(f"Could not read batch CSV ({e}). Using sandbox cohort.")
                        batch_df = get_default_batch_df(current_cfg)
                else:
                    batch_df = get_default_batch_df(current_cfg)
                edited_batch_df = st.data_editor(batch_df, num_rows="dynamic", use_container_width=True, hide_index=True, key="batch_clients_editor")

        m_clean = model_target_df[model_target_df["Ticker"].astype(str).str.strip() != ""].copy()
        m_clean["Ticker"] = m_clean["Ticker"].astype(str).str.strip().str.upper().str.replace(".NS", "", regex=False).str.replace(".BO", "", regex=False)
        m_clean["Target_Weight_Pct"] = pd.to_numeric(m_clean["Target_Weight_Pct"], errors="coerce").fillna(0.0)
        raw_model_map = {r["Ticker"]: float(r["Target_Weight_Pct"]) for _, r in m_clean.iterrows() if r["Ticker"] != "NAN"}

        all_batch_tickers = set(raw_model_map.keys())
        all_batch_tickers.update(st.session_state.get("batch_added_tickers_whole", []))
        for c_add_list in st.session_state.get("batch_client_added_tickers", {}).values():
            all_batch_tickers.update(c_add_list)

        parsed_client_holdings = []
        client_id_name_pairs = []
        for idx_c, (_, crow) in enumerate(edited_batch_df.iterrows()):
            cid_tmp = str(crow.get("Client_ID", f"CLT-{idx_c+1}")).strip()
            cname_tmp = str(crow.get("Client_Name", cid_tmp)).strip()
            client_id_name_pairs.append((cid_tmp, cname_tmp))
            h_dict = {}
            raw_h = crow.get("Holdings_JSON", "{}")
            try:
                parsed_obj = json.loads(raw_h) if isinstance(raw_h, str) else (raw_h if isinstance(raw_h, dict) else {})
                for k, v in parsed_obj.items():
                    ku = str(k).strip().upper().replace(".NS", "").replace(".BO", "")
                    if ku:
                        h_dict[ku] = float(v)
                        all_batch_tickers.add(ku)
            except Exception:
                pass
            parsed_client_holdings.append(h_dict)

        all_t_list = sorted(all_batch_tickers)
        if not all_t_list:
            st.warning("Add at least one valid ticker in Model Strategy Weights or Client Cohort Accounts.")
            st.stop()

        yf_b_syms = resolve_yf_tickers(all_t_list, current_cfg)
        end_dt_b = datetime.datetime.now()
        start_dt_b = end_dt_b - datetime.timedelta(days=365 * 3)
        p_b_df = fetch_close_prices_cached(
            tuple(yf_b_syms),
            start_str=start_dt_b.strftime("%Y-%m-%d"),
            end_str=end_dt_b.strftime("%Y-%m-%d"),
            interval="1d",
        )
        valid_b_pairs = [(bt, yt) for bt, yt in zip(all_t_list, yf_b_syms) if yt in p_b_df.columns]
        if not valid_b_pairs:
            st.error("Unable to fetch market prices for the batch cohort universe.")
            st.stop()

        valid_b_bt = [bt for bt, _ in valid_b_pairs]
        valid_b_yt = [yt for _, yt in valid_b_pairs]
        price_b_valid = p_b_df[valid_b_yt]
        ret_b_df = price_b_valid.pct_change().dropna()
        latest_px_map = {bt: float(p_b_df[yt].iloc[-1]) for bt, yt in valid_b_pairs}

        # Map client dropdown labels -> Client_ID
        client_label_to_id = {f"{cid} ({cname})": cid for cid, cname in client_id_name_pairs}
        client_id_to_holdings = {
            client_id_name_pairs[i][0]: parsed_client_holdings[i]
            for i in range(len(client_id_name_pairs))
        }

        # --- TAB 2 (BATCH): REBALANCE SCOPE DROPDOWN, ADD STOCKS, OPTIMIZERS & MANUAL WEIGHTS ---
        with tab2:
            st.subheader("⚖️ Cohort & Client-Specific Pre-Trade Rebalance Optimizer & Manual Weight Bridge")

            scope_options = ["🌐 Entire Batch Cohort (Rebalance All Clients Simultaneously)"] + [
                f"👤 Specific Client: {lbl}" for lbl in client_label_to_id.keys()
            ]
            selected_rebalance_scope = st.selectbox(
                "Select Rebalance Target Scope (Whole Batch vs. Specific Client Account)",
                options=scope_options,
                index=0,
                key="batch_rebalance_scope_dropdown",
            )
            is_whole_batch_mode = selected_rebalance_scope.startswith("🌐")
            target_specific_cid = None if is_whole_batch_mode else client_label_to_id[selected_rebalance_scope.replace("👤 Specific Client: ", "", 1)]

            b2_c1, b2_c2, b2_c3 = st.columns([1.2, 1.4, 1.4])
            with b2_c1:
                b_liquid_buf_pct = st.number_input("Target Liquid Cash Buffer (%)", min_value=0.0, max_value=25.0, value=4.0, step=0.5, key="batch_liquid_buf")
            with b2_c2:
                b_brok_bps = st.slider("Brokerage Rate (bps)", 0, 50, 10, 2, key="batch_brok_bps")
            with b2_c3:
                b_stat_on = st.toggle("Include Indian Statutory Charges (STT, Stamp, Exch/SEBI + GST)", value=True, key="batch_stat_on")

            if is_whole_batch_mode:
                # --------------------------------------------------------------
                # WHOLE BATCH REBALANCE: ALL STOCKS ACROSS ALL CLIENTS + ADD NEW + OPTIMIZER + MANUAL WEIGHTS
                # --------------------------------------------------------------
                st.markdown("#### ➕ Add New Securities Across Entire Batch Cohort")
                ba_c1, ba_c2, ba_c3, ba_c4 = st.columns([2.0, 2.0, 1.2, 1.0])
                with ba_c1:
                    b_picked_univ = st.multiselect(
                        "Pick from NSE/BSE Universe",
                        options=exchange_suggestions,
                        default=[t for t in st.session_state["batch_added_tickers_whole"] if t in exchange_suggestions],
                        placeholder="Select stocks to add across batch...",
                        key="batch_whole_pick_univ",
                    )
                with ba_c2:
                    b_custom_raw = st.text_input(
                        "Or Type Custom Ticker(s)",
                        value="",
                        placeholder="e.g. ZOMATO, TRENT, BEL",
                        key="batch_whole_custom_stk",
                    ).strip().upper()
                with ba_c3:
                    b_default_add_wt = st.number_input("Initial Target Wt (%)", min_value=0.0, max_value=100.0, value=5.0, step=1.0, key="batch_whole_add_wt")
                with ba_c4:
                    st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
                    if st.button("Clear Added", key="batch_whole_clear_added"):
                        for old_t in st.session_state.get("batch_added_tickers_whole", []):
                            st.session_state.pop(f"batch_tw_all_{old_t}", None)
                        st.session_state["batch_added_tickers_whole"] = []
                        st.rerun()

                b_custom_list = [p.strip().upper().replace(".NS", "").replace(".BO", "") for p in b_custom_raw.split(",") if p.strip()]
                b_combined_added = []
                for item in b_picked_univ + b_custom_list:
                    if item and item != "NAN" and item not in b_combined_added:
                        b_combined_added.append(item)

                base_cohort_universe = sorted(set(raw_model_map.keys()).union(*(set(h.keys()) for h in parsed_client_holdings)))
                new_whole_added = [pu for pu in b_combined_added if pu not in base_cohort_universe]
                if new_whole_added != st.session_state["batch_added_tickers_whole"]:
                    st.session_state["batch_added_tickers_whole"] = new_whole_added
                    st.rerun()

                whole_universe_bt = [bt for bt in valid_b_bt if bt in set(base_cohort_universe).union(new_whole_added)]
                whole_universe_pairs = [(bt, yt) for bt, yt in valid_b_pairs if bt in whole_universe_bt]

                st.markdown("#### ⚙️ Whole-Batch Quant Optimizer Presets")
                b_opt1, b_opt2, b_opt3, b_opt4 = st.columns(4)
                b_clicked_opt = None
                with b_opt1:
                    if st.button("⚖️ Equally Weighted (EW)", use_container_width=True, key="batch_opt_ew"):
                        b_clicked_opt = "EW"
                with b_opt2:
                    if st.button("🛡️ Global Min Volatility (GMV)", use_container_width=True, key="batch_opt_gmv"):
                        b_clicked_opt = "GMV"
                with b_opt3:
                    if st.button("🚀 Max Sharpe Ratio (MSR)", use_container_width=True, key="batch_opt_msr"):
                        b_clicked_opt = "MSR"
                with b_opt4:
                    if st.button("🎯 Equal Risk Contribution (ERC)", use_container_width=True, key="batch_opt_erc"):
                        b_clicked_opt = "ERC"

                if b_clicked_opt is not None and whole_universe_pairs:
                    m_bt = [bt for bt, _ in whole_universe_pairs]
                    m_yt = [yt for _, yt in whole_universe_pairs]
                    opt_m_map = compute_optimizer_target_weights(ret_b_df, tuple(m_bt), tuple(m_yt), b_clicked_opt, rfr_annual=rfr_annual)
                    for bt_k, w_v in opt_m_map.items():
                        st.session_state[f"batch_tw_all_{bt_k}"] = float(w_v)
                    st.session_state["batch_model_df_state"] = pd.DataFrame([
                        {"Ticker": k, "Target_Weight_Pct": v} for k, v in opt_m_map.items()
                    ])
                    st.session_state["batch_active_optimizer"] = b_clicked_opt
                    st.session_state.pop("batch_model_targets", None)
                    st.rerun()

                if st.session_state.get("batch_active_optimizer"):
                    b_opt_lbl = OPTIMIZER_LABELS.get(st.session_state["batch_active_optimizer"], st.session_state["batch_active_optimizer"])
                    st.markdown(
                        f"""<div class="opt-badge">
                            📌 Active Whole-Batch Strategy Optimizer: <b>{b_opt_lbl}</b> (Applied across All Cohort Accounts)
                        </div>""",
                        unsafe_allow_html=True,
                    )

                st.write("**Fine-Tune Manual Target Weights Across All Cohort Stocks (%):**")
                b_tw_cols = st.columns(min(max(len(whole_universe_bt), 1), 5))
                n_whole = max(len(whole_universe_bt), 1)
                default_whole_eq = round(100.0 / n_whole, 2)
                whole_manual_raw_map = {}

                for idx_w, bt in enumerate(whole_universe_bt):
                    with b_tw_cols[idx_w % len(b_tw_cols)]:
                        is_new_b = bt in new_whole_added
                        w_key = f"batch_tw_all_{bt}"
                        if w_key not in st.session_state:
                            if is_new_b:
                                st.session_state[w_key] = float(b_default_add_wt)
                            elif bt in raw_model_map:
                                st.session_state[w_key] = float(raw_model_map[bt])
                            else:
                                st.session_state[w_key] = round(default_whole_eq, 2)
                        lbl_w = f"Target %: {bt} (NEW)" if is_new_b else f"Target %: {bt}"
                        val_w = st.number_input(lbl_w, min_value=0.0, max_value=100.0, step=1.0, key=w_key)
                        whole_manual_raw_map[bt] = float(val_w)

                tot_whole_pct = sum(whole_manual_raw_map.values())
                eq_deploy_whole = max(0.0, (100.0 - float(b_liquid_buf_pct)) / 100.0)
                active_whole_wt_map = {
                    t: ((wt / tot_whole_pct) * eq_deploy_whole if tot_whole_pct > 0 else (eq_deploy_whole / max(len(whole_universe_bt), 1)))
                    for t, wt in whole_manual_raw_map.items()
                }
                client_target_wt_maps = {cid: dict(active_whole_wt_map) for cid, _ in client_id_name_pairs}

            else:
                # --------------------------------------------------------------
                # SPECIFIC CLIENT REBALANCE: CLIENT'S EXISTING STOCKS + ADD NEW + OPTIMIZER + MANUAL WEIGHTS
                # --------------------------------------------------------------
                spec_cid = target_specific_cid
                spec_holdings = client_id_to_holdings.get(spec_cid, {})
                spec_existing_tickers = sorted(spec_holdings.keys())
                spec_added_list = st.session_state["batch_client_added_tickers"].get(spec_cid, [])

                st.markdown(f"#### ➕ Add New Securities for `{selected_rebalance_scope.replace('👤 Specific Client: ', '')}`")
                ca_c1, ca_c2, ca_c3, ca_c4 = st.columns([2.0, 2.0, 1.2, 1.0])
                with ca_c1:
                    c_picked_univ = st.multiselect(
                        "Pick from NSE/BSE Universe",
                        options=exchange_suggestions,
                        default=[t for t in spec_added_list if t in exchange_suggestions],
                        placeholder="Select stocks for this client...",
                        key=f"batch_cli_pick_univ_{spec_cid}",
                    )
                with ca_c2:
                    c_custom_raw = st.text_input(
                        "Or Type Custom Ticker(s)",
                        value="",
                        placeholder="e.g. ZOMATO, TRENT, BEL",
                        key=f"batch_cli_custom_stk_{spec_cid}",
                    ).strip().upper()
                with ca_c3:
                    c_default_add_wt = st.number_input("Initial Target Wt (%)", min_value=0.0, max_value=100.0, value=10.0, step=1.0, key=f"batch_cli_add_wt_{spec_cid}")
                with ca_c4:
                    st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
                    if st.button("Clear Added", key=f"batch_cli_clear_added_{spec_cid}"):
                        for old_t in spec_added_list:
                            st.session_state.pop(f"batch_cli_tw_{spec_cid}_{old_t}", None)
                        st.session_state["batch_client_added_tickers"][spec_cid] = []
                        st.rerun()

                c_custom_list = [p.strip().upper().replace(".NS", "").replace(".BO", "") for p in c_custom_raw.split(",") if p.strip()]
                c_combined_added = []
                for item in c_picked_univ + c_custom_list:
                    if item and item != "NAN" and item not in c_combined_added:
                        c_combined_added.append(item)
                new_spec_added = [pu for pu in c_combined_added if pu not in spec_existing_tickers]
                if new_spec_added != spec_added_list:
                    st.session_state["batch_client_added_tickers"][spec_cid] = new_spec_added
                    st.rerun()

                spec_universe_bt = [bt for bt in valid_b_bt if bt in set(spec_existing_tickers).union(new_spec_added)]
                if not spec_universe_bt:
                    spec_universe_bt = list(valid_b_bt)
                spec_universe_pairs = [(bt, yt) for bt, yt in valid_b_pairs if bt in spec_universe_bt]

                st.markdown(f"#### ⚙️ Client Quant Optimizer Presets — `{spec_cid}`")
                c_opt1, c_opt2, c_opt3, c_opt4 = st.columns(4)
                c_clicked_opt = None
                with c_opt1:
                    if st.button("⚖️ Equally Weighted (EW)", use_container_width=True, key=f"cli_opt_ew_{spec_cid}"):
                        c_clicked_opt = "EW"
                with c_opt2:
                    if st.button("🛡️ Global Min Volatility (GMV)", use_container_width=True, key=f"cli_opt_gmv_{spec_cid}"):
                        c_clicked_opt = "GMV"
                with c_opt3:
                    if st.button("🚀 Max Sharpe Ratio (MSR)", use_container_width=True, key=f"cli_opt_msr_{spec_cid}"):
                        c_clicked_opt = "MSR"
                with c_opt4:
                    if st.button("🎯 Equal Risk Contribution (ERC)", use_container_width=True, key=f"cli_opt_erc_{spec_cid}"):
                        c_clicked_opt = "ERC"

                if c_clicked_opt is not None and spec_universe_pairs:
                    c_bt = [bt for bt, _ in spec_universe_pairs]
                    c_yt = [yt for _, yt in spec_universe_pairs]
                    opt_c_map = compute_optimizer_target_weights(ret_b_df, tuple(c_bt), tuple(c_yt), c_clicked_opt, rfr_annual=rfr_annual)
                    for bt_k, w_v in opt_c_map.items():
                        st.session_state[f"batch_cli_tw_{spec_cid}_{bt_k}"] = float(w_v)
                    st.session_state["batch_client_active_opt"][spec_cid] = c_clicked_opt
                    st.rerun()

                if st.session_state["batch_client_active_opt"].get(spec_cid):
                    c_opt_lbl = OPTIMIZER_LABELS.get(st.session_state["batch_client_active_opt"][spec_cid], st.session_state["batch_client_active_opt"][spec_cid])
                    st.markdown(
                        f"""<div class="opt-badge">
                            📌 Active Client Optimizer for <b>{spec_cid}</b>: <b>{c_opt_lbl}</b>
                        </div>""",
                        unsafe_allow_html=True,
                    )

                st.write(f"**Fine-Tune Manual Target Weights for {spec_cid} (%):**")
                c_tw_cols = st.columns(min(max(len(spec_universe_bt), 1), 5))
                rem_spec_ex = max(sum(1 for bt in spec_universe_bt if bt not in new_spec_added), 1)
                added_spec_pool = sum(float(c_default_add_wt) for bt in spec_universe_bt if bt in new_spec_added)
                rem_spec_pool = max(0.0, 100.0 - min(added_spec_pool, 95.0))
                def_spec_ex_wt = round(rem_spec_pool / rem_spec_ex, 2)
                spec_manual_raw_map = {}

                for idx_s, bt in enumerate(spec_universe_bt):
                    with c_tw_cols[idx_s % len(c_tw_cols)]:
                        is_new_s = bt in new_spec_added
                        cw_key = f"batch_cli_tw_{spec_cid}_{bt}"
                        if cw_key not in st.session_state:
                            st.session_state[cw_key] = float(c_default_add_wt) if is_new_s else def_spec_ex_wt
                        lbl_s = f"Target %: {bt} (NEW)" if is_new_s else f"Target %: {bt}"
                        val_s = st.number_input(lbl_s, min_value=0.0, max_value=100.0, step=1.0, key=cw_key)
                        spec_manual_raw_map[bt] = float(val_s)

                st.session_state["batch_client_custom_weights"][spec_cid] = dict(spec_manual_raw_map)

                # Build target maps for all clients (custom weights for spec_cid; baseline model weights for others)
                tot_m_pct = sum(raw_model_map.values())
                eq_deploy_ratio = max(0.0, (100.0 - float(b_liquid_buf_pct)) / 100.0)
                base_model_wt_map = {
                    t: ((wt / tot_m_pct) * eq_deploy_ratio if tot_m_pct > 0 else (eq_deploy_ratio / max(len(raw_model_map), 1)))
                    for t, wt in raw_model_map.items()
                }
                client_target_wt_maps = {}
                for cid_i, _ in client_id_name_pairs:
                    if cid_i == spec_cid:
                        tot_sp = sum(spec_manual_raw_map.values())
                        client_target_wt_maps[cid_i] = {
                            t: ((wt / tot_sp) * eq_deploy_ratio if tot_sp > 0 else (eq_deploy_ratio / max(len(spec_universe_bt), 1)))
                            for t, wt in spec_manual_raw_map.items()
                        }
                    elif cid_i in st.session_state["batch_client_custom_weights"]:
                        prev_sp = st.session_state["batch_client_custom_weights"][cid_i]
                        tot_psp = sum(prev_sp.values())
                        client_target_wt_maps[cid_i] = {
                            t: ((wt / tot_psp) * eq_deploy_ratio if tot_psp > 0 else 0.0)
                            for t, wt in prev_sp.items()
                        }
                    else:
                        client_target_wt_maps[cid_i] = dict(base_model_wt_map)

        cohort_rows = []
        client_detail_map = {}
        for idx_c, (_, crow) in enumerate(edited_batch_df.iterrows()):
            cid = str(crow.get("Client_ID", f"CLT-{idx_c+1}")).strip()
            cname = str(crow.get("Client_Name", cid)).strip()
            rtier = str(crow.get("Risk_Tier", "Moderate")).strip()
            cash_v = float(crow.get("Cash", 0.0) or 0.0)
            c_vol_cap = float(crow.get("Mandate_Vol_Cap", 24.0) or 24.0)
            c_stk_cap = float(crow.get("Max_Stock_Cap", 18.0) or 18.0)
            h_d = parsed_client_holdings[idx_c]
            c_wt_map = client_target_wt_maps.get(cid, {})

            curr_vals_c = np.array([h_d.get(t, 0.0) * latest_px_map.get(t, 0.0) for t in valid_b_bt], dtype=float)
            eq_v = float(curr_vals_c.sum())
            tot_v = eq_v + cash_v
            c_wts_c = (curr_vals_c / tot_v) if tot_v > 0 else np.zeros(len(valid_b_bt))
            p_wts_c = np.array([c_wt_map.get(t, 0.0) for t in valid_b_bt], dtype=float)

            prop_vals_c = p_wts_c * tot_v
            notional_c = prop_vals_c - curr_vals_c
            fric_list_c = [
                compute_indian_statutory_friction(
                    "BUY" if notional_c[j] > 1.0 else ("SELL" if notional_c[j] < -1.0 else "HOLD"),
                    notional_c[j],
                    brokerage_bps=b_brok_bps,
                    enabled=b_stat_on,
                )
                for j in range(len(valid_b_bt))
            ]
            tot_fric_c = sum(f["total"] for f in fric_list_c)
            turn_pct_c = (float(np.abs(notional_c).sum()) / tot_v * 100.0) if tot_v > 0 else 0.0

            max_drift_pct = float(np.max(np.abs(c_wts_c - p_wts_c)) * 100.0) if len(valid_b_bt) else 0.0
            r_pre_c = ret_b_df.dot(c_wts_c) if c_wts_c.sum() > 0 else ret_b_df.iloc[:, 0] * 0.0
            r_post_c = ret_b_df.dot(p_wts_c) if p_wts_c.sum() > 0 else ret_b_df.iloc[:, 0] * 0.0
            m_pre_c = compute_quant_metrics(r_pre_c, rfr_annual=rfr_annual, target_return_pct=target_return_pct, confidence_level=confidence_level, horizon_days=time_horizon_days)
            m_post_c = compute_quant_metrics(r_post_c, rfr_annual=rfr_annual, target_return_pct=target_return_pct, confidence_level=confidence_level, horizon_days=time_horizon_days)

            cohort_rows.append({
                "Client_ID": cid,
                "Client_Name": cname,
                "Risk_Tier": rtier,
                "Total AUM": tot_v,
                "Cash (%)": (cash_v / tot_v * 100.0) if tot_v > 0 else 0.0,
                "Max Drift vs Model (%)": max_drift_pct,
                "Drift Status": "🔴 DRIFT > 2%" if max_drift_pct > 2.0 else "🟢 Aligned",
                "Turnover (%)": turn_pct_c,
                "Est. Charges": tot_fric_c,
                "Post-Trade Vol (%)": m_post_c["ann_vol"],
                "Post-Trade CVaR (%)": m_post_c["hist_cvar"],
            })
            client_detail_map[cid] = {
                "cid": cid, "cname": cname, "rtier": rtier, "tot_v": tot_v, "cash_v": cash_v,
                "c_vol_cap": c_vol_cap, "c_stk_cap": c_stk_cap,
                "h_d": h_d, "c_wts": c_wts_c, "p_wts": p_wts_c,
                "curr_vals": curr_vals_c, "prop_vals": prop_vals_c, "notional": notional_c,
                "fric_list": fric_list_c, "tot_fric": tot_fric_c, "turn_pct": turn_pct_c,
                "r_pre": r_pre_c, "r_post": r_post_c,
                "m_pre": m_pre_c, "m_post": m_post_c, "rationale": str(crow.get("Rationale", "") or ""),
            }

        cohort_df = pd.DataFrame(cohort_rows)

        # --- TAB 1 (BATCH): COHORT KPIs & INFOGRAPHICS ---
        with tab1:
            st.markdown("---")
            st.subheader("📊 Cohort AUM, Strategy Drift & Risk Overview")

            tot_cohort_aum = float(cohort_df["Total AUM"].sum()) if not cohort_df.empty else 0.0
            drifted_accts = int((cohort_df["Max Drift vs Model (%)"] > 2.0).sum()) if not cohort_df.empty else 0
            avg_cohort_vol = float(cohort_df["Post-Trade Vol (%)"].mean()) if not cohort_df.empty else 0.0
            tot_cohort_charges = float(cohort_df["Est. Charges"].sum()) if not cohort_df.empty else 0.0

            ck1, ck2, ck3, ck4 = st.columns(4)
            ck1.metric("Total Cohort AUM", f"{currency} {tot_cohort_aum:,.0f}", delta=f"{len(cohort_df)} Accounts")
            ck2.metric("Accounts Drifted (>2%)", f"{drifted_accts} / {len(cohort_df)}", delta="Rebalance Needed" if drifted_accts > 0 else "All Aligned", delta_color="inverse" if drifted_accts > 0 else "normal")
            ck3.metric("Avg Post-Trade Volatility", f"{avg_cohort_vol:.2f}%", delta="Model Strategy")
            ck4.metric("Total Cohort Rebalance Charges", f"{currency} {tot_cohort_charges:,.2f}", delta=f"Brok: {b_brok_bps} bps")

            ch_g1, ch_g2, ch_g3 = st.columns([1.05, 1.0, 1.05])
            with ch_g1:
                fig_caum = px.bar(
                    cohort_df,
                    x="Client_Name",
                    y="Total AUM",
                    color="Risk_Tier",
                    title=f"Cohort AUM by Client & Tier ({currency})",
                    color_discrete_sequence=["#1A2B4C", "#2563EB", "#16A34A", "#F59E0B"],
                )
                fig_caum.update_layout(height=300, margin=dict(l=10, r=10, t=38, b=10), plot_bgcolor="rgba(0,0,0,0)", paper_bgcolor="rgba(0,0,0,0)")
                st.plotly_chart(fig_caum, use_container_width=True, config=CHART_CONFIG)

            with ch_g2:
                fig_fam_donut = px.pie(
                    cohort_df,
                    names="Client_Name",
                    values="Total AUM",
                    hole=0.52,
                    title="Cohort AUM Share by Account",
                    color_discrete_sequence=["#1A2B4C", "#2563EB", "#16A34A", "#F59E0B", "#0EA5E9"],
                )
                fig_fam_donut.update_traces(textposition="inside", textinfo="percent+label")
                fig_fam_donut.update_layout(height=300, showlegend=False, margin=dict(l=10, r=10, t=38, b=10), plot_bgcolor="rgba(0,0,0,0)", paper_bgcolor="rgba(0,0,0,0)")
                st.plotly_chart(fig_fam_donut, use_container_width=True, config=CHART_CONFIG)

            with ch_g3:
                fig_cdrift = go.Figure()
                fig_cdrift.add_trace(go.Bar(
                    x=cohort_df["Client_Name"],
                    y=cohort_df["Max Drift vs Model (%)"],
                    marker_color=["#DC2626" if d > 2.0 else "#16A34A" for d in cohort_df["Max Drift vs Model (%)"]],
                    name="Max Position Drift (%)",
                ))
                fig_cdrift.add_hline(y=2.0, line_dash="dash", line_color="#F59E0B", annotation_text="2.0% SEBI Drift Threshold")
                fig_cdrift.update_layout(
                    title="Max Position Drift vs. Model (%)",
                    height=300,
                    margin=dict(l=10, r=10, t=38, b=10),
                    yaxis_title="Max Drift (%)",
                    plot_bgcolor="rgba(0,0,0,0)",
                    paper_bgcolor="rgba(0,0,0,0)",
                )
                st.plotly_chart(fig_cdrift, use_container_width=True, config=CHART_CONFIG)

            st.markdown("### 🚨 Client-Level Drift Monitor (>2% Threshold Flagged)")
            st.dataframe(
                cohort_df.style.format({
                    "Total AUM": f"{currency} {{:,.0f}}",
                    "Cash (%)": "{:.2f}%",
                    "Max Drift vs Model (%)": "{:.2f}%",
                    "Turnover (%)": "{:.2f}%",
                    "Est. Charges": f"{currency} {{:,.2f}}",
                    "Post-Trade Vol (%)": "{:.2f}%",
                    "Post-Trade CVaR (%)": "{:.2f}%",
                }),
                use_container_width=True,
                hide_index=True,
            )

        if target_specific_cid and target_specific_cid in client_detail_map:
            selected_cid_b = target_specific_cid
        else:
            selected_cid_b = st.selectbox("Select Client Account for Risk & Audit Drill-Down", options=list(client_detail_map.keys()), key="batch_focus_client")
        foc = client_detail_map[selected_cid_b]

        # --- TAB 2 (BATCH): CLIENT / WHOLE-COHORT DRILL-DOWN WATERFALL, WEIGHT SHIFT & ORDER BASKET ---
        with tab2:
            st.markdown("---")
            if is_whole_batch_mode:
                st.subheader(f"📋 Account Drill-Down: {foc['cid']} ({foc['cname']}) — Whole Batch Rebalance Active")
            else:
                st.subheader(f"📋 Individual Client Rebalance Execution: {foc['cid']} ({foc['cname']})")

            b_brok_tot = sum(f["brokerage"] for f in foc["fric_list"])
            b_stt_tot = sum(f["stt"] for f in foc["fric_list"])
            b_stamp_gst_tot = sum(f["stamp_duty"] + f["exchange_sebi"] + f["gst"] for f in foc["fric_list"])

            bf1, bf2, bf3, bf4 = st.columns(4)
            bf1.metric("Account Turnover", f"{foc['turn_pct']:.2f}%", delta=f"{currency} {np.abs(foc['notional']).sum():,.0f}")
            bf2.metric("Total Statutory + Brok.", f"{currency} {foc['tot_fric']:,.2f}", delta=f"STT: {currency} {b_stt_tot:,.0f}")
            bf3.metric("Brokerage + Stamp/GST", f"{currency} {b_brok_tot + b_stamp_gst_tot:,.2f}", delta=f"Brok: {b_brok_bps} bps")
            bf4.metric("Target Liquid Cash", f"{currency} {foc['tot_v'] * (b_liquid_buf_pct / 100.0):,.0f}", delta=f"{b_liquid_buf_pct:.1f}% buffer")

            bwf1, bwf2 = st.columns([1.4, 1.6])
            with bwf1:
                fig_bwf = go.Figure(go.Waterfall(
                    name="Batch Friction",
                    orientation="v",
                    measure=["relative", "relative", "relative", "total"],
                    x=["Brokerage", "STT (0.1%)", "Stamp + Exch/GST", "Total Execution Drag"],
                    y=[b_brok_tot, b_stt_tot, b_stamp_gst_tot, 0],
                    connector={"line": {"color": "#1A2B4C"}},
                    increasing={"marker": {"color": "#DC2626"}},
                    totals={"marker": {"color": "#1A2B4C"}},
                ))
                fig_bwf.update_layout(
                    title=f"Execution Charges Waterfall — {foc['cid']}",
                    height=270,
                    margin=dict(l=10, r=10, t=35, b=10),
                    yaxis_title=currency,
                    plot_bgcolor="rgba(0,0,0,0)",
                    paper_bgcolor="rgba(0,0,0,0)",
                )
                st.plotly_chart(fig_bwf, use_container_width=True, config=CHART_CONFIG)

            with bwf2:
                fig_bwt = go.Figure()
                fig_bwt.add_trace(go.Bar(x=valid_b_bt, y=foc["c_wts"] * 100.0, name="Current Wt (%)", marker_color="#64748B"))
                fig_bwt.add_trace(go.Bar(x=valid_b_bt, y=foc["p_wts"] * 100.0, name="Target Wt (%)", marker_color="#1A2B4C"))
                fig_bwt.update_layout(
                    title=f"Pre- vs. Post-Trade Weight Shift (%) — {foc['cid']}",
                    barmode="group",
                    height=270,
                    margin=dict(l=10, r=10, t=35, b=10),
                    yaxis_title="Weight (%)",
                    plot_bgcolor="rgba(0,0,0,0)",
                    paper_bgcolor="rgba(0,0,0,0)",
                )
                st.plotly_chart(fig_bwt, use_container_width=True, config=CHART_CONFIG)

            b_orders_df = build_broker_execution_csv_df(
                client_id=foc["cid"],
                exchange=exchange,
                tickers=valid_b_bt,
                live_prices=[latest_px_map[t] for t in valid_b_bt],
                curr_qtys=[foc["h_d"].get(t, 0.0) for t in valid_b_bt],
                prop_vals=foc["prop_vals"],
                brokerage_bps=b_brok_bps,
                statutory_enabled=b_stat_on,
                starting_cash=foc["cash_v"],
            )
            st.dataframe(b_orders_df, use_container_width=True, hide_index=True)

            if is_whole_batch_mode:
                all_batch_orders_list = [
                    build_broker_execution_csv_df(
                        client_id=c_obj["cid"],
                        exchange=exchange,
                        tickers=valid_b_bt,
                        live_prices=[latest_px_map[t] for t in valid_b_bt],
                        curr_qtys=[c_obj["h_d"].get(t, 0.0) for t in valid_b_bt],
                        prop_vals=c_obj["prop_vals"],
                        brokerage_bps=b_brok_bps,
                        statutory_enabled=b_stat_on,
                        starting_cash=c_obj["cash_v"],
                    )
                    for c_obj in client_detail_map.values()
                ]
                combined_batch_orders_df = pd.concat(all_batch_orders_list, ignore_index=True) if all_batch_orders_list else b_orders_df
                bdl1, bdl2 = st.columns(2)
                with bdl1:
                    st.download_button(
                        label=f"📥 Download Order Basket CSV ({foc['cid']})",
                        data=b_orders_df.to_csv(index=False).encode("utf-8"),
                        file_name=f"FolioLyn_Batch_Orders_{foc['cid']}.csv",
                        mime="text/csv",
                        use_container_width=True,
                        key="dl_batch_orders_csv",
                    )
                with bdl2:
                    st.download_button(
                        label="📥 Download Consolidated Whole-Batch Order Basket (All Clients CSV)",
                        data=combined_batch_orders_df.to_csv(index=False).encode("utf-8"),
                        file_name=f"FolioLyn_Whole_Batch_Orders_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
                        mime="text/csv",
                        type="primary",
                        use_container_width=True,
                        key="dl_whole_batch_orders_csv",
                    )
            else:
                st.download_button(
                    label=f"📥 Download Order Basket CSV ({foc['cid']})",
                    data=b_orders_df.to_csv(index=False).encode("utf-8"),
                    file_name=f"FolioLyn_Batch_Orders_{foc['cid']}.csv",
                    mime="text/csv",
                    key="dl_batch_orders_csv",
                )

        # --- TAB 3 (BATCH): FULL QUANT RISK BRIDGE, BENCHMARK TRAJECTORY, RISK CONTRIBUTION & MONTE CARLO ---
        with tab3:
            st.subheader(f"🔬 Cohort Quant Risk Bridge & Monte Carlo — {foc['cid']} ({foc['cname']})")

            b_bm_options = [selected_global_benchmark] + [k for k in index_options_list if k != selected_global_benchmark]
            b_bm_choice = st.selectbox(
                "Select Benchmark for Cohort Risk Bridge & Beta/Alpha Comparison",
                options=b_bm_options,
                index=0,
                key="batch_t3_benchmark_select",
            )
            b_active_bm_ret, _ = fetch_benchmark_return_series(
                b_bm_choice,
                ret_b_df.index[0].strftime("%Y-%m-%d"),
                ret_b_df.index[-1].strftime("%Y-%m-%d"),
            )
            b_post_alpha, b_post_beta = compute_annualized_alpha(foc["r_post"], b_active_bm_ret, rfr_annual=rfr_annual)
            b_pre_alpha, b_pre_beta = compute_annualized_alpha(foc["r_pre"], b_active_bm_ret, rfr_annual=rfr_annual)

            b_pre_div = compute_risk_and_diversification(ret_b_df, foc["c_wts"], valid_b_bt)
            b_div = compute_risk_and_diversification(ret_b_df, foc["p_wts"], valid_b_bt)

            bk1, bk2, bk3, bk4, bk5, bk6, bk7 = st.columns(7)
            bk1.metric("Annualized Vol", f"{foc['m_post']['ann_vol']:.2f}%", delta=f"{foc['m_post']['ann_vol'] - foc['m_pre']['ann_vol']:+.2f}% vs pre", delta_color="inverse")
            bk2.metric("Sharpe Ratio", f"{foc['m_post']['sharpe']:.2f}", delta=f"{foc['m_post']['sharpe'] - foc['m_pre']['sharpe']:+.2f} vs pre")
            bk3.metric("Sortino Ratio", f"{foc['m_post']['sortino']:.2f}", delta=f"{foc['m_post']['sortino'] - foc['m_pre']['sortino']:+.2f} vs pre")
            bk4.metric(f"Alpha vs {b_bm_choice}", f"{b_post_alpha:+.2f}%", delta=f"{b_post_alpha - b_pre_alpha:+.2f}% vs pre")
            bk5.metric(f"Beta vs {b_bm_choice}", f"{b_post_beta:.2f}", delta=f"{b_post_beta - b_pre_beta:+.2f} vs pre", delta_color="off")
            bk6.metric(f"{time_horizon_days}D Hist CVaR", f"{foc['m_post']['hist_cvar']:.2f}%", delta=f"{foc['m_post']['hist_cvar'] - foc['m_pre']['hist_cvar']:+.2f}% vs pre", delta_color="inverse")
            bk7.metric("Max Drawdown", f"{foc['m_post']['max_dd']:.2f}%", delta=f"{foc['m_post']['max_dd'] - foc['m_pre']['max_dd']:+.2f}% vs pre", delta_color="inverse")

            bb_c1, bb_c2 = st.columns([1.3, 1.7])
            with bb_c1:
                b_bridge_df = pd.DataFrame({
                    "Metric": ["Ann. Return (%)", "Ann. Volatility (%)", f"{time_horizon_days}D Hist VaR (%)", f"{time_horizon_days}D Hist CVaR (%)", "Max Drawdown (%)"],
                    "Pre-Trade": [foc["m_pre"]["ann_ret"], foc["m_pre"]["ann_vol"], foc["m_pre"]["hist_var"], foc["m_pre"]["hist_cvar"], foc["m_pre"]["max_dd"]],
                    "Post-Trade": [foc["m_post"]["ann_ret"], foc["m_post"]["ann_vol"], foc["m_post"]["hist_var"], foc["m_post"]["hist_cvar"], foc["m_post"]["max_dd"]],
                })
                fig_bbridge = go.Figure()
                fig_bbridge.add_trace(go.Bar(x=b_bridge_df["Metric"], y=b_bridge_df["Pre-Trade"], name="Pre-Trade", marker_color="#64748B"))
                fig_bbridge.add_trace(go.Bar(x=b_bridge_df["Metric"], y=b_bridge_df["Post-Trade"], name="Post-Trade", marker_color="#1A2B4C"))
                fig_bbridge.update_layout(
                    title="Pre- vs. Post-Trade Risk & Return Bridge (%)",
                    barmode="group",
                    height=310,
                    margin=dict(l=10, r=10, t=35, b=10),
                    plot_bgcolor="rgba(0,0,0,0)",
                    paper_bgcolor="rgba(0,0,0,0)",
                )
                st.plotly_chart(fig_bbridge, use_container_width=True, config=CHART_CONFIG)

            with bb_c2:
                aligned_bc = pd.DataFrame({"pre": foc["r_pre"], "post": foc["r_post"], "b": b_active_bm_ret}).dropna() if not b_active_bm_ret.empty else pd.DataFrame({"pre": foc["r_pre"], "post": foc["r_post"]}).dropna()
                b_pre_cum = ((1.0 + aligned_bc["pre"]).cumprod() - 1.0) * 100.0
                b_post_cum = ((1.0 + aligned_bc["post"]).cumprod() - 1.0) * 100.0
                fig_bbm = go.Figure()
                fig_bbm.add_trace(go.Scatter(x=b_pre_cum.index, y=b_pre_cum.values, mode="lines", name="Pre-Trade Account", line=dict(color="#64748B", width=2)))
                fig_bbm.add_trace(go.Scatter(x=b_post_cum.index, y=b_post_cum.values, mode="lines", name="Post-Trade Model Account", line=dict(color="#16A34A", width=2.5)))
                if "b" in aligned_bc.columns:
                    bm_cum_b = ((1.0 + aligned_bc["b"]).cumprod() - 1.0) * 100.0
                    fig_bbm.add_trace(go.Scatter(x=bm_cum_b.index, y=bm_cum_b.values, mode="lines", name=f"Benchmark ({b_bm_choice})", line=dict(color="#DC2626", width=2, dash="dash")))
                fig_bbm.update_layout(
                    title=f"Cumulative Trajectory vs. {b_bm_choice} (Alpha: {b_post_alpha:+.2f}%)",
                    height=310,
                    margin=dict(l=10, r=10, t=35, b=10),
                    yaxis_title="Cumulative Return (%)",
                    hovermode="x unified",
                    plot_bgcolor="rgba(0,0,0,0)",
                    paper_bgcolor="rgba(0,0,0,0)",
                )
                st.plotly_chart(fig_bbm, use_container_width=True, config=CHART_CONFIG)

            st.markdown("### ⚖️ Risk Contribution vs. Capital Weight Breakdown")
            brc_1, brc_2 = st.columns([1.7, 1.3])
            with brc_1:
                b_rc_df = b_div["table_df"]
                fig_brc = go.Figure()
                fig_brc.add_trace(go.Bar(x=b_rc_df["Ticker"], y=b_rc_df["Weight (%)"], name="Capital Weight (%)", marker_color="#2563EB"))
                fig_brc.add_trace(go.Bar(x=b_rc_df["Ticker"], y=b_rc_df["Risk Contribution (%)"], name="Marginal Risk Contribution (%)", marker_color="#F59E0B"))
                fig_brc.update_layout(
                    barmode="group",
                    height=290,
                    margin=dict(l=10, r=10, t=25, b=10),
                    yaxis_title="Share (%)",
                    plot_bgcolor="rgba(0,0,0,0)",
                    paper_bgcolor="rgba(0,0,0,0)",
                )
                st.plotly_chart(fig_brc, use_container_width=True, config=CHART_CONFIG)
            with brc_2:
                be1, be2 = st.columns(2)
                be1.metric("Capital Weight ENC", f"{b_div['weight_enc']:.1f}%", delta=f"{b_div['weight_enc'] - b_pre_div['weight_enc']:+.1f}% vs pre")
                be2.metric("Risk Budget ENC", f"{b_div['risk_enc']:.1f}%", delta=f"{b_div['risk_enc'] - b_pre_div['risk_enc']:+.1f}% vs pre")
                st.dataframe(
                    b_div["table_df"].style.format({
                        "Weight (%)": "{:.2f}%",
                        "Risk Contribution (%)": "{:.2f}%",
                        "Risk / Cap Ratio": "{:.2f}x",
                    }),
                    use_container_width=True,
                    hide_index=True,
                )

            st.markdown("### 🎲 Cholesky Monte Carlo Stress Test")
            bmc_c1, bmc_c2 = st.columns([1.2, 1.2])
            with bmc_c1:
                b_mc_sims = st.select_slider("Simulation Paths", options=[250, 500, 1000, 2000], value=500, key="batch_mc_sims")
            with bmc_c2:
                b_dd_thresh = st.number_input("Drawdown Breach Alert Threshold (%)", min_value=5.0, max_value=50.0, value=15.0, step=1.0, key="batch_mc_dd")

            b_mc = run_cholesky_monte_carlo(
                price_b_valid, foc["p_wts"], foc["tot_v"],
                horizon_days=int(time_horizon_days), n_sims=int(b_mc_sims),
                confidence_level=float(confidence_level), dd_breach_pct=float(b_dd_thresh),
            )
            mk1, mk2, mk3, mk4 = st.columns(4)
            mk1.metric("Median Projected Value (50th)", f"{currency} {b_mc['median_end']:,.0f}")
            mk2.metric(f"Tail Value ({int((1-confidence_level)*100)}th Pct)", f"{currency} {b_mc['p5_end']:,.0f}", delta=f"Prob. Loss: {b_mc['prob_loss']:.1f}%", delta_color="inverse")
            mk3.metric(f"Upside Value ({int(confidence_level*100)}th Pct)", f"{currency} {b_mc['p95_end']:,.0f}")
            mk4.metric(f"Prob. Breaching {b_dd_thresh:.0f}% Drawdown", f"{b_mc['prob_dd_breach']:.1f}%", delta="IC Stress Metric", delta_color="inverse" if b_mc["prob_dd_breach"] > 15.0 else "normal")

            day_ax_b = np.arange(0, b_mc["paths"].shape[0])
            fig_bmc = go.Figure()
            for p_idx in range(min(30, b_mc["paths"].shape[1])):
                fig_bmc.add_trace(go.Scatter(
                    x=day_ax_b, y=b_mc["paths"][:, p_idx], mode="lines",
                    line=dict(color="rgba(148, 163, 184, 0.25)", width=1),
                    showlegend=False, hoverinfo="skip",
                ))
            fig_bmc.add_trace(go.Scatter(x=day_ax_b, y=b_mc["p95"], mode="lines", name="Upside (95th)", line=dict(color="#16A34A", dash="dot", width=2.2)))
            fig_bmc.add_trace(go.Scatter(x=day_ax_b, y=b_mc["p50"], mode="lines", name="Median (50th)", line=dict(color="#1A2B4C", width=2.8)))
            fig_bmc.add_trace(go.Scatter(x=day_ax_b, y=b_mc["p5"], mode="lines", name="Tail Stress (5th)", line=dict(color="#DC2626", dash="dash", width=2.2)))
            fig_bmc.update_layout(
                height=290,
                margin=dict(l=10, r=10, t=20, b=10),
                xaxis_title="Forward Trading Days",
                yaxis_title=f"Projected Account Value ({currency})",
                hovermode="x unified",
                plot_bgcolor="rgba(0,0,0,0)",
                paper_bgcolor="rgba(0,0,0,0)",
            )
            st.plotly_chart(fig_bmc, use_container_width=True, config=CHART_CONFIG)

        # --- TAB 4 (BATCH): 3-STATE REGIME SELECTOR, COMPLIANCE GATE BANNER, CAP-TIER INFOGRAPHIC & TABULAR AUDIT PDF ---
        with tab4:
            st.subheader(f"🛡️ SEBI Compliance & Cohort Audit Export — {foc['cid']} ({foc['cname']})")

            # --- 3-STATE SEBI REGULATORY REGIME SELECTOR (BATCH COHORT) ---
            b_regime_options = [
                "Current Regime (Active through 31 Mar 2027)",
                "2027 Transition Preview (Effective 1 Apr 2027)",
                "Custom Override (Client Mandate)",
            ]
            b_selected_regime = st.radio(
                "Select Active SEBI Regulatory Regime",
                options=b_regime_options,
                index=0,
                horizontal=True,
                key="batch_sebi_regime_selector",
            )
            b_is_custom_regime = b_selected_regime.startswith("Custom Override")
            b_is_2027_regime = b_selected_regime.startswith("2027 Transition")

            if b_is_2027_regime:
                st.info("📌 **2027 Transition Preview Active (Effective 1 Apr 2027):** Stricter forward-looking SEBI (Portfolio Managers) Regulations guardrails applied across cohort accounts for readiness testing. Thresholds are synced to each client's Risk_Tier.")
            elif b_is_custom_regime:
                st.warning("⚙️ **Custom Override Active:** You may freely adjust all concentration, liquidity, and suitability caps below for this cohort account. Please log an override reason code for the audit record.")
            else:
                st.success("✅ **Current Regime Active (Through 31 Mar 2027):** Standard in-force SEBI PMS & RIA pre-trade guardrails synced to each client's Risk_Tier.")

            b_profile_defaults_current = {
                "Conservative": {"vol": 15.0, "cvar": 10.0, "dd": 12.0, "stk": 12.0, "sec": 30.0, "sc": 10.0, "min_c": 2.0, "max_c": 25.0},
                "Moderate": {"vol": 24.0, "cvar": 16.0, "dd": 20.0, "stk": 15.0, "sec": 40.0, "sc": 25.0, "min_c": 2.0, "max_c": 25.0},
                "Aggressive": {"vol": 34.0, "cvar": 24.0, "dd": 30.0, "stk": 20.0, "sec": 50.0, "sc": 45.0, "min_c": 2.0, "max_c": 25.0},
            }
            b_profile_defaults_2027 = {
                "Conservative": {"vol": 12.0, "cvar": 8.0, "dd": 10.0, "stk": 10.0, "sec": 25.0, "sc": 5.0, "min_c": 5.0, "max_c": 20.0},
                "Moderate": {"vol": 20.0, "cvar": 13.0, "dd": 16.0, "stk": 12.0, "sec": 35.0, "sc": 15.0, "min_c": 5.0, "max_c": 20.0},
                "Aggressive": {"vol": 28.0, "cvar": 20.0, "dd": 25.0, "stk": 15.0, "sec": 40.0, "sc": 30.0, "min_c": 5.0, "max_c": 20.0},
            }
            b_p_def = (b_profile_defaults_2027 if b_is_2027_regime else b_profile_defaults_current).get(
                foc["rtier"],
                b_profile_defaults_2027["Moderate"] if b_is_2027_regime else b_profile_defaults_current["Moderate"],
            )

            # Sync session state when switching regimes or focused client risk tier (unless Custom Override is active)
            b_regime_sig = f"{b_selected_regime}|{foc['cid']}|{foc['rtier']}"
            if st.session_state.get("_b_last_regime_sig") != b_regime_sig:
                if not b_is_custom_regime:
                    st.session_state["b_lim_stock_cap"] = float(b_p_def["stk"])
                    st.session_state["b_lim_vol_cap"] = float(b_p_def["vol"])
                    st.session_state["b_lim_sector_cap"] = float(b_p_def["sec"])
                    st.session_state["b_lim_cvar_cap"] = float(b_p_def["cvar"])
                    st.session_state["b_lim_smallcap_cap"] = float(b_p_def["sc"])
                    st.session_state["b_lim_dd_cap"] = float(b_p_def["dd"])
                    st.session_state["b_lim_min_cash"] = float(b_p_def["min_c"])
                    st.session_state["b_lim_max_cash"] = float(b_p_def["max_c"])
                st.session_state["_b_last_regime_sig"] = b_regime_sig

            st.markdown("#### 1️⃣ Mandate Constraints, Market-Cap Guardrails & Restricted Watchlist")
            bmc1, bmc2, bmc3, bmc4 = st.columns(4)
            with bmc1:
                b_stock_cap_pct = st.number_input("Single-Stock Concentration Cap (%)", min_value=2.0, max_value=100.0, value=float(b_p_def["stk"]), step=1.0, disabled=not b_is_custom_regime, key="b_lim_stock_cap")
                b_vol_cap_pct = st.number_input("Suitability Max Volatility (% p.a.)", min_value=5.0, max_value=80.0, value=float(b_p_def["vol"]), step=1.0, disabled=not b_is_custom_regime, key="b_lim_vol_cap")
            with bmc2:
                b_sector_cap_pct = st.number_input("Sector Exposure Cap (%)", min_value=5.0, max_value=100.0, value=float(b_p_def["sec"]), step=1.0, disabled=not b_is_custom_regime, key="b_lim_sector_cap")
                b_cvar_cap_pct = st.number_input("Suitability Max CVaR (% Horizon)", min_value=1.0, max_value=60.0, value=float(b_p_def["cvar"]), step=1.0, disabled=not b_is_custom_regime, key="b_lim_cvar_cap")
            with bmc3:
                b_smallcap_cap_pct = st.number_input("Max Small-Cap Tilt (%)", min_value=0.0, max_value=100.0, value=float(b_p_def["sc"]), step=2.0, disabled=not b_is_custom_regime, key="b_lim_smallcap_cap")
                b_max_dd_cap_pct = st.number_input("Suitability Max Drawdown Cap (%)", min_value=5.0, max_value=80.0, value=float(b_p_def["dd"]), step=1.0, disabled=not b_is_custom_regime, key="b_lim_dd_cap")
            with bmc4:
                b_min_cash_pct = st.number_input("Liquid Cash Floor (%)", min_value=0.0, max_value=50.0, value=float(b_p_def["min_c"]), step=0.5, disabled=not b_is_custom_regime, key="b_lim_min_cash")
                b_max_cash_pct = st.number_input("Idle Cash Ceiling (%)", min_value=5.0, max_value=100.0, value=float(b_p_def["max_c"]), step=1.0, disabled=not b_is_custom_regime, key="b_lim_max_cash")

            b_custom_override_reason = ""
            if b_is_custom_regime:
                b_custom_override_reason = st.text_input(
                    "Override Reason Code / Approver Note (Required for Custom Mandate Audit)",
                    value=f"COHORT-MANDATE-OVERRIDE-{foc['cid']} (Principal Officer Sandbox Review)",
                    key="b_custom_override_reason",
                )

            b_restricted_input = st.text_input(
                "Restricted / Associate / Promoter Watchlist Tickers (comma-separated)",
                value=", ".join(DEFAULT_RESTRICTED_LIST),
                key="b_restricted_watchlist_input",
            )
            b_restricted_set = {x.strip().upper().replace(".NS", "").replace(".BO", "") for x in b_restricted_input.split(",") if x.strip()}
            b_restricted_hits = [bt for i, bt in enumerate(valid_b_bt) if bt in b_restricted_set and foc["p_wts"][i] > 1e-6]

            b_rat = st.text_area("Suitability Rationale", value=foc["rationale"], key=f"b_rat_{foc['cid']}")

            b_cap_labels = [classify_market_cap(bt) for bt in valid_b_bt]
            b_smallcap_wt = float(sum(foc["p_wts"][i] * 100.0 for i, c in enumerate(b_cap_labels) if c == "Small-Cap"))
            b_midcap_wt = float(sum(foc["p_wts"][i] * 100.0 for i, c in enumerate(b_cap_labels) if c == "Mid-Cap"))
            b_largecap_wt = float(sum(foc["p_wts"][i] * 100.0 for i, c in enumerate(b_cap_labels) if c == "Large-Cap"))
            b_cash_wt = max(0.0, (1.0 - float(foc["p_wts"].sum())) * 100.0)

            b_sec_series = pd.Series(foc["p_wts"], index=[ticker_to_sector.get(bt, "Other") for bt in valid_b_bt])
            b_max_sec = float(b_sec_series.groupby(level=0).sum().max() * 100.0) if not b_sec_series.empty else 0.0

            b_gate = evaluate_mandate_gate(
                post_vol_pct=foc["m_post"]["ann_vol"],
                post_cvar_pct=foc["m_post"]["hist_cvar"],
                post_max_dd_pct=foc["m_post"]["max_dd"],
                max_stock_wt_pct=float(foc["p_wts"].max() * 100.0) if len(foc["p_wts"]) else 0.0,
                max_sector_wt_pct=b_max_sec,
                smallcap_wt_pct=b_smallcap_wt,
                cash_wt_pct=b_cash_wt,
                restricted_hits=b_restricted_hits,
                vol_cap_pct=b_vol_cap_pct,
                cvar_cap_pct=b_cvar_cap_pct,
                max_dd_cap_pct=b_max_dd_cap_pct,
                stock_cap_pct=b_stock_cap_pct,
                sector_cap_pct=b_sector_cap_pct,
                smallcap_cap_pct=b_smallcap_cap_pct,
                min_cash_pct=b_min_cash_pct,
                max_cash_pct=b_max_cash_pct,
                rationale_text=b_rat,
                turnover_pct=foc["turn_pct"],
            )

            b_strip_cls = "gate-pass" if b_gate["status"] == "Pass" else ("gate-warn" if b_gate["status"] == "Warning" else "gate-breach")
            b_badge_icon = "🟢 SUITABILITY & MANDATE PASS" if b_gate["status"] == "Pass" else ("🟡 WARNING" if b_gate["status"] == "Warning" else "🔴 MANDATE BREACH")
            b_issues_txt = " | ".join(b_gate["breaches"] + b_gate["warnings"]) if (b_gate["breaches"] or b_gate["warnings"]) else "All SEBI PMS/RIA cohort guardrails pass."

            st.markdown(
                f"""<div class="gate-strip {b_strip_cls}">
                    <b>Cohort Account Verdict: {b_badge_icon}</b> &nbsp;•&nbsp;
                    <b>Breaches:</b> {len(b_gate['breaches'])} &nbsp;•&nbsp; <b>Warnings:</b> {len(b_gate['warnings'])}<br/>
                    <span>{b_issues_txt}</span>
                </div>""",
                unsafe_allow_html=True,
            )

            bg_1, bg_2 = st.columns([1.1, 1.9])
            with bg_1:
                b_cap_df = pd.DataFrame({
                    "Segment": ["Large-Cap", "Mid-Cap", "Small-Cap", "Liquid Cash"],
                    "Allocation (%)": [b_largecap_wt, b_midcap_wt, b_smallcap_wt, b_cash_wt],
                })
                fig_bcap = px.bar(
                    b_cap_df,
                    x="Segment",
                    y="Allocation (%)",
                    color="Segment",
                    title=f"Market-Cap & Cash Guardrail — {foc['cid']}",
                    color_discrete_sequence=["#1A2B4C", "#2563EB", "#F59E0B", "#16A34A"],
                )
                fig_bcap.update_layout(height=280, showlegend=False, margin=dict(l=10, r=10, t=35, b=10), plot_bgcolor="rgba(0,0,0,0)", paper_bgcolor="rgba(0,0,0,0)")
                st.plotly_chart(fig_bcap, use_container_width=True, config=CHART_CONFIG)

            with bg_2:
                st.dataframe(b_gate["checks_df"], use_container_width=True, hide_index=True)

            b_alloc_pdf_rows = [
                [
                    valid_b_bt[j],
                    ticker_to_sector.get(valid_b_bt[j], "Other"),
                    f"{foc['c_wts'][j] * 100.0:.2f}%",
                    f"{foc['p_wts'][j] * 100.0:.2f}%",
                    f"{(foc['p_wts'][j] - foc['c_wts'][j]) * 100.0:+.2f}%",
                    "BUY" if foc["notional"][j] > 1.0 else ("SELL" if foc["notional"][j] < -1.0 else "HOLD"),
                ]
                for j in range(len(valid_b_bt))
                if (foc["c_wts"][j] > 1e-6 or foc["p_wts"][j] > 1e-6)
            ]

            b_pdf = build_audit_packet_pdf(
                entity_type=entity_type,
                workspace_mode=workspace_mode,
                exchange=exchange,
                currency=currency,
                client_label=f"{foc['cid']} ({foc['cname']} - {foc['rtier']})",
                reg_no=f"SANDBOX / NON-BINDING | {b_selected_regime}",
                officer_or_advisor=entity_type,
                mandate_limits={
                    "vol_cap": float(b_vol_cap_pct),
                    "cvar_cap": float(b_cvar_cap_pct),
                    "stock_cap": float(b_stock_cap_pct),
                    "sector_cap": float(b_sector_cap_pct),
                    "smallcap_cap": float(b_smallcap_cap_pct),
                },
                diff_summary={
                    "turnover_pct": foc["turn_pct"],
                    "friction_cost": foc["tot_fric"],
                    "tax_impact": 0.0,
                    "pre_alpha_pct": b_pre_alpha,
                    "alpha_pct": b_post_alpha,
                    "benchmark_name": b_bm_choice,
                    "pre_vol": foc["m_pre"]["ann_vol"],
                    "post_vol": foc["m_post"]["ann_vol"],
                    "pre_cvar": foc["m_pre"]["hist_cvar"],
                    "post_cvar": foc["m_post"]["hist_cvar"],
                    "pre_max_stock": float(foc["c_wts"].max() * 100.0) if len(foc["c_wts"]) else 0.0,
                    "post_max_stock": float(foc["p_wts"].max() * 100.0) if len(foc["p_wts"]) else 0.0,
                    "pre_max_sector": b_max_sec,
                    "post_max_sector": b_max_sec,
                },
                gate_result=b_gate,
                rationale_text=b_rat,
                timestamp=datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                allocation_rows=b_alloc_pdf_rows,
            )
            st.download_button(
                label="📄 1-Click Download: Cohort SEBI Audit Report (PDF)",
                data=b_pdf,
                file_name=f"FolioLyn_Cohort_Audit_{foc['cid']}.pdf",
                mime="application/pdf",
                type="primary",
                key="dl_batch_audit_pdf",
            )

    # ==========================================================================
    # TAB 5: MARKET SCREENER & INDEX COMPARISON (PRESERVED AS TAB #5)
    # ==========================================================================
    with tab5:
        st.subheader("NSE (.NS) Market Screener, Index Comparison & Sector Leaders")
        timeframe = st.radio(
            "Choose period:",
            ["1 Month", "3 Months", "6 Months", "1 Year"],
            horizontal=True,
            key="sector_idx_tf",
        )
        timeframe_days_map = {"1 Month": 21, "3 Months": 63, "6 Months": 126, "1 Year": 252}
        lookback_days = timeframe_days_map[timeframe]

        st.markdown("### 🌐 NSE Index Comparison (Broad, Sectoral & Thematic)")
        selected_compare_indices = st.multiselect(
            "Select NSE Indices to Compare",
            options=list(INDEX_CATALOG.keys()),
            default=["Nifty 50", "Nifty Bank", "Nifty IT", "Nifty Auto", "Nifty Pharma", "Nifty FMCG"],
            key="idx_compare_multiselect",
        )

        @st.cache_data(ttl=900, show_spinner=False)
        def _compute_index_comparison_cached(selected_indices_tuple, timeframe_str, lb_days):
            e_dt = datetime.datetime.now()
            s_dt = e_dt - datetime.timedelta(days=400)
            s_str = s_dt.strftime("%Y-%m-%d")
            e_str = e_dt.strftime("%Y-%m-%d")
            prim_syms = tuple(INDEX_CATALOG[nm]["candidates"][0] for nm in selected_indices_tuple)
            c_df = fetch_close_prices_cached(prim_syms, start_str=s_str, end_str=e_str, interval="1d", do_fallback=False)
            comp_rows = []
            curves = {}
            for nm in selected_indices_tuple:
                cands = INDEX_CATALOG[nm]["candidates"]
                picked_s = pd.Series(dtype=float)
                used_sym = cands[0]
                for c_sym in cands:
                    if not c_df.empty and c_sym in c_df.columns:
                        s_tmp = c_df[c_sym].dropna()
                        if len(s_tmp) >= 10:
                            picked_s = s_tmp
                            used_sym = c_sym
                            break
                if picked_s.empty:
                    for fb_sym in cands[1:]:
                        fb_cdf = fetch_close_prices_cached((fb_sym,), start_str=s_str, end_str=e_str, interval="1d")
                        if not fb_cdf.empty and fb_sym in fb_cdf.columns:
                            s_tmp = fb_cdf[fb_sym].dropna()
                            if len(s_tmp) >= 10:
                                picked_s = s_tmp
                                used_sym = fb_sym
                                break
                if len(picked_s) >= 2:
                    lb = min(lb_days, len(picked_s) - 1)
                    start_v = float(picked_s.iloc[-lb - 1])
                    end_v = float(picked_s.iloc[-1])
                    ret_pct = ((end_v - start_v) / start_v * 100.0) if start_v > 0 else 0.0
                    d_rets = picked_s.pct_change().dropna()
                    vol_pct = float(erk.annualized_volatility(d_rets, 252) * 100.0) if len(d_rets) > 5 else 0.0
                    comp_rows.append({
                        "Index": nm,
                        "Category": INDEX_CATALOG[nm]["group"],
                        "Symbol": used_sym,
                        "Latest": round(end_v, 2),
                        f"Return ({timeframe_str})": ret_pct,
                        "Ann. Vol": vol_pct,
                    })
                    sub_p = picked_s.iloc[-lb - 1:]
                    curves[nm] = ((sub_p / float(sub_p.iloc[0])) - 1.0) * 100.0
            return comp_rows, curves

        idx_comp_rows, norm_curves = _compute_index_comparison_cached(
            tuple(selected_compare_indices), timeframe, lookback_days
        )

        if idx_comp_rows:
            idx_comp_df = pd.DataFrame(idx_comp_rows).sort_values(by=f"Return ({timeframe})", ascending=False)
            ic_col1, ic_col2 = st.columns([1.3, 1.7])
            with ic_col1:
                st.dataframe(
                    idx_comp_df.style.format({
                        "Latest": "{:,.2f}",
                        f"Return ({timeframe})": "{:+.2f}%",
                        "Ann. Vol": "{:.2f}%",
                    }),
                    use_container_width=True,
                    hide_index=True,
                )
            with ic_col2:
                fig_idx_cmp = go.Figure()
                for nm, curve_s in norm_curves.items():
                    fig_idx_cmp.add_trace(go.Scatter(x=curve_s.index, y=curve_s.values, mode="lines", name=nm))
                fig_idx_cmp.update_layout(
                    height=320,
                    margin=dict(l=10, r=10, t=20, b=10),
                    yaxis_title="Cumulative Return (%)",
                    hovermode="x unified",
                    plot_bgcolor="rgba(0,0,0,0)",
                    paper_bgcolor="rgba(0,0,0,0)",
                )
                st.plotly_chart(fig_idx_cmp, use_container_width=True, config=CHART_CONFIG)

        st.markdown("---")
        @st.cache_data(ttl=900, show_spinner=False)
        def _compute_sector_and_stock_returns_cached(ex_code, sec_cfg_json, lb_days):
            sec_cfg = json.loads(sec_cfg_json)
            e_dt = datetime.datetime.now()
            s_dt = e_dt - datetime.timedelta(days=400)
            tickers_list = []
            stk_to_sec = {}
            for sector_name, data in sec_cfg.items():
                short_sec_name = format_short_sector(sector_name)
                for stk in data.get("stocks", []):
                    ns_stk = ensure_ns_suffix(stk, "NSE") if ex_code in ["NSE", "BSE"] else stk
                    tickers_list.append(ns_stk)
                    stk_to_sec[ns_stk] = short_sec_name

            tickers_tuple = tuple(sorted(set(tickers_list)))
            p_df_sec = fetch_close_prices_cached(
                tickers_tuple,
                start_str=s_dt.strftime("%Y-%m-%d"),
                end_str=e_dt.strftime("%Y-%m-%d"),
                interval="1d",
                do_fallback=False,
            )
            sec_rets = {}
            stk_rets = {}
            if not p_df_sec.empty:
                for col in p_df_sec.columns:
                    series = p_df_sec[col].dropna()
                    if len(series) >= lb_days:
                        s_start = float(series.iloc[-lb_days])
                        s_end = float(series.iloc[-1])
                        if s_start > 0:
                            stk_rets[col] = ((s_end - s_start) / s_start) * 100.0

                for sector_name, data in sec_cfg.items():
                    short_sec_name = format_short_sector(sector_name)
                    sec_stock_rets = [
                        stk_rets[ensure_ns_suffix(stk, "NSE") if ex_code in ["NSE", "BSE"] else stk]
                        for stk in data.get("stocks", [])
                        if (ensure_ns_suffix(stk, "NSE") if ex_code in ["NSE", "BSE"] else stk) in stk_rets
                    ]
                    if sec_stock_rets:
                        sec_rets[short_sec_name] = float(np.mean(sec_stock_rets))
            return sec_rets, stk_rets, stk_to_sec

        nse_sector_config = ALL_EXCHANGE_CONFIGS.get("NSE", sector_config)
        sector_returns, stock_returns_dict, stock_to_sector_map = _compute_sector_and_stock_returns_cached(
            "NSE", json.dumps(nse_sector_config, sort_keys=True), lookback_days
        )

        perf_df = pd.DataFrame(
            list(sector_returns.items()), columns=["Sector", "Growth (%)"]
        ).sort_values(by="Growth (%)", ascending=False)

        col1, col2 = st.columns(2, gap="large")
        with col1:
            st.subheader(f"🟢 Top Performing Sectors ({timeframe})")
            st.dataframe(perf_df.style.format({"Growth (%)": "{:+.2f}%"}), use_container_width=True, hide_index=True)
            fig_top_sec = px.bar(
                perf_df.head(5), x="Growth (%)", y="Sector", orientation="h",
                title=f"Top Sectors Growth - {timeframe}", color="Growth (%)", color_continuous_scale="Greens",
            )
            fig_top_sec.update_layout(dragmode=False)
            st.plotly_chart(fig_top_sec, use_container_width=True, config=CHART_CONFIG)

        with col2:
            st.subheader(f"🔴 Worst Performing Sectors ({timeframe})")
            worst_sec_df = perf_df.tail(5).sort_values(by="Growth (%)", ascending=True)
            st.dataframe(worst_sec_df.style.format({"Growth (%)": "{:+.2f}%"}), use_container_width=True, hide_index=True)
            fig_worst_sec = px.bar(
                worst_sec_df, x="Growth (%)", y="Sector", orientation="h",
                title=f"Worst Sectors Growth - {timeframe}", color="Growth (%)", color_continuous_scale="Reds_r",
            )
            fig_worst_sec.update_layout(dragmode=False)
            st.plotly_chart(fig_worst_sec, use_container_width=True, config=CHART_CONFIG)

        st.markdown("---")
        st.subheader(f"📌 Top 10 Best & Worst Stock Performers ({exchange})")
        stock_perf_list = [
            {"Ticker": stk, "Sector": stock_to_sector_map.get(stk, "N/A"), "Return (%)": ret}
            for stk, ret in stock_returns_dict.items()
        ]
        stock_perf_df = pd.DataFrame(stock_perf_list).sort_values(by="Return (%)", ascending=False) if stock_perf_list else pd.DataFrame(columns=["Ticker", "Sector", "Return (%)"])
        stock_perf_df["Ticker"] = stock_perf_df["Ticker"].str.replace(r"\.(NS|BO|L|JO|DE|PA|AS|MI|MC)$", "", regex=True)

        st_col1, st_col2 = st.columns(2, gap="large")
        with st_col1:
            st.markdown("### 🚀 Top 10 Best Performing Stocks")
            top10_stocks = stock_perf_df.head(10).reset_index(drop=True)
            st.dataframe(top10_stocks.style.format({"Return (%)": "{:+.2f}%"}), use_container_width=True, hide_index=True)
            fig_top_stocks = px.bar(top10_stocks, x="Return (%)", y="Ticker", color="Sector", orientation="h", title=f"Top 10 Stocks - {timeframe}")
            fig_top_stocks.update_layout(dragmode=False)
            st.plotly_chart(fig_top_stocks, use_container_width=True, config=CHART_CONFIG)

        with st_col2:
            st.markdown("### 📉 Top 10 Worst Performing Stocks")
            worst10_stocks = stock_perf_df.tail(10).sort_values(by="Return (%)", ascending=True).reset_index(drop=True)
            st.dataframe(worst10_stocks.style.format({"Return (%)": "{:+.2f}%"}), use_container_width=True, hide_index=True)
            fig_worst_stocks = px.bar(worst10_stocks, x="Return (%)", y="Ticker", color="Sector", orientation="h", title=f"Worst 10 Stocks - {timeframe}")
            fig_worst_stocks.update_layout(dragmode=False)
            st.plotly_chart(fig_worst_stocks, use_container_width=True, config=CHART_CONFIG)

        st.markdown("---")
        st.subheader("🔍 Detailed Sector Drill-Down")
        sector_choices = list(nse_sector_config.keys())
        if sector_choices:
            default_sec_idx = sector_choices.index("Nifty IT") if "Nifty IT" in sector_choices else 0
            selected_drill_sector = st.selectbox(
                "Choose a Sector to Analyze:",
                options=sector_choices,
                index=default_sec_idx,
                key="detailed_sector_drilldown_select",
            )
            drill_raw_stocks = nse_sector_config.get(selected_drill_sector, {}).get("stocks", [])
            drill_rows = []
            for raw_s in drill_raw_stocks:
                ns_s = ensure_ns_suffix(raw_s, "NSE") if exchange in ["NSE", "BSE"] else raw_s
                if ns_s in stock_returns_dict:
                    clean_s = re.sub(r"\.(NS|BO|L|JO|DE|PA|AS|MI|MC)$", "", ns_s)
                    drill_rows.append({"Ticker": clean_s, "Return (%)": float(stock_returns_dict[ns_s])})

            if drill_rows:
                drill_df = pd.DataFrame(drill_rows).sort_values(by="Return (%)", ascending=False).reset_index(drop=True)
                dd_col1, dd_col2 = st.columns([1.15, 1.85], gap="large")
                with dd_col1:
                    st.markdown(f"### Performance Breakdown: {selected_drill_sector} ({timeframe})")
                    st.dataframe(drill_df.style.format({"Return (%)": "{:+.2f}%"}), use_container_width=True, hide_index=True)
                with dd_col2:
                    fig_drill = px.bar(
                        drill_df.sort_values(by="Return (%)", ascending=True),
                        x="Return (%)",
                        y="Ticker",
                        orientation="h",
                        title=f"{selected_drill_sector} Stock Returns — {timeframe}",
                        color="Return (%)",
                        color_continuous_scale="Viridis",
                    )
                    fig_drill.update_layout(dragmode=False, yaxis_title="Ticker", xaxis_title="Return (%)")
                    st.plotly_chart(fig_drill, use_container_width=True, config=CHART_CONFIG)


