"""
Main CLI entrypoint for Rich Haedal Stock Analysis.
Usage:
    python scripts/analyze_stock.py AVGO
    python scripts/analyze_stock.py 앤스로픽 --publish-notion
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import requests

# Ensure scripts directory is importable when invoked from repo root
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fetch_qual import build_qual_report
from fetch_quant import build_quant_report
from publish_notion import publish_to_notion

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "docs" / "data"
REPORTS_DIR = DATA_DIR / "reports"
INDEX_PATH = DATA_DIR / "index.json"

KOREAN_TICKER_MAP = {
    "앤스로픽": "ANT",
    "anthropic": "ANT",
    "브로드컴": "AVGO",
    "broadcom": "AVGO",
    "마이크로소프트": "MSFT",
    "아마존": "AMZN",
    "엔비디아": "NVDA",
    "애플": "AAPL",
    "구글": "GOOGL",
    "알파벳": "GOOGL",
    "메타": "META",
    "테슬라": "TSLA",
    "넷플릭스": "NFLX",
    "팔란티어": "PLTR",
    "티에스엠씨": "TSM",
    "에이에스엠엘": "ASML",
    "일라이릴리": "LLY",
    "코스트코": "COST",
    "버크셔": "BRK-B",
}


def resolve_ticker(query: str) -> str:
    """Resolve Korean/English company name or ticker to a US stock ticker."""
    q = query.strip()
    if q.lower() in KOREAN_TICKER_MAP:
        return KOREAN_TICKER_MAP[q.lower()]
    if q in KOREAN_TICKER_MAP:
        return KOREAN_TICKER_MAP[q]
    # If already looks like a clean ticker (1-5 uppercase ASCII letters)
    if q.isascii() and 1 <= len(q) <= 6 and all(c.isalnum() or c in ".-" for c in q):
        return q.upper()
    # Fallback: Yahoo Finance search API
    try:
        r = requests.get(
            "https://query1.finance.yahoo.com/v1/finance/search",
            params={"q": q, "quotesCount": 5, "newsCount": 0},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=10,
        )
        if r.status_code == 200:
            for item in r.json().get("quotes", []):
                if item.get("quoteType") == "EQUITY" and item.get("symbol"):
                    return str(item["symbol"]).upper()
    except Exception:
        pass
    return q.upper()


def update_index(report: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)

    existing: list[dict] = []
    if INDEX_PATH.exists():
        try:
            existing = json.loads(INDEX_PATH.read_text(encoding="utf-8")).get("reports", [])
        except Exception:
            existing = []

    tk = report["ticker"]
    prof = report["profile"]
    st = report["steps"]
    entry = {
        "ticker": tk,
        "name": prof["short_name"],
        "sector": prof["sector"],
        "industry": prof["industry"],
        "current_price": prof["current_price"],
        "market_cap_usd_b": prof["market_cap_usd_b"],
        "generated_at": report["generated_at"],
        "scorecard": report["scorecard"],
        "pe": st["step4_per"]["current_pe"],
        "forward_pe": st["step4_per"]["forward_pe"],
        "peg": st["step5_peg_dividend"]["current_peg"],
        "roe_pct": st["step8_roe"]["current_roe_pct"],
        "roic_pct": st["step9_roic"]["current_roic_pct"],
        "target_price": st["step6_fair_value"]["analyst_target"]["average"],
        "target_upside_pct": st["step6_fair_value"]["analyst_target"]["upside_pct"],
        "graham_price": st["step7_graham"]["method2_finviz_5y"]["fair_price"] or st["step7_graham"]["method1_geom_avg"]["fair_price"],
        "one_liner": report["qualitative"].get("one_liner", ""),
        "notion_published": bool(report.get("notion_published") or report.get("notion_url")),
        "notion_url": report.get("notion_url"),
    }

    filtered = [e for e in existing if e.get("ticker") != tk]
    filtered.insert(0, entry)
    INDEX_PATH.write_text(
        json.dumps({"updated_at": report["generated_at"], "reports": filtered}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Analyze a stock using the 9-step Haedal framework.")
    parser.add_argument("query", help="Ticker or company name (e.g. AVGO, ANT, 앤스로픽)")
    parser.add_argument("--qual-file", help="Optional JSON file with curated qualitative analysis", default=None)
    parser.add_argument("--notion-url", help="Optional existing Notion URL to attach", default=None)
    parser.add_argument("--publish-notion", action="store_true", help="Publish report to Notion via API")
    args = parser.parse_args()

    ticker = resolve_ticker(args.query)
    print(f"[1/4] Collecting 9-step quantitative data for {ticker}...")
    quant = build_quant_report(ticker)

    override_qual = None
    if args.qual_file:
        override_qual = json.loads(Path(args.qual_file).read_text(encoding="utf-8"))

    print(f"[2/4] Collecting SEC IR / brokerage news & qualitative analysis for {ticker}...")
    qual = build_qual_report(quant, override_qual=override_qual)

    expose_notion_url = os.getenv("EXPOSE_NOTION_URL", "false").strip().lower() == "true"
    report = {
        **quant,
        "qualitative": qual,
        "notion_published": bool(args.notion_url),
        "notion_url": args.notion_url if expose_notion_url else None,
    }
    report.pop("raw_news", None)

    if args.publish_notion:
        print(f"[3/4] Publishing {ticker} report to Notion...")
        url = publish_to_notion(report)
        if url:
            report["notion_published"] = True
            report["notion_url"] = url if expose_notion_url else None
    else:
        print("[3/4] Skipping Notion API publish (--publish-notion not set).")

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = REPORTS_DIR / f"{ticker}.json"
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    update_index(report)
    print(f"[4/4] Saved report -> {out_path} and updated {INDEX_PATH}")


if __name__ == "__main__":
    main()
