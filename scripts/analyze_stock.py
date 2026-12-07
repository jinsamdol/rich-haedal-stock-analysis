"""
Main CLI entrypoint for Rich Haedal Stock Analysis.
Usage:
    python scripts/analyze_stock.py AVGO
    python scripts/analyze_stock.py 모더나 --publish-notion
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

# Ensure scripts directory is importable when invoked from repo root
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fetch_qual import build_qual_report
from fetch_quant import build_quant_report
from publish_notion import publish_to_notion
from review_report import review_report

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "docs" / "data"
REPORTS_DIR = DATA_DIR / "reports"
INDEX_PATH = DATA_DIR / "index.json"
JOBS_PATH = DATA_DIR / "jobs.json"

KOREAN_TICKER_MAP = {
    "앤스로픽": "ANT",
    "anthropic": "ANT",
    "브로드컴": "AVGO",
    "broadcom": "AVGO",
    "모더나": "MRNA",
    "moderna": "MRNA",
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
    "오라클": "ORCL",
    "어도비": "ADBE",
    "세일즈포스": "CRM",
    "인텔": "INTC",
    "퀄컴": "QCOM",
    "마이크론": "MU",
    "화이자": "PFE",
    "존슨앤존슨": "JNJ",
    "유나이티드헬스": "UNH",
    "비자": "V",
    "마스터카드": "MA",
    "월마트": "WMT",
    "코카콜라": "KO",
    "스타벅스": "SBUX",
    "나이키": "NKE",
    "디즈니": "DIS",
    "우버": "UBER",
    "에어비앤비": "ABNB",
    "코인베이스": "COIN",
    "스노우플레이크": "SNOW",
    "크라우드스트라이크": "CRWD",
    "팔로알토": "PANW",
    "아이온큐": "IONQ",
    "노보노디스크": "NVO",
}

TICKER_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,9}$")


def _yahoo_search_ticker(query: str) -> str | None:
    try:
        r = requests.get(
            "https://query1.finance.yahoo.com/v1/finance/search",
            params={"q": query, "quotesCount": 6, "newsCount": 0},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=10,
        )
        if r.status_code == 200:
            for item in r.json().get("quotes", []):
                sym = str(item.get("symbol") or "").upper()
                if item.get("quoteType") == "EQUITY" and TICKER_RE.fullmatch(sym):
                    return sym
    except Exception:
        pass
    return None


def _korean_to_english_via_wikipedia(query: str) -> str | None:
    """Resolve an arbitrary Korean company name to its English title via Korean Wikipedia langlinks."""
    try:
        r = requests.get(
            "https://ko.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "generator": "search",
                "gsrsearch": query,
                "gsrlimit": 3,
                "prop": "langlinks",
                "lllang": "en",
                "format": "json",
            },
            headers={"User-Agent": "RichHaedalStockAnalysis/1.0"},
            timeout=10,
        )
        if r.status_code == 200:
            pages = (r.json().get("query") or {}).get("pages") or {}
            for page in pages.values():
                lls = page.get("langlinks") or []
                if lls and lls[0].get("*"):
                    return str(lls[0]["*"]).strip()
    except Exception:
        pass
    return None


def resolve_ticker(query: str) -> str:
    """Resolve Korean/English company name or ticker to a validated US stock ticker."""
    q = query.strip()
    if not q:
        raise ValueError("Empty ticker/company query.")

    if q in KOREAN_TICKER_MAP:
        return KOREAN_TICKER_MAP[q]
    if q.lower() in KOREAN_TICKER_MAP:
        return KOREAN_TICKER_MAP[q.lower()]

    # Already looks like a clean ASCII ticker (e.g. AVGO, BRK-B)
    if q.isascii() and TICKER_RE.fullmatch(q.upper()) and " " not in q:
        return q.upper()

    # Try Yahoo Finance Search directly (handles English names like "Moderna" or "Broadcom")
    direct = _yahoo_search_ticker(q)
    if direct:
        return direct

    # If non-ASCII (e.g. Korean name not in map), translate via Korean Wikipedia -> English -> Yahoo Search
    if not q.isascii():
        en_name = _korean_to_english_via_wikipedia(q)
        if en_name:
            # Strip parenthetical disambiguation like "Moderna (company)"
            en_clean = re.sub(r"\s*\([^)]*\)\s*", " ", en_name).strip()
            found = _yahoo_search_ticker(en_clean)
            if found:
                print(f"[info] Resolved '{q}' -> '{en_clean}' -> {found}")
                return found

    raise ValueError(
        f"'{q}'에 해당하는 상장 주식 티커를 찾지 못했습니다. 정확한 영문 티커(예: MRNA, AVGO, NVDA)로 입력해 주세요."
    )


def lookup_korean_name(ticker: str) -> str | None:
    sym_path = DATA_DIR / "symbols.json"
    if not sym_path.exists():
        return None
    try:
        tk_up = ticker.upper()
        for row in json.loads(sym_path.read_text(encoding="utf-8")).get("symbols", []):
            if str(row[0]).upper() == tk_up and len(row) >= 3 and row[2]:
                return str(row[2]).split(" ")[0].strip()
    except Exception:
        return None
    return None


def record_job_status(ticker: str, name: str, status: str, reason: str = "") -> None:
    """Persist latest job outcome (success/error + reason) to docs/data/jobs.json for UI visibility."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone(timedelta(hours=9))).strftime("%Y-%m-%d %H:%M KST")
    existing: list[dict] = []
    if JOBS_PATH.exists():
        try:
            existing = json.loads(JOBS_PATH.read_text(encoding="utf-8")).get("jobs", [])
        except Exception:
            existing = []
    entry = {
        "ticker": ticker,
        "name": name or ticker,
        "status": status,  # "success" | "error"
        "reason": reason[:300] if reason else "",
        "updated_at": now,
    }
    filtered = [j for j in existing if j.get("ticker") != ticker]
    filtered.insert(0, entry)
    JOBS_PATH.write_text(
        json.dumps({"updated_at": now, "jobs": filtered[:15]}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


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
        "name_ko": report.get("name_ko"),
        "sector": prof["sector"],
        "industry": prof["industry"],
        "currency": prof.get("currency", "USD"),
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
    parser.add_argument("query", help="Ticker or company name (e.g. AVGO, ANT, 모더나)")
    parser.add_argument("--qual-file", help="Optional JSON file with curated qualitative analysis", default=None)
    parser.add_argument("--notion-url", help="Optional existing Notion URL to attach", default=None)
    parser.add_argument("--publish-notion", action="store_true", help="Publish report to Notion via API")
    parser.add_argument("--strict-review", action="store_true", help="Abort before saving/deploying if pre-deploy review fails")
    args = parser.parse_args()

    try:
        ticker = resolve_ticker(args.query)
    except ValueError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        record_job_status(args.query.strip(), args.query.strip(), "error", str(exc))
        sys.exit(1)

    display_ko = lookup_korean_name(ticker) or ticker
    try:
        print(f"[1/4] Collecting 9-step quantitative data for {ticker}...")
        quant = build_quant_report(ticker)

        # Guard against saving completely empty/invalid ticker reports
        prof = quant["profile"]
        if prof.get("current_price") is None and prof.get("market_cap_usd_b") is None and not quant["steps"]["step1_revenue"]["history"]:
            msg = f"'{ticker}'의 시세 및 재무 데이터를 출처에서 찾지 못했습니다. 상장 여부 또는 티커를 확인해 주세요."
            print(f"[error] {msg}", file=sys.stderr)
            record_job_status(ticker, display_ko, "error", msg)
            sys.exit(1)

        override_qual = None
        if args.qual_file:
            override_qual = json.loads(Path(args.qual_file).read_text(encoding="utf-8"))

        print(f"[2/4] Collecting SEC IR / brokerage news & qualitative analysis for {ticker}...")
        qual = build_qual_report(quant, override_qual=override_qual)

        expose_notion_url = os.getenv("EXPOSE_NOTION_URL", "false").strip().lower() == "true"
        report = {
            **quant,
            "name_ko": lookup_korean_name(ticker),
            "qualitative": qual,
            "notion_published": bool(args.notion_url),
            "notion_url": args.notion_url if expose_notion_url else None,
        }
        report.pop("raw_news", None)

        print(f"[3/5] Running pre-deploy source & content review for {ticker}...")
        rev = review_report(report)
        report["review"] = rev
        print(f"      Review result: {rev['status']} ({rev['reviewer']}) — {rev['summary']}")
        if args.strict_review and rev["status"] == "fail":
            issue_txt = "; ".join(f"[{i.get('section')}] {i.get('detail')}" for i in rev.get("issues", [])[:3])
            msg = f"배포 전 자동 검토(Gemini/규칙)에서 오류가 발견되어 차단됨: {issue_txt or rev.get('summary')}"
            print(f"[error] {msg}", file=sys.stderr)
            record_job_status(ticker, report.get("name_ko") or prof.get("short_name") or ticker, "error", msg)
            sys.exit(1)

        if args.publish_notion:
            print(f"[4/5] Publishing {ticker} report to Notion...")
            url = publish_to_notion(report)
            if url:
                report["notion_published"] = True
                report["notion_url"] = url if expose_notion_url else None
        else:
            print("[4/5] Skipping Notion API publish (--publish-notion not set).")

        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        out_path = REPORTS_DIR / f"{ticker}.json"
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        update_index(report)
        record_job_status(ticker, report.get("name_ko") or prof.get("short_name") or ticker, "success", rev.get("summary", ""))
        print(f"[5/5] Saved report -> {out_path} and updated {INDEX_PATH}")
    except SystemExit:
        raise
    except Exception as exc:
        msg = f"분석 처리 중 예외 발생 ({type(exc).__name__}): {str(exc)[:180]}"
        print(f"[error] {msg}", file=sys.stderr)
        record_job_status(ticker, display_ko, "error", msg)
        sys.exit(1)


if __name__ == "__main__":
    main()
