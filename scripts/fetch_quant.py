"""
Quantitative 9-Step Stock Analysis Data Collector.
Sources: StockAnalysis.com, Finviz.com, Yahoo Finance (yfinance).
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import numpy as np
import yfinance as yf
from bs4 import BeautifulSoup
from curl_cffi import requests as c_requests


def parse_number(val: Any) -> float | None:
    """Parse formatted financial strings like '$519.17', '44.25%', '1,514.10B', '63,887'."""
    if val is None:
        return None
    if isinstance(val, (int, float)):
        if math.isnan(val) or math.isinf(val):
            return None
        return float(val)
    s = str(val).strip()
    if not s or s in {"-", "—", "N/A", "n/a", "Pro", "Upgrade", "None", "nan"}:
        return None
    s = s.replace(",", "").replace("$", "").replace("€", "").replace("£", "").replace("₩", "").replace("¥", "").replace("+", "").strip()
    if s.endswith("%"):
        try:
            return float(s[:-1].strip())
        except ValueError:
            return None
    mult = 1.0
    if s.endswith("T"):
        mult, s = 1e12, s[:-1]
    elif s.endswith("B"):
        mult, s = 1e9, s[:-1]
    elif s.endswith("M"):
        mult, s = 1e6, s[:-1]
    elif s.endswith("K"):
        mult, s = 1e3, s[:-1]
    try:
        return float(s) * mult
    except ValueError:
        return None


def safe_round(val: float | None, digits: int = 2) -> float | None:
    if val is None or (isinstance(val, float) and (math.isnan(val) or math.isinf(val))):
        return None
    return round(float(val), digits)


def _fmt_price(val: float | None, currency: str = "USD") -> str:
    if val is None:
        return "N/A"
    cur = (currency or "USD").upper()
    if cur == "KRW":
        return f"-₩{round(abs(val)):,}" if val < 0 else f"₩{round(val):,}"
    return f"-${abs(val):,.2f}" if val < 0 else f"${val:,.2f}"


def _fetch_html(session: c_requests.Session, url: str) -> BeautifulSoup | None:
    try:
        resp = session.get(url, timeout=20)
        if resp.status_code == 200 and len(resp.text) > 1000:
            return BeautifulSoup(resp.text, "lxml")
    except Exception:
        return None
    return None


def _parse_sa_table(table) -> list[list[str]]:
    rows = []
    for tr in table.find_all("tr"):
        cols = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
        if cols:
            rows.append(cols)
    return rows


def fetch_stockanalysis(session: c_requests.Session, ticker: str) -> dict[str, Any]:
    """Fetch Financials, Ratios, and Forecast tables from StockAnalysis.com (US & KRX)."""
    tk_up = ticker.upper().strip()
    if tk_up.endswith(".KS") or tk_up.endswith(".KQ"):
        code = tk_up.split(".")[0]
        base = f"https://stockanalysis.com/quote/krx/{code}"
    else:
        slug = tk_up.lower().replace(".", "-")
        base = f"https://stockanalysis.com/stocks/{slug}"
    out: dict[str, Any] = {
        "source_urls": {
            "overview": f"{base}/",
            "financials": f"{base}/financials/",
            "ratios": f"{base}/financials/ratios/",
            "forecast": f"{base}/forecast/",
        },
        "income_history": [],
        "ratios_history": [],
        "price_target": {},
        "analyst_ratings_monthly": [],
        "recent_analyst_actions": [],
        "forecast_eps_growth_1y": None,
        "forecast_rev_growth_1y": None,
    }

    # 1) Income Statement (Revenue, Revenue Growth, Net Income, EPS)
    soup_inc = _fetch_html(session, f"{base}/financials/")
    if soup_inc:
        tbl = soup_inc.find("table")
        if tbl:
            rows = _parse_sa_table(tbl)
            if len(rows) >= 3:
                headers = rows[0][1:]  # e.g. ['TTM', 'FY 2025', 'FY 2024', ...]
                row_map: dict[str, list[str]] = {}
                for r in rows[1:]:
                    label = r[0]
                    if label.startswith("Revenue Revenue Growth") or label == "Revenue":
                        row_map["revenue"] = r[1:]
                    elif label == "Revenue Growth":
                        row_map["revenue_growth"] = r[1:]
                    elif label.startswith("Net Income Net Income Growth") or label == "Net Income":
                        row_map["net_income"] = r[1:]
                    elif label.startswith("Operating Income"):
                        row_map["operating_income"] = r[1:]
                    elif label.startswith("Earnings Per Share") or label == "EPS (Diluted)":
                        row_map["eps"] = r[1:]
                    elif label == "EPS Growth":
                        row_map["eps_growth"] = r[1:]

                # StockAnalysis income statement values are in millions USD
                for i, period in enumerate(headers):
                    if not period or "Upgrade" in period or "Pro" in period:
                        continue
                    rev_m = parse_number(row_map.get("revenue", [None] * len(headers))[i] if i < len(row_map.get("revenue", [])) else None)
                    rev_g = parse_number(row_map.get("revenue_growth", [None] * len(headers))[i] if i < len(row_map.get("revenue_growth", [])) else None)
                    ni_m = parse_number(row_map.get("net_income", [None] * len(headers))[i] if i < len(row_map.get("net_income", [])) else None)
                    eps_v = parse_number(row_map.get("eps", [None] * len(headers))[i] if i < len(row_map.get("eps", [])) else None)
                    if rev_m is not None or ni_m is not None:
                        out["income_history"].append({
                            "period": period,
                            "revenue_usd_m": safe_round(rev_m, 2),
                            "revenue_growth_pct": safe_round(rev_g, 2),
                            "net_income_usd_m": safe_round(ni_m, 2),
                            "eps": safe_round(eps_v, 2),
                        })

    # 2) Ratios (PE, Forward PE, PEG, ROE, ROIC, Debt/Equity, Dividend Yield, FCF Yield)
    soup_rat = _fetch_html(session, f"{base}/financials/ratios/")
    if soup_rat:
        period_map: dict[str, dict[str, Any]] = {}
        period_order: list[str] = []
        wanted = {
            "PE Ratio": "pe_ratio",
            "Forward PE": "forward_pe",
            "PEG Ratio": "peg_ratio",
            "PS Ratio": "ps_ratio",
            "PB Ratio": "pb_ratio",
            "P/FCF Ratio": "p_fcf",
            "Debt / Equity Ratio": "debt_to_equity",
            "Current Ratio": "current_ratio",
            "Return on Equity (ROE)": "roe_pct",
            "Return on Invested Capital (ROIC)": "roic_pct",
            "Dividend Yield": "dividend_yield_pct",
            "FCF Yield": "fcf_yield_pct",
            "Payout Ratio": "payout_ratio_pct",
        }
        for tbl in soup_rat.find_all("table"):
            rows = _parse_sa_table(tbl)
            if not rows or rows[0][0] != "Fiscal Year":
                continue
            headers = rows[0][1:]
            for h in headers:
                if h and "Upgrade" not in h and "Pro" not in h and h not in period_map:
                    period_map[h] = {"period": h}
                    period_order.append(h)
            for r in rows[1:]:
                label = r[0]
                key = wanted.get(label)
                if not key:
                    continue
                for i, h in enumerate(headers):
                    if h in period_map and i + 1 < len(r):
                        period_map[h][key] = safe_round(parse_number(r[i + 1]), 2)
        out["ratios_history"] = [period_map[p] for p in period_order]

    # 3) Forecast (Price Target, Monthly Ratings, Recent Analyst Actions, 1Y Forecast)
    soup_fc = _fetch_html(session, f"{base}/forecast/")
    if soup_fc:
        tables = soup_fc.find_all("table")
        for tbl in tables:
            rows = _parse_sa_table(tbl)
            if not rows:
                continue
            hdr = rows[0]
            # Price Target table
            if hdr[:3] == ["Target", "Low", "Average"] and len(rows) >= 3:
                price_row = rows[1]
                chg_row = rows[2]
                out["price_target"] = {
                    "low": safe_round(parse_number(price_row[1]) if len(price_row) > 1 else None, 2),
                    "average": safe_round(parse_number(price_row[2]) if len(price_row) > 2 else None, 2),
                    "median": safe_round(parse_number(price_row[3]) if len(price_row) > 3 else None, 2),
                    "high": safe_round(parse_number(price_row[4]) if len(price_row) > 4 else None, 2),
                    "avg_upside_pct": safe_round(parse_number(chg_row[2]) if len(chg_row) > 2 else None, 2),
                }
            # Monthly ratings table
            elif hdr[0] == "Rating" and len(rows) >= 6:
                months = hdr[1:]
                cat_rows = {r[0]: r[1:] for r in rows[1:]}
                monthly = []
                for idx, m in enumerate(months):
                    sb = int(parse_number(cat_rows.get("Strong Buy", [0] * len(months))[idx]) or 0)
                    b = int(parse_number(cat_rows.get("Buy", [0] * len(months))[idx]) or 0)
                    h = int(parse_number(cat_rows.get("Hold", [0] * len(months))[idx]) or 0)
                    s_ = int(parse_number(cat_rows.get("Sell", [0] * len(months))[idx]) or 0)
                    ss = int(parse_number(cat_rows.get("Strong Sell", [0] * len(months))[idx]) or 0)
                    tot = sb + b + h + s_ + ss
                    if tot > 0:
                        monthly.append({
                            "month": m,
                            "strong_buy": sb,
                            "buy": b,
                            "hold": h,
                            "sell": s_,
                            "strong_sell": ss,
                            "total": tot,
                        })
                out["analyst_ratings_monthly"] = monthly
            # Recent analyst firm actions
            elif hdr[:2] == ["Analyst", "Firm"] and len(rows) >= 2:
                actions = []
                for r in rows[1:8]:
                    if len(r) >= 8:
                        actions.append({
                            "firm": r[1],
                            "rating": r[3],
                            "action": r[4],
                            "price_target": r[5],
                            "upside": r[6],
                            "date": r[7],
                        })
                out["recent_analyst_actions"] = actions
            # EPS Growth forecast table (free 1st year)
            elif hdr[0] == "EPS Growth" and len(rows) >= 4:
                for r in rows[1:]:
                    if r[0] == "Avg" and len(r) > 1:
                        out["forecast_eps_growth_1y"] = safe_round(parse_number(r[1]), 2)
            elif hdr[0] == "Revenue Growth" and len(rows) >= 4:
                for r in rows[1:]:
                    if r[0] == "Avg" and len(r) > 1:
                        out["forecast_rev_growth_1y"] = safe_round(parse_number(r[1]), 2)

    return out


def fetch_finviz(session: c_requests.Session, ticker: str) -> dict[str, Any]:
    """Fetch Finviz snapshot table (crucially EPS next 5Y, PEG, PE, ROE, ROIC, Debt/Eq)."""
    url = f"https://finviz.com/quote.ashx?t={ticker.upper()}"
    soup = _fetch_html(session, url)
    kv: dict[str, str] = {}
    if soup:
        for tbl in soup.find_all("table", class_=re.compile("snapshot-table2")):
            cells = [td.get_text(" ", strip=True) for td in tbl.find_all("td")]
            for i in range(0, len(cells) - 1, 2):
                k, v = cells[i], cells[i + 1]
                # Avoid overwriting EPS next Y (dollar) with EPS next Y (%)
                if k == "EPS next Y" and k in kv:
                    kv["EPS next Y %"] = v
                else:
                    kv[k] = v
    return {
        "source_url": url,
        "pe": safe_round(parse_number(kv.get("P/E")), 2),
        "forward_pe": safe_round(parse_number(kv.get("Forward P/E")), 2),
        "peg": safe_round(parse_number(kv.get("PEG")), 2),
        "eps_ttm": safe_round(parse_number(kv.get("EPS (ttm)")), 2),
        "eps_this_y_pct": safe_round(parse_number(kv.get("EPS this Y")), 2),
        "eps_next_y_pct": safe_round(parse_number(kv.get("EPS next Y %")), 2),
        "eps_next_5y_pct": safe_round(parse_number(kv.get("EPS next 5Y")), 2),
        "roe_pct": safe_round(parse_number(kv.get("ROE")), 2),
        "roic_pct": safe_round(parse_number(kv.get("ROIC")), 2),
        "debt_to_equity": safe_round(parse_number(kv.get("Debt/Eq")), 2),
        "current_ratio": safe_round(parse_number(kv.get("Current Ratio")), 2),
        "gross_margin_pct": safe_round(parse_number(kv.get("Gross Margin")), 2),
        "oper_margin_pct": safe_round(parse_number(kv.get("Oper. Margin")), 2),
        "profit_margin_pct": safe_round(parse_number(kv.get("Profit Margin")), 2),
        "target_price": safe_round(parse_number(kv.get("Target Price")), 2),
        "price": safe_round(parse_number(kv.get("Price")), 2),
        "beta": safe_round(parse_number(kv.get("Beta")), 2),
        "market_cap_raw": kv.get("Market Cap"),
        "dividend_ttm_raw": kv.get("Dividend TTM"),
    }


def fetch_yfinance(ticker: str) -> dict[str, Any]:
    """Fetch Yahoo Finance profile, forward estimates, financials fallback, and recommendations."""
    t = yf.Ticker(ticker.upper())
    info = t.info or {}

    # Forward revenue & EPS estimates (0y, +1y)
    rev_est = []
    eps_est = []
    try:
        re_df = t.revenue_estimate
        if re_df is not None and not re_df.empty:
            for period in ["0y", "+1y"]:
                if period in re_df.index:
                    row = re_df.loc[period]
                    rev_est.append({
                        "period": "FY Current (0Y)" if period == "0y" else "FY Next (+1Y)",
                        "low_usd_m": safe_round(parse_number(row.get("low")) / 1e6 if parse_number(row.get("low")) else None, 2),
                        "avg_usd_m": safe_round(parse_number(row.get("avg")) / 1e6 if parse_number(row.get("avg")) else None, 2),
                        "high_usd_m": safe_round(parse_number(row.get("high")) / 1e6 if parse_number(row.get("high")) else None, 2),
                        "growth_pct": safe_round(parse_number(row.get("growth")) * 100 if parse_number(row.get("growth")) is not None else None, 2),
                        "num_analysts": int(row.get("numberOfAnalysts")) if row.get("numberOfAnalysts") is not None else None,
                    })
    except Exception:
        pass

    try:
        ee_df = t.earnings_estimate
        if ee_df is not None and not ee_df.empty:
            for period in ["0y", "+1y"]:
                if period in ee_df.index:
                    row = ee_df.loc[period]
                    eps_est.append({
                        "period": "FY Current (0Y)" if period == "0y" else "FY Next (+1Y)",
                        "low": safe_round(parse_number(row.get("low")), 2),
                        "avg": safe_round(parse_number(row.get("avg")), 2),
                        "high": safe_round(parse_number(row.get("high")), 2),
                        "growth_pct": safe_round(parse_number(row.get("growth")) * 100 if parse_number(row.get("growth")) is not None else None, 2),
                        "num_analysts": int(row.get("numberOfAnalysts")) if row.get("numberOfAnalysts") is not None else None,
                    })
    except Exception:
        pass

    recs_fallback = []
    try:
        rdf = t.recommendations
        if rdf is not None and not rdf.empty:
            for _, row in rdf.head(4).iterrows():
                sb = int(row.get("strongBuy", 0) or 0)
                b = int(row.get("buy", 0) or 0)
                h = int(row.get("hold", 0) or 0)
                s_ = int(row.get("sell", 0) or 0)
                ss = int(row.get("strongSell", 0) or 0)
                tot = sb + b + h + s_ + ss
                if tot > 0:
                    recs_fallback.append({
                        "month": str(row.get("period", "")),
                        "strong_buy": sb, "buy": b, "hold": h, "sell": s_, "strong_sell": ss, "total": tot,
                    })
    except Exception:
        pass

    # News headlines from yfinance for qualitative context
    news_items = []
    try:
        for item in (t.news or [])[:10]:
            content = item.get("content") or item
            title = content.get("title")
            link = (content.get("canonicalUrl") or {}).get("url") or content.get("link")
            pub = (content.get("provider") or {}).get("displayName") or content.get("publisher")
            pub_date = content.get("pubDate") or ""
            if title:
                news_items.append({"title": title, "publisher": pub or "Yahoo Finance", "url": link or "", "date": str(pub_date)[:10]})
    except Exception:
        pass

    # Annual income statement fallback (essential for Korean .KS/.KQ stocks and non-US tickers)
    income_fallback = []
    try:
        inc_df = t.income_stmt
        if inc_df is not None and not inc_df.empty:
            cols = sorted(list(inc_df.columns))
            prev_rev = None
            for col in cols:
                yr = str(col)[:4]
                rev = None
                ni = None
                eps_v = None
                for key in ("Total Revenue", "Operating Revenue"):
                    if key in inc_df.index:
                        rev = parse_number(inc_df.loc[key, col])
                        if rev is not None:
                            break
                for key in ("Net Income", "Net Income Common Stockholders"):
                    if key in inc_df.index:
                        ni = parse_number(inc_df.loc[key, col])
                        if ni is not None:
                            break
                for key in ("Diluted EPS", "Basic EPS"):
                    if key in inc_df.index:
                        eps_v = parse_number(inc_df.loc[key, col])
                        if eps_v is not None:
                            break
                rev_g = None
                if rev is not None and prev_rev and prev_rev > 0:
                    rev_g = safe_round(((rev / prev_rev) - 1.0) * 100.0, 2)
                if rev is not None:
                    prev_rev = rev
                if rev is not None or ni is not None:
                    income_fallback.append({
                        "period": f"FY {yr}",
                        "revenue_usd_m": safe_round(rev / 1e6, 2) if rev is not None else None,
                        "revenue_growth_pct": rev_g,
                        "net_income_usd_m": safe_round(ni / 1e6, 2) if ni is not None else None,
                        "eps": safe_round(eps_v, 2),
                    })
    except Exception:
        pass

    return {
        "source_url": f"https://finance.yahoo.com/quote/{ticker.upper()}/",
        "short_name": info.get("shortName") or info.get("longName") or ticker.upper(),
        "long_name": info.get("longName") or info.get("shortName") or ticker.upper(),
        "exchange": info.get("exchange") or info.get("fullExchangeName") or "",
        "sector": info.get("sector") or "N/A",
        "industry": info.get("industry") or "N/A",
        "website": info.get("website") or "",
        "summary_en": info.get("longBusinessSummary") or "",
        "currency": info.get("currency") or "USD",
        "current_price": safe_round(parse_number(info.get("currentPrice") or info.get("regularMarketPrice")), 2),
        "market_cap": parse_number(info.get("marketCap")),
        "trailing_pe": safe_round(parse_number(info.get("trailingPE")), 2),
        "forward_pe": safe_round(parse_number(info.get("forwardPE")), 2),
        "peg_ratio": safe_round(parse_number(info.get("pegRatio") or info.get("trailingPegRatio")), 2),
        "target_low": safe_round(parse_number(info.get("targetLowPrice")), 2),
        "target_mean": safe_round(parse_number(info.get("targetMeanPrice")), 2),
        "target_median": safe_round(parse_number(info.get("targetMedianPrice")), 2),
        "target_high": safe_round(parse_number(info.get("targetHighPrice")), 2),
        "num_analysts": info.get("numberOfAnalystOpinions"),
        "roe_pct": safe_round(parse_number(info.get("returnOnEquity")) * 100 if parse_number(info.get("returnOnEquity")) is not None else None, 2),
        "debt_to_equity": safe_round(parse_number(info.get("debtToEquity")) / 100.0 if parse_number(info.get("debtToEquity")) is not None else None, 2),
        "current_ratio": safe_round(parse_number(info.get("currentRatio")), 2),
        "dividend_yield_pct": safe_round(parse_number(info.get("dividendYield")), 2),
        "free_cash_flow": parse_number(info.get("freeCashflow")),
        "total_cash": parse_number(info.get("totalCash")),
        "total_debt": parse_number(info.get("totalDebt")),
        "shares_outstanding": parse_number(info.get("sharesOutstanding")),
        "revenue_ttm": parse_number(info.get("totalRevenue")),
        "beta": safe_round(parse_number(info.get("beta")), 2),
        "week52_high": safe_round(parse_number(info.get("fiftyTwoWeekHigh")), 2),
        "week52_low": safe_round(parse_number(info.get("fiftyTwoWeekLow")), 2),
        "revenue_estimates": rev_est,
        "eps_estimates": eps_est,
        "recs_fallback": recs_fallback,
        "income_fallback": income_fallback,
        "news": news_items,
    }


def compute_simple_dcf(
    fcf: float | None,
    shares: float | None,
    total_cash: float | None,
    total_debt: float | None,
    growth_pct: float | None,
    wacc: float = 0.095,
    terminal_growth: float = 0.03,
) -> dict[str, Any]:
    """Conservative 5-year FCF DCF model to supplement Step 6 Fair Value."""
    if not fcf or fcf <= 0 or not shares or shares <= 0:
        return {
            "available": False,
            "fair_value": None,
            "note": "잉여현금흐름(FCF)이 음수이거나 미공시되어 DCF 산출 불가",
        }
    g_raw = (growth_pct if growth_pct is not None else 10.0) / 100.0
    # Cap 5Y DCF FCF growth conservatively between 3% and 25%
    g = max(0.03, min(0.25, g_raw))
    pv_fcfs = 0.0
    cf = fcf
    for yr in range(1, 6):
        cf *= (1.0 + g)
        pv_fcfs += cf / ((1.0 + wacc) ** yr)
    tv = (cf * (1.0 + terminal_growth)) / (wacc - terminal_growth)
    pv_tv = tv / ((1.0 + wacc) ** 5)
    ev = pv_fcfs + pv_tv
    net_cash = (total_cash or 0.0) - (total_debt or 0.0)
    equity_val = ev + net_cash
    fair_price = equity_val / shares
    return {
        "available": True,
        "fair_value": safe_round(fair_price, 2),
        "assumptions": {
            "fcf_ttm_usd_b": safe_round(fcf / 1e9, 2),
            "growth_rate_used_pct": safe_round(g * 100, 1),
            "wacc_pct": safe_round(wacc * 100, 1),
            "terminal_growth_pct": safe_round(terminal_growth * 100, 1),
        },
        "note": f"5년 FCF 성장률 {round(g*100,1)}% (보수적 상한 25%), 할인율(WACC) {round(wacc*100,1)}%, 영구성장률 {round(terminal_growth*100,1)}% 가정",
    }


def classify_roic(roic: float | None) -> tuple[str, str]:
    """Exact 5-tier ROIC grading from user's Notion template."""
    if roic is None:
        return ("데이터 부족", "neutral")
    if roic < 5:
        return ("매우 비효율적 (<5%)", "fail")
    if roic < 10:
        return ("평균 또는 약간 미달 (5~10%)", "warn")
    if roic < 15:
        return ("경쟁력 있는 기업 (10~15%)", "warn")
    if roic <= 20:
        return ("경제적 해자 가능성 있는 우량 기업 (15~20%)", "pass")
    return ("경제적 해자 가능성이 높은 초우량 기업 (>20%)", "pass")


def build_quant_report(ticker: str) -> dict[str, Any]:
    """Run all quantitative scrapers and build the complete 9-step structured dataset."""
    tk = ticker.upper().strip()
    is_krx = tk.endswith(".KS") or tk.endswith(".KQ")
    session = c_requests.Session(impersonate="chrome")
    sa = fetch_stockanalysis(session, tk)
    if is_krx:
        fv = {
            "source_url": f"https://finance.yahoo.com/quote/{tk}/",
            "pe": None, "forward_pe": None, "peg": None, "eps_ttm": None,
            "eps_this_y_pct": None, "eps_next_y_pct": None, "eps_next_5y_pct": None,
            "roe_pct": None, "roic_pct": None, "debt_to_equity": None, "current_ratio": None,
            "gross_margin_pct": None, "oper_margin_pct": None, "profit_margin_pct": None,
            "target_price": None, "price": None, "beta": None, "market_cap_raw": None, "dividend_ttm_raw": None,
        }
    else:
        fv = fetch_finviz(session, tk)
    yfd = fetch_yfinance(tk)

    current_price = yfd["current_price"] or fv["price"]
    trailing_pe = fv["pe"] or yfd["trailing_pe"]
    forward_pe = fv["forward_pe"] or yfd["forward_pe"]

    # Historical ratios (chronological oldest -> newest for charts)
    ratios_chrono = list(reversed(sa["ratios_history"]))
    income_chrono = list(reversed(sa["income_history"])) or yfd.get("income_fallback", [])

    # Extract current/latest ratio row
    sa_current_ratio = next((r for r in sa["ratios_history"] if r["period"] == "Current"), sa["ratios_history"][0] if sa["ratios_history"] else {})
    if trailing_pe is None:
        trailing_pe = sa_current_ratio.get("pe_ratio")
    if forward_pe is None:
        forward_pe = sa_current_ratio.get("forward_pe")

    # ---------------- STEP 1: 매출 성장·안정성 ----------------
    annual_inc = [r for r in income_chrono if r["period"] != "TTM"]
    growths = [r["revenue_growth_pct"] for r in annual_inc if r.get("revenue_growth_pct") is not None]
    pos_years = sum(1 for g in growths if g > 0)
    rev_cagr = None
    if len(annual_inc) >= 2 and annual_inc[0].get("revenue_usd_m") and annual_inc[-1].get("revenue_usd_m"):
        if annual_inc[0]["revenue_usd_m"] > 0 and annual_inc[-1]["revenue_usd_m"] > 0:
            n_yrs = len(annual_inc) - 1
            rev_cagr = safe_round(((annual_inc[-1]["revenue_usd_m"] / annual_inc[0]["revenue_usd_m"]) ** (1 / n_yrs) - 1) * 100, 2)

    if len(growths) >= 3 and pos_years >= len(growths) - 1 and (rev_cagr or 0) >= 8:
        s1_status = "pass"
        s1_summary = f"최근 {len(annual_inc)}개년 연평균 매출 성장률(CAGR) {rev_cagr}%로 안정적인 성장 흐름을 유지하고 있습니다."
    elif len(growths) >= 1 and pos_years >= max(1, len(growths) // 2) and (rev_cagr is None or rev_cagr > 0):
        s1_status = "warn"
        s1_summary = f"매출 성장세는 확인되나(CAGR {rev_cagr if rev_cagr is not None else 'N/A'}%), 연도별 변동성 또는 짧은 상장 이력을 함께 살펴야 합니다."
    else:
        s1_status = "fail"
        cagr_txt = f" (CAGR {rev_cagr}%)" if rev_cagr is not None else ""
        s1_summary = f"최근 매출 성장 흐름이 감소 또는 불안정하거나{cagr_txt} 충분한 연간 실적 데이터가 확보되지 않았습니다."

    # ---------------- STEP 2: 애널리스트 매수/매도 의견 추이 ----------------
    ratings = sa["analyst_ratings_monthly"] or yfd["recs_fallback"]
    latest_rating = ratings[-1] if ratings else None
    buy_share = None
    sell_share = None
    if latest_rating and latest_rating["total"] > 0:
        buy_share = safe_round((latest_rating["strong_buy"] + latest_rating["buy"]) / latest_rating["total"] * 100, 1)
        sell_share = safe_round((latest_rating["sell"] + latest_rating["strong_sell"]) / latest_rating["total"] * 100, 1)

    if buy_share is not None and buy_share >= 65 and (sell_share or 0) <= 10:
        s2_status = "pass"
        s2_summary = f"최근 기준 매수/강력 매수 비중이 {buy_share}%로 압도적이며, 매도 의견 비중({sell_share}%)은 매우 낮습니다."
    elif buy_share is not None and buy_share >= 45:
        s2_status = "warn"
        s2_summary = f"매수/강력 매수 비중은 {buy_share}%이나, 보유(Hold) 또는 매도({sell_share}%) 의견 추이를 주시할 필요가 있습니다."
    else:
        s2_status = "fail" if buy_share is not None else "neutral"
        s2_summary = "애널리스트 매수 의견 비중이 낮거나 커버리지 데이터가 부족합니다."

    # ---------------- STEP 3: 애널리스트 예상 실적 ----------------
    rev_est = yfd["revenue_estimates"]
    eps_est = yfd["eps_estimates"]
    eps_spread_pct = None
    if eps_est:
        last_e = eps_est[-1]
        if last_e.get("high") is not None and last_e.get("low") is not None and last_e.get("avg") and last_e["avg"] != 0:
            eps_spread_pct = safe_round(abs(last_e["high"] - last_e["low"]) / abs(last_e["avg"]) * 100, 1)

    rev_growing = all((r.get("growth_pct") or 0) > 0 for r in rev_est) if rev_est else False
    eps_growing = all((e.get("growth_pct") or 0) > 0 for e in eps_est) if eps_est else False
    if rev_est and eps_est and rev_growing and eps_growing:
        s3_status = "pass"
        spread_note = f" (다만 차기 EPS 상·하단 편차 {eps_spread_pct}%는 유의)" if (eps_spread_pct or 0) >= 35 else ""
        s3_summary = f"향후 매출과 EPS 모두 뚜렷한 성장이 예상됩니다.{spread_note}"
    elif rev_est and rev_growing:
        s3_status = "warn"
        s3_summary = "향후 매출 성장은 예상되나, EPS 흑자 전환 또는 수익성 추정치 변동 폭을 확인할 필요가 있습니다."
    else:
        s3_status = "fail" if (rev_est or eps_est) else "neutral"
        s3_summary = "장래 매출 또는 EPS 성장 전망이 약하거나 애널리스트 추정치가 부족합니다."

    # ---------------- STEP 4: PER 수준 확인 ----------------
    pe_series = [{"period": r["period"], "pe": r.get("pe_ratio"), "forward_pe": r.get("forward_pe")} for r in ratios_chrono if r.get("pe_ratio") is not None or r.get("forward_pe") is not None]
    hist_pes = [r["pe"] for r in pe_series if r["period"] != "Current" and r.get("pe") is not None and 0 < r["pe"] < 300]
    hist_pe_avg = safe_round(float(np.mean(hist_pes)), 2) if hist_pes else None

    if trailing_pe is not None and trailing_pe > 0:
        if hist_pe_avg and trailing_pe <= hist_pe_avg * 1.1:
            s4_status = "pass"
            s4_summary = f"현재 PER {trailing_pe}배(Forward {forward_pe}배)로 과거 평균({hist_pe_avg}배) 대비 합리적이거나 할인된 구간입니다."
        elif trailing_pe <= 35:
            s4_status = "pass"
            s4_summary = f"현재 PER {trailing_pe}배(Forward {forward_pe}배)로 성장주 기준 과도하지 않은 멀티플입니다."
        elif forward_pe and forward_pe <= 28:
            s4_status = "warn"
            s4_summary = f"후행 PER({trailing_pe}배)은 다소 높으나, Forward PER({forward_pe}배) 기준으로는 이익 성장에 따라 빠르게 낮아지는 구조입니다."
        else:
            s4_status = "warn"
            s4_summary = f"현재 PER {trailing_pe}배(과거 평균 {hist_pe_avg if hist_pe_avg else 'N/A'}배)로 시장의 높은 성장 기대가 선반영되어 있습니다."
    elif forward_pe is not None and forward_pe > 0:
        s4_status = "warn" if forward_pe <= 50 else "fail"
        s4_summary = f"후행 순이익 기준 PER은 아직 산출되지 않으며(적자/신규상장), Forward PER은 {forward_pe}배로 높은 프리미엄이 형성되어 있습니다."
    else:
        s4_status = "fail"
        s4_summary = "순이익 적자 또는 데이터 부족으로 PER 산출이 어렵습니다."

    # ---------------- STEP 5: PEG 수준 확인 (성장주) & 배당수익률 ----------------
    peg_current = fv["peg"] or sa_current_ratio.get("peg_ratio") or yfd["peg_ratio"]
    peg_series = [{"period": r["period"], "peg": r.get("peg_ratio"), "dividend_yield": r.get("dividend_yield_pct")} for r in ratios_chrono if r.get("peg_ratio") is not None or r.get("dividend_yield_pct") is not None]
    div_yield = sa_current_ratio.get("dividend_yield_pct") or yfd["dividend_yield_pct"]

    if peg_current is not None and peg_current > 0:
        if peg_current <= 1.0:
            s5_status = "pass"
            s5_summary = f"현재 PEG {peg_current}로 합리적 기준(PEG ≤ 1.0)을 충족하며 성장성 대비 매력적인 밸류에이션입니다."
        elif peg_current <= 2.0:
            s5_status = "warn"
            s5_summary = f"현재 PEG {peg_current}로 기준(≤ 1.0)을 상회하나, 피터 린치 매도 구간(> 2.0) 미만으로 프리미엄 정당화 여부를 함께 판단해야 합니다."
        else:
            s5_status = "fail"
            s5_summary = f"현재 PEG {peg_current}로 기준(≤ 1.0) 불충족. 기대 성장률 대비 주가 부담이 큰 구간입니다."
    else:
        s5_status = "neutral"
        s5_summary = "신규 상장 또는 적자 구간으로 PEG가 산출되지 않아 매출 성장률·Forward 멀티플 중심으로 보조 판단해야 합니다."

    # ---------------- STEP 6: 적정 주가 자료 확인 (컨센서스 목표가 + 자체 DCF + 재무안정성) ----------------
    pt = sa["price_target"] or {}
    pt_low = pt.get("low") or yfd["target_low"]
    pt_avg = pt.get("average") or yfd["target_mean"]
    pt_med = pt.get("median") or yfd["target_median"]
    pt_high = pt.get("high") or yfd["target_high"]
    pt_upside = safe_round(((pt_avg / current_price) - 1) * 100, 2) if (pt_avg and current_price) else pt.get("avg_upside_pct")

    currency = yfd["currency"] or "USD"
    dcf_growth_input = fv["eps_next_5y_pct"] or (eps_est[0]["growth_pct"] if eps_est and eps_est[0].get("growth_pct") else None) or rev_cagr
    dcf_shares = yfd["shares_outstanding"]
    if yfd["market_cap"] and current_price and current_price > 0:
        implied_shares = yfd["market_cap"] / current_price
        if not dcf_shares or implied_shares > dcf_shares * 1.05:
            dcf_shares = implied_shares
    dcf = compute_simple_dcf(
        fcf=yfd["free_cash_flow"],
        shares=dcf_shares,
        total_cash=yfd["total_cash"],
        total_debt=yfd["total_debt"],
        growth_pct=dcf_growth_input,
    )
    dcf_upside = safe_round(((dcf["fair_value"] / current_price) - 1) * 100, 2) if (dcf.get("fair_value") and current_price) else None

    de_curr = fv["debt_to_equity"] if fv["debt_to_equity"] is not None else (sa_current_ratio.get("debt_to_equity") if sa_current_ratio.get("debt_to_equity") is not None else yfd["debt_to_equity"])
    cr_curr = fv["current_ratio"] or sa_current_ratio.get("current_ratio") or yfd["current_ratio"]
    fcf_margin = safe_round((yfd["free_cash_flow"] / yfd["revenue_ttm"]) * 100, 1) if (yfd["free_cash_flow"] and yfd["revenue_ttm"]) else None

    if de_curr is not None and de_curr < 1.0 and (cr_curr or 0) >= 1.2:
        fin_health = "강함"
    elif de_curr is not None and de_curr < 2.0:
        fin_health = "보통"
    else:
        fin_health = "주의"

    pt_avg_fmt = _fmt_price(pt_avg, currency)
    if pt_upside is not None and pt_upside >= 10:
        s6_status = "pass"
        s6_summary = f"애널리스트 평균 목표주가 {pt_avg_fmt} (현재가 대비 {pt_upside:+.1f}%)로 상승 여력이 확인됩니다."
    elif pt_upside is not None and pt_upside >= -5:
        s6_status = "warn"
        s6_summary = f"애널리스트 평균 목표주가 {pt_avg_fmt} (현재가 대비 {pt_upside:+.1f}%)로 적정가 부근에서 거래 중입니다."
    else:
        s6_status = "fail" if pt_upside is not None else "neutral"
        s6_summary = f"애널리스트 목표주가({pt_avg_fmt})가 현재가보다 낮거나 목표가 데이터가 부족합니다."

    # ---------------- STEP 7: 벤저민 그레이엄 적정 주가 공식 ----------------
    # Method 1: Forward EPS growth geometric mean (StockAnalysis + yfinance)
    fwd_eps_growths = []
    for e in eps_est:
        g = e.get("growth_pct")
        if g is not None and g > -95:
            fwd_eps_growths.append({"period": e["period"], "growth_pct": g})
    if not fwd_eps_growths and sa["forecast_eps_growth_1y"] is not None:
        fwd_eps_growths.append({"period": "FY+1", "growth_pct": sa["forecast_eps_growth_1y"]})

    geom_growth = None
    if fwd_eps_growths:
        prod = 1.0
        valid = True
        for item in fwd_eps_growths:
            factor = 1.0 + item["growth_pct"] / 100.0
            if factor <= 0:
                valid = False
                break
            prod *= factor
        if valid:
            geom_growth = safe_round((prod ** (1.0 / len(fwd_eps_growths)) - 1.0) * 100.0, 2)

    pe_for_graham = trailing_pe if (trailing_pe and trailing_pe > 0) else (forward_pe if (forward_pe and forward_pe > 0) else None)
    pe_basis_label = "현재 PER(TTM)" if (trailing_pe and trailing_pe > 0) else ("Forward PER" if pe_for_graham else "N/A")

    GRAHAM_MAX_GROWTH_PCT = 25.0

    def _calc_graham(g_pct: float | None) -> dict[str, Any]:
        if g_pct is None or pe_for_graham is None or current_price is None or g_pct <= 0:
            return {"available": False, "growth_pct": g_pct, "growth_used_pct": None, "capped": False, "fair_per": None, "fair_price": None, "upside_pct": None}
        capped = g_pct > GRAHAM_MAX_GROWTH_PCT
        g_used = GRAHAM_MAX_GROWTH_PCT if capped else g_pct
        fair_per = safe_round(8.5 + 2.0 * g_used, 2)
        fair_price = safe_round((fair_per / pe_for_graham) * current_price, 2)
        upside = safe_round(((fair_price / current_price) - 1.0) * 100.0, 2)
        return {
            "available": True,
            "growth_pct": g_pct,
            "growth_used_pct": safe_round(g_used, 2),
            "capped": capped,
            "fair_per": fair_per,
            "fair_price": fair_price,
            "upside_pct": upside,
        }

    graham_m1 = _calc_graham(geom_growth)
    graham_m2 = _calc_graham(fv["eps_next_5y_pct"])

    best_graham = graham_m2 if graham_m2.get("fair_price") else graham_m1
    best_graham_price = best_graham.get("fair_price")
    cap_note = f" (장기 성장률 보수적 상한 {GRAHAM_MAX_GROWTH_PCT:.0f}% 적용)" if best_graham.get("capped") else ""
    if best_graham_price and current_price:
        g_fmt = _fmt_price(best_graham_price, currency)
        c_fmt = _fmt_price(current_price, currency)
        if current_price <= best_graham_price:
            s7_status = "pass"
            s7_summary = f"그레이엄 적정 주가({g_fmt}){cap_note}가 현재 주가({c_fmt}) 이상으로 가치투자 공식 기준 저평가 구간입니다."
        elif current_price <= best_graham_price * 1.15:
            s7_status = "warn"
            s7_summary = f"현재 주가({c_fmt})가 보수적 그레이엄 적정가({g_fmt}){cap_note}보다 소폭 높으나 허용 가능한 범위입니다."
        else:
            s7_status = "fail"
            s7_summary = f"현재 주가({c_fmt})가 그레이엄 적정가({g_fmt}){cap_note}를 크게 상회합니다."
    else:
        s7_status = "neutral"
        s7_summary = "양수 PER 또는 향후 EPS 성장률 추정치가 부족해 그레이엄 공식을 직접 적용하기 어렵습니다."

    # ---------------- STEP 8: ROE (자기자본이익률) ----------------
    roe_series = [{"period": r["period"], "roe": r.get("roe_pct"), "debt_to_equity": r.get("debt_to_equity")} for r in ratios_chrono if r.get("roe_pct") is not None]
    roe_vals = [r["roe"] for r in roe_series if r["roe"] is not None]
    roe_curr = fv["roe_pct"] if fv["roe_pct"] is not None else (sa_current_ratio.get("roe_pct") if sa_current_ratio.get("roe_pct") is not None else yfd["roe_pct"])
    roe_avg = safe_round(float(np.mean(roe_vals)), 2) if roe_vals else roe_curr
    roe_std = safe_round(float(np.std(roe_vals)), 2) if len(roe_vals) >= 2 else None
    roe_distorted = (roe_curr is not None and abs(roe_curr) > 150) or (de_curr is not None and (de_curr > 5 or de_curr < 0))

    if roe_distorted:
        s8_status = "warn"
        s8_summary = f"표면 ROE({roe_curr}%)가 자본총계 변동 또는 높은 부채비율(D/E {de_curr})로 왜곡되어 있어 ROIC·현금흐름과 함께 판단해야 합니다."
    elif roe_curr is not None and roe_curr >= 15 and (roe_avg or 0) >= 15 and (de_curr is None or de_curr < 1.5):
        s8_status = "pass"
        s8_summary = f"현재 ROE {roe_curr}% (기간 평균 {roe_avg}%), 부채비율 {de_curr}로 워런 버핏 기준(ROE ≥ 15%, 안정적 재무)을 충족합니다."
    elif roe_curr is not None and roe_curr >= 12:
        s8_status = "warn"
        s8_summary = f"현재 ROE {roe_curr}% (기간 평균 {roe_avg}%)로 양호하나, 부채 수준(D/E {de_curr}) 및 장기 지속성을 점검해야 합니다."
    else:
        s8_status = "fail" if roe_curr is not None else "neutral"
        s8_summary = f"ROE({roe_curr if roe_curr is not None else 'N/A'}%)가 버핏 기준(15% 이상)에 미달합니다."

    # ---------------- STEP 9: ROIC (투하자본이익률) ----------------
    roic_series = [{"period": r["period"], "roic": r.get("roic_pct")} for r in ratios_chrono if r.get("roic_pct") is not None]
    roic_vals = [r["roic"] for r in roic_series if r["roic"] is not None]
    roic_curr = sa_current_ratio.get("roic_pct") if sa_current_ratio.get("roic_pct") is not None else fv["roic_pct"]
    roic_avg = safe_round(float(np.mean(roic_vals)), 2) if roic_vals else roic_curr
    roic_grade, s9_status = classify_roic(roic_curr)
    s9_summary = f"현재 ROIC {roic_curr if roic_curr is not None else 'N/A'}% (기간 평균 {roic_avg if roic_avg is not None else 'N/A'}%) → [{roic_grade}]"

    # Overall Scorecard
    step_statuses = [s1_status, s2_status, s3_status, s4_status, s5_status, s6_status, s7_status, s8_status, s9_status]
    pass_count = sum(1 for st in step_statuses if st == "pass")
    warn_count = sum(1 for st in step_statuses if st == "warn")
    fail_count = sum(1 for st in step_statuses if st == "fail")

    return {
        "ticker": tk,
        "generated_at": datetime.now(timezone(timedelta(hours=9))).strftime("%Y-%m-%d %H:%M KST"),
        "profile": {
            "short_name": yfd["short_name"],
            "long_name": yfd["long_name"],
            "exchange": yfd["exchange"],
            "sector": yfd["sector"],
            "industry": yfd["industry"],
            "website": yfd["website"],
            "currency": yfd["currency"],
            "current_price": current_price,
            "market_cap_usd_b": safe_round(yfd["market_cap"] / 1e9, 2) if yfd["market_cap"] else None,
            "week52_high": yfd["week52_high"],
            "week52_low": yfd["week52_low"],
            "beta": fv["beta"] or yfd["beta"],
            "summary_en": yfd["summary_en"],
        },
        "scorecard": {
            "pass": pass_count,
            "warn": warn_count,
            "fail": fail_count,
            "neutral": 9 - pass_count - warn_count - fail_count,
            "total": 9,
        },
        "steps": {
            "step1_revenue": {
                "title": "1. 매출 성장·안정성",
                "status": s1_status,
                "summary": s1_summary,
                "cagr_pct": rev_cagr,
                "history": income_chrono,
            },
            "step2_analyst_ratings": {
                "title": "2. 애널리스트 매수/매도 의견 추이",
                "status": s2_status,
                "summary": s2_summary,
                "latest_buy_share_pct": buy_share,
                "latest_sell_share_pct": sell_share,
                "monthly": ratings,
                "recent_actions": sa["recent_analyst_actions"],
            },
            "step3_analyst_estimates": {
                "title": "3. 애널리스트 예상 실적",
                "status": s3_status,
                "summary": s3_summary,
                "eps_spread_pct": eps_spread_pct,
                "revenue_estimates": rev_est,
                "eps_estimates": eps_est,
            },
            "step4_per": {
                "title": "4. PER 수준 확인",
                "status": s4_status,
                "summary": s4_summary,
                "current_pe": trailing_pe,
                "forward_pe": forward_pe,
                "historical_avg_pe": hist_pe_avg,
                "history": pe_series,
            },
            "step5_peg_dividend": {
                "title": "5. PEG (성장주) / 배당수익률 확인",
                "status": s5_status,
                "summary": s5_summary,
                "current_peg": peg_current,
                "dividend_yield_pct": div_yield,
                "dividend_ttm_raw": fv["dividend_ttm_raw"],
                "history": peg_series,
            },
            "step6_fair_value": {
                "title": "6. 적정 주가 자료 확인",
                "status": s6_status,
                "summary": s6_summary,
                "analyst_target": {
                    "low": pt_low,
                    "average": pt_avg,
                    "median": pt_med,
                    "high": pt_high,
                    "upside_pct": pt_upside,
                    "num_analysts": yfd["num_analysts"] or (latest_rating["total"] if latest_rating else None),
                },
                "dcf": {**dcf, "upside_pct": dcf_upside},
                "financial_health": {
                    "grade": fin_health,
                    "debt_to_equity": de_curr,
                    "current_ratio": cr_curr,
                    "fcf_margin_pct": fcf_margin,
                },
            },
            "step7_graham": {
                "title": "7. 벤저민 그레이엄 적정 주가 공식",
                "status": s7_status,
                "summary": s7_summary,
                "pe_basis_label": pe_basis_label,
                "pe_used": pe_for_graham,
                "current_price": current_price,
                "method1_geom_avg": {
                    **graham_m1,
                    "inputs": fwd_eps_growths,
                    "source": "StockAnalysis / Yahoo Finance 향후 EPS 성장률 기하평균",
                },
                "method2_finviz_5y": {
                    **graham_m2,
                    "source": "Finviz 향후 5년 EPS 예상 성장률 (EPS next 5Y)",
                },
            },
            "step8_roe": {
                "title": "8. ROE (자기자본이익률)",
                "status": s8_status,
                "summary": s8_summary,
                "current_roe_pct": roe_curr,
                "avg_roe_pct": roe_avg,
                "std_roe_pct": roe_std,
                "debt_to_equity": de_curr,
                "distorted": roe_distorted,
                "history": roe_series,
            },
            "step9_roic": {
                "title": "9. ROIC (투하자본이익률)",
                "status": s9_status,
                "summary": s9_summary,
                "current_roic_pct": roic_curr,
                "avg_roic_pct": roic_avg,
                "grade": roic_grade,
                "history": roic_series,
            },
        },
        "sources": {
            "stockanalysis": sa["source_urls"],
            "finviz": fv["source_url"],
            "yahoo_finance": yfd["source_url"],
        },
        "raw_news": yfd["news"],
    }
