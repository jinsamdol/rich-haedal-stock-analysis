"""
End-to-end headless Chrome (CDP) UI verification for docs/ SPA.
Uses only Python stdlib + local Chrome/Edge binary.
"""
from __future__ import annotations

import base64
import functools
import hashlib
import http.server
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DOCS_DIR = REPO_ROOT / "docs"

BROWSER_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]


def find_browser() -> str:
    for path in BROWSER_CANDIDATES:
        if os.path.isfile(path):
            return path
    for name in ("chrome", "google-chrome", "chromium", "msedge"):
        found = shutil.which(name)
        if found:
            return found
    raise RuntimeError("No Chrome or Edge executable found.")


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:
        pass


class SimpleCDPClient:
    """Minimal RFC 6455 WebSocket client for Chrome DevTools Protocol."""

    def __init__(self, ws_url: str, timeout: float = 15.0) -> None:
        assert ws_url.startswith("ws://"), f"Unexpected WS URL: {ws_url}"
        rest = ws_url[5:]
        host_port, path = rest.split("/", 1)
        host, port_s = host_port.split(":")
        self.sock = socket.create_connection((host, int(port_s)), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET /{path} HTTP/1.1\r\n"
            f"Host: {host_port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("WebSocket handshake failed")
            buf += chunk
        header, self._leftover = buf.split(b"\r\n\r\n", 1)
        if b"101 " not in header.splitlines()[0]:
            raise RuntimeError(f"WebSocket upgrade rejected: {header!r}")
        expected = base64.b64encode(
            hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()
        ).decode()
        if expected.encode() not in header:
            raise RuntimeError("Invalid Sec-WebSocket-Accept")
        self._id = 0
        self.events: list[dict] = []

    def _recv_exact(self, n: int) -> bytes:
        while len(self._leftover) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("WebSocket closed unexpectedly")
            self._leftover += chunk
        out = self._leftover[:n]
        self._leftover = self._leftover[n:]
        return out

    def _send_frame(self, text: str) -> None:
        payload = text.encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def _recv_message(self) -> dict:
        while True:
            b1, b2 = self._recv_exact(2)
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._recv_exact(8))[0]
            mask = self._recv_exact(4) if masked else b""
            payload = self._recv_exact(length)
            if masked:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == 0x8:
                raise RuntimeError("WebSocket closed by peer")
            if opcode == 0x9:
                continue
            if opcode == 0x1:
                return json.loads(payload.decode("utf-8"))

    def send(self, method: str, params: dict | None = None) -> dict:
        self._id += 1
        req_id = self._id
        self._send_frame(json.dumps({"id": req_id, "method": method, "params": params or {}}))
        while True:
            msg = self._recv_message()
            if msg.get("id") == req_id:
                if "error" in msg:
                    raise RuntimeError(f"CDP error for {method}: {msg['error']}")
                return msg.get("result", {})
            self.events.append(msg)

    def eval_js(self, expr: str):
        res = self.send(
            "Runtime.evaluate",
            {"expression": expr, "returnByValue": True, "awaitPromise": True},
        )
        if "exceptionDetails" in res:
            raise AssertionError(f"JS exception during evaluate: {res['exceptionDetails']}")
        return res.get("result", {}).get("value")

    def close(self) -> None:
        try:
            self.sock.close()
        except Exception:
            pass


def wait_for(cdp: SimpleCDPClient, js_predicate: str, desc: str, timeout: float = 10.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if cdp.eval_js(js_predicate):
            return
        time.sleep(0.15)
    raise AssertionError(f"Timed out waiting for: {desc}")


def run_suite() -> None:
    handler = functools.partial(QuietHandler, directory=str(DOCS_DIR))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    http_port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    cdp_port = free_port()
    user_data_dir = tempfile.mkdtemp(prefix="haedal_ui_verify_")
    browser = find_browser()
    proc = subprocess.Popen(
        [
            browser,
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            f"--remote-debugging-port={cdp_port}",
            f"--user-data-dir={user_data_dir}",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    cdp = None
    try:
        ws_url = None
        deadline = time.time() + 15.0
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json/list", timeout=2) as r:
                    targets = json.loads(r.read().decode("utf-8"))
                for t in targets:
                    if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                        ws_url = t["webSocketDebuggerUrl"]
                        break
                if ws_url:
                    break
            except Exception:
                time.sleep(0.2)
        if not ws_url:
            raise RuntimeError("Failed to connect to Chrome DevTools Protocol")

        cdp = SimpleCDPClient(ws_url)
        cdp.send("Page.enable")
        cdp.send("Runtime.enable")
        cdp.send("Emulation.setDeviceMetricsOverride", {"width": 1280, "height": 900, "deviceScaleFactor": 1, "mobile": False})

        base_url = f"http://127.0.0.1:{http_port}/index.html"
        cdp.send("Page.navigate", {"url": base_url})

        expected_count = len(json.loads((DOCS_DIR / "data" / "index.json").read_text(encoding="utf-8")).get("reports", []))
        wait_for(cdp, f"document.querySelectorAll('#reportCardsGrid .report-card').length === {expected_count}", f"dashboard {expected_count} report cards")

        dash = cdp.eval_js(
            """(() => ({
                cards: document.querySelectorAll('#reportCardsGrid .report-card').length,
                rows: document.querySelectorAll('#summaryTableBody tr').length,
                countText: document.getElementById('reportCountText').textContent,
                bodyText: document.body.innerText,
                overflowX: document.documentElement.scrollWidth > window.innerWidth,
                chartJsLoaded: typeof Chart !== 'undefined',
            }))()"""
        )
        assert dash["cards"] == expected_count, f"Expected {expected_count} cards, got {dash['cards']}"
        assert dash["rows"] == expected_count, f"Expected {expected_count} table rows, got {dash['rows']}"
        assert f"총 {expected_count}개" in dash["countText"], dash["countText"]
        assert not dash["overflowX"], "Dashboard horizontal overflow on 1280px"
        for bad in ("NaN", "undefined", "null", "$-"):
            assert bad not in dash["bodyText"], f"Dashboard text leak: {bad}"
        print(f"[PASS] Dashboard loaded (cards={dash['cards']}, rows={dash['rows']}, Chart.js={dash['chartJsLoaded']})")

        # PC (1280px) US/KR Autocomplete test
        wait_for(cdp, "STATE.symbols.length > 10000", "symbols.json loaded (>10k symbols)")
        cdp.eval_js(
            """(() => {
                const inp = document.getElementById('tickerInput');
                inp.focus();
                inp.value = '삼성전자';
                inp.dispatchEvent(new Event('input'));
            })()"""
        )
        ac_kr = cdp.eval_js(
            """(() => ({
                visible: !document.getElementById('symbolDropdown').classList.contains('hidden'),
                firstText: document.querySelector('#symbolDropdown .ac-item')?.textContent || '',
            }))()"""
        )
        assert ac_kr["visible"] and "005930.KS" in ac_kr["firstText"], f"KR autocomplete failed on PC: {ac_kr}"
        cdp.eval_js("document.querySelector('#symbolDropdown .ac-item').click()")
        sel_text = cdp.eval_js("document.getElementById('selectedSymbolBar').textContent")
        assert "005930.KS" in sel_text and "확정 종목" in sel_text, f"Selected pill missing: {sel_text}"
        cdp.eval_js("document.getElementById('btnClearSelectedSymbol').click()")
        print("[PASS] PC (1280px) US/KR autocomplete dropdown, selection & clear")

        # Filter & sort tests
        cdp.eval_js(
            """(() => {
                const inp = document.getElementById('filterSearch');
                inp.value = 'AVGO';
                inp.dispatchEvent(new Event('input'));
            })()"""
        )
        assert cdp.eval_js("document.querySelectorAll('#reportCardsGrid .report-card').length") == 1, "Filter AVGO should show 1 card"

        cdp.eval_js(
            """(() => {
                const inp = document.getElementById('filterSearch');
                inp.value = 'ZZZ_NO_MATCH';
                inp.dispatchEvent(new Event('input'));
            })()"""
        )
        no_match_text = cdp.eval_js("document.getElementById('reportCardsGrid').innerText")
        assert "일치하는 리포트가 없습니다" in no_match_text, no_match_text

        cdp.eval_js(
            """(() => {
                const inp = document.getElementById('filterSearch');
                inp.value = '';
                inp.dispatchEvent(new Event('input'));
                const sel = document.getElementById('sortSelect');
                sel.value = 'score';
                sel.dispatchEvent(new Event('change'));
            })()"""
        )
        first_by_score = cdp.eval_js("document.querySelector('#reportCardsGrid .rc-ticker').textContent")
        max_pass = max((r.get("scorecard", {}).get("pass", 0) for r in json.loads((DOCS_DIR / "data" / "index.json").read_text(encoding="utf-8")).get("reports", [])), default=0)
        assert f"{max_pass}/9 충족" in first_by_score, f"Sort by score expected {max_pass}/9 first, got {first_by_score}"

        cdp.eval_js(
            """(() => {
                const sel = document.getElementById('sortSelect');
                sel.value = 'roic';
                sel.dispatchEvent(new Event('change'));
            })()"""
        )
        first_by_roic = cdp.eval_js("document.querySelector('#reportCardsGrid .rc-ticker').textContent")
        top_roic_item = max(
            json.loads((DOCS_DIR / "data" / "index.json").read_text(encoding="utf-8")).get("reports", []),
            key=lambda r: r.get("roic_pct") if r.get("roic_pct") is not None else -999,
        )
        top_roic_label = top_roic_item.get("name_ko") or top_roic_item["name"]
        assert top_roic_label in first_by_roic, f"Sort by roic expected {top_roic_label} first, got {first_by_roic}"
        print("[PASS] Dashboard search filter & sort controls")

        # Navigate to AVGO detail
        cdp.eval_js("window.location.hash = '#/report/AVGO'")
        wait_for(cdp, "document.querySelector('#detailView h1')?.textContent.includes('AVGO')", "AVGO detail view")
        avgo = cdp.eval_js(
            """(() => ({
                title: document.querySelector('#detailView h1').textContent,
                charts: STATE.charts.length,
                emptyCharts: document.querySelectorAll('#detailView .chart-empty').length,
                bodyText: document.getElementById('detailView').innerText,
                overflowX: document.documentElement.scrollWidth > window.innerWidth,
            }))()"""
        )
        assert avgo["charts"] == 8, f"AVGO expected 8 charts, got {avgo['charts']}"
        assert avgo["emptyCharts"] == 0, f"AVGO expected 0 empty charts, got {avgo['emptyCharts']}"
        assert not avgo["overflowX"], "AVGO horizontal overflow on 1280px"
        for bad in ("NaN", "undefined", "null", "$-"):
            assert bad not in avgo["bodyText"], f"AVGO detail text leak: {bad}"
        print(f"[PASS] AVGO detail rendered (charts={avgo['charts']}, emptyCharts={avgo['emptyCharts']})")

        # Navigate to ANT detail (IPO with nulls & empty Step 4/5 histories & negative EPS)
        cdp.eval_js("window.location.hash = '#/report/ANT'")
        wait_for(cdp, "document.querySelector('#detailView h1')?.textContent.includes('ANT')", "ANT detail view")
        ant = cdp.eval_js(
            """(() => ({
                title: document.querySelector('#detailView h1').textContent,
                charts: STATE.charts.length,
                emptyCharts: document.querySelectorAll('#detailView .chart-empty').length,
                bodyText: document.getElementById('detailView').innerText,
                overflowX: document.documentElement.scrollWidth > window.innerWidth,
            }))()"""
        )
        assert ant["charts"] == 6, f"ANT expected 6 charts (Step 4 & 5 empty), got {ant['charts']}"
        assert ant["emptyCharts"] == 2, f"ANT expected 2 empty-state placeholders, got {ant['emptyCharts']}"
        assert "-$1.00" in ant["bodyText"], "ANT negative EPS should render as -$1.00"
        assert "참고 2" in ant["bodyText"], "ANT detail hero should display 참고 2 badge"
        assert not ant["overflowX"], "ANT horizontal overflow on 1280px"
        for bad in ("NaN", "undefined", "null", "$-"):
            assert bad not in ant["bodyText"], f"ANT detail text leak: {bad}"
        print(f"[PASS] ANT detail rendered (charts={ant['charts']}, emptyCharts={ant['emptyCharts']}, negative EPS=-$1.00)")

        # Re-analyze button on Detail View shows visible #detailTriggerStatus & opens settings modal
        cdp.eval_js("document.querySelector('#detailView [data-action=\"reanalyze\"]').click()")
        reanalyze_state = cdp.eval_js(
            """(() => ({
                modalOpen: !document.getElementById('settingsModal').classList.contains('hidden'),
                detailBannerVisible: !document.getElementById('detailTriggerStatus').classList.contains('hidden'),
                detailBannerText: document.getElementById('detailTriggerStatus').innerText,
            }))()"""
        )
        assert reanalyze_state["modalOpen"], "Clicking reanalyze without token should open settings modal"
        assert reanalyze_state["detailBannerVisible"], "Detail view trigger status banner must be visible"
        assert "ANT" in reanalyze_state["detailBannerText"], reanalyze_state["detailBannerText"]

        # Settings modal validation + URL normalization + Escape close
        cdp.eval_js(
            """(() => {
                document.getElementById('cfgRepo').value = 'bad-repo-format';
                document.getElementById('settingsForm').dispatchEvent(new Event('submit', { cancelable: true }));
            })()"""
        )
        assert not cdp.eval_js("document.getElementById('settingsError').classList.contains('hidden')"), "Invalid repo format should show error"

        cdp.eval_js(
            """(() => {
                document.getElementById('cfgRepo').value = 'https://github.com/myorg/myrepo.git';
                document.getElementById('cfgBranch').value = 'main';
                document.getElementById('cfgToken').value = 'test_token';
                document.getElementById('settingsForm').dispatchEvent(new Event('submit', { cancelable: true }));
            })()"""
        )
        assert cdp.eval_js("localStorage.getItem('haedal_gh_repo')") == "myorg/myrepo", "Repo URL should normalize to owner/repo"
        assert cdp.eval_js("document.getElementById('settingsModal').classList.contains('hidden')"), "Valid submit should close modal"

        cdp.eval_js("openModal(); document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));")
        assert cdp.eval_js("document.getElementById('settingsModal').classList.contains('hidden')"), "Escape key should close modal"
        cdp.eval_js("document.getElementById('btnClearSettings').click()")
        print("[PASS] Re-analyze banner, settings modal validation, URL normalization & Escape close")

        # Mobile viewport (375x812) comprehensive UX verification
        cdp.send("Emulation.setDeviceMetricsOverride", {"width": 375, "height": 812, "deviceScaleFactor": 2, "mobile": True})
        assert not cdp.eval_js("document.documentElement.scrollWidth > window.innerWidth"), "ANT horizontal overflow on 375px mobile"

        cdp.eval_js("window.location.hash = '#/'")
        wait_for(cdp, "!document.getElementById('dashboardView').classList.contains('hidden')", "return to dashboard")
        mob_dash = cdp.eval_js(
            """(() => {
                const th1 = document.querySelector('#summaryTable thead th:first-child');
                const td1 = document.querySelector('#summaryTable tbody td:first-child');
                const hint = document.querySelector('#dashboardView .mobile-scroll-hint');
                const brand = document.querySelector('.brand-title');
                return {
                    overflowX: document.documentElement.scrollWidth > window.innerWidth,
                    th1Pos: th1 ? getComputedStyle(th1).position : '',
                    td1Pos: td1 ? getComputedStyle(td1).position : '',
                    hintVisible: hint ? getComputedStyle(hint).display !== 'none' : false,
                    brandH: brand ? Math.round(brand.getBoundingClientRect().height) : 0,
                };
            })()"""
        )
        assert not mob_dash["overflowX"], "Dashboard horizontal overflow on 375px mobile"
        assert mob_dash["th1Pos"] == "sticky" and mob_dash["td1Pos"] == "sticky", f"Summary table sticky col inactive: {mob_dash}"
        assert mob_dash["hintVisible"], "Dashboard mobile scroll hint should be visible at 375px"
        assert mob_dash["brandH"] <= 32, f"Topbar brand title wrapped at 375px: height={mob_dash['brandH']}px"

        for mob_tk, expect_actions in (("AVGO", True), ("005930.KS", False)):
            cdp.eval_js(f"window.location.hash = '#/report/{mob_tk}'")
            wait_for(cdp, f"document.querySelector('#detailView h1')?.textContent.includes('{mob_tk}')", f"mobile {mob_tk} detail")
            mob_det = cdp.eval_js(
                """(() => {
                    const checkWrap = (sel) => {
                        const tbl = document.querySelector(sel);
                        const wrap = tbl ? tbl.closest('.table-wrap') : null;
                        return wrap ? { sw: wrap.scrollWidth, cw: wrap.clientWidth } : null;
                    };
                    const estTh1 = document.querySelector('#detailView .estimates-table thead th:first-child');
                    const quickBtn = document.getElementById('btnToggleQuickList');
                    const quickPanel = document.getElementById('quickListPanel');
                    const closeBtn = document.getElementById('btnCloseQuickList');
                    quickBtn?.click();
                    const openedOk = quickPanel ? !quickPanel.classList.contains('hidden') : false;
                    const quickOverflow = document.documentElement.scrollWidth > window.innerWidth;
                    closeBtn?.click();
                    const closedOk = quickPanel ? quickPanel.classList.contains('hidden') : false;
                    return {
                        overflowX: document.documentElement.scrollWidth > window.innerWidth,
                        criteria: checkWrap('#detailView .criteria-table'),
                        actions: checkWrap('#detailView .actions-table'),
                        roic: checkWrap('#detailView .roic-tier-table'),
                        estTh1Pos: estTh1 ? getComputedStyle(estTh1).position : '',
                        openedOk,
                        quickOverflow,
                        closedOk,
                    };
                })()"""
            )
            assert not mob_det["overflowX"], f"{mob_tk} horizontal overflow on 375px mobile"
            assert mob_det["criteria"] and mob_det["criteria"]["sw"] <= mob_det["criteria"]["cw"], f"{mob_tk} criteria table overflow: {mob_det['criteria']}"
            assert mob_det["roic"] and mob_det["roic"]["sw"] <= mob_det["roic"]["cw"], f"{mob_tk} ROIC table overflow: {mob_det['roic']}"
            if expect_actions:
                assert mob_det["actions"] and mob_det["actions"]["sw"] <= mob_det["actions"]["cw"], f"{mob_tk} Step 2 actions table overflow: {mob_det['actions']}"
            assert mob_det["estTh1Pos"] == "sticky", f"{mob_tk} Step 3 estimates sticky col inactive: {mob_det['estTh1Pos']}"
            assert mob_det["openedOk"] and mob_det["closedOk"] and not mob_det["quickOverflow"], f"{mob_tk} quick list toggle failed at 375px: {mob_det}"

        print("[PASS] Mobile 375x812 audit (Dashboard, AVGO, 005930.KS: zero overflow, card-tables, sticky cols, quick list)")

        # Error route check
        cdp.eval_js("window.location.hash = '#/report/DOESNOTEXIST'")
        wait_for(cdp, "document.getElementById('detailView').innerText.includes('리포트를 불러올 수 없습니다')", "missing report error view")
        print("[PASS] Unknown ticker route shows graceful error state")

        # XSS + missing/null fields stress test
        xss_res = cdp.eval_js(
            """(() => {
                window.__xss = 0;
                STATE.index = [{
                    ticker: 'X<img src=x onerror="window.__xss=1">',
                    name: 'AT&T "Corp"',
                    sector: null,
                    current_price: null,
                    scorecard: null,
                    notion_url: 'javascript:alert(1)',
                }];
                window.location.hash = '#/';
                renderDashboard();
                const dashHtml = document.getElementById('reportCardsGrid').innerHTML;

                renderReportDetail({
                    ticker: 'EDGE<script>window.__xss=2</script>',
                    profile: { long_name: 'Edge & Co', current_price: null, website: 'javascript:void(0)' },
                    scorecard: null,
                    steps: {
                        step1_revenue: { status: 'unknown_status', history: [] },
                        step3_analyst_estimates: {
                            status: 'neutral',
                            revenue_estimates: [{ period: '0Y', low_usd_m: null, avg_usd_m: undefined, high_usd_m: 1000, growth_pct: null }],
                            eps_estimates: [],
                        },
                        step6_fair_value: { status: 'neutral', analyst_target: {}, dcf: {}, financial_health: {} },
                        step7_graham: { status: 'neutral', method1_geom_avg: {}, method2_finviz_5y: {} },
                    },
                    sources: {},
                    qualitative: {
                        news_en: [{ title: '<img src=x onerror="window.__xss=3">', url: 'javascript:alert(1)', publisher: 'P&Q', date: '2026' }],
                    },
                });
                const detailText = document.getElementById('detailView').innerText;
                return {
                    xssTriggered: window.__xss,
                    hasJavascriptHref: document.body.innerHTML.includes('javascript:'),
                    hasZeroDollarBug: detailText.includes('$0B'),
                    hasDollarNaBug: detailText.includes('$N/A'),
                    emptyChartCount: document.querySelectorAll('#detailView .chart-empty').length,
                };
            })()"""
        )
        assert xss_res["xssTriggered"] == 0, f"XSS triggered: {xss_res}"
        assert not xss_res["hasJavascriptHref"], "javascript: URL must be blocked"
        assert not xss_res["hasZeroDollarBug"], "null low_usd_m must not render as $0B"
        assert not xss_res["hasDollarNaBug"], "undefined avg_usd_m must not render as $N/A"
        assert xss_res["emptyChartCount"] == 8, f"All 8 empty charts should render placeholder, got {xss_res['emptyChartCount']}"
        print(f"[PASS] XSS & null-contract stress test ({xss_res})")

        # Inspect collected CDP runtime exceptions & console errors
        exceptions = [e for e in cdp.events if e.get("method") == "Runtime.exceptionThrown"]
        console_errors = [
            e for e in cdp.events
            if e.get("method") == "Runtime.consoleAPICalled" and e.get("params", {}).get("type") == "error"
        ]
        # Ignore the intentional 404 fetch for DOESNOTEXIST if logged by browser network
        assert not exceptions, f"Uncaught JS exceptions: {exceptions}"
        assert not console_errors, f"Console errors: {console_errors}"
        print("[PASS] Zero uncaught JS exceptions and zero console.error calls across entire suite!")
    finally:
        if cdp:
            cdp.close()
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        httpd.shutdown()
        shutil.rmtree(user_data_dir, ignore_errors=True)


if __name__ == "__main__":
    run_suite()
