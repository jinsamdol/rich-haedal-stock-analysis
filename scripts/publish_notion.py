"""
Publish a generated stock analysis report JSON directly to Notion via REST API.
Requires NOTION_TOKEN and NOTION_PARENT_PAGE_ID environment variables.
Security: validates UUID/URLs, never logs tokens or private Notion URLs to CI stdout.
"""
from __future__ import annotations

import os
import re
from typing import Any
from urllib.parse import urlparse

import requests

NOTION_API = "https://api.notion.com/v1/pages"
NOTION_VERSION = "2022-06-28"
UUID_RE = re.compile(r"^[0-9a-fA-F]{32}$|^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

STATUS_EMOJI = {"pass": "✅ 충족", "warn": "⚠️ 유의", "fail": "❌ 불충족", "neutral": "➖ 참고"}


def _safe_http_url(url: str | None) -> str | None:
    if not url or not isinstance(url, str):
        return None
    u = url.strip()
    try:
        parsed = urlparse(u)
        if parsed.scheme in ("http", "https") and parsed.netloc:
            return u
    except Exception:
        return None
    return None


def _strip_notion_query(url: str | None) -> str | None:
    safe = _safe_http_url(url)
    if not safe:
        return None
    parsed = urlparse(safe)
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}"


def _rt(text: str, bold: bool = False, url: str | None = None) -> dict[str, Any]:
    obj: dict[str, Any] = {"type": "text", "text": {"content": str(text)[:1900]}}
    safe_link = _safe_http_url(url)
    if safe_link:
        obj["text"]["link"] = {"url": safe_link}
    if bold:
        obj["annotations"] = {"bold": True}
    return obj


def _h2(text: str) -> dict[str, Any]:
    return {"object": "block", "type": "heading_2", "heading_2": {"rich_text": [_rt(text)]}}


def _h3(text: str) -> dict[str, Any]:
    return {"object": "block", "type": "heading_3", "heading_3": {"rich_text": [_rt(text)]}}


def _p(text: str, bold: bool = False) -> dict[str, Any]:
    return {"object": "block", "type": "paragraph", "paragraph": {"rich_text": [_rt(text, bold=bold)]}}


def _callout(text: str, emoji: str = "📌") -> dict[str, Any]:
    return {
        "object": "block",
        "type": "callout",
        "callout": {"rich_text": [_rt(text)], "icon": {"type": "emoji", "emoji": emoji}},
    }


def _bullet(text: str, bold_prefix: str = "", url: str | None = None) -> dict[str, Any]:
    rts = []
    if bold_prefix:
        rts.append(_rt(bold_prefix + ": ", bold=True))
    rts.append(_rt(text, url=url))
    return {"object": "block", "type": "bulleted_list_item", "bulleted_list_item": {"rich_text": rts}}


def publish_to_notion(report: dict[str, Any]) -> str | None:
    """Create a Notion subpage under NOTION_PARENT_PAGE_ID and return its sanitized URL."""
    token = os.getenv("NOTION_TOKEN", "").strip()
    parent_id = os.getenv("NOTION_PARENT_PAGE_ID", "").strip()
    if not token or not parent_id:
        print("[info] NOTION_TOKEN or NOTION_PARENT_PAGE_ID not set; skipping Notion publish.")
        return None
    if not UUID_RE.fullmatch(parent_id):
        print("[error] NOTION_PARENT_PAGE_ID is not a valid Notion UUID; skipping Notion publish.")
        return None

    tk = report["ticker"]
    prof = report["profile"]
    sc = report["scorecard"]
    steps = report["steps"]
    qual = report["qualitative"]

    cur = str(prof.get("currency") or "USD").upper()

    def _pfmt(v: Any) -> str:
        if v is None:
            return "N/A"
        return f"₩{round(float(v)):,}" if cur == "KRW" else f"${float(v):,.2f}"

    mcap_b = prof.get("market_cap_usd_b")
    mcap_str = (
        f"{mcap_b / 1000:,.1f}조원" if (mcap_b is not None and cur == "KRW")
        else (f"${mcap_b:,.1f}B" if mcap_b is not None else "N/A")
    )

    gen_at = str(report.get("generated_at", ""))
    m_ym = re.match(r"^(\d{4})-(\d{2})", gen_at)
    ym_tag = f"[{m_ym.group(1)[2:]}.{m_ym.group(2)}] " if m_ym else ""
    display_name = report.get("name_ko") or prof.get("short_name") or tk
    title = f"{ym_tag}{display_name} ({tk}) — 9단계 종목 분석 리포트"
    blocks: list[dict[str, Any]] = [
        _callout(
            f"{qual.get('one_liner', '')}\n"
            f"현재가: {_pfmt(prof.get('current_price'))} | 시가총액: {mcap_str} | "
            f"9단계 통과: {sc['pass']}충족 / {sc['warn']}유의 / {sc['fail']}불충족 ({report['generated_at']})",
            emoji="📊",
        ),
        _h2("정량 분석 (9가지 기준)"),
    ]

    for key in [
        "step1_revenue", "step2_analyst_ratings", "step3_analyst_estimates",
        "step4_per", "step5_peg_dividend", "step6_fair_value",
        "step7_graham", "step8_roe", "step9_roic",
    ]:
        st = steps[key]
        blocks.append(_h3(f"{st['title']}  [{STATUS_EMOJI.get(st['status'], '➖')}]"))
        blocks.append(_p(st["summary"]))
        if key == "step7_graham":
            m1 = st["method1_geom_avg"]
            m2 = st["method2_finviz_5y"]
            if m1.get("available"):
                cap_s = f" (상한 {m1['growth_used_pct']}% 적용)" if m1.get("capped") else ""
                blocks.append(_bullet(f"기대성장률 {m1['growth_pct']}%{cap_s} → 적정 PER {m1['fair_per']}배 → 적정 주가 {_pfmt(m1['fair_price'])} ({m1['upside_pct']:+.1f}%)", "방법① 기하평균"))
            if m2.get("available"):
                cap_s = f" (상한 {m2['growth_used_pct']}% 적용)" if m2.get("capped") else ""
                blocks.append(_bullet(f"기대성장률 {m2['growth_pct']}%{cap_s} → 적정 PER {m2['fair_per']}배 → 적정 주가 {_pfmt(m2['fair_price'])} ({m2['upside_pct']:+.1f}%)", "방법② Finviz 5Y"))

    blocks.append(_h2("정성 분석 (IR · 증권사 리포트 종합)"))
    blocks.append(_p(qual.get("business_overview", "")))

    if qual.get("recent_issues"):
        blocks.append(_h3("관련 이슈"))
        for item in qual["recent_issues"][:5]:
            blocks.append(_bullet(item.get("detail", ""), item.get("title", "")))

    if qual.get("key_risks"):
        blocks.append(_h3("핵심 리스크"))
        for item in qual["key_risks"][:5]:
            blocks.append(_bullet(item.get("detail", ""), item.get("title", "")))

    if qual.get("growth_drivers"):
        blocks.append(_h3("미래 수익 모델 및 매출 성장 동력"))
        for item in qual["growth_drivers"][:5]:
            blocks.append(_bullet(item.get("detail", ""), item.get("title", "")))

    mx = qual.get("multiple_expansion")
    if isinstance(mx, dict) and mx.get("summary"):
        blocks.append(_h3(f"📈 시장 기대감 & 멀티플 확장 매력도 [{mx.get('verdict', '')}]"))
        blocks.append(_p(mx.get("summary", "")))
        for c in (mx.get("catalysts") or [])[:4]:
            blocks.append(_bullet(str(c), "멀티플 정당화 근거"))
        if mx.get("watch_out"):
            blocks.append(_bullet(mx["watch_out"], "멀티플 축소 경계 트리거"))

    thesis = qual.get("investment_thesis", {})
    if thesis:
        blocks.append(_h3("투자 매력 및 종합 전략"))
        if thesis.get("short_term"):
            blocks.append(_bullet(thesis["short_term"], "단기"))
        if thesis.get("long_term"):
            blocks.append(_bullet(thesis["long_term"], "중장기"))
        if thesis.get("strategy"):
            blocks.append(_callout(thesis["strategy"], emoji="💡"))

    blocks.append(_h3("참고 출처 (데이터 · SEC IR · 리포트)"))
    blocks.append(_bullet("StockAnalysis", url=report["sources"]["stockanalysis"]["overview"]))
    blocks.append(_bullet("Finviz", url=report["sources"]["finviz"]))
    for f in qual.get("sec_filings", [])[:3]:
        blocks.append(_bullet(f"SEC {f['form']} ({f['date']})", url=f["url"]))

    # Notion allows max 100 children blocks in initial create call
    payload = {
        "parent": {"page_id": parent_id},
        "properties": {"title": {"title": [{"text": {"content": title}}]}},
        "children": blocks[:95],
    }
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Notion-Version": NOTION_VERSION,
    }
    try:
        r = requests.post(NOTION_API, headers=headers, json=payload, timeout=30)
    except Exception as exc:
        print(f"[error] Notion request failed: {type(exc).__name__}")
        return None

    if r.status_code in (200, 201):
        clean_url = _strip_notion_query(r.json().get("url"))
        # Never print raw Notion page URL in public CI logs
        print(f"[ok] Published {tk} report to Notion successfully.")
        return clean_url

    err_code = ""
    try:
        err_code = str(r.json().get("code", ""))
    except Exception:
        pass
    print(f"[error] Notion publish failed (HTTP {r.status_code}, code={err_code or 'unknown'}).")
    return None
