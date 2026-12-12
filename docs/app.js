const STATE = {
  index: [],
  charts: [],
  routeSeq: 0,
  dispatching: false,
  symbols: [],
  selectedSymbol: null,
  acMatches: [],
  acActiveIdx: -1,
  jobs: [],
  ghRuns: [],
  pendingTickers: [],
  queue: [],
  pollTimer: null,
  dismissedJobs: new Set(),
  archivedTickers: new Set(),
  viewTab: "active",
  groupMode: "flat", // "flat" | "sector"
  collapsedSectors: new Set(),
  currentReport: null,
};

const SECTOR_META = {
  Technology: { icon: "💻", ko: "기술" },
  "Financial Services": { icon: "🏦", ko: "금융" },
  Healthcare: { icon: "🧬", ko: "헬스케어" },
  "Consumer Cyclical": { icon: "🛒", ko: "경기소비재" },
  "Consumer Defensive": { icon: "🧺", ko: "필수소비재" },
  Industrials: { icon: "🏭", ko: "산업재" },
  "Communication Services": { icon: "📡", ko: "통신·미디어" },
  Energy: { icon: "⚡", ko: "에너지" },
  "Basic Materials": { icon: "🧱", ko: "소재" },
  "Real Estate": { icon: "🏢", ko: "부동산" },
  Utilities: { icon: "💡", ko: "유틸리티" },
};

function getSectorInfo(rawSector) {
  const sec = String(rawSector || "").trim();
  if (!sec || sec === "N/A" || sec === "-") {
    return { key: "기타", icon: "📁", label: "기타 (미분류)" };
  }
  const meta = SECTOR_META[sec];
  if (meta) {
    return { key: sec, icon: meta.icon, label: `${sec} · ${meta.ko}` };
  }
  return { key: sec, icon: "🏷️", label: sec };
}

const STATUS_META = {
  pass: { label: "충족", icon: "✅", cls: "badge-pass", callout: "callout-pass" },
  warn: { label: "유의", icon: "⚠️", cls: "badge-warn", callout: "callout-warn" },
  fail: { label: "불충족", icon: "❌", cls: "badge-fail", callout: "callout-fail" },
  neutral: { label: "참고", icon: "➖", cls: "badge-neutral", callout: "callout-neutral" },
};

const ESC_MAP = {
  "&": "&amp;",
  "<": "&lt;",
  ">": "&gt;",
  '"': "&quot;",
  "'": "&#39;",
};

function escHtml(v) {
  if (v === null || v === undefined) return "";
  return String(v).replace(/[&<>"']/g, (ch) => ESC_MAP[ch]);
}

function safeUrl(u) {
  if (!u || typeof u !== "string") return "";
  const trimmed = u.trim();
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol === "http:" || parsed.protocol === "https:") {
      return parsed.href;
    }
  } catch {
    return "";
  }
  return "";
}

function isFiniteNum(v) {
  return v !== null && v !== undefined && v !== "" && Number.isFinite(Number(v));
}

function fmtNum(v, suffix = "", digits = 2) {
  if (!isFiniteNum(v)) return "N/A";
  return `${Number(v).toLocaleString("en-US", { maximumFractionDigits: digits })}${suffix}`;
}

function fmtPrice(v, currency = "USD") {
  if (!isFiniteNum(v)) return "N/A";
  const n = Number(v);
  if (String(currency || "USD").toUpperCase() === "KRW") {
    const absKr = Math.round(Math.abs(n)).toLocaleString("ko-KR");
    return n < 0 ? `-₩${absKr}` : `₩${absKr}`;
  }
  const abs = Math.abs(n).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return n < 0 ? `-$${abs}` : `$${abs}`;
}

function fmtBillions(millions, currency = "USD", digits = 1) {
  if (!isFiniteNum(millions)) return "N/A";
  if (String(currency || "USD").toUpperCase() === "KRW") {
    const t = Number(millions) / 1e6;
    const abs = Math.abs(t).toLocaleString("ko-KR", { maximumFractionDigits: digits });
    return t < 0 ? `-${abs}조원` : `${abs}조원`;
  }
  const n = Number(millions) / 1000;
  const abs = Math.abs(n).toLocaleString("en-US", { maximumFractionDigits: digits });
  return n < 0 ? `-$${abs}B` : `$${abs}B`;
}

function getDisplayName(ticker, fallbackName = "", explicitKo = "") {
  if (explicitKo && String(explicitKo).trim()) return String(explicitKo).trim();
  const tkUp = String(ticker || "").toUpperCase();
  const hit = STATE.symbols.find((s) => s.ticker === tkUp);
  if (hit && hit.nameKo) return hit.nameKo.split(" ")[0];
  if (fallbackName && String(fallbackName).trim()) return String(fallbackName).trim();
  if (hit && hit.nameEn) return hit.nameEn;
  return tkUp;
}

function fmtKst(dateStr) {
  const s = String(dateStr || "").trim();
  if (!s) return "";
  if (s.endsWith("KST")) return s;
  let d = null;
  const mUtc = s.match(/^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?\s*UTC$/i);
  if (mUtc) {
    d = new Date(Date.UTC(+mUtc[1], +mUtc[2] - 1, +mUtc[3], +mUtc[4], +mUtc[5], +(mUtc[6] || 0)));
  } else if (/^\d{4}-\d{2}-\d{2}T/.test(s)) {
    d = new Date(s);
  }
  if (!d || Number.isNaN(d.getTime())) return s;
  const kst = new Date(d.getTime() + 9 * 60 * 60 * 1000);
  const pad = (n) => String(n).padStart(2, "0");
  return `${kst.getUTCFullYear()}-${pad(kst.getUTCMonth() + 1)}-${pad(kst.getUTCDate())} ${pad(kst.getUTCHours())}:${pad(kst.getUTCMinutes())} KST`;
}

function fmtYyMm(dateStr) {
  const kst = fmtKst(dateStr);
  const m = kst.match(/^(\d{4})-(\d{2})/);
  return m ? `${m[1].slice(2)}.${m[2]}` : "";
}

function fmtSigned(v, suffix = "%") {
  if (!isFiniteNum(v)) return "N/A";
  const n = Number(v);
  return `${n >= 0 ? "+" : ""}${n.toFixed(1)}${suffix}`;
}

function statusMeta(status) {
  return STATUS_META[status] || STATUS_META.neutral;
}

function badgeHtml(status) {
  const m = statusMeta(status);
  return `<span class="badge ${m.cls}">${m.icon} ${m.label}</span>`;
}

function normalizeScorecard(sc) {
  return {
    pass: Number(sc?.pass) || 0,
    warn: Number(sc?.warn) || 0,
    fail: Number(sc?.fail) || 0,
    neutral: Number(sc?.neutral) || 0,
    total: Number(sc?.total) || 9,
  };
}

function normalizeRepoInput(raw) {
  let v = (raw || "").trim();
  v = v.replace(/^https?:\/\/github\.com\//i, "").replace(/\.git$/i, "").replace(/^\/+|\/+$/g, "");
  return v;
}

function clearCharts() {
  STATE.charts.forEach((c) => {
    try {
      c.destroy();
    } catch {
      // Ignore Chart.js teardown errors on detached canvases
    }
  });
  STATE.charts = [];
}

function safeNotionUrl(url) {
  const safe = safeUrl(url);
  if (!safe) return "";
  try {
    const u = new URL(safe);
    const h = u.hostname.toLowerCase();
    const allowed =
      u.protocol === "https:" &&
      (h === "notion.so" || h === "www.notion.so" || h === "app.notion.com" || h.endsWith(".notion.site"));
    return allowed ? `${u.origin}${u.pathname}` : "";
  } catch {
    return "";
  }
}

function getGhConfig() {
  const sessionToken = sessionStorage.getItem("haedal_gh_token") || "";
  const localToken = localStorage.getItem("haedal_gh_token") || "";
  return {
    repo: localStorage.getItem("haedal_gh_repo") || "",
    branch: localStorage.getItem("haedal_gh_branch") || "main",
    token: sessionToken || localToken,
    persistToken: Boolean(localToken),
  };
}

function getActiveStatusBanner() {
  const detail = document.getElementById("detailView");
  if (detail && !detail.classList.contains("hidden")) {
    const detailBanner = document.getElementById("detailTriggerStatus");
    if (detailBanner) return detailBanner;
  }
  return document.getElementById("triggerStatus");
}

function loadUserPrefs() {
  try {
    const dis = JSON.parse(localStorage.getItem("haedal_dismissed_jobs") || "[]");
    STATE.dismissedJobs = new Set(Array.isArray(dis) ? dis.map(String) : []);
  } catch {
    STATE.dismissedJobs = new Set();
  }
  try {
    const arc = JSON.parse(localStorage.getItem("haedal_archived_tickers") || "[]");
    STATE.archivedTickers = new Set(Array.isArray(arc) ? arc.map((x) => String(x).toUpperCase()) : []);
  } catch {
    STATE.archivedTickers = new Set();
  }
  const savedMode = localStorage.getItem("haedal_group_mode");
  if (savedMode === "sector" || savedMode === "flat") {
    STATE.groupMode = savedMode;
  }
}

function saveDismissedJobs() {
  try {
    localStorage.setItem("haedal_dismissed_jobs", JSON.stringify([...STATE.dismissedJobs].slice(-80)));
  } catch {
    // Ignore storage quota errors
  }
}

function saveArchivedTickers() {
  try {
    localStorage.setItem("haedal_archived_tickers", JSON.stringify([...STATE.archivedTickers]));
  } catch {
    // Ignore storage quota errors
  }
}

function isArchived(ticker) {
  return STATE.archivedTickers.has(String(ticker || "").toUpperCase());
}

function setArchived(ticker, archived) {
  const tk = String(ticker || "").toUpperCase();
  if (!tk) return;
  if (archived) STATE.archivedTickers.add(tk);
  else STATE.archivedTickers.delete(tk);
  saveArchivedTickers();
  renderDashboard();
  const detail = document.getElementById("detailView");
  if (STATE.currentReport && detail && !detail.classList.contains("hidden") && String(STATE.currentReport.ticker || "").toUpperCase() === tk) {
    renderReportDetail(STATE.currentReport);
  }
}

function loadQueue() {
  try {
    const raw = JSON.parse(localStorage.getItem("haedal_analyze_queue") || "[]");
    STATE.queue = Array.isArray(raw) ? raw.filter((q) => q && q.ticker) : [];
  } catch {
    STATE.queue = [];
  }
}

function saveQueue() {
  try {
    localStorage.setItem("haedal_analyze_queue", JSON.stringify(STATE.queue));
  } catch {
    // Ignore storage quota errors
  }
}

function isAnalysisBusy() {
  const hasActiveRun = STATE.ghRuns.some((r) => r.status === "queued" || r.status === "in_progress");
  return hasActiveRun || STATE.pendingTickers.length > 0 || STATE.dispatching;
}

function processNextInQueue() {
  if (isAnalysisBusy() || !STATE.queue.length) return;
  const next = STATE.queue.shift();
  saveQueue();
  renderJobsPanel();
  if (next && next.ticker) {
    dispatchAnalyzeNow(next.ticker, next.publishNotion);
  }
}

const DEFAULT_PUBLIC_REPO = "jinsamdol/rich-haedal-stock-analysis";

async function loadJobStatuses() {
  try {
    const res = await fetch(`./data/jobs.json?t=${Date.now()}`);
    if (res.ok) {
      const json = await res.json();
      STATE.jobs = Array.isArray(json?.jobs) ? json.jobs : [];
    }
  } catch {
    STATE.jobs = [];
  }

  const cfg = getGhConfig();
  const repo = normalizeRepoInput(cfg.repo) || DEFAULT_PUBLIC_REPO;
  try {
    const headers = { Accept: "application/vnd.github+json" };
    if (cfg.token) headers.Authorization = `Bearer ${cfg.token}`;
    const res = await fetch(
      `https://api.github.com/repos/${repo}/actions/workflows/analyze-stock.yml/runs?per_page=10`,
      { headers }
    );
    if (res.ok) {
      const json = await res.json();
      STATE.ghRuns = Array.isArray(json?.workflow_runs) ? json.workflow_runs : [];
    }
  } catch {
    // Ignore rate-limit or offline errors gracefully
  }

  const hasActiveRun = STATE.ghRuns.some((r) => r.status === "queued" || r.status === "in_progress");
  const nowMs = Date.now();
  if (STATE.pendingTickers.length) {
    let finishedAny = false;
    STATE.pendingTickers = STATE.pendingTickers.filter((item) => {
      if (hasActiveRun) {
        item.sawActiveRun = true;
        return true;
      }
      const ageSec = (nowMs - item.startedAt) / 1000;
      // Wait at least 25s for GitHub Actions to register the new run before considering it done
      if (!item.sawActiveRun && ageSec < 25) return true;
      // Once an active run finishes (or after 180s timeout), clear pending and refresh index
      if (item.sawActiveRun || ageSec >= 180) {
        finishedAny = true;
        return false;
      }
      return true;
    });
    if (finishedAny) loadIndex();
  }

  renderJobsPanel();

  if (STATE.pollTimer) {
    clearTimeout(STATE.pollTimer);
    STATE.pollTimer = null;
  }
  if (!hasActiveRun && !STATE.pendingTickers.length && STATE.queue.length) {
    processNextInQueue();
  }
  if (hasActiveRun || STATE.pendingTickers.length || STATE.queue.length) {
    STATE.pollTimer = setTimeout(loadJobStatuses, 10000);
  }
}

function renderJobsPanel() {
  const panel = document.getElementById("jobsPanel");
  if (!panel) return;

  const activeRuns = STATE.ghRuns.filter((r) => r.status === "queued" || r.status === "in_progress");
  const latestCompleted = STATE.ghRuns.find((r) => r.status === "completed");
  const failedRuns = latestCompleted && latestCompleted.conclusion === "failure" ? [latestCompleted] : [];
  const errorJobs = STATE.jobs.filter((j) => j.status === "error").slice(0, 3);
  const recentSuccess = STATE.jobs.filter((j) => j.status === "success").slice(0, 2);

  const rows = [];

  for (const item of STATE.pendingTickers) {
    const tk = item.ticker;
    const label = getDisplayName(tk, tk);
    rows.push(`
      <div class="job-row">
        <div class="job-info">
          <div class="job-title"><span class="badge badge-running">⏳ 만들어지는 중</span> ${escHtml(label)} (${escHtml(tk)})</div>
          <div class="muted small">GitHub Actions 분석 · 검토 · Pages 자동 배포 진행 중 (완료 시 자동 갱신됩니다)</div>
        </div>
      </div>`);
  }

  for (const run of activeRuns) {
    const runUrl = safeUrl(run.html_url);
    const stText = run.status === "queued" ? "GitHub 대기 중" : "분석 · 배포 중";
    rows.push(`
      <div class="job-row">
        <div class="job-info">
          <div class="job-title"><span class="badge badge-running">⏳ ${stText}</span> ${escHtml(run.display_title || "종목 리포트 분석")}</div>
          <div class="muted small">실행 #${escHtml(run.run_number)} · 시작 ${escHtml(fmtKst(run.created_at))} · 완료 시 다음 대기 종목이 자동 시작됩니다</div>
        </div>
        <div class="job-actions">
          ${runUrl ? `<a class="btn btn-outline btn-sm" href="${escHtml(runUrl)}" target="_blank" rel="noopener noreferrer">진행 로그</a>` : ""}
        </div>
      </div>`);
  }

  STATE.queue.forEach((qItem, idx) => {
    const tk = String(qItem.ticker || "");
    const label = getDisplayName(tk, tk);
    rows.push(`
      <div class="job-row">
        <div class="job-info">
          <div class="job-title"><span class="badge badge-warn">🕒 대기 큐 #${idx + 1}</span> ${escHtml(label)} (${escHtml(tk)})</div>
          <div class="muted small">현재 진행 중인 분석이 끝나면 순서대로 자동 실행됩니다</div>
        </div>
        <div class="job-actions">
          <button type="button" class="btn btn-ghost btn-sm" data-action="cancel-queue" data-ticker="${escHtml(tk)}">취소</button>
        </div>
      </div>`);
  });

  for (const j of errorJobs) {
    const tk = String(j.ticker || "");
    const jKey = `err:${tk}:${j.updated_at || ""}`;
    if (STATE.dismissedJobs.has(jKey)) continue;
    const label = getDisplayName(tk, j.name);
    rows.push(`
      <div class="job-row">
        <div class="job-info">
          <div class="job-title"><span class="badge badge-fail">❌ 오류</span> ${escHtml(label)} (${escHtml(tk)}) <span class="muted small">${escHtml(fmtKst(j.updated_at))}</span></div>
          <div class="job-reason">오류 원인: ${escHtml(j.reason || "알 수 없는 오류가 발생했습니다.")}</div>
        </div>
        <div class="job-actions">
          <button type="button" class="btn btn-outline btn-sm" data-action="reanalyze" data-ticker="${escHtml(tk)}">🔄 재분석</button>
          <button type="button" class="btn-dismiss" data-action="dismiss-job" data-job-key="${escHtml(jKey)}" title="목록에서 숨기기" aria-label="항목 지우기">✕</button>
        </div>
      </div>`);
  }

  if (!errorJobs.length && failedRuns.length) {
    for (const run of failedRuns) {
      const rKey = `run:${run.id || run.run_number}`;
      if (STATE.dismissedJobs.has(rKey)) continue;
      const runUrl = safeUrl(run.html_url);
      rows.push(`
        <div class="job-row">
          <div class="job-info">
            <div class="job-title"><span class="badge badge-fail">❌ 최근 실행 오류</span> ${escHtml(run.display_title || "Analyze Stock Report")} (#${escHtml(run.run_number)})</div>
            <div class="job-reason">이전 워크플로우 실행 중 오류가 발생했습니다. 로그에서 상세 원인을 확인하세요.</div>
          </div>
          <div class="job-actions">
            ${runUrl ? `<a class="btn btn-outline btn-sm" href="${escHtml(runUrl)}" target="_blank" rel="noopener noreferrer">오류 로그 보기</a>` : ""}
            <button type="button" class="btn-dismiss" data-action="dismiss-job" data-job-key="${escHtml(rKey)}" title="목록에서 숨기기" aria-label="항목 지우기">✕</button>
          </div>
        </div>`);
    }
  }

  for (const j of recentSuccess) {
    const tk = String(j.ticker || "");
    const jKey = `ok:${tk}:${j.updated_at || ""}`;
    if (STATE.dismissedJobs.has(jKey)) continue;
    const label = getDisplayName(tk, j.name);
    rows.push(`
      <div class="job-row">
        <div class="job-info">
          <div class="job-title"><span class="badge badge-pass">✅ 만들어짐</span> ${escHtml(label)} (${escHtml(tk)}) <span class="muted small">${escHtml(fmtKst(j.updated_at))}</span></div>
          ${j.reason ? `<div class="muted small">${escHtml(j.reason)}</div>` : ""}
        </div>
        <div class="job-actions">
          <a class="btn btn-outline btn-sm" href="#/report/${encodeURIComponent(tk)}">리포트 보기</a>
          <button type="button" class="btn-dismiss" data-action="dismiss-job" data-job-key="${escHtml(jKey)}" title="목록에서 숨기기" aria-label="항목 지우기">✕</button>
        </div>
      </div>`);
  }

  if (!rows.length) {
    panel.classList.add("hidden");
    panel.innerHTML = "";
    return;
  }

  panel.innerHTML = `
    <div class="card-head" style="margin-bottom:10px;">
      <h3>⏱️ 최근 분석 작업 상태</h3>
      <button type="button" class="btn btn-ghost btn-sm" id="btnRefreshJobs">새로고침</button>
    </div>
    <div class="jobs-list">${rows.join("")}</div>`;
  panel.classList.remove("hidden");
  document.getElementById("btnRefreshJobs")?.addEventListener("click", () => {
    loadJobStatuses();
    loadIndex();
  });
}

async function loadIndex() {
  try {
    const res = await fetch(`./data/index.json?t=${Date.now()}`);
    if (!res.ok) throw new Error("index not found");
    const json = await res.json();
    STATE.index = Array.isArray(json?.reports) ? json.reports : [];
  } catch {
    STATE.index = [];
  }
  renderDashboard();
}

function renderDashboard() {
  const q = (document.getElementById("filterSearch")?.value || "").trim().toLowerCase();
  const sortBy = document.getElementById("sortSelect")?.value || "latest";

  const activeAll = STATE.index.filter((r) => r && typeof r === "object" && !isArchived(r.ticker));
  const archivedAll = STATE.index.filter((r) => r && typeof r === "object" && isArchived(r.ticker));

  const tabActive = document.getElementById("tabActiveReports");
  const tabArchived = document.getElementById("tabArchivedReports");
  if (tabActive) {
    tabActive.textContent = `📊 리포트 목록 (${activeAll.length})`;
    tabActive.classList.toggle("active", STATE.viewTab === "active");
    tabActive.setAttribute("aria-selected", String(STATE.viewTab === "active"));
  }
  if (tabArchived) {
    tabArchived.textContent = `📦 아카이브 (${archivedAll.length})`;
    tabArchived.classList.toggle("active", STATE.viewTab === "archived");
    tabArchived.setAttribute("aria-selected", String(STATE.viewTab === "archived"));
  }

  const btnFlat = document.getElementById("btnViewFlat");
  const btnSector = document.getElementById("btnViewSector");
  if (btnFlat) {
    btnFlat.classList.toggle("active", STATE.groupMode === "flat");
    btnFlat.setAttribute("aria-pressed", String(STATE.groupMode === "flat"));
  }
  if (btnSector) {
    btnSector.classList.toggle("active", STATE.groupMode === "sector");
    btnSector.setAttribute("aria-pressed", String(STATE.groupMode === "sector"));
  }

  const baseList = STATE.viewTab === "archived" ? archivedAll : activeAll;
  const list = baseList.filter((r) => {
    if (!q) return true;
    const nko = String(r.name_ko || getDisplayName(r.ticker, "")).toLowerCase();
    return (
      String(r.ticker || "").toLowerCase().includes(q) ||
      String(r.name || "").toLowerCase().includes(q) ||
      nko.includes(q) ||
      String(r.sector || "").toLowerCase().includes(q)
    );
  });

  if (sortBy === "score") {
    list.sort((a, b) => normalizeScorecard(b.scorecard).pass - normalizeScorecard(a.scorecard).pass);
  } else if (sortBy === "upside") {
    list.sort((a, b) => (isFiniteNum(b.target_upside_pct) ? Number(b.target_upside_pct) : -Infinity) - (isFiniteNum(a.target_upside_pct) ? Number(a.target_upside_pct) : -Infinity));
  } else if (sortBy === "roic") {
    list.sort((a, b) => (isFiniteNum(b.roic_pct) ? Number(b.roic_pct) : -Infinity) - (isFiniteNum(a.roic_pct) ? Number(a.roic_pct) : -Infinity));
  } else {
    list.sort((a, b) => String(fmtKst(b.generated_at) || "").localeCompare(String(fmtKst(a.generated_at) || "")));
  }

  const countLabel =
    STATE.viewTab === "archived"
      ? `아카이브된 리포트 ${list.length}개`
      : `총 ${list.length}개 종목 리포트 관리 중${archivedAll.length ? ` (아카이브 ${archivedAll.length}개 숨김)` : ""}`;
  document.getElementById("reportCountText").textContent = countLabel;

  const grid = document.getElementById("reportCardsGrid");
  const tbody = document.getElementById("summaryTableBody");

  if (!list.length) {
    const emptyMsg = q
      ? `검색 조건("${escHtml(q)}")에 일치하는 리포트가 없습니다.`
      : STATE.viewTab === "archived"
      ? "아카이브된 리포트가 없습니다. 리포트 목록이나 상세 화면에서 📦 아카이브 버튼을 눌러 숨길 수 있습니다."
      : "표시할 리포트가 없습니다. 상단 검색창에서 종목을 입력해 첫 리포트를 생성해 보세요.";
    grid.className = "cards-grid";
    grid.innerHTML = `<div class="card"><p class="muted">${emptyMsg}</p></div>`;
    tbody.innerHTML = `<tr><td colspan="10" class="muted">데이터 없음</td></tr>`;
    return;
  }

  const renderCardHtml = (r) => {
    const sc = normalizeScorecard(r.scorecard);
    const scoreBadgeCls = sc.pass >= 6 ? "badge-pass" : sc.pass >= 4 ? "badge-warn" : "badge-fail";
    const tk = String(r.ticker || "");
    const tkEsc = escHtml(tk);
    const tkHash = encodeURIComponent(tk);
    const displayName = getDisplayName(tk, r.name, r.name_ko);
    const ym = fmtYyMm(r.generated_at);
    const ymPrefix = ym ? `[${escHtml(ym)}] ` : "";
    const notionHref = safeNotionUrl(r.notion_url);
    const notionBadge = notionHref
      ? `<a class="btn btn-outline btn-sm" href="${escHtml(notionHref)}" target="_blank" rel="noopener noreferrer">Notion</a>`
      : r.notion_published
      ? `<span class="badge badge-neutral" title="비공개 Notion 워크스페이스에 발행 완료">📝 Notion 발행됨</span>`
      : "";
    return `
      <article class="report-card">
        <div class="rc-top">
          <div>
            <div class="rc-ticker">${ymPrefix}${escHtml(displayName)} <span class="badge ${scoreBadgeCls}">${sc.pass}/${sc.total} 충족</span></div>
            <div class="rc-name">${tkEsc}${r.name && r.name !== displayName ? ` · ${escHtml(r.name)}` : ""} · ${escHtml(r.sector || "-")}</div>
          </div>
          <div class="rc-price">
            <strong>${fmtPrice(r.current_price, r.currency)}</strong>
            <span class="muted small">시총 ${isFiniteNum(r.market_cap_usd_b) ? (r.currency === "KRW" ? `${fmtNum(r.market_cap_usd_b / 1000, "조원", 1)}` : `$${fmtNum(r.market_cap_usd_b, "B", 1)}`) : "N/A"}</span>
          </div>
        </div>
        <div class="rc-oneliner">${escHtml(r.one_liner || "9단계 펀더멘털 분석 리포트")}</div>
        <div class="rc-metrics">
          <div class="metric-pill"><span>PER / Fwd</span><strong>${fmtNum(r.pe, "x", 1)} / ${fmtNum(r.forward_pe, "x", 1)}</strong></div>
          <div class="metric-pill"><span>목표가 괴리</span><strong>${fmtSigned(r.target_upside_pct)}</strong></div>
          <div class="metric-pill"><span>ROIC</span><strong>${fmtNum(r.roic_pct, "%", 1)}</strong></div>
        </div>
        <div class="rc-footer">
          <span class="muted small">${escHtml(fmtKst(r.generated_at))}</span>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            ${notionBadge}
            ${
              STATE.viewTab === "archived"
                ? `<button type="button" class="btn btn-outline btn-sm" data-action="unarchive-report" data-ticker="${tkEsc}">♻️ 복원</button>`
                : `<button type="button" class="btn btn-ghost btn-sm" data-action="archive-report" data-ticker="${tkEsc}" title="목록에서 숨기기">📦 아카이브</button>`
            }
            <a class="btn btn-primary btn-sm" href="#/report/${tkHash}">상세 리포트 →</a>
          </div>
        </div>
      </article>`;
  };

  if (STATE.groupMode === "sector") {
    const groupsMap = new Map();
    for (const r of list) {
      const info = getSectorInfo(r.sector);
      if (!groupsMap.has(info.key)) {
        groupsMap.set(info.key, { info, items: [] });
      }
      groupsMap.get(info.key).items.push(r);
    }
    const groups = [...groupsMap.values()].sort(
      (a, b) => b.items.length - a.items.length || a.info.key.localeCompare(b.info.key)
    );
    grid.className = "sector-groups-wrap";
    grid.innerHTML = groups
      .map(({ info, items }) => {
        const avgPass = (
          items.reduce((acc, it) => acc + normalizeScorecard(it.scorecard).pass, 0) / items.length
        ).toFixed(1);
        const collapsed = STATE.collapsedSectors.has(info.key);
        return `
        <section class="sector-group${collapsed ? " collapsed" : ""}">
          <button type="button" class="sector-group-head" data-action="toggle-sector" data-sector="${escHtml(info.key)}" aria-expanded="${!collapsed}">
            <span class="sector-group-title">
              <span>${info.icon}</span>
              <span>${escHtml(info.label)}</span>
              <span class="badge badge-neutral">${items.length}개</span>
            </span>
            <span class="sector-group-meta">
              <span class="badge badge-pass">평균 ${avgPass}/9 충족</span>
              <span class="muted">${collapsed ? "▸" : "▾"}</span>
            </span>
          </button>
          <div class="sector-group-body cards-grid">
            ${items.map(renderCardHtml).join("")}
          </div>
        </section>`;
      })
      .join("");
  } else {
    grid.className = "cards-grid";
    grid.innerHTML = list.map(renderCardHtml).join("");
  }

  tbody.innerHTML = list
    .map((r) => {
      const sc = normalizeScorecard(r.scorecard);
      const scoreBadgeCls = sc.pass >= 6 ? "badge-pass" : sc.pass >= 4 ? "badge-warn" : "badge-fail";
      const tk = String(r.ticker || "");
      const tkEsc = escHtml(tk);
      const tkHash = encodeURIComponent(tk);
      const displayName = getDisplayName(tk, r.name, r.name_ko);
      const neutralPart = sc.neutral > 0 ? ` / ${sc.neutral}참고` : "";
      return `
      <tr>
        <td><a href="#/report/${tkHash}"><strong>${escHtml(displayName)}</strong></a> <span class="muted small">${tkEsc}</span></td>
        <td><strong>${fmtPrice(r.current_price, r.currency)}</strong></td>
        <td><span class="badge ${scoreBadgeCls}">${sc.pass}충족 / ${sc.warn}유의 / ${sc.fail}불충족${neutralPart}</span></td>
        <td>${fmtNum(r.pe, "x", 1)} / ${fmtNum(r.forward_pe, "x", 1)}</td>
        <td>${fmtNum(r.peg, "", 2)}</td>
        <td>${fmtPrice(r.target_price, r.currency)} <span class="muted">(${fmtSigned(r.target_upside_pct)})</span></td>
        <td>${fmtPrice(r.graham_price, r.currency)}</td>
        <td>${fmtNum(r.roe_pct, "%", 1)}</td>
        <td>${fmtNum(r.roic_pct, "%", 1)}</td>
        <td>
          <a class="btn btn-outline btn-sm" href="#/report/${tkHash}">보기</a>
          <button type="button" class="btn btn-ghost btn-sm" data-action="reanalyze" data-ticker="${tkEsc}">재조사</button>
          ${
            STATE.viewTab === "archived"
              ? `<button type="button" class="btn btn-outline btn-sm" data-action="unarchive-report" data-ticker="${tkEsc}">복원</button>`
              : `<button type="button" class="btn btn-ghost btn-sm" data-action="archive-report" data-ticker="${tkEsc}">아카이브</button>`
          }
        </td>
      </tr>`;
    })
    .join("");
}

async function openReport(rawTicker, seq) {
  const ticker = String(rawTicker || "").trim().toUpperCase();
  const dash = document.getElementById("dashboardView");
  const detail = document.getElementById("detailView");
  dash.classList.add("hidden");
  detail.classList.remove("hidden");
  detail.innerHTML = `<div class="card"><p class="muted">${escHtml(ticker)} 리포트를 불러오는 중...</p></div>`;
  clearCharts();
  window.scrollTo(0, 0);

  try {
    const res = await fetch(`./data/reports/${encodeURIComponent(ticker)}.json?t=${Date.now()}`);
    if (!res.ok) throw new Error("리포트를 찾을 수 없습니다.");
    const r = await res.json();
    if (seq !== STATE.routeSeq) return;
    renderReportDetail(r);
  } catch (err) {
    if (seq !== STATE.routeSeq) return;
    detail.innerHTML = `<div class="card"><h3>리포트를 불러올 수 없습니다</h3><p class="muted">${escHtml(err?.message || "알 수 없는 오류")}</p><a href="#/" class="btn btn-outline">← 대시보드로 돌아가기</a></div>`;
  }
}

function renderQualList(items) {
  if (!Array.isArray(items) || !items.length) {
    return `<li class="muted">등록된 항목이 없습니다.</li>`;
  }
  return items
    .map((i) => `<li><strong>${escHtml(i?.title || "")}</strong>${escHtml(i?.detail || "")}</li>`)
    .join("");
}

function renderReportDetail(r) {
  STATE.currentReport = r;
  const detail = document.getElementById("detailView");
  const p = r.profile || {};
  const sc = normalizeScorecard(r.scorecard);
  const st = r.steps || {};
  const q = r.qualitative || {};
  const src = r.sources || {};

  const s1 = st.step1_revenue || {};
  const s2 = st.step2_analyst_ratings || {};
  const s3 = st.step3_analyst_estimates || {};
  const s4 = st.step4_per || {};
  const s5 = st.step5_peg_dividend || {};
  const s6 = st.step6_fair_value || {};
  const s7 = st.step7_graham || {};
  const s8 = st.step8_roe || {};
  const s9 = st.step9_roic || {};

  const pt = s6.analyst_target || {};
  const dcf = s6.dcf || {};
  const fh = s6.financial_health || {};
  const m1 = s7.method1_geom_avg || {};
  const m2 = s7.method2_finviz_5y || {};

  const criteriaRows = [
    ["1. 매출안정성", "투자 난이도 낮고 해자 보유 기업 판별", s1],
    ["2. 애널리스트 의견", "해당 기업의 리스크 파악", s2],
    ["3. 애널리스트 예상 실적", "향후 실적 리스크 파악", s3],
    ["4. PER 수준", "현재 실적 대비 주가 수준 확인", s4],
    ["5. PEG / 배당수익률", "성장성 대비 저평가 여부", s5],
    ["6. 적정 주가 자료", "시장 컨센서스 대비 주가 위치", s6],
    ["7. 벤저민 그레이엄 공식", "보수적 가치투자 기준 적정 주가", s7],
    ["8. ROE (자기자본이익률)", "이익 창출 능력(경제적 해자) 판별", s8],
    ["9. ROIC (투하자본이익률)", "투하 자본 대비 해자 판별", s9],
  ];

  const roicVal = isFiniteNum(s9.current_roic_pct) ? Number(s9.current_roic_pct) : null;
  const roicTiers = [
    ["< 5%", "매우 비효율적", roicVal !== null && roicVal < 5],
    ["5 ~ 10%", "평균 또는 약간 미달", roicVal !== null && roicVal >= 5 && roicVal < 10],
    ["10 ~ 15%", "경쟁력 있는 기업", roicVal !== null && roicVal >= 10 && roicVal < 15],
    ["15 ~ 20%", "경제적 해자 가능성 있는 우량 기업", roicVal !== null && roicVal >= 15 && roicVal <= 20],
    ["> 20%", "경제적 해자 가능성이 높은 초우량 기업", roicVal !== null && roicVal > 20],
  ];

  const tkEsc = escHtml(r.ticker || "");
  const ym = fmtYyMm(r.generated_at);
  const ymPrefix = ym ? `[${escHtml(ym)}] ` : "";
  document.title = `${ym ? `[${ym}] ` : ""}${r.ticker || ""} · 해달 정기주주총회`;
  const notionHref = safeNotionUrl(r.notion_url);
  const notionDetailBadge = notionHref
    ? `<a href="${escHtml(notionHref)}" target="_blank" rel="noopener noreferrer" class="btn btn-outline">📝 Notion에서 보기</a>`
    : r.notion_published
    ? `<span class="badge badge-neutral" title="비공개 Notion 워크스페이스에 발행 완료 (보안을 위해 공개 페이지에는 URL 비노출)">📝 Notion 발행됨 (비공개)</span>`
    : "";
  const subtitleParts = [
    p.exchange,
    p.sector,
    p.industry,
    r.generated_at ? `업데이트: ${fmtKst(r.generated_at)}` : "",
  ]
    .filter(Boolean)
    .map(escHtml)
    .join(" · ");

  const revEst = Array.isArray(s3.revenue_estimates) ? s3.revenue_estimates : [];
  const epsEst = Array.isArray(s3.eps_estimates) ? s3.eps_estimates : [];
  const hasEstRows = revEst.length > 0 || epsEst.length > 0;

  const sourceChips = [
    ["StockAnalysis", src.stockanalysis?.overview],
    ["StockAnalysis Forecast", src.stockanalysis?.forecast],
    ["Finviz", src.finviz],
    ["Yahoo Finance", src.yahoo_finance],
    ["공식 홈페이지 / IR", p.website],
  ]
    .map(([label, url]) => {
      const href = safeUrl(url);
      return href ? `<a class="chip" href="${escHtml(href)}" target="_blank" rel="noopener">${escHtml(label)}</a>` : "";
    })
    .filter(Boolean)
    .join("");

  const secChips = (Array.isArray(q.sec_filings) ? q.sec_filings : [])
    .slice(0, 5)
    .map((f) => {
      const href = safeUrl(f?.url);
      return href ? `<a class="chip" href="${escHtml(href)}" target="_blank" rel="noopener">SEC ${escHtml(f.form || "")} (${escHtml(f.date || "")})</a>` : "";
    })
    .filter(Boolean)
    .join("");

  const combinedNews = [
    ...(Array.isArray(q.news_ko) ? q.news_ko.slice(0, 3) : []),
    ...(Array.isArray(q.news_en) ? q.news_en.slice(0, 4) : []),
  ];

  const visibleQuickList = STATE.index.filter(
    (item) => !isArchived(item.ticker) || String(item.ticker || "").toUpperCase() === String(r.ticker || "").toUpperCase()
  );
  const quickListRows = [...visibleQuickList]
    .sort((a, b) => String(fmtKst(b.generated_at) || "").localeCompare(String(fmtKst(a.generated_at) || "")))
    .map((item) => {
      const itk = String(item.ticker || "");
      const isCur = itk.toUpperCase() === String(r.ticker || "").toUpperCase();
      const dName = getDisplayName(itk, item.name, item.name_ko);
      return `<div class="quick-list-row${isCur ? " is-current" : ""}">
        <div class="quick-list-meta">
          <span class="quick-list-name">${escHtml(dName)}</span>
          <span class="quick-list-date">${escHtml(fmtKst(item.generated_at))}</span>
        </div>
        ${
          isCur
            ? `<span class="badge badge-pass">현재 보기</span>`
            : `<a class="btn btn-outline btn-sm" href="#/report/${encodeURIComponent(itk)}">조회</a>`
        }
      </div>`;
    })
    .join("");

  const curArchived = isArchived(r.ticker);
  const archiveBtnHtml = curArchived
    ? `<button type="button" class="btn btn-outline" data-action="unarchive-report" data-ticker="${tkEsc}">♻️ 아카이브 복원</button>`
    : `<button type="button" class="btn btn-outline" data-action="archive-report" data-ticker="${tkEsc}">📦 아카이브</button>`;

  detail.innerHTML = `
    <div class="detail-nav">
      <div style="display:flex;gap:8px;flex-wrap:wrap;">
        <a href="#/" class="btn btn-outline">← 리포트 관리</a>
        <button type="button" class="btn btn-outline" id="btnToggleQuickList">📋 리포트 목록 (${visibleQuickList.length})</button>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;">
        ${notionDetailBadge}
        ${archiveBtnHtml}
        <button type="button" class="btn btn-primary" data-action="reanalyze" data-ticker="${tkEsc}">🔄 최신 데이터 재조사</button>
      </div>
    </div>
    <div id="quickListPanel" class="quick-list-panel hidden">
      <div class="quick-list-head">
        <strong>📋 저장된 리포트 목록 (${visibleQuickList.length}개)</strong>
        <button type="button" class="btn-icon" id="btnCloseQuickList" aria-label="목록 닫기">✕</button>
      </div>
      <div class="quick-list-items">${quickListRows || '<div class="muted small">저장된 리포트가 없습니다.</div>'}</div>
    </div>
    ${curArchived ? `<div class="status-banner status-banner-light">📦 이 리포트는 현재 <strong>아카이브</strong> 상태입니다. 대시보드 기본 목록에서는 숨겨져 있으며 상단의 <strong>♻️ 아카이브 복원</strong> 버튼으로 언제든 되살릴 수 있습니다.</div>` : ""}
    <div id="detailTriggerStatus" class="status-banner status-banner-light hidden"></div>

    <div class="detail-hero">
      <div class="detail-hero-top">
        <div>
          <h1>${ymPrefix}${escHtml(getDisplayName(r.ticker, p.long_name || p.short_name, r.name_ko || p.name_ko))} (${tkEsc})</h1>
          <div class="muted">${subtitleParts}</div>
        </div>
        <div style="text-align:right;">
          <div style="font-size:1.8rem;font-weight:800;">${fmtPrice(p.current_price, p.currency)}</div>
          <div>
            <span class="badge badge-pass">충족 ${sc.pass}</span>
            <span class="badge badge-warn">유의 ${sc.warn}</span>
            <span class="badge badge-fail">불충족 ${sc.fail}</span>
            ${sc.neutral > 0 ? `<span class="badge badge-neutral">참고 ${sc.neutral}</span>` : ""}
          </div>
        </div>
      </div>
      ${q.one_liner ? `<div class="rc-oneliner" style="margin-top:16px;font-weight:600;">💡 ${escHtml(q.one_liner)}</div>` : ""}
      <div class="hero-kpis">
        <div class="kpi-box"><span>시가총액</span><strong>${isFiniteNum(p.market_cap_usd_b) ? (p.currency === "KRW" ? `${fmtNum(p.market_cap_usd_b / 1000, "조원", 1)}` : `$${fmtNum(p.market_cap_usd_b, "B", 1)}`) : "N/A"}</strong></div>
        <div class="kpi-box"><span>현재 PER / Forward</span><strong>${fmtNum(s4.current_pe, "x", 1)} / ${fmtNum(s4.forward_pe, "x", 1)}</strong></div>
        <div class="kpi-box"><span>PEG Ratio</span><strong>${fmtNum(s5.current_peg, "", 2)}</strong></div>
        <div class="kpi-box"><span>월가 평균 목표주가</span><strong>${fmtPrice(pt.average, p.currency)} (${fmtSigned(pt.upside_pct)})</strong></div>
        <div class="kpi-box"><span>ROE / ROIC</span><strong>${fmtNum(s8.current_roe_pct, "%", 1)} / ${fmtNum(s9.current_roic_pct, "%", 1)}</strong></div>
        <div class="kpi-box"><span>52주 최저 ~ 최고</span><strong>${fmtPrice(p.week52_low, p.currency)} ~ ${fmtPrice(p.week52_high, p.currency)}</strong></div>
      </div>
    </div>

    <div class="card">
      <div class="card-head"><h3>9가지 기술적 분석 기준 종합표</h3></div>
      <div class="table-wrap">
        <table class="data-table criteria-table">
          <thead><tr><th>기준</th><th>판정</th><th>핵심 요약</th><th>목적</th></tr></thead>
          <tbody>
            ${criteriaRows
              .map(
                ([name, purpose, obj]) => `
              <tr>
                <td class="col-name"><strong>${escHtml(name)}</strong></td>
                <td class="col-status">${badgeHtml(obj.status)}</td>
                <td class="col-summary">${escHtml(obj.summary || "-")}</td>
                <td class="col-purpose muted">${escHtml(purpose)}</td>
              </tr>`
              )
              .join("")}
          </tbody>
        </table>
      </div>
    </div>

    <div class="step-grid">
      <div class="card">
        <div class="card-head"><h3>${escHtml(s1.title || "1. 매출 성장·안정성")}</h3>${badgeHtml(s1.status)}</div>
        <div class="summary-callout ${statusMeta(s1.status).callout}">${escHtml(s1.summary || "-")}</div>
        <div class="chart-box"><canvas id="chartStep1"></canvas></div>
      </div>

      <div class="card">
        <div class="card-head"><h3>${escHtml(s2.title || "2. 애널리스트 매수/매도 의견 추이")}</h3>${badgeHtml(s2.status)}</div>
        <div class="summary-callout ${statusMeta(s2.status).callout}">${escHtml(s2.summary || "-")}</div>
        <div class="chart-box"><canvas id="chartStep2"></canvas></div>
        ${
          Array.isArray(s2.recent_actions) && s2.recent_actions.length
            ? `<div class="table-wrap"><table class="data-table actions-table"><thead><tr><th>증권사</th><th>의견</th><th>목표가</th><th>일자</th></tr></thead><tbody>
                ${s2.recent_actions
                  .slice(0, 5)
                  .map((a) => `<tr><td class="col-firm">${escHtml(a?.firm || "-")}</td><td class="col-rating"><strong>${escHtml(a?.rating || "-")}</strong></td><td class="col-target">${escHtml(a?.price_target || "-")}</td><td class="col-date muted">${escHtml(a?.date || "-")}</td></tr>`)
                  .join("")}
               </tbody></table></div>`
            : ""
        }
      </div>

      <div class="card">
        <div class="card-head"><h3>${escHtml(s3.title || "3. 애널리스트 예상 실적")}</h3>${badgeHtml(s3.status)}</div>
        <div class="summary-callout ${statusMeta(s3.status).callout}">${escHtml(s3.summary || "-")}</div>
        <div class="chart-box"><canvas id="chartStep3"></canvas></div>
        ${hasEstRows ? `<div class="mobile-scroll-hint mobile-scroll-hint-block" aria-hidden="true">← 좌우로 밀어 비교 →</div>` : ""}
        <div class="table-wrap">
          <table class="data-table sticky-first-col estimates-table">
            <thead><tr><th>구분</th><th>Low</th><th>Avg</th><th>High</th><th>YoY 성장률</th></tr></thead>
            <tbody>
              ${
                hasEstRows
                  ? `${revEst
                      .map((e) => `<tr><td>매출 ${escHtml(e?.period || "")}</td><td>${fmtBillions(e?.low_usd_m, p.currency)}</td><td><strong>${fmtBillions(e?.avg_usd_m, p.currency)}</strong></td><td>${fmtBillions(e?.high_usd_m, p.currency)}</td><td>${fmtSigned(e?.growth_pct)}</td></tr>`)
                      .join("")}
                     ${epsEst
                      .map((e) => `<tr><td>EPS ${escHtml(e?.period || "")}</td><td>${fmtPrice(e?.low, p.currency)}</td><td><strong>${fmtPrice(e?.avg, p.currency)}</strong></td><td>${fmtPrice(e?.high, p.currency)}</td><td>${fmtSigned(e?.growth_pct)}</td></tr>`)
                      .join("")}`
                  : `<tr><td colspan="5" class="muted">애널리스트 추정 실적 데이터가 없습니다.</td></tr>`
              }
            </tbody>
          </table>
        </div>
      </div>

      <div class="card">
        <div class="card-head"><h3>${escHtml(s4.title || "4. PER 수준 확인")}</h3>${badgeHtml(s4.status)}</div>
        <div class="summary-callout ${statusMeta(s4.status).callout}">${escHtml(s4.summary || "-")}</div>
        <div class="chart-box"><canvas id="chartStep4"></canvas></div>
      </div>

      <div class="card">
        <div class="card-head"><h3>${escHtml(s5.title || "5. PEG (성장주) / 배당수익률 확인")}</h3>${badgeHtml(s5.status)}</div>
        <div class="summary-callout ${statusMeta(s5.status).callout}">${escHtml(s5.summary || "-")}</div>
        <div class="formula-box">
          피터 린치 기준: <code>PEG &lt; 0.5</code> 매수 / <code>PEG &gt; 2.0</code> 매도 · 현대 성장주 적용 기준: <code>PEG ≤ 1.0</code> 합리적<br/>
          현재 배당수익률: <strong>${fmtNum(s5.dividend_yield_pct, "%", 2)}</strong> (${escHtml(s5.dividend_ttm_raw || "-")})
        </div>
        <div class="chart-box"><canvas id="chartStep5"></canvas></div>
      </div>

      <div class="card">
        <div class="card-head"><h3>${escHtml(s6.title || "6. 적정 주가 자료 확인")}</h3>${badgeHtml(s6.status)}</div>
        <div class="summary-callout ${statusMeta(s6.status).callout}">${escHtml(s6.summary || "-")}</div>
        <div class="chart-box"><canvas id="chartStep6"></canvas></div>
        <div class="formula-box">
          <strong>자체 DCF 모델:</strong> ${dcf.available && isFiniteNum(dcf.fair_value) ? `적정주가 <code>${fmtPrice(dcf.fair_value, p.currency)}</code> (${fmtSigned(dcf.upside_pct)})` : "산출 불가"}<br/>
          <span class="muted small">${escHtml(dcf.note || "")}</span><br/>
          <strong>재무안정성 등급:</strong> <code>${escHtml(fh.grade || "N/A")}</code> (부채비율 D/E ${fmtNum(fh.debt_to_equity)} · 유동비율 ${fmtNum(fh.current_ratio)} · FCF 마진 ${fmtNum(fh.fcf_margin_pct, "%", 1)})
        </div>
      </div>

      <div class="card">
        <div class="card-head"><h3>${escHtml(s7.title || "7. 벤저민 그레이엄 적정 주가 공식")}</h3>${badgeHtml(s7.status)}</div>
        <div class="summary-callout ${statusMeta(s7.status).callout}">${escHtml(s7.summary || "-")}</div>
        <div class="formula-box">
          <strong>적정 PER = 8.5 + 2 × 기대성장률(%)</strong> &nbsp;|&nbsp; <strong>적정 주가 = (적정 PER / ${escHtml(s7.pe_basis_label || "PER")}) × 현재 주가</strong>
        </div>
        <div class="formula-box">
          <strong>방법① 애널리스트 향후 EPS 성장률 기하평균</strong><br/>
          ${
            m1.available && isFiniteNum(m1.fair_price)
              ? (() => {
                  const gUsed = isFiniteNum(m1.growth_used_pct) ? m1.growth_used_pct : m1.growth_pct;
                  const capTag = m1.capped ? ` <span class="muted small">(보수적 상한 ${fmtNum(gUsed, "%", 1)} 적용)</span>` : "";
                  return `기대성장률 <code>${fmtNum(m1.growth_pct, "%", 2)}</code>${capTag} → 적정 PER = 8.5 + 2 × ${fmtNum(gUsed, "", 2)} = <strong>${fmtNum(m1.fair_per, "배", 2)}</strong><br/>
                 적정 주가 = (${fmtNum(m1.fair_per, "", 2)} / ${fmtNum(s7.pe_used, "", 2)}) × ${fmtPrice(s7.current_price, p.currency)} = <code>${fmtPrice(m1.fair_price, p.currency)}</code> (${fmtSigned(m1.upside_pct)})`;
                })()
              : `<span class="muted">양수 PER 또는 향후 EPS 성장률 데이터 부족으로 산출 불가</span>`
          }
        </div>
        <div class="formula-box">
          <strong>방법② Finviz 향후 5년 EPS 예상 성장률 (EPS next 5Y)</strong><br/>
          ${
            m2.available && isFiniteNum(m2.fair_price)
              ? (() => {
                  const gUsed = isFiniteNum(m2.growth_used_pct) ? m2.growth_used_pct : m2.growth_pct;
                  const capTag = m2.capped ? ` <span class="muted small">(보수적 상한 ${fmtNum(gUsed, "%", 1)} 적용)</span>` : "";
                  return `기대성장률 <code>${fmtNum(m2.growth_pct, "%", 2)}</code>${capTag} → 적정 PER = 8.5 + 2 × ${fmtNum(gUsed, "", 2)} = <strong>${fmtNum(m2.fair_per, "배", 2)}</strong><br/>
                 적정 주가 = (${fmtNum(m2.fair_per, "", 2)} / ${fmtNum(s7.pe_used, "", 2)}) × ${fmtPrice(s7.current_price, p.currency)} = <code>${fmtPrice(m2.fair_price, p.currency)}</code> (${fmtSigned(m2.upside_pct)})`;
                })()
              : `<span class="muted">Finviz 5년 EPS 성장률 미제공 (신규 상장 등)</span>`
          }
        </div>
      </div>

      <div class="card">
        <div class="card-head"><h3>${escHtml(s8.title || "8. ROE (자기자본이익률)")}</h3>${badgeHtml(s8.status)}</div>
        <div class="summary-callout ${statusMeta(s8.status).callout}">${escHtml(s8.summary || "-")}</div>
        <div class="formula-box">
          워런 버핏 ROE 3대 기준: ① 낮은 부채(D/E <strong>${fmtNum(s8.debt_to_equity)}</strong>) · ② 장기 지속성(표준편차 <strong>${fmtNum(s8.std_roe_pct, "%p", 1)}</strong>) · ③ 높은 ROE(<code>≥ 15%</code>)
        </div>
        <div class="chart-box"><canvas id="chartStep8"></canvas></div>
      </div>

      <div class="card" style="grid-column: 1 / -1;">
        <div class="card-head"><h3>${escHtml(s9.title || "9. ROIC (투하자본이익률)")}</h3>${badgeHtml(s9.status)}</div>
        <div class="summary-callout ${statusMeta(s9.status).callout}">${escHtml(s9.summary || "-")}</div>
        <div class="step-grid" style="align-items:center;">
          <div class="chart-box"><canvas id="chartStep9"></canvas></div>
          <div class="table-wrap">
            <table class="data-table roic-tier-table">
              <thead><tr><th>ROIC 수준</th><th>해석 (해달 기준표)</th></tr></thead>
              <tbody>
                ${roicTiers
                  .map(([rng, desc, active]) => `<tr class="${active ? "active-tier" : ""}"><td>${escHtml(rng)}</td><td>${escHtml(desc)}${active ? " ◀ 현재" : ""}</td></tr>`)
                  .join("")}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>

    <div class="card" style="margin-top:24px;">
      <div class="card-head">
        <h3>정성 분석 (IR 공시 · 증권사 리포트 · 최신 이슈 종합)</h3>
        ${q.generated_by ? `<span class="badge badge-neutral">${escHtml(q.generated_by)}</span>` : ""}
      </div>
      <p style="margin-top:0;">${escHtml(q.business_overview || "정성 분석 요약이 아직 등록되지 않았습니다.")}</p>

      <div class="qual-grid" style="margin-top:18px;">
        <div>
          <h4>📰 최근 관련 이슈</h4>
          <ul class="qual-list">${renderQualList(q.recent_issues)}</ul>
        </div>
        <div>
          <h4>❗ 핵심 리스크</h4>
          <ul class="qual-list">${renderQualList(q.key_risks)}</ul>
        </div>
        <div>
          <h4>🚀 미래 수익 모델 및 성장 동력</h4>
          <ul class="qual-list">${renderQualList(q.growth_drivers)}</ul>
        </div>
      </div>

      ${
        q.multiple_expansion && q.multiple_expansion.summary
          ? (() => {
              const mx = q.multiple_expansion;
              const mxCls = mx.score === "높음" ? "badge-pass" : mx.score === "주의" ? "badge-fail" : "badge-warn";
              const cats = Array.isArray(mx.catalysts) ? mx.catalysts : [];
              return `<div class="formula-box" style="margin-top:20px;border-left:4px solid var(--primary);">
                <div class="card-head" style="margin-bottom:8px;">
                  <h4 style="margin:0;">📈 시장 기대감 &amp; 멀티플 확장 매력도 (높은 PER 정당화 여부)</h4>
                  <span class="badge ${mxCls}">${escHtml(mx.verdict || mx.score || "판단")}</span>
                </div>
                <p style="margin:0 0 10px;">${escHtml(mx.summary)}</p>
                ${
                  cats.length
                    ? `<ul style="margin:0 0 10px;padding-left:18px;">${cats.map((c) => `<li>${escHtml(c)}</li>`).join("")}</ul>`
                    : ""
                }
                ${mx.watch_out ? `<div class="muted small"><strong>⚠️ 멀티플 축소 경계 트리거:</strong> ${escHtml(mx.watch_out)}</div>` : ""}
              </div>`;
            })()
          : ""
      }

      ${
        q.investment_thesis
          ? `<div class="thesis-box" style="margin-top:20px;">
              <h4 style="margin-top:0;">🎯 투자 매력 및 종합 전략</h4>
              <p><strong>• 단기 관점:</strong> ${escHtml(q.investment_thesis.short_term || "-")}</p>
              <p><strong>• 중장기 관점:</strong> ${escHtml(q.investment_thesis.long_term || "-")}</p>
              <p style="margin-bottom:0;"><strong>• 전략 요약:</strong> ${escHtml(q.investment_thesis.strategy || "-")}</p>
            </div>`
          : ""
      }

      ${
        r.review && r.review.summary
          ? (() => {
              const rev = r.review;
              const revMeta = statusMeta(rev.status);
              const revIssues = Array.isArray(rev.issues) ? rev.issues : [];
              return `<div class="formula-box" style="margin-top:20px;border-left:4px solid #10b981;">
                <div class="card-head" style="margin-bottom:8px;">
                  <h4 style="margin:0;">🛡️ 배포 전 출처·내용 자동 검토 결과</h4>
                  <span class="badge ${revMeta.cls}">${revMeta.icon} ${escHtml(rev.status === "pass" ? "검토 통과" : rev.status === "fail" ? "검토 경고" : "유의 사항")}</span>
                </div>
                <p style="margin:0 0 6px;">${escHtml(rev.summary)}</p>
                ${rev.source_verification ? `<div class="muted small" style="margin-bottom:8px;">${escHtml(rev.source_verification)}</div>` : ""}
                ${
                  revIssues.length
                    ? `<ul style="margin:0 0 8px;padding-left:18px;font-size:0.86rem;">${revIssues
                        .map((it) => `<li><strong>[${escHtml(it.section || "검토")}]</strong> ${escHtml(it.detail || "")}</li>`)
                        .join("")}</ul>`
                    : ""
                }
                <div class="muted small">${escHtml(rev.reviewer || "")}${rev.reviewed_at ? ` · ${escHtml(fmtKst(rev.reviewed_at))}` : ""}</div>
              </div>`;
            })()
          : ""
      }

      <div style="margin-top:20px;">
        <h4>🔗 데이터 · SEC IR 공시 · 참고 뉴스/리포트 출처</h4>
        <div class="source-chips">${sourceChips}${secChips}</div>
        ${
          combinedNews.length
            ? `<ul class="qual-list" style="margin-top:12px;">
                ${combinedNews
                  .map((n) => {
                    const href = safeUrl(n?.url);
                    const titleHtml = href
                      ? `<a href="${escHtml(href)}" target="_blank" rel="noopener"><strong>${escHtml(n?.title || "")}</strong></a>`
                      : `<strong>${escHtml(n?.title || "")}</strong>`;
                    return `<li>${titleHtml}<span class="muted small">${escHtml(n?.publisher || "")} · ${escHtml(n?.date || "")}</span></li>`;
                  })
                  .join("")}
              </ul>`
            : ""
        }
      </div>
    </div>
  `;

  drawDetailCharts(r);

  const quickPanel = document.getElementById("quickListPanel");
  document.getElementById("btnToggleQuickList")?.addEventListener("click", () => {
    quickPanel?.classList.toggle("hidden");
  });
  document.getElementById("btnCloseQuickList")?.addEventListener("click", () => {
    quickPanel?.classList.add("hidden");
  });
}

function renderChart(canvasId, hasData, emptyMessage, configBuilder) {
  const canvas = document.getElementById(canvasId);
  if (!canvas) return;
  const box = canvas.parentElement;

  if (typeof Chart === "undefined") {
    if (box) box.outerHTML = `<div class="chart-empty">차트 라이브러리(Chart.js)를 불러오지 못했습니다.</div>`;
    return;
  }

  if (!hasData) {
    if (box) box.outerHTML = `<div class="chart-empty">${escHtml(emptyMessage)}</div>`;
    return;
  }

  try {
    STATE.charts.push(new Chart(canvas, configBuilder()));
  } catch {
    if (box) box.outerHTML = `<div class="chart-empty">차트 렌더링 중 오류가 발생했습니다.</div>`;
  }
}

function drawDetailCharts(r) {
  const st = r.steps || {};
  const isKrw = String(r.profile?.currency || "USD").toUpperCase() === "KRW";
  const revDivisor = isKrw ? 1e6 : 1000;
  const revUnit = isKrw ? "조원" : "$B";
  const priceLabel = isKrw ? "주가 (₩)" : "주가 ($)";
  const commonOpts = { responsive: true, maintainAspectRatio: false, plugins: { legend: { position: "bottom" } } };

  const inc = Array.isArray(st.step1_revenue?.history) ? st.step1_revenue.history : [];
  renderChart(
    "chartStep1",
    inc.some((d) => isFiniteNum(d?.revenue_usd_m) || isFiniteNum(d?.revenue_growth_pct)),
    "매출 시계열 데이터가 없습니다.",
    () => ({
      data: {
        labels: inc.map((d) => d.period),
        datasets: [
          {
            type: "bar",
            label: `매출 (${revUnit})`,
            data: inc.map((d) => (isFiniteNum(d?.revenue_usd_m) ? +(Number(d.revenue_usd_m) / revDivisor).toFixed(2) : null)),
            backgroundColor: "#3b82f6",
            yAxisID: "y",
          },
          {
            type: "line",
            label: "YoY 성장률 (%)",
            data: inc.map((d) => (isFiniteNum(d?.revenue_growth_pct) ? Number(d.revenue_growth_pct) : null)),
            borderColor: "#10b981",
            backgroundColor: "#10b981",
            tension: 0.3,
            yAxisID: "y1",
          },
        ],
      },
      options: {
        ...commonOpts,
        scales: {
          y: { position: "left", title: { display: true, text: revUnit } },
          y1: { position: "right", grid: { drawOnChartArea: false }, title: { display: true, text: "%" } },
        },
      },
    })
  );

  const rat = Array.isArray(st.step2_analyst_ratings?.monthly) ? st.step2_analyst_ratings.monthly : [];
  renderChart(
    "chartStep2",
    rat.some((d) => isFiniteNum(d?.strong_buy) || isFiniteNum(d?.buy) || isFiniteNum(d?.hold) || isFiniteNum(d?.sell) || isFiniteNum(d?.strong_sell)),
    "월별 애널리스트 의견 데이터가 없습니다.",
    () => ({
      type: "bar",
      data: {
        labels: rat.map((d) => d.month),
        datasets: [
          { label: "Strong Buy", data: rat.map((d) => d.strong_buy ?? 0), backgroundColor: "#15803d" },
          { label: "Buy", data: rat.map((d) => d.buy ?? 0), backgroundColor: "#4ade80" },
          { label: "Hold", data: rat.map((d) => d.hold ?? 0), backgroundColor: "#fbbf24" },
          { label: "Sell", data: rat.map((d) => d.sell ?? 0), backgroundColor: "#f87171" },
          { label: "Strong Sell", data: rat.map((d) => d.strong_sell ?? 0), backgroundColor: "#b91c1c" },
        ],
      },
      options: { ...commonOpts, scales: { x: { stacked: true }, y: { stacked: true } } },
    })
  );

  const eps = Array.isArray(st.step3_analyst_estimates?.eps_estimates) ? st.step3_analyst_estimates.eps_estimates : [];
  renderChart(
    "chartStep3",
    eps.some((d) => isFiniteNum(d?.low) || isFiniteNum(d?.avg) || isFiniteNum(d?.high)),
    "향후 EPS 애널리스트 추정치가 없습니다.",
    () => ({
      type: "bar",
      data: {
        labels: eps.map((d) => d.period),
        datasets: [
          { label: "EPS Low", data: eps.map((d) => (isFiniteNum(d?.low) ? Number(d.low) : null)), backgroundColor: "#94a3b8" },
          { label: "EPS Avg", data: eps.map((d) => (isFiniteNum(d?.avg) ? Number(d.avg) : null)), backgroundColor: "#2563eb" },
          { label: "EPS High", data: eps.map((d) => (isFiniteNum(d?.high) ? Number(d.high) : null)), backgroundColor: "#10b981" },
        ],
      },
      options: commonOpts,
    })
  );

  const peH = Array.isArray(st.step4_per?.history) ? st.step4_per.history : [];
  renderChart(
    "chartStep4",
    peH.some((d) => isFiniteNum(d?.pe) || isFiniteNum(d?.forward_pe)),
    "과거 PER 시계열 데이터가 없습니다 (신규 상장 또는 적자 구간).",
    () => ({
      type: "line",
      data: {
        labels: peH.map((d) => d.period),
        datasets: [
          { label: "PE Ratio", data: peH.map((d) => (isFiniteNum(d?.pe) ? Number(d.pe) : null)), borderColor: "#2563eb", backgroundColor: "#2563eb", tension: 0.25 },
          { label: "Forward PE", data: peH.map((d) => (isFiniteNum(d?.forward_pe) ? Number(d.forward_pe) : null)), borderColor: "#f59e0b", backgroundColor: "#f59e0b", borderDash: [5, 5], tension: 0.25 },
        ],
      },
      options: commonOpts,
    })
  );

  const pegH = Array.isArray(st.step5_peg_dividend?.history) ? st.step5_peg_dividend.history : [];
  renderChart(
    "chartStep5",
    pegH.some((d) => isFiniteNum(d?.peg)),
    "과거 PEG 시계열 데이터가 없습니다 (신규 상장 또는 미산출).",
    () => ({
      type: "bar",
      data: {
        labels: pegH.map((d) => d.period),
        datasets: [
          {
            label: "PEG Ratio",
            data: pegH.map((d) => (isFiniteNum(d?.peg) ? Number(d.peg) : null)),
            backgroundColor: pegH.map((d) => (isFiniteNum(d?.peg) && Number(d.peg) <= 1.0 ? "#10b981" : "#f59e0b")),
          },
        ],
      },
      options: commonOpts,
    })
  );

  const pt = st.step6_fair_value?.analyst_target || {};
  const dcfV = st.step6_fair_value?.dcf?.fair_value;
  const fvEntries = [
    { label: "현재가", value: r.profile?.current_price, color: "#0f172a" },
    { label: "목표가 Low", value: pt.low, color: "#94a3b8" },
    { label: "목표가 Avg", value: pt.average, color: "#2563eb" },
    { label: "목표가 High", value: pt.high, color: "#10b981" },
    { label: "자체 DCF", value: dcfV, color: "#8b5cf6" },
  ].filter((item) => isFiniteNum(item.value));

  renderChart(
    "chartStep6",
    fvEntries.length > 0,
    "비교 가능한 주가/목표가 데이터가 없습니다.",
    () => ({
      type: "bar",
      data: {
        labels: fvEntries.map((e) => e.label),
        datasets: [{ label: priceLabel, data: fvEntries.map((e) => Number(e.value)), backgroundColor: fvEntries.map((e) => e.color) }],
      },
      options: { ...commonOpts, plugins: { legend: { display: false } } },
    })
  );

  const roeH = Array.isArray(st.step8_roe?.history) ? st.step8_roe.history : [];
  renderChart(
    "chartStep8",
    roeH.some((d) => isFiniteNum(d?.roe) || isFiniteNum(d?.debt_to_equity)),
    "과거 ROE 및 부채비율 시계열 데이터가 없습니다.",
    () => ({
      data: {
        labels: roeH.map((d) => d.period),
        datasets: [
          { type: "bar", label: "ROE (%)", data: roeH.map((d) => (isFiniteNum(d?.roe) ? Number(d.roe) : null)), backgroundColor: "#2563eb", yAxisID: "y" },
          { type: "line", label: "Debt/Equity", data: roeH.map((d) => (isFiniteNum(d?.debt_to_equity) ? Number(d.debt_to_equity) : null)), borderColor: "#ef4444", tension: 0.25, yAxisID: "y1" },
        ],
      },
      options: {
        ...commonOpts,
        scales: {
          y: { position: "left", title: { display: true, text: "ROE %" } },
          y1: { position: "right", grid: { drawOnChartArea: false }, title: { display: true, text: "D/E" } },
        },
      },
    })
  );

  const roicH = Array.isArray(st.step9_roic?.history) ? st.step9_roic.history : [];
  renderChart(
    "chartStep9",
    roicH.some((d) => isFiniteNum(d?.roic)),
    "과거 ROIC 시계열 데이터가 없습니다.",
    () => ({
      type: "bar",
      data: {
        labels: roicH.map((d) => d.period),
        datasets: [
          {
            label: "ROIC (%)",
            data: roicH.map((d) => (isFiniteNum(d?.roic) ? Number(d.roic) : null)),
            backgroundColor: roicH.map((d) => {
              if (!isFiniteNum(d?.roic)) return "#94a3b8";
              const v = Number(d.roic);
              return v >= 20 ? "#15803d" : v >= 15 ? "#22c55e" : v >= 10 ? "#f59e0b" : "#ef4444";
            }),
          },
        ],
      },
      options: commonOpts,
    })
  );
}

async function triggerAnalyze(tickerInput) {
  const ticker = String(tickerInput || "").trim();
  if (!ticker) return;

  const banner = getActiveStatusBanner();
  if (banner) banner.classList.remove("hidden");

  const tkEsc = escHtml(ticker);
  const cfg = getGhConfig();
  if (!cfg.repo || !cfg.token) {
    if (banner) {
      banner.innerHTML = `⚠️ GitHub Actions 연동을 위해 우측 상단 <strong>⚙️ GitHub 연동 설정</strong>에서 저장소(<code>owner/repo</code>)와 PAT 토큰을 먼저 입력해 주세요.<br/>(로컬 터미널에서는 <code>python scripts/analyze_stock.py ${tkEsc}</code> 로 즉시 실행할 수 있습니다.)`;
    }
    openModal();
    return;
  }

  const publishNotion = document.getElementById("publishNotionCheck")?.checked ?? false;

  // FIFO Queue: if another stock is already running, queue it cleanly (1-by-1)
  if (isAnalysisBusy()) {
    const alreadyPending = STATE.pendingTickers.some((p) => p.ticker === ticker);
    const alreadyQueued = STATE.queue.some((q) => q.ticker === ticker);
    if (!alreadyPending && !alreadyQueued) {
      STATE.queue.push({ ticker, publishNotion });
      saveQueue();
    }
    const pos = STATE.queue.findIndex((q) => q.ticker === ticker) + 1;
    if (banner) {
      banner.innerHTML = `🕒 <strong>${tkEsc}</strong> 종목이 대기 큐 <strong>#${pos || 1}</strong>에 등록되었습니다. 현재 진행 중인 분석이 끝나면 순서대로 자동 실행됩니다.`;
    }
    renderJobsPanel();
    if (!STATE.pollTimer) STATE.pollTimer = setTimeout(loadJobStatuses, 10000);
    return;
  }

  await dispatchAnalyzeNow(ticker, publishNotion);
}

async function dispatchAnalyzeNow(ticker, publishNotion) {
  if (STATE.dispatching) return;
  const banner = getActiveStatusBanner();
  if (banner) banner.classList.remove("hidden");
  const tkEsc = escHtml(ticker);
  const cfg = getGhConfig();
  if (!cfg.repo || !cfg.token) return;

  if (banner) {
    banner.innerHTML = `⏳ <strong>${tkEsc}</strong> 분석 워크플로우를 GitHub Actions에 요청 중입니다...`;
  }

  STATE.dispatching = true;
  try {
    const repoPath = normalizeRepoInput(cfg.repo);
    const url = `https://api.github.com/repos/${repoPath}/actions/workflows/analyze-stock.yml/dispatches`;
    const res = await fetch(url, {
      method: "POST",
      headers: {
        Accept: "application/vnd.github+json",
        Authorization: `Bearer ${cfg.token}`,
        "X-GitHub-Api-Version": "2022-11-28",
      },
      body: JSON.stringify({
        ref: cfg.branch || "main",
        inputs: { ticker, publish_notion: publishNotion },
      }),
    });

    if (res.status === 204) {
      const actionsHref = safeUrl(`https://github.com/${repoPath}/actions`);
      if (banner) {
        banner.innerHTML = `✅ <strong>${tkEsc}</strong> 리포트 조사가 시작되었습니다! 분석 · 검토 · Pages 자동 배포까지 약 1분 소요되며, 아래 상태 패널에서 실시간으로 확인할 수 있습니다.${actionsHref ? ` <a href="${escHtml(actionsHref)}" target="_blank" rel="noopener noreferrer">GitHub Actions 진행 상황 보기 →</a>` : ""}`;
      }
      if (!STATE.pendingTickers.some((item) => item.ticker === ticker)) {
        STATE.pendingTickers.unshift({ ticker, startedAt: Date.now(), sawActiveRun: false });
      }
      renderJobsPanel();
      setTimeout(loadJobStatuses, 6000);
    } else {
      const errTxt = await res.text();
      if (banner) {
        banner.innerHTML = `❌ 요청 실패 (${res.status}): ${escHtml(errTxt.slice(0, 180))}`;
      }
    }
  } catch (err) {
    if (banner) {
      banner.innerHTML = `❌ 네트워크 오류: ${escHtml(err?.message || "알 수 없는 오류")}`;
    }
  } finally {
    STATE.dispatching = false;
  }
}

function showSettingsError(msg) {
  const el = document.getElementById("settingsError");
  if (!el) return;
  if (!msg) {
    el.textContent = "";
    el.classList.add("hidden");
  } else {
    el.textContent = msg;
    el.classList.remove("hidden");
  }
}

function openModal() {
  const cfg = getGhConfig();
  document.getElementById("cfgRepo").value = cfg.repo;
  document.getElementById("cfgBranch").value = cfg.branch;
  document.getElementById("cfgToken").value = cfg.token;
  const persistEl = document.getElementById("cfgPersistToken");
  if (persistEl) persistEl.checked = cfg.persistToken;
  showSettingsError("");
  document.getElementById("settingsModal").classList.remove("hidden");
}

function closeModal() {
  document.getElementById("settingsModal").classList.add("hidden");
  showSettingsError("");
}

function handleRoute() {
  const seq = ++STATE.routeSeq;
  const hash = window.location.hash || "#/";
  const match = hash.match(/^#\/report\/([^/?#]+)/);
  if (match) {
    let decoded = match[1];
    try {
      decoded = decodeURIComponent(match[1]);
    } catch {
      // Keep raw segment if malformed percent-encoding
    }
    if (decoded.trim()) {
      openReport(decoded, seq);
      return;
    }
  }
  clearCharts();
  document.title = "해달 정기주주총회 · 9단계 주식 분석 리포트";
  document.getElementById("detailView").classList.add("hidden");
  document.getElementById("dashboardView").classList.remove("hidden");
  renderDashboard();
}

async function loadSymbols() {
  try {
    const res = await fetch(`./data/symbols.json?t=${Date.now()}`);
    if (!res.ok) return;
    const json = await res.json();
    if (Array.isArray(json?.symbols)) {
      STATE.symbols = json.symbols.map((row) => ({
        ticker: String(row[0] || ""),
        nameEn: String(row[1] || ""),
        nameKo: String(row[2] || ""),
        market: String(row[3] || "US"),
        tkLow: String(row[0] || "").toLowerCase(),
        codeLow: String(row[0] || "").split(".")[0].toLowerCase(),
        enLow: String(row[1] || "").toLowerCase(),
        koLow: String(row[2] || "").toLowerCase(),
      }));
    }
  } catch {
    STATE.symbols = [];
  }
}

function searchSymbols(rawQuery, limit = 8) {
  const q = (rawQuery || "").trim().toLowerCase();
  if (!q || !STATE.symbols.length) return [];
  const scored = [];
  for (let i = 0; i < STATE.symbols.length; i++) {
    const s = STATE.symbols[i];
    let score = 0;
    if (s.tkLow === q || s.codeLow === q) score = 1000;
    else if (s.koLow && s.koLow === q) score = 950;
    else if (s.enLow && s.enLow === q) score = 900;
    else if (s.tkLow.startsWith(q) || s.codeLow.startsWith(q)) score = 700;
    else if (s.koLow && s.koLow.startsWith(q)) score = 650;
    else if (s.enLow && s.enLow.startsWith(q)) score = 600;
    else if (s.koLow && s.koLow.includes(q)) score = 400;
    else if (s.enLow && s.enLow.includes(q)) score = 300;
    else if (s.tkLow.includes(q)) score = 200;
    if (score > 0) {
      // Slight boost for symbols with Korean alias / major stocks
      if (s.koLow) score += 20;
      scored.push({ s, score });
    }
  }
  scored.sort((a, b) => b.score - a.score || a.s.ticker.length - b.s.ticker.length);
  return scored.slice(0, limit).map((x) => x.s);
}

function renderSelectedSymbolBar() {
  const bar = document.getElementById("selectedSymbolBar");
  if (!bar) return;
  const sel = STATE.selectedSymbol;
  if (!sel) {
    bar.classList.add("hidden");
    bar.innerHTML = "";
    return;
  }
  const flag = sel.market === "US" ? "🇺🇸" : "🇰🇷";
  const labelName = [sel.nameKo, sel.nameEn].filter(Boolean).join(" · ");
  bar.innerHTML = `<span>✅ 확정 종목: ${flag} <strong>${escHtml(sel.ticker)}</strong>${labelName ? ` · ${escHtml(labelName)}` : ""} (${escHtml(sel.market)})</span><button type="button" id="btnClearSelectedSymbol" title="선택 해제">✕</button>`;
  bar.classList.remove("hidden");
  document.getElementById("btnClearSelectedSymbol")?.addEventListener("click", () => {
    STATE.selectedSymbol = null;
    const inp = document.getElementById("tickerInput");
    if (inp) {
      inp.value = "";
      inp.focus();
    }
    renderSelectedSymbolBar();
    hideSymbolDropdown();
  });
}

function selectSymbol(sym) {
  STATE.selectedSymbol = sym;
  const inp = document.getElementById("tickerInput");
  if (inp) {
    const label = sym.nameKo || sym.nameEn;
    inp.value = label ? `${sym.ticker} (${label})` : sym.ticker;
  }
  renderSelectedSymbolBar();
  hideSymbolDropdown();
}

function hideSymbolDropdown() {
  const dd = document.getElementById("symbolDropdown");
  if (dd) {
    dd.classList.add("hidden");
    dd.innerHTML = "";
  }
  STATE.acMatches = [];
  STATE.acActiveIdx = -1;
}

function renderSymbolDropdown(query) {
  const dd = document.getElementById("symbolDropdown");
  if (!dd) return;
  const q = (query || "").trim();
  if (!q) {
    hideSymbolDropdown();
    return;
  }
  const matches = searchSymbols(q, 20);
  STATE.acMatches = matches;
  STATE.acActiveIdx = matches.length ? 0 : -1;

  if (!matches.length) {
    dd.innerHTML = `<div class="ac-empty">일치하는 미국/한국 상장 종목이 없습니다. 영문 티커 또는 정확한 한글 종목명을 입력해 주세요.</div>`;
    dd.classList.remove("hidden");
    return;
  }

  dd.innerHTML = matches
    .map((s, idx) => {
      const mktCls = s.market === "US" ? "ac-mkt-us" : "ac-mkt-kr";
      const flag = s.market === "US" ? "🇺🇸" : "🇰🇷";
      const displayNames = [s.nameKo, s.nameEn].filter(Boolean).join(" · ");
      return `<div class="ac-item${idx === 0 ? " active" : ""}" role="option" data-ac-idx="${idx}">
        <div class="ac-left">
          <span class="ac-ticker">${escHtml(s.ticker)}</span>
          <span class="ac-name">${escHtml(displayNames || s.ticker)}</span>
        </div>
        <span class="ac-mkt ${mktCls}">${flag} ${escHtml(s.market)}</span>
      </div>`;
    })
    .join("");
  dd.classList.remove("hidden");
}

function updateAcHighlight() {
  const dd = document.getElementById("symbolDropdown");
  if (!dd) return;
  dd.querySelectorAll(".ac-item").forEach((el, idx) => {
    el.classList.toggle("active", idx === STATE.acActiveIdx);
  });
}

document.addEventListener("DOMContentLoaded", () => {
  const tickerInput = document.getElementById("tickerInput");
  const symbolDropdown = document.getElementById("symbolDropdown");

  tickerInput.addEventListener("input", () => {
    STATE.selectedSymbol = null;
    renderSelectedSymbolBar();
    renderSymbolDropdown(tickerInput.value);
  });

  tickerInput.addEventListener("compositionend", () => {
    if (!STATE.selectedSymbol) {
      renderSymbolDropdown(tickerInput.value);
    }
  });

  tickerInput.addEventListener("focus", () => {
    if (!STATE.selectedSymbol && tickerInput.value.trim()) {
      renderSymbolDropdown(tickerInput.value);
    }
  });

  tickerInput.addEventListener("keydown", (e) => {
    if (e.isComposing || e.keyCode === 229) return;
    if (!STATE.acMatches.length) return;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      STATE.acActiveIdx = (STATE.acActiveIdx + 1) % STATE.acMatches.length;
      updateAcHighlight();
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      STATE.acActiveIdx = (STATE.acActiveIdx - 1 + STATE.acMatches.length) % STATE.acMatches.length;
      updateAcHighlight();
    } else if (e.key === "Enter" && !symbolDropdown.classList.contains("hidden")) {
      e.preventDefault();
      const picked = STATE.acMatches[Math.max(0, STATE.acActiveIdx)];
      if (picked) selectSymbol(picked);
    } else if (e.key === "Escape") {
      hideSymbolDropdown();
    }
  });

  symbolDropdown.addEventListener("click", (e) => {
    const item = e.target.closest(".ac-item");
    if (!item) return;
    const idx = Number(item.dataset.acIdx);
    if (STATE.acMatches[idx]) selectSymbol(STATE.acMatches[idx]);
  });

  // Prevent scroll chaining from autocomplete list to page body
  symbolDropdown.addEventListener(
    "wheel",
    (e) => {
      const atTop = symbolDropdown.scrollTop <= 0 && e.deltaY < 0;
      const atBottom =
        symbolDropdown.scrollTop + symbolDropdown.clientHeight >= symbolDropdown.scrollHeight - 1 && e.deltaY > 0;
      if (atTop || atBottom) {
        e.preventDefault();
      }
      e.stopPropagation();
    },
    { passive: false }
  );

  document.addEventListener("click", (e) => {
    if (!e.target.closest(".autocomplete-wrap")) {
      hideSymbolDropdown();
    }
  });

  document.getElementById("analyzeForm").addEventListener("submit", (e) => {
    e.preventDefault();
    let chosen = STATE.selectedSymbol;
    if (!chosen && STATE.symbols.length) {
      const q = tickerInput.value.trim().toLowerCase();
      chosen = STATE.symbols.find((s) => s.tkLow === q || s.codeLow === q || (s.koLow && s.koLow === q)) || null;
      if (chosen) selectSymbol(chosen);
    }
    if (!chosen) {
      renderSymbolDropdown(tickerInput.value);
      const banner = document.getElementById("triggerStatus");
      if (banner) {
        banner.classList.remove("hidden");
        banner.innerHTML = "⚠️ 자동완성 목록에서 미국/한국 상장 종목을 정확히 선택한 뒤 조사를 시작해 주세요.";
      }
      return;
    }
    triggerAnalyze(chosen.ticker);
  });
  document.getElementById("filterSearch").addEventListener("input", renderDashboard);
  document.getElementById("sortSelect").addEventListener("change", renderDashboard);
  document.getElementById("btnHome").addEventListener("click", () => {
    window.location.hash = "#/";
  });
  document.getElementById("btnSettings").addEventListener("click", openModal);
  document.getElementById("btnCloseModal").addEventListener("click", closeModal);
  document.getElementById("modalBackdrop").addEventListener("click", closeModal);

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !document.getElementById("settingsModal").classList.contains("hidden")) {
      closeModal();
    }
  });

  document.getElementById("tabActiveReports")?.addEventListener("click", () => {
    STATE.viewTab = "active";
    renderDashboard();
  });
  document.getElementById("tabArchivedReports")?.addEventListener("click", () => {
    STATE.viewTab = "archived";
    renderDashboard();
  });
  document.getElementById("btnViewFlat")?.addEventListener("click", () => {
    STATE.groupMode = "flat";
    localStorage.setItem("haedal_group_mode", "flat");
    renderDashboard();
  });
  document.getElementById("btnViewSector")?.addEventListener("click", () => {
    STATE.groupMode = "sector";
    localStorage.setItem("haedal_group_mode", "sector");
    renderDashboard();
  });

  document.addEventListener("click", (e) => {
    const secBtn = e.target.closest("[data-action='toggle-sector']");
    if (secBtn) {
      const sec = secBtn.dataset.sector || "";
      if (sec) {
        if (STATE.collapsedSectors.has(sec)) STATE.collapsedSectors.delete(sec);
        else STATE.collapsedSectors.add(sec);
        renderDashboard();
      }
      return;
    }
    const dismissBtn = e.target.closest("[data-action='dismiss-job']");
    if (dismissBtn) {
      const key = dismissBtn.dataset.jobKey || "";
      if (key) {
        STATE.dismissedJobs.add(key);
        saveDismissedJobs();
        renderJobsPanel();
      }
      return;
    }
    const arcBtn = e.target.closest("[data-action='archive-report']");
    if (arcBtn) {
      setArchived(arcBtn.dataset.ticker || "", true);
      return;
    }
    const unarcBtn = e.target.closest("[data-action='unarchive-report']");
    if (unarcBtn) {
      setArchived(unarcBtn.dataset.ticker || "", false);
      return;
    }
    const cancelBtn = e.target.closest("[data-action='cancel-queue']");
    if (cancelBtn) {
      const tk = cancelBtn.dataset.ticker || "";
      STATE.queue = STATE.queue.filter((q) => q.ticker !== tk);
      saveQueue();
      renderJobsPanel();
      return;
    }
    const btn = e.target.closest("[data-action='reanalyze']");
    if (btn) {
      triggerAnalyze(btn.dataset.ticker || "");
    }
  });

  document.getElementById("btnClearSettings").addEventListener("click", () => {
    localStorage.removeItem("haedal_gh_repo");
    localStorage.removeItem("haedal_gh_branch");
    localStorage.removeItem("haedal_gh_token");
    sessionStorage.removeItem("haedal_gh_token");
    document.getElementById("cfgRepo").value = "";
    document.getElementById("cfgBranch").value = "main";
    document.getElementById("cfgToken").value = "";
    const persistEl = document.getElementById("cfgPersistToken");
    if (persistEl) persistEl.checked = false;
    closeModal();
  });

  document.getElementById("settingsForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const repo = normalizeRepoInput(document.getElementById("cfgRepo").value);
    const branch = document.getElementById("cfgBranch").value.trim() || "main";
    const token = document.getElementById("cfgToken").value.trim();
    const persist = Boolean(document.getElementById("cfgPersistToken")?.checked);

    if (repo && !/^[^/\s]+\/[^/\s]+$/.test(repo)) {
      showSettingsError("저장소는 owner/repo 형식으로 입력해 주세요 (예: username/rich-haedal-stock-analysis).");
      return;
    }

    localStorage.setItem("haedal_gh_repo", repo);
    localStorage.setItem("haedal_gh_branch", branch);
    if (persist) {
      localStorage.setItem("haedal_gh_token", token);
      sessionStorage.removeItem("haedal_gh_token");
    } else {
      sessionStorage.setItem("haedal_gh_token", token);
      localStorage.removeItem("haedal_gh_token");
    }
    closeModal();
  });

  window.addEventListener("hashchange", handleRoute);
  loadUserPrefs();
  loadQueue();
  Promise.all([loadSymbols(), loadIndex()]).then(() => {
    renderDashboard();
    handleRoute();
    loadJobStatuses();
  });
});
