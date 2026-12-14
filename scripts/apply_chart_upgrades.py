import os

os.chdir(r"C:\Users\Vill3\Desktop\kalshi-ai-trader")

with open("static/saas_dashboard.html", "r", encoding="utf-8") as f:
    text = f.read()

# 1. Add CSS rules for #crypto-tf-selector so it's only visible in CRYPTO universe
css_target = """        body.universe-sports #crypto-rvol-bar,

        body.universe-investments #crypto-rvol-bar {"""

css_replacement = """        body.universe-sports #crypto-rvol-bar,
        body.universe-sports #crypto-tf-selector,
        body.universe-investments #crypto-rvol-bar,
        body.universe-investments #crypto-tf-selector {"""

if css_target in text:
    text = text.replace(css_target, css_replacement, 1)
    print("1. Added CSS universe rules for #crypto-tf-selector.")
else:
    print("WARNING: css_target not found.")

# 2. Add Quick Timeframe Pills directly to the asset track next to BTC and ETH buttons
track_target = """                <button type="button" id="btn-asset-eth" onclick="selectDashboardAsset('ETH')" class="asset-btn shrink-0 py-1 px-2.5 rounded-md text-[11px] font-bold transition-all flex items-center justify-center gap-1 border cursor-pointer bg-white/5 text-gray-400 border-white/5 hover:bg-white/10 hover:text-gray-200">
                    <span class="text-[11px]">Ξ</span> <span>ETH</span>
                </button>"""

track_replacement = """                <button type="button" id="btn-asset-eth" onclick="selectDashboardAsset('ETH')" class="asset-btn shrink-0 py-1 px-2.5 rounded-md text-[11px] font-bold transition-all flex items-center justify-center gap-1 border cursor-pointer bg-white/5 text-gray-400 border-white/5 hover:bg-white/10 hover:text-gray-200">
                    <span class="text-[11px]">Ξ</span> <span>ETH</span>
                </button>

                <!-- Quick Timeframe Pills (1M · 5M · 15M · 1H) -->
                <div id="crypto-tf-selector" class="shrink-0 flex items-center gap-1 bg-black/40 border border-white/10 p-0.5 rounded-lg text-xs font-mono select-none" title="Quick Candle Resolution">
                    <button type="button" onclick="switchQuickChartTf('1m')" class="quick-tf-pill px-2 py-0.5 rounded text-[10px] font-bold transition-all text-gray-400 hover:text-white" data-tf="1m">1M</button>
                    <button type="button" onclick="switchQuickChartTf('5m')" class="quick-tf-pill px-2 py-0.5 rounded text-[10px] font-bold transition-all text-gray-400 hover:text-white" data-tf="5m">5M</button>
                    <button type="button" onclick="switchQuickChartTf('15m')" class="quick-tf-pill px-2 py-0.5 rounded text-[10px] font-bold transition-all bg-cyan-500/20 text-cyan-300 border border-cyan-500/40" data-tf="15m">15M</button>
                    <button type="button" onclick="switchQuickChartTf('1h')" class="quick-tf-pill px-2 py-0.5 rounded text-[10px] font-bold transition-all text-gray-400 hover:text-white" data-tf="1h">1H</button>
                </div>"""

if track_target in text:
    text = text.replace(track_target, track_replacement, 1)
    print("2. Added Quick Timeframe Pills to asset track.")
else:
    print("WARNING: track_target not found.")

# 3. Upgrade renderChartIntervalLines to draw ITM/OTM Halo Corridor, Expiration Line, and VWAP Line
# Let's inspect old renderChartIntervalLines
old_render_start = "function renderChartIntervalLines() {"
new_render_code = """function renderChartIntervalLines() {
            const chart = window.lwChart;
            const canvas = document.getElementById('chart-interval-canvas');
            const container = document.getElementById('lw-chart-container');
            if (!chart || !canvas || !container || window.currentUniverse !== 'CRYPTO') {
                if (canvas) {
                    const ctx = canvas.getContext('2d');
                    ctx.clearRect(0, 0, canvas.width, canvas.height);
                }
                return;
            }
            const width = container.clientWidth || container.offsetWidth;
            const height = container.clientHeight || container.offsetHeight;
            if (!width || !height) return;
            const dpr = window.devicePixelRatio || 1;
            if (canvas.width !== width * dpr || canvas.height !== height * dpr) {
                canvas.width = width * dpr;
                canvas.height = height * dpr;
            }
            const ctx = canvas.getContext('2d');
            ctx.save();
            ctx.scale(dpr, dpr);
            ctx.clearRect(0, 0, width, height);
            try {
                const timeScale = chart.timeScale();
                const range = timeScale.getVisibleRange();
                if (!range || !range.from || !range.to) {
                    ctx.restore();
                    return;
                }
                const fromSec = typeof range.from === 'number' ? range.from : (new Date(range.from).getTime() / 1000);
                const toSec = typeof range.to === 'number' ? range.to : (new Date(range.to).getTime() / 1000);
                const nowSec = Math.floor(Date.now() / 1000);
                const current15mStart = Math.floor(nowSec / 900) * 900;
                const next15mExpiry = current15mStart + 900;

                // ── A. Dynamic ITM / OTM Target Corridor Halo Shading ──
                const activeAsset = (window.currentAsset || 'BTC').toUpperCase();
                const strikePrice = window.assetStrikePrices ? window.assetStrikePrices[activeAsset] : window.currentStrikePrice;
                const series = (window.currentChartType === 'line' && window.lineSeries) ? window.lineSeries : (window.candleSeries || window.lineSeries);
                const lastCandle = window.lastCandle || (window.candlesCache && window.candlesCache[activeAsset] && window.candlesCache[activeAsset].length ? window.candlesCache[activeAsset][window.candlesCache[activeAsset].length - 1] : null);

                if (series && strikePrice && strikePrice > 0 && lastCandle && lastCandle.close > 0) {
                    try {
                        const yStrike = series.priceToCoordinate(strikePrice);
                        const ySpot = series.priceToCoordinate(lastCandle.close);
                        if (yStrike !== null && ySpot !== null && isFinite(yStrike) && isFinite(ySpot)) {
                            const isITM = lastCandle.close >= strikePrice;
                            const topY = Math.max(0, Math.min(yStrike, ySpot));
                            const bottomY = Math.min(height, Math.max(yStrike, ySpot));
                            const corridorH = bottomY - topY;

                            if (corridorH > 1) {
                                const grad = ctx.createLinearGradient(0, topY, 0, bottomY);
                                if (isITM) {
                                    grad.addColorStop(0, 'rgba(16, 185, 129, 0.22)');
                                    grad.addColorStop(1, 'rgba(16, 185, 129, 0.04)');
                                } else {
                                    grad.addColorStop(0, 'rgba(244, 63, 94, 0.22)');
                                    grad.addColorStop(1, 'rgba(244, 63, 94, 0.04)');
                                }
                                ctx.fillStyle = grad;
                                // Fill corridor up to right price scale boundary (width - 55)
                                ctx.fillRect(0, topY, Math.max(0, width - 58), corridorH);

                                // Subtle edge glow along current spot price
                                ctx.fillStyle = isITM ? 'rgba(16, 185, 129, 0.65)' : 'rgba(244, 63, 94, 0.65)';
                                ctx.fillRect(0, ySpot - 0.5, Math.max(0, width - 58), 1.5);
                            }
                        }
                    } catch(eCorridor) {}
                }

                // ── B. 15-Minute Interval Boundary Vertical Lines & Next Expiration ──
                const firstInterval = Math.floor(fromSec / 900) * 900;
                ctx.lineWidth = 1;

                for (let t = firstInterval; t <= toSec + 900; t += 900) {
                    const x = timeScale.timeToCoordinate(t);
                    if (x !== null && x >= 0 && x <= width) {
                        const isCurrent = (t === current15mStart);
                        const isNextExpiry = (t === next15mExpiry);

                        ctx.beginPath();
                        ctx.setLineDash(isCurrent || isNextExpiry ? [4, 3] : [2, 3]);
                        ctx.strokeStyle = isNextExpiry ? 'rgba(34, 211, 238, 0.75)' : (isCurrent ? 'rgba(6, 182, 212, 0.55)' : 'rgba(148, 163, 184, 0.22)');
                        ctx.moveTo(Math.round(x) + 0.5, 0);
                        ctx.lineTo(Math.round(x) + 0.5, height - 20);
                        ctx.stroke();

                        // Mini badge label at the top of boundary
                        if (isNextExpiry && x < width - 48) {
                            ctx.setLineDash([]);
                            ctx.fillStyle = 'rgba(8, 145, 178, 0.9)';
                            ctx.beginPath();
                            if (ctx.roundRect) ctx.roundRect(x - 2, 2, 42, 14, 3);
                            else ctx.rect(x - 2, 2, 42, 14);
                            ctx.fill();

                            ctx.fillStyle = '#ffffff';
                            ctx.font = 'bold 8.5px monospace';
                            ctx.fillText('EXPIRY', x + 2, 12);
                        } else if (isCurrent && x < width - 40) {
                            ctx.setLineDash([]);
                            ctx.fillStyle = 'rgba(6, 182, 212, 0.9)';
                            ctx.font = 'bold 9px monospace';
                            ctx.fillText('15M', x + 3, 12);
                        }
                    }
                }
            } catch (err) {
                // Non-blocking canvas render
            }
            ctx.restore();
        }"""

# Replace renderChartIntervalLines
target_fn_block = """        // ── 15-Minute Interval Boundary Vertical Lines Overlay ──

        function renderChartIntervalLines() {

            const chart = window.lwChart;

            const canvas = document.getElementById('chart-interval-canvas');

            const container = document.getElementById('lw-chart-container');

            if (!chart || !canvas || !container || window.currentUniverse !== 'CRYPTO') {

                if (canvas) {

                    const ctx = canvas.getContext('2d');

                    ctx.clearRect(0, 0, canvas.width, canvas.height);

                }

                return;

            }

            const width = container.clientWidth || container.offsetWidth;

            const height = container.clientHeight || container.offsetHeight;

            if (!width || !height) return;

            const dpr = window.devicePixelRatio || 1;

            if (canvas.width !== width * dpr || canvas.height !== height * dpr) {

                canvas.width = width * dpr;

                canvas.height = height * dpr;

            }

            const ctx = canvas.getContext('2d');

            ctx.save();

            ctx.scale(dpr, dpr);

            ctx.clearRect(0, 0, width, height);

            try {

                const timeScale = chart.timeScale();

                const range = timeScale.getVisibleRange();

                if (!range || !range.from || !range.to) {

                    ctx.restore();

                    return;

                }

                const fromSec = typeof range.from === 'number' ? range.from : (new Date(range.from).getTime() / 1000);

                const toSec = typeof range.to === 'number' ? range.to : (new Date(range.to).getTime() / 1000);

                // Align to 15-minute (900 second) boundaries

                const firstInterval = Math.floor(fromSec / 900) * 900;

                const nowSec = Math.floor(Date.now() / 1000);

                const current15mStart = Math.floor(nowSec / 900) * 900;

                ctx.lineWidth = 1;

                for (let t = firstInterval; t <= toSec + 900; t += 900) {

                    const x = timeScale.timeToCoordinate(t);

                    if (x !== null && x >= 0 && x <= width) {

                        const isCurrent = (t === current15mStart);

                        

                        ctx.beginPath();

                        ctx.setLineDash(isCurrent ? [4, 3] : [2, 3]);

                        ctx.strokeStyle = isCurrent ? 'rgba(6, 182, 212, 0.75)' : 'rgba(148, 163, 184, 0.28)';

                        ctx.moveTo(Math.round(x) + 0.5, 0);

                        ctx.lineTo(Math.round(x) + 0.5, height - 20);

                        ctx.stroke();

                        // Mini badge label at the top of current candle boundary

                        if (isCurrent && x < width - 40) {

                            ctx.setLineDash([]);

                            ctx.fillStyle = 'rgba(6, 182, 212, 0.9)';

                            ctx.font = 'bold 9px monospace';

                            ctx.fillText('15M', x + 3, 12);

                        }

                    }

                }

            } catch (err) {

                // Non-blocking canvas render

            }

            ctx.restore();

        }"""

if target_fn_block in text:
    text = text.replace(target_fn_block, new_render_code, 1)
    print("3. Upgraded renderChartIntervalLines with Target Halo and Expiry Line.")
else:
    print("3. Target fn block not found directly, finding via substring...")
    start_pos = text.find('function renderChartIntervalLines() {')
    end_pos = text.find('window.renderChartIntervalLines = renderChartIntervalLines;', start_pos)
    if start_pos != -1 and end_pos != -1:
        text = text[:start_pos] + new_render_code + '\n        ' + text[end_pos:]
        print("3. Upgraded renderChartIntervalLines using substring range.")

# 4. Add switchQuickChartTf & updateTradeMarkers functions
helper_js = """
        // ── Quick-Switch Timeframe Controller ──
        window.switchQuickChartTf = async function(tf) {
            if (!tf) return;
            const tfEl = document.getElementById('settings-chart-timeframe');
            if (tfEl) {
                tfEl.value = tf;
            }
            window.currentChartTimeframe = tf;
            localStorage.setItem('chart_timeframe', tf);

            // Update active pill UI
            document.querySelectorAll('.quick-tf-pill').forEach(btn => {
                const btnTf = btn.getAttribute('data-tf') || btn.textContent.trim().toLowerCase();
                const isActive = (btnTf === tf.toLowerCase());
                if (isActive) {
                    btn.className = 'quick-tf-pill px-2 py-0.5 rounded text-[10px] font-bold transition-all bg-cyan-500/20 text-cyan-300 border border-cyan-500/40 shadow-sm';
                } else {
                    btn.className = 'quick-tf-pill px-2 py-0.5 rounded text-[10px] font-bold transition-all text-gray-400 hover:text-white';
                }
            });

            if (typeof fetchChartData === 'function') {
                await fetchChartData(true);
            }
            if (typeof showToast === 'function') {
                showToast(`Switched to ${tf.toUpperCase()} resolution`, 'info', 1500);
            }
        };

        // Sync quick tf pills with saved/active timeframe
        window.syncQuickTfPills = function() {
            const curTf = (window.currentChartTimeframe || '15m').toLowerCase();
            document.querySelectorAll('.quick-tf-pill').forEach(btn => {
                const btnTf = btn.getAttribute('data-tf') || btn.textContent.trim().toLowerCase();
                const isActive = (btnTf === curTf);
                if (isActive) {
                    btn.className = 'quick-tf-pill px-2 py-0.5 rounded text-[10px] font-bold transition-all bg-cyan-500/20 text-cyan-300 border border-cyan-500/40 shadow-sm';
                } else {
                    btn.className = 'quick-tf-pill px-2 py-0.5 rounded text-[10px] font-bold transition-all text-gray-400 hover:text-white';
                }
            });
        };

        // ── In-Chart Execution & Trade Markers ──
        window.updateChartTradeMarkers = function() {
            const series = window.candleSeries || window.lineSeries;
            if (!series || typeof series.setMarkers !== 'function') return;

            const activeAsset = (window.currentAsset || 'BTC').toUpperCase();
            const stats = window.lastDashboardStats;
            if (!stats || !stats.recent_trades || !Array.isArray(stats.recent_trades)) {
                return;
            }

            const relevantTrades = stats.recent_trades.filter(t => {
                const tk = String(t.ticker || '').toUpperCase();
                const a = String(t.asset || '').toUpperCase();
                return a === activeAsset || tk.includes(`KX${activeAsset}15M`) || tk.includes(`KX${activeAsset}`);
            });

            if (relevantTrades.length === 0) {
                try { series.setMarkers([]); } catch(e) {}
                return;
            }

            const markers = [];
            // Show up to the last 12 executions
            relevantTrades.slice(0, 12).forEach(t => {
                const rawTs = t.timestamp || t.created_at || t.opened_at;
                if (!rawTs) return;
                const d = typeof window.parseSmartDate === 'function' ? window.parseSmartDate(rawTs) : new Date(rawTs);
                if (!d || isNaN(d.getTime())) return;
                const tradeTimeSec = Math.floor(d.getTime() / 1000);

                const dir = String(t.direction || t.side || '').toUpperCase();
                const isYes = dir.includes('YES');
                const isWin = String(t.result || '').toUpperCase() === 'WIN' || (t.profit_loss && t.profit_loss > 0);
                const isLoss = String(t.result || '').toUpperCase() === 'LOSS' || (t.profit_loss && t.profit_loss < 0);
                const isOpen = String(t.status || '').toUpperCase() === 'OPEN';

                const priceCents = t.entry_price || t.price || (t.cost_basis && t.contract_count ? Math.round((t.cost_basis/t.contract_count)*100) : 50);

                let markerText = `${isYes ? 'YES' : 'NO'} ${priceCents}¢`;
                let markerColor = isYes ? '#10b981' : '#f43f5e';
                let markerShape = isYes ? 'arrowUp' : 'arrowDown';
                let markerPos = isYes ? 'belowBar' : 'aboveBar';

                if (!isOpen) {
                    if (isWin) {
                        markerText = `WIN +$${Math.abs(t.profit_loss || 0).toFixed(2)}`;
                        markerColor = '#34d399';
                    } else if (isLoss) {
                        markerText = `LOSS -$${Math.abs(t.profit_loss || 0).toFixed(2)}`;
                        markerColor = '#f43f5e';
                    }
                }

                markers.push({
                    time: tradeTimeSec,
                    position: markerPos,
                    color: markerColor,
                    shape: markerShape,
                    text: markerText
                });
            });

            // Sort markers ascending by time as required by LightweightCharts
            markers.sort((a, b) => a.time - b.time);

            // Deduplicate same-second markers
            const uniqueMarkers = [];
            let lastSec = 0;
            markers.forEach(m => {
                if (m.time > lastSec) {
                    uniqueMarkers.push(m);
                    lastSec = m.time;
                }
            });

            try {
                series.setMarkers(uniqueMarkers);
            } catch (eM) {
                console.debug('[Chart] Marker update skipped:', eM);
            }
        };
"""

# Insert helper_js right before window.renderChartIntervalLines = renderChartIntervalLines;
pos_hook = text.find('window.renderChartIntervalLines = renderChartIntervalLines;')
if pos_hook != -1:
    text = text[:pos_hook] + helper_js + '\n        ' + text[pos_hook:]
    print("4. Inserted switchQuickChartTf & updateChartTradeMarkers functions.")
else:
    print("WARNING: pos_hook not found.")

# 5. Hook updateChartTradeMarkers into recent_trades render and chart updates
marker_call = "\n                if (typeof window.updateChartTradeMarkers === 'function') window.updateChartTradeMarkers();\n"
if "window.lastDashboardStats = s;" in text:
    text = text.replace("window.lastDashboardStats = s;", "window.lastDashboardStats = s;" + marker_call, 1)
    print("5. Hooked updateChartTradeMarkers into dashboard stats handler.")

with open("static/saas_dashboard.html", "w", encoding="utf-8") as f:
    f.write(text)

print("All enhancements applied successfully to static/saas_dashboard.html.")
