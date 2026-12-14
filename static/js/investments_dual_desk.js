// static/js/investments_dual_desk.js
// ==================== DUAL SUB-DESK LOGIC (DIVIDEND vs DAYTRADE) ====================
window.invActiveSubDesk = "DIVIDEND";
try { localStorage.setItem("investments_active_subdesk", "DIVIDEND"); } catch (e) {}
window.invDaytradeTicketVehicle = "STOCK";
window.cachedDaytradeScannerItems = window.cachedDaytradeScannerItems || [];

function _dtGetToken() {
    try { return localStorage.getItem("saas_token") || (typeof token !== "undefined" ? token : "") || ""; } catch (e) { return ""; }
}

function _dtFormatSignedCurrency(val) {
    var num = Number(val || 0);
    if (!Number.isFinite(num)) num = 0;
    var sign = num > 0 ? "+" : (num < 0 ? "-" : "");
    return sign + "$" + Math.abs(num).toFixed(2);
}

function _dtNotify(msg, type) {
    if (typeof showToast === "function") {
        showToast(msg, type || "info");
    } else {
        console.log("[DayTrade " + (type || "info") + "]", msg);
    }
}

// ==================== SUB-DESK SWITCHER ====================
function switchInvestmentsSubDesk(desk) {
    window.invActiveSubDesk = "DIVIDEND";
    try { localStorage.setItem("investments_active_subdesk", "DIVIDEND"); } catch (e) {}

    var divDesk = document.getElementById("inv-dividend-desk-view");
    var dtDesk = document.getElementById("inv-daytrade-desk-view");
    var dtTabBtn = document.getElementById("inv-subdesk-tab-daytrade");
    var divTabBtn = document.getElementById("inv-subdesk-tab-dividend");

    var isDaytrade = false;
    try {
        document.body.classList.remove("subdesk-daytrade");
    } catch (_) {}

    if (isDaytrade) {
        if (divDesk) divDesk.classList.add("hidden");
        if (dtDesk) dtDesk.classList.remove("hidden");

        if (dtTabBtn) {
            dtTabBtn.className = "flex-1 w-1/2 min-w-0 h-full flex items-center justify-center gap-1.5 px-2 text-[11px] sm:text-xs font-bold tracking-wide transition-all cursor-pointer rounded-none select-none border-0 focus:outline-none bg-cyan-500/20 text-cyan-300 is-active-daytrade";
        }
        if (divTabBtn) {
            divTabBtn.className = "flex-1 w-1/2 min-w-0 h-full flex items-center justify-center gap-1.5 px-2 text-[11px] sm:text-xs font-semibold tracking-wide transition-all cursor-pointer rounded-none select-none border-0 focus:outline-none bg-transparent text-gray-400 hover:text-white hover:bg-white/5";
        }

        try { renderDaytradeBottomDrawerTrades(window.cachedInvestmentsPortfolio); } catch (dtdErr) { console.warn("[DayTrade Drawer] Render error:", dtdErr); }
        if (window.DaytradeDeskScene) {
            window.DaytradeDeskScene.resize();
            window.DaytradeDeskScene.ensureRunning();
        }
        if (typeof _syncInitialDaytradeConfig === "function") _syncInitialDaytradeConfig();
        if (typeof fetchInvestmentsDaytradeScanner === "function") fetchInvestmentsDaytradeScanner();
        if (window.cachedInvestmentsPortfolio && typeof renderInvestmentsDaytradePositions === "function") {
            renderInvestmentsDaytradePositions(window.cachedInvestmentsPortfolio);
        }
    } else {
        if (divDesk) divDesk.classList.remove("hidden");
        if (dtDesk) dtDesk.classList.add("hidden");

        if (divTabBtn) {
            divTabBtn.className = "flex-1 w-1/2 min-w-0 h-full flex items-center justify-center gap-1.5 px-2 text-[11px] sm:text-xs font-bold tracking-wide transition-all cursor-pointer rounded-none select-none border-0 focus:outline-none bg-emerald-500/20 text-emerald-300 is-active-dividend";
        }
        if (dtTabBtn) {
            dtTabBtn.className = "flex-1 w-1/2 min-w-0 h-full flex items-center justify-center gap-1.5 px-2 text-[11px] sm:text-xs font-semibold tracking-wide transition-all cursor-pointer rounded-none select-none border-0 focus:outline-none bg-transparent text-gray-400 hover:text-white hover:bg-white/5";
        }
    }

    // Refresh bottom slide menu executions for the newly active sub-desk
    if (!window.cachedInvestmentsPortfolio && typeof fetchInvestmentsPortfolio === 'function') {
        fetchInvestmentsPortfolio();
    } else if (typeof window.renderTradesContainer === 'function') {
        window._lastTradesContainerKey = null;
        window.renderTradesContainer(window.lastDashboardStats);
    }
}

// ==================== AUTOTRADE SYNC & QUICK TOGGLE ====================
function syncDaytradeAutotradeUI(enabled) {
    var isOn = !!enabled;
    if (window.universeAutoModes) {
        window.universeAutoModes.INVESTMENTS = isOn;
    }
    var quickToggle = document.getElementById("inv-daytrade-autotrade-quick-toggle");
    var drawerToggle = document.getElementById("inv-daytrade-autotrade-enabled");
    var statusEl = document.getElementById("inv-daytrade-autotrade-status");

    if (quickToggle) quickToggle.checked = isOn;
    if (drawerToggle) drawerToggle.checked = isOn;
    if (statusEl) {
        statusEl.textContent = isOn ? "ON" : "OFF";
        statusEl.className = "text-[9px] font-mono font-bold " + (isOn ? "text-cyan-300" : "text-gray-400");
    }

    if (window.currentUniverse === "INVESTMENTS") {
        var hdr = document.getElementById("header-auto-toggle");
        if (hdr) hdr.checked = isOn;
        var navAutoBadge = document.getElementById("nav-auto-badge");
        if (navAutoBadge) {
            navAutoBadge.innerHTML = isOn
                ? '<span class="flex items-center justify-center gap-1"><span class="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse"></span>AUTO</span>'
                : "AUTO";
            navAutoBadge.className = isOn
                ? "w-12 py-0.5 rounded text-[7px] font-bold uppercase tracking-widest text-center flex items-center justify-center bg-emerald-500/20 text-emerald-400 border border-emerald-500/40 leading-none shadow-sm cursor-pointer"
                : "w-12 py-0.5 rounded text-[7px] font-bold uppercase tracking-widest text-center flex items-center justify-center bg-gray-800 text-gray-400 border border-gray-700 leading-none shadow-sm cursor-pointer";
        }
        if (typeof updateDynamicIsland === "function") updateDynamicIsland(isOn);
    }

    if (window.DaytradeDeskScene) {
        window.DaytradeDeskScene.state.autotradeEnabled = isOn;
    }
}

async function toggleDaytradeAutotrade(checked) {
    window._dtUserToggledAutotrade = true;
    var enabled = !!checked;
    syncDaytradeAutotradeUI(enabled);
    var token = _dtGetToken();
    var headers = { "Content-Type": "application/json" };
    if (token) headers["Authorization"] = "Bearer " + token;

    if (typeof saveInvestmentsSettingsField === "function") {
        await saveInvestmentsSettingsField("investments_daytrade_autotrade_enabled", enabled);
    } else {
        try {
            await fetch("/api/engine/investments/config", {
                method: "POST",
                headers: headers,
                body: JSON.stringify({ investments_daytrade_autotrade_enabled: enabled })
            });
        } catch (e) {
            console.warn("[DayTrade] Failed to toggle autotrade:", e);
        }
    }

    // Keep master AI autotrade flag & universe in sync when toggling in Investments
    try {
        var invPayload = { investments_ai_enabled: enabled };
        if (window.currentUniverse === "INVESTMENTS") {
            invPayload.ai_enabled = enabled;
        }
        await fetch("/api/auth/user/config", {
            method: "POST",
            headers: headers,
            body: JSON.stringify(invPayload)
        });
    } catch (e2) {
        console.warn("[DayTrade] Failed to sync investments_ai_enabled:", e2);
    }

    if (window.DaytradeDeskScene) {
        window.DaytradeDeskScene.triggerPulse(enabled ? "#22d3ee" : "#94a3b8", enabled ? "AUTO ARMED — SCANNING" : "MANUAL");
    }

    if (enabled) {
        _dtNotify("DayTrade Auto-Trading armed — scanning market now...", "success");
        try {
            var runHeaders = {};
            if (token) runHeaders["Authorization"] = "Bearer " + token;
            var runRes = await fetch("/api/engine/investments/daytrade/run-now", {
                method: "POST",
                headers: runHeaders
            });
            var runData = await runRes.json().catch(function() { return {}; });
            var opened = Number(runData.opened_count || 0);
            if (opened > 0) {
                if (window.DaytradeDeskScene) {
                    window.DaytradeDeskScene.triggerPulse("#34d399", "EXECUTED x" + opened);
                }
                _dtNotify("DayTrader executed " + opened + " trade(s)!", "success");
            } else if (runData.reason) {
                _dtNotify("DayTrader: " + runData.reason, "info");
            }
        } catch (runErr) {
            console.warn("[DayTrade] Immediate run-now failed:", runErr);
        }
        if (typeof fetchInvestmentsPortfolio === "function") fetchInvestmentsPortfolio();
        if (typeof fetchInvestmentsDaytradeScanner === "function") fetchInvestmentsDaytradeScanner();
    } else {
        _dtNotify("DayTrade Auto-Trading paused", "info");
    }
}

// ==================== DAYTRADE POSITIONS RENDER (WALL MONITOR) ====================
function renderInvestmentsDaytradePositions(data) {
    var container = document.getElementById("inv-daytrade-positions-target");
    var bpEl = document.getElementById("inv-daytrade-buying-power");
    var openCountEl = document.getElementById("inv-daytrade-open-count");
    var realizedEl = document.getElementById("inv-daytrade-realized-pnl");
    var unrealizedEl = document.getElementById("inv-daytrade-unrealized-pnl");
    var badgeEl = document.getElementById("inv-daytrade-positions-badge");
    var sessionEl = document.getElementById("inv-daytrade-market-session");
    var camStatusEl = document.getElementById("inv-daytrade-desk-cam-status");

    var safeData = data || {};
    var positions = Array.isArray(safeData.daytrade_positions) ? safeData.daytrade_positions : [];
    var bp = Number(safeData.buying_power != null ? safeData.buying_power : 0);
    var maxOpen = Number(safeData.max_open_positions || 5);

    // Compute DayTrade unrealized & realized accurately (never blindly show dividend long-hold PnL as DayTrade unrealized if absent)
    var dtUnrealized = 0;
    var computed = positions.length > 0;
    for (var i = 0; i < positions.length; i++) {
        var posItem = positions[i];
        var val = posItem.pnl_dollars != null ? Number(posItem.pnl_dollars) : Number(posItem.unrealized_pnl || 0);
        if (Number.isFinite(val)) dtUnrealized += val;
    }
    if (!computed && safeData.day_pnl_dollars != null) {
        dtUnrealized = 0;
    }
    var dtRealized = Number(safeData.total_realized_pnl || 0);
    if (!Number.isFinite(dtRealized)) dtRealized = 0;

    if (bpEl) bpEl.textContent = "$" + bp.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    if (openCountEl) openCountEl.textContent = positions.length + " / " + maxOpen;
    if (badgeEl) {
        badgeEl.textContent = positions.length + " Open";
        badgeEl.className = "px-1.5 py-0.5 rounded-full text-[9px] font-mono font-bold shrink-0 " + (
            positions.length > 0
                ? "bg-emerald-500/20 text-emerald-300 border border-emerald-500/40"
                : "bg-cyan-500/20 text-cyan-300 border border-cyan-500/35"
        );
    }

    if (realizedEl) {
        realizedEl.textContent = _dtFormatSignedCurrency(dtRealized);
        realizedEl.className = "text-[11px] sm:text-xs font-black font-mono tabular-nums block truncate " + (
            dtRealized > 0 ? "text-emerald-400" : (dtRealized < 0 ? "text-rose-400" : "text-gray-300")
        );
    }
    if (unrealizedEl) {
        unrealizedEl.textContent = _dtFormatSignedCurrency(dtUnrealized);
        unrealizedEl.className = "text-[11px] sm:text-xs font-black font-mono tabular-nums block truncate " + (
            dtUnrealized > 0 ? "text-emerald-400" : (dtUnrealized < 0 ? "text-rose-400" : "text-gray-300")
        );
    }
    if (safeData.session) {
        window.cachedInvestmentsSession = safeData.session;
    }
    if (window.DaytradeDeskScene) {
        window.DaytradeDeskScene.updateData({
            positions: positions,
            buyingPower: bp,
            realizedPnl: dtRealized,
            unrealizedPnl: dtUnrealized,
            scannerCount: (window.cachedDaytradeScannerItems || []).length,
            session: safeData.session || window.cachedInvestmentsSession || null
        });
    }

    var sched = (window.DaytradeDeskScene && typeof window.DaytradeDeskScene.getSchedule === "function")
        ? window.DaytradeDeskScene.getSchedule()
        : null;

    if (sessionEl) {
        if (sched && sched.isSleeping) {
            sessionEl.textContent = sched.sessionLabel;
            sessionEl.className = "hidden xl:inline-block px-1.5 py-0.5 rounded text-[8px] font-black uppercase tracking-wider bg-indigo-500/20 text-indigo-300 border border-indigo-500/35 shrink-0";
        } else if (sched && sched.marketClosed) {
            sessionEl.textContent = sched.sessionLabel;
            sessionEl.className = "hidden xl:inline-block px-1.5 py-0.5 rounded text-[8px] font-black uppercase tracking-wider bg-amber-500/20 text-amber-300 border border-amber-500/35 shrink-0";
        } else if (safeData.session && (safeData.session.phase || safeData.session.state)) {
            sessionEl.textContent = String(safeData.session.phase || safeData.session.state).toUpperCase();
            sessionEl.className = "hidden xl:inline-block px-1.5 py-0.5 rounded text-[8px] font-black uppercase tracking-wider bg-emerald-500/20 text-emerald-300 border border-emerald-500/35 shrink-0";
        }
    }
    if (camStatusEl) {
        camStatusEl.textContent = positions.length > 0
            ? ("DESK CAM // TRADING " + positions.length + " ACTIVE")
            : ((sched && sched.camStatus) || "DESK CAM // SCANNING SETUP FLOW");
    }

    if (!container) return;

    if (positions.length === 0) {
        var topRadar = (window.cachedDaytradeScannerItems || []).slice(0, 3);
        var radarHtml = "";
        if (topRadar.length > 0) {
            radarHtml = '<div class="mt-2 flex flex-wrap items-center justify-center gap-1.5">' +
                topRadar.map(function(item) {
                    var sym = item.symbol || "SPY";
                    var chg = Number(item.change_pct || 0);
                    var isUp = chg >= 0;
                    var px = Number(item.price || item.current_price || 0);
                    var optTag = item.recommended_vehicle === "OPTION"
                        ? " · " + (item.suggested_strike || "") + (item.suggested_option_type === "PUT" ? "P" : "C")
                        : "";
                    return '<button type="button" onclick="populateDaytradeTicketFromScanner(\'' + sym + '\')" ' +
                        'class="px-2 py-1 rounded-lg bg-white/[0.04] hover:bg-cyan-500/15 border border-cyan-500/25 text-[10px] font-mono flex items-center gap-1.5 transition-all cursor-pointer">' +
                        '<span class="font-black text-white">' + sym + '</span>' +
                        '<span class="text-cyan-300">$' + px.toFixed(2) + optTag + '</span>' +
                        '<span class="' + (isUp ? "text-emerald-400" : "text-rose-400") + ' font-bold">' + (isUp ? "+" : "") + chg.toFixed(2) + '%</span>' +
                        '</button>';
                }).join("") +
                '</div>';
        }
        var emptyHeadline = "Flat Account &middot; Monitoring Live Momentum";
        var emptySub = "Active DayTrader positions stream here with live TP/SL brackets &middot; 15:52 ET Flatten";
        var emptyDotClass = "bg-cyan-400 animate-pulse";
        var emptyTitleClass = "text-cyan-300";
        var emptyBorderClass = "border-cyan-500/20";
        if (sched && sched.isSleeping) {
            emptyHeadline = "MARKET CLOSED &middot; DESK SLEEPING (11:30 PM &ndash; 07:00 AM ET)";
            emptySub = "Bot is resting for tonight &middot; Monitors in standby until morning open";
            emptyDotClass = "bg-indigo-400";
            emptyTitleClass = "text-indigo-300";
            emptyBorderClass = "border-indigo-500/25";
        } else if (sched && sched.isWeekend) {
            emptyHeadline = "MARKET CLOSED &middot; WEEKEND RESEARCH &amp; CHILL";
            emptySub = "Equities closed for weekend &middot; Games, YouTube &amp; live setup research on triple monitors until 11:30 PM ET";
            emptyDotClass = "bg-amber-400 animate-pulse";
            emptyTitleClass = "text-amber-300";
            emptyBorderClass = "border-amber-500/30";
        } else if (sched && sched.marketClosed) {
            emptyHeadline = sched.activity === "MARKET_RESEARCH"
                ? "MARKET CLOSED &middot; PRE-MARKET RESEARCH"
                : "MARKET CLOSED &middot; GAMING &amp; YOUTUBE";
            emptySub = sched.activity === "MARKET_RESEARCH"
                ? "Preparing watchlist catalysts &amp; levels ahead of the opening bell"
                : "After-hours chill mode &middot; Playing games &amp; watching YouTube until 11:30 PM ET bedtime";
            emptyDotClass = "bg-amber-400 animate-pulse";
            emptyTitleClass = "text-amber-300";
            emptyBorderClass = "border-amber-500/25";
        }
        container.innerHTML =
            '<div class="h-full min-h-[112px] flex flex-col items-center justify-center text-center bg-black/35 border ' + emptyBorderClass + ' rounded-xl px-3 py-2.5">' +
                '<div class="flex items-center gap-2 ' + emptyTitleClass + ' text-[11px] font-black font-mono uppercase tracking-wider">' +
                    '<span class="w-2 h-2 rounded-full ' + emptyDotClass + '"></span>' +
                    '<span>' + emptyHeadline + '</span>' +
                '</div>' +
                '<p class="text-[9.5px] text-gray-400 font-mono mt-0.5">' + emptySub + '</p>' +
                radarHtml +
            '</div>';
        return;
    }

    container.innerHTML = positions.map(function(p) {
        var sym = String(p.symbol || p.ticker || "UNK").toUpperCase();
        var vehicle = String(p.vehicle || "STOCK").toUpperCase();
        var side = String(p.side || "LONG").toUpperCase();
        var entry = Number(p.entry_price != null ? p.entry_price : (p.avg_entry_price || 0));
        var cur = Number(p.current_price != null ? p.current_price : entry);
        var count = Number(p.count != null ? p.count : (p.quantity || 1));
        var pnl = Number(p.pnl_dollars != null ? p.pnl_dollars : (p.unrealized_pnl || 0));
        var pnlPct = Number(p.pnl_pct != null ? p.pnl_pct : (p.unrealized_pnl_pct || 0));
        var tpPx = Number(p.tp_price || (entry * (1 + Number(p.tp_pct || 2.5) / 100)));
        var slPx = Number(p.sl_price || (entry * (1 - Number(p.sl_pct || 1.2) / 100)));

        var isWin = pnl >= 0;
        var pnlColor = isWin ? "text-emerald-400" : "text-rose-400";
        var borderTint = isWin ? "border-emerald-500/30 hover:border-emerald-400/50" : "border-rose-500/30 hover:border-rose-400/50";
        var pctSign = pnlPct > 0 ? "+" : (pnlPct < 0 ? "-" : "");

        // Progress along [SL .. TP] bracket (0% = at SL, 100% = at TP)
        var bracketSpan = tpPx - slPx;
        var bracketPct = 50;
        if (Math.abs(bracketSpan) > 0.0001) {
            bracketPct = Math.max(6, Math.min(94, ((cur - slPx) / bracketSpan) * 100));
        }
        var barBg = isWin
            ? "linear-gradient(90deg, #22d3ee 0%, #34d399 100%)"
            : "linear-gradient(90deg, #fb7185 0%, #f59e0b 100%)";
        var dotGlow = isWin ? "#34d399" : "#fb7185";

        var contractTag = vehicle === "OPTION"
            ? '<span class="px-1.5 py-0.5 rounded bg-purple-500/20 text-purple-300 border border-purple-500/35 text-[8.5px] font-mono font-bold">' +
                (p.strike ? "$" + Number(p.strike).toFixed(0) : "") + " " + (p.option_type || "CALL") +
                (p.expiration ? " · " + String(p.expiration).slice(5) : "") +
              '</span>'
            : '<span class="px-1.5 py-0.5 rounded bg-cyan-500/15 text-cyan-300 border border-cyan-500/30 text-[8.5px] font-mono font-bold">STOCK</span>';

        var qtyLabel = vehicle === "OPTION" ? (count + " ct") : (count.toFixed(count % 1 === 0 ? 0 : 2) + " sh");
        var closeArgId = (p.id != null) ? ("'" + String(p.id).replace(/'/g, "") + "'") : "null";

        return '<div class="px-2.5 py-2 rounded-xl bg-black/55 backdrop-blur-sm border ' + borderTint + ' transition-all flex items-center justify-between gap-2 shadow-sm">' +
            '<div class="flex items-center gap-2 min-w-0 flex-1">' +
                '<div class="w-8 h-8 rounded-lg ' + (isWin ? "bg-emerald-500/15 border-emerald-500/35 text-emerald-300" : "bg-rose-500/15 border-rose-500/35 text-rose-300") + ' border flex items-center justify-center font-black text-[10px] font-mono shrink-0">' +
                    sym.slice(0, 4) +
                '</div>' +
                '<div class="min-w-0 flex-1">' +
                    '<div class="flex items-center gap-1.5 flex-wrap">' +
                        '<span class="font-black text-xs text-white tracking-tight">' + sym + '</span>' +
                        contractTag +
                        '<span class="text-[8.5px] px-1 py-0.2 rounded font-mono font-bold ' + (side === "SHORT" ? "bg-rose-500/15 text-rose-300" : "bg-emerald-500/15 text-emerald-300") + '">' + side + '</span>' +
                        '<span class="text-[9.5px] text-gray-400 font-mono">' + qtyLabel + ' @ $' + entry.toFixed(2) + ' &rarr; <span class="text-white font-bold">$' + cur.toFixed(2) + '</span></span>' +
                    '</div>' +
                    '<div class="mt-1.5 flex items-center gap-2">' +
                        '<span class="text-[8.5px] font-mono text-rose-400/90 shrink-0">SL $' + slPx.toFixed(2) + '</span>' +
                        '<div class="relative flex-1 h-1.5 rounded-full max-w-[160px]" style="background:rgba(255,255,255,0.12);">' +
                            '<div class="h-full rounded-full" style="width:' + bracketPct.toFixed(1) + '%;background:' + barBg + ';"></div>' +
                            '<span style="position:absolute;top:50%;left:' + bracketPct.toFixed(1) + '%;transform:translate(-50%,-50%);width:7px;height:7px;border-radius:9999px;background:#ffffff;box-shadow:0 0 8px ' + dotGlow + ';"></span>' +
                        '</div>' +
                        '<span class="text-[8.5px] font-mono text-emerald-400/90 shrink-0">TP $' + tpPx.toFixed(2) + '</span>' +
                    '</div>' +
                '</div>' +
            '</div>' +
            '<div class="flex items-center gap-2 shrink-0">' +
                '<div class="text-right">' +
                    '<div class="text-xs font-black font-mono tabular-nums ' + pnlColor + '">' + _dtFormatSignedCurrency(pnl) + '</div>' +
                    '<div class="text-[9.5px] font-mono tabular-nums ' + pnlColor + '">' + pctSign + Math.abs(pnlPct).toFixed(2) + '%</div>' +
                '</div>' +
                '<button type="button" onclick="closeDaytradePosition(' + closeArgId + ', \'' + sym + '\')" ' +
                    'class="px-2 py-1 rounded-lg bg-rose-500/20 hover:bg-rose-500/35 active:scale-95 text-rose-300 border border-rose-500/40 text-[9.5px] font-bold font-mono transition-all cursor-pointer">' +
                    'Flatten' +
                '</button>' +
            '</div>' +
        '</div>';
    }).join("");
}

// ==================== DAYTRADE SCANNER FETCH & RENDER ====================
async function fetchInvestmentsDaytradeScanner(forceRefresh) {
    var container = document.getElementById("inv-daytrade-scanner-target");
    var badge = document.getElementById("inv-daytrade-scanner-badge");
    if (badge) badge.textContent = "Scanning Market...";

    try {
        var token = _dtGetToken();
        var url = "/api/engine/investments/scanner" + (forceRefresh ? "?full_market=1" : "");
        var res = await fetch(url, {
            headers: token ? { "Authorization": "Bearer " + token } : {}
        });
        if (!res.ok) throw new Error("HTTP " + res.status);
        var data = await res.json();
        var items = Array.isArray(data && data.items) ? data.items : (Array.isArray(data && data.candidates) ? data.candidates : []);
        window.cachedDaytradeScannerItems = items;
        if (data && data.session) window.cachedInvestmentsSession = data.session;
        if (data && data.breadth) window.cachedDaytradeBreadth = data.breadth;

        if (badge) {
            var mStats = data && data.market_stats ? data.market_stats : {};
            var rawPool = Number(mStats.discovered_raw_count || data.scanned_count || items.length);
            var isWknd = !!(data && data.session && data.session.is_weekend);
            badge.textContent = isWknd
                ? ("Weekend Research · " + items.length + " Setups")
                : (rawPool + " Scanned · " + items.length + " Ranked");
        }

        if (window.DaytradeDeskScene) {
            window.DaytradeDeskScene.updateData({
                scannerItems: items,
                scannerCount: items.length,
                session: (data && data.session) || window.cachedInvestmentsSession || null,
                breadth: (data && data.breadth) || null,
                marketStats: (data && data.market_stats) || null
            });
        }

        if (window.cachedInvestmentsPortfolio) {
            renderInvestmentsDaytradePositions(window.cachedInvestmentsPortfolio);
        }

        if (!container) return;

        if (!items || items.length === 0) {
            container.innerHTML = '<div class="col-span-full py-8 text-center text-xs text-gray-500 font-mono">No active intraday momentum candidates currently scanned.</div>';
            return;
        }

        container.innerHTML = items.map(function(c) {
            var sym = String(c.symbol || "SPY").toUpperCase();
            var px = Number(c.price || c.current_price || 0);
            var chg = Number(c.change_pct || 0);
            var isPos = chg >= 0;
            var changeColor = isPos ? "text-emerald-400" : "text-rose-400";
            var rvol = c.rvol ? Number(c.rvol).toFixed(1) + "x" : "1.0x";
            var rsi = c.rsi ? Math.round(Number(c.rsi)) : 50;
            var conf = (c.agentic_dossier && c.agentic_dossier.conviction_score) ? Math.round(Number(c.agentic_dossier.conviction_score)) : Math.round(Number(c.confidence || 72));
            var decision = String(c.agentic_decision || "MONITOR").toUpperCase();
            var recVehicle = String(c.recommended_vehicle || "STOCK").toUpperCase();
            var sTag = c.screener_tag ? '<span class="text-[8px] px-1.5 py-0.2 rounded font-mono font-bold bg-amber-500/15 text-amber-300 border border-amber-500/30">' + c.screener_tag + '</span>' : '';
            var thesis = (c.agentic_dossier && c.agentic_dossier.thesis) ? c.agentic_dossier.thesis : (c.setup_type || "Intraday momentum");

            return '<div class="p-3 rounded-xl bg-white/[0.03] border border-white/10 hover:border-cyan-400/35 transition-all flex items-center justify-between gap-2.5 shadow-sm">' +
                '<div class="flex items-center gap-2.5 min-w-0">' +
                    '<div class="w-9 h-9 rounded-lg bg-cyan-500/10 border border-cyan-500/25 flex items-center justify-center font-black text-xs font-mono text-cyan-300 shrink-0">' +
                        sym.slice(0, 4) +
                    '</div>' +
                    '<div class="min-w-0">' +
                        '<div class="flex items-center gap-1.5 flex-wrap">' +
                            '<span class="font-bold text-xs text-white">' + sym + '</span>' +
                            '<span class="text-[8.5px] px-1.5 py-0.2 rounded font-mono font-bold ' + (decision === "EXECUTE" ? "bg-emerald-500/20 text-emerald-300 border border-emerald-500/35" : "bg-white/5 text-gray-300 border border-white/10") + '">' + decision + ' ' + conf + '%</span>' +
                            '<span class="text-[8.5px] px-1.5 py-0.2 rounded font-mono bg-purple-500/15 text-purple-300 border border-purple-500/30">' + recVehicle + '</span>' +
                            sTag +
                        '</div>' +
                        '<div class="text-[10px] text-gray-400 truncate max-w-[220px] mt-0.5">' + thesis + '</div>' +
                        '<div class="text-[9px] font-mono text-gray-500 mt-0.5">RVOL ' + rvol + ' &middot; RSI ' + rsi + '</div>' +
                    '</div>' +
                '</div>' +
                '<div class="text-right shrink-0 flex items-center gap-2">' +
                    '<div>' +
                        '<div class="text-xs font-bold font-mono text-white">$' + px.toFixed(2) + '</div>' +
                        '<div class="text-[10px] font-mono ' + changeColor + '">' + (isPos ? "+" : "") + chg.toFixed(2) + '%</div>' +
                    '</div>' +
                    '<button type="button" onclick="populateDaytradeTicketFromScanner(\'' + sym + '\')" class="px-2.5 py-1.5 rounded-lg bg-cyan-500/20 hover:bg-cyan-500/30 text-cyan-300 border border-cyan-500/40 text-[10px] font-bold font-mono transition-all cursor-pointer">' +
                        'Trade' +
                    '</button>' +
                '</div>' +
            '</div>';
        }).join("");
    } catch (err) {
        console.warn("[DayTrade Scanner] Error fetching scanner:", err);
        if (badge) badge.textContent = "Offline";
        if (container) {
            container.innerHTML = '<div class="col-span-full py-6 text-center text-xs text-rose-400 font-mono">Unable to reach momentum scanner right now.</div>';
        }
    }
}

// ==================== DAYTRADE ORDER TICKET & FLATTEN ====================
function switchDaytradeTicketVehicle(v) {
    window.invDaytradeTicketVehicle = v === "OPTION" ? "OPTION" : "STOCK";
    var btnStock = document.getElementById("inv-dt-type-stock");
    var btnOption = document.getElementById("inv-dt-type-option");
    var sharesWrap = document.getElementById("inv-dt-shares-wrap");
    var optWrap = document.getElementById("inv-dt-options-wrap");
    var optExtra = document.getElementById("inv-dt-options-extra");

    if (window.invDaytradeTicketVehicle === "STOCK") {
        if (btnStock) btnStock.className = "px-2.5 py-1 rounded font-bold text-white bg-cyan-600 shadow cursor-pointer";
        if (btnOption) btnOption.className = "px-2.5 py-1 rounded font-bold text-gray-400 hover:text-white cursor-pointer";
        if (sharesWrap) sharesWrap.classList.remove("hidden");
        if (optWrap) optWrap.classList.add("hidden");
        if (optExtra) {
            optExtra.classList.add("hidden");
            optExtra.classList.remove("grid");
        }
    } else {
        if (btnOption) btnOption.className = "px-2.5 py-1 rounded font-bold text-white bg-purple-600 shadow cursor-pointer";
        if (btnStock) btnStock.className = "px-2.5 py-1 rounded font-bold text-gray-400 hover:text-white cursor-pointer";
        if (sharesWrap) sharesWrap.classList.add("hidden");
        if (optWrap) optWrap.classList.remove("hidden");
        if (optExtra) {
            optExtra.classList.remove("hidden");
            optExtra.classList.add("grid");
        }
    }
}

function populateDaytradeTicketFromScanner(sym) {
    var items = window.cachedDaytradeScannerItems || [];
    var item = items.find(function(x) { return String(x.symbol || "").toUpperCase() === String(sym || "").toUpperCase(); }) || {};
    var symEl = document.getElementById("inv-dt-symbol");
    var tpEl = document.getElementById("inv-dt-tp");
    var slEl = document.getElementById("inv-dt-sl");
    var sideEl = document.getElementById("inv-dt-side");

    if (symEl) symEl.value = sym;
    if (sideEl) sideEl.value = "BUY";

    if (item.recommended_vehicle === "OPTION") {
        switchDaytradeTicketVehicle("OPTION");
        var optTypeEl = document.getElementById("inv-dt-opt-type");
        var strikeEl = document.getElementById("inv-dt-strike");
        var expEl = document.getElementById("inv-dt-exp");
        if (optTypeEl && item.suggested_option_type) optTypeEl.value = item.suggested_option_type;
        if (strikeEl && item.suggested_strike) strikeEl.value = item.suggested_strike;
        if (expEl && item.suggested_expiration) expEl.value = item.suggested_expiration;
        if (tpEl && item.option_tp_pct) tpEl.value = item.option_tp_pct;
        if (slEl && item.option_sl_pct) slEl.value = item.option_sl_pct;
    } else {
        switchDaytradeTicketVehicle("STOCK");
        if (tpEl && item.stock_tp_pct) tpEl.value = item.stock_tp_pct;
        if (slEl && item.stock_sl_pct) slEl.value = item.stock_sl_pct;
    }

    if (window.DaytradeDeskScene) {
        window.DaytradeDeskScene.triggerPulse("#22d3ee", "LOADED " + sym);
    }
    var ticket = document.getElementById("inv-daytrade-ticket-card");
    if (ticket) ticket.scrollIntoView({ behavior: "smooth", block: "center" });
}

function populateDaytradeTicket(sym) {
    populateDaytradeTicketFromScanner(sym);
}

async function submitDaytradeOrderTicket() {
    var symEl = document.getElementById("inv-dt-symbol");
    var sideEl = document.getElementById("inv-dt-side");
    var notionalEl = document.getElementById("inv-dt-notional");
    var contractsEl = document.getElementById("inv-dt-contracts");
    var tpEl = document.getElementById("inv-dt-tp");
    var slEl = document.getElementById("inv-dt-sl");
    var btn = document.getElementById("inv-dt-submit-btn");

    var symbol = symEl ? symEl.value.trim().toUpperCase() : "";
    var action = sideEl ? sideEl.value : "BUY";
    var tpPct = tpEl ? parseFloat(tpEl.value) : 2.5;
    var slPct = slEl ? parseFloat(slEl.value) : 1.2;

    if (!symbol) {
        _dtNotify("Enter a ticker symbol first.", "error");
        return;
    }

    var token = _dtGetToken();
    var headers = {
        "Content-Type": "application/json",
        "Authorization": "Bearer " + token
    };

    var endpoint = "/api/engine/investments/trade/stock";
    var payload;

    if (window.invDaytradeTicketVehicle === "OPTION") {
        var optTypeEl = document.getElementById("inv-dt-opt-type");
        var strikeEl = document.getElementById("inv-dt-strike");
        var expEl = document.getElementById("inv-dt-exp");
        var contracts = contractsEl ? parseInt(contractsEl.value || "1", 10) : 1;
        var strike = strikeEl ? parseFloat(strikeEl.value) : 0;
        var expiration = expEl ? expEl.value.trim() : "";

        if (!strike || !expiration) {
            _dtNotify("Pick a Strike and Expiration (or click Trade on a Scanner setup).", "error");
            return;
        }
        endpoint = "/api/engine/investments/trade/option";
        payload = {
            symbol: symbol,
            strike: strike,
            expiration: expiration,
            option_type: optTypeEl ? optTypeEl.value : "CALL",
            action: action,
            contracts: Math.max(1, contracts || 1),
            tp_pct: tpPct,
            sl_pct: slPct,
            sub_desk: "DAYTRADE"
        };
    } else {
        var notional = notionalEl ? parseFloat(notionalEl.value) : 0;
        if (!notional || notional < 1) {
            _dtNotify("Enter a notional dollar amount ($1+).", "error");
            return;
        }
        payload = {
            symbol: symbol,
            action: action,
            notional_dollars: notional,
            tp_pct: tpPct,
            sl_pct: slPct,
            sub_desk: "DAYTRADE"
        };
    }

    var origBtn = btn ? btn.innerHTML : "";
    if (btn) {
        btn.disabled = true;
        btn.innerHTML = "Executing...";
    }

    try {
        var res = await fetch(endpoint, {
            method: "POST",
            headers: headers,
            body: JSON.stringify(payload)
        });
        var data = await res.json().catch(function() { return {}; });
        if (res.ok && data.success !== false) {
            if (window.DaytradeDeskScene) {
                window.DaytradeDeskScene.triggerPulse("#34d399", action + " " + symbol);
            }
            _dtNotify("DayTrade " + action + " order sent for " + symbol, "success");
            if (typeof fetchInvestmentsPortfolio === "function") fetchInvestmentsPortfolio();
        } else {
            _dtNotify(data.detail || data.message || "Order rejected (" + res.status + ")", "error");
        }
    } catch (err) {
        console.error("[DayTrade Order] Failed:", err);
        _dtNotify("Network error placing DayTrade order", "error");
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.innerHTML = origBtn;
        }
    }
}

async function closeDaytradePosition(tradeId, symbol) {
    if (!tradeId) {
        _dtNotify("Cannot flatten position: missing trade ID.", "error");
        return;
    }
    if (!confirm("Flatten and close DayTrade position for " + (symbol || "this position") + "?")) return;
    try {
        var token = _dtGetToken();
        var res = await fetch("/api/engine/investments/close/" + encodeURIComponent(tradeId), {
            method: "POST",
            headers: { "Authorization": "Bearer " + token }
        });
        var data = await res.json().catch(function() { return {}; });
        if (res.ok && data.success !== false) {
            if (window.DaytradeDeskScene) {
                window.DaytradeDeskScene.triggerPulse("#fb7185", "FLATTENED " + (symbol || ""));
            }
            _dtNotify("Flattened DayTrade position for " + (symbol || ""), "success");
            if (typeof fetchInvestmentsPortfolio === "function") fetchInvestmentsPortfolio();
        } else {
            _dtNotify(data.detail || data.message || "Failed to close position", "error");
        }
    } catch (e) {
        console.error("[DayTrade] Failed to close position:", e);
        _dtNotify("Network error closing position", "error");
    }
}

// ==================== ANIMATED DAY TRADER DUAL-CANVAS SCENE ====================
window.DaytradeDeskScene = (function() {
    var rafId = null;
    var lastTs = 0;
    var pulseTimer = 0;
    var pulseColor = "#22d3ee";
    var pulseLabel = "";
    var candles = [];
    var domBids = [0.78, 0.62, 0.88, 0.45, 0.72, 0.56];
    var domAsks = [0.54, 0.82, 0.66, 0.49, 0.75, 0.41];
    var particles = [];
    var keyFlashes = [];
    var steamParticles = [];
    var propPreview = null;

    var state = {
        positions: [],
        scannerItems: [],
        buyingPower: 0,
        realizedPnl: 0,
        unrealizedPnl: 0,
        autotradeEnabled: false,
        scannerCount: 0,
        session: null,
        breadth: null,
        marketStats: null,
        lastActivity: null
    };
    var etClockFormatter = null;
    try {
        etClockFormatter = new Intl.DateTimeFormat("en-US", {
            timeZone: "America/New_York",
            weekday: "short",
            hour: "numeric",
            minute: "numeric",
            hour12: false
        });
    } catch (e) {
        etClockFormatter = null;
    }

    function getEtClockParts(nowMs) {
        var d = new Date(nowMs);
        var wk = d.getDay();
        var isWeekend = (wk === 0 || wk === 6);
        var dayLabel = ["SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"][wk] || "DAY";
        var hr = d.getHours();
        var mn = d.getMinutes();

        if (etClockFormatter && typeof etClockFormatter.formatToParts === "function") {
            try {
                var parts = etClockFormatter.formatToParts(d);
                var pMap = {};
                for (var pi = 0; pi < parts.length; pi++) {
                    pMap[parts[pi].type] = parts[pi].value;
                }
                if (pMap.weekday) {
                    dayLabel = String(pMap.weekday).toUpperCase().slice(0, 3);
                    isWeekend = (dayLabel === "SAT" || dayLabel === "SUN");
                }
                if (pMap.hour != null) hr = Number(pMap.hour) % 24;
                if (pMap.minute != null) mn = Number(pMap.minute);
            } catch (_) {}
        }

        if (state.session && typeof state.session.is_weekend === "boolean") {
            isWeekend = state.session.is_weekend;
        }
        if (propPreview && propPreview.isWeekend != null) {
            isWeekend = !!propPreview.isWeekend;
            if (isWeekend && !/^(SAT|SUN)$/.test(dayLabel)) dayLabel = "SAT";
            if (!isWeekend && /^(SAT|SUN)$/.test(dayLabel)) dayLabel = "WED";
        }
        if (propPreview && propPreview.hour != null) {
            hr = Math.max(0, Math.min(23, Number(propPreview.hour)));
        }
        if (propPreview && propPreview.minute != null) {
            mn = Math.max(0, Math.min(59, Number(propPreview.minute)));
        }

        var ampm = hr >= 12 ? "PM" : "AM";
        var hr12 = hr % 12 || 12;
        var mnStr = (mn < 10 ? "0" : "") + mn;
        return {
            isWeekend: isWeekend,
            dayLabel: dayLabel,
            hour: hr,
            minute: mn,
            minutesOfDay: hr * 60 + mn,
            timeLabel: dayLabel + " " + hr12 + ":" + mnStr + " " + ampm + " ET"
        };
    }

    function computeDeskSchedule(t, nowMs) {
        var clock = getEtClockParts(nowMs);
        var m = clock.minutesOfDay;
        var sessionOpen = !clock.isWeekend && (state.session ? !!state.session.is_open : (m >= 570 && m < 960));
        if (propPreview && propPreview.marketOpen != null) {
            sessionOpen = !clock.isWeekend && !!propPreview.marketOpen;
        }

        var activity = "TRADING";
        if (propPreview && propPreview.forceMode) {
            activity = String(propPreview.forceMode).toUpperCase();
        } else if (m >= 23 * 60 + 30 || m < 7 * 60) {
            // Bedtime at 11:30 PM ET until 7:00 AM ET every day
            activity = "SLEEPING";
        } else if (sessionOpen) {
            activity = "TRADING";
        } else if (clock.isWeekend) {
            // Weekend daytime: stay busy chilling (games + YouTube) and doing occasional real market research until 11:30 PM
            var wkCycle = ((t % 26) + 26) % 26;
            activity = wkCycle < 14 ? "CHILL_GAMES_YT" : "MARKET_RESEARCH";
        } else if (m >= 7 * 60 && m < 9 * 60 + 30) {
            // Weekday pre-market: mostly market research & watchlist prep before opening bell
            var preCycle = ((t % 24) + 24) % 24;
            activity = preCycle < 15 ? "MARKET_RESEARCH" : "CHILL_GAMES_YT";
        } else {
            // Weekday evening after market close (16:00 - 23:30 ET): games & YouTube until 11:30 PM
            activity = "CHILL_GAMES_YT";
        }

        var isSleeping = (activity === "SLEEPING");
        var marketClosed = clock.isWeekend || !sessionOpen;
        var topBanner = null;
        var sessionLabel = "REGULAR_OPEN";
        var camStatus = "DESK CAM // SCANNING SETUP FLOW";

        if (isSleeping) {
            topBanner = "MARKET CLOSED  ·  SLEEPING UNTIL 07:00 ET";
            sessionLabel = clock.isWeekend ? "WEEKEND · SLEEPING" : "CLOSED · SLEEPING";
            camStatus = "DESK CAM // SLEEPING (11:30 PM BEDTIME)";
        } else if (clock.isWeekend) {
            topBanner = "MARKET CLOSED  ·  WEEKEND SESSION";
            sessionLabel = "WEEKEND · MARKET CLOSED";
            camStatus = activity === "MARKET_RESEARCH"
                ? "DESK CAM // WEEKEND MARKET RESEARCH"
                : "DESK CAM // WEEKEND GAMES & YOUTUBE";
        } else if (marketClosed) {
            topBanner = activity === "MARKET_RESEARCH"
                ? "MARKET CLOSED  ·  PRE-MARKET RESEARCH"
                : "MARKET CLOSED  ·  AFTER-HOURS CHILL";
            sessionLabel = "MARKET CLOSED";
            camStatus = activity === "MARKET_RESEARCH"
                ? "DESK CAM // PRE-MARKET RESEARCH"
                : "DESK CAM // GAMING & YOUTUBE";
        } else if (state.positions.length > 0) {
            camStatus = "DESK CAM // TRADING " + state.positions.length + " ACTIVE";
        }

        return {
            activity: activity,
            isWeekend: clock.isWeekend,
            marketClosed: marketClosed,
            isSleeping: isSleeping,
            clock: clock,
            topBanner: topBanner,
            sessionLabel: sessionLabel,
            camStatus: camStatus,
            researchCycleProg: ((t % 12) + 12) % 12 / 12
        };
    }

    function getScanTargets() {
        if (state.scannerItems && state.scannerItems.length > 0) {
            return state.scannerItems.slice(0, 8);
        }
        if (state.positions && state.positions.length > 0) {
            return state.positions.map(function(p) {
                return {
                    symbol: p.symbol || "SPY",
                    price: Number(p.current_price || p.entry_price || 100),
                    change_pct: Number(p.pnl_pct || 1.2),
                    rvol: 2.1,
                    vwap: Number(p.entry_price || 100),
                    agentic_decision: "EXECUTE",
                    agentic_dossier: { conviction_score: 86 }
                };
            });
        }
        return [
            { symbol: "NVDA", price: 138.45, change_pct: 3.42, rvol: 2.8, agentic_decision: "EXECUTE", agentic_dossier: { conviction_score: 88 } },
            { symbol: "SPY",  price: 592.10, change_pct: 0.74, rvol: 1.6, agentic_decision: "MONITOR", agentic_dossier: { conviction_score: 74 } },
            { symbol: "TSLA", price: 321.10, change_pct: -1.05, rvol: 2.2, agentic_decision: "MONITOR", agentic_dossier: { conviction_score: 71 } },
            { symbol: "AMD",  price: 156.80, change_pct: 2.15, rvol: 2.4, agentic_decision: "EXECUTE", agentic_dossier: { conviction_score: 82 } }
        ];
    }

    function buildCandlesForItem(item, t) {
        var sym = String((item && item.symbol) || "SPY");
        var seed = 0;
        for (var i = 0; i < sym.length; i++) seed += sym.charCodeAt(i) * (i + 3);
        var chg = Number((item && item.change_pct) || 0.8);
        var slopePerBar = Math.max(-0.9, Math.min(0.9, chg / 14));
        var list = [];
        var px = 100;
        var count = 20;
        for (var k = 0; k < count; k++) {
            var n = Math.sin(seed * 0.17 + k * 0.85) * 1.15 + Math.cos(seed * 0.31 + k * 1.45) * 0.55;
            var liveJitter = (k === count - 1) ? Math.sin(t * 3.4) * 0.35 : 0;
            var open = px;
            var close = open + slopePerBar + n * 0.55 + liveJitter;
            var high = Math.max(open, close) + 0.45 + Math.abs(Math.sin(seed + k * 1.7)) * 0.9;
            var low = Math.min(open, close) - 0.45 - Math.abs(Math.cos(seed + k * 1.3)) * 0.8;
            list.push({ open: open, close: close, high: high, low: low });
            px = close;
        }
        return list;
    }

    // Seed initial realistic intraday candlesticks
    function initSimulation() {
        candles = [];
        var price = 100;
        for (var i = 0; i < 24; i++) {
            var delta = (Math.sin(i * 0.62) * 1.4) + ((i % 3 === 0 ? 0.9 : -0.55));
            var open = price;
            var close = open + delta;
            var high = Math.max(open, close) + 0.6 + Math.abs(Math.sin(i * 1.3)) * 1.1;
            var low = Math.min(open, close) - 0.5 - Math.abs(Math.cos(i * 1.1)) * 0.9;
            candles.push({ open: open, close: close, high: high, low: low });
            price = close;
        }
        particles = [];
        for (var j = 0; j < 22; j++) {
            particles.push({
                x: Math.random(),
                y: 0.15 + Math.random() * 0.75,
                vy: 0.015 + Math.random() * 0.035,
                r: 0.8 + Math.random() * 1.6,
                alpha: 0.2 + Math.random() * 0.5
            });
        }
        steamParticles = [];
        for (var spIdx = 0; spIdx < 10; spIdx++) {
            steamParticles.push({
                phase: spIdx * 0.68,
                y: spIdx / 10,
                xOff: (Math.random() - 0.5) * 3.5
            });
        }
        keyFlashes = [];
    }

    function clamp01(v) {
        return v < 0 ? 0 : (v > 1 ? 1 : v);
    }

    function smoothstep01(v) {
        var c = clamp01(v);
        return c * c * (3 - 2 * c);
    }

    function computePropBehavior(t, nowMs, schedule) {
        var isSleeping = !!(schedule && schedule.isSleeping);
        var hourCycleMs = 3600000;
        var hourFrac = ((nowMs % hourCycleMs) + hourCycleMs) % hourCycleMs / hourCycleMs;
        if (propPreview && propPreview.hourFrac != null) {
            hourFrac = clamp01(Number(propPreview.hourFrac));
        }

        // Smoking cycle (~18s period: paused cleanly while sleeping at 11:30 PM)
        var smokeMod = (propPreview && propPreview.smokeMod != null) ? Number(propPreview.smokeMod) : (t % 18);
        var smokeReach = 0;
        var smokeToMouth = 0;
        var puffIntensity = 0;
        var exhaleAge = -1;

        if (!isSleeping) {
            if (smokeMod >= 0.4 && smokeMod < 1.3) {
                smokeReach = smoothstep01((smokeMod - 0.4) / 0.9);
            } else if (smokeMod >= 1.3 && smokeMod < 2.2) {
                smokeReach = 1;
                smokeToMouth = smoothstep01((smokeMod - 1.3) / 0.9);
            } else if (smokeMod >= 2.2 && smokeMod < 3.9) {
                smokeReach = 1;
                smokeToMouth = 1;
                puffIntensity = Math.sin(clamp01((smokeMod - 2.2) / 1.7) * Math.PI);
            } else if (smokeMod >= 3.9 && smokeMod < 4.7) {
                smokeReach = 1;
                smokeToMouth = 1 - smoothstep01((smokeMod - 3.9) / 0.8);
            } else if (smokeMod >= 4.7 && smokeMod < 5.4) {
                smokeReach = 1 - smoothstep01((smokeMod - 4.7) / 0.7);
            }
            if (smokeMod >= 3.7 && smokeMod < 8.4) {
                exhaleAge = clamp01((smokeMod - 3.7) / 4.7);
            }
        }

        // 1-Hour Hennessy drain + end-of-hour automatic refill pour for next hour
        var refillThreshold = 0.9945; // Last ~19.8s of each hour pours next hour's refill
        var refillActive = !isSleeping && hourFrac >= refillThreshold;
        var refillLift = 0;
        var bottleTilt = 0;
        var pourIntensity = 0;
        var glassLevel = 0.90 - (hourFrac / refillThreshold) * 0.84;

        if (refillActive) {
            var r = clamp01((hourFrac - refillThreshold) / (1 - refillThreshold));
            if (r < 0.20) {
                refillLift = smoothstep01(r / 0.20);
                glassLevel = 0.06;
            } else if (r < 0.80) {
                var pourP = (r - 0.20) / 0.60;
                refillLift = 1;
                bottleTilt = smoothstep01(Math.min(1, pourP / 0.16)) * (1 - smoothstep01(Math.max(0, (pourP - 0.84) / 0.16)));
                pourIntensity = bottleTilt > 0.72 ? clamp01((bottleTilt - 0.72) / 0.28) : 0;
                var fillSmooth = smoothstep01(clamp01((pourP - 0.08) / 0.78));
                glassLevel = 0.06 + fillSmooth * 0.84;
            } else {
                refillLift = 1 - smoothstep01((r - 0.80) / 0.20);
                glassLevel = 0.90;
            }
        }

        // Periodic sip of Hennessy (~23s period, suppressed while sleeping or refilling)
        var sipMod = (propPreview && propPreview.sipMod != null) ? Number(propPreview.sipMod) : ((t + 8.5) % 23);
        var sipReach = 0;
        var sipToMouth = 0;
        if (!isSleeping && !refillActive && smokeReach < 0.05) {
            if (sipMod >= 0.4 && sipMod < 1.2) {
                sipReach = smoothstep01((sipMod - 0.4) / 0.8);
            } else if (sipMod >= 1.2 && sipMod < 2.0) {
                sipReach = 1;
                sipToMouth = smoothstep01((sipMod - 1.2) / 0.8);
            } else if (sipMod >= 2.0 && sipMod < 3.2) {
                sipReach = 1;
                sipToMouth = 1;
            } else if (sipMod >= 3.2 && sipMod < 4.0) {
                sipReach = 1;
                sipToMouth = 1 - smoothstep01((sipMod - 3.2) / 0.8);
            } else if (sipMod >= 4.0 && sipMod < 4.7) {
                sipReach = 1 - smoothstep01((sipMod - 4.0) / 0.7);
            }
        }

        var bottleFill = refillActive
            ? (0.78 - 0.14 * clamp01((hourFrac - refillThreshold) / (1 - refillThreshold)))
            : (0.76 - hourFrac * 0.04);

        return {
            hourFrac: hourFrac,
            smokeReach: smokeReach,
            smokeToMouth: smokeToMouth,
            puffIntensity: puffIntensity,
            exhaleAge: exhaleAge,
            refillActive: refillActive,
            refillLift: refillLift,
            bottleTilt: bottleTilt,
            pourIntensity: pourIntensity,
            glassLevel: clamp01(glassLevel),
            bottleFill: bottleFill,
            sipReach: sipReach,
            sipToMouth: sipToMouth
        };
    }

    function drawJointItem(ctx, x, y, angle, s, puffIntensity, isLit) {
        var tipLen = 15 * s;
        var lit = (isLit !== false);
        ctx.save();
        ctx.translate(x, y);
        ctx.rotate(angle);

        ctx.fillStyle = "rgba(2, 6, 23, 0.45)";
        ctx.beginPath();
        ctx.ellipse(6.5 * s, 1.4 * s, 8.5 * s, 1.6 * s, 0, 0, Math.PI * 2);
        ctx.fill();

        // Kraft filter crutch
        ctx.fillStyle = "#b48a5a";
        ctx.beginPath();
        ctx.moveTo(0, -1.1 * s);
        ctx.lineTo(4 * s, -1.3 * s);
        ctx.lineTo(4 * s, 1.3 * s);
        ctx.lineTo(0, 1.1 * s);
        ctx.closePath();
        ctx.fill();

        // Tapered rolling paper cone
        var paperGrad = ctx.createLinearGradient(4 * s, -2 * s, tipLen - 1.5 * s, 2 * s);
        paperGrad.addColorStop(0, "#f5efe0");
        paperGrad.addColorStop(0.65, "#ece3cb");
        paperGrad.addColorStop(1, "#d6ccb2");
        ctx.fillStyle = paperGrad;
        ctx.beginPath();
        ctx.moveTo(4 * s, -1.3 * s);
        ctx.lineTo(tipLen - 1.8 * s, -2.0 * s);
        ctx.lineTo(tipLen - 1.8 * s, 2.0 * s);
        ctx.lineTo(4 * s, 1.3 * s);
        ctx.closePath();
        ctx.fill();

        // Ash tip & optional glowing ember
        ctx.fillStyle = "#64748b";
        ctx.beginPath();
        ctx.ellipse(tipLen - 1.4 * s, 0, 1.6 * s, 1.9 * s, 0, 0, Math.PI * 2);
        ctx.fill();

        if (lit) {
            var emberGlowR = (3.6 + puffIntensity * 4.8) * s;
            var emberGrad = ctx.createRadialGradient(tipLen, 0, 0.3 * s, tipLen, 0, emberGlowR);
            emberGrad.addColorStop(0, puffIntensity > 0.25 ? "#fef08a" : "#fdba74");
            emberGrad.addColorStop(0.35, "rgba(249, 115, 22, " + (0.80 + puffIntensity * 0.20).toFixed(2) + ")");
            emberGrad.addColorStop(1, "rgba(239, 68, 68, 0)");
            ctx.fillStyle = emberGrad;
            ctx.beginPath();
            ctx.arc(tipLen, 0, emberGlowR, 0, Math.PI * 2);
            ctx.fill();

            ctx.fillStyle = puffIntensity > 0.2 ? "#fffbeb" : "#fb923c";
            ctx.beginPath();
            ctx.arc(tipLen - 0.2 * s, 0, (1.1 + puffIntensity * 0.45) * s, 0, Math.PI * 2);
            ctx.fill();
        }
        ctx.restore();

        if (!lit) return null;
        return {
            emberX: x + Math.cos(angle) * tipLen,
            emberY: y + Math.sin(angle) * tipLen
        };
    }

    function drawAshtrayAndJoint(ctx, ashX, ashY, s, smokeInHand, puffIntensity, isLit) {
        ctx.save();
        ctx.fillStyle = "rgba(2, 6, 23, 0.55)";
        ctx.beginPath();
        ctx.ellipse(ashX, ashY + 2 * s, 14.5 * s, 9.5 * s, 0, 0, Math.PI * 2);
        ctx.fill();

        var trayGrad = ctx.createLinearGradient(ashX - 13 * s, ashY - 8 * s, ashX + 13 * s, ashY + 8 * s);
        trayGrad.addColorStop(0, "#334155");
        trayGrad.addColorStop(0.45, "#0f172a");
        trayGrad.addColorStop(1, "#1e293b");
        ctx.fillStyle = trayGrad;
        ctx.strokeStyle = "rgba(148, 163, 184, 0.42)";
        ctx.lineWidth = 1.2 * s;
        rr(ctx, ashX - 13 * s, ashY - 8.5 * s, 26 * s, 17 * s, 5 * s);
        ctx.fill();
        ctx.stroke();

        // Recessed ash well + ash pile
        ctx.fillStyle = "#090d16";
        ctx.beginPath();
        ctx.ellipse(ashX, ashY, 9.5 * s, 5.8 * s, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = "rgba(148, 163, 184, 0.36)";
        ctx.beginPath();
        ctx.ellipse(ashX - 1 * s, ashY + 0.5 * s, 5.4 * s, 2.7 * s, -0.15, 0, Math.PI * 2);
        ctx.fill();

        // Molded rest grooves
        ctx.fillStyle = "#020617";
        ctx.fillRect(ashX - 1.8 * s, ashY - 8.8 * s, 3.6 * s, 2.5 * s);
        ctx.fillRect(ashX + 9.2 * s, ashY - 1.6 * s, 3.8 * s, 3.2 * s);
        ctx.restore();

        if (!smokeInHand) {
            return drawJointItem(ctx, ashX + 11 * s, ashY - 1 * s, -2.58, s, puffIntensity, isLit);
        }
        return null;
    }

    function drawSmokeWisps(ctx, originX, originY, s, t, dt, boost) {
        if (originX == null || originY == null) return;
        for (var st = 0; st < steamParticles.length; st++) {
            var sp = steamParticles[st];
            sp.y += dt * (0.28 + boost * 0.22);
            if (sp.y > 1) sp.y = 0;
            var sy = originY - 2 * s - sp.y * (30 + boost * 10) * s;
            var sx = originX + sp.xOff * 0.4 * s + Math.sin(t * 2.4 + sp.phase + sp.y * 6.5) * (2.8 + sp.y * 5.0) * s;
            var alpha = (1 - sp.y) * (0.24 + boost * 0.14);
            var r = (1.8 + sp.y * 4.2) * s;
            var sGrad = ctx.createRadialGradient(sx, sy, 0, sx, sy, r);
            sGrad.addColorStop(0, "rgba(226, 232, 240, " + alpha.toFixed(3) + ")");
            sGrad.addColorStop(0.55, "rgba(203, 213, 225, " + (alpha * 0.42).toFixed(3) + ")");
            sGrad.addColorStop(1, "rgba(203, 213, 225, 0)");
            ctx.fillStyle = sGrad;
            ctx.beginPath();
            ctx.arc(sx, sy, r, 0, Math.PI * 2);
            ctx.fill();
        }
    }

    function drawScreenGlare(ctx, x, y, w, h, r, s) {
        ctx.save();
        rr(ctx, x, y, w, h, r);
        ctx.clip();
        var glareGrad = ctx.createLinearGradient(x, y, x + w * 0.68, y + h * 0.85);
        glareGrad.addColorStop(0, "rgba(255, 255, 255, 0.085)");
        glareGrad.addColorStop(0.38, "rgba(226, 232, 240, 0.03)");
        glareGrad.addColorStop(0.42, "rgba(255, 255, 255, 0)");
        glareGrad.addColorStop(1, "rgba(255, 255, 255, 0)");
        ctx.fillStyle = glareGrad;
        ctx.fillRect(x, y, w, h);
        ctx.restore();
    }

    function drawDeskSpeakers(ctx, cx, deskTopY, s, themeRgb, isSleeping) {
        var sides = [-1, 1];
        for (var si = 0; si < sides.length; si++) {
            var dir = sides[si];
            var sx = cx + dir * 176 * s;
            var sy = deskTopY + 6 * s;
            ctx.save();
            ctx.translate(sx, sy);
            ctx.rotate(dir * -0.18);

            // Contact shadow
            ctx.fillStyle = "rgba(2, 6, 23, 0.58)";
            ctx.beginPath();
            ctx.ellipse(0, 8 * s, 14 * s, 6 * s, 0, 0, Math.PI * 2);
            ctx.fill();

            // Matte-black angled studio monitor enclosure
            var cabGrad = ctx.createLinearGradient(-11 * s, -18 * s, 11 * s, 8 * s);
            cabGrad.addColorStop(0, "#1e293b");
            cabGrad.addColorStop(0.45, "#0f172a");
            cabGrad.addColorStop(1, "#060912");
            ctx.fillStyle = cabGrad;
            ctx.strokeStyle = "rgba(148, 163, 184, 0.28)";
            ctx.lineWidth = 1.0 * s;
            rr(ctx, -11 * s, -18 * s, 22 * s, 24 * s, 3 * s);
            ctx.fill();
            ctx.stroke();

            // Woofer cone + Kevlar accent ring
            ctx.fillStyle = "#030712";
            ctx.beginPath();
            ctx.arc(0, -3.5 * s, 6.2 * s, 0, Math.PI * 2);
            ctx.fill();
            ctx.strokeStyle = isSleeping ? "rgba(99, 102, 241, 0.25)" : "rgba(" + themeRgb + ", 0.45)";
            ctx.lineWidth = 1.1 * s;
            ctx.stroke();
            ctx.fillStyle = "#1e293b";
            ctx.beginPath();
            ctx.arc(0, -3.5 * s, 2.1 * s, 0, Math.PI * 2);
            ctx.fill();

            // Tweeter dome + power LED
            ctx.fillStyle = "#0b1120";
            ctx.beginPath();
            ctx.arc(0, -13 * s, 2.6 * s, 0, Math.PI * 2);
            ctx.fill();
            ctx.fillStyle = isSleeping ? "#f59e0b" : "#34d399";
            ctx.beginPath();
            ctx.arc(dir * -6.5 * s, 3 * s, 1.1 * s, 0, Math.PI * 2);
            ctx.fill();
            ctx.restore();
        }
    }

    function drawBotHand(ctx, x, y, angle, s, isLeft, pose, themeRgb, isSleeping, t) {

        ctx.save();

        ctx.translate(x, y);

        ctx.rotate(angle);



        // Soft contact shadow onto desk / peripheral

        ctx.fillStyle = "rgba(2, 6, 23, 0.48)";

        ctx.beginPath();

        ctx.ellipse(0, 2.8 * s, 8.0 * s, 5.0 * s, 0, 0, Math.PI * 2);

        ctx.fill();



        // Natural human wrist + sleek smartwatch on left wrist

        var wristGrad = ctx.createLinearGradient(-4.5 * s, 4 * s, 4.5 * s, 10 * s);

        wristGrad.addColorStop(0, "#d6a37a");

        wristGrad.addColorStop(0.55, "#b97e56");

        wristGrad.addColorStop(1, "#8c5736");

        ctx.fillStyle = wristGrad;

        rr(ctx, -4.4 * s, 3.8 * s, 8.8 * s, 6.2 * s, 2.2 * s);

        ctx.fill();



        if (isLeft) {

            // Smartwatch strap & subtle glowing OLED face

            ctx.fillStyle = "#111827";

            rr(ctx, -4.8 * s, 4.8 * s, 9.6 * s, 3.8 * s, 1.2 * s);

            ctx.fill();

            ctx.fillStyle = "#090d16";

            ctx.strokeStyle = "rgba(148, 163, 184, 0.35)";

            ctx.lineWidth = 0.7 * s;

            rr(ctx, -2.8 * s, 4.5 * s, 5.2 * s, 4.4 * s, 1.2 * s);

            ctx.fill();

            ctx.stroke();

            if (!isSleeping) {

                ctx.fillStyle = "rgba(" + themeRgb + ", 0.85)";

                rr(ctx, -1.9 * s, 5.3 * s, 3.4 * s, 2.6 * s, 0.6 * s);

                ctx.fill();

            }

        }



        // Human back-of-hand / palm with warm skin shading & subtle monitor rim light

        var palmGrad = ctx.createLinearGradient(-5.5 * s, -4 * s, 5.5 * s, 5 * s);

        palmGrad.addColorStop(0, "#dfa980");

        palmGrad.addColorStop(0.5, "#c58b62");

        palmGrad.addColorStop(1, "#9a6340");

        ctx.fillStyle = palmGrad;

        ctx.strokeStyle = "rgba(82, 46, 26, 0.45)";

        ctx.lineWidth = 0.75 * s;

        ctx.beginPath();

        ctx.moveTo(-4.8 * s, 4.2 * s);

        ctx.lineTo(-5.5 * s, -2.3 * s);

        ctx.quadraticCurveTo(0, -4.3 * s, 5.5 * s, -2.3 * s);

        ctx.lineTo(4.8 * s, 4.2 * s);

        ctx.closePath();

        ctx.fill();

        ctx.stroke();



        // Subtle knuckle contour shadow

        ctx.strokeStyle = "rgba(120, 68, 38, 0.35)";

        ctx.lineWidth = 0.85 * s;

        ctx.beginPath();

        ctx.moveTo(-4.4 * s, -2.0 * s);

        ctx.quadraticCurveTo(0, -3.0 * s, 4.4 * s, -2.0 * s);

        ctx.stroke();



        // 5 Articulated Human Fingers (Thumb + 4 fingers)

        var thumbSide = isLeft ? 1 : -1;

        var fOffsets = isLeft ? [-4.2, -1.5, 1.3, 3.9] : [-3.9, -1.3, 1.5, 4.2];

        var fLens = isLeft ? [5.3, 7.1, 7.5, 6.4] : [6.4, 7.5, 7.1, 5.3];



        for (var fi = 0; fi < 4; fi++) {

            var fx = fOffsets[fi] * s;

            var fl = fLens[fi] * s;

            var tapOff = 0;

            if (pose === "KEYBOARD" && !isSleeping) {

                tapOff = Math.max(0, Math.sin(t * 10.5 + fi * 1.85)) * 1.9 * s;

            } else if (pose === "MOUSE" && !isSleeping) {

                if ((isLeft && fi >= 2) || (!isLeft && fi <= 1)) {

                    fl *= 1.08;

                    tapOff = Math.max(0, Math.sin(t * 4.2 + fi * 2.1)) * 0.9 * s;

                } else {

                    fl *= 0.85;

                }

            } else if (pose === "HOLD_JOINT") {

                var isPinch = isLeft ? (fi === 2 || fi === 3) : (fi === 0 || fi === 1);

                fl = isPinch ? fl * 0.92 : fl * 0.55;

            } else if (pose === "HOLD_GLASS" || pose === "HOLD_BOTTLE") {

                fl *= 0.72;

            } else if (pose === "SLEEP") {

                fl *= 0.78;

            }



            var fGrad = ctx.createLinearGradient(fx - 1.1 * s, -2.5 * s, fx + 1.1 * s, -2.5 * s - fl);

            fGrad.addColorStop(0, "#c58b62");

            fGrad.addColorStop(0.6, "#dfa980");

            fGrad.addColorStop(1, "#e7b996");

            ctx.fillStyle = fGrad;

            ctx.strokeStyle = "rgba(82, 46, 26, 0.45)";

            ctx.lineWidth = 0.6 * s;

            rr(ctx, fx - 1.08 * s, -2.5 * s - fl + tapOff, 2.16 * s, fl + 0.8 * s, 1.05 * s);

            ctx.fill();

            ctx.stroke();



            // Subtle fingernail / knuckle crease

            ctx.fillStyle = "rgba(255, 232, 214, 0.38)";

            rr(ctx, fx - 0.65 * s, -2.2 * s - fl + tapOff, 1.3 * s, 1.45 * s, 0.5 * s);

            ctx.fill();

        }



        // Human Thumb

        ctx.save();

        ctx.translate(thumbSide * 5.2 * s, 1.2 * s);

        ctx.rotate(thumbSide * (pose === "MOUSE" ? -0.45 : -0.68));

        ctx.fillStyle = "#cf956b";

        ctx.strokeStyle = "rgba(82, 46, 26, 0.45)";

        ctx.lineWidth = 0.6 * s;

        rr(ctx, -1.1 * s, -5.5 * s, 2.2 * s, 5.9 * s, 1.05 * s);

        ctx.fill();

        ctx.stroke();

        ctx.restore();



        ctx.restore();

    }



    function drawBotArm(ctx, shX, shY, elX, elY, wrX, wrY, s, themeRgb, isSleeping) {

        ctx.save();



        // Soft ambient shadow beneath arm

        ctx.strokeStyle = "rgba(2, 6, 23, 0.42)";

        ctx.lineWidth = 14.5 * s;

        ctx.lineCap = "round";

        ctx.lineJoin = "round";

        ctx.beginPath();

        ctx.moveTo(shX, shY + 3 * s);

        ctx.lineTo(elX, elY + 3 * s);

        ctx.lineTo(wrX, wrY + 3 * s);

        ctx.stroke();



        // Helper for tapered 3D limb segment

        function drawSegment(x1, y1, x2, y2, r1, r2, gradColors, strokeCol) {

            var dx = x2 - x1, dy = y2 - y1;

            var len = Math.max(1, Math.hypot(dx, dy));

            var nx = -dy / len, ny = dx / len;

            var segGrad = ctx.createLinearGradient(x1 + nx * r1, y1 + ny * r1, x1 - nx * r1, y1 - ny * r1);

            segGrad.addColorStop(0, gradColors[0]);

            segGrad.addColorStop(0.5, gradColors[1]);

            segGrad.addColorStop(1, gradColors[2]);

            ctx.fillStyle = segGrad;

            ctx.beginPath();

            ctx.moveTo(x1 + nx * r1, y1 + ny * r1);

            ctx.lineTo(x2 + nx * r2, y2 + ny * r2);

            ctx.lineTo(x2 - nx * r2, y2 - ny * r2);

            ctx.lineTo(x1 - nx * r1, y1 - ny * r1);

            ctx.closePath();

            ctx.fill();

            ctx.strokeStyle = strokeCol;

            ctx.lineWidth = 0.75 * s;

            ctx.stroke();

        }



        // Upper arm: relaxed dark streetwear hoodie sleeve

        drawSegment(shX, shY, elX, elY, 9.0 * s, 7.6 * s, ["#273244", "#1b2331", "#0f1520"], "rgba(148, 163, 184, 0.16)");



        // Hoodie sleeve pushed up to mid-forearm (sleeve portion + exposed skin forearm)

        var midX = elX + (wrX - elX) * 0.44;

        var midY = elY + (wrY - elY) * 0.44;

        drawSegment(elX, elY, midX, midY, 7.5 * s, 6.4 * s, ["#253042", "#18202e", "#0d131d"], "rgba(148, 163, 184, 0.15)");



        // Ribbed hoodie cuff band at mid-forearm

        var fDx = wrX - elX, fDy = wrY - elY;

        var fAng = Math.atan2(fDy, fDx);

        ctx.save();

        ctx.translate(midX, midY);

        ctx.rotate(fAng);

        ctx.fillStyle = "#161e2b";

        ctx.strokeStyle = "rgba(148, 163, 184, 0.22)";

        ctx.lineWidth = 0.7 * s;

        rr(ctx, -2.5 * s, -6.6 * s, 4.6 * s, 13.2 * s, 1.8 * s);

        ctx.fill();

        ctx.stroke();

        ctx.restore();



        // Exposed natural human forearm from cuff to wrist

        drawSegment(midX, midY, wrX, wrY, 5.5 * s, 4.2 * s, ["#d8a57d", "#bf855c", "#8f5938"], "rgba(82, 46, 26, 0.35)");



        // Soft fabric elbow joint fold

        ctx.fillStyle = "#1e2736";

        ctx.beginPath();

        ctx.arc(elX, elY, 7.2 * s, 0, Math.PI * 2);

        ctx.fill();

        ctx.strokeStyle = "rgba(148, 163, 184, 0.18)";

        ctx.lineWidth = 0.8 * s;

        ctx.stroke();



        ctx.restore();

    }



    function drawBotHead(ctx, hx, hy, headTurn, s, themeRgb, isSleeping, t) {

        ctx.save();

        ctx.translate(hx, hy);

        ctx.rotate(headTurn * 0.26);



        // Natural human neck (warm skin tone with nape shadow)

        var neckGrad = ctx.createLinearGradient(-7 * s, 6 * s, 7 * s, 6 * s);

        neckGrad.addColorStop(0, "#9e6642");

        neckGrad.addColorStop(0.5, "#c98f66");

        neckGrad.addColorStop(1, "#955e3b");

        ctx.fillStyle = neckGrad;

        rr(ctx, -7.2 * s, 4 * s, 14.4 * s, 15.5 * s, 4 * s);

        ctx.fill();



        // Subtle cheek / jawline & ear profile peeking when turning head left/right

        if (Math.abs(headTurn) > 0.06) {

            var pSide = headTurn > 0 ? 1 : -1;

            var pVis = Math.min(1, Math.abs(headTurn) * 2.2);

            ctx.save();

            ctx.globalAlpha = pVis;

            ctx.fillStyle = "#cf956b";

            ctx.beginPath();

            ctx.ellipse(pSide * 16.5 * s, 1.5 * s, 5.2 * s, 6.2 * s, pSide * -0.2, 0, Math.PI * 2);

            ctx.fill();

            ctx.restore();

        }



        // Human ears (subtle skin curve just under/behind headphone earcups)

        ctx.fillStyle = "#b87d56";

        ctx.beginPath();

        ctx.ellipse(-18.5 * s, 0.5 * s, 2.8 * s, 5.2 * s, -0.1, 0, Math.PI * 2);

        ctx.ellipse(18.5 * s, 0.5 * s, 2.8 * s, 5.2 * s, 0.1, 0, Math.PI * 2);

        ctx.fill();



        // Human Skull / Lower Nape Base (warm skin tone beneath hairline)

        var skinGrad = ctx.createRadialGradient(-2 * s, -4 * s, 3 * s, 0, 0, 22 * s);

        skinGrad.addColorStop(0, "#dfa980");

        skinGrad.addColorStop(0.65, "#c48a61");

        skinGrad.addColorStop(1, "#945d3a");

        ctx.fillStyle = skinGrad;

        ctx.beginPath();

        ctx.ellipse(0, -1.5 * s, 18.8 * s, 20.5 * s, 0, 0, Math.PI * 2);

        ctx.fill();



        // Styled Dark Hair (textured taper fade: fuller textured crown, tapered sides & clean nape)

        var hairGrad = ctx.createRadialGradient(-3 * s, -12 * s, 2 * s, 0, -4 * s, 23 * s);

        hairGrad.addColorStop(0, isSleeping ? "#262b36" : "#353c4a");

        hairGrad.addColorStop(0.45, "#1b2029");

        hairGrad.addColorStop(0.85, "#10131a");

        hairGrad.addColorStop(1, "#090b10");

        ctx.fillStyle = hairGrad;

        ctx.beginPath();

        // Hairline sweeps cleanly across the upper nape and tapers around the ears

        ctx.moveTo(-17.8 * s, 4.5 * s);

        ctx.quadraticCurveTo(-19.8 * s, -6 * s, -16.5 * s, -16.5 * s);

        ctx.quadraticCurveTo(-9 * s, -24.5 * s, 0, -24.8 * s);

        ctx.quadraticCurveTo(9 * s, -24.5 * s, 16.5 * s, -16.5 * s);

        ctx.quadraticCurveTo(19.8 * s, -6 * s, 17.8 * s, 4.5 * s);

        ctx.quadraticCurveTo(13 * s, 10.5 * s, 8.5 * s, 11.2 * s);

        ctx.quadraticCurveTo(0, 12.2 * s, -8.5 * s, 11.2 * s);

        ctx.quadraticCurveTo(-13 * s, 10.5 * s, -17.8 * s, 4.5 * s);

        ctx.closePath();

        ctx.fill();



        // Subtle textured hair waves / crown strands

        ctx.strokeStyle = "rgba(148, 163, 184, 0.16)";

        ctx.lineWidth = 1.0 * s;

        for (var hi = -2; hi <= 2; hi++) {

            ctx.beginPath();

            ctx.moveTo((hi * 5.2 - 3) * s, -17 * s + Math.abs(hi) * 1.4 * s);

            ctx.quadraticCurveTo(hi * 5.5 * s, -10 * s, (hi * 4.8 + 2) * s, -2 * s);

            ctx.stroke();

        }



        // Monitor rim light across top of hair crown

        ctx.strokeStyle = "rgba(" + themeRgb + ", " + (isSleeping ? "0.18" : "0.62") + ")";

        ctx.lineWidth = 1.6 * s;

        ctx.beginPath();

        ctx.arc(0, -3.5 * s, 20.4 * s, Math.PI * 1.18, Math.PI * 1.82);

        ctx.stroke();



        // Studio/Gaming Headset resting naturally over hair & ears

        ctx.strokeStyle = "#1e293b";

        ctx.lineWidth = 5.6 * s;

        ctx.lineCap = "round";

        ctx.beginPath();

        ctx.arc(0, -0.5 * s, 22.4 * s, Math.PI * 1.05, Math.PI * 1.95);

        ctx.stroke();

        // Specular leatherette sheen on headband

        ctx.strokeStyle = "rgba(148, 163, 184, 0.32)";

        ctx.lineWidth = 1.5 * s;

        ctx.beginPath();

        ctx.arc(0, -0.5 * s, 23.2 * s, Math.PI * 1.25, Math.PI * 1.75);

        ctx.stroke();

        // Subtle glowing accent on headband

        ctx.strokeStyle = "rgba(" + themeRgb + ", " + (isSleeping ? "0.22" : "0.85") + ")";

        ctx.lineWidth = 1.3 * s;

        ctx.beginPath();

        ctx.arc(0, -0.5 * s, 21.4 * s, Math.PI * 1.28, Math.PI * 1.72);

        ctx.stroke();



        // Left & Right Memory-Foam Earcups

        var earSides = [-1, 1];

        for (var ei = 0; ei < earSides.length; ei++) {

            var es = earSides[ei];

            var ex = es * 21.8 * s;

            // Inner foam cushion

            ctx.fillStyle = "#090d16";

            rr(ctx, ex - 3.4 * s, -9.0 * s, 6.8 * s, 17.5 * s, 3.0 * s);

            ctx.fill();

            // Outer brushed-metal earcup shell

            var cupGrad = ctx.createLinearGradient(ex - 4 * s, -9 * s, ex + 4 * s, 9 * s);

            cupGrad.addColorStop(0, "#334155");

            cupGrad.addColorStop(0.5, "#1e293b");

            cupGrad.addColorStop(1, "#0b1120");

            ctx.fillStyle = cupGrad;

            ctx.strokeStyle = "rgba(" + themeRgb + ", " + (isSleeping ? "0.28" : "0.85") + ")";

            ctx.lineWidth = 1.3 * s;

            rr(ctx, ex - 3.6 * s + es * 1.5 * s, -8.2 * s, 6.8 * s, 15.5 * s, 3.0 * s);

            ctx.fill();

            ctx.stroke();

            // Diffused earcup LED bar

            ctx.fillStyle = "rgba(" + themeRgb + ", " + (isSleeping ? (0.20 + 0.12 * Math.sin(t * 1.1)).toFixed(2) : "0.85") + ")";

            ctx.fillRect(ex + es * 2.4 * s - 1.0 * s, -3.8 * s, 2.0 * s, 6.8 * s);

        }



        // Sleek flexible boom microphone curving forward on left cheek

        ctx.strokeStyle = "#334155";

        ctx.lineWidth = 1.6 * s;

        ctx.beginPath();

        ctx.moveTo(-23.2 * s, 2 * s);

        ctx.quadraticCurveTo(-25.2 * s, -8 * s, -18.5 * s, -13.8 * s);

        ctx.stroke();

        ctx.fillStyle = isSleeping ? "#475569" : "#22d3ee";

        ctx.beginPath();

        ctx.arc(-18.3 * s, -14.0 * s, 1.4 * s, 0, Math.PI * 2);

        ctx.fill();



        ctx.restore();

    }



    function drawHennessyBottle(ctx, x, baseY, tiltRad, s, bottleFill) {
        ctx.save();
        ctx.translate(x, baseY);
        ctx.rotate(tiltRad);

        if (Math.abs(tiltRad) < 0.2) {
            ctx.fillStyle = "rgba(2, 6, 23, 0.52)";
            ctx.beginPath();
            ctx.ellipse(0, 1.2 * s, 10.5 * s, 4 * s, 0, 0, Math.PI * 2);
            ctx.fill();
        }

        function traceBottlePath() {
            ctx.beginPath();
            ctx.moveTo(-7.8 * s, 0);
            ctx.quadraticCurveTo(-9.2 * s, -8 * s, -8.2 * s, -16 * s);
            ctx.quadraticCurveTo(-7.2 * s, -22 * s, -2.6 * s, -25.5 * s);
            ctx.lineTo(-2.3 * s, -37.5 * s);
            ctx.lineTo(2.3 * s, -37.5 * s);
            ctx.lineTo(2.6 * s, -25.5 * s);
            ctx.quadraticCurveTo(7.2 * s, -22 * s, 8.2 * s, -16 * s);
            ctx.quadraticCurveTo(9.2 * s, -8 * s, 7.8 * s, 0);
            ctx.quadraticCurveTo(0, 2.2 * s, -7.8 * s, 0);
            ctx.closePath();
        }

        var glassGrad = ctx.createLinearGradient(-9 * s, 0, 9 * s, 0);
        glassGrad.addColorStop(0, "#1c0a02");
        glassGrad.addColorStop(0.35, "#3b1706");
        glassGrad.addColorStop(0.75, "#230d03");
        glassGrad.addColorStop(1, "#0f0501");
        ctx.fillStyle = glassGrad;
        traceBottlePath();
        ctx.fill();

        ctx.save();
        traceBottlePath();
        ctx.clip();
        var liqH = 24 * clamp01(bottleFill) * s;
        var liqGrad = ctx.createLinearGradient(-8 * s, -liqH, 8 * s, 0);
        liqGrad.addColorStop(0, "rgba(217, 119, 6, 0.85)");
        liqGrad.addColorStop(0.5, "rgba(180, 83, 9, 0.92)");
        liqGrad.addColorStop(1, "rgba(124, 45, 18, 0.96)");
        ctx.fillStyle = liqGrad;
        ctx.fillRect(-10 * s, -liqH, 20 * s, liqH + 3 * s);
        ctx.fillStyle = "rgba(251, 191, 36, 0.42)";
        ctx.fillRect(-8 * s, -liqH, 16 * s, 1.5 * s);
        ctx.restore();

        ctx.strokeStyle = "rgba(251, 191, 36, 0.35)";
        ctx.lineWidth = 0.9 * s;
        traceBottlePath();
        ctx.stroke();

        // Cream parchment Hennessy label + crest
        ctx.fillStyle = "#f8f0dc";
        ctx.strokeStyle = "#b45309";
        ctx.lineWidth = 0.8 * s;
        rr(ctx, -5.8 * s, -17.5 * s, 11.6 * s, 10.5 * s, 2.2 * s);
        ctx.fill();
        ctx.stroke();

        ctx.fillStyle = "#7f1d1d";
        ctx.beginPath();
        ctx.arc(0, -14.8 * s, 1.7 * s, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = "#1e1b18";
        ctx.fillRect(-4.1 * s, -12.1 * s, 8.2 * s, 1.4 * s);
        ctx.fillStyle = "#b45309";
        ctx.fillRect(-2.8 * s, -9.7 * s, 5.6 * s, 1.0 * s);

        // Gold neck collar & foil cap
        ctx.fillStyle = "#d97706";
        ctx.fillRect(-2.8 * s, -27.5 * s, 5.6 * s, 2.4 * s);
        ctx.fillStyle = "#7f1d1d";
        ctx.fillRect(-2.5 * s, -37.8 * s, 5.0 * s, 6.2 * s);
        ctx.fillStyle = "#fbbf24";
        ctx.fillRect(-2.6 * s, -37.8 * s, 5.2 * s, 1.4 * s);

        ctx.strokeStyle = "rgba(255, 255, 255, 0.28)";
        ctx.lineWidth = 1.1 * s;
        ctx.beginPath();
        ctx.moveTo(-5.2 * s, -3 * s);
        ctx.quadraticCurveTo(-5.8 * s, -14 * s, -3.5 * s, -22 * s);
        ctx.stroke();
        ctx.restore();
    }

    function drawHennessyGlass(ctx, x, baseY, tiltRad, s, glassLevel, isOnCoaster, pourIntensity) {
        if (isOnCoaster) {
            ctx.fillStyle = "#0b1120";
            ctx.strokeStyle = "rgba(217, 119, 6, 0.45)";
            ctx.lineWidth = 1 * s;
            ctx.beginPath();
            ctx.ellipse(x, baseY + 1.2 * s, 9.2 * s, 4.2 * s, 0, 0, Math.PI * 2);
            ctx.fill();
            ctx.stroke();
        }

        ctx.save();
        ctx.translate(x, baseY);
        ctx.rotate(tiltRad);

        var gwTop = 6.8 * s;
        var gwBot = 5.4 * s;
        var gHeight = 16.5 * s;

        function traceGlassPath() {
            ctx.beginPath();
            ctx.moveTo(-gwBot, 0);
            ctx.lineTo(-gwTop, -gHeight);
            ctx.lineTo(gwTop, -gHeight);
            ctx.lineTo(gwBot, 0);
            ctx.quadraticCurveTo(0, 2 * s, -gwBot, 0);
            ctx.closePath();
        }

        ctx.fillStyle = "rgba(226, 232, 240, 0.11)";
        traceGlassPath();
        ctx.fill();

        ctx.fillStyle = "rgba(203, 213, 225, 0.25)";
        ctx.fillRect(-gwBot + 0.4 * s, -2.8 * s, (gwBot - 0.4 * s) * 2, 2.8 * s);

        var fillY = 3 * s + clamp01(glassLevel) * 11.8 * s;
        ctx.save();
        traceGlassPath();
        ctx.clip();
        var cogGrad = ctx.createLinearGradient(-gwTop, -fillY, gwTop, 0);
        cogGrad.addColorStop(0, "rgba(245, 158, 11, 0.88)");
        cogGrad.addColorStop(0.45, "rgba(217, 119, 6, 0.94)");
        cogGrad.addColorStop(1, "rgba(124, 45, 18, 0.96)");
        ctx.fillStyle = cogGrad;
        ctx.fillRect(-gwTop - 2 * s, -fillY, (gwTop + 2 * s) * 2, fillY);

        ctx.fillStyle = "rgba(251, 191, 36, 0.65)";
        ctx.beginPath();
        ctx.ellipse(0, -fillY, gwTop * 0.86, 2.1 * s, 0, 0, Math.PI * 2);
        ctx.fill();
        if (pourIntensity > 0.1) {
            ctx.strokeStyle = "rgba(254, 240, 138, " + (0.55 * pourIntensity).toFixed(2) + ")";
            ctx.lineWidth = 0.9 * s;
            ctx.beginPath();
            ctx.ellipse(0, -fillY, 3.8 * s, 1.3 * s, 0, 0, Math.PI * 2);
            ctx.stroke();
        }
        ctx.restore();

        ctx.strokeStyle = "rgba(226, 232, 240, 0.55)";
        ctx.lineWidth = 1.0 * s;
        traceGlassPath();
        ctx.stroke();
        ctx.beginPath();
        ctx.ellipse(0, -gHeight, gwTop, 2.2 * s, 0, 0, Math.PI * 2);
        ctx.stroke();

        ctx.strokeStyle = "rgba(255, 255, 255, 0.35)";
        ctx.lineWidth = 1 * s;
        ctx.beginPath();
        ctx.moveTo(-gwBot + 1.4 * s, -3.2 * s);
        ctx.lineTo(-gwTop + 1.5 * s, -gHeight + 1.5 * s);
        ctx.stroke();
        ctx.restore();
    }

    function rr(ctx, x, y, w, h, r) {
        var radius = Math.min(r || 0, Math.abs(w) / 2, Math.abs(h) / 2);
        ctx.beginPath();
        ctx.moveTo(x + radius, y);
        ctx.lineTo(x + w - radius, y);
        ctx.quadraticCurveTo(x + w, y, x + w, y + radius);
        ctx.lineTo(x + w, y + h - radius);
        ctx.quadraticCurveTo(x + w, y + h, x + w - radius, y + h);
        ctx.lineTo(x + radius, y + h);
        ctx.quadraticCurveTo(x, y + h, x, y + h - radius);
        ctx.lineTo(x, y + radius);
        ctx.quadraticCurveTo(x, y, x + radius, y);
        ctx.closePath();
    }

    function isSceneVisible() {
        var dtView = document.getElementById("inv-daytrade-desk-view");
        var invView = document.getElementById("investments-universe-view");
        var deskCanvas = document.getElementById("daytradeTraderDeskCanvas");
        if (!dtView || dtView.classList.contains("hidden")) return false;
        if (invView && invView.classList.contains("hidden")) return false;
        if (!deskCanvas) return false;
        var rect = deskCanvas.getBoundingClientRect();
        return rect.width > 10 && rect.height > 10;
    }

    function sizeCanvas(canvas, maxDpr) {
        if (!canvas || !canvas.parentElement) return null;
        var rect = canvas.parentElement.getBoundingClientRect();
        if (rect.width < 20 || rect.height < 20) return null;
        var dpr = Math.min(Math.max(window.devicePixelRatio || 1, 2), maxDpr || 3);
        var pw = Math.round(rect.width * dpr);
        var ph = Math.round(rect.height * dpr);
        if (canvas.width !== pw || canvas.height !== ph) {
            canvas.width = pw;
            canvas.height = ph;
        }
        var ctx = canvas.getContext("2d");
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        return { ctx: ctx, w: rect.width, h: rect.height };
    }

    function resize() {
        sizeCanvas(document.getElementById("daytradeWallScreenCanvas"), 2.5);
        sizeCanvas(document.getElementById("daytradeTraderDeskCanvas"), 3);
    }

    // ---- 1. TOP DISPLAY SCREEN CANVAS BACKGROUND ----
    function drawWallScreen(t, schedule) {
        var canvas = document.getElementById("daytradeWallScreenCanvas");
        var info = sizeCanvas(canvas, 2.5);
        if (!info) return;
        var ctx = info.ctx, w = info.w, h = info.h;

        ctx.clearRect(0, 0, w, h);

        var sched = schedule || computeDeskSchedule(t, Date.now());
        var netPnl = state.unrealizedPnl + state.realizedPnl;
        var hasPos = state.positions.length > 0;
        var accent = sched.isSleeping
            ? "99, 102, 241"
            : (sched.isWeekend
                ? (sched.activity === "MARKET_RESEARCH" ? "56, 189, 248" : "245, 158, 11")
                : (sched.marketClosed
                    ? "168, 85, 247"
                    : (hasPos ? (netPnl >= 0 ? "52, 211, 153" : "251, 113, 133") : "34, 211, 238")));

        // Subtle ambient back glow
        var glow = ctx.createRadialGradient(w * 0.5, h * 0.88, 10, w * 0.5, h * 0.72, Math.max(w, h) * 0.72);
        glow.addColorStop(0, "rgba(" + accent + ", " + (sched.isSleeping ? "0.10" : "0.16") + ")");
        glow.addColorStop(0.55, "rgba(14, 165, 233, 0.04)");
        glow.addColorStop(1, "rgba(4, 7, 16, 0)");
        ctx.fillStyle = glow;
        ctx.fillRect(0, 0, w, h);

        // Perspective grid along bottom band of display screen
        ctx.strokeStyle = "rgba(" + accent + ", " + (sched.isSleeping ? "0.045" : "0.08") + ")";
        ctx.lineWidth = 1;
        var horizonY = h * 0.34;
        for (var g = 0; g < 11; g++) {
            var frac = g / 10;
            var xTop = w * (0.2 + frac * 0.6);
            var xBot = w * (frac * 1.35 - 0.175);
            ctx.beginPath();
            ctx.moveTo(xTop, horizonY);
            ctx.lineTo(xBot, h);
            ctx.stroke();
        }
        for (var r = 1; r <= 4; r++) {
            var ry = horizonY + Math.pow(r / 4, 1.45) * (h - horizonY);
            ctx.beginPath();
            ctx.moveTo(0, ry);
            ctx.lineTo(w, ry);
            ctx.stroke();
        }

        // Animated equalizer bars (muted flat-breath wave during sleep)
        var barCount = Math.max(18, Math.floor(w / 20));
        var stepW = w / barCount;
        for (var b = 0; b < barCount; b++) {
            var wave = sched.isSleeping
                ? (0.18 + 0.10 * Math.sin(t * 0.7 + b * 0.3))
                : (0.5 + 0.5 * Math.sin(t * 2.4 + b * 0.45 + Math.cos(t * 1.1 + b * 0.2)));
            var barH = sched.isSleeping ? (6 + wave * 12) : (10 + wave * (hasPos ? 30 : 22));
            var bx = b * stepW + stepW * 0.25;
            var bw = Math.max(3, stepW * 0.46);
            ctx.fillStyle = "rgba(" + accent + ", " + (0.04 + wave * 0.07).toFixed(3) + ")";
            ctx.fillRect(bx, h - barH, bw, barH);
        }

        // Smooth animated telemetry ribbon curve
        ctx.beginPath();
        for (var px = 0; px <= w; px += 8) {
            var pct = px / w;
            var py = sched.isSleeping
                ? (h * 0.80 + Math.sin(pct * 5 - t * 0.55) * 4)
                : (h * 0.72 + Math.sin(pct * 9 - t * 2.1) * 11 + Math.cos(pct * 17 + t * 1.3) * 5);
            if (px === 0) ctx.moveTo(px, py);
            else ctx.lineTo(px, py);
        }
        ctx.strokeStyle = "rgba(" + accent + ", " + (sched.isSleeping ? "0.14" : "0.22") + ")";
        ctx.lineWidth = 1.6;
        ctx.stroke();

        // Market Closed / Weekend / Bedtime footer strip directly inside the top wall monitor OLED
        if (sched.marketClosed || sched.isWeekend || sched.isSleeping) {
            ctx.save();
            var pillText = sched.isSleeping
                ? ("MARKET CLOSED  ·  SLEEPING (" + sched.clock.timeLabel + ")")
                : (sched.isWeekend
                    ? ("MARKET CLOSED  ·  WEEKEND (" + (sched.activity === "MARKET_RESEARCH" ? "LIVE RESEARCH" : "GAMES & YOUTUBE") + ")")
                    : ("MARKET CLOSED  ·  " + (sched.activity === "MARKET_RESEARCH" ? "PRE-MARKET RESEARCH" : "GAMING & YOUTUBE")));
            var pillW = Math.min(w - 24, Math.max(210, pillText.length * 6.4 + 26));
            var pillX = (w - pillW) * 0.5;
            var pillY = h - 22;
            ctx.fillStyle = "rgba(2, 6, 23, 0.74)";
            ctx.strokeStyle = "rgba(" + accent + ", 0.55)";
            ctx.lineWidth = 1;
            rr(ctx, pillX, pillY, pillW, 16, 8);
            ctx.fill();
            ctx.stroke();
            ctx.fillStyle = sched.isSleeping ? "#c7d2fe" : (sched.isWeekend ? "#fde68a" : "#e9d5ff");
            ctx.font = "bold 9.5px monospace";
            ctx.textAlign = "center";
            ctx.fillText(pillText, w * 0.5, pillY + 11.2);
            ctx.restore();
        }

        // Click / execution pulse ring across upper display
        if (pulseTimer > 0) {
            var pProg = 1 - Math.min(1, pulseTimer / 1.1);
            ctx.save();
            ctx.strokeStyle = pulseColor;
            ctx.globalAlpha = (1 - pProg) * 0.45;
            ctx.lineWidth = 2;
            ctx.beginPath();
            ctx.arc(w * 0.5, h * 0.85, pProg * Math.max(w, h) * 0.55, Math.PI, Math.PI * 2);
            ctx.stroke();
            ctx.restore();
        }
    }

    function drawLeftMonitor(ctx, cx, cy, s, t, themeRgb, schedule, activeScan, netPnl) {
        ctx.save();
        var lmX = cx - 122 * s, lmY = cy - 78 * s;
        ctx.translate(lmX, lmY);
        ctx.transform(1, -0.09, 0.04, 1, 0, 0);
        ctx.fillStyle = "#0b1120";
        ctx.strokeStyle = schedule.isSleeping ? "rgba(99, 102, 241, 0.25)" : ("rgba(" + themeRgb + ", 0.42)");
        ctx.lineWidth = 1.6 * s;
        rr(ctx, -44 * s, -30 * s, 88 * s, 56 * s, 4 * s);
        ctx.fill();
        ctx.stroke();

        ctx.fillStyle = schedule.isSleeping ? "#02040a" : "#040812";
        rr(ctx, -40 * s, -26 * s, 80 * s, 48 * s, 2.5 * s);
        ctx.fill();

        if (schedule.isSleeping) {
            ctx.fillStyle = "rgba(245, 158, 11, " + (0.45 + 0.35 * Math.sin(t * 1.4)).toFixed(2) + ")";
            ctx.beginPath();
            ctx.arc(32 * s, 16 * s, 1.5 * s, 0, Math.PI * 2);
            ctx.fill();
            ctx.fillStyle = "rgba(148, 163, 184, 0.42)";
            ctx.font = "bold " + Math.max(5.5, Math.round(5.8 * s)) + "px monospace";
            ctx.fillText("STANDBY", -34 * s, -14 * s);
            ctx.restore();
            return;
        }

        if (schedule.activity === "CHILL_GAMES_YT") {
            ctx.fillStyle = "#818cf8";
            ctx.font = "bold " + Math.max(5.5, Math.round(6.0 * s)) + "px monospace";
            ctx.fillText("DISCORD // CHILL", -36 * s, -17 * s);
            ctx.fillStyle = "#34d399";
            ctx.beginPath();
            ctx.arc(-33 * s, -9 * s, 1.8 * s, 0, Math.PI * 2);
            ctx.fill();
            ctx.fillStyle = "#cbd5e1";
            ctx.font = "bold " + Math.max(5, Math.round(5.4 * s)) + "px monospace";
            ctx.fillText("SQUAD VC (4)", -29 * s, -7.2 * s);
            var chatRows = ["GG THAT SHOT", "NVDA EARN?", "RUN IT BACK", "MKT @ 9:30"];
            for (var cRow = 0; cRow < chatRows.length; cRow++) {
                var rY = (-2 + cRow * 5.8) * s;
                ctx.fillStyle = cRow === ((Math.floor(t * 0.7)) % chatRows.length)
                    ? "rgba(129, 140, 248, 0.24)"
                    : "rgba(255, 255, 255, 0.05)";
                rr(ctx, -36 * s, rY - 4 * s, 72 * s, 4.8 * s, 1 * s);
                ctx.fill();
                ctx.fillStyle = "rgba(203, 213, 225, 0.82)";
                ctx.fillText(chatRows[cRow], -34 * s, rY - 0.5 * s);
            }
            ctx.restore();
            return;
        }

        if (schedule.activity === "MARKET_RESEARCH") {
            var scanList = getScanTargets();
            var adv = 0, dec = 0;
            for (var si = 0; si < scanList.length; si++) {
                if (Number(scanList[si].change_pct || 0) >= 0) adv++;
                else dec++;
            }
            var br = state.breadth || {};
            var regimeLabel = String(br.regime || (adv >= dec ? "BULLISH" : "CAUTIOUS")).toUpperCase().slice(0, 10);
            ctx.fillStyle = "#38bdf8";
            ctx.font = "bold " + Math.max(5.5, Math.round(6.0 * s)) + "px monospace";
            ctx.fillText("MKT RESEARCH", -36 * s, -17 * s);
            ctx.fillStyle = "#a5f3fc";
            ctx.font = "bold " + Math.max(5, Math.round(5.2 * s)) + "px monospace";
            ctx.fillText("REGIME: " + regimeLabel, -36 * s, -9.5 * s);

            // Real breadth ratio bar from live scanner feed
            var totalB = Math.max(1, adv + dec);
            var advW = (adv / totalB) * 70 * s;
            ctx.fillStyle = "rgba(52, 211, 153, 0.78)";
            ctx.fillRect(-36 * s, -5 * s, advW, 4.2 * s);
            ctx.fillStyle = "rgba(251, 113, 133, 0.72)";
            ctx.fillRect(-36 * s + advW, -5 * s, 70 * s - advW, 4.2 * s);

            var cats = (activeScan && activeScan.agentic_dossier && Array.isArray(activeScan.agentic_dossier.key_catalysts))
                ? activeScan.agentic_dossier.key_catalysts
                : ["RVOL " + Number((activeScan && activeScan.rvol) || 1.5).toFixed(1) + "x", "RSI " + Math.round(Number((activeScan && activeScan.rsi) || 54))];
            for (var kt = 0; kt < Math.min(3, cats.length); kt++) {
                var cTxt = String(cats[kt]).toUpperCase().slice(0, 13);
                ctx.fillStyle = "rgba(56, 189, 248, 0.14)";
                rr(ctx, -36 * s, (2.5 + kt * 6.2) * s, 72 * s, 5 * s, 1 * s);
                ctx.fill();
                ctx.fillStyle = "#e2e8f0";
                ctx.fillText(cTxt, -34 * s, (6.2 + kt * 6.2) * s);
            }
            ctx.restore();
            return;
        }

        // TRADING mode: L2 Book
        ctx.fillStyle = "rgba(34, 211, 238, 0.85)";
        ctx.font = "bold " + Math.max(6, Math.round(6.5 * s)) + "px monospace";
        ctx.fillText("L2 BOOK", -36 * s, -17 * s);
        for (var d = 0; d < 6; d++) {
            var bidW = (24 + Math.sin(t * 3.2 + d * 1.4) * 10 * domBids[d]) * s;
            var askW = (24 + Math.cos(t * 2.8 + d * 1.7) * 10 * domAsks[d]) * s;
            var rowY = (-12 + d * 5.2) * s;
            ctx.fillStyle = "rgba(52, 211, 153, 0.65)";
            ctx.fillRect(-36 * s, rowY, Math.max(6 * s, bidW), 3.3 * s);
            ctx.fillStyle = "rgba(251, 113, 133, 0.65)";
            ctx.fillRect(36 * s - Math.max(6 * s, askW), rowY, Math.max(6 * s, askW), 3.3 * s);
        }
        drawScreenGlare(ctx, -40 * s, -26 * s, 80 * s, 48 * s, 2.5 * s, s);
        ctx.restore();
    }

    function drawRightMonitor(ctx, cx, cy, s, t, themeRgb, schedule, hasPos, netPnl) {
        ctx.save();
        var rmX = cx + 122 * s, rmY = cy - 78 * s;
        ctx.translate(rmX, rmY);
        ctx.transform(1, 0.09, -0.04, 1, 0, 0);
        ctx.fillStyle = "#0b1120";
        ctx.strokeStyle = schedule.isSleeping ? "rgba(99, 102, 241, 0.25)" : ("rgba(" + themeRgb + ", 0.42)");
        ctx.lineWidth = 1.6 * s;
        rr(ctx, -44 * s, -30 * s, 88 * s, 56 * s, 4 * s);
        ctx.fill();
        ctx.stroke();

        ctx.fillStyle = schedule.isSleeping ? "#02040a" : "#040812";
        rr(ctx, -40 * s, -26 * s, 80 * s, 48 * s, 2.5 * s);
        ctx.fill();

        if (schedule.isSleeping) {
            ctx.fillStyle = "rgba(245, 158, 11, " + (0.45 + 0.35 * Math.sin(t * 1.4 + 1)).toFixed(2) + ")";
            ctx.beginPath();
            ctx.arc(-32 * s, 16 * s, 1.5 * s, 0, Math.PI * 2);
            ctx.fill();
            ctx.fillStyle = "rgba(148, 163, 184, 0.42)";
            ctx.font = "bold " + Math.max(5.5, Math.round(5.8 * s)) + "px monospace";
            ctx.fillText("SLEEPING", -18 * s, -14 * s);
            ctx.restore();
            return;
        }

        if (schedule.activity === "CHILL_GAMES_YT") {
            // Iconic YouTube Player UI
            ctx.fillStyle = "#ef4444";
            rr(ctx, -36 * s, -22.5 * s, 11 * s, 7.2 * s, 2 * s);
            ctx.fill();
            ctx.fillStyle = "#ffffff";
            ctx.beginPath();
            ctx.moveTo(-32 * s, -20.8 * s);
            ctx.lineTo(-28 * s, -18.9 * s);
            ctx.lineTo(-32 * s, -17.0 * s);
            ctx.closePath();
            ctx.fill();

            ctx.fillStyle = "#f8fafc";
            ctx.font = "bold " + Math.max(5.5, Math.round(6.0 * s)) + "px monospace";
            ctx.fillText("YouTube", -22.5 * s, -17.0 * s);

            // Active video viewport with animated stream visuals (podcast/recap chart animation)
            var vidGrad = ctx.createLinearGradient(-35 * s, -13 * s, 35 * s, 9 * s);
            vidGrad.addColorStop(0, "#1e1b4b");
            vidGrad.addColorStop(0.5, "#31102f");
            vidGrad.addColorStop(1, "#0f172a");
            ctx.fillStyle = vidGrad;
            rr(ctx, -35 * s, -13 * s, 70 * s, 22 * s, 2 * s);
            ctx.fill();

            // Animated host / stream bars inside video player
            ctx.fillStyle = "rgba(251, 191, 36, 0.85)";
            ctx.beginPath();
            ctx.arc(-18 * s, -4 * s + Math.sin(t * 2.5) * 1.2 * s, 4.2 * s, 0, Math.PI * 2);
            ctx.fill();
            for (var ytb = 0; ytb < 8; ytb++) {
                var bh = (4 + 6.5 * Math.abs(Math.sin(t * 4.6 + ytb * 0.8))) * s;
                ctx.fillStyle = ytb % 2 === 0 ? "rgba(56, 189, 248, 0.8)" : "rgba(244, 63, 94, 0.8)";
                ctx.fillRect((-6 + ytb * 4.6) * s, 5 * s - bh, 3 * s, bh);
            }

            // Classic YouTube red scrub bar & moving playhead
            var ytProg = ((t * 0.04) % 1);
            ctx.fillStyle = "rgba(255, 255, 255, 0.22)";
            ctx.fillRect(-35 * s, 11.5 * s, 70 * s, 2 * s);
            ctx.fillStyle = "#ef4444";
            ctx.fillRect(-35 * s, 11.5 * s, 70 * s * ytProg, 2 * s);
            ctx.beginPath();
            ctx.arc(-35 * s + 70 * s * ytProg, 12.5 * s, 2.4 * s, 0, Math.PI * 2);
            ctx.fill();

            ctx.fillStyle = "#cbd5e1";
            ctx.font = "bold " + Math.max(5, Math.round(5.0 * s)) + "px monospace";
            ctx.fillText("MKT CLOSE RECAP", -35 * s, 18.8 * s);
            ctx.restore();
            return;
        }

        if (schedule.activity === "MARKET_RESEARCH") {
            var qTargets = getScanTargets();
            ctx.fillStyle = "#34d399";
            ctx.font = "bold " + Math.max(5.5, Math.round(5.8 * s)) + "px monospace";
            ctx.fillText("OPEN GAMEPLAN", -36 * s, -17 * s);
            var qMax = Math.min(4, qTargets.length);
            for (var qi = 0; qi < qMax; qi++) {
                var qt = qTargets[qi] || {};
                var qSym = String(qt.symbol || "SPY").toUpperCase().slice(0, 4);
                var qBias = String(qt.bias || "BULLISH").toUpperCase() === "BEARISH" ? "PUT" : "CALL";
                var qRvol = Number(qt.rvol || 1.4).toFixed(1) + "x";
                var qY = (-12 + qi * 7.6) * s;
                ctx.fillStyle = "rgba(255, 255, 255, 0.05)";
                rr(ctx, -36 * s, qY, 72 * s, 6.2 * s, 1.2 * s);
                ctx.fill();
                ctx.fillStyle = "#ffffff";
                ctx.font = "bold " + Math.max(5, Math.round(5.2 * s)) + "px monospace";
                ctx.fillText(qSym, -33 * s, qY + 4.4 * s);
                ctx.fillStyle = qBias === "CALL" ? "#34d399" : "#fb7185";
                ctx.fillText(qBias, -6 * s, qY + 4.4 * s);
                ctx.fillStyle = "#38bdf8";
                ctx.fillText(qRvol, 17 * s, qY + 4.4 * s);
            }
            ctx.restore();
            return;
        }

        // TRADING mode: Telemetry + Equity curve
        ctx.fillStyle = state.autotradeEnabled ? "rgba(52, 211, 153, 0.9)" : "rgba(56, 189, 248, 0.9)";
        ctx.font = "bold " + Math.max(6, Math.round(6.5 * s)) + "px monospace";
        ctx.fillText(state.autotradeEnabled ? "AUTO ON" : "TAPE HD", -35 * s, -17 * s);
        ctx.beginPath();
        for (var ex = 0; ex < 14; ex++) {
            var epx = (-35 + ex * 5.2) * s;
            var epy = (6 - Math.sin(ex * 0.5 + t * 1.4) * 6 - ex * (netPnl >= 0 ? 0.6 : -0.4)) * s;
            if (ex === 0) ctx.moveTo(epx, epy);
            else ctx.lineTo(epx, epy);
        }
        ctx.strokeStyle = netPnl >= 0 ? "#34d399" : "#fb7185";
        ctx.lineWidth = 1.5 * s;
        ctx.stroke();
        ctx.fillStyle = "rgba(255,255,255,0.12)";
        ctx.fillRect(-35 * s, 13 * s, 70 * s, 4 * s);
        ctx.fillStyle = hasPos ? "#34d399" : "#22d3ee";
        ctx.fillRect(-35 * s, 13 * s, (hasPos ? 54 : 32) * s, 4 * s);
        drawScreenGlare(ctx, -40 * s, -26 * s, 80 * s, 48 * s, 2.5 * s, s);
        ctx.restore();
    }

    function drawCenterMonitorOffDuty(ctx, s, t, schedule, activeScan, activeSym) {
        if (schedule.isSleeping) {
            ctx.fillStyle = "#02050d";
            rr(ctx, -73 * s, -33 * s, 146 * s, 60 * s, 3 * s);
            ctx.fill();
            // Soft floating crescent moon + slow breathing sleep screensaver
            var moonAlpha = 0.35 + 0.25 * Math.sin(t * 0.8);
            ctx.fillStyle = "rgba(129, 140, 248, " + moonAlpha.toFixed(2) + ")";
            ctx.beginPath();
            ctx.arc(-28 * s, -4 * s, 9 * s, 0, Math.PI * 2);
            ctx.fill();
            ctx.fillStyle = "#02050d";
            ctx.beginPath();
            ctx.arc(-24 * s, -6 * s, 8 * s, 0, Math.PI * 2);
            ctx.fill();

            ctx.fillStyle = "rgba(199, 210, 254, 0.72)";
            ctx.font = "bold " + Math.max(6, Math.round(6.6 * s)) + "px monospace";
            ctx.fillText("BEDTIME // SLEEPING", -10 * s, -4 * s);
            ctx.fillStyle = "rgba(148, 163, 184, 0.58)";
            ctx.font = "bold " + Math.max(5.5, Math.round(5.6 * s)) + "px monospace";
            ctx.fillText("WAKES AT 07:00 AM ET", -10 * s, 6 * s);
            return;
        }

        if (schedule.activity === "CHILL_GAMES_YT") {
            // Neon Cyber Arcade Space Shooter
            var gameBg = ctx.createLinearGradient(0, -33 * s, 0, 27 * s);
            gameBg.addColorStop(0, "#050214");
            gameBg.addColorStop(1, "#0b132b");
            ctx.fillStyle = gameBg;
            rr(ctx, -73 * s, -33 * s, 146 * s, 60 * s, 3 * s);
            ctx.fill();

            // Scrolling neon arcade horizon lines & stars
            ctx.strokeStyle = "rgba(168, 85, 247, 0.16)";
            ctx.lineWidth = 0.7 * s;
            for (var gy = -18; gy <= 20; gy += 9) {
                var scrollY = (((gy + t * 14) % 40) + 40) % 40 - 20;
                ctx.beginPath();
                ctx.moveTo(-70 * s, scrollY * s);
                ctx.lineTo(70 * s, scrollY * s);
                ctx.stroke();
            }

            // Player delta starship weaving along bottom
            var shipX = Math.sin(t * 2.15) * 44 * s;
            var shipY = 16 * s + Math.cos(t * 3.4) * 1.8 * s;

            // Twin laser bolts rising
            for (var bIdx = 0; bIdx < 3; bIdx++) {
                var boltProg = ((t * 1.8 + bIdx * 0.33) % 1);
                var boltX = Math.sin((t - boltProg * 0.45) * 2.15) * 44 * s;
                var boltY = (12 - boltProg * 36) * s;
                ctx.fillStyle = "#22d3ee";
                ctx.fillRect(boltX - 3 * s, boltY, 1.4 * s, 5 * s);
                ctx.fillRect(boltX + 1.6 * s, boltY, 1.4 * s, 5 * s);
            }

            // Enemy wave drones + impact sparks
            for (var en = 0; en < 4; en++) {
                var ex = (-42 + en * 28 + Math.sin(t * 1.9 + en * 1.4) * 9) * s;
                var ey = (-12 + (en % 2) * 8 + Math.cos(t * 2.3 + en) * 2.5) * s;
                ctx.fillStyle = en % 2 === 0 ? "#f43f5e" : "#f59e0b";
                ctx.beginPath();
                ctx.moveTo(ex, ey - 3.5 * s);
                ctx.lineTo(ex + 5 * s, ey);
                ctx.lineTo(ex, ey + 3.5 * s);
                ctx.lineTo(ex - 5 * s, ey);
                ctx.closePath();
                ctx.fill();
            }

            // Player ship silhouette + thruster glow
            ctx.fillStyle = "#34d399";
            ctx.beginPath();
            ctx.moveTo(shipX, shipY - 6 * s);
            ctx.lineTo(shipX + 6.5 * s, shipY + 4 * s);
            ctx.lineTo(shipX, shipY + 1.5 * s);
            ctx.lineTo(shipX - 6.5 * s, shipY + 4 * s);
            ctx.closePath();
            ctx.fill();

            // Arcade HUD
            var score = Math.floor(12400 + t * 85);
            ctx.fillStyle = "#22d3ee";
            ctx.font = "bold " + Math.max(5.5, Math.round(5.8 * s)) + "px monospace";
            ctx.fillText("CYBER APEX // GAME", -68 * s, -24.5 * s);
            ctx.fillStyle = "#fde047";
            ctx.textAlign = "right";
            ctx.fillText("SCORE " + score, 68 * s, -24.5 * s);
            ctx.textAlign = "left";
            return;
        }

        // MARKET_RESEARCH mode: Real Market Research Dossier + Chart + Thesis
        var resCandles = buildCandlesForItem(activeScan, t);
        var minP = 9999, maxP = -9999;
        for (var ci = 0; ci < resCandles.length; ci++) {
            if (resCandles[ci].low < minP) minP = resCandles[ci].low;
            if (resCandles[ci].high > maxP) maxP = resCandles[ci].high;
        }
        var pRange = Math.max(2, maxP - minP);
        function mapResP(pVal) {
            return (10 - ((pVal - minP) / pRange) * 28) * s;
        }

        ctx.fillStyle = "rgba(56, 189, 248, 0.14)";
        ctx.fillRect(-72 * s, -32 * s, 144 * s, 9 * s);
        var rPx = Number((activeScan && (activeScan.price || activeScan.current_price)) || 0);
        var rChg = Number((activeScan && activeScan.change_pct) || 0);
        var rConf = (activeScan && activeScan.agentic_dossier && activeScan.agentic_dossier.conviction_score)
            ? Math.round(Number(activeScan.agentic_dossier.conviction_score))
            : 82;
        ctx.font = "bold " + Math.max(5.5, Math.round(6.0 * s)) + "px monospace";
        ctx.fillStyle = "#38bdf8";
        ctx.fillText("RES // " + activeSym + " $" + rPx.toFixed(rPx >= 100 ? 1 : 2), -68 * s, -25.2 * s);
        ctx.fillStyle = rChg >= 0 ? "#34d399" : "#fb7185";
        ctx.textAlign = "right";
        ctx.fillText("CONV " + rConf + "% · " + (rChg >= 0 ? "+" : "") + rChg.toFixed(1) + "%", 68 * s, -25.2 * s);
        ctx.textAlign = "left";

        var cStep = (132 / resCandles.length) * s;
        for (var k = 0; k < resCandles.length; k++) {
            var cd = resCandles[k];
            var xC = (-66 * s) + k * cStep + cStep * 0.4;
            var cCol = cd.close >= cd.open ? "#34d399" : "#fb7185";
            ctx.strokeStyle = cCol;
            ctx.lineWidth = Math.max(0.8, 0.9 * s);
            ctx.beginPath();
            ctx.moveTo(xC, mapResP(cd.high));
            ctx.lineTo(xC, mapResP(cd.low));
            ctx.stroke();
            var yT = mapResP(Math.max(cd.open, cd.close));
            var yB = mapResP(Math.min(cd.open, cd.close));
            ctx.fillStyle = cCol;
            ctx.fillRect(xC - cStep * 0.25, yT, Math.max(1.4, cStep * 0.5), Math.max(1.4 * s, yB - yT));
        }

        // Real dossier thesis banner at bottom of center research screen
        var thesis = (activeScan && activeScan.agentic_dossier && activeScan.agentic_dossier.thesis)
            ? String(activeScan.agentic_dossier.thesis)
            : (activeSym + " setup analysis & VWAP structure");
        ctx.fillStyle = "rgba(15, 23, 42, 0.85)";
        ctx.fillRect(-71 * s, 14 * s, 142 * s, 10 * s);
        ctx.fillStyle = "#e2e8f0";
        ctx.font = "bold " + Math.max(5, Math.round(5.1 * s)) + "px monospace";
        ctx.fillText(thesis.slice(0, 36), -68 * s, 21 * s);
    }

    // ---- 2. BOTTOM SCENE: SLIGHTLY OVERHEAD VIEW FROM BEHIND OF TRADER AT DESK ----
    function drawTraderDesk(t, dt, schedule) {
        var canvas = document.getElementById("daytradeTraderDeskCanvas");
        var info = sizeCanvas(canvas, 3);
        if (!info) return;
        var ctx = info.ctx, w = info.w, h = info.h;

        ctx.clearRect(0, 0, w, h);

        var sched = schedule || computeDeskSchedule(t, Date.now());
        var isSleeping = !!sched.isSleeping;
        var isGaming = (sched.activity === "CHILL_GAMES_YT");
        var isResearch = (sched.activity === "MARKET_RESEARCH");
        var hasPos = state.positions.length > 0;
        var netPnl = state.unrealizedPnl + state.realizedPnl;
        var themeRgb = isSleeping
            ? "99, 102, 241"
            : (isGaming
                ? "168, 85, 247"
                : (isResearch
                    ? "56, 189, 248"
                    : (hasPos ? (netPnl >= 0 ? "52, 211, 153" : "251, 113, 133") : (state.autotradeEnabled ? "34, 211, 238" : "56, 189, 248"))));

        // Advance lightweight candle micro-movement
        var lastC = candles[candles.length - 1];
        if (lastC && !isSleeping) {
            lastC.close += Math.sin(t * 3.1) * 0.045 * (dt * 60);
            lastC.high = Math.max(lastC.high, lastC.open, lastC.close);
            lastC.low = Math.min(lastC.low, lastC.open, lastC.close);
        }

        // Camera coordinate helper: fits nicely inside mobile (e.g. 380x290) and desktop (760x300)
        var s = Math.min(w / 520, h / 285);
        var cx = w * 0.5;
        var cy = h * 0.52;

        // Ambient room backdrop
        var roomBg = ctx.createLinearGradient(0, 0, 0, h);
        roomBg.addColorStop(0, isSleeping ? "#020308" : "#040711");
        roomBg.addColorStop(0.45, isSleeping ? "#030610" : "#060c1a");
        roomBg.addColorStop(1, "#02040a");
        ctx.fillStyle = roomBg;
        ctx.fillRect(0, 0, w, h);

        // Continuous acoustic wall slats across top studio wall behind monitors
        ctx.fillStyle = isSleeping ? "rgba(15, 23, 42, 0.22)" : "rgba(15, 23, 42, 0.34)";
        for (var slatX = 4; slatX < w; slatX += 11) {
            ctx.fillRect(slatX, 0, 5, Math.max(20, deskTopY + 10));
        }

        // Downward glow wash from the overhead 49" ultra-wide monitor above
        var overheadWash = ctx.createLinearGradient(0, 0, 0, cy - 8 * s);
        overheadWash.addColorStop(0, "rgba(" + themeRgb + ", " + (isSleeping ? "0.07" : "0.22") + ")");
        overheadWash.addColorStop(0.55, "rgba(" + themeRgb + ", " + (isSleeping ? "0.02" : "0.06") + ")");
        overheadWash.addColorStop(1, "rgba(0, 0, 0, 0)");
        ctx.fillStyle = overheadWash;
        ctx.beginPath();
        ctx.moveTo(cx - 245 * s, 0);
        ctx.lineTo(cx + 245 * s, 0);
        ctx.lineTo(cx + 275 * s, cy - 8 * s);
        ctx.lineTo(cx - 275 * s, cy - 8 * s);
        ctx.closePath();
        ctx.fill();

        // Heavy-duty Samsung Odyssey brushed-titanium VESA ring & telescoping aluminum wall arm
        var vesaPlateGrad = ctx.createLinearGradient(cx - 24 * s, 0, cx + 24 * s, 0);
        vesaPlateGrad.addColorStop(0, "#1e293b");
        vesaPlateGrad.addColorStop(0.25, "#475569");
        vesaPlateGrad.addColorStop(0.5, "#64748b");
        vesaPlateGrad.addColorStop(0.75, "#334155");
        vesaPlateGrad.addColorStop(1, "#0f172a");
        ctx.fillStyle = vesaPlateGrad;
        ctx.strokeStyle = "rgba(226, 232, 240, 0.35)";
        ctx.lineWidth = 1.2 * s;
        rr(ctx, cx - 26 * s, -2, 52 * s, 14 * s, 4 * s);
        ctx.fill();
        ctx.stroke();
        // Vertical brushed anodized aluminum telescoping arm
        var armGrad = ctx.createLinearGradient(cx - 11 * s, 0, cx + 11 * s, 0);
        armGrad.addColorStop(0, "#0f172a");
        armGrad.addColorStop(0.32, "#334155");
        armGrad.addColorStop(0.5, "#475569");
        armGrad.addColorStop(0.72, "#1e293b");
        armGrad.addColorStop(1, "#090d16");
        ctx.fillStyle = armGrad;
        ctx.strokeStyle = "rgba(148, 163, 184, 0.32)";
        ctx.fillRect(cx - 11 * s, 0, 22 * s, Math.max(22, cy - 42 * s));
        ctx.strokeRect(cx - 11 * s, -2, 22 * s, Math.max(24, cy - 40 * s));
        // Illuminated CoreSync cable spine channel
        ctx.fillStyle = "rgba(" + themeRgb + ", " + (isSleeping ? "0.18" : "0.58") + ")";
        ctx.fillRect(cx - 1.6 * s, 0, 3.2 * s, Math.max(18, cy - 44 * s));

        // Soft room wall panels & recessed side LED strips
        var wallY = cy - 118 * s;
        ctx.strokeStyle = "rgba(" + themeRgb + ", " + (isSleeping ? "0.05" : "0.14") + ")";
        ctx.lineWidth = Math.max(1, 1.5 * s);
        ctx.beginPath();
        ctx.moveTo(cx - 210 * s, 0);
        ctx.lineTo(cx - 210 * s, cy + 20 * s);
        ctx.moveTo(cx + 210 * s, 0);
        ctx.lineTo(cx + 210 * s, cy + 20 * s);
        ctx.stroke();

        // Ambient glow behind monitors
        var backHalo = ctx.createRadialGradient(cx, cy - 52 * s, 12 * s, cx, cy - 42 * s, 215 * s);
        backHalo.addColorStop(0, "rgba(" + themeRgb + ", " + (isSleeping ? "0.08" : "0.25") + ")");
        backHalo.addColorStop(0.55, "rgba(14, 165, 233, " + (isSleeping ? "0.02" : "0.08") + ")");
        backHalo.addColorStop(1, "rgba(0, 0, 0, 0)");
        ctx.fillStyle = backHalo;
        ctx.fillRect(0, 0, w, h);

        // --- A. FLOOR PERSPECTIVE LINES ---
        ctx.strokeStyle = "rgba(148, 163, 184, 0.055)";
        ctx.lineWidth = 1;
        for (var fi = -4; fi <= 4; fi++) {
            ctx.beginPath();
            ctx.moveTo(cx + fi * 48 * s, cy + 45 * s);
            ctx.lineTo(cx + fi * 92 * s, h);
            ctx.stroke();
        }

        // --- B. DESK SURFACE (SLIGHTLY OVERHEAD TRAPEZOID: NARROWER FAR EDGE, WIDER NEAR CAMERA) ---
        var deskTopY = cy - 40 * s;
        var deskBotY = cy + 88 * s;
        var deskTopHalf = 198 * s;
        var deskBotHalf = 252 * s;

        // Desk shadow beneath
        ctx.fillStyle = "rgba(0, 0, 0, 0.65)";
        ctx.beginPath();
        ctx.moveTo(cx - deskTopHalf - 10 * s, deskTopY + 14 * s);
        ctx.lineTo(cx + deskTopHalf + 10 * s, deskTopY + 14 * s);
        ctx.lineTo(cx + deskBotHalf + 14 * s, deskBotY + 26 * s);
        ctx.lineTo(cx - deskBotHalf - 14 * s, deskBotY + 26 * s);
        ctx.closePath();
        ctx.fill();

        // Desk top surface gradient (matte dark walnut / brushed carbon finish)
        var deskGrad = ctx.createLinearGradient(0, deskTopY, 0, deskBotY);
        deskGrad.addColorStop(0, "#151e33");
        deskGrad.addColorStop(0.5, "#0e1526");
        deskGrad.addColorStop(1, "#080c17");
        ctx.fillStyle = deskGrad;
        ctx.beginPath();
        ctx.moveTo(cx - deskTopHalf, deskTopY);
        ctx.lineTo(cx + deskTopHalf, deskTopY);
        ctx.lineTo(cx + deskBotHalf, deskBotY);
        ctx.lineTo(cx - deskBotHalf, deskBotY);
        ctx.closePath();
        ctx.fill();

        // Subtle longitudinal wood/carbon grain lines across desk
        ctx.save();
        ctx.clip();
        ctx.strokeStyle = "rgba(148, 163, 184, 0.035)";
        ctx.lineWidth = 1;
        for (var gx = -220; gx <= 220; gx += 18) {
            ctx.beginPath();
            ctx.moveTo(cx + gx * s, deskTopY);
            ctx.lineTo(cx + gx * 1.27 * s, deskBotY);
            ctx.stroke();
        }
        ctx.restore();

        // Subtle desk rim & glowing front beveled edge
        ctx.beginPath();
        ctx.moveTo(cx - deskTopHalf, deskTopY);
        ctx.lineTo(cx + deskTopHalf, deskTopY);
        ctx.lineTo(cx + deskBotHalf, deskBotY);
        ctx.lineTo(cx - deskBotHalf, deskBotY);
        ctx.closePath();
        ctx.strokeStyle = "rgba(148, 163, 184, 0.25)";
        ctx.lineWidth = 1.2 * s;
        ctx.stroke();

        // Front lip thickness + under-desk RGB strip
        ctx.fillStyle = "#060912";
        ctx.fillRect(cx - deskBotHalf, deskBotY, deskBotHalf * 2, 7 * s);
        ctx.fillStyle = "rgba(" + themeRgb + ", 0.58)";
        ctx.fillRect(cx - deskBotHalf + 6 * s, deskBotY + 5 * s, deskBotHalf * 2 - 12 * s, 2 * s);

        // --- C. EXTENDED DESK MAT (PERSPECTIVE TRAPEZOID WITH STITCHED BORDER) ---
        var matTopY = cy - 16 * s;
        var matBotY = cy + 68 * s;
        var matTopHalf = 118 * s;
        var matBotHalf = 148 * s;
        var matGrad = ctx.createLinearGradient(0, matTopY, 0, matBotY);
        matGrad.addColorStop(0, "#090e1a");
        matGrad.addColorStop(1, "#050810");
        ctx.fillStyle = matGrad;
        ctx.beginPath();
        ctx.moveTo(cx - matTopHalf, matTopY);
        ctx.lineTo(cx + matTopHalf, matTopY);
        ctx.lineTo(cx + matBotHalf, matBotY);
        ctx.lineTo(cx - matBotHalf, matBotY);
        ctx.closePath();
        ctx.fill();
        ctx.strokeStyle = "rgba(" + themeRgb + ", 0.34)";
        ctx.lineWidth = 1.1 * s;
        ctx.stroke();

        // --- D. TRIPLE-MONITOR WORKSTATION ON FAR EDGE OF DESK ---
        // Articulated triple-arm VESA desk clamp + lateral wing arms
        ctx.fillStyle = "#182235";
        rr(ctx, cx - 24 * s, deskTopY - 4 * s, 48 * s, 10 * s, 3 * s);
        ctx.fill();
        ctx.fillStyle = "#0f172a";
        ctx.fillRect(cx - 5.5 * s, deskTopY - 36 * s, 11 * s, 34 * s);
        ctx.strokeStyle = "#1e293b";
        ctx.lineWidth = 4.2 * s;
        ctx.lineCap = "round";
        ctx.beginPath();
        ctx.moveTo(cx - 4 * s, deskTopY - 24 * s);
        ctx.quadraticCurveTo(cx - 65 * s, deskTopY - 22 * s, cx - 115 * s, cy - 68 * s);
        ctx.moveTo(cx + 4 * s, deskTopY - 24 * s);
        ctx.quadraticCurveTo(cx + 65 * s, deskTopY - 22 * s, cx + 115 * s, cy - 68 * s);
        ctx.stroke();

        // Studio Monitor Speakers flanking the desk
        drawDeskSpeakers(ctx, cx, deskTopY, s, themeRgb, isSleeping);

        // Monitor screen glow cast forward onto desk
        var lightCone = ctx.createLinearGradient(0, deskTopY - 10 * s, 0, deskBotY - 12 * s);
        lightCone.addColorStop(0, "rgba(" + themeRgb + ", " + (isSleeping ? "0.05" : "0.20") + ")");
        lightCone.addColorStop(0.65, "rgba(" + themeRgb + ", " + (isSleeping ? "0.01" : "0.05") + ")");
        lightCone.addColorStop(1, "rgba(0, 0, 0, 0)");
        ctx.fillStyle = lightCone;
        ctx.beginPath();
        ctx.moveTo(cx - 160 * s, deskTopY - 6 * s);
        ctx.lineTo(cx + 160 * s, deskTopY - 6 * s);
        ctx.lineTo(cx + 210 * s, deskBotY - 8 * s);
        ctx.lineTo(cx - 210 * s, deskBotY - 8 * s);
        ctx.closePath();
        ctx.fill();

        var scanTargets = getScanTargets();
        var cycleLen = 7.5;
        var cycleIdx = Math.floor(t / cycleLen);
        var cyclePhase = (t % cycleLen) / cycleLen;
        var activeIdx = cycleIdx % Math.max(1, scanTargets.length);
        var activeScan = scanTargets[activeIdx] || { symbol: "SPY", price: 590, change_pct: 0.6, rvol: 1.5 };
        var activeSym = String(activeScan.symbol || "SPY").toUpperCase();

        // 1) & 2) LEFT + RIGHT ANGLED MONITORS (schedule-aware)
        drawLeftMonitor(ctx, cx, cy, s, t, themeRgb, sched, activeScan, netPnl);
        drawRightMonitor(ctx, cx, cy, s, t, themeRgb, sched, hasPos, netPnl);

        // 3) CENTER CURVED ULTRAWIDE MONITOR
        ctx.save();
        var cmX = cx, cmY = cy - 84 * s;
        ctx.translate(cmX, cmY);
        ctx.shadowColor = "rgba(" + themeRgb + ", " + (isSleeping ? "0.12" : "0.38") + ")";
        ctx.shadowBlur = (isSleeping ? 8 : 16) * s;
        ctx.fillStyle = "#0a101e";
        ctx.strokeStyle = isSleeping ? "rgba(99, 102, 241, 0.35)" : ("rgba(" + themeRgb + ", 0.72)");
        ctx.lineWidth = 1.8 * s;
        rr(ctx, -78 * s, -38 * s, 156 * s, 70 * s, 5 * s);
        ctx.fill();
        ctx.shadowBlur = 0;
        ctx.stroke();

        // Inner OLED display panel
        ctx.fillStyle = "#030712";
        rr(ctx, -73 * s, -33 * s, 146 * s, 60 * s, 3 * s);
        ctx.fill();

        var isScreenerMode = (cyclePhase < 0.40);

        if (sched.activity !== "TRADING") {
            drawCenterMonitorOffDuty(ctx, s, t, sched, activeScan, activeSym);
        } else if (isScreenerMode) {
            // --- MODE A: STOCK SCREENER MATRIX ---
            var screenProg = cyclePhase / 0.40;
            // Header bar
            ctx.fillStyle = "rgba(34, 211, 238, 0.14)";
            ctx.fillRect(-72 * s, -32 * s, 144 * s, 9.5 * s);
            ctx.fillStyle = "#22d3ee";
            ctx.font = "bold " + Math.max(6, Math.round(6.6 * s)) + "px monospace";
            ctx.fillText("AI SCREENER // MKT SCAN", -68 * s, -25.2 * s);
            ctx.fillStyle = "#c084fc";
            ctx.textAlign = "right";
            ctx.fillText("LOCK: " + activeSym, 68 * s, -25.2 * s);
            ctx.textAlign = "left";

            var maxRows = Math.min(4, scanTargets.length);
            var sweepRow = Math.floor((t * 3.2) % Math.max(1, maxRows));
            for (var rIdx = 0; rIdx < maxRows; rIdx++) {
                var item = scanTargets[rIdx];
                var rY = (-20 + rIdx * 10.6) * s;
                var isLocked = (rIdx === activeIdx % maxRows);
                var isSweep = (rIdx === sweepRow);

                // Row card
                ctx.fillStyle = isLocked
                    ? "rgba(34, 211, 238, 0.18)"
                    : (isSweep ? "rgba(168, 85, 247, 0.14)" : "rgba(255, 255, 255, 0.03)");
                rr(ctx, -69 * s, rY, 138 * s, 9 * s, 1.5 * s);
                ctx.fill();
                if (isLocked) {
                    ctx.strokeStyle = "rgba(34, 211, 238, 0.7)";
                    ctx.lineWidth = 0.8 * s;
                    ctx.stroke();
                }

                var iSym = String(item.symbol || "SPY").toUpperCase();
                var iPx = Number(item.price || item.current_price || 0);
                var iChg = Number(item.change_pct || 0);
                var iRvol = Number(item.rvol || 1.2);
                var iUp = iChg >= 0;

                ctx.font = "bold " + Math.max(6, Math.round(6.2 * s)) + "px monospace";
                ctx.fillStyle = "#ffffff";
                ctx.fillText(iSym.slice(0, 5), -65 * s, rY + 6.4 * s);

                ctx.fillStyle = "#cbd5e1";
                ctx.fillText("$" + iPx.toFixed(iPx >= 100 ? 1 : 2), -31 * s, rY + 6.4 * s);

                ctx.fillStyle = iUp ? "#34d399" : "#fb7185";
                ctx.fillText((iUp ? "+" : "") + iChg.toFixed(1) + "%", 8 * s, rY + 6.4 * s);

                // RVOL pill
                ctx.fillStyle = iRvol >= 2.0 ? "rgba(52, 211, 153, 0.9)" : "rgba(56, 189, 248, 0.85)";
                ctx.textAlign = "right";
                ctx.fillText(iRvol.toFixed(1) + "x", 65 * s, rY + 6.4 * s);
                ctx.textAlign = "left";
            }

            // Cycle indicator bar at bottom of monitor
            ctx.fillStyle = "rgba(34, 211, 238, 0.7)";
            ctx.fillRect(-71 * s, 24.5 * s, 142 * s * screenProg, 1.6 * s);
        } else {
            // --- MODE B: LIVE CHART FOR AI-SCANNED STOCK ---
            var chartProg = (cyclePhase - 0.40) / 0.60;
            var scanCandles = buildCandlesForItem(activeScan, t);

            // Subtle chart grid
            ctx.strokeStyle = "rgba(148, 163, 184, 0.09)";
            ctx.lineWidth = 0.7 * s;
            for (var cg = -16; cg <= 16; cg += 11) {
                ctx.beginPath();
                ctx.moveTo(-70 * s, cg * s);
                ctx.lineTo(70 * s, cg * s);
                ctx.stroke();
            }

            var minP = 9999, maxP = -9999;
            for (var ci = 0; ci < scanCandles.length; ci++) {
                if (scanCandles[ci].low < minP) minP = scanCandles[ci].low;
                if (scanCandles[ci].high > maxP) maxP = scanCandles[ci].high;
            }
            var pRange = Math.max(2, maxP - minP);
            function mapP(pVal) {
                return (18 - ((pVal - minP) / pRange) * 37) * s;
            }

            // Candlesticks
            var cStep = (132 / scanCandles.length) * s;
            for (var k = 0; k < scanCandles.length; k++) {
                var cd = scanCandles[k];
                var xC = (-66 * s) + k * cStep + cStep * 0.4;
                var bull = cd.close >= cd.open;
                var cColor = bull ? "#34d399" : "#fb7185";
                var yHi = mapP(cd.high);
                var yLo = mapP(cd.low);
                var yTop = mapP(Math.max(cd.open, cd.close));
                var yBot = mapP(Math.min(cd.open, cd.close));

                ctx.strokeStyle = cColor;
                ctx.lineWidth = Math.max(0.8, 1.0 * s);
                ctx.beginPath();
                ctx.moveTo(xC, yHi);
                ctx.lineTo(xC, yLo);
                ctx.stroke();

                ctx.fillStyle = cColor;
                ctx.fillRect(xC - cStep * 0.28, yTop, Math.max(1.5, cStep * 0.56), Math.max(1.6 * s, yBot - yTop));
            }

            // Glowing VWAP curve
            ctx.beginPath();
            for (var vi = 0; vi < scanCandles.length; vi++) {
                var vx = (-66 * s) + vi * cStep + cStep * 0.4;
                var vy = mapP((scanCandles[vi].open + scanCandles[vi].close) * 0.5 + Math.sin(vi * 0.35 + t * 0.6) * 0.4);
                if (vi === 0) ctx.moveTo(vx, vy);
                else ctx.lineTo(vx, vy);
            }
            ctx.strokeStyle = "rgba(34, 211, 238, 0.85)";
            ctx.lineWidth = 1.2 * s;
            ctx.stroke();

            // Target TP / SL brackets
            ctx.save();
            ctx.setLineDash([3 * s, 2.5 * s]);
            ctx.strokeStyle = "rgba(52, 211, 153, 0.72)";
            ctx.beginPath();
            ctx.moveTo(-70 * s, -18 * s);
            ctx.lineTo(70 * s, -18 * s);
            ctx.stroke();
            ctx.strokeStyle = "rgba(251, 113, 133, 0.68)";
            ctx.beginPath();
            ctx.moveTo(-70 * s, 17 * s);
            ctx.lineTo(70 * s, 17 * s);
            ctx.stroke();
            ctx.restore();

            // Vertical AI Scanner beam sweeping across chart
            var scanX = (-66 + chartProg * 132) * s;
            ctx.fillStyle = "rgba(34, 211, 238, 0.14)";
            ctx.fillRect(scanX - 4 * s, -22 * s, 8 * s, 44 * s);
            ctx.strokeStyle = "rgba(34, 211, 238, 0.78)";
            ctx.lineWidth = 0.9 * s;
            ctx.beginPath();
            ctx.moveTo(scanX, -22 * s);
            ctx.lineTo(scanX, 22 * s);
            ctx.stroke();

            // Top ticker & AI scan confidence header
            var scPx = Number(activeScan.price || activeScan.current_price || 0);
            var scChg = Number(activeScan.change_pct || 0);
            var scConf = (activeScan.agentic_dossier && activeScan.agentic_dossier.conviction_score)
                ? Math.round(Number(activeScan.agentic_dossier.conviction_score))
                : 82;
            ctx.font = "bold " + Math.max(6.5, Math.round(7 * s)) + "px monospace";
            ctx.fillStyle = "#ffffff";
            ctx.fillText(activeSym + " $" + scPx.toFixed(scPx >= 100 ? 1 : 2), -69 * s, -23.5 * s);
            ctx.fillStyle = scChg >= 0 ? "#34d399" : "#fb7185";
            ctx.textAlign = "right";
            ctx.fillText("AI " + scConf + "% · " + (scChg >= 0 ? "+" : "") + scChg.toFixed(1) + "%", 69 * s, -23.5 * s);
            ctx.textAlign = "left";

            // Cycle indicator bar at bottom
            ctx.fillStyle = "rgba(52, 211, 153, 0.75)";
            ctx.fillRect(-71 * s, 24.5 * s, 142 * s * chartProg, 1.6 * s);
        }
        drawScreenGlare(ctx, -73 * s, -33 * s, 146 * s, 60 * s, 3 * s, s);
        ctx.restore();

        // --- E. DESK PERIPHERALS (VIEWED SLIGHTLY OVERHEAD) ---
        var propState = computePropBehavior(t, Date.now(), sched);
        var ashX = cx - 148 * s, ashY = cy + 20 * s;
        var hennyBottleX = cx + 114 * s, hennyBottleY = cy + 16 * s;
        var hennyGlassX = cx + 137 * s, hennyGlassY = cy + 26 * s;
        var smokeInHand = !isSleeping && propState.smokeReach > 0.72;
        var glassInHand = !isSleeping && propState.sipReach > 0.72;
        var bottleInHand = !isSleeping && propState.refillActive && propState.refillLift > 0.30;
        var restingEmberPos = null;
        // 1) Hotkey Stream Deck / Macro Pad on left
        ctx.fillStyle = "#111827";
        ctx.strokeStyle = isSleeping ? "rgba(99, 102, 241, 0.2)" : "rgba(148, 163, 184, 0.3)";
        ctx.lineWidth = 1 * s;
        rr(ctx, cx - 106 * s, cy + 4 * s, 30 * s, 20 * s, 3 * s);
        ctx.fill();
        ctx.stroke();
        var padColors = ["#34d399", "#fb7185", "#22d3ee", "#a855f7", "#38bdf8", "#f59e0b"];
        for (var pk = 0; pk < 6; pk++) {
            var pxK = cx - 102 * s + (pk % 3) * 8 * s;
            var pyK = cy + 8 * s + Math.floor(pk / 3) * 7 * s;
            var activeGlow = isSleeping ? 0.14 : (((Math.floor(t * 2.2) + pk) % 6 === 0) ? 0.95 : 0.45);
            ctx.fillStyle = padColors[pk];
            ctx.globalAlpha = activeGlow;
            rr(ctx, pxK, pyK, 6 * s, 4.5 * s, 1 * s);
            ctx.fill();
        }
        ctx.globalAlpha = 1;

        // 2) Coiled Aviator Cable + Mechanical RGB Keyboard (angled 3D perspective)
        ctx.save();
        ctx.strokeStyle = "#334155";
        ctx.lineWidth = 2.0 * s;
        ctx.beginPath();
        ctx.moveTo(cx - 56 * s, cy + 4 * s);
        ctx.quadraticCurveTo(cx - 58 * s, cy - 8 * s, cx - 22 * s, deskTopY + 4 * s);
        ctx.stroke();
        // Coiled segment
        ctx.strokeStyle = "#475569";
        ctx.lineWidth = 2.8 * s;
        for (var coil = 0; coil < 6; coil++) {
            var coilX = cx - 55 * s + coil * 3.6 * s;
            ctx.beginPath();
            ctx.arc(coilX, cy - 4 * s, 1.7 * s, 0, Math.PI * 2);
            ctx.stroke();
        }
        ctx.restore();

        var kbTopY = cy + 4 * s, kbBotY = cy + 30 * s;
        var kbTopHalf = 54 * s, kbBotHalf = 62 * s;
        ctx.fillStyle = "rgba(2, 6, 23, 0.55)";
        ctx.beginPath();
        ctx.moveTo(cx - kbTopHalf - 10 * s, kbTopY + 3 * s);
        ctx.lineTo(cx + kbTopHalf - 10 * s, kbTopY + 3 * s);
        ctx.lineTo(cx + kbBotHalf - 10 * s, kbBotY + 4 * s);
        ctx.lineTo(cx - kbBotHalf - 10 * s, kbBotY + 4 * s);
        ctx.closePath();
        ctx.fill();

        var kbGrad = ctx.createLinearGradient(0, kbTopY, 0, kbBotY);
        kbGrad.addColorStop(0, "#182235");
        kbGrad.addColorStop(1, "#0b1120");
        ctx.fillStyle = kbGrad;
        ctx.strokeStyle = isSleeping ? "rgba(99, 102, 241, 0.18)" : ("rgba(" + themeRgb + ", 0.45)");
        ctx.lineWidth = 1.2 * s;
        ctx.beginPath();
        ctx.moveTo(cx - kbTopHalf - 10 * s, kbTopY);
        ctx.lineTo(cx + kbTopHalf - 10 * s, kbTopY);
        ctx.lineTo(cx + kbBotHalf - 10 * s, kbBotY);
        ctx.lineTo(cx - kbBotHalf - 10 * s, kbBotY);
        ctx.closePath();
        ctx.fill();
        ctx.stroke();

        // 3D Keycap rows with key skirts + subtle RGB underglow
        for (var kr = 0; kr < 4; kr++) {
            var rowFrac = (kr + 0.55) / 4.4;
            var ky = kbTopY + rowFrac * (kbBotY - kbTopY);
            var rowHalf = (kbTopHalf + rowFrac * (kbBotHalf - kbTopHalf)) - 5 * s;
            var keysInRow = 11;
            for (var kc = 0; kc < keysInRow; kc++) {
                var kx = (cx - 10 * s) - rowHalf + (kc / (keysInRow - 1)) * (rowHalf * 1.88);
                var waveHit = !isSleeping && (
                    isGaming
                        ? (kc >= 1 && kc <= 3 && kr >= 1 && kr <= 2)
                        : Math.sin(t * 4.5 - kc * 0.55 - kr * 0.6) > 0.78
                );
                // Key skirt / RGB underglow
                ctx.fillStyle = isSleeping
                    ? "rgba(30, 41, 59, 0.28)"
                    : (waveHit ? (isGaming ? "rgba(168, 85, 247, 0.85)" : "rgba(" + themeRgb + ", 0.82)") : "rgba(30, 41, 59, 0.7)");
                ctx.fillRect(kx - 0.5 * s, ky + 0.8 * s, 6.2 * s, 3.2 * s);
                // Keycap top surface
                ctx.fillStyle = isSleeping
                    ? "rgba(71, 85, 105, 0.22)"
                    : (waveHit ? (isGaming ? "rgba(216, 180, 254, 0.9)" : "rgba(165, 243, 252, 0.85)") : "rgba(148, 163, 184, 0.34)");
                ctx.fillRect(kx, ky, 5.2 * s, 2.5 * s);
            }
        }

        // 3) Ergonomic Wireless Mouse + Scroll Wheel + Contact Shadow
        var mouseMoveX = isSleeping ? 0 : (isGaming ? Math.sin(t * 3.1) * 9 * s : (Math.sin(t * 1.85) * 7 * s + Math.cos(t * 0.9) * 3 * s));
        var mouseMoveY = isSleeping ? 0 : (isGaming ? Math.cos(t * 2.4) * 5 * s : (Math.cos(t * 1.4) * 3.5 * s));
        var msX = cx + 82 * s + mouseMoveX;
        var msY = cy + 16 * s + mouseMoveY;
        ctx.fillStyle = "rgba(2, 6, 23, 0.52)";
        ctx.beginPath();
        ctx.ellipse(msX + 1 * s, msY + 2.5 * s, 10 * s, 14.5 * s, -0.08, 0, Math.PI * 2);
        ctx.fill();
        var msGrad = ctx.createRadialGradient(msX - 2 * s, msY - 4 * s, 1 * s, msX, msY, 15 * s);
        msGrad.addColorStop(0, "#334155");
        msGrad.addColorStop(0.6, "#162033");
        msGrad.addColorStop(1, "#090f1d");
        ctx.fillStyle = msGrad;
        ctx.strokeStyle = isSleeping ? "rgba(99, 102, 241, 0.25)" : "rgba(34, 211, 238, 0.58)";
        ctx.lineWidth = 1.1 * s;
        ctx.beginPath();
        ctx.ellipse(msX, msY, 9.5 * s, 14 * s, -0.08, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
        ctx.fillStyle = isSleeping ? "#475569" : "#22d3ee";
        ctx.fillRect(msX - 1 * s, msY - 7.5 * s, 2 * s, 4.2 * s);

        // 4) Obsidian Ashtray + Joint (unlit/extinguished cleanly at bedtime)
        restingEmberPos = drawAshtrayAndJoint(ctx, ashX, ashY, s, smokeInHand, propState.puffIntensity, !isSleeping);

        // 5) Hennessy Cognac Bottle & Rocks Glass (drains over 1h, refills next hour)
        if (!bottleInHand) {
            drawHennessyBottle(ctx, hennyBottleX, hennyBottleY, 0, s, propState.bottleFill);
        }
        if (!glassInHand) {
            drawHennessyGlass(ctx, hennyGlassX, hennyGlassY, 0, s, propState.glassLevel, true, propState.pourIntensity);
        }

        // 6) Upright Phone Dock on far right corner with live mini-chart bars
        ctx.fillStyle = "rgba(2, 6, 23, 0.5)";
        rr(ctx, cx + 155 * s, cy + 6 * s, 18 * s, 28 * s, 3 * s);
        ctx.fill();
        ctx.fillStyle = "#0b1220";
        ctx.strokeStyle = isSleeping ? "rgba(99, 102, 241, 0.25)" : "rgba(56, 189, 248, 0.45)";
        ctx.lineWidth = 1.2 * s;
        rr(ctx, cx + 154 * s, cy + 4 * s, 18 * s, 28 * s, 3 * s);
        ctx.fill();
        ctx.stroke();
        ctx.fillStyle = isSleeping ? "#050914" : "#071121";
        rr(ctx, cx + 156.2 * s, cy + 6.8 * s, 13.6 * s, 22 * s, 1.5 * s);
        ctx.fill();
        if (!isSleeping) {
            for (var pb = 0; pb < 4; pb++) {
                var pbh = (4 + 6 * Math.abs(Math.sin(t * 1.9 + pb * 1.2))) * s;
                ctx.fillStyle = netPnl >= 0 ? "rgba(52, 211, 153, 0.8)" : "rgba(251, 113, 133, 0.8)";
                ctx.fillRect(cx + (157.8 + pb * 2.8) * s, cy + 25 * s - pbh, 1.8 * s, pbh);
            }
        }

        // --- F. TRADER AT DESK (SLIGHTLY OVERHEAD VIEW FROM BEHIND) ---
        var breath = Math.sin(t * (isSleeping ? 0.95 : 1.85)) * (isSleeping ? 1.8 : 1.5) * s;
        var postureOffsetY = isSleeping ? -12 * s : (isGaming ? 3.5 * s : (isResearch ? -2.5 * s : 0));
        var headTurn = isSleeping
            ? 0.28
            : (isGaming
                ? (0.14 + Math.sin(t * 0.55) * 0.22 - propState.smokeToMouth * 0.14 + propState.sipToMouth * 0.14)
                : (Math.sin(t * (isResearch ? 0.95 : 0.72)) * 0.28 - propState.smokeToMouth * 0.14 + propState.sipToMouth * 0.14));
        var headBob = isSleeping ? Math.sin(t * 0.95) * 0.9 * s : Math.sin(t * 1.44) * 1.1 * s;
        var leftTap = isSleeping ? 0 : Math.max(0, Math.sin(t * (isGaming ? 7.2 : 5.2))) * 3.2 * s;
        var animHx = isSleeping ? (cx - 2 * s) : (cx + headTurn * 12 * s);
        var animHy = cy + 20 * s + postureOffsetY + headBob;
        var lhRestX = isSleeping ? (cx - 16 * s) : ((isGaming ? cx - 46 * s : cx - 34 * s));
        var lhRestY = isSleeping ? (cy + 13 * s) : (cy + 19 * s + leftTap * 0.45);
        var lhTrayX = ashX + 10 * s, lhTrayY = ashY - 1 * s;
        var lhMouthX = animHx - 23 * s, lhMouthY = animHy + 4 * s;
        var lhStage1X = lhRestX + (lhTrayX - lhRestX) * propState.smokeReach;
        var lhStage1Y = lhRestY + (lhTrayY - lhRestY) * propState.smokeReach;
        var lhX = lhStage1X + (lhMouthX - lhStage1X) * propState.smokeToMouth;
        var lhY = lhStage1Y + (lhMouthY - lhStage1Y) * propState.smokeToMouth;

        var rhX = isSleeping ? (cx + 15 * s) : msX;
        var rhY = isSleeping ? (cy + 15 * s) : (msY - 1 * s);
        var pourBottleX = hennyBottleX, pourBottleY = hennyBottleY;
        var bottleTiltRad = 0;
        if (propState.sipReach > 0) {
            var rhGlassX = hennyGlassX + 1 * s, rhGlassY = hennyGlassY - 7 * s;
            var rhMouthX = animHx + 23 * s, rhMouthY = animHy + 4 * s;
            var rhS1X = rhX + (rhGlassX - rhX) * propState.sipReach;
            var rhS1Y = rhY + (rhGlassY - rhY) * propState.sipReach;
            rhX = rhS1X + (rhMouthX - rhS1X) * propState.sipToMouth;
            rhY = rhS1Y + (rhMouthY - rhS1Y) * propState.sipToMouth;
        } else if (propState.refillActive && propState.refillLift > 0) {
            var pourTargetX = cx + 101.3 * s;
            var pourTargetY = hennyGlassY - 34 * s;
            pourBottleX = hennyBottleX + (pourTargetX - hennyBottleX) * propState.refillLift;
            pourBottleY = hennyBottleY + (pourTargetY - hennyBottleY) * propState.refillLift;
            bottleTiltRad = 1.92 * propState.bottleTilt;
            var gripShiftX = -12 * s * Math.sin(bottleTiltRad);
            var gripShiftY = 12 * s * Math.cos(bottleTiltRad);
            var rhGripX = pourBottleX - gripShiftX;
            var rhGripY = pourBottleY - gripShiftY;
            rhX = rhX + (rhGripX - rhX) * propState.refillLift;
            rhY = rhY + (rhGripY - rhY) * propState.refillLift;
        }

        // 1) Sport 5-Star Swivel Casters + 4D Gaming Chair Armrests
        ctx.save();
        ctx.strokeStyle = "#1e293b";
        ctx.lineWidth = 5 * s;
        ctx.lineCap = "round";
        ctx.beginPath();
        ctx.moveTo(cx - 26 * s, cy + 114 * s);
        ctx.lineTo(cx - 56 * s, cy + 128 * s);
        ctx.moveTo(cx + 26 * s, cy + 114 * s);
        ctx.lineTo(cx + 56 * s, cy + 128 * s);
        ctx.stroke();
        // Caster wheel caps
        ctx.fillStyle = "#38bdf8";
        ctx.beginPath();
        ctx.arc(cx - 57 * s, cy + 129 * s, 2.4 * s, 0, Math.PI * 2);
        ctx.arc(cx + 57 * s, cy + 129 * s, 2.4 * s, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();

        // 4D Angled Padded Gaming Armrests
        ctx.fillStyle = "#090f1d";
        ctx.strokeStyle = "rgba(" + themeRgb + ", 0.45)";
        ctx.lineWidth = 1.3 * s;
        rr(ctx, cx - 75 * s, cy + 48 * s, 15 * s, 42 * s, 5 * s);
        ctx.fill();
        ctx.stroke();
        rr(ctx, cx + 60 * s, cy + 48 * s, 15 * s, 42 * s, 5 * s);
        ctx.fill();
        ctx.stroke();
        // Armrest cyan pad trim
        ctx.fillStyle = "rgba(" + themeRgb + ", 0.35)";
        ctx.fillRect(cx - 72 * s, cy + 54 * s, 2.2 * s, 26 * s);
        ctx.fillRect(cx + 70 * s, cy + 54 * s, 2.2 * s, 26 * s);

        // 2) Articulated 2-Segment Arms & 5-Fingered Cyber-Trader Hands
        var lElbowX = cx - 64 * s - propState.smokeReach * 14 * s;
        var lElbowY = cy + 48 * s - propState.smokeToMouth * 10 * s;
        var lPose = isSleeping ? "SLEEP" : (smokeInHand ? "HOLD_JOINT" : "KEYBOARD");
        drawBotArm(ctx, cx - 50 * s, cy + 50 * s, lElbowX, lElbowY, lhX, lhY + 5 * s, s, themeRgb, isSleeping);
        drawBotHand(ctx, lhX, lhY, 0.14 - propState.smokeToMouth * 0.32, s, true, lPose, themeRgb, isSleeping, t);

        var rElbowX = cx + 68 * s + (propState.sipReach + propState.refillLift) * 14 * s;
        var rElbowY = cy + 48 * s - propState.sipToMouth * 12 * s;
        var rPose = isSleeping ? "SLEEP" : (bottleInHand ? "HOLD_BOTTLE" : (glassInHand ? "HOLD_GLASS" : "MOUSE"));
        drawBotArm(ctx, cx + 50 * s, cy + 50 * s, rElbowX, rElbowY, rhX, rhY + 6 * s, s, themeRgb, isSleeping);
        drawBotHand(ctx, rhX, rhY, -0.10 + propState.sipToMouth * 0.25, s, false, rPose, themeRgb, isSleeping, t);

        // 3) Pro Racing / Gaming Chair (Contoured Bucket Wings + Headrest + Stitched Piping)
        ctx.save();
        var wingGrad = ctx.createLinearGradient(0, cy + 24 * s, 0, h);
        wingGrad.addColorStop(0, "#1f2c47");
        wingGrad.addColorStop(0.5, "#0f172a");
        wingGrad.addColorStop(1, "#060912");
        ctx.fillStyle = wingGrad;
        ctx.strokeStyle = "rgba(" + themeRgb + ", 0.72)";
        ctx.lineWidth = 1.8 * s;
        ctx.beginPath();
        ctx.moveTo(cx - 28 * s, cy + 25 * s);
        ctx.quadraticCurveTo(cx, cy + 20 * s, cx + 28 * s, cy + 25 * s);
        ctx.quadraticCurveTo(cx + 64 * s, cy + 31 * s, cx + 68 * s, cy + 56 * s);
        ctx.quadraticCurveTo(cx + 52 * s, cy + 82 * s, cx + 62 * s, cy + 116 * s);
        ctx.lineTo(cx + 58 * s, h + 6 * s);
        ctx.lineTo(cx - 58 * s, h + 6 * s);
        ctx.lineTo(cx - 62 * s, cy + 116 * s);
        ctx.quadraticCurveTo(cx - 52 * s, cy + 82 * s, cx - 68 * s, cy + 56 * s);
        ctx.quadraticCurveTo(cx - 64 * s, cy + 31 * s, cx - 28 * s, cy + 25 * s);
        ctx.closePath();
        ctx.fill();
        ctx.stroke();

        // Inner center perforated alcantara panel
        ctx.fillStyle = "rgba(7, 11, 22, 0.84)";
        ctx.beginPath();
        ctx.moveTo(cx - 24 * s, cy + 44 * s);
        ctx.lineTo(cx + 24 * s, cy + 44 * s);
        ctx.lineTo(cx + 38 * s, h + 4 * s);
        ctx.lineTo(cx - 38 * s, h + 4 * s);
        ctx.closePath();
        ctx.fill();

        // Contoured Headrest Cushion
        ctx.fillStyle = "#162036";
        ctx.strokeStyle = "rgba(148, 163, 184, 0.25)";
        ctx.lineWidth = 1.0 * s;
        rr(ctx, cx - 22 * s, cy + 25 * s, 44 * s, 12 * s, 4 * s);
        ctx.fill();
        ctx.stroke();

        // Signature Twin Racing Stripes along inner bucket bolsters
        ctx.strokeStyle = "rgba(" + themeRgb + ", 0.85)";
        ctx.lineWidth = 2.4 * s;
        ctx.beginPath();
        ctx.moveTo(cx - 46 * s, cy + 42 * s);
        ctx.quadraticCurveTo(cx - 38 * s, cy + 78 * s, cx - 44 * s, h);
        ctx.moveTo(cx + 46 * s, cy + 42 * s);
        ctx.quadraticCurveTo(cx + 38 * s, cy + 78 * s, cx + 44 * s, h);
        ctx.stroke();

        // Twin Gaming Chair Harness Pass-Through Eyelets
        ctx.fillStyle = "#040812";
        ctx.strokeStyle = "rgba(203, 213, 225, 0.72)";
        ctx.lineWidth = 1.4 * s;
        rr(ctx, cx - 48 * s, cy + 36 * s, 14 * s, 6.5 * s, 2.5 * s);
        ctx.fill();
        ctx.stroke();
        rr(ctx, cx + 34 * s, cy + 36 * s, 14 * s, 6.5 * s, 2.5 * s);
        ctx.fill();
        ctx.stroke();

        // Lumbar Support Pillow Cushion
        ctx.fillStyle = "#162036";
        ctx.strokeStyle = "rgba(" + themeRgb + ", 0.38)";
        ctx.lineWidth = 1.2 * s;
        rr(ctx, cx - 32 * s, cy + 76 * s, 64 * s, 18 * s, 6 * s);
        ctx.fill();
        ctx.stroke();
        ctx.restore();

        // 4) Human Trader Relaxed Streetwear Hoodie & Natural Shoulders

        ctx.save();

        // Contact shadow on chair backrest

        ctx.fillStyle = "rgba(2, 6, 23, 0.55)";

        ctx.beginPath();

        ctx.ellipse(cx, cy + 56 * s, 56 * s, 22 * s, 0, 0, Math.PI * 2);

        ctx.fill();



        var torsoGrad = ctx.createLinearGradient(0, cy + 28 * s, 0, cy + 92 * s);

        torsoGrad.addColorStop(0, "#293548");

        torsoGrad.addColorStop(0.45, "#1b2434");

        torsoGrad.addColorStop(1, "#0f1522");

        ctx.fillStyle = torsoGrad;

        ctx.beginPath();

        ctx.moveTo(cx - 56 * s - breath, cy + 62 * s);

        ctx.quadraticCurveTo(cx - 50 * s, cy + 33 * s, cx, cy + 31 * s - breath * 0.4);

        ctx.quadraticCurveTo(cx + 50 * s, cy + 33 * s, cx + 56 * s + breath, cy + 62 * s);

        ctx.quadraticCurveTo(cx, cy + 75 * s, cx - 56 * s - breath, cy + 62 * s);

        ctx.closePath();

        ctx.fill();



        // Screen rim light across top of shoulders & trapezius

        ctx.strokeStyle = "rgba(" + themeRgb + ", " + (isSleeping ? "0.22" : "0.68") + ")";

        ctx.lineWidth = 1.9 * s;

        ctx.beginPath();

        ctx.moveTo(cx - 48 * s, cy + 43 * s);

        ctx.quadraticCurveTo(cx, cy + 29 * s, cx + 48 * s, cy + 43 * s);

        ctx.stroke();



        // Subtle hoodie upper-back fabric drape lines

        ctx.strokeStyle = "rgba(148, 163, 184, 0.14)";

        ctx.lineWidth = 1.1 * s;

        ctx.beginPath();

        ctx.moveTo(cx - 34 * s, cy + 48 * s);

        ctx.quadraticCurveTo(cx - 16 * s, cy + 56 * s, cx - 6 * s, cy + 64 * s);

        ctx.moveTo(cx + 34 * s, cy + 48 * s);

        ctx.quadraticCurveTo(cx + 16 * s, cy + 56 * s, cx + 6 * s, cy + 64 * s);

        ctx.stroke();



        // Relaxed Hoodie Hood resting naturally behind neck & upper back

        var hoodGrad = ctx.createLinearGradient(0, cy + 28 * s, 0, cy + 54 * s);

        hoodGrad.addColorStop(0, "#243044");

        hoodGrad.addColorStop(1, "#131b29");

        ctx.fillStyle = hoodGrad;

        ctx.strokeStyle = "rgba(148, 163, 184, 0.22)";

        ctx.lineWidth = 1.0 * s;

        ctx.beginPath();

        ctx.moveTo(cx - 21 * s, cy + 36 * s);

        ctx.quadraticCurveTo(cx, cy + 28 * s, cx + 21 * s, cy + 36 * s);

        ctx.quadraticCurveTo(cx + 26 * s, cy + 47 * s, cx + 15 * s, cy + 54 * s);

        ctx.quadraticCurveTo(cx, cy + 59 * s, cx - 15 * s, cy + 54 * s);

        ctx.quadraticCurveTo(cx - 26 * s, cy + 47 * s, cx - 21 * s, cy + 36 * s);

        ctx.closePath();

        ctx.fill();

        ctx.stroke();



        // Inner hood fold shadow

        ctx.strokeStyle = "rgba(2, 6, 23, 0.55)";

        ctx.lineWidth = 1.3 * s;

        ctx.beginPath();

        ctx.moveTo(cx - 15 * s, cy + 40 * s);

        ctx.quadraticCurveTo(cx, cy + 46 * s, cx + 15 * s, cy + 40 * s);

        ctx.stroke();

        ctx.restore();



        // 5) Sculpted 3D Cyber-Trader Head + Studio Headset
        drawBotHead(ctx, animHx, animHy, headTurn, s, themeRgb, isSleeping, t);

        // Animated floating "Z z z" bubbles above bot while sleeping
        if (isSleeping) {
            ctx.save();
            var zSizes = [7.5, 10, 12.5];
            var zChars = ["z", "Z", "Z"];
            for (var zi = 0; zi < 3; zi++) {
                var zProg = ((t * 0.35 + zi * 0.33) % 1);
                var zx = animHx + (12 + zProg * 22 + Math.sin(t * 2 + zi) * 3) * s;
                var zy = animHy - (16 + zProg * 36) * s;
                var za = Math.sin(zProg * Math.PI) * 0.85;
                ctx.fillStyle = "rgba(199, 210, 254, " + za.toFixed(2) + ")";
                ctx.font = "bold " + Math.max(6, Math.round(zSizes[zi] * s)) + "px monospace";
                ctx.fillText(zChars[zi], zx, zy);
            }
            ctx.restore();
        }

        // Foreground Held Props, Hourly Hennessy Refill Pour, Joint Smoke & Exhale Plume
        var activeEmberPos = restingEmberPos;
        if (smokeInHand) {
            activeEmberPos = drawJointItem(ctx, lhX - 1 * s, lhY - 2 * s, -2.52 + propState.smokeToMouth * 0.42, s, propState.puffIntensity);
        }
        if (activeEmberPos) {
            drawSmokeWisps(ctx, activeEmberPos.emberX, activeEmberPos.emberY, s, t, dt, propState.puffIntensity);
        }
        if (glassInHand) {
            drawHennessyGlass(ctx, rhX - 1 * s, rhY + 6 * s, -0.30 * propState.sipToMouth, s, propState.glassLevel, false, 0);
        }
        if (bottleInHand) {
            if (propState.pourIntensity > 0.05) {
                var spoutX = pourBottleX + 38 * s * Math.sin(bottleTiltRad);
                var spoutY = pourBottleY - 38 * s * Math.cos(bottleTiltRad);
                var surfaceY = hennyGlassY - (3 + propState.glassLevel * 11.8) * s;
                ctx.save();
                var streamGrad = ctx.createLinearGradient(spoutX, spoutY, hennyGlassX, surfaceY);
                streamGrad.addColorStop(0, "rgba(251, 191, 36, " + (0.85 * propState.pourIntensity).toFixed(2) + ")");
                streamGrad.addColorStop(1, "rgba(217, 119, 6, " + (0.95 * propState.pourIntensity).toFixed(2) + ")");
                ctx.strokeStyle = streamGrad;
                ctx.lineWidth = (1.6 + propState.pourIntensity * 0.9) * s;
                ctx.lineCap = "round";
                ctx.beginPath();
                ctx.moveTo(spoutX, spoutY);
                ctx.quadraticCurveTo((spoutX + hennyGlassX) * 0.5 + 1.5 * s, (spoutY + surfaceY) * 0.5, hennyGlassX, surfaceY);
                ctx.stroke();
                ctx.restore();
            }
            drawHennessyBottle(ctx, pourBottleX, pourBottleY, bottleTiltRad, s, propState.bottleFill);
        }
        if (propState.exhaleAge >= 0) {
            for (var exi = 0; exi < 7; exi++) {
                var pAge = propState.exhaleAge * 1.45 - exi * 0.075;
                if (pAge <= 0 || pAge >= 1) continue;
                var exX = animHx - 12 * s - pAge * 26 * s + Math.sin(t * 2.1 + exi * 1.3) * 4.5 * s;
                var exY = animHy - 2 * s - pAge * 52 * s;
                var exR = (5.0 + pAge * 15.0) * s;
                var exA = Math.sin(pAge * Math.PI) * 0.26;
                var exGrad = ctx.createRadialGradient(exX, exY, 0, exX, exY, exR);
                exGrad.addColorStop(0, "rgba(226, 232, 240, " + exA.toFixed(3) + ")");
                exGrad.addColorStop(0.55, "rgba(203, 213, 225, " + (exA * 0.4).toFixed(3) + ")");
                exGrad.addColorStop(1, "rgba(203, 213, 225, 0)");
                ctx.fillStyle = exGrad;
                ctx.beginPath();
                ctx.arc(exX, exY, exR, 0, Math.PI * 2);
                ctx.fill();
            }
        }

        // --- G. AMBIENT PARTICLES & INTERACTIVE SCAN RIPPLE ---
        for (var pi = 0; pi < particles.length; pi++) {
            var pt = particles[pi];
            pt.y -= pt.vy * dt * 2.2;
            if (pt.y < 0.08) {
                pt.y = 0.85;
                pt.x = Math.random();
            }
            var pxPos = pt.x * w;
            var pyPos = pt.y * h;
            ctx.fillStyle = (hasPos && netPnl > 0 && pi % 3 === 0)
                ? "rgba(52, 211, 153, " + pt.alpha + ")"
                : "rgba(34, 211, 238, " + (pt.alpha * 0.65) + ")";
            ctx.beginPath();
            ctx.arc(pxPos, pyPos, pt.r * s * 0.8, 0, Math.PI * 2);
            ctx.fill();
        }

        if (pulseTimer > 0) {
            var prog = 1 - Math.min(1, pulseTimer / 1.1);
            ctx.save();
            ctx.strokeStyle = pulseColor;
            ctx.globalAlpha = (1 - prog) * 0.65;
            ctx.lineWidth = 2.4 * s;
            ctx.beginPath();
            ctx.arc(cx, cy - 10 * s, prog * 230 * s, 0, Math.PI * 2);
            ctx.stroke();
            if (pulseLabel) {
                ctx.fillStyle = pulseColor;
                ctx.globalAlpha = Math.max(0, 1 - prog * 1.2);
                ctx.font = "bold " + Math.max(9, Math.round(10 * s)) + "px monospace";
                ctx.textAlign = "center";
                ctx.fillText(pulseLabel, cx, cy - 38 * s - prog * 18 * s);
            }
            ctx.restore();
        }
    }

    function loop(ts) {
        rafId = requestAnimationFrame(loop);
        if (!isSceneVisible()) {
            lastTs = ts;
            return;
        }
        var dt = lastTs ? Math.min(0.05, (ts - lastTs) / 1000) : 0.016;
        lastTs = ts;
        var t = ts / 1000;
        if (pulseTimer > 0) pulseTimer = Math.max(0, pulseTimer - dt);

        var sched = computeDeskSchedule(t, Date.now());
        if (state.lastActivity !== sched.activity) {
            state.lastActivity = sched.activity;
            var camEl = document.getElementById("inv-daytrade-desk-cam-status");
            if (camEl && state.positions.length === 0) {
                camEl.textContent = sched.camStatus;
            }
            var sesEl = document.getElementById("inv-daytrade-market-session");
            if (sesEl && sched.marketClosed) {
                sesEl.textContent = sched.sessionLabel;
            }
            if (window.cachedInvestmentsPortfolio && state.positions.length === 0 && typeof renderInvestmentsDaytradePositions === "function") {
                renderInvestmentsDaytradePositions(window.cachedInvestmentsPortfolio);
            }
        }

        drawWallScreen(t, sched);
        drawTraderDesk(t, dt, sched);
    }

    function ensureRunning() {
        if (!candles.length) initSimulation();
        if (!rafId) {
            rafId = requestAnimationFrame(loop);
        }
    }

    function triggerPulse(color, label) {
        pulseColor = color || "#22d3ee";
        pulseLabel = label || "SCAN PULSE";
        pulseTimer = 1.1;
    }

    function updateData(next) {
        if (!next) return;
        if (Array.isArray(next.positions)) state.positions = next.positions;
        if (Array.isArray(next.scannerItems)) state.scannerItems = next.scannerItems;
        if (next.buyingPower != null) state.buyingPower = Number(next.buyingPower) || 0;
        if (next.realizedPnl != null) state.realizedPnl = Number(next.realizedPnl) || 0;
        if (next.unrealizedPnl != null) state.unrealizedPnl = Number(next.unrealizedPnl) || 0;
        if (next.scannerCount != null) state.scannerCount = Number(next.scannerCount) || 0;
        if (next.session) state.session = next.session;
        if (next.breadth) state.breadth = next.breadth;
        if (next.marketStats) state.marketStats = next.marketStats;
    }

    return {
        state: state,
        resize: resize,
        ensureRunning: ensureRunning,
        triggerPulse: triggerPulse,
        updateData: updateData,
        setPropPreview: function(opts) {
            propPreview = opts || null;
            state.lastActivity = null;
            if (window.cachedInvestmentsPortfolio && typeof renderInvestmentsDaytradePositions === "function") {
                renderInvestmentsDaytradePositions(window.cachedInvestmentsPortfolio);
            }
        },
        getPropState: function() {
            var now = Date.now();
            var sched = computeDeskSchedule(performance.now() * 0.001, now);
            return computePropBehavior(performance.now() * 0.001, now, sched);
        },
        getSchedule: function() {
            return computeDeskSchedule(performance.now() * 0.001, Date.now());
        }
    };
})();

async function _syncInitialDaytradeConfig() {
    var tok = _dtGetToken();
    if (!tok) return;
    try {
        var res = await fetch("/api/engine/investments/config", {
            headers: { "Authorization": "Bearer " + tok }
        });
        if (!res.ok) return;
        var cfg = await res.json();
        if (window._dtUserToggledAutotrade) return;
        if (cfg && typeof cfg.investments_daytrade_autotrade_enabled !== "undefined") {
            syncDaytradeAutotradeUI(!!cfg.investments_daytrade_autotrade_enabled);
        }
    } catch (e) {
        /* ignore transient init error */
    }
}

// ==================== INITIALIZATION & BINDINGS ====================
function _initDaytradeDualDesk() {
    _syncInitialDaytradeConfig();
    var deskCanvas = document.getElementById("daytradeTraderDeskCanvas");
    if (deskCanvas && !deskCanvas._dtBound) {
        deskCanvas._dtBound = true;
        deskCanvas.addEventListener("click", function() {
            if (window.DaytradeDeskScene) {
                window.DaytradeDeskScene.triggerPulse("#22d3ee", "SYNCING TAPE...");
            }
            if (typeof fetchInvestmentsDaytradeScanner === "function") fetchInvestmentsDaytradeScanner();
            if (typeof fetchInvestmentsPortfolio === "function") fetchInvestmentsPortfolio();
        });
    }

    var stageEl = document.getElementById("inv-daytrade-stage");
    if (stageEl && typeof ResizeObserver !== "undefined" && !stageEl._dtResizeObserved) {
        stageEl._dtResizeObserved = true;
        var ro = new ResizeObserver(function() {
            if (window.DaytradeDeskScene) {
                window.DaytradeDeskScene.resize();
                window.DaytradeDeskScene.ensureRunning();
            }
        });
        ro.observe(stageEl);
    }

    if (!window._dtWindowResizeBound) {
        window._dtWindowResizeBound = true;
        window.addEventListener("resize", function() {
            if (window.DaytradeDeskScene) window.DaytradeDeskScene.resize();
        });
    }

    // Day trade decommissioned: enforce pure dividend desk
    switchInvestmentsSubDesk("DIVIDEND");
}

if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", _initDaytradeDualDesk);
} else {
    _initDaytradeDualDesk();
}


// ==================== DAY TRADER BOTTOM SLIDE MENU (THIS TAB ONLY) ====================
window.daytradeDrawerActiveTab = "ACTIVE";

function toggleDaytradeBottomDrawer(e) {
    if (e) {
        try { e.preventDefault(); e.stopPropagation(); } catch (_) {}
    }
    var drawer = document.getElementById("daytrade-bottom-drawer");
    if (!drawer) return;
    drawer.classList.toggle("collapsed");
    var isCollapsed = drawer.classList.contains("collapsed");
    var toggleLabel = document.getElementById("daytrade-drawer-toggle-icon");
    if (toggleLabel) {
        toggleLabel.textContent = isCollapsed ? "▲ Slide Up" : "▼ Slide Down";
    }
}

function switchDaytradeDrawerTab(tab) {
    window.daytradeDrawerActiveTab = tab === "HISTORY" ? "HISTORY" : "ACTIVE";
    var activeList = document.getElementById("daytrade-drawer-active-list");
    var histList = document.getElementById("daytrade-drawer-history-list");
    var btnActive = document.getElementById("dtd-tab-btn-active");
    var btnHist = document.getElementById("dtd-tab-btn-history");

    if (window.daytradeDrawerActiveTab === "HISTORY") {
        if (activeList) activeList.classList.add("hidden");
        if (histList) histList.classList.remove("hidden");
        if (btnHist) btnHist.className = "px-2 py-0.5 rounded font-black uppercase tracking-wider bg-cyan-500/25 text-cyan-300 border border-cyan-500/40 cursor-pointer";
        if (btnActive) btnActive.className = "px-2 py-0.5 rounded font-bold uppercase tracking-wider text-gray-400 hover:text-white cursor-pointer";
    } else {
        if (histList) histList.classList.add("hidden");
        if (activeList) activeList.classList.remove("hidden");
        if (btnActive) btnActive.className = "px-2 py-0.5 rounded font-black uppercase tracking-wider bg-cyan-500/25 text-cyan-300 border border-cyan-500/40 cursor-pointer";
        if (btnHist) btnHist.className = "px-2 py-0.5 rounded font-bold uppercase tracking-wider text-gray-400 hover:text-white cursor-pointer";
    }
}

function _isItemDaytrade(t) {
    return window._isItemDaytrade(t);
}
window._isItemDaytrade = function(t) {
    if (!t) return false;
    var meta = t.metadata;
    if (typeof meta === "string") {
        try { meta = JSON.parse(meta); } catch (_) { meta = {}; }
    }
    if (!meta || typeof meta !== "object") meta = {};
    var st = String(t.trading_style || "").toUpperCase();
    var sd = String(meta.sub_desk || "").toUpperCase();
    var r = String(t.reason || "").toUpperCase();
    if (st === "DAYTRADE" || st === "INTRADAY_AGENTIC" || st === "DAYTRADING" || st === "SCALP") return true;
    if (sd === "DAYTRADE") return true;
    if (r.indexOf("DAYTRADE") !== -1 || r.indexOf("INTRADAY") !== -1) return true;
    return false;
}

function renderDaytradeBottomDrawerTrades(data) {
    if (typeof window.renderTradesContainer === 'function') {
        window._lastTradesContainerKey = null;
        window.renderTradesContainer(window.lastDashboardStats);
    }
    var safeData = data || window.cachedInvestmentsPortfolio || {};
    var openTrades = Array.isArray(safeData.daytrade_positions) ? safeData.daytrade_positions : [];
    var allOrders = Array.isArray(safeData.recent_orders) ? safeData.recent_orders : (window.cachedInvestmentsOrders || []);
    var dtOrders = allOrders.filter(_isItemDaytrade);
    var closedTrades = dtOrders.filter(function(o) {
        var st = String(o.status || "").toUpperCase();
        return st === "CLOSED" || st === "WIN" || st === "LOSS" || st === "EXPIRED";
    });

    // Update Badges & Counts
    var badge = document.getElementById("daytrade-drawer-badge");
    var cntActive = document.getElementById("dtd-count-active");
    var cntHist = document.getElementById("dtd-count-history");
    if (cntActive) cntActive.textContent = openTrades.length;
    if (cntHist) cntHist.textContent = closedTrades.length;
    if (badge) {
        var total = openTrades.length + closedTrades.length;
        badge.textContent = openTrades.length > 0
            ? (openTrades.length + " Active DayTrade" + (openTrades.length === 1 ? "" : "s"))
            : (total + " DayTrade" + (total === 1 ? "" : "s"));
        badge.className = "px-2 py-0.5 rounded-full text-[9px] font-mono font-bold " + (
            openTrades.length > 0
                ? "bg-emerald-500/20 text-emerald-300 border border-emerald-500/35"
                : "bg-cyan-500/15 text-cyan-300 border border-cyan-500/30"
        );
    }

    var activeList = document.getElementById("daytrade-drawer-active-list");
    var histList = document.getElementById("daytrade-drawer-history-list");

    // Render Active Trades
    if (activeList) {
        if (openTrades.length === 0) {
            activeList.innerHTML = '<div class="text-center py-6 text-xs text-gray-500 font-mono bg-black/35 rounded-xl border border-white/5">' +
                '<span class="text-cyan-400 font-bold block mb-1">⚡ Flat Account · Scanning Day Trades</span>' +
                '<span>No open day trades right now. Setups will execute when scanned or triggered above.</span>' +
                '</div>';
        } else {
            activeList.innerHTML = openTrades.map(function(p) {
                var sym = String(p.symbol || p.ticker || "STOCK").toUpperCase();
                var vehicle = String(p.vehicle || "STOCK").toUpperCase();
                var side = String(p.side || "BUY").toUpperCase();
                var entry = Number(p.entry_price != null ? p.entry_price : (p.avg_entry_price || 0));
                var cur = Number(p.current_price != null ? p.current_price : entry);
                var count = Number(p.count != null ? p.count : (p.quantity || 1));
                var pnl = Number(p.pnl_dollars != null ? p.pnl_dollars : (p.unrealized_pnl || 0));
                var pnlPct = Number(p.pnl_pct != null ? p.pnl_pct : (p.unrealized_pnl_pct || 0));
                var isWin = pnl >= 0;
                var pnlColor = isWin ? "text-emerald-400" : "text-rose-400";
                var pnlSign = isWin ? "+" : "";
                var closeArgId = (p.id != null) ? ("'" + String(p.id).replace(/'/g, "") + "'") : "null";
                var qtyLabel = vehicle === "OPTION" ? (count + " ct") : (count.toFixed(count % 1 === 0 ? 0 : 2) + " sh");

                return '<div class="p-2.5 rounded-xl bg-black/60 border border-white/10 hover:border-cyan-500/40 transition-all flex items-center justify-between gap-2.5 shadow-sm">' +
                    '<div class="flex items-center gap-2.5 min-w-0 flex-1 cursor-pointer" onclick="openTradeDetailsModal(\'" + (p.id || "") + "\')">' +
                        '<div class="w-9 h-9 rounded-lg ' + (isWin ? "bg-emerald-500/15 border-emerald-500/35 text-emerald-300" : "bg-rose-500/15 border-rose-500/35 text-rose-300") + ' border flex items-center justify-center font-black text-xs font-mono shrink-0">' +
                            sym.slice(0, 4) +
                        '</div>' +
                        '<div class="min-w-0 flex-1">' +
                            '<div class="flex items-center gap-1.5 flex-wrap">' +
                                '<span class="font-black text-sm text-white font-mono">' + sym + '</span>' +
                                '<span class="text-[8.5px] px-1.5 py-0.2 rounded font-mono font-bold bg-cyan-500/15 text-cyan-300 border border-cyan-500/30">' + vehicle + '</span>' +
                                '<span class="text-[8.5px] px-1 py-0.2 rounded font-mono font-bold ' + (side === "SELL" ? "bg-rose-500/15 text-rose-300" : "bg-emerald-500/15 text-emerald-300") + '">' + side + '</span>' +
                                '<span class="text-[9.5px] font-mono text-gray-400">' + qtyLabel + ' @ $' + entry.toFixed(2) + '</span>' +
                            '</div>' +
                            '<div class="text-[10px] font-mono text-gray-400 mt-0.5 flex items-center gap-2">' +
                                '<span>Mark: <b class="text-white">$' + cur.toFixed(2) + '</b></span>' +
                                (p.tp_price ? '<span class="text-emerald-400/90 text-[9px]">TP $' + Number(p.tp_price).toFixed(2) + '</span>' : '') +
                                (p.sl_price ? '<span class="text-rose-400/90 text-[9px]">SL $' + Number(p.sl_price).toFixed(2) + '</span>' : '') +
                            '</div>' +
                        '</div>' +
                    '</div>' +
                    '<div class="flex items-center gap-2 shrink-0">' +
                        '<div class="text-right font-mono">' +
                            '<div class="text-xs font-black ' + pnlColor + '">' + pnlSign + "$" + Math.abs(pnl).toFixed(2) + '</div>' +
                            '<div class="text-[9px] ' + pnlColor + '">' + pnlSign + Math.abs(pnlPct).toFixed(2) + '%</div>' +
                        '</div>' +
                        '<button type="button" onclick="closeDaytradePosition(' + closeArgId + ', \'" + sym + "\')" class="px-2.5 py-1 rounded-lg bg-rose-500/20 hover:bg-rose-500/35 active:scale-95 text-rose-300 border border-rose-500/40 text-[9.5px] font-bold font-mono transition-all cursor-pointer">' +
                            'Flatten' +
                        '</button>' +
                    '</div>' +
                '</div>';
            }).join("");
        }
    }

    // Render Closed History
    if (histList) {
        if (closedTrades.length === 0) {
            histList.innerHTML = '<div class="text-center py-6 text-xs text-gray-500 font-mono bg-black/35 rounded-xl border border-white/5">' +
                'No closed day trades recorded in session yet.' +
                '</div>';
        } else {
            histList.innerHTML = closedTrades.map(function(o) {
                var sym = String(o.symbol || o.ticker || "STOCK").toUpperCase();
                var vehicle = String(o.vehicle || "STOCK").toUpperCase();
                var side = String(o.side || "BUY").toUpperCase();
                var entry = Number(o.entry_price || 0);
                var exitPx = Number(o.exit_price || o.current_price || entry);
                var count = Number(o.count || 1);
                var pnl = Number(o.pnl != null ? o.pnl : (o.pnl_dollars || 0));
                var isWin = pnl >= 0;
                var pnlColor = isWin ? "text-emerald-400" : "text-rose-400";
                var pnlSign = isWin ? "+" : "";
                var qtyLabel = vehicle === "OPTION" ? (count + " ct") : (count.toFixed(count % 1 === 0 ? 0 : 2) + " sh");

                return '<div onclick="openTradeDetailsModal(\'" + (o.id || "") + "\')" class="p-2.5 rounded-xl bg-black/45 border border-white/5 hover:border-white/15 transition-all flex items-center justify-between gap-2.5 cursor-pointer">' +
                    '<div class="flex items-center gap-2.5 min-w-0 flex-1">' +
                        '<div class="w-8 h-8 rounded-lg ' + (isWin ? "bg-emerald-500/10 text-emerald-300 border-emerald-500/20" : "bg-rose-500/10 text-rose-300 border-rose-500/20") + ' border flex items-center justify-center font-black text-[10px] font-mono shrink-0">' +
                            sym.slice(0, 4) +
                        '</div>' +
                        '<div class="min-w-0 flex-1">' +
                            '<div class="flex items-center gap-1.5 flex-wrap">' +
                                '<span class="font-bold text-xs text-white font-mono">' + sym + '</span>' +
                                '<span class="text-[8px] px-1 py-0.2 rounded font-mono font-bold bg-white/5 text-gray-300">' + vehicle + '</span>' +
                                '<span class="text-[8px] px-1 py-0.2 rounded font-mono font-bold ' + (side === "SELL" ? "bg-rose-500/15 text-rose-300" : "bg-emerald-500/15 text-emerald-300") + '">' + side + '</span>' +
                                '<span class="text-[9px] font-mono text-gray-400">' + qtyLabel + '</span>' +
                            '</div>' +
                            '<div class="text-[9.5px] font-mono text-gray-400 mt-0.5">' +
                                '$' + entry.toFixed(2) + ' &rarr; $' + exitPx.toFixed(2) +
                                (o.exit_reason ? ' · <span class="text-cyan-300/80">' + o.exit_reason + '</span>' : '') +
                            '</div>' +
                        '</div>' +
                    '</div>' +
                    '<div class="text-right font-mono shrink-0">' +
                        '<div class="text-xs font-black ' + pnlColor + '">' + pnlSign + "$" + Math.abs(pnl).toFixed(2) + '</div>' +
                        '<div class="text-[8.5px] text-gray-500 uppercase">' + (o.status || "CLOSED") + '</div>' +
                    '</div>' +
                '</div>';
            }).join("");
        }
    }
}

// Force pure dividend desk visibility and clear legacy daytrade subdesk
(function() {
    try {
        localStorage.setItem("investments_active_subdesk", "DIVIDEND");
        window.invActiveSubDesk = "DIVIDEND";
        var divDesk = document.getElementById("inv-dividend-desk-view");
        if (divDesk) divDesk.classList.remove("hidden");
        var dtDesk = document.getElementById("inv-daytrade-desk-view");
        if (dtDesk) dtDesk.classList.add("hidden");
        document.body.classList.remove("subdesk-daytrade");
    } catch (_) {}
})();
