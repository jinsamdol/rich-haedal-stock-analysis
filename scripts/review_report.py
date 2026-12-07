"""
Pre-Deploy Source & Content Review Gate.
1. Deterministic rule-based integrity checks (always runs).
2. Gemini API independent fact, source, and consistency audit (runs when GEMINI_API_KEY is set).
Can be called from analyze_stock.py or standalone:
    python scripts/review_report.py docs/data/reports/AVGO.json --strict
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests


def _valid_http_url(url: Any) -> bool:
    if not isinstance(url, str) or not url.strip():
        return False
    try:
        p = urlparse(url.strip())
        return p.scheme in ("http", "https") and bool(p.netloc)
    except Exception:
        return False


def run_rule_checks(report: dict[str, Any]) -> list[dict[str, str]]:
    """Deterministic sanity, unit, and source URL checks."""
    issues: list[dict[str, str]] = []
    prof = report.get("profile") or {}
    sc = report.get("scorecard") or {}
    steps = report.get("steps") or {}
    currency = str(prof.get("currency") or "USD").upper()

    # 1. Core price/profile sanity
    if prof.get("current_price") is None:
        issues.append({"severity": "high", "section": "기본 정보", "detail": "현재 주가(current_price)가 누락되었습니다."})

    # 2. Scorecard sum check
    total_sum = sum(int(sc.get(k) or 0) for k in ("pass", "warn", "fail", "neutral"))
    if total_sum != 9:
        issues.append({"severity": "high", "section": "9단계 스코어카드", "detail": f"판정 합계가 9가 아닙니다 (현재 {total_sum})."})

    # 3. Currency consistency check in summaries
    if currency == "KRW":
        for k in ("step6_fair_value", "step7_graham"):
            txt = str((steps.get(k) or {}).get("summary") or "")
            if "$" in txt:
                issues.append({"severity": "high", "section": k, "detail": "원화(KRW) 종목 요약 문구에 달러($) 기호가 혼입되었습니다."})

    # 4. Negative CAGR contradiction check
    s1 = steps.get("step1_revenue") or {}
    if isinstance(s1.get("cagr_pct"), (int, float)) and s1["cagr_pct"] < 0 and s1.get("status") in ("pass", "warn"):
        issues.append({"severity": "medium", "section": "1. 매출 성장", "detail": f"매출 CAGR이 음수({s1['cagr_pct']}%)인데 판정이 {s1.get('status')}로 되어 있습니다."})

    # 5. Source URL integrity
    sources = report.get("sources") or {}
    sa_urls = sources.get("stockanalysis") or {}
    if not _valid_http_url(sa_urls.get("overview")) or not _valid_http_url(sources.get("yahoo_finance")):
        issues.append({"severity": "medium", "section": "출처 링크", "detail": "핵심 데이터 출처 URL(StockAnalysis/Yahoo Finance)이 누락되거나 유효하지 않습니다."})

    # 6. Check for literal NaN / None leaks in summaries
    for k, st in steps.items():
        summary = str((st or {}).get("summary") or "")
        if "None" in summary or "NaN" in summary:
            issues.append({"severity": "high", "section": k, "detail": f"요약 문구에 미처리 값(None/NaN)이 포함되어 있습니다: {summary[:80]}"})

    return issues


def _discover_gemini_flash_model(api_key: str) -> str | None:
    try:
        r = requests.get(
            "https://generativelanguage.googleapis.com/v1beta/models",
            headers={"x-goog-api-key": api_key},
            timeout=15,
        )
        if r.status_code != 200:
            return None
        candidates = []
        for m in r.json().get("models", []):
            name = str(m.get("name") or "")
            methods = m.get("supportedGenerationMethods") or []
            if "generateContent" not in methods:
                continue
            short = name.replace("models/", "")
            low = short.lower()
            if "flash" in low and "tts" not in low and "image" not in low and "audio" not in low and "thinking" not in low:
                candidates.append(short)
        for pref in ("gemini-flash-latest", "gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash", "gemini-3.1-flash-lite", "gemini-2.5-flash"):
            if pref in candidates:
                return pref
        return sorted(candidates, reverse=True)[0] if candidates else None
    except Exception:
        return None


def run_gemini_review(report: dict[str, Any], rule_issues: list[dict[str, str]]) -> dict[str, Any] | None:
    """Ask Gemini API to audit factual consistency, source backing, and anomalies before deployment."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None

    model = os.getenv("GEMINI_MODEL", "gemini-flash-latest").strip() or "gemini-flash-latest"
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    prof = report.get("profile") or {}
    steps = report.get("steps") or {}
    qual = report.get("qualitative") or {}

    compact_payload = {
        "ticker": report.get("ticker"),
        "name": prof.get("long_name") or prof.get("short_name"),
        "currency": prof.get("currency"),
        "current_price": prof.get("current_price"),
        "market_cap_usd_b": prof.get("market_cap_usd_b"),
        "scorecard": report.get("scorecard"),
        "step_summaries": {k: {"status": v.get("status"), "summary": v.get("summary")} for k, v in steps.items() if isinstance(v, dict)},
        "key_metrics": {
            "rev_cagr_pct": (steps.get("step1_revenue") or {}).get("cagr_pct"),
            "buy_share_pct": (steps.get("step2_analyst_ratings") or {}).get("latest_buy_share_pct"),
            "pe": (steps.get("step4_per") or {}).get("current_pe"),
            "forward_pe": (steps.get("step4_per") or {}).get("forward_pe"),
            "peg": (steps.get("step5_peg_dividend") or {}).get("current_peg"),
            "target_avg": ((steps.get("step6_fair_value") or {}).get("analyst_target") or {}).get("average"),
            "dcf_fair_value": ((steps.get("step6_fair_value") or {}).get("dcf") or {}).get("fair_value"),
            "graham_m1": (steps.get("step7_graham") or {}).get("method1_geom_avg"),
            "graham_m2": (steps.get("step7_graham") or {}).get("method2_finviz_5y"),
            "roe_pct": (steps.get("step8_roe") or {}).get("current_roe_pct"),
            "roic_pct": (steps.get("step9_roic") or {}).get("current_roic_pct"),
        },
        "qualitative": {
            "one_liner": qual.get("one_liner"),
            "business_overview": qual.get("business_overview"),
            "recent_issues": qual.get("recent_issues"),
            "key_risks": qual.get("key_risks"),
            "growth_drivers": qual.get("growth_drivers"),
            "multiple_expansion": qual.get("multiple_expansion"),
            "investment_thesis": qual.get("investment_thesis"),
        },
        "sources": report.get("sources"),
        "sec_filings_count": len(qual.get("sec_filings") or []),
        "news_titles": [n.get("title") for n in (qual.get("news_ko") or [])[:4] + (qual.get("news_en") or [])[:4]],
        "rule_engine_issues": rule_issues,
    }

    prompt = f"""
당신은 주식 분석 리포트 배포 전 최종 품질을 검증하는 독립 감사자(Fact & Source Auditor)입니다.
아래 리포트 JSON과 수집된 출처/뉴스 목록을 대조해 배포 전 검토 결과를 JSON으로 작성하세요.

[검토 기준]
1. 정량 수치와 요약/정성 서술 간 모순이 없는지 확인 (예: 매출 감소인데 성장한다고 쓰거나, 적자인데 저PER이라고 서술).
2. 정성 분석의 주장이 수집된 출처·SEC 공시·뉴스·정량 지표로 뒷받침되는지(환각/근거 없는 단정 여부) 점검.
3. 통화(USD/KRW)·단위·계산식 이상치가 없는지 확인.
4. status 판정 기준:
   - "pass": 중대한 모순이나 오류 없이 배포 가능
   - "warn": 배포는 가능하나 투자자가 참고할 주의사항·보완 포인트 존재
   - "fail": 명백한 수치 모순, 심각한 환각, 잘못된 통화/데이터로 배포 중단 필요

[검토 대상 데이터]
{json.dumps(compact_payload, ensure_ascii=False)}

반드시 아래 JSON 스키마만 순수 JSON으로 반환하세요:
{{
  "status": "pass | warn | fail",
  "summary": "1~2문장의 전반적 검토 결론 (자연스러운 한국어)",
  "source_verification": "출처 근거성 및 데이터 일관성에 대한 1~2문장 평가",
  "issues": [
    {{"severity": "high | medium | low", "section": "항목명", "detail": "구체적 지적 또는 확인 사항"}}
  ]
}}
"""
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
    }
    try:
        r = requests.post(
            url,
            headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
            json=payload,
            timeout=45,
        )
        if r.status_code == 404:
            fallback_model = _discover_gemini_flash_model(api_key)
            if fallback_model and fallback_model != model:
                print(f"[info] Review model '{model}' returned 404; retrying with auto-discovered '{fallback_model}'")
                model = fallback_model
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
                r = requests.post(
                    url,
                    headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                    json=payload,
                    timeout=45,
                )
        if r.status_code != 200:
            print(f"[warn] Gemini review returned HTTP {r.status_code} (model={model})")
            return None
        text = r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
        if text.startswith("```"):
            text = text.strip("`").lstrip("json").strip()
        parsed = json.loads(text)
        st = str(parsed.get("status") or "warn").lower()
        if st not in ("pass", "warn", "fail"):
            st = "warn"
        return {
            "status": st,
            "reviewer": f"Gemini API ({model}) + Rule Engine",
            "summary": str(parsed.get("summary") or "").strip(),
            "source_verification": str(parsed.get("source_verification") or "").strip(),
            "issues": parsed.get("issues") if isinstance(parsed.get("issues"), list) else [],
        }
    except Exception as exc:
        print(f"[warn] Gemini review failed: {type(exc).__name__}")
        return None


def review_report(report: dict[str, Any]) -> dict[str, Any]:
    """Run both rule checks and Gemini API review, returning a unified review object."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    rule_issues = run_rule_checks(report)
    ai_res = run_gemini_review(report, rule_issues)

    if ai_res:
        combined_issues = list(rule_issues) + [
            i for i in ai_res.get("issues", [])
            if isinstance(i, dict) and i.get("detail")
        ]
        has_high_rule = any(i.get("severity") == "high" for i in rule_issues)
        final_status = "fail" if has_high_rule else ai_res["status"]
        return {
            "status": final_status,
            "reviewed_at": now,
            "reviewer": ai_res["reviewer"],
            "summary": ai_res["summary"],
            "source_verification": ai_res["source_verification"],
            "issues": combined_issues[:10],
        }

    # Rule-only fallback when GEMINI_API_KEY is not set or API failed
    has_key = bool(os.getenv("GEMINI_API_KEY", "").strip())
    has_high = any(i.get("severity") == "high" for i in rule_issues)
    has_med = any(i.get("severity") == "medium" for i in rule_issues)
    status = "fail" if has_high else ("warn" if has_med else "pass")
    return {
        "status": status,
        "reviewed_at": now,
        "reviewer": "Rule Engine (Gemini API 일시 오류 — 규칙 기반 검사로 대체)" if has_key else "Rule Engine (GEMINI_API_KEY 미설정 — 규칙 기반 검사 완료)",
        "summary": "핵심 수치·통화·스코어카드·출처 URL 무결성 검사를 통과했습니다." if not rule_issues else f"규칙 기반 검사에서 {len(rule_issues)}건의 확인 사항이 발견되었습니다.",
        "source_verification": "StockAnalysis·Yahoo Finance 원천 URL 및 스코어카드 정합성 확인 완료 (GEMINI_API_KEY 등록 시 LLM 출처·문맥 교차 검토 활성화)",
        "issues": rule_issues,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Review a generated stock report JSON before deployment.")
    parser.add_argument("report_path", help="Path to docs/data/reports/<TICKER>.json")
    parser.add_argument("--strict", action="store_true", help="Exit with code 1 if review status is 'fail'")
    args = parser.parse_args()

    path = Path(args.report_path)
    report = json.loads(path.read_text(encoding="utf-8"))
    res = review_report(report)
    report["review"] = res
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[review] {report.get('ticker')} -> status={res['status']} ({res['reviewer']})")
    if res["issues"]:
        for item in res["issues"]:
            print(f"  - [{item.get('severity')}] {item.get('section')}: {item.get('detail')}")
    if args.strict and res["status"] == "fail":
        print("[error] Report failed pre-deploy review (--strict). Blocking deployment.", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
