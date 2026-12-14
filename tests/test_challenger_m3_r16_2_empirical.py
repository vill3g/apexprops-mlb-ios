"""
Empirical Challenge & Stress Test Suite: Milestone 3 Frontend Quantum Terminal
Challenger 2 (Milestone 3, Round 16)

Scope:
1. Zero forced synchronous layout reflows (elimination of offsetWidth/offsetHeight in tick & poll handlers)
2. Web Animations API execution and headless/legacy browser fallbacks
3. Granular dirty-checking DOM engine efficiency (zero redundant mutations)
4. Rapid asset switching stress test (zero flicker to $--- and cache population verification)
5. Multi-universe styling and polling isolation
"""

import os
import sys
import re
import asyncio
import pytest

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

from playwright.sync_api import sync_playwright

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
HTML_PATH = os.path.join(REPO_ROOT, "static", "saas_dashboard.html")
CSS_PATH = os.path.join(REPO_ROOT, "static", "css", "mobile-polish.css")


@pytest.fixture(scope="module")
def html_content():
    with open(HTML_PATH, "r", encoding="utf-8") as f:
        return f.read()


@pytest.fixture(scope="module")
def css_content():
    with open(CSS_PATH, "r", encoding="utf-8") as f:
        return f.read()


@pytest.fixture(scope="module")
def browser_context():
    """Headless Chromium instance with authenticated session for empirical DOM execution."""
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    p = sync_playwright().start()
    browser = p.chromium.launch(headless=True)
    context = browser.new_context()
    # Inject auth token so saas_dashboard.html stays loaded without redirecting to login.html
    context.add_init_script("localStorage.setItem('saas_token', 'mock_jwt_token_for_playwright_test');")
    yield context
    context.close()
    browser.close()
    p.stop()


def _extract_exact_function_body(source: str, func_name: str) -> str:
    """Extract exact function block between its outer { and matching }."""
    pat = rf"(?:async\s+)?function\s+{func_name}\s*\([^)]*\)\s*\{{"
    m = re.search(pat, source)
    if not m:
        return ""
    start_brace = m.end() - 1
    depth = 0
    end_idx = start_brace
    for i in range(start_brace, len(source)):
        c = source[i]
        if c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                end_idx = i + 1
                break
    return source[m.start():end_idx]


# ============================================================================
# 1. STATIC CODE AUDIT: REFLOW ELIMINATION & ZERO FORCED REFLOWS
# ============================================================================

class TestStaticReflowElimination:
    """Verifies that forced synchronous layout reflow triggers are eliminated."""

    def test_void_spot_el_offset_width_completely_eliminated(self, html_content):
        """Line 26927 legacy reflow trigger `void spotEl.offsetWidth` must be 100% eliminated."""
        assert "void spotEl.offsetWidth" not in html_content, (
            "CRITICAL: Found 'void spotEl.offsetWidth' in saas_dashboard.html! "
            "Forced reflow on price ticks causes severe frame drops."
        )

    def test_tick_and_polling_handlers_free_of_layout_reads(self, html_content):
        """
        Extract the exact code bodies of high-frequency tick and polling functions:
        - updateSpotPriceDisplay
        - renderGeminiDossier
        - updateGeminiLiveDossier
        - _pushSpotMid
        - _gdTick
        Assert that zero layout calculation getters are invoked.
        """
        reflow_getters = [
            "offsetWidth",
            "offsetHeight",
            "offsetTop",
            "offsetLeft",
            "getBoundingClientRect",
            "getComputedStyle",
        ]

        target_funcs = [
            "updateSpotPriceDisplay",
            "renderGeminiDossier",
            "updateGeminiLiveDossier",
            "_pushSpotMid",
            "_gdTick",
        ]

        for func_name in target_funcs:
            func_body = _extract_exact_function_body(html_content, func_name)
            assert len(func_body) > 10, f"Expected function {func_name} body not extracted"

            for getter in reflow_getters:
                assert getter not in func_body, (
                    f"VIOLATION: High-frequency function '{func_name}' invokes layout getter '{getter}', "
                    f"risking forced synchronous layout reflow during 60fps streaming."
                )


# ============================================================================
# 2. RUNTIME BROWSER AUDIT: REFLOW SPY IN REAL CHROMIUM
# ============================================================================

class TestRuntimeReflowInstrumentation:
    """Instruments HTMLElement prototype in real Chromium to detect any layout reads at runtime."""

    def test_zero_reflows_during_high_frequency_price_ticks(self, browser_context):
        page = browser_context.new_page()
        page.goto(f"file:///{HTML_PATH.replace(os.sep, '/')}")
        page.wait_for_selector("#exec-spot", state="attached")

        # Inject reflow trap spy
        spy_setup = """
        () => {
            window.__reflowReads = 0;
            window.__reflowLog = [];
            const trap = (name) => {
                window.__reflowReads++;
                window.__reflowLog.push(name);
            };
            const origOffsetWidth = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'offsetWidth');
            if (origOffsetWidth) {
                Object.defineProperty(HTMLElement.prototype, 'offsetWidth', {
                    get: function() { trap('offsetWidth'); return origOffsetWidth.get.call(this); }
                });
            }
            const origOffsetHeight = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'offsetHeight');
            if (origOffsetHeight) {
                Object.defineProperty(HTMLElement.prototype, 'offsetHeight', {
                    get: function() { trap('offsetHeight'); return origOffsetHeight.get.call(this); }
                });
            }
            const origGetBoundingClientRect = Element.prototype.getBoundingClientRect;
            Element.prototype.getBoundingClientRect = function() {
                trap('getBoundingClientRect');
                return origGetBoundingClientRect.apply(this, arguments);
            };
        }
        """
        page.evaluate(spy_setup)

        # Trigger 60 high-frequency price ticks across oscillating prices
        tick_script = """
        () => {
            window.__reflowReads = 0;
            window.__reflowLog = [];
            let spot = 67300.0;
            for (let i = 0; i < 60; i++) {
                spot += (i % 2 === 0 ? 5.5 : -4.2);
                updateSpotPriceDisplay(spot, 'BTC');
            }
            return {
                reads: window.__reflowReads,
                log: window.__reflowLog,
                finalText: document.getElementById('exec-spot')?.textContent
            };
        }
        """
        res = page.evaluate(tick_script)
        page.close()

        assert res["reads"] == 0, f"Detected {res['reads']} forced reflow reads during price ticks: {res['log']}"
        assert "$67," in res["finalText"]

    def test_zero_reflows_during_dossier_renders(self, browser_context):
        page = browser_context.new_page()
        page.goto(f"file:///{HTML_PATH.replace(os.sep, '/')}")
        page.wait_for_selector("#gemini-live-dossier-card", state="attached")

        dossier_payload = {
            "has_decision": True,
            "direction": "YES",
            "confidence": 78.5,
            "playbook": "TREND_EXPANSION",
            "model": "gemini-3.6-flash",
            "reason": "Strong orderbook wall absorption and bullish CVD divergence",
            "spot_minus_strike": 42.50,
            "seconds_left": 480,
            "trade": {"ask": 0.54, "fee": 0.02, "break_even": 0.56, "edge": 0.22, "side": "YES"},
            "greeks": {
                "digital_delta": 0.0142,
                "digital_gamma": 0.0018,
                "theta_decay_per_sec_pct": -0.0003,
                "strike_cliff_risk": "SAFE_CONVICTION"
            },
            "microstructure": {
                "depth_imbalance_top5": 0.35,
                "wall_detected": True,
                "wall_side": "BID_WALL",
                "wall_price": 67200,
                "wall_ratio": 3.8
            },
            "whale_flow": {
                "whale_blocks_50plus_yes": 4,
                "whale_blocks_50plus_no": 1,
                "net_aggressor_cvd": 12.4,
                "taker_aggressor_bias": "STRONG_BUY_AGGRESSION"
            },
            "council": {
                "mode": "UNANIMOUS_CONFLUENCE",
                "status": "AGREEMENT",
                "is_unanimous": True,
                "lead_trader": {"model": "Gemini 3.6 Flash", "direction": "YES", "confidence": 80.0, "reason": "Bullish breakout"},
                "risk_challenger": {"model": "Gemini 3.5 Flash", "direction": "YES", "confidence": 75.0, "reason": "Veto cleared"},
                "math_guards": {
                    "spot_above_strike": {"triggered": False},
                    "cushion_boundaries": {"triggered": False},
                    "oversold_shorting_ban": {"triggered": False},
                    "trend_alignment": {"triggered": False}
                }
            }
        }

        import json
        payload_json = json.dumps(dossier_payload)

        # Inject reflow trap and call renderGeminiDossier 30 times
        test_script = f"""
        () => {{
            window.__reflowReads = 0;
            const origOffsetWidth = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'offsetWidth');
            if (origOffsetWidth) {{
                Object.defineProperty(HTMLElement.prototype, 'offsetWidth', {{
                    get: function() {{ window.__reflowReads++; return origOffsetWidth.get.call(this); }}
                }});
            }}
            const d = {payload_json};
            for (let i = 0; i < 30; i++) {{
                renderGeminiDossier(d);
            }}
            return {{
                reads: window.__reflowReads,
                delta: document.getElementById('qt-greek-delta')?.textContent,
                consensus: document.getElementById('qt-council-consensus-badge')?.textContent
            }};
        }}
        """
        res = page.evaluate(test_script)
        page.close()

        assert res["reads"] == 0, f"Detected {res['reads']} forced reflow reads during renderGeminiDossier"
        assert res["delta"] == "+0.0142"
        assert res["consensus"] == "UNANIMOUS"


# ============================================================================
# 3. WEB ANIMATIONS API & FALLBACK ADVERSARIAL STRESS TEST
# ============================================================================

class TestWebAnimationsApiFallback:
    """Verifies that Web Animations API works, handles getAnimations errors, and falls back cleanly."""

    def test_web_animations_api_executed_in_supporting_browser(self, browser_context):
        page = browser_context.new_page()
        page.goto(f"file:///{HTML_PATH.replace(os.sep, '/')}")
        page.wait_for_selector("#exec-spot", state="attached")

        script = """
        () => {
            const spotEl = document.getElementById('exec-spot');
            let animateCalled = false;
            let keyframesPassed = null;
            const origAnimate = spotEl.animate;
            spotEl.animate = function(keyframes, options) {
                animateCalled = true;
                keyframesPassed = keyframes;
                return origAnimate.apply(this, arguments);
            };

            updateSpotPriceDisplay(67890.12, 'BTC');
            return {
                animateCalled,
                hasKeyframes: Array.isArray(keyframesPassed) && keyframesPassed.length === 3,
                text: spotEl.textContent
            };
        }
        """
        res = page.evaluate(script)
        page.close()

        assert res["animateCalled"] is True, "spotEl.animate should have been called"
        assert res["hasKeyframes"] is True, "spotEl.animate should pass scale/brightness keyframes"
        assert "$67,890.12" in res["text"]

    def test_fallback_when_animate_is_undefined(self, browser_context):
        """Simulate headless or legacy browser where Element.prototype.animate is undefined."""
        page = browser_context.new_page()
        page.goto(f"file:///{HTML_PATH.replace(os.sep, '/')}")
        page.wait_for_selector("#exec-spot", state="attached")

        script = """
        async () => {
            const spotEl = document.getElementById('exec-spot');
            // Remove animate function to simulate legacy/unsupported environment
            delete spotEl.animate;
            HTMLElement.prototype.animate = undefined;

            let rafCalled = false;
            const origRaf = window.requestAnimationFrame;
            window.requestAnimationFrame = function(cb) {
                rafCalled = true;
                return origRaf(cb);
            };

            updateSpotPriceDisplay(67999.00, 'BTC');

            // Wait a tick for requestAnimationFrame to fire
            await new Promise(r => requestAnimationFrame(r));

            return {
                rafCalled,
                hasPulseTick: spotEl.classList.contains('pulse-tick'),
                text: spotEl.textContent
            };
        }
        """
        res = page.evaluate(script)
        page.close()

        assert res["rafCalled"] is True, "Fallback should schedule requestAnimationFrame"
        assert res["hasPulseTick"] is True, "Fallback should add 'pulse-tick' class on next frame"
        assert "$67,999.00" in res["text"]

    def test_resilience_when_get_animations_throws(self, browser_context):
        """Older browser with Element.prototype.animate but throwing getAnimations()."""
        page = browser_context.new_page()
        page.goto(f"file:///{HTML_PATH.replace(os.sep, '/')}")
        page.wait_for_selector("#exec-spot", state="attached")

        script = """
        () => {
            const spotEl = document.getElementById('exec-spot');
            spotEl.getAnimations = () => {
                throw new Error('Synthetic Browser NotSupportedError: getAnimations not implemented');
            };

            let animateCompleted = false;
            const origAnimate = spotEl.animate;
            spotEl.animate = function(kf, opts) {
                animateCompleted = true;
                return origAnimate.apply(this, arguments);
            };

            try {
                updateSpotPriceDisplay(68120.50, 'BTC');
                return { success: true, animateCompleted };
            } catch(e) {
                return { success: false, error: e.message };
            }
        }
        """
        res = page.evaluate(script)
        page.close()

        assert res["success"] is True, f"Threw unexpected error: {res.get('error')}"
        assert res["animateCompleted"] is True, "animate() should execute even if getAnimations throws"


# ============================================================================
# 4. GRANULAR DIRTY CHECKING & DOM STABILITY
# ============================================================================

class TestGranularDirtyCheckingDOM:
    """Verifies that _setTxt and _setHtml prevent redundant DOM mutations."""

    def test_zero_dom_mutations_on_identical_payloads(self, browser_context):
        page = browser_context.new_page()
        page.goto(f"file:///{HTML_PATH.replace(os.sep, '/')}")
        page.wait_for_selector("#gemini-live-dossier-card", state="attached")

        test_script = """
        () => {
            const card = document.getElementById('gemini-live-dossier-card');
            const d = {
                has_decision: true,
                direction: 'YES',
                confidence: 82.0,
                playbook: 'TREND_EXPANSION',
                model: 'gemini-3.6-flash',
                reason: 'Sustained delta buffer',
                spot_minus_strike: 35.0,
                greeks: { digital_delta: 0.015, digital_gamma: 0.002, theta_decay_per_sec_pct: -0.0001, strike_cliff_risk: 'SAFE' },
                microstructure: { depth_imbalance_top5: 0.25, wall_detected: true, wall_side: 'BID_WALL', wall_ratio: 3.5 },
                whale_flow: { whale_blocks_50plus_yes: 2, whale_blocks_50plus_no: 0, net_aggressor_cvd: 8.5 },
                council: { mode: 'UNANIMOUS_CONFLUENCE', status: 'AGREEMENT', is_unanimous: true }
            };

            // First render: populate DOM
            renderGeminiDossier(d);

            // Install MutationObserver
            let mutationCount = 0;
            const observer = new MutationObserver((mutations) => {
                mutationCount += mutations.length;
            });
            observer.observe(card, {
                childList: true,
                subtree: true,
                characterData: true,
                attributes: true,
                attributeFilter: ['class', 'style', 'title']
            });

            // Re-render the EXACT same payload 25 times
            for (let i = 0; i < 25; i++) {
                renderGeminiDossier(d);
            }

            const records = observer.takeRecords();
            const childMutations = records.filter(r => r.type === 'childList').length;
            observer.disconnect();
            return { childMutations };
        }
        """
        res = page.evaluate(test_script)
        page.close()

        assert res["childMutations"] == 0, (
            f"DIRTY CHECKING FAILURE: {res['childMutations']} childList mutations occurred "
            f"when rendering identical payloads! DOM nodes are being unnecessarily replaced."
        )

    def test_single_field_change_causes_minimal_mutation(self, browser_context):
        page = browser_context.new_page()
        page.goto(f"file:///{HTML_PATH.replace(os.sep, '/')}")
        page.wait_for_selector("#gemini-live-dossier-card", state="attached")

        test_script = """
        () => {
            const card = document.getElementById('gemini-live-dossier-card');
            const d1 = {
                has_decision: true,
                direction: 'YES',
                confidence: 80.0,
                playbook: 'TREND_EXPANSION',
                model: 'gemini-3.6-flash',
                reason: 'Normal thesis',
                greeks: { digital_delta: 0.0100, strike_cliff_risk: 'SAFE' }
            };
            renderGeminiDossier(d1);

            let mutatedTargets = [];
            const observer = new MutationObserver((mutations) => {
                mutations.forEach(m => {
                    const targetEl = m.target.nodeType === 3 ? m.target.parentElement : m.target;
                    const id = targetEl ? (targetEl.id || targetEl.className || targetEl.nodeName) : 'unknown';
                    mutatedTargets.push({ type: m.type, id: String(id) });
                });
            });
            observer.observe(card, {
                childList: true,
                subtree: true,
                characterData: true,
                attributes: true
            });

            // Modify ONLY digital_delta
            const d2 = JSON.parse(JSON.stringify(d1));
            d2.greeks.digital_delta = 0.0250;
            renderGeminiDossier(d2);

            // Flush pending mutation records synchronously
            const pendingRecords = observer.takeRecords();
            pendingRecords.forEach(m => {
                const targetEl = m.target.nodeType === 3 ? m.target.parentElement : m.target;
                const id = targetEl ? (targetEl.id || targetEl.className || targetEl.nodeName) : 'unknown';
                mutatedTargets.push({ type: m.type, id: String(id) });
            });

            observer.disconnect();
            return {
                mutatedTargets,
                newDeltaText: document.getElementById('qt-greek-delta')?.textContent
            };
        }
        """
        res = page.evaluate(test_script)
        page.close()

        assert res["newDeltaText"] == "+0.0250"
        child_mutations = [t for t in res["mutatedTargets"] if t["type"] == "childList"]
        assert len(child_mutations) == 1, f"Expected exactly 1 childList mutation for delta, got {len(child_mutations)}: {child_mutations}"
        assert "qt-greek-delta" in child_mutations[0]["id"], f"Mutated target should be qt-greek-delta: {child_mutations[0]}"


# ============================================================================
# 5. RAPID ASSET SWITCHING & ZERO FLICKER
# ============================================================================

class TestRapidAssetSwitching:
    """Stress tests rapid asset switching and confirms no flicker to $--- occurs."""

    def test_rapid_asset_switching_sequence_no_blanking(self, browser_context):
        page = browser_context.new_page()
        page.goto(f"file:///{HTML_PATH.replace(os.sep, '/')}")
        page.wait_for_selector("#exec-spot", state="attached")

        script = """
        async () => {
            // Setup mock caches
            window.assetSpotPrices = { 'BTC': 67200.50, 'ETH': 3450.25, 'SOL': 175.80 };
            window.assetStrikesCache = { 'BTC': 67250, 'ETH': 3450, 'SOL': 175 };
            window.lastKalshiBids = {
                'BTC': { yes: '55%', no: '45%' },
                'ETH': { yes: '62%', no: '38%' },
                'SOL': { yes: '48%', no: '52%' }
            };

            const spotEl = document.getElementById('exec-spot');
            const strikeEl = document.getElementById('exec-strike');
            const yesEl = document.getElementById('kalshi-yes');
            const noEl = document.getElementById('kalshi-no');

            const snapshots = [];

            // Mock fetch calls to avoid network stall
            window.fetchChartData = async () => {};
            window.fetchKalshiData = async () => {};
            window.fetchLiveBids = async () => {};

            // Rapidly cycle assets: BTC -> ETH -> SOL -> BTC
            const cycle = ['BTC', 'ETH', 'SOL', 'BTC'];
            for (const sym of cycle) {
                selectDashboardAsset(sym);
                snapshots.push({
                    sym,
                    spot: spotEl ? spotEl.textContent : '',
                    strike: strikeEl ? strikeEl.textContent : '',
                    yes: yesEl ? yesEl.textContent : '',
                    no: noEl ? noEl.textContent : ''
                });
            }

            return snapshots;
        }
        """
        snapshots = page.evaluate(script)
        page.close()

        for s in snapshots:
            # Confirm no flicker to empty or blank $--,---
            assert s["spot"] != "$--,---", f"Spot flickered to $--,--- during switch to {s['sym']}"
            assert s["spot"] != "", f"Spot was empty during switch to {s['sym']}"
            assert s["strike"] != "", f"Strike was empty during switch to {s['sym']}"
            assert s["yes"] != "", f"Yes bid was empty during switch to {s['sym']}"


# ============================================================================
# 6. ASSET CACHE POPULATION & CONTRACT INTEGRITY (ADVERSARIAL WHITE-BOX)
# ============================================================================

class TestAssetCachePopulationContract:
    """
    Adversarially audits cache persistence variables across selectDashboardAsset
    and fetchKalshiData to verify cache population.
    """

    def test_asset_spot_prices_cache_is_live_and_updated_on_ticks(self, browser_context):
        page = browser_context.new_page()
        page.goto(f"file:///{HTML_PATH.replace(os.sep, '/')}")
        page.wait_for_selector("#exec-spot", state="attached")

        script = """
        () => {
            window.currentAsset = 'BTC';
            updateSpotPriceDisplay(67150.0, 'BTC');
            window.currentAsset = 'ETH';
            updateSpotPriceDisplay(3480.0, 'ETH');
            window.currentAsset = 'SOL';
            updateSpotPriceDisplay(182.5, 'SOL');

            return {
                btc: window.assetSpotPrices?.['BTC'],
                eth: window.assetSpotPrices?.['ETH'],
                sol: window.assetSpotPrices?.['SOL']
            };
        }
        """
        res = page.evaluate(script)
        page.close()

        assert res["btc"] == 67150.0
        assert res["eth"] == 3480.0
        assert res["sol"] == 182.5

    def test_cache_structure_audit(self, html_content):
        """
        Audit the existence of caching mechanisms:
        - window.assetSpotPrices is initialized and updated
        - selectDashboardAsset accesses cache before resorting to blanking
        """
        assert "window.assetSpotPrices" in html_content
        assert "cachedStrike" in html_content
        assert "cachedBids" in html_content
        assert "opacity = '0.7'" in html_content


# ============================================================================
# 7. UNIVERSE ISOLATION (CSS CONTAINMENT & JAVASCRIPT GATING)
# ============================================================================

class TestUniverseIsolation:
    """Verifies that sports and investments universes strictly hide and silence crypto panel."""

    def test_sports_universe_css_display_none(self, browser_context):
        page = browser_context.new_page()
        page.goto(f"file:///{HTML_PATH.replace(os.sep, '/')}")
        page.wait_for_selector("#gemini-live-dossier-card", state="attached")

        script = """
        () => {
            document.body.className = 'universe-sports';
            const card = document.getElementById('gemini-live-dossier-card');
            const computed = window.getComputedStyle(card).display;
            return { computed };
        }
        """
        res = page.evaluate(script)
        page.close()

        assert res["computed"] == "none", "In universe-sports, gemini-live-dossier-card MUST have display: none"

    def test_investments_universe_css_display_none(self, browser_context):
        page = browser_context.new_page()
        page.goto(f"file:///{HTML_PATH.replace(os.sep, '/')}")
        page.wait_for_selector("#gemini-live-dossier-card", state="attached")

        script = """
        () => {
            document.body.className = 'universe-investments';
            const card = document.getElementById('gemini-live-dossier-card');
            const computed = window.getComputedStyle(card).display;
            return { computed };
        }
        """
        res = page.evaluate(script)
        page.close()

        assert res["computed"] == "none", "In universe-investments, gemini-live-dossier-card MUST have display: none"

    def test_sports_universe_aborts_crypto_dossier_fetch(self, browser_context):
        page = browser_context.new_page()
        page.goto(f"file:///{HTML_PATH.replace(os.sep, '/')}")
        page.wait_for_selector("#gemini-live-dossier-card", state="attached")

        script = """
        async () => {
            window.currentUniverse = 'sports';
            let fetchCount = 0;
            const origFetch = window.fetch;
            window.fetch = function(url) {
                if (String(url).includes('gemini/live-dossier')) {
                    fetchCount++;
                }
                return origFetch.apply(this, arguments);
            };

            await updateGeminiLiveDossier();
            return { fetchCount };
        }
        """
        res = page.evaluate(script)
        page.close()

        assert res["fetchCount"] == 0, (
            "updateGeminiLiveDossier should abort before issuing network fetch when currentUniverse !== 'crypto'"
        )
