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
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
    Image as RLImage,
)
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle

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
    st.session_state["exchange"] = None
if "use_demo" not in st.session_state:
    st.session_state["use_demo"] = False
if "pdf_data" not in st.session_state:
    st.session_state["pdf_data"] = None
if "batch_audit_log" not in st.session_state:
    st.session_state["batch_audit_log"] = []


def navigate_to(page_name, exchange=None):
    st.session_state["page"] = page_name
    st.session_state["exchange"] = exchange


OPTIMIZER_LABELS = {
    "EW": "Equally Weighted (EW)",
    "GMV": "Global Min Volatility (GMV)",
    "MSR": "Max Sharpe Ratio (MSR)",
    "ERC": "Equal Risk Contribution (ERC)",
}

# Comprehensive NSE & BSE Indices Catalog (using verified Yahoo / .NS symbols)
INDEX_CATALOG = {
    # NSE Broad Indices
    "Nifty 50": {"candidates": ["^NSEI", "NIFTYBEES.NS"], "group": "NSE Broad"},
    "Nifty Next 50": {"candidates": ["^NSMIDCP", "JUNIORBEES.NS", "NIFTYNEXT50.NS"], "group": "NSE Broad"},
    "Nifty 100": {"candidates": ["^CNX100", "NIFTY100.NS", "NIFTYBEES.NS"], "group": "NSE Broad"},
    "Nifty 500": {"candidates": ["^CRSLDX", "NIFTY500.NS", "NIFTYBEES.NS"], "group": "NSE Broad"},
    "Nifty Midcap 150": {"candidates": ["MID150BEES.NS", "^NSEMDCP50", "^NSMIDCP"], "group": "NSE Broad"},
    "Nifty Smallcap 250": {"candidates": ["HDFCSML250.NS", "^CNXSC", "SMALLCAP.NS"], "group": "NSE Broad"},
    # NSE Sectoral Indices
    "Nifty Bank": {"candidates": ["^NSEBANK", "BANKBEES.NS"], "group": "NSE Sectoral"},
    "Nifty IT": {"candidates": ["^CNXIT", "ITBEES.NS"], "group": "NSE Sectoral"},
    "Nifty Auto": {"candidates": ["^CNXAUTO", "AUTOBEES.NS"], "group": "NSE Sectoral"},
    "Nifty Pharma": {"candidates": ["^CNXPHARMA", "PHARMABEES.NS"], "group": "NSE Sectoral"},
    "Nifty FMCG": {"candidates": ["^CNXFMCG", "FMCGIETF.NS"], "group": "NSE Sectoral"},
    "Nifty Realty": {"candidates": ["^CNXREALTY", "REALTY.NS"], "group": "NSE Sectoral"},
    # BSE Broad Indices
    "BSE SENSEX": {"candidates": ["^BSESN", "SENSEXIETF.NS"], "group": "BSE Broad"},
    "BSE 100": {"candidates": ["BSE-100.BO", "^CNX100", "^BSESN"], "group": "BSE Broad"},
    "BSE 200": {"candidates": ["BSE-200.BO", "^CNX200", "^BSESN"], "group": "BSE Broad"},
    "BSE 500": {"candidates": ["BSE-500.BO", "^CRSLDX", "^BSESN"], "group": "BSE Broad"},
    "BSE MidCap": {"candidates": ["BSE-MIDCAP.BO", "MID150BEES.NS", "^BSESN"], "group": "BSE Broad"},
    "BSE SmallCap": {"candidates": ["BSE-SMLCAP.BO", "HDFCSML250.NS", "^BSESN"], "group": "BSE Broad"},
    # BSE Sectoral Indices
    "BSE BANKEX": {"candidates": ["BSE-BANK.BO", "^NSEBANK", "BANKBEES.NS"], "group": "BSE Sectoral"},
    "BSE Auto": {"candidates": ["BSE-AUTO.BO", "^CNXAUTO", "AUTOBEES.NS"], "group": "BSE Sectoral"},
    "BSE Healthcare": {"candidates": ["BSE-HC.BO", "^CNXPHARMA", "PHARMABEES.NS"], "group": "BSE Sectoral"},
    "BSE FMCG": {"candidates": ["BSE-FMCG.BO", "^CNXFMCG", "FMCGIETF.NS"], "group": "BSE Sectoral"},
    "BSE Capital Goods": {"candidates": ["BSE-CG.BO", "INFRABEES.NS", "^BSESN"], "group": "BSE Sectoral"},
    "BSE Energy": {"candidates": ["BSE-ENERGY.BO", "^CNXENERGY", "^BSESN"], "group": "BSE Sectoral"},
    # BSE Thematic Indices
    "BSE PSU": {"candidates": ["BSE-PSU.BO", "PSUBNKBEES.NS", "^CNXPSE"], "group": "BSE Thematic"},
    "BSE CPSE": {"candidates": ["CPSEETF.NS", "^CNXPSE", "^BSESN"], "group": "BSE Thematic"},
    "BSE India Infrastructure": {"candidates": ["INFRABEES.NS", "^CNXINFRA", "^BSESN"], "group": "BSE Thematic"},
    "BSE India Defence": {"candidates": ["MODEFENCE.NS", "BEL.NS", "HAL.NS"], "group": "BSE Thematic"},
    "BSE Internet Economy": {"candidates": ["ZOMATO.NS", "NAUKRI.NS", "PAYTM.NS"], "group": "BSE Thematic"},
}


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
def fetch_close_prices_cached(tickers_tuple, start_str=None, end_str=None, period=None, interval="1d"):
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

    # Fallback: fetch any missing tickers individually via Ticker().history()
    missing = [t for t in tickers_list if t not in close_df.columns]
    if missing:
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


def compute_annualized_alpha(port_ret_series, bench_ret_series, rfr_annual=0.065, periods_per_year=252):
    """Computes annualized Jensen's Alpha (%) and Beta against a benchmark return series."""
    aligned = pd.DataFrame({"p": port_ret_series, "b": bench_ret_series}).dropna()
    if len(aligned) < 10 or np.var(aligned["b"]) <= 1e-12:
        return 0.0, 1.0
    beta = float(np.cov(aligned["p"], aligned["b"])[0, 1] / np.var(aligned["b"]))
    p_ann = float(erk.annualized_returns(aligned["p"], periods_per_year=periods_per_year))
    b_ann = float(erk.annualized_returns(aligned["b"], periods_per_year=periods_per_year))
    rf = float(rfr_annual)
    alpha_ann_pct = ((p_ann - rf) - beta * (b_ann - rf)) * 100.0
    return alpha_ann_pct, beta


def parse_uploaded_portfolio(uploaded_file, selected_workspace, is_demo=False):
    """Parses portfolio CSVs, matches masked ISINs, and returns holdings + cost flag."""
    try:
        if not is_demo:
            uploaded_file.seek(0)
            bytes_data = uploaded_file.read()
            if not bytes_data:
                return pd.DataFrame(columns=["Ticker", "Quantity", "Cost Price"]), False
            safe_buffer = io.BytesIO(bytes_data)
            raw_df = pd.read_csv(safe_buffer, skipinitialspace=True, on_bad_lines="skip")
            raw_df = raw_df.dropna(how="all").dropna(how="all", axis=1)
            if raw_df.empty:
                return pd.DataFrame(columns=["Ticker", "Quantity", "Cost Price"]), False
        else:
            raw_df = uploaded_file

        raw_df.columns = raw_df.columns.astype(str).str.strip()
        possible_id_cols = ["ISIN No", "ISIN", "ISIN NUMBER", "ISIN Code", "Isin", "ISIN_NO", "CIK"]
        possible_ticker_cols = ["Stock Symbol", "Symbol", "Ticker", "Stock", "Security", "Company", "Scrip"]
        possible_qty_cols = ["Qty", "Quantity", "qty", "Shares", "Volume", "Units", "Holdings"]
        possible_cost_cols = ["Average Cost Price", "Cost Price", "Buy Price", "Average Price", "Avg Cost", "Avg_Cost", "Price", "Cost"]
        possible_days_cols = ["Holding_Days", "Holding Days", "Days Held", "HoldingPeriod", "Holding_Period", "Days", "Age_Days"]

        id_col = next((col for col in possible_id_cols if col in raw_df.columns), None)
        ticker_col = next((col for col in possible_ticker_cols if col in raw_df.columns), raw_df.columns[0])
        qty_col = next((col for col in possible_qty_cols if col in raw_df.columns), raw_df.columns[1] if len(raw_df.columns) > 1 else raw_df.columns[0])
        cost_col = next((col for col in possible_cost_cols if col in raw_df.columns), None)
        days_col = next((col for col in possible_days_cols if col in raw_df.columns), None)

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

        parsed_rows = []
        valid_cost_entries = 0
        for _, row in raw_df.iterrows():
            raw_id = str(row[id_col]).strip().upper() if id_col and pd.notna(row[id_col]) else ""
            raw_ticker = str(row[ticker_col]).strip().upper().replace("#", "") if pd.notna(row[ticker_col]) else ""

            try:
                qty = float(row[qty_col])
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

            holding_days = np.nan
            if days_col and pd.notna(row[days_col]):
                try:
                    holding_days = int(float(str(row[days_col]).strip()))
                except (ValueError, TypeError):
                    holding_days = np.nan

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
                row_dict = {"Ticker": base_symbol, "Quantity": int(qty), "Cost Price": cost_price}
                if days_col is not None:
                    row_dict["Holding_Days"] = holding_days
                parsed_rows.append(row_dict)

        holdings_df = pd.DataFrame(parsed_rows)
        has_cost = bool(has_valid_cost_col and valid_cost_entries > 0)
        if not holdings_df.empty:
            return holdings_df, has_cost
    except Exception as e:
        st.warning(f"Could not parse custom CSV format: {e}. Using fallback portfolio.")
    return pd.DataFrame(columns=["Ticker", "Quantity", "Cost Price"]), False


@st.cache_data(ttl=600, show_spinner=False)
def compute_optimizer_target_weights(ret_df, ordered_tickers, ordered_yf_syms, method_key, rfr_annual=0.065):
    """Computes target weights (%) using quant_risk_kit functions (weight_ew, weight_gmv, msr, weight_erc)."""
    n_assets = len(ordered_tickers)
    if n_assets == 0:
        return {}
    if ret_df.empty or len(ordered_yf_syms) == 0:
        eq = round(100.0 / n_assets, 2)
        return {t: eq for t in ordered_tickers}

    sub_ret = ret_df[ordered_yf_syms].dropna()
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


def calculate_sell_tax_for_row(action_str, live_price, cost_price, current_qty, proposed_qty, tax_regime):
    """Calculates What-If Capital Gains Tax on realized P&L of the sold shares only."""
    is_sell = "SELL" in str(action_str).upper()
    sold_qty = max(0.0, float(current_qty) - float(proposed_qty))
    if not is_sell or sold_qty <= 1e-6:
        return np.nan, "N/A"
    if cost_price is None or np.isnan(cost_price) or float(cost_price) <= 0:
        return np.nan, "N/A (No Cost)"
    realized_gain = (float(live_price) - float(cost_price)) * sold_qty
    if realized_gain <= 0:
        return 0.0, "N/A"
    rate = 0.20 if str(tax_regime).upper().startswith("STCG") else 0.125
    tax_amt = realized_gain * rate
    return float(tax_amt), f"{tax_amt:,.2f}"


def build_broker_execution_csv_df(
    client_id,
    exchange,
    tickers,
    live_prices,
    curr_qtys,
    prop_vals,
    friction_rate,
    starting_cash,
    cash_flow_delta=0.0,
):
    """Builds broker execution CSV."""
    series_code = "EQ" if exchange in ["NSE", "BSE"] else "COMMON"
    rows = []
    running_cash = float(starting_cash) + float(cash_flow_delta)

    for i, tkr in enumerate(tickers):
        lp = float(live_prices[i])
        cq = float(curr_qtys[i])
        pv = float(prop_vals[i])
        target_qty = round(pv / lp) if lp > 0 else 0
        delta_qty = int(target_qty - round(cq))

        if delta_qty > 0:
            action = "BUY"
            order_qty = delta_qty
            est_notional = order_qty * lp
            est_friction = est_notional * friction_rate
            running_cash -= (est_notional + est_friction)
        elif delta_qty < 0:
            action = "SELL"
            order_qty = abs(delta_qty)
            est_notional = order_qty * lp
            est_friction = est_notional * friction_rate
            running_cash += (est_notional - est_friction)
        else:
            continue

        rows.append({
            "Client_ID": client_id,
            "Exchange": exchange,
            "Ticker": tkr,
            "Series": series_code,
            "Action": action,
            "Order_Qty": int(order_qty),
            "Limit_Price": round(lp, 2),
            "Est_Notional": round(est_notional, 2),
            "Est_Friction": round(est_friction, 2),
            "Residual_Cash": round(running_cash, 2),
        })

    if not rows:
        return pd.DataFrame(columns=[
            "Client_ID", "Exchange", "Ticker", "Series", "Action",
            "Order_Qty", "Limit_Price", "Est_Notional", "Est_Friction", "Residual_Cash"
        ])
    return pd.DataFrame(rows)


def get_default_batch_df(current_cfg):
    """Provides a realistic sample multi-client batch for Model / Client Batch mode."""
    if current_cfg.get("default_curr") == "INR":
        return pd.DataFrame([
            {"Client_ID": "CLT-101", "PAN_Mask": "ABCPK1234M", "Risk_Tier": "Moderate", "Cash": 1500000.0, "Holdings_JSON": json.dumps({"HDFCBANK": 1200, "INFY": 1500, "RELIANCE": 900}), "Mandate_Vol_Cap": 22.0, "Max_Stock_Cap": 15.0, "Rationale": "Balanced core equity exposure aligned with 5Y moderate growth mandate."},
            {"Client_ID": "CLT-102", "PAN_Mask": "DEFPR5678Q", "Risk_Tier": "Conservative", "Cash": 2500000.0, "Holdings_JSON": json.dumps({"HDFCBANK": 800, "ITC": 3000, "SUNPHARMA": 700}), "Mandate_Vol_Cap": 14.0, "Max_Stock_Cap": 12.0, "Rationale": "Defensive cash-flow & pharma tilt with higher cash buffer for capital preservation."},
            {"Client_ID": "CLT-103", "PAN_Mask": "GHIST9012L", "Risk_Tier": "Aggressive", "Cash": 800000.0, "Holdings_JSON": json.dumps({"JSWENERGY": 3000, "TATASTEEL": 4000, "RELIANCE": 1200}), "Mandate_Vol_Cap": 32.0, "Max_Stock_Cap": 20.0, "Rationale": "High-beta cyclical & energy tilt suited for aggressive multi-year horizon."},
            {"Client_ID": "CLT-104", "PAN_Mask": "JKLUV3456N", "Risk_Tier": "Moderate", "Cash": 1000000.0, "Holdings_JSON": json.dumps({"ICICIBANK": 1800, "TCS": 500, "MARUTI": 200}), "Mandate_Vol_Cap": 20.0, "Max_Stock_Cap": 15.0, "Rationale": ""},
        ])
    return pd.DataFrame([
        {"Client_ID": "CLT-101", "PAN_Mask": "XXX-11-1234", "Risk_Tier": "Moderate", "Cash": 25000.0, "Holdings_JSON": json.dumps({"AAPL": 200, "MSFT": 150, "JPM": 180}), "Mandate_Vol_Cap": 22.0, "Max_Stock_Cap": 15.0, "Rationale": "Core large-cap allocation aligned with moderate growth risk profile."},
        {"Client_ID": "CLT-102", "PAN_Mask": "XXX-11-5678", "Risk_Tier": "Conservative", "Cash": 40000.0, "Holdings_JSON": json.dumps({"JNJ": 220, "PG": 250, "UNH": 100}), "Mandate_Vol_Cap": 14.0, "Max_Stock_Cap": 12.0, "Rationale": "Defensive healthcare & staples tilt with elevated cash reserve."},
        {"Client_ID": "CLT-103", "PAN_Mask": "XXX-11-9012", "Risk_Tier": "Aggressive", "Cash": 15000.0, "Holdings_JSON": json.dumps({"NVDA": 400, "META": 200, "CAT": 250}), "Mandate_Vol_Cap": 32.0, "Max_Stock_Cap": 20.0, "Rationale": ""},
    ])


def evaluate_mandate_gate(
    post_vol_pct,
    post_cvar_pct,
    max_stock_wt_pct,
    max_sector_wt_pct,
    vol_cap_pct,
    cvar_cap_pct,
    stock_cap_pct,
    sector_cap_pct,
    rationale_text,
    turnover_pct=0.0,
    max_turnover_cap_pct=60.0,
):
    """Evaluates risk, concentration, turnover & suitability guardrails and returns structured compliance table."""
    breaches = []
    warnings = []
    checks = []

    def _add_check(rule_name, category, current_val, limit_val, unit):
        if current_val > limit_val:
            status_r = "BREACHED"
            delta_r = f"+{current_val - limit_val:.2f}{unit} over cap"
            breaches.append(f"{rule_name}: {current_val:.1f}{unit} > {limit_val:.1f}{unit}")
            action_r = f"Trim overweight positions or hedge to bring {rule_name.lower()} <= {limit_val:.1f}{unit}."
        elif current_val > limit_val * 0.90:
            status_r = "WARNING"
            delta_r = f"{limit_val - current_val:.2f}{unit} buffer left"
            warnings.append(f"{rule_name}: {current_val:.1f}{unit} near {limit_val:.1f}{unit}")
            action_r = f"Monitor headroom closely ({limit_val - current_val:.1f}{unit} below limit)."
        else:
            status_r = "PASS"
            delta_r = f"{limit_val - current_val:.2f}{unit} within limit"
            action_r = "Within mandate tolerance."
        checks.append({
            "Rule": rule_name,
            "Category": category,
            "Status": status_r,
            "Post-Trade": f"{current_val:.2f}{unit}",
            "Mandate Limit": f"<= {limit_val:.2f}{unit}",
            "Variance": delta_r,
            "Action Required": action_r,
        })

    _add_check("Annualized Volatility", "Market Risk", post_vol_pct, vol_cap_pct, "%")
    _add_check("Tail CVaR (Horizon)", "Tail Risk", post_cvar_pct, cvar_cap_pct, "%")
    _add_check("Single-Stock Weight", "Concentration", max_stock_wt_pct, stock_cap_pct, "%")
    _add_check("Sector Concentration", "Concentration", max_sector_wt_pct, sector_cap_pct, "%")
    _add_check("Portfolio Turnover", "Execution & Friction", turnover_pct, max_turnover_cap_pct, "%")

    missing_rationale = not (rationale_text and str(rationale_text).strip())
    if missing_rationale:
        warnings.append("Suitability Rationale not yet logged")
    checks.append({
        "Rule": "Suitability & Audit Log",
        "Category": "Governance",
        "Status": "WARNING" if missing_rationale else "PASS",
        "Post-Trade": "Missing" if missing_rationale else "Logged",
        "Mandate Limit": "Mandatory Note",
        "Variance": "Action needed for audit sign-off" if missing_rationale else "Complete",
        "Action Required": "Enter suitability rationale in Stage 4 before export." if missing_rationale else "Ready for timestamped audit export.",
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
    """Computes annualized Sortino Ratio."""
    rfr_period = rfr / periods_per_year
    target_daily = (target_return / 100.0) / periods_per_year
    mean_excess_return = returns_series.mean() - rfr_period
    downside_returns = returns_series[returns_series < target_daily]
    downside_std = np.sqrt((downside_returns ** 2).mean()) * np.sqrt(periods_per_year)
    annualized_excess_return = mean_excess_return * periods_per_year
    if isinstance(downside_std, (pd.Series, np.ndarray)):
        downside_std = downside_std.replace(0, np.nan)
    elif downside_std == 0 or np.isnan(downside_std):
        return np.nan
    return annualized_excess_return / downside_std


@st.cache_data(ttl=600, show_spinner=False)
def compute_quant_metrics(ret_series, rfr_annual=0.065, target_return_pct=6.5, confidence_level=0.95, horizon_days=30, periods_per_year=252):
    """Uses erk.summary_stats, erk.var_historic, erk.cvar_historic, erk.var_gaussian & sortino_ratio."""
    s = pd.Series(ret_series).dropna()
    if s.empty or (s == 0).all():
        return {
            "ann_ret": 0.0, "ann_vol": 0.0, "sharpe": 0.0, "sortino": 0.0,
            "max_dd": 0.0, "hist_var": 0.0, "hist_cvar": 0.0, "cf_var": 0.0,
            "summary_df": pd.DataFrame(),
        }

    stats_df = erk.summary_stats(s.to_frame("Portfolio"), riskfree_rate=rfr_annual, periods_per_year=periods_per_year)
    ann_ret = float(stats_df["Annualized Return"].iloc[0] * 100.0)
    ann_vol = float(stats_df["Annualized Vol"].iloc[0] * 100.0)
    sharpe_val = float(stats_df["Sharpe Ratio"].iloc[0])
    max_dd = float(abs(stats_df["Max Drawdown"].iloc[0]) * 100.0)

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
    }


def compute_risk_and_diversification(ret_matrix, weights, asset_labels):
    """Uses erk.risk_contribution and erk.enc for both Weight Diversification and Risk Diversification."""
    w = np.asarray(weights, dtype=float)
    n_assets = len(asset_labels)
    if n_assets == 0 or w.sum() <= 0 or ret_matrix.empty:
        zeros = np.zeros(n_assets)
        return {
            "weights_pct": zeros,
            "risk_contrib_pct": zeros,
            "weight_enc": 0.0,
            "risk_enc": 0.0,
            "table_df": pd.DataFrame({"Ticker": asset_labels, "Weight (%)": zeros, "Risk Contribution (%)": zeros}),
        }

    w_norm = w / w.sum()
    covmat = ret_matrix.cov() * 252.0
    cov_reg = covmat + np.eye(n_assets) * 1e-8

    rc_series = erk.risk_contribution(pd.Series(w_norm, index=cov_reg.index), cov_reg)
    rc_arr = np.asarray(rc_series, dtype=float)
    rc_sum = rc_arr.sum()
    rc_norm = (rc_arr / rc_sum) if rc_sum > 0 else w_norm

    weight_enc_val = float(erk.enc(pd.Series(w_norm)))
    risk_enc_val = float(erk.enc(pd.Series(np.maximum(rc_norm, 0.0))))

    table_df = pd.DataFrame({
        "Ticker": asset_labels,
        "Weight (%)": w_norm * 100.0,
        "Risk Contribution (%)": rc_norm * 100.0,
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


def run_cholesky_monte_carlo(price_matrix, weights, initial_val, horizon_days=30, n_sims=500, confidence_level=0.95):
    """Runs Cholesky Monte Carlo using erk.cholesky_returns(prices, num_steps=..., return_prices=False)."""
    w = np.asarray(weights, dtype=float)
    n_cols = price_matrix.shape[1]
    if n_cols == 0 or initial_val <= 0:
        arr = np.full((max(int(horizon_days), 1) + 1, 10), float(initial_val))
        return {
            "paths": arr, "p5": arr[:, 0], "p50": arr[:, 0], "p95": arr[:, 0],
            "mean_end": float(initial_val), "median_end": float(initial_val),
            "p5_end": float(initial_val), "p95_end": float(initial_val), "prob_loss": 0.0,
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
    }


def render_risk_diversification_and_mc_section(
    prefix_key,
    currency,
    time_horizon_days,
    confidence_level,
    pre_metrics,
    post_metrics,
    pre_div,
    post_div,
    pre_port_ret,
    post_port_ret,
    default_benchmark_name,
    default_b_ret,
    rfr_annual,
    price_matrix_valid,
    prop_wts,
    post_nav,
    turnover_pct,
    total_friction_amt,
    beta_val,
    pre_max_stock,
    post_max_stock,
    pre_max_sec,
    post_max_sec,
    tax_impact_amt=None,
    tax_regime_label="Per-Row LTCG/STCG",
):
    """Renders Pre vs Post metrics (with Alpha card replacing redundant Pre-Trade Risk ENC), Benchmark selector + Graph, Diversification & Monte Carlo."""
    benchmark_choices = ["Market Benchmark (Default)"] + list(INDEX_CATALOG.keys())
    selected_bm_label = st.selectbox(
        "Select Benchmark for Comparison Graph & Alpha Calculation",
        options=benchmark_choices,
        index=0,
        key=f"{prefix_key}_bm_selector",
    )

    if selected_bm_label == "Market Benchmark (Default)":
        active_bm_ret = default_b_ret
        active_bm_display = default_benchmark_name
    else:
        start_s = pre_port_ret.index[0].strftime("%Y-%m-%d") if len(pre_port_ret) > 0 else (datetime.datetime.now() - datetime.timedelta(days=730)).strftime("%Y-%m-%d")
        end_s = pre_port_ret.index[-1].strftime("%Y-%m-%d") if len(pre_port_ret) > 0 else datetime.datetime.now().strftime("%Y-%m-%d")
        fetched_bm_ret, resolved_bm_sym = fetch_benchmark_return_series(selected_bm_label, start_s, end_s)
        active_bm_ret = fetched_bm_ret if not fetched_bm_ret.empty else default_b_ret
        active_bm_display = f"{selected_bm_label} ({resolved_bm_sym})"

    post_alpha_pct, post_beta_calc = compute_annualized_alpha(post_port_ret, active_bm_ret, rfr_annual=rfr_annual)
    pre_alpha_pct, _ = compute_annualized_alpha(pre_port_ret, active_bm_ret, rfr_annual=rfr_annual)
    eff_beta = post_beta_calc if (active_bm_ret is not None and not active_bm_ret.empty) else beta_val

    pm1, pm2, pm3, pm4, pm5 = st.columns(5)
    pm1.metric("Annualized Vol", f"{post_metrics['ann_vol']:.2f}%", delta=f"{post_metrics['ann_vol'] - pre_metrics['ann_vol']:+.2f}% vs pre", delta_color="inverse")
    pm2.metric(f"{time_horizon_days}D Hist CVaR ({int(confidence_level*100)}%)", f"{post_metrics['hist_cvar']:.2f}%", delta=f"{post_metrics['hist_cvar'] - pre_metrics['hist_cvar']:+.2f}% vs pre", delta_color="inverse")
    pm3.metric(f"{time_horizon_days}D Hist VaR ({int(confidence_level*100)}%)", f"{post_metrics['hist_var']:.2f}%", delta=f"{post_metrics['hist_var'] - pre_metrics['hist_var']:+.2f}% vs pre", delta_color="inverse")
    pm4.metric(f"{time_horizon_days}D Mod. CF VaR", f"{post_metrics['cf_var']:.2f}%", delta=f"{post_metrics['cf_var'] - pre_metrics['cf_var']:+.2f}% vs pre", delta_color="inverse")
    pm5.metric("Turnover / Friction", f"{turnover_pct:.2f}%", delta=f"{currency} {total_friction_amt:,.0f} (Beta {eff_beta:.2f})", delta_color="off")

    qm1, qm2, qm3, qm4, qm5 = st.columns(5)
    qm1.metric("Ann. Return (Post)", f"{post_metrics['ann_ret']:+.2f}%", delta=f"{post_metrics['ann_ret'] - pre_metrics['ann_ret']:+.2f}% vs pre")
    qm2.metric("Sharpe Ratio (erk)", f"{post_metrics['sharpe']:.2f}", delta=f"{post_metrics['sharpe'] - pre_metrics['sharpe']:+.2f} vs pre")
    qm3.metric("Sortino Ratio", f"{post_metrics['sortino']:.2f}", delta=f"{post_metrics['sortino'] - pre_metrics['sortino']:+.2f} vs pre")
    qm4.metric("Max Drawdown", f"{post_metrics['max_dd']:.2f}%", delta=f"{post_metrics['max_dd'] - pre_metrics['max_dd']:+.2f}% vs pre", delta_color="inverse")
    qm5.metric("Max Stock / Sector", f"{post_max_stock:.1f}% / {post_max_sec:.1f}%", delta=f"Stk {post_max_stock - pre_max_stock:+.1f}% | Sec {post_max_sec - pre_max_sec:+.1f}%", delta_color="off")

    dv1, dv2, dv3, dv4, dv5 = st.columns(5)
    dv1.metric("Weight Diversification (ENC)", f"{post_div['weight_enc']:.1f}%", delta=f"{post_div['weight_enc'] - pre_div['weight_enc']:+.1f}% vs pre")
    dv2.metric("Risk Diversification (ENC)", f"{post_div['risk_enc']:.1f}%", delta=f"{post_div['risk_enc'] - pre_div['risk_enc']:+.1f}% vs pre")
    dv3.metric("Pre-Trade Weight ENC", f"{pre_div['weight_enc']:.1f}%")
    dv4.metric(
        "Alpha (Ann. vs Benchmark)",
        f"{post_alpha_pct:+.2f}%",
        delta=f"{post_alpha_pct - pre_alpha_pct:+.2f}% vs pre ({selected_bm_label.split(' (')[0]})",
    )
    if tax_impact_amt is None or np.isnan(tax_impact_amt) or tax_impact_amt <= 0:
        dv5.metric("Est. Rebalance Tax", "N/A", delta="No taxable sell", delta_color="off")
    else:
        dv5.metric("Est. Rebalance Tax", f"{currency} {tax_impact_amt:,.2f}", delta=f"{tax_regime_label}", delta_color="inverse")

    if not pre_metrics["summary_df"].empty and not post_metrics["summary_df"].empty:
        with st.expander("📋 View Full Summary Table (Pre-Trade vs. Post-Trade)", expanded=False):
            comb_stats = pd.concat([
                pre_metrics["summary_df"].rename(index={"Portfolio": "Pre-Trade Portfolio"}),
                post_metrics["summary_df"].rename(index={"Portfolio": "Post-Trade Portfolio"}),
            ])
            st.dataframe(comb_stats, use_container_width=True)

    st.markdown("### ⚖️ Weight Distribution vs. Risk Contribution")
    rc_col1, rc_col2 = st.columns([1.8, 1.2])
    with rc_col1:
        rc_df = post_div["table_df"]
        fig_rc = go.Figure()
        fig_rc.add_trace(go.Bar(
            x=rc_df["Ticker"],
            y=rc_df["Weight (%)"],
            name="Portfolio Weight (%)",
            marker_color="#2563EB",
        ))
        fig_rc.add_trace(go.Bar(
            x=rc_df["Ticker"],
            y=rc_df["Risk Contribution (%)"],
            name="Risk Contribution (%)",
            marker_color="#F59E0B",
        ))
        fig_rc.update_layout(
            barmode="group",
            height=300,
            margin=dict(l=10, r=10, t=20, b=10),
            yaxis_title="Share (%)",
            xaxis_title="Holding",
            plot_bgcolor="rgba(0,0,0,0)",
            paper_bgcolor="rgba(0,0,0,0)",
        )
        st.plotly_chart(fig_rc, use_container_width=True, config=CHART_CONFIG)
    with rc_col2:
        st.dataframe(
            post_div["table_df"].style.format({
                "Weight (%)": "{:.2f}%",
                "Risk Contribution (%)": "{:.2f}%",
            }),
            use_container_width=True,
            hide_index=True,
        )

    st.markdown(f"### 📈 Portfolio vs. Benchmark Comparison ({active_bm_display})")
    if active_bm_ret is not None and not active_bm_ret.empty:
        aligned_c = pd.DataFrame({"pre": pre_port_ret, "post": post_port_ret, "b": active_bm_ret}).dropna()
    else:
        aligned_c = pd.DataFrame({"pre": pre_port_ret, "post": post_port_ret}).dropna()

    if not aligned_c.empty:
        pre_cum_pct = ((1.0 + aligned_c["pre"]).cumprod() - 1.0) * 100.0
        post_cum_pct = ((1.0 + aligned_c["post"]).cumprod() - 1.0) * 100.0
        b_cum_pct = ((1.0 + aligned_c["b"]).cumprod() - 1.0) * 100.0 if "b" in aligned_c.columns else None
    else:
        pre_cum_pct = ((1.0 + pre_port_ret).cumprod() - 1.0) * 100.0
        post_cum_pct = ((1.0 + post_port_ret).cumprod() - 1.0) * 100.0
        b_cum_pct = None

    fig_bm = go.Figure()
    fig_bm.add_trace(go.Scatter(
        x=pre_cum_pct.index, y=pre_cum_pct.values,
        mode="lines", name="Current Portfolio (Pre-Trade)",
        line=dict(color="#2563EB", width=2)
    ))
    fig_bm.add_trace(go.Scatter(
        x=post_cum_pct.index, y=post_cum_pct.values,
        mode="lines", name="Proposed Portfolio (Post-Trade)",
        line=dict(color="#16A34A", width=2.5)
    ))
    if b_cum_pct is not None and not b_cum_pct.empty:
        fig_bm.add_trace(go.Scatter(
            x=b_cum_pct.index, y=b_cum_pct.values,
            mode="lines", name=f"Benchmark ({active_bm_display})",
            line=dict(color="#DC2626", width=2, dash="dash")
        ))
    fig_bm.update_layout(
        height=310,
        margin=dict(l=10, r=10, t=20, b=10),
        yaxis_title="Cumulative Return (%)",
        xaxis_title="Date",
        hovermode="x unified",
        plot_bgcolor="rgba(0,0,0,0)",
        paper_bgcolor="rgba(0,0,0,0)"
    )
    st.plotly_chart(fig_bm, use_container_width=True, config=CHART_CONFIG)

    st.markdown(f"### 🎲 Cholesky Monte Carlo Simulation ({time_horizon_days}D Horizon)")
    mc_c1, mc_c2 = st.columns([1.2, 2.8])
    with mc_c1:
        mc_sims = st.select_slider("Monte Carlo Paths", options=[200, 500, 1000, 2000], value=500, key=f"{prefix_key}_mc_sims")
        mc_res = run_cholesky_monte_carlo(
            price_matrix=price_matrix_valid,
            weights=prop_wts,
            initial_val=post_nav,
            horizon_days=int(time_horizon_days),
            n_sims=int(mc_sims),
            confidence_level=float(confidence_level),
        )
        st.metric("Median Projected Value", f"{currency} {mc_res['median_end']:,.0f}")
        st.metric("Tail Value", f"{currency} {mc_res['p5_end']:,.0f}", delta=f"Prob. Loss: {mc_res['prob_loss']:.1f}%", delta_color="inverse")
        st.metric("Upside Value", f"{currency} {mc_res['p95_end']:,.0f}")
    with mc_c2:
        day_axis = np.arange(0, mc_res["paths"].shape[0])
        fig_mc = go.Figure()
        sample_count = min(25, mc_res["paths"].shape[1])
        for p_idx in range(sample_count):
            fig_mc.add_trace(go.Scatter(
                x=day_axis,
                y=mc_res["paths"][:, p_idx],
                mode="lines",
                line=dict(color="rgba(148, 163, 184, 0.25)", width=1),
                showlegend=False,
                hoverinfo="skip",
            ))
        fig_mc.add_trace(go.Scatter(x=day_axis, y=mc_res["p95"], mode="lines", name="Upside", line=dict(color="#16A34A", dash="dot", width=2)))
        fig_mc.add_trace(go.Scatter(x=day_axis, y=mc_res["p50"], mode="lines", name="Median (50th Pct)", line=dict(color="#1A2B4C", width=2.5)))
        fig_mc.add_trace(go.Scatter(x=day_axis, y=mc_res["p5"], mode="lines", name="Downside", line=dict(color="#DC2626", dash="dash", width=2)))
        fig_mc.update_layout(
            height=290,
            margin=dict(l=10, r=10, t=20, b=10),
            xaxis_title="Trading Days Ahead",
            yaxis_title=f"Portfolio Value ({currency})",
            hovermode="x unified",
            plot_bgcolor="rgba(0,0,0,0)",
            paper_bgcolor="rgba(0,0,0,0)"
        )
        st.plotly_chart(fig_mc, use_container_width=True, config=CHART_CONFIG)

    return {
        "selected_benchmark": active_bm_display,
        "post_alpha_pct": post_alpha_pct,
        "pre_alpha_pct": pre_alpha_pct,
        "beta": eff_beta,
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


def build_audit_packet_pdf(entity_type, workspace_mode, exchange, currency, client_label, reg_no, officer_or_advisor, mandate_limits, diff_summary, gate_result, rationale_text, timestamp):
    """Generates a timestamped Audit & Suitability Report PDF for Single Client or Batch."""
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Arial", "B", 14)
    pdf.cell(0, 10, _fpdf_clean("FolioLyn - AUDIT & SUITABILITY REPORT"), ln=True, align="C")
    pdf.set_font("Arial", "I", 8.5)
    pdf.cell(0, 6, _fpdf_clean(f"Entity: {entity_type} | Workspace: {workspace_mode} | Exchange: {exchange} | {timestamp}"), ln=True, align="C")
    pdf.ln(6)

    pdf.set_font("Arial", "B", 11)
    pdf.cell(0, 7, _fpdf_clean("1. Mandate, Entity & Client Context"), ln=True)
    pdf.set_font("Arial", "", 9.5)
    pdf.cell(0, 5.5, _fpdf_clean(f"Entity Type: {entity_type} | Reg No.: {reg_no} | Signatory: {officer_or_advisor}"), ln=True)
    pdf.cell(0, 5.5, _fpdf_clean(f"Client / Batch Scope: {client_label} | Currency: {currency}"), ln=True)
    pdf.cell(0, 5.5, _fpdf_clean(f"Limits -> Vol Cap: {mandate_limits['vol_cap']:.1f}% | CVaR Cap: {mandate_limits['cvar_cap']:.1f}% | Stock Cap: {mandate_limits['stock_cap']:.1f}% | Sector Cap: {mandate_limits['sector_cap']:.1f}%"), ln=True)
    pdf.ln(4)

    pdf.set_font("Arial", "B", 11)
    pdf.cell(0, 7, _fpdf_clean("2. Pre-Trade Diff & Mandate Gate Result"), ln=True)
    pdf.set_font("Arial", "", 9.5)
    pdf.cell(0, 5.5, _fpdf_clean(f"Gate Status: {gate_result['status'].upper()} | Missing Rationale: {'Yes' if gate_result['missing_rationale'] else 'No'}"), ln=True)
    tax_str = f"{currency} {diff_summary.get('tax_impact', 0.0):,.2f}" if diff_summary.get("tax_impact", 0.0) > 0 else "N/A"
    alpha_str = f"{diff_summary.get('alpha_pct', 0.0):+.2f}% vs {diff_summary.get('benchmark_name', 'Benchmark')}"
    pdf.cell(0, 5.5, _fpdf_clean(f"Turnover: {diff_summary.get('turnover_pct', 0.0):.2f}% | Friction: {currency} {diff_summary.get('friction_cost', 0.0):,.2f} | Tax: {tax_str} | Alpha: {alpha_str}"), ln=True)
    pdf.cell(0, 5.5, _fpdf_clean(f"Volatility: {diff_summary.get('pre_vol', 0.0):.2f}% -> {diff_summary.get('post_vol', 0.0):.2f}% | CVaR: {diff_summary.get('pre_cvar', 0.0):.2f}% -> {diff_summary.get('post_cvar', 0.0):.2f}%"), ln=True)
    pdf.cell(0, 5.5, _fpdf_clean(f"Max Stock Wt: {diff_summary.get('pre_max_stock', 0.0):.2f}% -> {diff_summary.get('post_max_stock', 0.0):.2f}% | Max Sector Wt: {diff_summary.get('pre_max_sector', 0.0):.2f}% -> {diff_summary.get('post_max_sector', 0.0):.2f}%"), ln=True)
    if gate_result["breaches"]:
        pdf.multi_cell(0, 5, _fpdf_clean(f"Breaches: {'; '.join(gate_result['breaches'])}"))
    if gate_result["warnings"]:
        pdf.multi_cell(0, 5, _fpdf_clean(f"Warnings: {'; '.join(gate_result['warnings'])}"))
    pdf.ln(4)

    pdf.set_font("Arial", "B", 11)
    pdf.cell(0, 7, _fpdf_clean("3. Investment & Suitability Rationale"), ln=True)
    pdf.set_font("Arial", "", 9.5)
    rat_clean = rationale_text.strip() if rationale_text and rationale_text.strip() else "[No suitability/investment rationale logged]"
    pdf.multi_cell(0, 5.5, _fpdf_clean(rat_clean))
    pdf.ln(4)

    pdf.set_font("Arial", "B", 11)
    pdf.cell(0, 7, _fpdf_clean("4. Regulatory & Fiduciary Attestation"), ln=True)
    pdf.set_font("Arial", "", 8.5)
    pdf.multi_cell(0, 5, _fpdf_clean(
        "Generated via FolioLyn Risk & Compliance Engine for SEBI RIA / Boutique PMS governance and pre-trade suitability review. "
        "Escalation channels via SEBI SCORES and SMART ODR apply where applicable."
    ))
    raw_out = pdf.output(dest="S")
    if isinstance(raw_out, bytes):
        return raw_out
    return raw_out.encode("latin-1", errors="replace")


# ==============================================================================
# 1. LANDING PAGE
# ==============================================================================
if st.session_state["page"] == "landing":
    st.markdown(
        """
        <style>
        p, span, div, label { word-break: break-word; }
        input, textarea, select, div[data-baseweb="select"] > div {
            color: #111827 !important;
            background-color: #ffffff !important;
            -webkit-text-fill-color: #111827 !important;
        }
        li[role="option"] { color: #111827 !important; background-color: #ffffff !important; }
        @media (max-width: 768px) {
            .stButton button { width: 100% !important; }
            [data-testid="column"] { width: 100% !important; flex: 100% !important; min-width: 100% !important; }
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
        .hero-subtitle { color: #FDFBD4; font-size: 2.4rem; font-weight: 500; letter-spacing: 2px; text-transform: uppercase; margin-bottom: 1.2rem; opacity: 0.9; white-space: nowrap; display: flex; justify-content: center; align-items: center; text-align: center; width: 100%; }
        .slogan-badge { color: #FDFBD4; font-size: 4.25rem; font-weight: 800; letter-spacing: 3px; margin-bottom: 2rem; text-transform: uppercase; white-space: nowrap; }
        .hero-description { color: #E2E8F0; font-size: 2.2rem; line-height: 1.8; max-width: 800px; margin: 0 auto 2.5rem auto; text-align: center; }
        .workspace-header { text-align: center; color: #FFFFFF; font-size: 2rem; font-weight: 700; margin-top: 3rem; margin-bottom: 1.8rem; }
        div.stButton > button {
            width: 100%;
            background-color: #1E2E45 !important;
            color: #FDFBD4 !important;
            border: 2px solid #FDFBD4 !important;
            padding: 1.2rem 1rem !important;
            font-size: 1.15rem !important;
            font-weight: 700 !important;
            border-radius: 12px !important;
            transition: all 0.3s ease-in-out !important;
            box-shadow: 0 4px 15px rgba(0, 0, 0, 0.3);
        }
        .slogan-badge {
            color: #FDFBD4;
            font-size: 3.0 rem;
            font-weight: 800;
            letter-spacing: 2px;
            margin: 0 auto 1.5rem auto;
            text-transform: uppercase;
            text-align: center;
            display: block;
            width: 100%;
            white-space: normal;
        }
        div.stButton > button:hover {
            background-color: #FDFBD4 !important;
            color: #0B192C !important;
            border-color: #FFFFFF !important;
            transform: translateY(-3px);
            box-shadow: 0 8px 25px rgba(253, 251, 212, 0.25);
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
            <div class="hero-subtitle">Quant PRE-Trade Optimization, Risk & Compliance Engine</div>
            <div class="slogan-badge">Test the Shift. Keep The Proof..</div>
            <p class="hero-description">
                Turn portfolio changes into clear, measurable decisions—tracking volatility, tail risk, 
                diversification, friction, and capital gains impact before execution, backed by a clean audit trail.
                Leave with timestamped suitability records that back up your judgment across single clients and batches.
                Includes four built-in portfolio optimizers.
            </p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    st.markdown('<div class="workspace-header">Select Stock Exchange Workspace</div>', unsafe_allow_html=True)

    r1_col1, r1_col2 = st.columns(2, gap="medium")
    with r1_col1:
        if st.button("🇮🇳 National Stock Exchange (NSE)", use_container_width=True):
            navigate_to("analytics", exchange="NSE")
            st.rerun()
    with r1_col2:
        if st.button("🇮🇳 Bombay Stock Exchange (BSE)", use_container_width=True):
            navigate_to("analytics", exchange="BSE")
            st.rerun()


# ==============================================================================
# 2. ANALYTICS, PRE-TRADE MANDATE GATE & AUDIT WORKSPACE (FOLIOLYN)
# ==============================================================================
elif st.session_state["page"] == "analytics":
    exchange = st.session_state["exchange"] or "NSE"

    st.markdown(
        """
        <style>
        html { zoom: 98% !important; }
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
        div[data-testid="stExpanderDetails"] [data-testid="stDownloadButton"] button p, div[data-testid="stExpanderDetails"] [data-testid="stDownloadButton"] button span {
            color: #1A2B4C !important; -webkit-text-fill-color: #1A2B4C !important;
        }

        div[data-testid="stMetric"] {
            background-color: #1A2B4C !important; border-radius: 12px !important; padding: 12px !important;
            border: 1px solid rgba(250, 248, 237, 0.15) !important; box-shadow: 0 4px 8px rgba(0, 0, 0, 0.2); text-align: center !important;
        }
        div[data-testid="stMetric"] > div { display: flex !important; flex-direction: column !important; align-items: center !important; }
        div[data-testid="stMetric"] label, div[data-testid="stMetric"] [data-testid="stMetricValue"], div[data-testid="stMetric"] [data-testid="stMetricValue"] div, div[data-testid="stMetric"] [data-testid="stMetricValue"] span, div[data-testid="stMetric"] span, div[data-testid="stMetric"] p {
            color: #FAFAED !important; -webkit-text-fill-color: #FAFAED !important;
        }
        div[data-testid="stMetric"] div[data-testid="stMetricDelta"], div[data-testid="stMetric"] div[data-testid="stMetricDelta"] * {
            background-color: #FAFAED !important; color: #1A2B4C !important; -webkit-text-fill-color: #1A2B4C !important; border-radius: 999px !important; padding: 2px 10px !important; font-weight: 700 !important;
        }
        div[data-testid="stMetric"] div[data-testid="stMetricDelta"] svg { fill: #1A2B4C !important; stroke: #1A2B4C !important; }

        div.stRadio div[role="radiogroup"] label, div.stRadio div[role="radiogroup"] label p, div.stRadio span {
            color: #1A2B4C !important; -webkit-text-fill-color: #1A2B4C !important; font-weight: 500;
        }
        div.stTextArea textarea, div.stTextInput input { color: #1A2B4C !important; -webkit-text-fill-color: #1A2B4C !important; }

        div.stButton > button, div.stDownloadButton > button, section[data-testid="stSidebar"] div.stButton > button, div.stFormSubmitButton button {
            background-color: #FAFAED !important; color: #1A2B4C !important; -webkit-text-fill-color: #1A2B4C !important;
            border: 1px solid #1A2B4C !important; border-radius: 8px !important; font-weight: 700 !important;
        }
        div.stButton > button[kind="primary"], div.stDownloadButton > button[kind="primary"] {
            color: #FAFAED !important; -webkit-text-fill-color: #FAFAED !important; background-color: #1A2B4C !important;
        }
        div.stButton > button:hover, div.stFormSubmitButton button:hover {
            background-color: #1A2B4C !important; color: #FAFAED !important; -webkit-text-fill-color: #FAFAED !important; border-color: #FAFAED !important;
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
        "JSE": {"symbol": "^JN00.JO", "fallback": "STX40.JO", "name": "JSE Top 40 Index", "suffix": ".JO", "default_curr": "ZAR"},
        "US":  {"symbol": "^GSPC", "fallback": "SPY", "name": "S&P 500 Index", "suffix": "", "default_curr": "USD"},
        "UK":  {"symbol": "^FTSE", "fallback": "ISF.L", "name": "FTSE 100 Index", "suffix": ".L", "default_curr": "GBP"},
        "EU":  {"symbol": "^STOXX", "fallback": "EXS1.DE", "name": "STOXX Europe 600", "suffix": ".DE", "default_curr": "EUR"},
    }
    current_cfg = exchange_config.get(exchange, exchange_config["NSE"])

    # --- TOP HEADER TICKER STRIP (LIVE UP/DOWN INDEXES) ---
    header_idx_items = [
        ("NIFTY 50", ["^NSEI", "NIFTYBEES.NS"]),
        ("BSE SENSEX", ["^BSESN", "SENSEXIETF.NS"]),
        ("NIFTY BANK", ["^NSEBANK", "BANKBEES.NS"]),
        ("NIFTY IT", ["^CNXIT", "ITBEES.NS"]),
        ("NIFTY MIDCAP 150", ["MID150BEES.NS", "^NSMIDCP"]),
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
        st.title(f"🛡️ FolioLyn — {exchange} Pre-Trade Risk, Optimization & Compliance Engine")
    with top_col2:
        if st.button("🏠 Home"):
            navigate_to("landing")
            st.rerun()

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

    # --- LIVE INDEX CHART SECTION ---
    st.subheader(f"Live Market Context: {current_cfg['name']}")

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

    col_tf, _ = st.columns([3, 1])
    with col_tf:
        selected_tf = st.segmented_control(
            "Timeframe",
            options=list(tf_options.keys()),
            default="6M",
            label_visibility="collapsed",
        )

    end_d = datetime.datetime.now()
    tf_info = tf_options.get(selected_tf, tf_options["6M"])
    start_d = datetime.datetime(end_d.year, 1, 1) if tf_info["days"] == "YTD" else end_d - datetime.timedelta(days=tf_info["days"])
    interval = "15m" if selected_tf == "1D" else "1d"

    bench_close_df = fetch_close_prices_cached(
        (current_cfg["symbol"],),
        start_str=start_d.strftime("%Y-%m-%d"),
        end_str=end_d.strftime("%Y-%m-%d"),
        interval=interval,
    )

    if not bench_close_df.empty:
        chart_series = bench_close_df.iloc[:, 0].dropna()
        chart_df = chart_series.reset_index()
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
            <div style="margin-top: -10px; margin-bottom: 10px;">
                <span style="font-size: 2.2rem; font-weight: 700; color: #202124;">{latest_price:,.2f}</span>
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
            line=dict(color=theme_color, width=2),
            fill="tonexty",
            fillcolor=fill_color,
            hovertemplate="%{x}<br><b>Price:</b> %{y:,.2f}<extra></extra>",
        ))

        fig.update_layout(
            height=230,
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
        st.warning("Market benchmark data temporarily unavailable.")

    # ==========================================================================
    # 0. TOP-LEVEL ENTITY, RISK PARAMETERS & WORKSPACE MODE SWITCH
    # ==========================================================================
    st.markdown("### 🏛️ Entity, Risk Parameters & Workspace")
    cfg_c1, cfg_c2, cfg_c3, cfg_c4 = st.columns([2.2, 1.3, 1.3, 1.4])
    with cfg_c1:
        entity_type = st.selectbox(
            "Entity Type",
            [
                "Boutique PMS (Principal Officer)",
                "Non-Individual SEBI RIA",
                "Individual SEBI RIA",
            ],
            key="top_entity_type",
        )
    with cfg_c2:
        confidence_level = st.selectbox(
            "VaR Confidence",
            [0.90, 0.95, 0.99],
            index=1,
            key="top_var_conf",
        )
    with cfg_c3:
        time_horizon_days = st.number_input(
            "Horizon (Days)",
            min_value=1,
            max_value=365 * 4,
            value=30,
            step=1,
            key="top_horizon_days",
        )
    with cfg_c4:
        target_return_pct = st.number_input(
            "Target / RFR (% p.a.)",
            min_value=-50.0,
            max_value=100.0,
            value=6.5 if exchange in ["NSE", "BSE"] else 4.5,
            step=0.5,
            key="top_target_return",
        )

    workspace_mode = st.radio(
        "Workspace",
        ["Single Client Audit", "Model Portfolio & Client Batch"],
        horizontal=True,
        key="workspace_mode_selector",
    )

    st.sidebar.header(f"1. Configuration ({exchange})")
    currency = st.sidebar.selectbox(
        "Denominated Currency",
        ["INR", "ZAR", "USD", "EUR", "GBP"],
        index=["INR", "ZAR", "USD", "EUR", "GBP"].index(current_cfg["default_curr"]),
    )
    initial_capital = st.sidebar.number_input(
        label=f"Initial Capital / Cash Reference ({currency})",
        min_value=1000.0,
        value=25000000.0 if currency == "INR" else 250000.0,
        step=100000.0 if currency == "INR" else 5000.0,
        format="%.2f",
    )
    uploaded_file = st.sidebar.file_uploader(f"Upload {exchange} Portfolio CSV", type=["csv"])

    rfr_dict = {"NSE": 0.065, "BSE": 0.065, "US": 0.045, "UK": 0.045, "EU": 0.030, "JSE": 0.0725}
    rfr_annual = rfr_dict.get(exchange, 0.05)

    # ==========================================================================
    # SECONDARY TABS
    # ==========================================================================
    st.markdown("---")
    sec_tab1, sec_tab2, sec_tab3 = st.tabs([
        "🧭 Stage 1–4: Rebalance, Mandate Gate & Audit",
        "📊 Market Screener & Index Comparison",
        "📉 Fee & Tax Optimization",
    ])

    with sec_tab2:
        st.subheader(f"{exchange} Market Screener, Index Comparison & Sector Leaders")
        sector_config = ALL_EXCHANGE_CONFIGS.get(exchange, ALL_EXCHANGE_CONFIGS.get("NSE", {}))

        timeframe = st.radio(
            "Choose period:",
            ["1 Month", "3 Months", "6 Months", "1 Year"],
            horizontal=True,
            key="sector_idx_tf",
        )

        timeframe_days_map = {
            "1 Month": 21,
            "3 Months": 63,
            "6 Months": 126,
            "1 Year": 252,
        }
        lookback_days = timeframe_days_map[timeframe]

        # --- INDEX COMPARISON SECTION (NO FILTER DROPDOWN — DIRECT MULTISELECT) ---
        st.markdown("### 🌐 Index Comparison (NSE & BSE Broad, Sectoral & Thematic)")
        selected_compare_indices = st.multiselect(
            "Select Indices to Compare",
            options=list(INDEX_CATALOG.keys()),
            default=["Nifty 50", "BSE SENSEX", "Nifty Bank", "Nifty IT", "Nifty Auto", "Nifty Pharma", "BSE BANKEX", "BSE India Defence"],
            key="idx_compare_multiselect",
        )

        @st.cache_data(ttl=900, show_spinner=False)
        def _compute_index_comparison_cached(selected_indices_tuple, timeframe_str, lb_days):
            e_dt = datetime.datetime.now()
            s_dt = e_dt - datetime.timedelta(days=400)
            s_str = s_dt.strftime("%Y-%m-%d")
            e_str = e_dt.strftime("%Y-%m-%d")
            prim_syms = tuple(INDEX_CATALOG[nm]["candidates"][0] for nm in selected_indices_tuple)
            c_df = fetch_close_prices_cached(prim_syms, start_str=s_str, end_str=e_str, interval="1d")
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
                    fig_idx_cmp.add_trace(go.Scatter(
                        x=curve_s.index, y=curve_s.values, mode="lines", name=nm
                    ))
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

        sector_returns, stock_returns_dict, stock_to_sector_map = _compute_sector_and_stock_returns_cached(
            exchange, json.dumps(sector_config, sort_keys=True), lookback_days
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
            st.plotly_chart(fig_top_sec, use_container_width=True)

        with col2:
            st.subheader(f"🔴 Worst Performing Sectors ({timeframe})")
            worst_sec_df = perf_df.tail(5).sort_values(by="Growth (%)", ascending=True)
            st.dataframe(worst_sec_df.style.format({"Growth (%)": "{:+.2f}%"}), use_container_width=True, hide_index=True)
            fig_worst_sec = px.bar(
                worst_sec_df, x="Growth (%)", y="Sector", orientation="h",
                title=f"Worst Sectors Growth - {timeframe}", color="Growth (%)", color_continuous_scale="Reds_r",
            )
            fig_worst_sec.update_layout(dragmode=False)
            st.plotly_chart(fig_worst_sec, use_container_width=True)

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
            st.plotly_chart(fig_top_stocks, use_container_width=True)

        with st_col2:
            st.markdown("### 📉 Top 10 Worst Performing Stocks")
            worst10_stocks = stock_perf_df.tail(10).sort_values(by="Return (%)", ascending=True).reset_index(drop=True)
            st.dataframe(worst10_stocks.style.format({"Return (%)": "{:+.2f}%"}), use_container_width=True, hide_index=True)
            fig_worst_stocks = px.bar(worst10_stocks, x="Return (%)", y="Ticker", color="Sector", orientation="h", title=f"Worst 10 Stocks - {timeframe}")
            fig_worst_stocks.update_layout(dragmode=False)
            st.plotly_chart(fig_worst_stocks, use_container_width=True)

        st.markdown("---")
        st.subheader("🔍 Detailed Sector Drill-Down")
        sector_choices = list(sector_config.keys())
        if sector_choices:
            default_sec_idx = sector_choices.index("Nifty IT") if "Nifty IT" in sector_choices else 0
            selected_drill_sector = st.selectbox(
                "Choose a Sector to Analyze:",
                options=sector_choices,
                index=default_sec_idx,
                key="detailed_sector_drilldown_select",
            )
            drill_raw_stocks = sector_config.get(selected_drill_sector, {}).get("stocks", [])
            drill_rows = []
            for raw_s in drill_raw_stocks:
                ns_s = ensure_ns_suffix(raw_s, "NSE") if exchange in ["NSE", "BSE"] else raw_s
                if ns_s in stock_returns_dict:
                    clean_s = re.sub(r"\.(NS|BO|L|JO|DE|PA|AS|MI|MC)$", "", ns_s)
                    drill_rows.append({
                        "Ticker": clean_s,
                        "Return (%)": float(stock_returns_dict[ns_s]),
                    })

            if drill_rows:
                drill_df = pd.DataFrame(drill_rows).sort_values(by="Return (%)", ascending=False).reset_index(drop=True)
                dd_col1, dd_col2 = st.columns([1.15, 1.85], gap="large")
                with dd_col1:
                    st.markdown(f"### Performance Breakdown: {selected_drill_sector} ({timeframe})")
                    st.dataframe(
                        drill_df.style.format({"Return (%)": "{:+.2f}%"}),
                        use_container_width=True,
                        hide_index=True,
                    )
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
                    fig_drill.update_layout(
                        dragmode=False,
                        yaxis_title="Ticker",
                        xaxis_title="Return (%)",
                    )
                    st.plotly_chart(fig_drill, use_container_width=True, config=CHART_CONFIG)
            else:
                st.info(f"No return data available for constituents of {selected_drill_sector} in the selected period.")

    with sec_tab3:
        st.subheader("📉 Strategy Fee, Cash & Execution Drag Calculator")
        is_pms_role = "PMS" in entity_type
        d1, d2, d3 = st.columns(3)
        with d1:
            horizon_years = st.number_input("Investment Horizon (Years)", min_value=1, max_value=30, value=10, step=1, key="wd_horizon")
        with d2:
            expected_cagr = st.number_input("Expected Gross CAGR (%)", min_value=1.0, max_value=30.0, value=14.0, step=0.5, key="wd_cagr") / 100.0
        with d3:
            expense_diff = st.number_input("Annual Fee + Friction Drag (% p.a.)" if is_pms_role else "Expense Ratio Diff (% p.a.)", min_value=0.1, max_value=5.0, value=1.75 if is_pms_role else 1.0, step=0.1, key="wd_diff") / 100.0

        net_cagr = max(expected_cagr - expense_diff, -0.99)
        yrs = np.arange(0, int(horizon_years) + 1)
        net_w = initial_capital * ((1.0 + net_cagr) ** yrs)
        gross_w = initial_capital * ((1.0 + expected_cagr) ** yrs)
        drag_val = float(gross_w[-1] - net_w[-1])
        drag_pct = (drag_val / float(gross_w[-1]) * 100.0) if gross_w[-1] else 0.0

        dm1, dm2, dm3 = st.columns(3)
        dm1.metric("Net-of-Fee / Friction Value", f"{currency} {net_w[-1]:,.2f}")
        dm2.metric("Gross Strategy Potential", f"{currency} {gross_w[-1]:,.2f}")
        dm3.metric("Total Compounded Drag", f"{currency} {drag_val:,.2f}", delta=f"-{drag_pct:.1f}% drag", delta_color="inverse")
        st.line_chart(pd.DataFrame({"Year": yrs, "Net of Fee & Friction": net_w, "Gross Strategy Trajectory": gross_w}).set_index("Year"))

        st.markdown("---")
        st.subheader("🛡️ Tax Liabilities & Optimization (India)")
        if exchange not in ["NSE", "BSE"]:
            st.info("ℹ️ Tax audit optimization is currently available for NSE / BSE workspaces.")
        else:
            tax_cost_missing = False
            base_tax_df = pd.DataFrame([
                {"Instrument": "HDFCBANK", "Avg_Cost": 1520.0, "Qty": 100, "Holding_Days": 420},
                {"Instrument": "INFY", "Avg_Cost": 1480.0, "Qty": 120, "Holding_Days": 180},
                {"Instrument": "TATASTEEL", "Avg_Cost": 165.0, "Qty": 500, "Holding_Days": 90},
            ])
            if uploaded_file is not None:
                parsed_for_tax, has_cost_col = parse_uploaded_portfolio(uploaded_file, exchange, is_demo=st.session_state["use_demo"])
                if not parsed_for_tax.empty:
                    if not has_cost_col or parsed_for_tax["Cost Price"].isna().all():
                        tax_cost_missing = True
                    else:
                        detected_days = parsed_for_tax["Holding_Days"].fillna(int(time_horizon_days)) if "Holding_Days" in parsed_for_tax.columns else int(time_horizon_days)
                        base_tax_df = pd.DataFrame({
                            "Instrument": parsed_for_tax["Ticker"],
                            "Avg_Cost": parsed_for_tax["Cost Price"],
                            "Qty": parsed_for_tax["Quantity"].clip(lower=1),
                            "Holding_Days": detected_days,
                        })

            if tax_cost_missing:
                st.error("❌ Cost cannot be read: Average Cost Price is missing in the uploaded CSV. Capital gains tax liabilities cannot be calculated without cost basis.")
            else:
                edited_tax_df = st.data_editor(base_tax_df, num_rows="dynamic", use_container_width=True, hide_index=True, key="tax_editor_tab")
                if not edited_tax_df.empty:
                    valid_cost_series = pd.to_numeric(edited_tax_df["Avg_Cost"], errors="coerce")
                    if valid_cost_series.isna().any() or (valid_cost_series <= 0).any():
                        st.error("❌ Cost cannot be read: One or more rows have missing or zero Average Cost.")
                    else:
                        tax_yf = tuple(ensure_ns_suffix(t, "NSE") for t in edited_tax_df["Instrument"] if str(t).strip())
                        if tax_yf:
                            lp_cdf = fetch_close_prices_cached(tax_yf, period="5d", interval="1d")
                            lp_series = lp_cdf.iloc[-1] if not lp_cdf.empty else pd.Series(dtype=float)
                            edited_tax_df["Live Price"] = [float(lp_series.get(ensure_ns_suffix(t, "NSE"), np.nan)) for t in edited_tax_df["Instrument"]]
                            edited_tax_df["P&L"] = (edited_tax_df["Live Price"] - valid_cost_series) * edited_tax_df["Qty"]
                            edited_tax_df["Tax_Category"] = np.where(edited_tax_df["Holding_Days"] >= 365, "LTCG", "STCG")
                            edited_tax_df["Tax_Liability"] = np.where(edited_tax_df["Tax_Category"] == "LTCG", np.maximum(0.0, edited_tax_df["P&L"]) * 0.125, np.maximum(0.0, edited_tax_df["P&L"]) * 0.20)
                            tot_pnl = float(edited_tax_df["P&L"].sum())
                            tot_tax = float(edited_tax_df["Tax_Liability"].sum())
                            tx1, tx2, tx3 = st.columns(3)
                            tx1.metric("Total P&L", f"{currency} {tot_pnl:,.2f}")
                            tx2.metric("Estimated Tax Liability", "N/A" if tot_pnl <= 0 else f"{currency} {tot_tax:,.2f}")
                            tx3.metric("Effective Tax Share", "N/A" if tot_pnl <= 0 else f"{(tot_tax / tot_pnl) * 100:.2f}%")
                            st.dataframe(edited_tax_df, use_container_width=True, hide_index=True)

    # ==========================================================================
    # MAIN WORKFLOW TAB: STAGE 1 -> STAGE 2 -> STAGE 3 -> STAGE 4
    # ==========================================================================
    with sec_tab1:
        st.markdown("## Stage 1: Portfolio & Mandate")

        lim_c1, lim_c2, lim_c3, lim_c4 = st.columns(4)
        with lim_c1:
            vol_cap_pct = st.number_input("Max Volatility (% p.a.)", min_value=5.0, max_value=80.0, value=25.0, step=1.0, key="lim_vol_cap")
        with lim_c2:
            cvar_cap_pct = st.number_input("Max CVaR (% Horizon)", min_value=1.0, max_value=60.0, value=18.0, step=1.0, key="lim_cvar_cap")
        with lim_c3:
            stock_cap_pct = st.number_input("Max Single-Stock Wt (%)", min_value=2.0, max_value=100.0, value=15.0, step=1.0, key="lim_stock_cap")
        with lim_c4:
            sector_cap_pct = st.number_input("Max Sector Wt (%)", min_value=5.0, max_value=100.0, value=45.0, step=1.0, key="lim_sector_cap")

        mandate_limits = {
            "vol_cap": float(vol_cap_pct),
            "cvar_cap": float(cvar_cap_pct),
            "stock_cap": float(stock_cap_pct),
            "sector_cap": float(sector_cap_pct),
        }

        exchange_suggestions = sorted({
            stk.split(".")[0].upper()
            for sec_data in sector_config.values()
            for stk in sec_data.get("stocks", [])
        })

        # ======================================================================
        # WORKSPACE MODE A: SINGLE CLIENT AUDIT
        # ======================================================================
        if workspace_mode == "Single Client Audit":
            if uploaded_file is not None:
                init_holdings, _ = parse_uploaded_portfolio(uploaded_file, exchange, is_demo=st.session_state["use_demo"])
                if init_holdings.empty:
                    init_holdings = pd.DataFrame({"Ticker": ["HDFCBANK", "INFY", "RELIANCE"], "Quantity": [100, 120, 80], "Cost Price": [1500.0, 1450.0, 2600.0]})
            else:
                init_holdings = pd.DataFrame({
                    "Ticker": ["FEDERALBNK", "IDFCFIRSTB", "NCC", "JSWENERGY", "TATASTEEL"],
                    "Quantity": [1000, 2000, 1500, 800, 1200],
                    "Cost Price": [160.0, 80.0, 210.0, 520.0, 155.0],
                })

            s1_raw_tickers = [str(t).strip().upper() for t in init_holdings["Ticker"] if str(t).strip()]
            s1_yf_syms = resolve_yf_tickers(s1_raw_tickers, current_cfg)
            s1_live_map = {}
            if s1_yf_syms:
                _end_s1 = datetime.datetime.now()
                _start_s1 = _end_s1 - datetime.timedelta(days=365 * 3)
                lp_s1_close = fetch_close_prices_cached(
                    tuple(s1_yf_syms),
                    start_str=_start_s1.strftime("%Y-%m-%d"),
                    end_str=_end_s1.strftime("%Y-%m-%d"),
                    interval="1d",
                )
                if not lp_s1_close.empty:
                    last_s1 = lp_s1_close.iloc[-1]
                    for bt, yt in zip(s1_raw_tickers, s1_yf_syms):
                        if yt in last_s1.index and pd.notna(last_s1[yt]):
                            s1_live_map[bt] = round(float(last_s1[yt]), 2)

            init_holdings_with_live = init_holdings.copy()
            init_holdings_with_live["Live Price"] = [
                s1_live_map.get(str(t).strip().upper(), np.nan) for t in init_holdings_with_live["Ticker"]
            ]

            sc_col1, sc_col2 = st.columns([3, 1.3])
            with sc_col1:
                st.caption(f"Edit client holdings (Ticker, Quantity, Cost Price) directly below — Live Price ({currency}) shown alongside:")
                client_holdings_df = st.data_editor(
                    init_holdings_with_live,
                    num_rows="dynamic",
                    use_container_width=True,
                    hide_index=True,
                    disabled=["Live Price"],
                    key="single_client_holdings_editor",
                )
            with sc_col2:
                client_cash = st.number_input(f"Client Cash Balance ({currency})", min_value=0.0, value=float(initial_capital) * 0.10, step=50000.0 if currency == "INR" else 1000.0, key="single_client_cash")
                client_profile_tag = st.selectbox("Client Risk Profile", ["Conservative", "Moderate", "Aggressive"], index=1, key="single_client_profile")
                client_id_tag = st.text_input("Client ID / PAN Mask", value="CLIENT-001 (XXXX9876X)", key="single_client_id")

            # ------------------------------------------------------------------
            # STAGE 2: PROPOSED REBALANCE (SINGLE CLIENT)
            # ------------------------------------------------------------------
            st.markdown("---")
            st.markdown("## Stage 2: Proposed Rebalance")
            r2_c1, r2_c2 = st.columns(2)
            with r2_c1:
                cash_flow_sim = st.number_input(f"Simulate Cash Inflow (+) / Outflow (-) ({currency})", value=0.0, step=50000.0 if currency == "INR" else 1000.0, key="sc_cash_flow")
            with r2_c2:
                friction_bps = st.slider("Est. Friction Cost (bps on traded notional)", min_value=0, max_value=100, value=15, step=5, key="sc_friction_bps")

            st.markdown("#### ➕ Add New Stock(s) to Pre-Trade Rebalance")
            if "sc_added_tickers_list" not in st.session_state:
                st.session_state["sc_added_tickers_list"] = []

            add_c1, add_c2, add_c3, add_c4 = st.columns([2.0, 2.0, 1.3, 1.1])
            with add_c1:
                picked_from_list = st.multiselect(
                    "Pick from Exchange Universe",
                    options=exchange_suggestions,
                    default=[t for t in st.session_state["sc_added_tickers_list"] if t in exchange_suggestions],
                    placeholder="Select stocks (e.g. TCS, INFY)...",
                    key="sc_pick_universe",
                )
            with add_c2:
                custom_tickers_raw = st.text_input(
                    "Or Type Custom Ticker(s) (comma-separated)",
                    value="",
                    placeholder="e.g. ZOMATO, TRENT, BEL",
                    key="sc_added_stocks",
                ).strip().upper()
            with add_c3:
                default_added_wt = st.number_input(
                    "Initial Target Wt (%)",
                    min_value=0.0,
                    max_value=100.0,
                    value=10.0,
                    step=1.0,
                    key="sc_default_added_wt",
                )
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

            existing_tickers = []
            for t in client_holdings_df["Ticker"]:
                tu = str(t).strip().upper().replace(".NS", "").replace(".BO", "")
                if tu and tu != "NAN" and tu not in existing_tickers:
                    existing_tickers.append(tu)

            filtered_added = [pu for pu in combined_added if pu not in existing_tickers]
            st.session_state["sc_added_tickers_list"] = filtered_added

            clean_tickers = existing_tickers + filtered_added

            if not clean_tickers:
                st.warning("Add at least one valid stock ticker in Stage 1 or Stage 2 to compute risk and pre-trade diffs.")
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
                st.warning(f"Could not fetch market data for: {', '.join(missing_tickers)}. Showing available holdings.")
            if not valid_pairs:
                st.error("Unable to fetch market prices for the specified tickers. Please check ticker symbols or retry.")
                st.stop()

            valid_yf_ordered = [yt for _, yt in valid_pairs]
            valid_bt_ordered = [bt for bt, _ in valid_pairs]
            price_matrix_valid = p_df[valid_yf_ordered]
            ret_matrix = price_matrix_valid.pct_change().dropna()

            # Portfolio Optimizer Presets (erk.weight_ew, erk.weight_gmv, erk.msr, erk.weight_erc)
            st.markdown("#### ⚙️ Portfolio Optimizer Presets (Auto-Fill Target Weights)")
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
                if st.button("🛡️ Global Min Variance (GMV)", use_container_width=True, key="sc_opt_gmv"):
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

            qty_map = {}
            cost_val_sum_map = {}
            days_map = {}
            has_holding_days_col = "Holding_Days" in client_holdings_df.columns
            for _, r in client_holdings_df.iterrows():
                bt = str(r.get("Ticker", "")).strip().upper().replace(".NS", "").replace(".BO", "")
                if bt:
                    q_row = float(r.get("Quantity", 0.0) or 0.0)
                    c_row = pd.to_numeric(r.get("Cost Price", np.nan), errors="coerce")
                    qty_map[bt] = qty_map.get(bt, 0.0) + q_row
                    if pd.notna(c_row) and c_row > 0 and q_row > 0:
                        cost_val_sum_map[bt] = cost_val_sum_map.get(bt, 0.0) + (float(c_row) * q_row)
                    if has_holding_days_col and pd.notna(r.get("Holding_Days", np.nan)):
                        days_map[bt] = int(float(r.get("Holding_Days")))

            avg_cost_map = {
                bt: (cost_val_sum_map[bt] / qty_map[bt]) if (bt in cost_val_sum_map and qty_map.get(bt, 0.0) > 0) else np.nan
                for bt in valid_bt_ordered
            }

            current_vals = np.array([qty_map.get(bt, 0.0) * float(p_df[yt].iloc[-1]) for bt, yt in valid_pairs], dtype=float)
            total_curr_equity = float(current_vals.sum())
            total_curr_nav = total_curr_equity + float(client_cash)
            curr_wts = (current_vals / total_curr_nav) if total_curr_equity > 0 else np.zeros(len(valid_pairs))
            st.write(f"Capital Invested: INR {total_curr_equity}")

            st.write("**Adjust Target Weights (%) for Existing Holdings & Any Newly Added Stocks:**")
            tw_cols = st.columns(min(len(valid_pairs), 5))
            raw_target_pcts = []
            rem_existing_count = max(sum(1 for bt, _ in valid_pairs if bt not in filtered_added), 1)
            added_total_pct = sum(float(default_added_wt) for bt, _ in valid_pairs if bt in filtered_added)
            rem_pool_pct = max(0.0, 100.0 - min(added_total_pct, 95.0))
            default_ex_wt = rem_pool_pct / rem_existing_count

            for idx, (bt, _) in enumerate(valid_pairs):
                with tw_cols[idx % len(tw_cols)]:
                    is_added = bt in filtered_added
                    if f"sc_tw_{bt}" not in st.session_state:
                        st.session_state[f"sc_tw_{bt}"] = float(default_added_wt) if is_added else round(default_ex_wt, 2)
                    lbl = f"Target %: {bt} (NEW)" if is_added else f"Target %: {bt}"
                    val_pct = st.number_input(lbl, min_value=0.0, max_value=100.0, step=1.0, key=f"sc_tw_{bt}")
                    raw_target_pcts.append(float(val_pct))

            active_opt_code = st.session_state.get("sc_active_optimizer")
            if active_opt_code:
                last_opt_w = st.session_state.get("sc_last_opt_weights", {})
                is_exact_match = (
                    set(last_opt_w.keys()) == set(valid_bt_ordered)
                    and all(abs(last_opt_w[bt] - raw_target_pcts[i]) < 0.02 for i, bt in enumerate(valid_bt_ordered))
                )
                opt_full_name = OPTIMIZER_LABELS.get(active_opt_code, active_opt_code)
                if is_exact_match:
                    st.markdown(
                        f"""<div class="opt-badge">
                            📌 Active Optimizer Results: <b>{opt_full_name}</b> — Target weights and rebalance figures below reflect the <b>{active_opt_code}</b> optimization.
                        </div>""",
                        unsafe_allow_html=True,
                    )
                else:
                    st.markdown(
                        f"""<div class="opt-badge" style="border-left-color: #F59E0B;">
                            ✏️ Active Allocation: <b>Custom / Manual</b> (started from <b>{opt_full_name}</b> preset)
                        </div>""",
                        unsafe_allow_html=True,
                    )
            else:
                st.markdown(
                    """<div class="opt-badge" style="border-left-color: #38BDF8;">
                        🧭 Active Allocation: <b>Manual / Custom Target Weights</b> (click an optimizer preset above to auto-fill)
                    </div>""",
                    unsafe_allow_html=True,
                )

            post_nav = max(total_curr_nav + float(cash_flow_sim), 1.0)
            sum_tw = sum(raw_target_pcts)
            if sum_tw > 0:
                prop_wts = np.array([x / sum_tw for x in raw_target_pcts], dtype=float) * (min(sum_tw, 100.0) / 100.0)
            else:
                prop_wts = np.zeros(len(valid_pairs), dtype=float)

            diff_wts = prop_wts - curr_wts
            curr_val_per_asset = curr_wts * total_curr_nav
            prop_val_per_asset = prop_wts * post_nav
            trade_notional_per_asset = prop_val_per_asset - curr_val_per_asset
            friction_rate = friction_bps / 10000.0

            actions_list = [
                "EXIT / SELL" if (prop_wts[i] <= 1e-6 and curr_wts[i] > 1e-6)
                else ("NEW / BUY" if (curr_wts[i] <= 1e-6 and prop_wts[i] > 1e-6)
                else ("BUY" if trade_notional_per_asset[i] > 1.0 else ("SELL" if trade_notional_per_asset[i] < -1.0 else "HOLD")))
                for i in range(len(valid_pairs))
            ]

            has_any_sell_sc = any("SELL" in act for act in actions_list)
            if "sc_per_stock_tax_map" not in st.session_state:
                st.session_state["sc_per_stock_tax_map"] = {}
            if "sc_last_bulk_tax_regime" not in st.session_state:
                st.session_state["sc_last_bulk_tax_regime"] = "LTCG (12.5%)"

            if has_any_sell_sc:
                tx_tog_c1, tx_tog_c2 = st.columns([2.0, 2.0])
                with tx_tog_c1:
                    sc_bulk_tax_regime = st.radio(
                        "Set All Sellable Stocks at Once (Bulk Tax Regime)",
                        options=["LTCG (12.5%)", "STCG (20%)"],
                        index=0 if st.session_state["sc_last_bulk_tax_regime"] == "LTCG (12.5%)" else 1,
                        horizontal=True,
                        key="sc_whatif_tax_regime",
                    )
                with tx_tog_c2:
                    st.caption("Use the radio button to switch all sellable stocks at once, or change the **Tax Regime** dropdown on individual SELL rows in the table below.")

                if sc_bulk_tax_regime != st.session_state["sc_last_bulk_tax_regime"]:
                    st.session_state["sc_last_bulk_tax_regime"] = sc_bulk_tax_regime
                    for i_s, (bt_s, _) in enumerate(valid_pairs):
                        if "SELL" in actions_list[i_s]:
                            st.session_state["sc_per_stock_tax_map"][bt_s] = sc_bulk_tax_regime
            else:
                sc_bulk_tax_regime = st.session_state["sc_last_bulk_tax_regime"]

            for i, (bt, _) in enumerate(valid_pairs):
                if "SELL" in actions_list[i]:
                    if bt not in st.session_state["sc_per_stock_tax_map"] or st.session_state["sc_per_stock_tax_map"][bt] not in ["LTCG (12.5%)", "STCG (20%)"]:
                        if bt in days_map:
                            st.session_state["sc_per_stock_tax_map"][bt] = "STCG (20%)" if days_map[bt] < 365 else "LTCG (12.5%)"
                        else:
                            st.session_state["sc_per_stock_tax_map"][bt] = sc_bulk_tax_regime
                else:
                    st.session_state["sc_per_stock_tax_map"][bt] = "N/A"

            row_regimes_initial = [st.session_state["sc_per_stock_tax_map"][bt] for bt in valid_bt_ordered]

            def compute_sc_tax_columns(regimes_seq):
                amts = []
                strs = []
                for idx_r, (bt_r, yt_r) in enumerate(valid_pairs):
                    lp_r = float(p_df[yt_r].iloc[-1])
                    cq_r = qty_map.get(bt_r, 0.0)
                    pq_r = (prop_val_per_asset[idx_r] / lp_r) if lp_r > 0 else 0.0
                    reg_r = regimes_seq[idx_r]
                    if "SELL" not in actions_list[idx_r] or reg_r not in ["LTCG (12.5%)", "STCG (20%)"]:
                        amts.append(np.nan)
                        strs.append("N/A")
                    else:
                        t_amt, t_disp = calculate_sell_tax_for_row(
                            actions_list[idx_r], lp_r, avg_cost_map.get(bt_r, np.nan), cq_r, pq_r, reg_r
                        )
                        amts.append(t_amt)
                        strs.append(f"{currency} {t_disp}" if pd.notna(t_amt) and t_amt > 0 else t_disp)
                return amts, strs

            row_tax_amts, row_tax_strs = compute_sc_tax_columns(row_regimes_initial)

            unified_blotter_df = pd.DataFrame({
                "Ticker": valid_bt_ordered,
                "Sector": [ticker_to_sector.get(bt, "Other") for bt in valid_bt_ordered],
                "Live Price": [f"{currency} {float(p_df[yt].iloc[-1]):,.2f}" for _, yt in valid_pairs],
                "Current Wt": [f"{w * 100.0:.2f}%" for w in curr_wts],
                "Proposed Wt": [f"{w * 100.0:.2f}%" for w in prop_wts],
                "Delta Wt": [f"{w * 100.0:+.2f}%" for w in diff_wts],
                "Current Val": [f"{currency} {v:,.2f}" for v in curr_val_per_asset],
                "Proposed Val": [f"{currency} {v:,.2f}" for v in prop_val_per_asset],
                "Action": actions_list,
                "Trade Notional": [f"{currency} {abs(v):,.2f}" for v in trade_notional_per_asset],
                "Est. Friction": [f"{currency} {abs(v) * friction_rate:,.2f}" for v in trade_notional_per_asset],
                "Tax Regime": row_regimes_initial,
                "What-If Tax": row_tax_strs,
            })

            st.write("**Pre-Trade vs. Post-Trade Allocation, Order Diff & What-If Tax Table**")
            read_only_cols = [c for c in unified_blotter_df.columns if c != "Tax Regime"]
            edited_blotter_df = st.data_editor(
                unified_blotter_df,
                use_container_width=True,
                hide_index=True,
                disabled=read_only_cols,
                column_config={
                    "Tax Regime": st.column_config.SelectboxColumn(
                        "Tax Regime",
                        help="Select LTCG (12.5%) or STCG (20%) for each sellable stock",
                        options=["LTCG (12.5%)", "STCG (20%)", "N/A"],
                        required=True,
                    ),
                },
                key="sc_unified_blotter_editor",
            )

            updated_regimes = []
            regime_changed = False
            for idx_e, bt_e in enumerate(valid_bt_ordered):
                chosen_r = str(edited_blotter_df["Tax Regime"].iloc[idx_e])
                if "SELL" not in actions_list[idx_e]:
                    chosen_r = "N/A"
                elif chosen_r not in ["LTCG (12.5%)", "STCG (20%)"]:
                    chosen_r = sc_bulk_tax_regime
                if st.session_state["sc_per_stock_tax_map"].get(bt_e) != chosen_r:
                    st.session_state["sc_per_stock_tax_map"][bt_e] = chosen_r
                    regime_changed = True
                updated_regimes.append(chosen_r)

            if regime_changed:
                st.rerun()

            row_tax_amts, row_tax_strs = compute_sc_tax_columns(updated_regimes)
            total_sc_tax_impact = float(np.nansum(row_tax_amts)) if has_any_sell_sc else 0.0

            active_sell_regimes = {updated_regimes[i] for i in range(len(valid_pairs)) if "SELL" in actions_list[i]}
            if len(active_sell_regimes) > 1:
                sc_tax_summary_label = "Mixed LTCG / STCG"
            elif len(active_sell_regimes) == 1:
                sc_tax_summary_label = next(iter(active_sell_regimes))
            else:
                sc_tax_summary_label = sc_bulk_tax_regime

            clean_cid_sc = client_id_tag.split("(")[0].strip() or "CLIENT-001"
            sc_exec_csv_df = build_broker_execution_csv_df(
                client_id=clean_cid_sc,
                exchange=exchange,
                tickers=valid_bt_ordered,
                live_prices=[float(p_df[yt].iloc[-1]) for _, yt in valid_pairs],
                curr_qtys=[qty_map.get(bt, 0.0) for bt in valid_bt_ordered],
                prop_vals=prop_val_per_asset,
                friction_rate=friction_rate,
                starting_cash=float(client_cash),
                cash_flow_delta=float(cash_flow_sim),
            )
            st.download_button(
                label="📥 Export Broker Trade Execution CSV",
                data=sc_exec_csv_df.to_csv(index=False).encode("utf-8"),
                file_name=f"FolioLyn_Trade_Execution_{clean_cid_sc}_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
                mime="text/csv",
                key="sc_download_exec_csv",
            )

            # ------------------------------------------------------------------
            # STAGE 3: PRE-TRADE DIFF, BENCHMARK GRAPH, QUANT METRICS & MONTE CARLO
            # ------------------------------------------------------------------
            st.markdown("---")
            st.markdown("## Stage 3: Pre-Trade Diff, Benchmark Comparison & Risk / Monte Carlo")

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

            default_b_ret, _ = fetch_benchmark_return_series(
                "Nifty 50" if exchange == "NSE" else ("BSE SENSEX" if exchange == "BSE" else current_cfg["name"]),
                ret_matrix.index[0].strftime("%Y-%m-%d"),
                ret_matrix.index[-1].strftime("%Y-%m-%d"),
            )
            _, beta_val = compute_annualized_alpha(post_port_ret, default_b_ret, rfr_annual=rfr_annual)

            pre_max_stock = float(curr_wts.max() * 100.0) if len(curr_wts) else 0.0
            post_max_stock = float(prop_wts.max() * 100.0) if len(prop_wts) else 0.0

            sec_series_curr = pd.Series(curr_wts, index=[ticker_to_sector.get(bt, "Other") for bt in valid_bt_ordered])
            sec_series_prop = pd.Series(prop_wts, index=[ticker_to_sector.get(bt, "Other") for bt in valid_bt_ordered])
            pre_max_sec = float(sec_series_curr.groupby(level=0).sum().max() * 100.0) if not sec_series_curr.empty else 0.0
            post_max_sec = float(sec_series_prop.groupby(level=0).sum().max() * 100.0) if not sec_series_prop.empty else 0.0

            total_turnover_amt = float(np.abs(trade_notional_per_asset).sum())
            turnover_pct = (total_turnover_amt / post_nav * 100.0) if post_nav > 0 else 0.0
            total_friction_amt = float((np.abs(trade_notional_per_asset) * friction_rate).sum())

            bm_eval_sc = render_risk_diversification_and_mc_section(
                prefix_key="sc",
                currency=currency,
                time_horizon_days=time_horizon_days,
                confidence_level=confidence_level,
                pre_metrics=pre_metrics,
                post_metrics=post_metrics,
                pre_div=pre_div,
                post_div=post_div,
                pre_port_ret=pre_port_ret,
                post_port_ret=post_port_ret,
                default_benchmark_name=current_cfg["name"],
                default_b_ret=default_b_ret,
                rfr_annual=rfr_annual,
                price_matrix_valid=price_matrix_valid,
                prop_wts=prop_wts,
                post_nav=post_nav,
                turnover_pct=turnover_pct,
                total_friction_amt=total_friction_amt,
                beta_val=beta_val,
                pre_max_stock=pre_max_stock,
                post_max_stock=post_max_stock,
                pre_max_sec=pre_max_sec,
                post_max_sec=post_max_sec,
                tax_impact_amt=total_sc_tax_impact if has_any_sell_sc else np.nan,
                tax_regime_label=sc_tax_summary_label,
            )

            # ------------------------------------------------------------------
            # STAGE 4: COMPLIANCE ARCHITECTURE, RATIONALE & AUDIT EXPORT
            # ------------------------------------------------------------------
            st.markdown("---")
            st.markdown("## Stage 4: Compliance Engine, Rationale & Audit Export")

            rationale_input = st.text_area(
                "Investment & Suitability Rationale (why this stock/weight change fits the client mandate, horizon & risk profile)",
                value="",
                placeholder="Document suitability reasoning, drawdown tolerance alignment, sector/issuer concentration rationale, and fee/friction justification...",
                key="sc_rationale_text",
            )

            gate_res = evaluate_mandate_gate(
                post_vol_pct=post_metrics["ann_vol"],
                post_cvar_pct=post_metrics["hist_cvar"],
                max_stock_wt_pct=post_max_stock,
                max_sector_wt_pct=post_max_sec,
                vol_cap_pct=vol_cap_pct,
                cvar_cap_pct=cvar_cap_pct,
                stock_cap_pct=stock_cap_pct,
                sector_cap_pct=sector_cap_pct,
                rationale_text=rationale_input,
                turnover_pct=turnover_pct,
            )

            strip_cls = "gate-pass" if gate_res["status"] == "Pass" else ("gate-warn" if gate_res["status"] == "Warning" else "gate-breach")
            badge_icon = "🟢 COMPLIANT (PASS)" if gate_res["status"] == "Pass" else ("🟡 WARNING" if gate_res["status"] == "Warning" else "🔴 BREACHED")
            issues_txt = " | ".join(gate_res["breaches"] + gate_res["warnings"]) if (gate_res["breaches"] or gate_res["warnings"]) else "All volatility, tail risk, single-stock, sector & turnover guardrails pass."
            rat_flag = "Logged" if not gate_res["missing_rationale"] else "Missing Rationale"

            st.markdown(
                f"""<div class="gate-strip {strip_cls}">
                    <b>Compliance Engine Verdict: {badge_icon}</b> &nbsp;•&nbsp; <b>Breaches:</b> {len(gate_res['breaches'])} &nbsp;•&nbsp; <b>Warnings:</b> {len(gate_res['warnings'])} &nbsp;•&nbsp; <b>Suitability Log:</b> {rat_flag}<br/>
                    <span>{issues_txt}</span>
                </div>""",
                unsafe_allow_html=True,
            )

            checks_sorted = gate_res["checks_df"].copy()
            status_rank = {"BREACHED": 0, "WARNING": 1, "PASS": 2}
            checks_sorted["_rank"] = checks_sorted["Status"].map(status_rank).fillna(3)
            checks_sorted = checks_sorted.sort_values(by=["_rank", "Category"]).drop(columns=["_rank"])

            breached_rows = checks_sorted[checks_sorted["Status"] == "BREACHED"]
            warned_rows = checks_sorted[checks_sorted["Status"] == "WARNING"]
            passed_rows = checks_sorted[checks_sorted["Status"] == "PASS"]

            ca1, ca2, ca3 = st.columns(3)
            ca1.metric("🔴 Breached Controls", f"{len(breached_rows)}")
            ca2.metric("🟡 Warning Controls", f"{len(warned_rows)}")
            ca3.metric("🟢 Passed Controls", f"{len(passed_rows)}")

            st.dataframe(checks_sorted, use_container_width=True, hide_index=True)

            audit_ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            diff_summary_payload = {
                "turnover_pct": turnover_pct,
                "friction_cost": total_friction_amt,
                "tax_impact": total_sc_tax_impact,
                "alpha_pct": bm_eval_sc["post_alpha_pct"],
                "benchmark_name": bm_eval_sc["selected_benchmark"],
                "pre_vol": pre_metrics["ann_vol"],
                "post_vol": post_metrics["ann_vol"],
                "pre_cvar": pre_metrics["hist_cvar"],
                "post_cvar": post_metrics["hist_cvar"],
                "pre_max_stock": pre_max_stock,
                "post_max_stock": post_max_stock,
                "pre_max_sector": pre_max_sec,
                "post_max_sector": post_max_sec,
            }
            pdf_packet = build_audit_packet_pdf(
                entity_type=entity_type,
                workspace_mode=workspace_mode,
                exchange=exchange,
                currency=currency,
                client_label=f"{client_id_tag} ({client_profile_tag})",
                reg_no="SEBI-REG-AUDIT",
                officer_or_advisor=entity_type,
                mandate_limits=mandate_limits,
                diff_summary=diff_summary_payload,
                gate_result=gate_res,
                rationale_text=rationale_input,
                timestamp=audit_ts,
            )
            st.download_button(
                label="📥 Export Timestamped Audit & Suitability Report (PDF)",
                data=pdf_packet,
                file_name=f"FolioLyn_Audit_{client_id_tag.replace(' ', '_')}_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf",
                mime="application/pdf",
                type="primary",
            )

        # ======================================================================
        # WORKSPACE MODE B: MODEL PORTFOLIO & CLIENT BATCH
        # ======================================================================
        else:
            st.caption("Define Model Target Weights, add stocks to the batch rebalance, and upload/edit a multi-client batch CSV/table.")

            if "batch_model_df_state" not in st.session_state:
                st.session_state["batch_model_df_state"] = pd.DataFrame([
                    {"Ticker": "HDFCBANK", "Target_Weight_Pct": 35.0},
                    {"Ticker": "INFY", "Target_Weight_Pct": 35.0},
                    {"Ticker": "RELIANCE", "Target_Weight_Pct": 30.0},
                ]) if current_cfg.get("default_curr") == "INR" else pd.DataFrame([
                    {"Ticker": "AAPL", "Target_Weight_Pct": 40.0},
                    {"Ticker": "MSFT", "Target_Weight_Pct": 35.0},
                    {"Ticker": "JPM", "Target_Weight_Pct": 25.0},
                ])

            b_col1, b_col2 = st.columns([1.4, 2.2])
            with b_col1:
                st.write("**Model Target Weights (%)**")
                model_target_df = st.data_editor(
                    st.session_state["batch_model_df_state"],
                    num_rows="dynamic",
                    use_container_width=True,
                    hide_index=True,
                    key="batch_model_targets",
                )
            with b_col2:
                st.write("**Client Batch (Upload CSV or Edit Rows)**")
                batch_csv = st.file_uploader("Upload Client Batch CSV", type=["csv"], key="batch_csv_uploader")
                if batch_csv is not None:
                    try:
                        batch_df = pd.read_csv(batch_csv)
                    except Exception as e:
                        st.warning(f"Could not read batch CSV ({e}). Using sample batch.")
                        batch_df = get_default_batch_df(current_cfg)
                else:
                    batch_df = get_default_batch_df(current_cfg)
                edited_batch_df = st.data_editor(batch_df, num_rows="dynamic", use_container_width=True, hide_index=True, key="batch_clients_editor")

            st.markdown("---")
            st.markdown("## Stage 2: Proposed Rebalance (Batch Model Application)")
            b2_c1, b2_c2, b2_c3 = st.columns(3)
            with b2_c1:
                deploy_cash = st.checkbox("Deploy Client Cash into Model Targets", value=True, key="batch_deploy_cash")
            with b2_c2:
                batch_friction_bps = st.slider("Est. Friction Cost (bps)", min_value=0, max_value=100, value=15, step=5, key="batch_friction_bps")
            with b2_c3:
                override_limits_per_client = st.checkbox("Use Per-Client Mandate Caps if Provided", value=True, key="batch_per_client_caps")

            st.markdown("#### ➕ Add New Stock(s) to Batch Model Rebalance")
            if "batch_added_tickers_list" not in st.session_state:
                st.session_state["batch_added_tickers_list"] = []

            b_add1, b_add2, b_add3, b_add4 = st.columns([2.0, 2.0, 1.3, 1.1])
            with b_add1:
                b_picked_universe = st.multiselect(
                    "Pick from Exchange Universe",
                    options=exchange_suggestions,
                    default=[t for t in st.session_state["batch_added_tickers_list"] if t in exchange_suggestions],
                    placeholder="Select stocks to add...",
                    key="batch_pick_universe",
                )
            with b_add2:
                b_custom_raw = st.text_input(
                    "Or Type Custom Ticker(s) (comma-separated)",
                    value="",
                    placeholder="e.g. TCS, AXISBANK, BEL",
                    key="batch_custom_stocks",
                ).strip().upper()
            with b_add3:
                b_added_wt_pct = st.number_input(
                    "Target Wt per Added Stock (%)",
                    min_value=0.0,
                    max_value=100.0,
                    value=10.0,
                    step=1.0,
                    key="batch_added_wt_pct",
                )
            with b_add4:
                st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
                if st.button("Clear Added", key="batch_clear_added_btn"):
                    st.session_state["batch_added_tickers_list"] = []
                    st.rerun()

            b_custom_list = [p.strip().upper().replace(".NS", "").replace(".BO", "") for p in b_custom_raw.split(",") if p.strip()]
            b_combined_added = []
            for item in b_picked_universe + b_custom_list:
                if item and item != "NAN" and item not in b_combined_added:
                    b_combined_added.append(item)
            st.session_state["batch_added_tickers_list"] = b_combined_added

            m_clean = model_target_df[model_target_df["Ticker"].astype(str).str.strip() != ""].copy()
            if m_clean.empty and not b_combined_added:
                st.warning("Specify at least one ticker in Model Target Weights or Add Stock(s) above.")
                st.stop()

            raw_model_map = {}
            if not m_clean.empty:
                m_clean["Ticker"] = m_clean["Ticker"].astype(str).str.strip().str.upper().str.replace(".NS", "", regex=False).str.replace(".BO", "", regex=False)
                m_clean["Target_Weight_Pct"] = pd.to_numeric(m_clean["Target_Weight_Pct"], errors="coerce").fillna(0.0)
                for _, r in m_clean.iterrows():
                    raw_model_map[r["Ticker"]] = float(r["Target_Weight_Pct"])

            for added_stk in b_combined_added:
                if added_stk not in raw_model_map:
                    raw_model_map[added_stk] = float(b_added_wt_pct)

            all_batch_tickers = set(raw_model_map.keys())
            parsed_client_holdings, parsed_client_costs, parsed_client_days = [], [], []
            for _, crow in edited_batch_df.iterrows():
                h_dict, c_dict, d_dict = {}, {}, {}
                raw_h = crow.get("Holdings_JSON", "{}")
                try:
                    parsed_obj = json.loads(raw_h) if isinstance(raw_h, str) else (raw_h if isinstance(raw_h, dict) else {})
                    for k, v in parsed_obj.items():
                        ku = str(k).strip().upper().replace(".NS", "").replace(".BO", "")
                        if ku:
                            if isinstance(v, dict):
                                h_dict[ku] = float(v.get("qty", v.get("Qty", 0.0)))
                                if "cost" in v or "Cost" in v:
                                    c_dict[ku] = float(v.get("cost", v.get("Cost", np.nan)))
                                if "days" in v or "Holding_Days" in v:
                                    d_dict[ku] = int(float(v.get("days", v.get("Holding_Days", 0))))
                            else:
                                h_dict[ku] = float(v)
                            all_batch_tickers.add(ku)
                except Exception:
                    pass
                parsed_client_holdings.append(h_dict)
                parsed_client_costs.append(c_dict)
                parsed_client_days.append(d_dict)

            all_t_list = sorted(all_batch_tickers)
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
                st.error("Unable to fetch market prices for the batch universe tickers.")
                st.stop()

            valid_b_bt = [bt for bt, _ in valid_b_pairs]
            valid_b_yt = [yt for _, yt in valid_b_pairs]
            price_b_valid = p_b_df[valid_b_yt]
            ret_b_df = price_b_valid.pct_change().dropna()

            st.markdown("#### ⚙️ Model Portfolio Optimizer Presets (Auto-Fill Model Target Weights)")
            if "batch_active_optimizer" not in st.session_state:
                st.session_state["batch_active_optimizer"] = None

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

            model_universe_pairs = [(bt, yt) for bt, yt in valid_b_pairs if bt in raw_model_map]
            if b_clicked_opt is not None and model_universe_pairs:
                m_bt = [bt for bt, _ in model_universe_pairs]
                m_yt = [yt for _, yt in model_universe_pairs]
                opt_m_map = compute_optimizer_target_weights(ret_b_df, tuple(m_bt), tuple(m_yt), b_clicked_opt, rfr_annual=rfr_annual)
                st.session_state["batch_model_df_state"] = pd.DataFrame([
                    {"Ticker": k, "Target_Weight_Pct": v} for k, v in opt_m_map.items()
                ])
                st.session_state["batch_active_optimizer"] = b_clicked_opt
                st.rerun()

            tot_m_pct = sum(raw_model_map.values())
            model_wt_map = {
                t: (wt / tot_m_pct if tot_m_pct > 0 else 1.0 / len(raw_model_map))
                for t, wt in raw_model_map.items()
            }
            latest_px_map = {bt: float(p_b_df[yt].iloc[-1]) for bt, yt in valid_b_pairs}

            b_ret_bench, _ = fetch_benchmark_return_series(
                "Nifty 50" if exchange == "NSE" else ("BSE SENSEX" if exchange == "BSE" else current_cfg["name"]),
                ret_b_df.index[0].strftime("%Y-%m-%d"),
                ret_b_df.index[-1].strftime("%Y-%m-%d"),
            )

            batch_tax_regime = st.radio(
                "Set All Sellable Stocks at Once — Batch Tax Regime",
                options=["LTCG (12.5%)", "STCG (20%)"],
                index=0,
                horizontal=True,
                key="batch_whatif_tax_regime",
            )

            @st.cache_data(ttl=600, show_spinner=False)
            def _compute_batch_simulation_cached(
                batch_records_json,
                parsed_h_json,
                parsed_c_json,
                parsed_d_json,
                valid_b_bt_tuple,
                model_wt_json,
                latest_px_json,
                ret_b_df_in,
                b_ret_bench_in,
                ticker_to_sec_json,
                deploy_cash_flag,
                batch_fric_rate_val,
                override_caps_flag,
                vol_cap_val,
                cvar_cap_val,
                stock_cap_val,
                sector_cap_val,
                batch_tax_reg,
                rfr_ann,
                tgt_ret_pct,
                conf_lvl,
                horizon_d,
                curr_str,
            ):
                b_rows = json.loads(batch_records_json)
                p_h_list = json.loads(parsed_h_json)
                p_c_list = json.loads(parsed_c_json)
                p_d_list = json.loads(parsed_d_json)
                v_bt = list(valid_b_bt_tuple)
                m_wt_map = json.loads(model_wt_json)
                l_px_map = json.loads(latest_px_json)
                t_sec_map = json.loads(ticker_to_sec_json)
                c_detail = {}
                s_records = []
                for idx_c, (crow_dict, h_dict, c_dict, d_dict) in enumerate(zip(b_rows, p_h_list, p_c_list, p_d_list)):
                    cid = str(crow_dict.get("Client_ID", f"CLT-{idx_c+1:03d}")).strip()
                    pmask = str(crow_dict.get("PAN_Mask", "XXXX0000X")).strip()
                    rtier = str(crow_dict.get("Risk_Tier", "Moderate")).strip()
                    cash_val = float(crow_dict.get("Cash", 0.0) or 0.0)
                    rat_str = str(crow_dict.get("Rationale", "") or "")

                    c_vol_cap = float(crow_dict.get("Mandate_Vol_Cap", vol_cap_val)) if override_caps_flag else vol_cap_val
                    c_stk_cap = float(crow_dict.get("Max_Stock_Cap", stock_cap_val)) if override_caps_flag else stock_cap_val

                    curr_pos_vals = np.array([h_dict.get(t, 0.0) * l_px_map.get(t, 0.0) for t in v_bt], dtype=float)
                    eq_val = float(curr_pos_vals.sum())
                    tot_val = eq_val + cash_val
                    c_wts = (curr_pos_vals / tot_val) if tot_val > 0 else np.zeros(len(v_bt))

                    target_equity_base = tot_val if deploy_cash_flag else eq_val
                    prop_wts = np.array([(m_wt_map.get(t, 0.0) * target_equity_base / tot_val) if tot_val > 0 else 0.0 for t in v_bt], dtype=float)
                    prop_pos_vals = prop_wts * tot_val

                    c_actions, c_regimes, c_tax_amts, c_tax_strs = [], [], [], []
                    for i_t, t_sym in enumerate(v_bt):
                        lp_t = l_px_map.get(t_sym, 0.0)
                        cq_t = h_dict.get(t_sym, 0.0)
                        pq_t = (prop_pos_vals[i_t] / lp_t) if lp_t > 0 else 0.0
                        notional_diff_t = prop_pos_vals[i_t] - curr_pos_vals[i_t]
                        if prop_wts[i_t] <= 1e-6 and c_wts[i_t] > 1e-6:
                            act_t = "EXIT / SELL"
                        elif c_wts[i_t] <= 1e-6 and prop_wts[i_t] > 1e-6:
                            act_t = "NEW / BUY"
                        elif notional_diff_t > 1.0:
                            act_t = "BUY"
                        elif notional_diff_t < -1.0:
                            act_t = "SELL"
                        else:
                            act_t = "HOLD"
                        c_actions.append(act_t)
                        eff_regime = batch_tax_reg if "SELL" in act_t else "N/A"
                        c_regimes.append(eff_regime)
                        t_a, t_s = calculate_sell_tax_for_row(act_t, lp_t, c_dict.get(t_sym, np.nan), cq_t, pq_t, eff_regime)
                        c_tax_amts.append(t_a)
                        c_tax_strs.append(f"{curr_str} {t_s}" if pd.notna(t_a) and t_a > 0 else t_s)

                    c_has_sell = any("SELL" in a for a in c_actions)
                    c_tot_tax = float(np.nansum(c_tax_amts)) if c_has_sell else np.nan

                    r_pre = ret_b_df_in.dot(c_wts) if c_wts.sum() > 0 else ret_b_df_in.iloc[:, 0] * 0.0
                    r_post = ret_b_df_in.dot(prop_wts) if prop_wts.sum() > 0 else ret_b_df_in.iloc[:, 0] * 0.0

                    c_pre_metrics = compute_quant_metrics(r_pre, rfr_annual=rfr_ann, target_return_pct=tgt_ret_pct, confidence_level=conf_lvl, horizon_days=horizon_d)
                    c_post_metrics = compute_quant_metrics(r_post, rfr_annual=rfr_ann, target_return_pct=tgt_ret_pct, confidence_level=conf_lvl, horizon_days=horizon_d)
                    c_pre_div = compute_risk_and_diversification(ret_b_df_in, c_wts, v_bt)
                    c_post_div = compute_risk_and_diversification(ret_b_df_in, prop_wts, v_bt)

                    post_max_s = float(prop_wts.max() * 100.0) if len(prop_wts) else 0.0
                    pre_max_s = float(c_wts.max() * 100.0) if len(c_wts) else 0.0
                    sec_map_c = pd.Series(c_wts, index=[t_sec_map.get(t, "Other") for t in v_bt])
                    sec_map_p = pd.Series(prop_wts, index=[t_sec_map.get(t, "Other") for t in v_bt])
                    pre_max_sec = float(sec_map_c.groupby(level=0).sum().max() * 100.0) if not sec_map_c.empty else 0.0
                    post_max_sec = float(sec_map_p.groupby(level=0).sum().max() * 100.0) if not sec_map_p.empty else 0.0

                    turn_pct = float(np.abs(prop_wts - c_wts).sum() * 0.5 * 100.0)
                    fric_amt = float(np.abs(prop_wts - c_wts).sum() * 0.5 * tot_val * batch_fric_rate_val)

                    g_res = evaluate_mandate_gate(
                        post_vol_pct=c_post_metrics["ann_vol"],
                        post_cvar_pct=c_post_metrics["hist_cvar"],
                        max_stock_wt_pct=post_max_s,
                        max_sector_wt_pct=post_max_sec,
                        vol_cap_pct=c_vol_cap,
                        cvar_cap_pct=cvar_cap_val,
                        stock_cap_pct=c_stk_cap,
                        sector_cap_pct=sector_cap_val,
                        rationale_text=rat_str,
                        turnover_pct=turn_pct,
                    )

                    c_alpha_pct, _ = compute_annualized_alpha(r_post, b_ret_bench_in, rfr_annual=rfr_ann)
                    s_records.append({
                        "Client_ID": cid,
                        "PAN_Mask": pmask,
                        "Risk_Tier": rtier,
                        "Portfolio_Val": tot_val,
                        "Turnover (%)": turn_pct,
                        "Post_Ret (%)": c_post_metrics["ann_ret"],
                        "Alpha (%)": c_alpha_pct,
                        "Post_Vol (%)": c_post_metrics["ann_vol"],
                        "Sharpe": c_post_metrics["sharpe"],
                        "Post_CVaR (%)": c_post_metrics["hist_cvar"],
                        "Max_Stock (%)": post_max_s,
                        "Gate_Status": g_res["status"],
                        "Flags": "; ".join(g_res["breaches"] + g_res["warnings"]) if (g_res["breaches"] or g_res["warnings"]) else "OK",
                    })

                    c_detail[cid] = {
                        "cid": cid, "pmask": pmask, "rtier": rtier, "tot_val": tot_val, "cash_val": cash_val,
                        "c_wts": c_wts, "prop_wts": prop_wts, "r_pre": r_pre, "r_post": r_post,
                        "pre_metrics": c_pre_metrics, "post_metrics": c_post_metrics,
                        "pre_div": c_pre_div, "post_div": c_post_div,
                        "pre_max_s": pre_max_s, "post_max_s": post_max_s,
                        "pre_max_sec": pre_max_sec, "post_max_sec": post_max_sec,
                        "turn_pct": turn_pct, "fric_amt": fric_amt,
                        "tax_amt": c_tot_tax, "has_sell": c_has_sell,
                        "rationale": rat_str, "gate": g_res,
                        "diff_df": pd.DataFrame({
                            "Ticker": v_bt,
                            "Sector": [t_sec_map.get(t, "Other") for t in v_bt],
                            "Live Price": [f"{curr_str} {l_px_map.get(t, 0.0):,.2f}" for t in v_bt],
                            "Current Wt": [f"{w * 100.0:.2f}%" for w in c_wts],
                            "Proposed Wt": [f"{w * 100.0:.2f}%" for w in prop_wts],
                            "Delta Wt": [f"{w * 100.0:+.2f}%" for w in (prop_wts - c_wts)],
                            "Action": c_actions,
                            "What-If Tax": c_tax_strs,
                        }),
                    }
                return c_detail, s_records

            batch_fric_rate = batch_friction_bps / 10000.0
            client_rows_detail, summary_records = _compute_batch_simulation_cached(
                edited_batch_df.to_json(orient="records"),
                json.dumps(parsed_client_holdings),
                json.dumps(parsed_client_costs),
                json.dumps(parsed_client_days),
                tuple(valid_b_bt),
                json.dumps(model_wt_map, sort_keys=True),
                json.dumps(latest_px_map, sort_keys=True),
                ret_b_df,
                b_ret_bench,
                json.dumps(ticker_to_sector, sort_keys=True),
                bool(deploy_cash),
                float(batch_fric_rate),
                bool(override_limits_per_client),
                float(vol_cap_pct),
                float(cvar_cap_pct),
                float(stock_cap_pct),
                float(sector_cap_pct),
                str(batch_tax_regime),
                float(rfr_annual),
                float(target_return_pct),
                float(confidence_level),
                int(time_horizon_days),
                str(currency),
            )

            st.markdown("---")
            st.markdown("## Stage 3: Pre-Trade Diff, Benchmark Comparison & Risk / Monte Carlo (Batch)")
            sum_df = pd.DataFrame(summary_records)
            st.dataframe(
                sum_df.style.format({
                    "Portfolio_Val": f"{currency} {{:,.2f}}",
                    "Turnover (%)": "{:.2f}%",
                    "Post_Ret (%)": "{:+.2f}%",
                    "Alpha (%)": "{:+.2f}%",
                    "Post_Vol (%)": "{:.2f}%",
                    "Sharpe": "{:.2f}",
                    "Post_CVaR (%)": "{:.2f}%",
                    "Max_Stock (%)": "{:.2f}%",
                }),
                use_container_width=True,
                hide_index=True,
            )

            selected_cid = st.selectbox("Drill-Down Inspector — Select Client Row", options=list(client_rows_detail.keys()), key="batch_drill_selector")
            d_item = client_rows_detail[selected_cid]
            st.dataframe(d_item["diff_df"], use_container_width=True, hide_index=True)

            _, b_beta_val = compute_annualized_alpha(d_item["r_post"], b_ret_bench, rfr_annual=rfr_annual)
            bm_eval_b = render_risk_diversification_and_mc_section(
                prefix_key=f"batch_{selected_cid}",
                currency=currency,
                time_horizon_days=time_horizon_days,
                confidence_level=confidence_level,
                pre_metrics=d_item["pre_metrics"],
                post_metrics=d_item["post_metrics"],
                pre_div=d_item["pre_div"],
                post_div=d_item["post_div"],
                pre_port_ret=d_item["r_pre"],
                post_port_ret=d_item["r_post"],
                default_benchmark_name=current_cfg["name"],
                default_b_ret=b_ret_bench,
                rfr_annual=rfr_annual,
                price_matrix_valid=price_b_valid,
                prop_wts=d_item["prop_wts"],
                post_nav=d_item["tot_val"],
                turnover_pct=d_item["turn_pct"],
                total_friction_amt=d_item["fric_amt"],
                beta_val=b_beta_val,
                pre_max_stock=d_item["pre_max_s"],
                post_max_stock=d_item["post_max_s"],
                pre_max_sec=d_item["pre_max_sec"],
                post_max_sec=d_item["post_max_sec"],
                tax_impact_amt=d_item["tax_amt"] if d_item["has_sell"] else np.nan,
                tax_regime_label=batch_tax_regime,
            )

            st.markdown("---")
            st.markdown("## Stage 4: Compliance Engine, Rationale & Audit Export (Batch)")
            batch_rationale_val = st.text_area(
                f"Suitability & Model Rebalance Rationale for {selected_cid}",
                value=d_item["rationale"],
                placeholder="Enter suitability rationale for this client's model rebalance...",
                key=f"batch_rat_input_{selected_cid}",
            )
            b_gate = evaluate_mandate_gate(
                post_vol_pct=d_item["post_metrics"]["ann_vol"],
                post_cvar_pct=d_item["post_metrics"]["hist_cvar"],
                max_stock_wt_pct=d_item["post_max_s"],
                max_sector_wt_pct=d_item["post_max_sec"],
                vol_cap_pct=vol_cap_pct,
                cvar_cap_pct=cvar_cap_pct,
                stock_cap_pct=stock_cap_pct,
                sector_cap_pct=sector_cap_pct,
                rationale_text=batch_rationale_val,
                turnover_pct=d_item["turn_pct"],
            )
            st.dataframe(b_gate["checks_df"], use_container_width=True, hide_index=True)

            b_ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            b_pdf = build_audit_packet_pdf(
                entity_type=entity_type,
                workspace_mode=workspace_mode,
                exchange=exchange,
                currency=currency,
                client_label=f"Batch ({len(sum_df)} clients) | Focus: {selected_cid}",
                reg_no="SEBI-BATCH-AUDIT",
                officer_or_advisor=entity_type,
                mandate_limits=mandate_limits,
                diff_summary={
                    "turnover_pct": d_item["turn_pct"],
                    "friction_cost": d_item["fric_amt"],
                    "tax_impact": float(d_item["tax_amt"]) if pd.notna(d_item["tax_amt"]) else 0.0,
                    "alpha_pct": bm_eval_b["post_alpha_pct"],
                    "benchmark_name": bm_eval_b["selected_benchmark"],
                    "pre_vol": d_item["pre_metrics"]["ann_vol"],
                    "post_vol": d_item["post_metrics"]["ann_vol"],
                    "pre_cvar": d_item["pre_metrics"]["hist_cvar"],
                    "post_cvar": d_item["post_metrics"]["hist_cvar"],
                    "pre_max_stock": d_item["pre_max_s"],
                    "post_max_stock": d_item["post_max_s"],
                    "pre_max_sector": d_item["pre_max_sec"],
                    "post_max_sector": d_item["post_max_sec"],
                },
                gate_result=b_gate,
                rationale_text=batch_rationale_val,
                timestamp=b_ts,
            )
            st.download_button(
                label="📄 Export Timestamped Audit Report (PDF)",
                data=b_pdf,
                file_name=f"FolioLyn_Batch_Audit_{selected_cid}_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf",
                mime="application/pdf",
                type="primary",
            )

    # Sidebar Feedback Form
    with st.sidebar:
        st.markdown("---")
        st.subheader("💬 Feedback & Feature Request")
        with st.form("feedback_form", clear_on_submit=True):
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
                    st.success("Thank you! Your feedback has been recorded.")
                except Exception as e:
                    st.error(f"Failed to record feedback: {e}")
            else:
                st.warning("Please enter a message before submitting.")
