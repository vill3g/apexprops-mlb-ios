"""
Adversarial Stress Test Suite — Milestone 3 (Frontend Quantum Terminal).

Adversarially challenges:
1. DOM Integrity: Global uniqueness of HTML IDs, verification of all M3 contract IDs.
2. Corrupt / Degraded Telemetry Handling: Headless Node.js execution of renderGeminiDossier
   under adversarial, empty, missing, and corrupted payloads.
3. Sports and Investments Universe Isolation: CSS rules and JavaScript guards.
4. Zero-Lag 60fps & Containment: Elimination of forced synchronous reflows and presence of GPU acceleration.
"""

import json
import os
import re
import subprocess
from collections import Counter
import pytest
from bs4 import BeautifulSoup

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
STATIC_DIR = os.path.join(PROJECT_ROOT, "static")
HTML_PATH = os.path.join(STATIC_DIR, "saas_dashboard.html")
CSS_PATH = os.path.join(STATIC_DIR, "css", "mobile-polish.css")


@pytest.fixture(scope="module")
def html_source():
    with open(HTML_PATH, "r", encoding="utf-8") as f:
        return f.read()


@pytest.fixture(scope="module")
def css_source():
    with open(CSS_PATH, "r", encoding="utf-8") as f:
        return f.read()


@pytest.fixture(scope="module")
def parsed_soup(html_source):
    return BeautifulSoup(html_source, "html.parser")


# ============================================================================
# 1. ADVERSARIAL DOM INTEGRITY CHECKS
# ============================================================================

class TestAdversarialDOMIntegrity:
    """Stress tests HTML ID uniqueness and contract element structure."""

    def test_global_html_id_uniqueness_raw(self, html_source):
        """No duplicate element IDs should exist anywhere in saas_dashboard.html."""
        id_pattern = re.compile(r'\bid=["\']([^"\']+)["\']')
        all_ids = id_pattern.findall(html_source)
        counts = Counter(all_ids)
        duplicates = {k: v for k, v in counts.items() if v > 1}
        assert len(duplicates) == 0, f"Duplicate HTML IDs found in saas_dashboard.html: {duplicates}"

    def test_bs4_parsed_id_uniqueness(self, parsed_soup):
        """BeautifulSoup DOM node tree must have strictly unique element IDs."""
        all_elements = parsed_soup.find_all(id=True)
        tag_ids = [el["id"] for el in all_elements]
        counts = Counter(tag_ids)
        duplicates = {k: v for k, v in counts.items() if v > 1}
        assert len(duplicates) == 0, f"Duplicate DOM element IDs in parsed HTML tree: {duplicates}"

    def test_all_contract_ids_exist_and_unique(self, parsed_soup):
        """Verify all Milestone 3 Quantum Terminal contract IDs exist and are unique."""
        contract_ids = [
            "gemini-live-dossier-card",
            "gemini-dossier-model-badge",
            "gemini-dossier-playbook-badge",
            "gemini-dossier-council-badge",
            "gemini-dossier-dir-badge",
            "gemini-dossier-conf-badge",
            "qt-greeks-ribbon",
            "qt-greek-delta",
            "qt-greek-gamma",
            "qt-greek-gamma-val",
            "qt-greek-theta",
            "qt-depth-bar",
            "qt-depth-bid-fill",
            "qt-depth-ask-fill",
            "qt-depth-obi-text",
            "qt-defense-wall-badge",
            "qt-whale-net",
            "qt-whale-sweeps-count",
            "qt-taker-aggressor-bias",
            "gemini-dossier-expandable-content",
            "qt-council-matrix",
            "qt-council-consensus-badge",
            "qt-council-consensus-mode",
            "qt-lead-conf",
            "qt-lead-model",
            "qt-lead-dir",
            "qt-lead-thesis",
            "qt-council-radar-sweep",
            "qt-council-consensus-badge",
            "qt-challenger-conf",
            "qt-challenger-model",
            "qt-challenger-dir",
            "qt-challenger-thesis",
            "qt-shields-status",
            "qt-council-active-guards",
            "qt-guard-spot-above-strike",
            "qt-guard-cushion-boundaries",
            "qt-guard-oversold-short-ban",
            "qt-guard-trend-alignment",
        ]

        card = parsed_soup.find(id="gemini-live-dossier-card")
        assert card is not None, "#gemini-live-dossier-card not found in HTML"

        for cid in contract_ids:
            matching = parsed_soup.find_all(id=cid)
            assert len(matching) == 1, f"Contract ID '{cid}' expected exactly 1 occurrence, found {len(matching)}"
            # Verify containment inside the card (except the card itself)
            if cid != "gemini-live-dossier-card":
                assert card.find(id=cid) is not None, f"Contract ID '{cid}' is not nested within #gemini-live-dossier-card"


# ============================================================================
# 2. ADVERSARIAL UNIVERSE ISOLATION CHECKS
# ============================================================================

class TestAdversarialUniverseIsolation:
    """Verifies that crypto Quantum Terminal cannot leak into sports or investments."""

    def test_css_rules_sports_isolation(self, html_source, css_source):
        """Both inline stylesheet and mobile-polish.css must guarantee display: none !important for sports."""
        rule_pattern = re.compile(r'body\.universe-sports\s+#gemini-live-dossier-card\s*\{[^}]*display:\s*none\s*!important', re.IGNORECASE)
        assert rule_pattern.search(html_source) is not None, "Sports CSS isolation rule missing in saas_dashboard.html"
        assert rule_pattern.search(css_source) is not None, "Sports CSS isolation rule missing in mobile-polish.css"

    def test_css_rules_investments_isolation(self, html_source, css_source):
        """Both inline stylesheet and mobile-polish.css must guarantee display: none !important for investments."""
        rule_pattern = re.compile(r'body\.universe-investments\s+#gemini-live-dossier-card\s*\{[^}]*display:\s*none\s*!important', re.IGNORECASE)
        assert rule_pattern.search(html_source) is not None, "Investments CSS isolation rule missing in saas_dashboard.html"
        assert rule_pattern.search(css_source) is not None, "Investments CSS isolation rule missing in mobile-polish.css"

    def test_js_universe_guard_in_update_gemini_dossier(self, html_source):
        """updateGeminiLiveDossier must check window.currentUniverse and abort non-crypto fetches."""
        assert "async function updateGeminiLiveDossier" in html_source
        func_start = html_source.index("async function updateGeminiLiveDossier")
        func_end = html_source.index("function renderGeminiDossier", func_start)
        func_body = html_source[func_start:func_end]

        assert "currentUniverse" in func_body, "window.currentUniverse check missing in updateGeminiLiveDossier"
        assert "card.style.display = 'none'" in func_body, "Hiding card on non-crypto universe missing in JS"
        assert "return;" in func_body, "Early return guard missing in updateGeminiLiveDossier"


# ============================================================================
# 3. ZERO-LAG & HARDWARE ACCELERATION CHECKS
# ============================================================================

class TestAdversarialZeroLagAndContainment:
    """Verifies 60fps rendering, no forced reflows, and GPU hardware acceleration."""

    def test_no_synchronous_layout_reflows(self, html_source):
        """Zero forced reflows: ensure no offsetWidth layout flushing before style mutations."""
        assert "spotEl.offsetWidth" not in html_source, "Found forced reflow 'spotEl.offsetWidth' in saas_dashboard.html"

    def test_web_animations_api_present(self, html_source):
        """Verify Web Animations API element.animate() is used for GPU-accelerated tick flashes."""
        assert "spotEl.animate" in html_source, "Web Animations API spotEl.animate missing in saas_dashboard.html"

    def test_css_containment_and_gpu_compositing(self, css_source):
        """#gemini-live-dossier-card must have layout containment and GPU transform."""
        assert "#gemini-live-dossier-card" in css_source
        card_start = css_source.index("#gemini-live-dossier-card {")
        card_end = css_source.index("}", card_start)
        card_block = css_source[card_start:card_end]

        assert "contain: content" in card_block, "CSS layout containment missing from #gemini-live-dossier-card"
        assert "transform: translateZ(0)" in card_block, "GPU compositing translateZ(0) missing from #gemini-live-dossier-card"

    def test_radar_sweep_hardware_acceleration(self, css_source):
        """.quantum-radar-sweep must have will-change and transform: translateZ(0)."""
        assert ".quantum-radar-sweep" in css_source
        sweep_start = css_source.index(".quantum-radar-sweep {")
        sweep_end = css_source.index("}", sweep_start)
        sweep_block = css_source[sweep_start:sweep_end]

        assert "will-change: transform" in sweep_block
        assert "transform: translateZ(0)" in sweep_block


# ============================================================================
# 4. DEGRADED / CORRUPT TELEMETRY SIMULATION VIA NODE.JS
# ============================================================================

class TestAdversarialTelemetrySimulation:
    """Executes renderGeminiDossier against hostile, empty, and degraded telemetry payloads in Node.js."""

    @pytest.fixture(scope="class")
    def node_harness_script(self, html_source):
        """Extract renderGeminiDossier and support functions to a Node.js test harness."""
        start_marker = "function renderGeminiDossier(d) {"
        end_marker = "function toggleHeadTraderPanel()"
        assert start_marker in html_source, f"'{start_marker}' not found in HTML"
        assert end_marker in html_source, f"'{end_marker}' not found in HTML"
        start_idx = html_source.index(start_marker)
        end_idx = html_source.index(end_marker, start_idx)
        fn_code = html_source[start_idx:end_idx].strip()

        harness_js = f"""
// Mock DOM Element
class MockElement {{
    constructor(id) {{
        this.id = id;
        this.textContent = '';
        this.innerHTML = '';
        this.className = '';
        this.title = '';
        this.style = {{}};
        this.classList = {{
            _classes: new Set(),
            add: (c) => this.classList._classes.add(c),
            remove: (c) => this.classList._classes.delete(c),
            toggle: (c, force) => {{
                if (force === undefined) {{
                    if (this.classList._classes.has(c)) this.classList._classes.delete(c);
                    else this.classList._classes.add(c);
                }} else if (force) {{
                    this.classList._classes.add(c);
                }} else {{
                    this.classList._classes.delete(c);
                }}
            }},
            contains: (c) => this.classList._classes.has(c),
        }};
    }}
    querySelector(selector) {{
        return new MockElement('sub-' + selector);
    }}
}}

const elements = new Map();
function getOrCreateElement(id) {{
    if (!elements.has(id)) {{
        elements.set(id, new MockElement(id));
    }}
    return elements.get(id);
}}

// Mock document
const document = {{
    getElementById: (id) => getOrCreateElement(id),
    querySelector: (sel) => getOrCreateElement(sel.replace('#', '')),
}};

const window = {{
    currentUniverse: 'crypto',
}};

// Support helpers
const _gdEsc = s => String(s ?? '').replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
const _gdTone = {{ bull: '#34d399', bear: '#f87171', neut: '#4b5563' }};
const _gdCents = v => `${{Math.round(Number(v) * 100)}}¢`;
let _gdLast = null, _gdCloseAt = null;
function _gdTick() {{}}

// Injected renderGeminiDossier
{fn_code}

// Test runner function
function runPayloadTest(name, payload) {{
    try {{
        renderGeminiDossier(payload);
        return {{ name, success: true }};
    }} catch (err) {{
        return {{ name, success: false, error: err.stack || String(err) }};
    }}
}}

const testCases = JSON.parse(process.argv[2]);
const results = testCases.map(tc => runPayloadTest(tc.name, tc.payload));
console.log(JSON.stringify(results));
"""
        return harness_js

    def test_degraded_telemetry_payloads(self, node_harness_script, tmp_path):
        """Pass adversarial, empty, and partial payloads into renderGeminiDossier."""
        adversarial_test_cases = [
            {"name": "Empty Object", "payload": {}},
            {"name": "Null Trade", "payload": {"direction": "PASS", "trade": None}},
            {"name": "Undefined Direction", "payload": {"direction": None, "confidence": None}},
            {"name": "Missing Greeks", "payload": {"direction": "YES", "confidence": 75.0, "greeks": None}},
            {"name": "Corrupt Greeks (strings instead of numbers)", "payload": {
                "greeks": {
                    "digital_delta": "invalid",
                    "digital_gamma": "not-a-number",
                    "theta_decay_per_sec_pct": "none",
                    "strike_cliff_risk": None,
                    "d2_score": "bad"
                }
            }},
            {"name": "Missing Microstructure", "payload": {"direction": "NO", "microstructure": None}},
            {"name": "Extreme OBI Outliers", "payload": {
                "microstructure": {
                    "depth_imbalance_top5": 999.0,
                    "wall_detected": True,
                    "wall_side": "UNKNOWN_WALL_SIDE",
                    "wall_ratio": "infinite"
                }
            }},
            {"name": "Missing Whale Flow", "payload": {"whale_flow": None}},
            {"name": "Corrupt Whale Flow", "payload": {
                "whale_flow": {
                    "net_aggressor_cvd": "NaN",
                    "whale_blocks_50plus_yes": None,
                    "whale_blocks_50plus_no": "none"
                }
            }},
            {"name": "Missing Council", "payload": {"council": None}},
            {"name": "Corrupt Council Object", "payload": {
                "council": {
                    "mode": None,
                    "lead_trader": None,
                    "risk_challenger": None,
                    "math_guards": None
                }
            }},
            {"name": "All Math Guards Null", "payload": {
                "council": {
                    "mode": "MATH_VETO",
                    "math_guards": {
                        "spot_above_strike": None,
                        "cushion_boundaries": None,
                        "oversold_shorting_ban": None,
                        "trend_alignment": None
                    }
                }
            }},
            {"name": "Nested Panel Fallback", "payload": {
                "panel": {
                    "playbook": "MOMENTUM_BREAKOUT",
                    "greeks": {"digital_delta": 0.45, "digital_gamma": 0.02, "theta_decay_per_sec_pct": -0.005},
                    "microstructure": {"depth_imbalance_top5": 0.35, "wall_detected": True, "wall_side": "BID_WALL", "wall_ratio": 4.2},
                    "whale_flow": {"net_aggressor_cvd": 45.2, "whale_blocks_50plus_yes": 3, "whale_blocks_50plus_no": 1},
                    "council": {"mode": "UNANIMOUS_CONFLUENCE", "status": "AGREEMENT"}
                }
            }},
            {"name": "XSS / Script Injection In Thesis & Strings", "payload": {
                "direction": "YES",
                "reason": "<script>alert('xss')</script>",
                "model": "<img src=x onerror=alert(1)>",
                "council": {
                    "lead_trader": {"reason": "<svg onload=alert(1)>"},
                    "risk_challenger": {"reason": "<b>safe bold</b>"}
                }
            }}
        ]

        harness_file = tmp_path / "harness.js"
        with open(harness_file, "w", encoding="utf-8") as f:
            f.write(node_harness_script)

        # Run via node
        cmd = ["node", str(harness_file), json.dumps(adversarial_test_cases)]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=True)

        results = json.loads(proc.stdout)
        failures = [r for r in results if not r["success"]]
        assert len(failures) == 0, f"renderGeminiDossier threw exceptions under degraded payloads: {failures}"
        assert len(results) == len(adversarial_test_cases)
