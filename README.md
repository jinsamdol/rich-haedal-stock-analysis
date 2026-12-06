# 해달 정기주주총회 — 9단계 주식 분석 리포트 시스템

종목명이나 티커를 입력하면 **9가지 정량 기준 + IR·증권사 리포트 기반 정성 분석**을 자동으로 수행해 **GitHub Pages 대시보드**와 **Notion 페이지**로 정리하는 자동화 리포트 시스템입니다.

## 주요 기능
- **종목 검색 & 원클릭 조사 시작**: 웹 대시보드에서 티커/종목명을 입력해 GitHub Actions 자동 조사 실행
- **리포트 관리 대시보드**: 생성된 모든 리포트의 9단계 통과 점수, PER/PEG, ROE/ROIC, 목표주가·그레이엄 적정가 비교 및 필터링
- **정량 9단계 자동 수집** (`StockAnalysis` + `Finviz` + `yfinance` + `SEC EDGAR`):
  1. 매출 성장·안정성 (5~10년 매출 & YoY)
  2. 애널리스트 매수/매도 의견 추이 + 최근 월가 증권사 리포트 액션
  3. 애널리스트 예상 실적 (매출 · EPS High/Avg/Low)
  4. 역사적 PER & Forward PER 수준
  5. PEG (`≤ 1.0`) & 배당수익률
  6. 적정 주가 자료 (월가 목표주가 + 자체 5년 FCF DCF + 재무안정성 등급)
  7. 벤저민 그레이엄 적정 주가 공식 2종 (3년 기하평균 & Finviz 5Y)
  8. ROE (워런 버핏 기준 `≥ 15%`, 부채비율, 지속성)
  9. ROIC (5단계 경제적 해자 판별표)
- **정성 분석 & Notion 자동 발행**: SEC 10-K/10-Q/S-1 공시·IR·뉴스 수집 + Gemini API(무료 티어 지원) 한국어 요약 + Notion 페이지 자동 생성

## 로컬 실행 방법
```bash
pip install -r requirements.txt
python scripts/analyze_stock.py AVGO
python scripts/analyze_stock.py 앤스로픽
```

## GitHub Pages & Actions 배포 설정
1. 이 저장소를 GitHub에 푸시합니다.
2. **Settings → Pages → Source**에서 **GitHub Actions**를 선택합니다.
3. **Settings → Secrets and variables → Actions**에 아래 시크릿을 등록합니다(선택 사항):
   - `GEMINI_API_KEY`: Google AI Studio 무료 API 키 (등록 시 한국어 정성 분석 자동 생성)
   - `NOTION_TOKEN`: Notion Internal Integration 토큰 (등록 시 Notion 자동 발행)
   - `NOTION_PARENT_PAGE_ID`: 리포트가 생성될 상위 Notion 페이지 ID (예: `해달정기주주총회` 페이지 ID)
4. 웹 대시보드 우측 상단 **⚙️ 연동 설정**에서 GitHub 저장소(`owner/repo`)와 `Actions: Read and write` 권한의 Fine-grained PAT를 입력하면, 웹에서 바로 신규 종목 조사를 실행할 수 있습니다.

## 보안 가이드 (Notion · GitHub Actions · GitHub Pages)
- **Notion Integration 최소 권한 원칙**: Notion 개발자 콘솔에서 Internal Integration 생성 시 **Insert content** 권한만 부여하고, 워크스페이스 전체가 아닌 **`해달정기주주총회` 페이지 1개에만 연결(Connections)**하세요.
- **공개 페이지 URL 비노출 (기본값)**: GitHub Pages가 공개 저장소인 경우 내부 Notion 페이지 ID가 외부에 노출되지 않도록 기본값(`EXPOSE_NOTION_URL=false`)에서는 JSON에 Notion URL을 저장하지 않고 `notion_published: true` 상태만 표시합니다. (URL을 웹에서도 클릭하고 싶고 Notion 페이지가 워크스페이스 비공개로 잠겨 있다면 GitHub Repository Variables에 `EXPOSE_NOTION_URL=true`로 설정 가능)
- **GitHub PAT 최소 권한**: 브라우저 설정에는 Classic PAT 대신 **이 저장소 1개에만 한정된 Fine-grained PAT(`Actions: Read and write`만 허용)**를 사용하고, 공용 PC에서는 기본값인 세션 저장(`sessionStorage`)을 유지하세요.
- **시크릿 보호**: `NOTION_TOKEN`, `NOTION_PARENT_PAGE_ID`, `GEMINI_API_KEY`는 절대 코드나 `.json` 파일에 하드코딩하지 않고 GitHub Secrets 또는 로컬 환경변수로만 주입합니다.

