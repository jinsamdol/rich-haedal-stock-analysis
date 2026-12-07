"""
Qualitative Research Collector & Synthesizer.
Collects SEC EDGAR filings (10-K/10-Q/S-1/8-K), IR/News/Brokerage commentary,
and optionally synthesizes structured Korean analysis via Gemini API (Free Tier supported).
"""
from __future__ import annotations

import json
import os
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Any

import requests

SEC_HEADERS = {
    "User-Agent": "RichHaedalStockAnalysis/1.0 (research@example.com)",
    "Accept-Encoding": "gzip, deflate",
}


def fetch_sec_filings(ticker: str) -> list[dict[str, str]]:
    """Fetch recent 10-K, 10-Q, 20-F, S-1, 8-K filings from SEC EDGAR."""
    tk = ticker.upper().strip()
    try:
        r = requests.get("https://www.sec.gov/files/company_tickers.json", headers=SEC_HEADERS, timeout=15)
        if r.status_code != 200:
            return []
        data = r.json()
        cik = None
        for entry in data.values():
            if str(entry.get("ticker", "")).upper() == tk:
                cik = str(entry["cik_str"]).zfill(10)
                break
        if not cik:
            return []
        sub = requests.get(f"https://data.sec.gov/submissions/CIK{cik}.json", headers=SEC_HEADERS, timeout=15)
        if sub.status_code != 200:
            return []
        recent = sub.json().get("filings", {}).get("recent", {})
        forms = recent.get("form", [])
        dates = recent.get("filingDate", [])
        accs = recent.get("accessionNumber", [])
        docs = recent.get("primaryDocument", [])
        descs = recent.get("primaryDocDescription", [])

        wanted_forms = {"10-K", "10-Q", "20-F", "S-1", "S-1/A", "8-K", "6-K"}
        filings = []
        cik_int = str(int(cik))
        for i in range(min(len(forms), 60)):
            if forms[i] in wanted_forms:
                acc_clean = accs[i].replace("-", "")
                url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_clean}/{docs[i]}"
                filings.append({
                    "form": forms[i],
                    "date": dates[i],
                    "description": descs[i] or forms[i],
                    "url": url,
                })
                if len(filings) >= 6:
                    break
        return filings
    except Exception:
        return []


def fetch_google_news_rss(query: str, lang: str = "en", max_items: int = 6) -> list[dict[str, str]]:
    """Fetch recent news / brokerage commentary / IR headlines from Google News RSS."""
    q = urllib.parse.quote(query)
    if lang == "ko":
        url = f"https://news.google.com/rss/search?q={q}&hl=ko&gl=KR&ceid=KR:ko"
    else:
        url = f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"
    try:
        r = requests.get(url, timeout=12, headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code != 200:
            return []
        root = ET.fromstring(r.content)
        items = []
        for item in root.findall(".//item")[:max_items]:
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            pub_date = (item.findtext("pubDate") or "").strip()[:16]
            source_el = item.find("source")
            source = source_el.text.strip() if source_el is not None and source_el.text else "Google News"
            if title:
                items.append({"title": title, "publisher": source, "url": link, "date": pub_date})
        return items
    except Exception:
        return []


def _discover_gemini_flash_models(api_key: str) -> list[str]:
    """Auto-discover available Gemini Flash / Flash-Lite models supporting generateContent."""
    try:
        r = requests.get(
            "https://generativelanguage.googleapis.com/v1beta/models",
            headers={"x-goog-api-key": api_key},
            timeout=15,
        )
        if r.status_code != 200:
            return []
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
        ordered = []
        for pref in ("gemini-4-hydrogen", "gemini-flash-latest", "gemini-flash-lite-latest", "gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash", "gemini-3.1-flash-lite", "gemini-2.5-flash-lite"):
            if pref in candidates and pref not in ordered:
                ordered.append(pref)
        for c in sorted(candidates, reverse=True):
            if c not in ordered:
                ordered.append(c)
        return ordered
    except Exception:
        return []


def _call_gemini_json(api_key: str, primary_model: str, payload: dict[str, Any], label: str) -> tuple[dict[str, Any] | None, str]:
    """Call Gemini API with automatic retry and Flash/Flash-Lite/Hydrogen fallback on 404/429/503/timeout."""
    import time

    attempts = 0
    seen_permanent: set[str] = set()
    retried_503: set[str] = set()
    queue: list[str] = [primary_model]
    for fb in ("gemini-flash-lite-latest", "gemini-4-hydrogen"):
        if fb not in queue:
            queue.append(fb)
    discovered_loaded = False

    while queue and attempts < 7:
        model = queue.pop(0)
        if model in seen_permanent:
            continue
        attempts += 1
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        try:
            r = requests.post(
                url,
                headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                json=payload,
                timeout=60,
            )
            if r.status_code == 200:
                text = r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
                if text.startswith("```"):
                    text = text.strip("`").lstrip("json").strip()
                return json.loads(text), model
            print(f"[warn] {label} returned HTTP {r.status_code} (model={model})")
            if r.status_code in (404, 429):
                seen_permanent.add(model)
            elif r.status_code in (500, 503):
                # Re-queue transient 503 once at the back after a backoff
                if model not in retried_503:
                    retried_503.add(model)
                    queue.append(model)
                else:
                    seen_permanent.add(model)
            else:
                return None, model

            if not discovered_loaded:
                discovered_loaded = True
                for alt in _discover_gemini_flash_models(api_key):
                    if alt not in seen_permanent and alt not in queue and alt != model:
                        queue.append(alt)
            time.sleep(5 if r.status_code in (500, 503) else 2)
        except Exception as exc:
            print(f"[warn] {label} failed ({type(exc).__name__}, model={model})")
            if model not in retried_503:
                retried_503.add(model)
                queue.append(model)
            else:
                seen_permanent.add(model)
            if not discovered_loaded:
                discovered_loaded = True
                for alt in _discover_gemini_flash_models(api_key):
                    if alt not in seen_permanent and alt not in queue and alt != model:
                        queue.append(alt)
            time.sleep(5)
    return None, primary_model


def synthesize_with_gemini(quant: dict[str, Any], sec_filings: list[dict], news_en: list[dict], news_ko: list[dict]) -> dict[str, Any] | None:
    """Use Gemini REST API (Free Tier compatible) to synthesize Korean qualitative analysis."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None

    model = os.getenv("GEMINI_MODEL", "gemini-flash-latest").strip() or "gemini-flash-latest"

    profile = quant["profile"]
    steps = quant["steps"]
    prompt = f"""
당신은 한국 개인 투자자 모임(해달정기주주총회)의 수석 주식 애널리스트입니다.
아래 정량 데이터, SEC 공시(IR), 최근 뉴스·증권사 애널리스트 리포트 헤드라인을 종합해
자연스럽고 가독성 있는 한국어로 정성 분석 JSON을 작성하세요.

[종목 정보]
- 티커: {quant['ticker']}
- 기업명: {profile['long_name']} ({profile['sector']} / {profile['industry']})
- 현재가: ${profile['current_price']} / 시가총액: ${profile['market_cap_usd_b']}B
- 사업 요약(영문): {profile['summary_en'][:1500]}

[정량 9단계 요약]
- 1. 매출: {steps['step1_revenue']['summary']}
- 2. 애널리스트 의견: {steps['step2_analyst_ratings']['summary']}
- 3. 예상 실적: {steps['step3_analyst_estimates']['summary']}
- 4. PER: {steps['step4_per']['summary']}
- 5. PEG/배당: {steps['step5_peg_dividend']['summary']}
- 6. 적정주가: {steps['step6_fair_value']['summary']}
- 7. 그레이엄 공식: {steps['step7_graham']['summary']}
- 8. ROE: {steps['step8_roe']['summary']}
- 9. ROIC: {steps['step9_roic']['summary']}

[최근 증권사 애널리스트 액션]
{json.dumps(steps['step2_analyst_ratings']['recent_actions'][:5], ensure_ascii=False)}

[최근 SEC 공시(IR)]
{json.dumps(sec_filings[:5], ensure_ascii=False)}

[최근 영문 뉴스/리포트]
{json.dumps(news_en[:8], ensure_ascii=False)}

[최근 한국어 뉴스/증권사 리포트]
{json.dumps(news_ko[:6], ensure_ascii=False)}

반드시 아래 JSON 스키마만 정확히 반환하세요 (마크다운 코드펜스 없이 순수 JSON):
{{
  "one_liner": "핵심 해자와 비즈니스 본질을 담은 한 줄 요약",
  "business_overview": "2~3문장의 자연스러운 기업 개요 및 핵심 수익 구조",
  "recent_issues": [
    {{"title": "이슈 제목", "detail": "구체적 배경과 실적/주가 영향 (2~3문장)"}}
  ],
  "key_risks": [
    {{"title": "리스크 제목", "detail": "리스크 내용과 발생 시 실적/밸류에이션 영향 (2~3문장)"}}
  ],
  "growth_drivers": [
    {{"title": "성장 동력 제목", "detail": "구체적인 미래 수익 모델 및 확장 근거 (2~3문장)"}}
  ],
  "multiple_expansion": {{
    "verdict": "상승 (높은 멀티플 정당화 가능) | 중립 (실적 검증 필요) | 부담 (멀티플 축소 주의) 중 하나",
    "score": "높음 | 보통 | 주의 중 하나",
    "summary": "시장이 이 기업에 대해 기대감을 계속 높이고 있는지, PER이 높아져도 프리미엄 멀티플을 부여하고 투자할 만한 구조적 매력이 있는지 핵심 판단 (2~3문장)",
    "catalysts": ["높은 PER을 정당화하는 시장 기대감 근거 1", "근거 2", "근거 3"],
    "watch_out": "부여된 높은 멀티플이 급격히 축소(디레이팅)될 수 있는 핵심 경계 트리거"
  }},
  "investment_thesis": {{
    "short_term": "단기 관점 (1~2문장)",
    "long_term": "중장기 관점 (1~2문장)",
    "strategy": "투자 전략 및 핵심 모니터링 지표 (1~2문장)"
  }}
}}
"""
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.3,
            "responseMimeType": "application/json",
        },
    }
    parsed, used_model = _call_gemini_json(api_key, model, payload, "Gemini API")
    if parsed:
        parsed["generated_by"] = f"Gemini API ({used_model})"
        return parsed
    return None


def build_qual_report(quant: dict[str, Any], override_qual: dict[str, Any] | None = None) -> dict[str, Any]:
    """Collect SEC filings, IR/brokerage news, and synthesize or apply qualitative analysis."""
    tk = quant["ticker"]
    name = quant["profile"]["short_name"]

    sec_filings = fetch_sec_filings(tk)
    news_en = quant.get("raw_news", [])[:6] + fetch_google_news_rss(f"{tk} {name} earnings OR analyst OR IR", lang="en", max_items=6)
    news_ko = fetch_google_news_rss(f"{tk} OR {name} 리포트 OR 실적 OR 전망", lang="ko", max_items=6)

    # Deduplicate news by title
    seen = set()
    dedup_en = []
    for n in news_en:
        if n["title"] not in seen:
            seen.add(n["title"])
            dedup_en.append(n)

    if override_qual:
        qual = dict(override_qual)
        qual.setdefault("generated_by", "Deep Research (IR & Brokerage Reports)")
    else:
        ai_qual = synthesize_with_gemini(quant, sec_filings, dedup_en, news_ko)
        if ai_qual:
            qual = ai_qual
        else:
            has_key = bool(os.getenv("GEMINI_API_KEY", "").strip())
            qual = {
                "generated_by": "자동 수집 모드 (Gemini API 일시 혼잡/타임아웃 — 재분석 시 자동 재시도)" if has_key else "자동 수집 모드 (GEMINI_API_KEY 미설정 — 원문 참고 링크 제공)",
                "one_liner": f"{name} ({tk}) — {quant['profile']['sector']} / {quant['profile']['industry']}",
                "business_overview": quant["profile"]["summary_en"][:500] or "기업 개요 원문은 아래 공식 홈페이지 및 SEC 공시를 참고해 주세요.",
                "recent_issues": [
                    {"title": n["title"], "detail": f"출처: {n['publisher']} ({n['date']})"} for n in (news_ko[:3] or dedup_en[:3])
                ],
                "key_risks": [
                    {
                        "title": "SEC 정기공시(10-K / S-1) 리스크 팩터 확인 필요",
                        "detail": "Gemini API가 일시적으로 혼잡하여 원문 링크만 수집되었습니다. 잠시 후 '재분석' 버튼을 누르면 한국어 리스크 분석이 자동 생성됩니다."
                        if has_key
                        else "GEMINI_API_KEY를 GitHub Secrets에 등록하면 최신 공시와 증권사 리포트를 바탕으로 한국어 리스크 분석이 자동 생성됩니다.",
                    }
                ],
                "growth_drivers": [
                    {"title": "향후 실적 컨센서스 및 IR 자료 참고", "detail": quant["steps"]["step3_analyst_estimates"]["summary"]}
                ],
                "multiple_expansion": {
                    "verdict": "중립 (실적 검증 필요)",
                    "score": "보통",
                    "summary": "Gemini API 일시 혼잡으로 원문 기반 기본 요약만 표시되었습니다. 잠시 후 재분석하시면 시장 기대감·멀티플 확장 매력도 분석이 자동 생성됩니다."
                    if has_key
                    else "GEMINI_API_KEY를 설정하면 최신 시장 기대감과 멀티플 확장(리레이팅) 매력도 분석이 자동 생성됩니다.",
                    "catalysts": [quant["steps"]["step2_analyst_ratings"]["summary"], quant["steps"]["step3_analyst_estimates"]["summary"]],
                    "watch_out": "컨센서스 하회 실적 또는 가이던스 하향 시 멀티플 축소 가능성",
                },
                "investment_thesis": {
                    "short_term": quant["steps"]["step2_analyst_ratings"]["summary"],
                    "long_term": quant["steps"]["step9_roic"]["summary"],
                    "strategy": "정량 9단계 점수와 그레이엄 적정주가, 아래 참고 리포트 링크를 함께 점검해 분할 접근 여부를 판단하세요.",
                },
            }

    qual["sec_filings"] = sec_filings
    qual["news_en"] = dedup_en[:8]
    qual["news_ko"] = news_ko[:6]
    return qual
