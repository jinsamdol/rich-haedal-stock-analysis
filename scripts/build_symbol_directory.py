"""
Build a compact US + Korea stock symbol directory for instant client-side autocomplete.
Outputs: docs/data/symbols.json
Format: {"updated_at": "...", "count": N, "symbols": [[ticker, name_en, name_ko, market], ...]}
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

import requests
from bs4 import BeautifulSoup

REPO_ROOT = Path(__file__).resolve().parent.parent
OUT_PATH = REPO_ROOT / "docs" / "data" / "symbols.json"

SEC_HEADERS = {
    "User-Agent": "RichHaedalStockAnalysis/1.0 (research@example.com)",
    "Accept-Encoding": "gzip, deflate",
}

# Popular US stock Korean aliases so Korean queries match immediately
US_KOREAN_ALIASES: dict[str, str] = {
    "AAPL": "애플",
    "MSFT": "마이크로소프트",
    "NVDA": "엔비디아",
    "AVGO": "브로드컴",
    "ANT": "앤스로픽",
    "AMZN": "아마존",
    "GOOGL": "구글 알파벳",
    "GOOG": "구글 알파벳 C",
    "META": "메타 페이스북",
    "TSLA": "테슬라",
    "NFLX": "넷플릭스",
    "PLTR": "팔란티어",
    "TSM": "티에스엠씨 TSMC",
    "ASML": "에이에스엠엘 ASML",
    "MRNA": "모더나",
    "LLY": "일라이릴리",
    "NVO": "노보노디스크",
    "COST": "코스트코",
    "BRK-B": "버크셔해서웨이",
    "ORCL": "오라클",
    "ADBE": "어도비",
    "CRM": "세일즈포스",
    "INTC": "인텔",
    "AMD": "에이엠디 AMD",
    "QCOM": "퀄컴",
    "MU": "마이크론",
    "ARM": "암 홀딩스 ARM",
    "PFE": "화이자",
    "JNJ": "존슨앤존슨",
    "UNH": "유나이티드헬스",
    "V": "비자",
    "MA": "마스터카드",
    "JPM": "제이피모건 JP모건",
    "GS": "골드만삭스",
    "WMT": "월마트",
    "KO": "코카콜라",
    "PEP": "펩시코",
    "SBUX": "스타벅스",
    "NKE": "나이키",
    "DIS": "디즈니",
    "UBER": "우버",
    "ABNB": "에어비앤비",
    "COIN": "코인베이스",
    "HOOD": "로빈후드",
    "SNOW": "스노우플레이크",
    "CRWD": "크라우드스트라이크",
    "PANW": "팔로알토네트웍스",
    "DDOG": "데이터독",
    "NET": "클라우드플레어",
    "IONQ": "아이온큐",
    "RGTI": "리게티컴퓨팅",
    "BA": "보잉",
    "LMT": "록히드마틴",
    "XOM": "엑슨모빌",
    "CVX": "셰브론",
    "PG": "피앤지 프록터앤갬블",
    "MCD": "맥도날드",
    "HD": "홈디포",
    "NOW": "서비스나우",
    "INTU": "인튜이트",
    "ISRG": "인튜이티브서지컬",
    "SMCI": "슈퍼마이크로컴퓨터",
    "ANET": "아리스타네트웍스",
    "MRVL": "마벨테크놀로지",
    "KLAC": "케이엘에이 KLA",
    "LRCX": "램리서치",
    "AMAT": "어플라이드머티어리얼즈",
    "TXN": "텍사스인스트루먼트",
    "SNDK": "샌디스크",
    "SOFI": "소파이",
    "RBLX": "로블록스",
    "APP": "앱러빈",
    "SPOT": "스포티파이",
    "SHOP": "쇼피파이",
    "MELI": "메르카도리브레",
    "SE": "씨리미티드",
    "BABA": "알리바바",
    "PDD": "핀둬둬 테무",
    "CPNG": "쿠팡",
    "SPY": "S&P500 ETF 스파이",
    "QQQ": "나스닥100 ETF 큐큐큐",
    "SCHD": "슈드 배당 ETF",
}

# Fallback core KRX stocks if KIND KRX download is temporarily unreachable
CORE_KRX_FALLBACK: list[list[str]] = [
    ["005930.KS", "Samsung Electronics", "삼성전자", "KOSPI"],
    ["000660.KS", "SK Hynix", "SK하이닉스", "KOSPI"],
    ["373220.KS", "LG Energy Solution", "LG에너지솔루션", "KOSPI"],
    ["207940.KS", "Samsung Biologics", "삼성바이오로직스", "KOSPI"],
    ["005380.KS", "Hyundai Motor", "현대차", "KOSPI"],
    ["000270.KS", "Kia", "기아", "KOSPI"],
    ["068270.KS", "Celltrion", "셀트리온", "KOSPI"],
    ["035420.KS", "NAVER", "네이버 NAVER", "KOSPI"],
    ["035720.KS", "Kakao", "카카오", "KOSPI"],
    ["005490.KS", "POSCO Holdings", "POSCO홀딩스 포스코", "KOSPI"],
    ["105560.KS", "KB Financial", "KB금융", "KOSPI"],
    ["055550.KS", "Shinhan Financial", "신한지주", "KOSPI"],
    ["012450.KS", "Hanwha Aerospace", "한화에어로스페이스", "KOSPI"],
    ["042660.KS", "Hanwha Ocean", "한화오션", "KOSPI"],
    ["034020.KS", "Doosan Enerbility", "두산에너빌리티", "KOSPI"],
    ["329180.KS", "HD Hyundai Heavy Industries", "HD현대중공업", "KOSPI"],
    ["009540.KS", "HD Korea Shipbuilding", "HD한국조선해양", "KOSPI"],
    ["051910.KS", "LG Chem", "LG화학", "KOSPI"],
    ["006400.KS", "Samsung SDI", "삼성SDI", "KOSPI"],
    ["066570.KS", "LG Electronics", "LG전자", "KOSPI"],
    ["012330.KS", "Hyundai Mobis", "현대모비스", "KOSPI"],
    ["028260.KS", "Samsung C&T", "삼성물산", "KOSPI"],
    ["032830.KS", "Samsung Life", "삼성생명", "KOSPI"],
    ["017670.KS", "SK Telecom", "SK텔레콤", "KOSPI"],
    ["030200.KS", "KT", "KT 케이티", "KOSPI"],
    ["259960.KS", "Krafton", "크래프톤", "KOSPI"],
    ["352820.KS", "HYBE", "하이브", "KOSPI"],
    ["196170.KQ", "Alteogen", "알테오젠", "KOSDAQ"],
    ["247540.KQ", "EcoPro BM", "에코프로비엠", "KOSDAQ"],
    ["086520.KQ", "EcoPro", "에코프로", "KOSDAQ"],
    ["028300.KQ", "HLB", "HLB 에이치엘비", "KOSDAQ"],
    ["277810.KQ", "Rainbow Robotics", "레인보우로보틱스", "KOSDAQ"],
    ["214150.KQ", "Classys", "클래시스", "KOSDAQ"],
    ["058470.KQ", "Leeno Industrial", "리노공업", "KOSDAQ"],
    ["041510.KQ", "SM Entertainment", "에스엠 SM", "KOSDAQ"],
    ["035900.KQ", "JYP Entertainment", "JYP Ent. 제이와이피", "KOSDAQ"],
]


def fetch_sec_us_symbols() -> list[list[str]]:
    """Fetch all SEC-registered US tickers."""
    items: list[list[str]] = []
    seen: set[str] = set()
    try:
        r = requests.get("https://www.sec.gov/files/company_tickers.json", headers=SEC_HEADERS, timeout=20)
        if r.status_code == 200:
            data = r.json()
            for entry in data.values():
                tk = str(entry.get("ticker") or "").upper().strip()
                title = str(entry.get("title") or "").strip()
                if not tk or tk in seen:
                    continue
                seen.add(tk)
                ko = US_KOREAN_ALIASES.get(tk, "")
                items.append([tk, title, ko, "US"])
    except Exception as exc:
        print(f"[warn] SEC tickers fetch failed: {exc}")

    # Ensure key aliased tickers (including recent IPOs like ANT) are always included
    for tk, ko in US_KOREAN_ALIASES.items():
        if tk not in seen:
            items.append([tk, tk, ko, "US"])
            seen.add(tk)
    return items


def fetch_krx_symbols() -> list[list[str]]:
    """Fetch KOSPI & KOSDAQ stock list from Naver Stock API (sorted by market cap)."""
    items: list[list[str]] = []
    seen: set[str] = set()
    en_map = {row[0]: row[1] for row in CORE_KRX_FALLBACK}
    market_configs = [
        ("KOSPI", ".KS", 12),   # up to 1,200 KOSPI stocks
        ("KOSDAQ", ".KQ", 18),  # up to 1,800 KOSDAQ stocks
    ]
    for mkt, suffix, max_pages in market_configs:
        for page in range(1, max_pages + 1):
            try:
                url = f"https://m.stock.naver.com/api/stocks/marketValue/{mkt}?page={page}&pageSize=100"
                r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
                if r.status_code != 200:
                    break
                stocks = r.json().get("stocks") or []
                if not stocks:
                    break
                for st in stocks:
                    code = str(st.get("itemCode") or "").strip()
                    name_ko = str(st.get("stockName") or "").strip()
                    if not code or not name_ko or len(code) != 6 or not code.isdigit():
                        continue
                    ticker = f"{code}{suffix}"
                    if ticker in seen:
                        continue
                    seen.add(ticker)
                    items.append([ticker, en_map.get(ticker, ""), name_ko, mkt])
                if len(stocks) < 100:
                    break
            except Exception as exc:
                print(f"[warn] Naver {mkt} page {page} failed: {exc}")
                break

    for row in CORE_KRX_FALLBACK:
        if row[0] not in seen:
            items.append(row)
            seen.add(row[0])
    return items


def main() -> None:
    us = fetch_sec_us_symbols()
    kr = fetch_krx_symbols()
    combined = us + kr
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "count": len(combined),
        "symbols": combined,
    }
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"[ok] Saved {len(combined)} symbols (US={len(us)}, KR={len(kr)}) -> {OUT_PATH} ({OUT_PATH.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
