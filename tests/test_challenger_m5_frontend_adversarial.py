"""
Adversarial Empirical Challenge Suite: Milestone 5 Tier 5 (Frontend & E2E Hardening)
Challenger 2

Scope:
1. Rapid asset-switching race conditions (interleaving clicks while promises are in-flight).
2. Universe boundary transitions (switching crypto -> sports -> crypto -> investments).
3. DOM performance, memory leak resilience, zero duplicate IDs, and zero layout thrashing.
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
    context.add_init_script("localStorage.setItem('saas_token', 'mock_jwt_token_for_playwright_test');")
    yield context
    context.close()
    browser.close()
    p.stop()


# ============================================================================
# 1. RAPID ASSET-SWITCHING RACE CONDITIONS
# ============================================================================

class TestRapidAssetSwitchingAdversarial:
    """Adversarially stresses rapid asset switching, in-flight promises, and race condition drops."""

    def test_in_flight_promise_race_conditions_late_arriving_dropped(self, browser_context):
        """
        Simulate delayed responses where earlier requested asset (BTC) takes 250ms,
        middle asset (ETH) takes 150ms, and final asset (SOL) takes 30ms.
        Verify that late-arriving BTC/ETH responses are completely dropped
        and never corrupt the SOL DOM state.
        """
        page = browser_context.new_page()
        page.goto(f"file:///{HTML_PATH.replace(os.sep, '/')}")
        page.wait_for_selector("#exec-spot", state="attached")

        script = """
        async () => {
            const logs = [];
            // Mock network delays
            const delays = { 'BTC': 250, 'ETH': 150, 'SOL': 30 };
            const spotValues = { 'BTC': 68500.0, 'ETH': 3550.0, 'SOL': 185.0 };
            const strikeValues = { 'BTC': 68600.0, 'ETH': 3560.0, 'SOL': 186.0 };

            // Intercept fetchKalshiData network calls
            const originalFetch = window.fetch;
            window.fetch = async (url, options) => {
                const urlStr = String(url);
                for (const asset of ['btc', 'eth', 'sol']) {
                    if (urlStr.includes('/api/engine/' + asset + '/kalshi')) {
                        const delay = delays[asset.toUpperCase()];
                        await new Promise(r => setTimeout(r, delay));
                        logs.push(`resolved_${asset.toUpperCase()}`);
                        return {
                            ok: true,
                            json: async () => ({
                                target_price: strikeValues[asset.toUpperCase()],
                                server_now_ms: Date.now(),
                                close_epoch_ms: Date.now() + 600000,
                                asset: asset.toUpperCase()
                            })
                        };
                    }
                    if (urlStr.includes('/api/engine/' + asset + '/countdown') || urlStr.includes('/api/engine/' + asset + '/ticker')) {
                        return {
                            ok: true,
                            json: async () => ({})
                        };
                    }
                    if (urlStr.includes('/api/engine/' + asset + '/chart')) {
                        const delay = delays[asset.toUpperCase()];
                        await new Promise(r => setTimeout(r, delay));
                        return {
                            ok: true,
                            json: async () => ({
                                candles: [
                                    { time: Math.floor(Date.now() / 1000) - 60, open: spotValues[asset.toUpperCase()], high: spotValues[asset.toUpperCase()] + 10, low: spotValues[asset.toUpperCase()] - 10, close: spotValues[asset.toUpperCase()] }
                                ]
                            })
                        };
                    }
                }
                return originalFetch(url, options);
            };

            // Switch to BTC
            selectDashboardAsset('BTC');
            // Immediately switch to ETH (10ms later)
            await new Promise(r => setTimeout(r, 10));
            selectDashboardAsset('ETH');
            // Immediately switch to SOL (10ms later)
            await new Promise(r => setTimeout(r, 10));
            selectDashboardAsset('SOL');

            // Wait for all delayed promises to settle (350ms)
            await new Promise(r => setTimeout(r, 350));

            const spotEl = document.getElementById('exec-spot');
            const strikeEl = document.getElementById('exec-strike');

            return {
                currentAsset: window.currentAsset,
                currentKalshiTarget: window.currentKalshiTarget,
                spotText: spotEl ? spotEl.textContent : '',
                strikeText: strikeEl ? strikeEl.textContent : '',
                logs
            };
        }
        """
        res = page.evaluate(script)
        page.close()

        assert res["currentAsset"] == "SOL", f"Expected active asset to be SOL, got {res['currentAsset']}"
        # SOL strike should be 186.0, NOT BTC 68600.0 or ETH 3560.0
        assert res["currentKalshiTarget"] == 186.0, (
            f"RACE CONDITION DETECTED: currentKalshiTarget was overwritten with {res['currentKalshiTarget']}, expected 186.0"
        )
        assert "$186.00" in res["strikeText"], f"Expected strike text to show $186.00, got {res['strikeText']}"

    def test_interleaved_burst_clicks_stability(self, browser_context):
        """
        Rapidly fires 30 asset switch clicks in a tight burst.
        Asserts zero uncaught JavaScript page exceptions and clean state convergence.
        """
        page = browser_context.new_page()
        page_errors = []
        page.on("pageerror", lambda err: page_errors.append(str(err)))

        # Route API requests so network calls resolve cleanly
        page.route("**/api/**", lambda route: route.fulfill(
            status=200,
            content_type="application/json",
            body="{}"
        ))

        page.goto(f"file:///{HTML_PATH.replace(os.sep, '/')}")
        page.wait_for_selector("#exec-spot", state="attached")

        script = """
        async () => {
            // Mock individual loaders to prevent unhandled background rejections
            window.fetchKalshiData = async () => {};
            window.fetchChartData = async () => {};
            window.fetchLiveBids = async () => {};

            const assets = ['BTC', 'ETH', 'SOL', 'DOGE', 'GOLD', 'NDQ'];
            for (let i = 0; i < 30; i++) {
                const asset = assets[i % assets.length];
                selectDashboardAsset(asset);
            }
            // Final switch to BTC
            selectDashboardAsset('BTC');
            return {
                finalAsset: window.currentAsset,
                btcBtnHasActiveClass: document.getElementById('btn-asset-btc')?.className.includes('bg-orange-500/25')
            };
        }
        """
        res = page.evaluate(script)
        page.close()

        assert len(page_errors) == 0, f"Encountered uncaught JavaScript page errors during burst clicks: {page_errors}"
        assert res["finalAsset"] == "BTC"
        assert res["btcBtnHasActiveClass"] is True



    def test_strike_line_ratio_guard_rejects_out_of_scale_strike(self, browser_context):
        """
        Adversarially attempts to inject a BTC strike ($68,000) while ETH ($3,500) is the active asset.
        Verifies that window.updateChartStrikeLine rejects the mismatched strike line.
        """
        page = browser_context.new_page()
        page.goto(f"file:///{HTML_PATH.replace(os.sep, '/')}")
        page.wait_for_selector("#exec-spot", state="attached")

        script = """
        () => {
            window.currentAsset = 'ETH';
            window.lastCandle = { open: 3500, high: 3520, low: 3490, close: 3505 };
            
            // Attempt to update strike line with BTC price ($68,000)
            let warnLogged = false;
            const origWarn = console.warn;
            console.warn = (...args) => {
                if (args.some(a => String(a).includes('out of range for ETH'))) warnLogged = true;
                origWarn.apply(console, args);
            };

            window.updateChartStrikeLine(68000, 'ETH');
            console.warn = origWarn;

            return {
                warnLogged,
                strikeLine: window.currentStrikeLine
            };
        }
        """
        res = page.evaluate(script)
        page.close()

        assert res["warnLogged"] is True, "Expected strike price ratio guard warning for out-of-scale strike"
        assert res["strikeLine"] is None, "Strike line should be null after out-of-range rejection"


# ============================================================================
# 2. UNIVERSE BOUNDARY TRANSITIONS
# ============================================================================

class TestUniverseBoundaryTransitionsAdversarial:
    """Stresses transitions between CRYPTO, SPORTS, and INVESTMENTS universes."""

    def test_rapid_universe_switching_lifecycle(self, browser_context):
        """
        Cycles: CRYPTO -> SPORTS -> INVESTMENTS -> SPORTS -> CRYPTO.
        Asserts CSS classes, display styles, and isolation invariants at each step.
        """
        page = browser_context.new_page()
        page.goto(f"file:///{HTML_PATH.replace(os.sep, '/')}")
        page.wait_for_selector("#gemini-live-dossier-card", state="attached")

        script = """
        () => {
            const card = document.getElementById('gemini-live-dossier-card');
            const lw = document.getElementById('lw-chart-container');
            const label = document.getElementById('market-universe-label');
            const results = [];

            const steps = ['CRYPTO', 'SPORTS', 'INVESTMENTS', 'SPORTS', 'CRYPTO'];
            for (const u of steps) {
                window.selectUniverse(u);
                results.push({
                    universe: u,
                    currentUniverse: window.currentUniverse,
                    hasBodySportsClass: document.body.classList.contains('universe-sports'),
                    hasBodyInvClass: document.body.classList.contains('universe-investments'),
                    cardComputedDisplay: window.getComputedStyle(card).display,
                    lwDisplay: lw.style.display,
                    labelText: label ? label.innerText : ''
                });
            }
            return results;
        }
        """
        results = page.evaluate(script)
        page.close()

        # Step 0: CRYPTO
        assert results[0]["currentUniverse"] == "CRYPTO"
        assert results[0]["cardComputedDisplay"] != "none"
        assert results[0]["lwDisplay"] == "block"

        # Step 1: SPORTS
        assert results[1]["currentUniverse"] == "SPORTS"
        assert results[1]["hasBodySportsClass"] is True
        assert results[1]["cardComputedDisplay"] == "none"
        assert results[1]["lwDisplay"] == "none"
        assert results[1]["labelText"] == "SPORTS"

        # Step 2: INVESTMENTS
        assert results[2]["currentUniverse"] == "INVESTMENTS"
        assert results[2]["hasBodyInvClass"] is True
        assert results[2]["cardComputedDisplay"] == "none"
        assert results[2]["lwDisplay"] == "none"
        assert results[2]["labelText"] == "INVESTMENTS"

        # Step 3: SPORTS
        assert results[3]["currentUniverse"] == "SPORTS"
        assert results[3]["cardComputedDisplay"] == "none"

        # Step 4: Back to CRYPTO
        assert results[4]["currentUniverse"] == "CRYPTO"
        assert results[4]["hasBodySportsClass"] is False
        assert results[4]["hasBodyInvClass"] is False
        assert results[4]["cardComputedDisplay"] != "none"
        assert results[4]["lwDisplay"] == "block"
        assert results[4]["labelText"] == "CRYPTO"

    def test_crypto_network_polling_aborted_in_non_crypto_universes(self, browser_context):
        """
        Verifies that updateGeminiLiveDossier() performs ZERO network fetch calls
        when currentUniverse is 'SPORTS' or 'INVESTMENTS'.
        """
        page = browser_context.new_page()
        page.goto(f"file:///{HTML_PATH.replace(os.sep, '/')}")
        page.wait_for_selector("#gemini-live-dossier-card", state="attached")

        script = """
        async () => {
            let fetchCount = 0;
            const origFetch = window.fetch;
            window.fetch = (url, opts) => {
                if (String(url).includes('gemini/live-dossier')) fetchCount++;
                return origFetch(url, opts);
            };

            // Test in SPORTS
            window.selectUniverse('SPORTS');
            await updateGeminiLiveDossier();
            const sportsFetchCount = fetchCount;

            // Test in INVESTMENTS
            window.selectUniverse('INVESTMENTS');
            await updateGeminiLiveDossier();
            const invFetchCount = fetchCount;

            // Test in CRYPTO (should attempt fetch)
            window.selectUniverse('CRYPTO');
            await updateGeminiLiveDossier();
            const cryptoFetchCount = fetchCount;

            window.fetch = origFetch;

            return { sportsFetchCount, invFetchCount, cryptoFetchCount };
        }
        """
        res = page.evaluate(script)
        page.close()

        assert res["sportsFetchCount"] == 0, "updateGeminiLiveDossier must not fetch in SPORTS universe"
        assert res["invFetchCount"] == 0, "updateGeminiLiveDossier must not fetch in INVESTMENTS universe"
        assert res["cryptoFetchCount"] > 0, "updateGeminiLiveDossier must fetch in CRYPTO universe"

    def test_chart_canvas_resilience_after_universe_restoration(self, browser_context):
        """
        Verifies that switching to SPORTS (display: none) and back to CRYPTO
        restores the Lightweight Chart without canvas collapse or zero dimensions.
        """
        page = browser_context.new_page()
        page.goto(f"file:///{HTML_PATH.replace(os.sep, '/')}")
        page.wait_for_selector("#lw-chart-container", state="attached")

        script = """
        async () => {
            // Mock chart initialization if not yet completed
            if (!window.lwChart) {
                await initChart();
            }

            // Switch to SPORTS
            window.selectUniverse('SPORTS');
            await new Promise(r => setTimeout(r, 50));

            // Switch back to CRYPTO
            window.selectUniverse('CRYPTO');
            // Wait for requestAnimationFrame
            await new Promise(r => requestAnimationFrame(r));
            await new Promise(r => setTimeout(r, 50));

            const lw = document.getElementById('lw-chart-container');
            const canvas = lw ? lw.querySelector('canvas') : null;

            return {
                lwClientWidth: lw ? lw.clientWidth : 0,
                lwClientHeight: lw ? lw.clientHeight : 0,
                hasCanvas: Boolean(canvas),
                canvasWidth: canvas ? canvas.width : 0,
                canvasHeight: canvas ? canvas.height : 0
            };
        }
        """
        res = page.evaluate(script)
        page.close()

        assert res["lwClientWidth"] > 0, "Chart container clientWidth must be > 0 after restoration"
        assert res["lwClientHeight"] > 0, "Chart container clientHeight must be > 0 after restoration"


# ============================================================================
# 3. DOM PERFORMANCE, MEMORY LEAKS & DUPLICATE IDS
# ============================================================================

class TestDOMPerformanceAndIntegrityAdversarial:
    """Stresses DOM memory consumption, duplicate IDs, and layout thrashing."""

    def test_zero_duplicate_html_ids_static(self, html_content):
        """Comprehensive static regex scan for duplicate HTML IDs across saas_dashboard.html."""
        all_ids = re.findall(r'\bid=["\']([^"\']+)["\']', html_content)
        seen = set()
        duplicates = set()
        for eid in all_ids:
            if eid in seen:
                duplicates.add(eid)
            seen.add(eid)

        assert len(duplicates) == 0, f"FAIL: Duplicate HTML IDs detected: {sorted(duplicates)}"

    def test_zero_duplicate_dom_ids_dynamic_runtime(self, browser_context):
        """Inspects live DOM in Chromium after universe and asset transitions for duplicate IDs."""
        page = browser_context.new_page()
        page.goto(f"file:///{HTML_PATH.replace(os.sep, '/')}")
        page.wait_for_selector("#gemini-live-dossier-card", state="attached")

        script = """
        () => {
            // Trigger dynamic interactions
            window.selectUniverse('SPORTS');
            window.selectUniverse('INVESTMENTS');
            window.selectUniverse('CRYPTO');
            selectDashboardAsset('ETH');
            selectDashboardAsset('BTC');

            const allElements = Array.from(document.querySelectorAll('[id]'));
            const idCounts = {};
            const duplicates = [];

            for (const el of allElements) {
                const id = el.id;
                if (!id) continue;
                idCounts[id] = (idCounts[id] || 0) + 1;
                if (idCounts[id] === 2) {
                    duplicates.push(id);
                }
            }

            return {
                totalDeclaredIds: allElements.length,
                uniqueIds: Object.keys(idCounts).length,
                duplicates
            };
        }
        """
        res = page.evaluate(script)
        page.close()

        assert len(res["duplicates"]) == 0, f"Duplicate DOM IDs found at runtime: {res['duplicates']}"
        assert res["totalDeclaredIds"] > 50

    def test_dom_node_count_leak_stability(self, browser_context):
        """
        Renders 50 varied payloads into Gemini Live Dossier, executes queue processing,
        and verifies that total DOM node count does not grow unboundedly.
        """
        page = browser_context.new_page()
        page.goto(f"file:///{HTML_PATH.replace(os.sep, '/')}")
        page.wait_for_selector("#gemini-live-dossier-card", state="attached")

        script = """
        () => {
            // Measure initial DOM node count
            const initialCount = document.querySelectorAll('*').length;

            // Generate 50 varied payloads
            for (let i = 0; i < 50; i++) {
                const payload = {
                    has_decision: true,
                    direction: (i % 2 === 0) ? 'YES' : 'NO',
                    confidence: 50.0 + (i % 45),
                    playbook: (i % 3 === 0) ? 'TREND_EXPANSION' : 'MOMENTUM_FADE',
                    model: 'gemini-3.6-flash',
                    reason: `Test cycle ${i}`,
                    greeks: {
                        digital_delta: (i % 2 === 0 ? 0.015 : -0.015),
                        digital_gamma: 0.005,
                        theta_decay_per_sec_pct: -0.0002,
                        strike_cliff_risk: (i % 5 === 0 ? 'HIGH_GAMMA_CLIFF' : 'SAFE')
                    },
                    microstructure: {
                        depth_imbalance_top5: (i % 2 === 0 ? 0.35 : -0.25),
                        wall_detected: (i % 4 === 0),
                        wall_side: (i % 4 === 0 ? 'BID_WALL' : 'NONE'),
                        wall_ratio: 3.8
                    },
                    whale_flow: {
                        whale_blocks_50plus_yes: i % 4,
                        whale_blocks_50plus_no: i % 3,
                        net_aggressor_cvd: (i % 2 === 0 ? 12.5 : -8.5)
                    },
                    council: {
                        mode: (i % 6 === 0 ? 'SPOT_ABOVE_STRIKE_PASS' : 'UNANIMOUS_CONFLUENCE'),
                        status: (i % 6 === 0 ? 'VETO' : 'AGREEMENT'),
                        is_unanimous: (i % 6 !== 0)
                    }
                };
                renderGeminiDossier(payload);
            }

            const finalCount = document.querySelectorAll('*').length;
            return {
                initialCount,
                finalCount,
                delta: finalCount - initialCount
            };
        }
        """
        res = page.evaluate(script)
        page.close()

        # Delta should be minimal/zero since fixed slots and dirty checking are employed
        assert res["delta"] <= 5, (
            f"DOM MEMORY LEAK DETECTED: Node count grew by {res['delta']} nodes "
            f"across 50 dossier renders (initial: {res['initialCount']}, final: {res['finalCount']})"
        )

    def test_zero_layout_thrashing_during_high_frequency_price_ticks(self, browser_context):
        """
        Instruments HTMLElement layout getters and confirms updateSpotPriceDisplay
        causes ZERO forced synchronous layout reflows.
        """
        page = browser_context.new_page()
        page.goto(f"file:///{HTML_PATH.replace(os.sep, '/')}")
        page.wait_for_selector("#exec-spot", state="attached")

        script = """
        () => {
            let reflowCount = 0;
            const reflowMethods = ['offsetWidth', 'offsetHeight', 'offsetTop', 'offsetLeft'];
            
            reflowMethods.forEach(prop => {
                const descriptor = Object.getOwnPropertyDescriptor(HTMLElement.prototype, prop);
                if (descriptor && descriptor.get) {
                    const originalGet = descriptor.get;
                    Object.defineProperty(HTMLElement.prototype, prop, {
                        get: function() {
                            reflowCount++;
                            return originalGet.apply(this);
                        },
                        configurable: true
                    });
                }
            });

            // Stream 50 high-frequency price ticks
            for (let p = 68000; p < 68050; p++) {
                updateSpotPriceDisplay(p, 'BTC');
            }

            return { reflowCount };
        }
        """
        res = page.evaluate(script)
        page.close()

        assert res["reflowCount"] == 0, (
            f"LAYOUT THRASHING DETECTED: {res['reflowCount']} forced reflow layout reads triggered "
            f"during 50 high-frequency spot price updates!"
        )

    def test_mobile_polish_css_syntax_and_containment(self, css_content):
        """Validates that mobile-polish.css has balanced braces and containment rules."""
        open_b = css_content.count("{")
        close_b = css_content.count("}")
        assert open_b == close_b, f"CSS brace mismatch: {open_b} opening vs {close_b} closing"
        assert "contain: content" in css_content
        assert "transform: translateZ(0)" in css_content
        assert "body.universe-sports #gemini-live-dossier-card" in css_content
        assert "display: none !important" in css_content
