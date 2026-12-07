"""
Deterministically rebuild docs/data/index.json from all docs/data/reports/*.json files.
Prevents merge conflicts when multiple GitHub Actions runs finish concurrently.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "docs" / "data"
REPORTS_DIR = DATA_DIR / "reports"
INDEX_PATH = DATA_DIR / "index.json"


def build_entry(report: dict) -> dict:
    tk = report["ticker"]
    prof = report.get("profile") or {}
    st = report.get("steps") or {}
    s4 = st.get("step4_per") or {}
    s5 = st.get("step5_peg_dividend") or {}
    s6 = st.get("step6_fair_value") or {}
    s7 = st.get("step7_graham") or {}
    s8 = st.get("step8_roe") or {}
    s9 = st.get("step9_roic") or {}
    pt = s6.get("analyst_target") or {}
    m1 = s7.get("method1_geom_avg") or {}
    m2 = s7.get("method2_finviz_5y") or {}
    qual = report.get("qualitative") or {}
    return {
        "ticker": tk,
        "name": prof.get("short_name") or tk,
        "name_ko": report.get("name_ko"),
        "sector": prof.get("sector") or "N/A",
        "industry": prof.get("industry") or "N/A",
        "currency": prof.get("currency") or "USD",
        "current_price": prof.get("current_price"),
        "market_cap_usd_b": prof.get("market_cap_usd_b"),
        "generated_at": report.get("generated_at") or "",
        "scorecard": report.get("scorecard") or {"pass": 0, "warn": 0, "fail": 0, "neutral": 9, "total": 9},
        "pe": s4.get("current_pe"),
        "forward_pe": s4.get("forward_pe"),
        "peg": s5.get("current_peg"),
        "roe_pct": s8.get("current_roe_pct"),
        "roic_pct": s9.get("current_roic_pct"),
        "target_price": pt.get("average"),
        "target_upside_pct": pt.get("upside_pct"),
        "graham_price": m2.get("fair_price") or m1.get("fair_price"),
        "one_liner": qual.get("one_liner") or "",
        "notion_published": bool(report.get("notion_published") or report.get("notion_url")),
        "notion_url": report.get("notion_url"),
    }


def main() -> None:
    entries: list[dict] = []
    if REPORTS_DIR.exists():
        for p in sorted(REPORTS_DIR.glob("*.json")):
            try:
                report = json.loads(p.read_text(encoding="utf-8"))
                if report.get("ticker"):
                    entries.append(build_entry(report))
            except Exception as exc:
                print(f"[warn] Skipping unreadable report {p.name}: {exc}", file=sys.stderr)

    entries.sort(key=lambda e: str(e.get("generated_at") or ""), reverse=True)
    updated_at = entries[0]["generated_at"] if entries else datetime.now(timezone(timedelta(hours=9))).strftime("%Y-%m-%d %H:%M KST")
    INDEX_PATH.write_text(
        json.dumps({"updated_at": updated_at, "reports": entries}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"[ok] Rebuilt {INDEX_PATH} with {len(entries)} reports.")


if __name__ == "__main__":
    main()
