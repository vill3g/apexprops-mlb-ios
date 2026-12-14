
(function() {
    'use strict';

    let canvas = null;
    let ctx = null;
    let dpr = window.devicePixelRatio || 1;
    // 25% Larger Panel Geometry (50px height, 1.18x character & desk scale)
    const PANEL_H = 50;
    const FLOOR_Y = 48.5;
    const DESK_Y = 39;
    const HUMAN_BASE_Y = 36.5;
    const CHAR_SCALE = 1.18;

    // 5 Characters:
    // 0: Alex (BTC Lead Quant — Open Blazer + VIP Lanyard)
    // 1: Maya (BTC / SOL Risk & Ratchet — Tailored Jacket + AR Glasses + Dynamic Ponytail)
    // 2: Marcus (ETH Lead Quant — Wall St Shirt + Silk Tie + Gold Chronograph)
    // 3: Leo (ETH / SOL Flow Sniper — Streetwear Hoodie + Studio Headphones)
    // 4: Sam (Kalshi Market Maker — Emerald MM Vest + Headset + Holographic K Orb)
    const humans = [
      { id: 0, name: 'Alex', roleTitle: 'BTC Lead Quant', squad: 'BTC', x: 0, baseY: HUMAN_BASE_Y, hairColor: '#451a03', skinColor: '#fbd4b4', shirtColor: '#0284c7', jacketColor: '#0f172a', pantsColor: '#1e293b', shoeColor: '#38bdf8', state: 'at_desk', tick: 0, carryingAsset: null, orderSide: 'YES', jump: 0, blinkTimer: 0, facing: 'right', hasLanyard: true, busyBubbleText: null, busyBubbleColor: null, busyBubbleUntil: 0, walkPurpose: null, harvestPnl: 0 },
      { id: 1, name: 'Maya', roleTitle: 'BTC/SOL Ratchet & Risk', squad: 'BTC', x: 0, baseY: HUMAN_BASE_Y, hairColor: '#b45309', skinColor: '#fde047', shirtColor: '#d97706', jacketColor: '#78350f', pantsColor: '#334155', shoeColor: '#fbbf24', state: 'at_desk', tick: 0, carryingAsset: null, orderSide: 'YES', jump: 0, blinkTimer: 0, facing: 'right', hasGlasses: true, busyBubbleText: null, busyBubbleColor: null, busyBubbleUntil: 0, walkPurpose: null, harvestPnl: 0 },
      { id: 2, name: 'Marcus', roleTitle: 'ETH Lead Quant', squad: 'ETH', x: 0, baseY: HUMAN_BASE_Y, hairColor: '#1e1b4b', skinColor: '#fca5a5', shirtColor: '#f8fafc', tieColor: '#6366f1', pantsColor: '#0f172a', shoeColor: '#4f46e5', state: 'at_desk', tick: 0, carryingAsset: null, orderSide: 'YES', jump: 0, blinkTimer: 0, facing: 'right', hasWatch: true, busyBubbleText: null, busyBubbleColor: null, busyBubbleUntil: 0, walkPurpose: null, harvestPnl: 0 },
      { id: 3, name: 'Leo', roleTitle: 'ETH/SOL Flow Sniper', squad: 'ETH', x: 0, baseY: HUMAN_BASE_Y, hairColor: '#0f172a', skinColor: '#fed7aa', shirtColor: '#7c3aed', hoodColor: '#4c1d95', pantsColor: '#1e1b4b', shoeColor: '#c084fc', state: 'at_desk', tick: 0, carryingAsset: null, orderSide: 'YES', jump: 0, blinkTimer: 0, facing: 'right', hasHeadphones: true, busyBubbleText: null, busyBubbleColor: null, busyBubbleUntil: 0, walkPurpose: null, harvestPnl: 0 },
      { id: 4, name: 'Sam', roleTitle: 'Kalshi Market Maker', squad: 'KALSHI', x: 0, baseY: HUMAN_BASE_Y, hairColor: '#eab308', skinColor: '#ffedd5', shirtColor: '#047857', vestColor: '#064e3b', pantsColor: '#064e3b', shoeColor: '#10b981', state: 'at_desk', tick: 0, carryingAsset: null, jump: 0, blinkTimer: 0, facing: 'left', hasHeadset: true, busyBubbleText: null, busyBubbleColor: null, busyBubbleUntil: 0, walkPurpose: null, harvestPnl: 0 }
    ];

    let particles = [];
    let floatingCash = []; // 3D tumbling green dollar bills & emerald coin tokens
    let transferBeams = []; // Holographic order handoff beams to Kalshi terminal
    let afterimages = [];   // Sprint motion trails for Early AI Profit Harvest
    let bgTick = 0;
    let cashRainInterval = null;
    let settlementResetTimeout = null;
    let samFillResetTimeout = null;
    let busyFloorInterval = null;
    let huddleTimeouts = [];
    let busyTickCounter = 0;
    let lastMicroMoveTime = 0;
    let animFrameId = null;
    let isRunning = false;
    let selectedBotId = null;
    let popoverAutoRefreshTimer = null;

    // Deduplication for real-time order placement sync
    const animatedTradeIds = new Set();
    const lastOrderDeliveryByAsset = { BTC: 0, ETH: 0, SOL: 0 };
    const lastAnnouncedRatchetTier = { BTC: 0, ETH: 0, SOL: 0 };

    function isCryptoUniverse() {
        if (!document.body) return true;
        if (document.body.classList.contains('universe-sports')) return false;
        if (document.body.classList.contains('universe-investments')) return false;
        if (document.body.classList.contains('universe-credit')) return false;
        return true;
    }

    function clearHuddleTimeouts() {
        while (huddleTimeouts.length > 0) {
            clearTimeout(huddleTimeouts.pop());
        }
    }

    function get15mSecondsRemaining() {
        const nowSec = Math.floor(Date.now() / 1000);
        const rem = 900 - (nowSec % 900);
        return rem === 900 ? 0 : rem;
    }

    function resizeCanvas() {
        if (!canvas) canvas = document.getElementById('cryptoFloorCanvas');
        if (!canvas) return;
        const rect = canvas.getBoundingClientRect();
        const parentRect = canvas.parentElement ? canvas.parentElement.getBoundingClientRect() : rect;
        const effectiveWidth = rect.width > 0 ? rect.width : (parentRect.width > 0 ? parentRect.width : (canvas.parentElement?.clientWidth || 360));
        const effectiveHeight = rect.height > 0 ? rect.height : (parentRect.height > 0 ? parentRect.height : PANEL_H);
        if (effectiveWidth <= 0 || effectiveHeight <= 0) return;
        // 4K Ultra-HD 3x Sub-Pixel Supersampling for razor-sharp irises, eyelashes, and fabric textures
        dpr = Math.max(window.devicePixelRatio || 1, 3);
        canvas.width = Math.round(effectiveWidth * dpr);
        canvas.height = Math.round(effectiveHeight * dpr);
        if (!ctx) ctx = canvas.getContext('2d');
        if (ctx) {
            ctx.imageSmoothingEnabled = true;
            ctx.imageSmoothingQuality = 'high';
            ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        }
        initLayout();
    }

    function initLayout() {
        if (!canvas) return;
        const w = (canvas.width / dpr) || 380;
        const step = w / 5;
        humans[0].stationX = step * 0.45;
        humans[1].stationX = step * 1.35;
        humans[2].stationX = step * 2.25;
        humans[3].stationX = step * 3.15;
        humans[4].stationX = step * 4.25;

        humans.forEach(h => {
            if (h.state === 'at_desk' || !h.x) {
                h.x = h.stationX;
                h.facing = (h.id === 4) ? 'left' : 'right';
            }
            h.baseY = HUMAN_BASE_Y;
        });
    }

    function roundRect(c, x, y, width, height, radius) {
        c.beginPath();
        c.moveTo(x + radius, y);
        c.lineTo(x + width - radius, y);
        c.quadraticCurveTo(x + width, y, x + width, y + radius);
        c.lineTo(x + width, y + height - radius);
        c.quadraticCurveTo(x + width, y + height, x + width - radius, y + height);
        c.lineTo(x + radius, y + height);
        c.quadraticCurveTo(x, y + height, x, y + height - radius);
        c.lineTo(x, y + radius);
        c.quadraticCurveTo(x, y, x + radius, y);
        c.closePath();
    }

    function spawnSparks(x, y, color) {
        for (let i = 0; i < 7; i++) {
            particles.push({
                x: x, y: y,
                vx: (Math.random() - 0.5) * 3.4,
                vy: (Math.random() - 0.5) * 3.4 - 0.4,
                size: Math.random() * 2.2 + 1,
                color: color,
                alpha: 1
            });
        }
    }

    // Graphical Upgrade #4: Holographic Order Transfer Arc Beam
    function spawnTransferBeam(fromX, fromY, toX, toY, color) {
        transferBeams.push({
            fromX: fromX,
            fromY: fromY,
            toX: toX,
            toY: toY,
            color: color || '#22d3ee',
            progress: 0,
            alpha: 1.0
        });
    }

    // Graphical Upgrade #4: 3D Tumbling & Fluttering Green Dollar Bills & Tokens
    function throwTargetedGreenCash(x, y, targetStation) {
        let minVx = -4.5;
        let maxVx = -1.2;

        if (targetStation === 'BTC') {
            minVx = -5.8;
            maxVx = -3.8;
        } else if (targetStation === 'ETH') {
            minVx = -3.4;
            maxVx = -1.5;
        } else if (targetStation === 'BOTH' || targetStation === 'SOL') {
            minVx = -5.5;
            maxVx = -1.4;
        }

        for (let i = 0; i < 6; i++) {
            floatingCash.push({
                x: x - 6, y: y,
                vx: (Math.random() * (maxVx - minVx) + minVx),
                vy: -Math.random() * 4.8 - 2.2,
                isBill: (Math.random() > 0.32),
                spinPhase: Math.random() * Math.PI * 2,
                spinSpeed: 0.08 + Math.random() * 0.07,
                tilt: (Math.random() - 0.5) * 0.6,
                alpha: 1
            });
        }
    }

    function getOpenPositionDetails() {
        const info = {
            BTC: { open: false, side: 'YES', pnl: 0, count: 0, contracts: 0, entry: 0, currentBid: 0, maxSeen: 0, peakGain: 0, peakGainPct: 0, gainPct: 0, floor: 0, ratchetTier: 0, ratchetLabel: 'ARMED', aiExits: true, ticker: '', streak: 0, wins: 0, losses: 0 },
            ETH: { open: false, side: 'YES', pnl: 0, count: 0, contracts: 0, entry: 0, currentBid: 0, maxSeen: 0, peakGain: 0, peakGainPct: 0, gainPct: 0, floor: 0, ratchetTier: 0, ratchetLabel: 'ARMED', aiExits: true, ticker: '', streak: 0, wins: 0, losses: 0 },
            SOL: { open: false, side: 'YES', pnl: 0, count: 0, contracts: 0, entry: 0, currentBid: 0, maxSeen: 0, peakGain: 0, peakGainPct: 0, gainPct: 0, floor: 0, ratchetTier: 0, ratchetLabel: 'ARMED', aiExits: true, ticker: '', streak: 0, wins: 0, losses: 0 },
            sessionPayouts: 0,
            sessionTradesClosed: 0
        };
        try {
            const s = window.lastDashboardStats;
            if (!s || !Array.isArray(s.recent_trades)) return info;
            const activeMode = String(s.trading_mode || window.currentMode || 'PAPER').toUpperCase();
            const aiHarvestGlobal = s.ai_dynamic_exits_enabled !== undefined ? !!s.ai_dynamic_exits_enabled : true;

            const closedByAsset = { BTC: [], ETH: [], SOL: [] };

            s.recent_trades.forEach(t => {
                if (String(t.mode || 'PAPER').toUpperCase() !== activeMode) return;
                const isSport = (typeof window.__isSportTrade === 'function') ? window.__isSportTrade(t) : false;
                const isInv = (typeof window.__isInvestmentTrade === 'function') ? window.__isInvestmentTrade(t) : false;
                if (isSport || isInv) return;

                const rawA = String(t.asset || t.ticker || '').toUpperCase();
                let assetKey = null;
                if (rawA.includes('ETH')) assetKey = 'ETH';
                else if (rawA.includes('SOL')) assetKey = 'SOL';
                else if (rawA.includes('BTC')) assetKey = 'BTC';
                if (!assetKey) return;

                const st = String(t.status || '').toUpperCase();
                const pnlVal = parseFloat(t.live_pnl !== undefined ? t.live_pnl : (t.pnl_dollars || t.pnl || 0)) || 0;

                if (st === 'OPEN') {
                    const sideVal = String(t.side || t.direction || 'YES').toUpperCase();
                    const entryP = parseFloat(t.entry_price || 0) || 0;
                    const curB = parseFloat(t.current_bid ?? t.current_price ?? t.cur_price ?? entryP) || entryP;
                    const maxB = parseFloat(t.max_seen_bid ?? Math.max(curB, entryP)) || Math.max(curB, entryP);
                    const peakGain = Math.max(0, maxB - entryP);
                    const gainPct = entryP > 0 ? Math.round(((curB - entryP) / entryP) * 10000) / 10000 : 0;
                    const peakGainPct = entryP > 0 ? Math.round(((maxB - entryP) / entryP) * 10000) / 10000 : 0;

                    let ratchetFloor = 0;
                    let rTier = 0;
                    let rLabel = 'TIER 0 SCAN';
                    if (curB >= 0.88) {
                        ratchetFloor = Math.max(entryP + 0.25, maxB - 0.06);
                        rTier = 1;
                        rLabel = 'DEEP ITM 100¢ HOLD 💎';
                    } else if (gainPct >= 0.70 || peakGainPct >= 0.70) {
                        ratchetFloor = Math.max(entryP * 1.55, maxB - 0.05);
                        rTier = 1;
                        rLabel = 'TIER 1 LOCK (+70%) 🔒';
                    } else if (peakGainPct >= 0.30) {
                        ratchetFloor = Math.max(entryP * 1.18, maxB - 0.06);
                        rTier = 2;
                        rLabel = 'TIER 2 RUNNER (+30%) 🔒';
                    } else if (peakGainPct >= 0.20) {
                        ratchetFloor = Math.max(entryP * 1.06, maxB - 0.07);
                        rTier = 3;
                        rLabel = 'TIER 3 RATCHET (+20%) 🛡️';
                    } else if (peakGain >= 0.05) {
                        ratchetFloor = entryP + 0.01;
                        rTier = 4;
                        rLabel = 'BREAKEVEN+ FLOOR ✅';
                    }

                    const targetBucket = info[assetKey];
                    targetBucket.open = true;
                    targetBucket.side = sideVal;
                    targetBucket.pnl += pnlVal;
                    targetBucket.count += 1;
                    targetBucket.contracts += (parseInt(t.count || t.contracts || 1, 10) || 1);
                    targetBucket.entry = entryP;
                    targetBucket.currentBid = curB;
                    targetBucket.maxSeen = Math.max(targetBucket.maxSeen, maxB);
                    targetBucket.peakGain = Math.max(targetBucket.peakGain, peakGain);
                    targetBucket.peakGainPct = Math.max(targetBucket.peakGainPct, peakGainPct);
                    targetBucket.gainPct = gainPct;
                    targetBucket.floor = Math.max(targetBucket.floor, ratchetFloor);
                    if (rTier > 0 && (targetBucket.ratchetTier === 0 || rTier < targetBucket.ratchetTier)) {
                        targetBucket.ratchetTier = rTier;
                        targetBucket.ratchetLabel = rLabel;
                    }
                    targetBucket.aiExits = aiHarvestGlobal;
                    targetBucket.ticker = String(t.ticker || '');
                } else if (st === 'CLOSED' || st === 'SETTLED' || st.includes('WIN') || st.includes('LOSS')) {
                    const isWin = st.includes('WIN') || pnlVal > 0;
                    closedByAsset[assetKey].push(isWin);
                    info.sessionTradesClosed += 1;
                    if (isWin) {
                        info[assetKey].wins += 1;
                        info.sessionPayouts += Math.max(0, pnlVal);
                    } else {
                        info[assetKey].losses += 1;
                    }
                }
            });

            ['BTC', 'ETH', 'SOL'].forEach(k => {
                let stCount = 0;
                const arr = closedByAsset[k];
                for (let i = 0; i < arr.length; i++) {
                    if (arr[i]) stCount++;
                    else break;
                }
                info[k].streak = stCount;
            });
        } catch (_) {}
        return info;
    }

    function getOpenPositionMap() {
        const details = getOpenPositionDetails();
        return { BTC: details.BTC.open, ETH: details.ETH.open, SOL: details.SOL.open, details: details };
    }

    // =========================================================================
    // GRAPHICAL UPGRADE #1: 3D PERSPECTIVE TRADING FLOOR & AMBIENT GLASS WALL
    // =========================================================================
    function drawWallStreetBackground(w, h) {
        // Deep institutional gradient backdrop
        const bgGrad = ctx.createLinearGradient(0, 0, 0, h);
        bgGrad.addColorStop(0, '#040812');
        bgGrad.addColorStop(0.68, '#091122');
        bgGrad.addColorStop(1, '#0d182e');
        ctx.fillStyle = bgGrad;
        ctx.fillRect(0, 0, w, h);

        // Ultra-HD Upgrade: distant NYC Night Skyline Silhouette & Bokeh Lights behind tinted glass wall
        ctx.save();
        const skylineBlocks = [
            [12, 22, 18], [32, 17, 14], [52, 24, 22], [85, 16, 16], [112, 21, 19],
            [145, 15, 14], [170, 23, 24], [210, 18, 17], [242, 21, 20], [278, 16, 15],
            [310, 22, 22], [348, 17, 16], [382, 20, 21], [420, 16, 18], [460, 21, 20],
            [505, 17, 16], [540, 22, 22], [585, 18, 18], [625, 21, 20]
        ];
        skylineBlocks.forEach((b, idx) => {
            const bx = (b[0] * (w / 620));
            const by = b[1];
            const bw = b[2] * (w / 620);
            const bh = (FLOOR_Y - 8.5) - by;
            ctx.fillStyle = 'rgba(15, 23, 42, 0.55)';
            ctx.fillRect(bx, by, bw, bh);
            // Tiny glowing skyscraper windows
            ctx.fillStyle = (idx % 3 === 0) ? 'rgba(56, 189, 248, 0.16)' : 'rgba(251, 191, 36, 0.14)';
            for (let wy = by + 2.2; wy < FLOOR_Y - 10; wy += 3.2) {
                ctx.fillRect(bx + 2, wy, 1.4, 1.2);
                if (bw > 8) ctx.fillRect(bx + 5.5, wy, 1.4, 1.2);
            }
        });
        ctx.restore();

        // Subtle vertical glass architectural mullions & diagonal glass sheen on back wall
        ctx.strokeStyle = 'rgba(51, 65, 85, 0.52)';
        ctx.lineWidth = 0.65;
        const panelSpacing = 48;
        for (let px = panelSpacing; px < w; px += panelSpacing) {
            ctx.beginPath();
            ctx.moveTo(px, 12.5);
            ctx.lineTo(px, FLOOR_Y - 8.5);
            ctx.stroke();
        }

        // Volumetric Overhead Ceiling Spotlight Cones over each trading station
        humans.forEach(hBot => {
            if (!hBot.stationX) return;
            const coneGrad = ctx.createLinearGradient(hBot.stationX, 12.5, hBot.stationX, FLOOR_Y);
            const isMm = hBot.id === 4;
            coneGrad.addColorStop(0, isMm ? 'rgba(16, 185, 129, 0.11)' : 'rgba(56, 189, 248, 0.09)');
            coneGrad.addColorStop(1, 'rgba(15, 23, 42, 0)');
            ctx.fillStyle = coneGrad;
            ctx.beginPath();
            ctx.moveTo(hBot.stationX - 6, 12.5);
            ctx.lineTo(hBot.stationX + 6, 12.5);
            ctx.lineTo(hBot.stationX + 24, FLOOR_Y);
            ctx.lineTo(hBot.stationX - 24, FLOOR_Y);
            ctx.closePath();
            ctx.fill();
        });

        // 3D Perspective Polished Obsidian Floor Deck (from y = FLOOR_Y - 8.5 down to h)
        const floorTopY = FLOOR_Y - 8.5;
        const floorGrad = ctx.createLinearGradient(0, floorTopY, 0, h);
        floorGrad.addColorStop(0, 'rgba(15, 23, 42, 0.88)');
        floorGrad.addColorStop(0.5, 'rgba(10, 16, 31, 0.95)');
        floorGrad.addColorStop(1, 'rgba(4, 7, 15, 0.99)');
        ctx.fillStyle = floorGrad;
        ctx.fillRect(0, floorTopY, w, h - floorTopY);

        // Raytraced Specular Floor Reflections beneath each station
        humans.forEach(hBot => {
            if (!hBot.stationX) return;
            const refCol = hBot.id === 4 ? 'rgba(16, 185, 129, 0.22)' : (hBot.squad === 'BTC' ? 'rgba(245, 158, 11, 0.18)' : 'rgba(99, 102, 241, 0.18)');
            const refGrad = ctx.createRadialGradient(hBot.stationX, FLOOR_Y - 1.5, 0.5, hBot.stationX, FLOOR_Y - 1.5, 18);
            refGrad.addColorStop(0, refCol);
            refGrad.addColorStop(1, 'rgba(2, 6, 23, 0)');
            ctx.fillStyle = refGrad;
            ctx.beginPath();
            ctx.ellipse(hBot.stationX, FLOOR_Y - 1.2, 18, 3.2, 0, 0, Math.PI * 2);
            ctx.fill();
        });

        // Perspective Grid Lines on Trading Floor
        ctx.strokeStyle = 'rgba(56, 189, 248, 0.12)';
        ctx.lineWidth = 0.6;
        const centerX = w * 0.5;
        for (let gx = -w * 0.2; gx <= w * 1.2; gx += 34) {
            ctx.beginPath();
            ctx.moveTo(gx, floorTopY);
            ctx.lineTo(centerX + (gx - centerX) * 1.28, h);
            ctx.stroke();
        }
        // Horizontal perspective depth lines
        [floorTopY + 3, floorTopY + 6.2].forEach(hy => {
            ctx.beginPath();
            ctx.moveTo(0, hy);
            ctx.lineTo(w, hy);
            ctx.stroke();
        });

        // Top Wall-Mounted LED Stock Ticker Ribbon (11.5px tall for 50px panel)
        ctx.fillStyle = '#020610';
        ctx.strokeStyle = '#1e293b';
        ctx.lineWidth = 0.8;
        ctx.fillRect(0, 1.5, w, 11);
        ctx.strokeRect(0, 1.5, w, 11);

        // Scrolling Ticker Text
        ctx.save();
        ctx.beginPath();
        ctx.rect(0, 1.5, w, 11);
        ctx.clip();

        const posInfo = getOpenPositionDetails();
        const secLeft = get15mSecondsRemaining();
        const inCrunch = secLeft > 0 && secLeft <= 60;
        const scrollOffset = (bgTick * 18) % 410;
        ctx.font = 'bold 7.2px monospace';

        const btcPnlStr = posInfo.BTC.open ? ` ${posInfo.BTC.side} ${posInfo.BTC.pnl >= 0 ? '+' : '-'}$${Math.abs(posInfo.BTC.pnl).toFixed(2)}` : (posInfo.BTC.streak >= 2 ? ` ${posInfo.BTC.streak}x STREAK 🔥` : '');
        const ethPnlStr = posInfo.ETH.open ? ` ${posInfo.ETH.side} ${posInfo.ETH.pnl >= 0 ? '+' : '-'}$${Math.abs(posInfo.ETH.pnl).toFixed(2)}` : (posInfo.ETH.streak >= 2 ? ` ${posInfo.ETH.streak}x STREAK 🔥` : '');
        const solPnlStr = posInfo.SOL.open ? ` ${posInfo.SOL.side} ${posInfo.SOL.pnl >= 0 ? '+' : '-'}$${Math.abs(posInfo.SOL.pnl).toFixed(2)}` : (posInfo.SOL.streak >= 2 ? ` ${posInfo.SOL.streak}x STREAK 🔥` : '');

        const anyOpen = posInfo.BTC.open || posInfo.ETH.open || posInfo.SOL.open;
        const highestFloor = Math.max(posInfo.BTC.floor || 0, posInfo.ETH.floor || 0, posInfo.SOL.floor || 0);

        const tickerItems = [
            { sym: 'BTC', tag: (posInfo.BTC.open ? 'LIVE' : 'SCAN') + btcPnlStr, up: !posInfo.BTC.open || posInfo.BTC.pnl >= 0 },
            { sym: 'ETH', tag: (posInfo.ETH.open ? 'LIVE' : 'SCAN') + ethPnlStr, up: !posInfo.ETH.open || posInfo.ETH.pnl >= 0 },
            { sym: 'SOL', tag: (posInfo.SOL.open ? 'LIVE' : 'ACTIVE') + solPnlStr, up: !posInfo.SOL.open || posInfo.SOL.pnl >= 0 },
            { sym: 'AI RATCHET', tag: anyOpen ? (highestFloor > 0 ? `FLOOR $${highestFloor.toFixed(2)} 🔒` : '5-TIER ARMED 🧠') : '5-TIER READY', up: true },
            { sym: 'KALSHI', tag: inCrunch ? `TWAP CRUNCH ${secLeft}s ⏱️` : (anyOpen ? `15M (${secLeft}s)` : 'MM READY'), up: !inCrunch || (posInfo.BTC.pnl + posInfo.ETH.pnl + posInfo.SOL.pnl >= 0) },
            { sym: 'TAP BOT', tag: 'LIVE DOSSIER 📋', up: true }
        ];

        let curX = 12 - scrollOffset;
        for (let repeat = 0; repeat < 3; repeat++) {
            tickerItems.forEach(item => {
                ctx.fillStyle = item.up ? '#10b981' : '#f43f5e';
                ctx.fillText(item.sym + ' ' + item.tag + ' ' + (item.up ? '▲' : '▼'), curX, 9.8);
                curX += ctx.measureText(item.sym + ' ' + item.tag + ' ▲').width + 18;
            });
        }
        ctx.restore();

        // Subtle World Exchange Clocks on Glass Wall
        ctx.fillStyle = 'rgba(100, 116, 139, 0.7)';
        ctx.font = 'bold 5px monospace';
        ctx.fillText('NYC •', 18, 20);
        ctx.fillText('LON •', 118, 20);
        ctx.fillText(inCrunch ? `⚡ TWAP ${secLeft}s` : 'CF-BENCH •', 212, 20);
    }

    // =========================================================================
    // GRAPHICAL UPGRADE #3: ERGONOMIC TRADING CHAIRS & ULTRAWIDE CANDLESTICK RIGS
    // =========================================================================
    function drawErgonomicChair(stationX, y, person) {
        ctx.save();
        ctx.translate(stationX - 4.5, y);
        const accent = person.squad === 'BTC' ? '#f59e0b' : '#6366f1';

        // Chair caster base & hydraulic stem
        ctx.strokeStyle = '#334155';
        ctx.lineWidth = 1.1;
        ctx.beginPath();
        ctx.moveTo(-4, 8.5);
        ctx.lineTo(4, 8.5);
        ctx.moveTo(0, 4.5);
        ctx.lineTo(0, 8.5);
        ctx.stroke();

        // High-back carbon shell with team bolster trim
        ctx.fillStyle = '#0f172a';
        ctx.strokeStyle = accent;
        ctx.lineWidth = 0.8;
        roundRect(ctx, -4.5, -10.5, 7.5, 14, 2);
        ctx.fill();
        ctx.stroke();

        // Headrest cushion
        ctx.fillStyle = accent;
        roundRect(ctx, -3, -9, 4.5, 2, 0.8);
        ctx.fill();

        ctx.restore();
    }

    function drawSquadTradingDesk(x, y, person) {
        ctx.save();
        ctx.translate(x, y);
        ctx.scale(CHAR_SCALE, CHAR_SCALE);

        const isBtc = person.squad === 'BTC';
        const posDetails = getOpenPositionDetails();
        const isSolCoPilot = (person.id === 1 || person.id === 3) && posDetails.SOL.open;
        const primaryPos = isBtc ? posDetails.BTC : posDetails.ETH;
        const squadPos = (primaryPos && primaryPos.open) ? primaryPos : (isSolCoPilot ? posDetails.SOL : primaryPos);
        const isPosOpen = !!(squadPos && squadPos.open);
        const isProfit = !!(squadPos && squadPos.pnl >= 0);
        const trimColor = isSolCoPilot && !primaryPos.open ? '#a855f7' : (isBtc ? '#f59e0b' : '#6366f1');
        const liveChartColor = isPosOpen ? (isProfit ? '#10b981' : '#f43f5e') : trimColor;

        // Soft elliptical desk shadow on the floor
        ctx.fillStyle = 'rgba(2, 6, 23, 0.65)';
        ctx.beginPath();
        ctx.ellipse(0, 7.2, 15, 2.2, 0, 0, Math.PI * 2);
        ctx.fill();

        // Ambient Monitor Radial Glow Cone (Graphical Upgrade #1)
        const glowRadius = isPosOpen ? 16 : 11;
        const ambGrad = ctx.createRadialGradient(-2, -5, 1, -2, -5, glowRadius);
        ambGrad.addColorStop(0, isPosOpen ? (isProfit ? 'rgba(16, 185, 129, 0.28)' : 'rgba(244, 63, 94, 0.26)') : (isBtc ? 'rgba(245, 158, 11, 0.16)' : 'rgba(99, 102, 241, 0.16)'));
        ambGrad.addColorStop(1, 'rgba(15, 23, 42, 0)');
        ctx.fillStyle = ambGrad;
        ctx.beginPath();
        ctx.arc(-2, -5, glowRadius, 0, Math.PI * 2);
        ctx.fill();

        // Win-Streak "On Fire" Aura
        const squadStreak = isBtc ? Math.max(posDetails.BTC.streak, posDetails.SOL.streak) : Math.max(posDetails.ETH.streak, posDetails.SOL.streak);
        if (squadStreak >= 2) {
            ctx.save();
            ctx.strokeStyle = squadStreak >= 3 ? '#fbbf24' : '#10b981';
            ctx.lineWidth = 0.8;
            ctx.globalAlpha = 0.4 + 0.28 * Math.abs(Math.sin(bgTick * 3 + person.id));
            roundRect(ctx, -15, -11, 30, 19, 2.8);
            ctx.stroke();
            ctx.restore();
        }

        // Desk Surface & Metallic Legs
        ctx.fillStyle = '#1e293b';
        ctx.fillRect(-11.5, 3.5, 1.6, 4.2);
        ctx.fillRect(9.9, 3.5, 1.6, 4.2);

        const deskGrad = ctx.createLinearGradient(0, -1, 0, 6);
        deskGrad.addColorStop(0, '#1e293b');
        deskGrad.addColorStop(1, '#090f1d');
        ctx.fillStyle = deskGrad;
        ctx.strokeStyle = isPosOpen ? liveChartColor : '#334155';
        ctx.lineWidth = 0.9;
        roundRect(ctx, -13.5, 0, 27, 6.5, 1.5);
        ctx.fill();
        ctx.stroke();

        // Front LED Underglow Strip on Desk
        ctx.strokeStyle = trimColor;
        ctx.lineWidth = 0.9;
        ctx.beginPath();
        ctx.moveTo(-12, 0.3);
        ctx.lineTo(12, 0.3);
        ctx.stroke();

        // Monitor Stand Arms
        ctx.fillStyle = '#475569';
        ctx.fillRect(-6.5, -1.2, 2, 1.4);
        ctx.fillRect(4.8, -1.2, 1.8, 1.4);

        // Monitor 1: Ultrawide Primary Candlestick Chart
        ctx.fillStyle = '#09101f';
        ctx.strokeStyle = isPosOpen ? liveChartColor : trimColor;
        ctx.lineWidth = 0.85;
        roundRect(ctx, -11.5, -9.6, 11.2, 8.6, 1.2);
        ctx.fill();
        ctx.stroke();

        ctx.fillStyle = trimColor;
        ctx.font = 'bold 4.8px sans-serif';
        ctx.fillText(isBtc ? '₿' : 'Ξ', -10.3, -5.2);

        // Mini Candlestick Bars inside Monitor 1 (Graphical Upgrade #3)
        for (let ci = 0; ci < 4; ci++) {
            const cx = -7.2 + ci * 1.9;
            const osc = Math.sin(bgTick * 3.2 + person.id + ci * 1.3);
            const cUp = isPosOpen ? (isProfit ? (ci !== 1) : (ci === 1)) : (osc >= 0);
            const cCol = cUp ? '#10b981' : '#f43f5e';
            const bodyH = 1.6 + Math.abs(osc) * 2.1;
            const bodyY = -5.8 - (cUp ? osc * 0.9 : -osc * 0.6);
            ctx.strokeStyle = cCol;
            ctx.lineWidth = 0.45;
            ctx.beginPath();
            ctx.moveTo(cx + 0.55, bodyY - 0.8);
            ctx.lineTo(cx + 0.55, bodyY + bodyH + 0.8);
            ctx.stroke();
            ctx.fillStyle = cCol;
            ctx.fillRect(cx, bodyY, 1.1, bodyH);
        }

        // Pulsing live LED dot on Monitor 1 when waiting for settlement
        if (isPosOpen) {
            const pulseAlpha = 0.45 + 0.55 * Math.abs(Math.sin(bgTick * 4 + person.id));
            ctx.save();
            ctx.globalAlpha = pulseAlpha;
            ctx.fillStyle = liveChartColor;
            ctx.beginPath();
            ctx.arc(-1.8, -8.1, 1.0, 0, Math.PI * 2);
            ctx.fill();
            ctx.restore();
        }

        // Monitor 2: Secondary Orderbook / Tri-Asset SOL Terminal
        ctx.fillStyle = '#09101f';
        ctx.strokeStyle = isSolCoPilot ? '#14f195' : (isPosOpen ? '#38bdf8' : '#475569');
        roundRect(ctx, 1.2, -9.6, 8.8, 8.6, 1.2);
        ctx.fill();
        ctx.stroke();

        if (isSolCoPilot) {
            ctx.fillStyle = '#14f195';
            ctx.font = 'bold 4.5px sans-serif';
            ctx.fillText('◎', 2.2, -5.5);
            const solWave = Math.sin(bgTick * 4.5 + person.id) * 1.3;
            ctx.strokeStyle = posDetails.SOL.pnl >= 0 ? '#14f195' : '#f43f5e';
            ctx.lineWidth = 0.8;
            ctx.beginPath();
            ctx.moveTo(2.4, -2.6);
            ctx.lineTo(5.2, -4.4 + solWave);
            ctx.lineTo(8.8, -3.2 - solWave * 0.6);
            ctx.stroke();
        } else {
            // L2 Depth Bid/Ask Ladder Bars
            const bar1W = isPosOpen ? (3 + Math.abs(Math.sin(bgTick * 3 + person.id)) * 3.8) : 6;
            const bar2W = isPosOpen ? (2.2 + Math.abs(Math.cos(bgTick * 2.6 + person.id)) * 4.2) : 4;
            const bar3W = isPosOpen ? (2.5 + Math.abs(Math.sin(bgTick * 4.1 + person.id)) * 3.2) : 5;
            ctx.fillStyle = '#10b981';
            ctx.fillRect(2.3, -7.8, bar1W, 1.1);
            ctx.fillStyle = isPosOpen ? '#38bdf8' : '#94a3b8';
            ctx.fillRect(2.3, -5.6, bar2W, 1.1);
            ctx.fillStyle = '#f43f5e';
            ctx.fillRect(2.3, -3.4, bar3W, 1.1);
        }

        // Glowing Ratchet Shield Indicator when Floor > 0
        if (squadPos && squadPos.floor > 0) {
            ctx.save();
            ctx.fillStyle = squadPos.ratchetTier <= 2 ? '#fbbf24' : '#10b981';
            ctx.shadowColor = '#fbbf24';
            ctx.shadowBlur = 4;
            ctx.beginPath();
            ctx.arc(0.2, -10.8, 1.7, 0, Math.PI * 2);
            ctx.fill();
            ctx.restore();
        }

        // Golden Trophy on Desk when Streak >= 2 (or Espresso Cup with steam)
        if (squadStreak >= 2) {
            ctx.fillStyle = '#fbbf24';
            ctx.fillRect(10.8, -3.4, 2.2, 2.6);
            ctx.fillRect(10.3, -0.8, 3.1, 0.8);
        } else {
            ctx.fillStyle = '#e2e8f0';
            ctx.fillRect(10.8, -2.3, 1.9, 2.1);
        }

        // RGB Backlit Mechanical Keyboard
        ctx.fillStyle = isPosOpen ? '#38bdf8' : '#334155';
        ctx.fillRect(-4.2, 1.8, 8.4, 2);

        ctx.restore();
    }

    function drawKalshiBrokerDesk(x, y, person) {
        ctx.save();
        ctx.translate(x, y);
        ctx.scale(CHAR_SCALE, CHAR_SCALE);

        const posDetails = getOpenPositionDetails();
        const anyOpen = posDetails.BTC.open || posDetails.ETH.open || posDetails.SOL.open;
        const secLeft = get15mSecondsRemaining();
        const inCrunch = anyOpen && secLeft > 0 && secLeft <= 60;

        // Soft floor shadow
        ctx.fillStyle = 'rgba(2, 6, 23, 0.7)';
        ctx.beginPath();
        ctx.ellipse(0, 7.2, 16, 2.3, 0, 0, Math.PI * 2);
        ctx.fill();

        // Emerald Radial Market Maker Glow
        const mmGrad = ctx.createRadialGradient(-2, -6, 1, -2, -6, 17);
        mmGrad.addColorStop(0, inCrunch ? 'rgba(251, 191, 36, 0.28)' : 'rgba(16, 185, 129, 0.26)');
        mmGrad.addColorStop(1, 'rgba(6, 78, 59, 0)');
        ctx.fillStyle = mmGrad;
        ctx.beginPath();
        ctx.arc(-2, -6, 17, 0, Math.PI * 2);
        ctx.fill();

        ctx.fillStyle = '#064e3b';
        ctx.strokeStyle = inCrunch ? '#fbbf24' : '#10b981';
        ctx.lineWidth = 1;
        roundRect(ctx, -14.5, 0, 29, 6.8, 1.5);
        ctx.fill();
        ctx.stroke();

        ctx.fillStyle = '#022c22';
        ctx.strokeStyle = inCrunch ? '#fbbf24' : '#34d399';
        ctx.lineWidth = 0.85;
        roundRect(ctx, -9.5, -9.5, 15, 8.5, 1.2);
        ctx.fill();
        ctx.stroke();

        ctx.fillStyle = inCrunch ? '#fbbf24' : '#34d399';
        ctx.font = 'bold 4.5px monospace';
        ctx.fillText(inCrunch ? `TWAP ${secLeft}s` : (anyOpen ? 'MM LIVE' : 'KALSHI'), -8.2, -4.2);

        // Graphical Upgrade #2: Floating 3D Holographic Kalshi "K" Orb on Sam's Desk
        const orbFloatY = -4.5 + Math.sin(bgTick * 3.2) * 1.1;
        ctx.save();
        ctx.fillStyle = 'rgba(16, 185, 129, 0.28)';
        ctx.strokeStyle = '#34d399';
        ctx.lineWidth = 0.6;
        ctx.beginPath();
        ctx.arc(-12, orbFloatY, 2.4, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
        ctx.fillStyle = '#ecfdf5';
        ctx.font = 'bold 3.6px sans-serif';
        ctx.fillText('K', -13.2, orbFloatY + 1.2);
        ctx.restore();

        // Final-Minute Tug-of-War Settlement Bar above Sam's Monitor
        if (anyOpen) {
            const totalPnl = (posDetails.BTC.open ? posDetails.BTC.pnl : 0) +
                             (posDetails.ETH.open ? posDetails.ETH.pnl : 0) +
                             (posDetails.SOL.open ? posDetails.SOL.pnl : 0);
            const winRatio = Math.max(0.12, Math.min(0.88, 0.5 + Math.tanh(totalPnl / 4.0) * 0.38));
            const barW = 18.5;
            ctx.fillStyle = '#f43f5e';
            roundRect(ctx, -11.2, -13, barW, 2.3, 0.8);
            ctx.fill();
            ctx.fillStyle = '#10b981';
            roundRect(ctx, -11.2, -13, barW * winRatio, 2.3, 0.8);
            ctx.fill();
        }

        // Cash Dispenser Slot
        ctx.fillStyle = '#10b981';
        ctx.fillRect(-13.2, 2.8, 6.2, 2.4);

        ctx.restore();
    }

    // =========================================================================
    // NEXT-LEVEL HIGH-FIDELITY VECTOR ILLUSTRATION RENDERER
    // Organic anatomical curves, volumetric 3D shading, dynamic lighting & micro-details
    // =========================================================================
    function drawJointedLimb(c, x1, y1, x2, y2, x3, y3, upperW, lowerW, colorUpper, colorLower) {
        c.save();
        c.lineCap = 'round';
        c.lineJoin = 'round';

        // Upper segment with soft volume highlight
        const gradUpper = c.createLinearGradient(x1 - upperW, y1, x2 + upperW, y2);
        gradUpper.addColorStop(0, colorUpper);
        gradUpper.addColorStop(0.5, colorUpper);
        gradUpper.addColorStop(1, '#090d16');
        c.strokeStyle = gradUpper;
        c.lineWidth = upperW;
        c.beginPath();
        c.moveTo(x1, y1);
        c.lineTo(x2, y2);
        c.stroke();

        // Joint cap / knee / elbow contour
        c.fillStyle = colorUpper;
        c.beginPath();
        c.arc(x2, y2, upperW * 0.48, 0, Math.PI * 2);
        c.fill();

        // Lower segment
        const colLow = colorLower || colorUpper;
        const gradLower = c.createLinearGradient(x2 - lowerW, y2, x3 + lowerW, y3);
        gradLower.addColorStop(0, colLow);
        gradLower.addColorStop(0.5, colLow);
        gradLower.addColorStop(1, '#090d16');
        c.strokeStyle = gradLower;
        c.lineWidth = lowerW;
        c.beginPath();
        c.moveTo(x2, y2);
        c.lineTo(x3, y3);
        c.stroke();

        c.restore();
    }

    function drawHumanFigure(p) {
        ctx.save();
        const posDetails = getOpenPositionDetails();
        const squadOpen = (p.squad === 'BTC' && (posDetails.BTC.open || posDetails.SOL.open)) ||
                          (p.squad === 'ETH' && (posDetails.ETH.open || posDetails.SOL.open)) ||
                          (p.squad === 'KALSHI' && (posDetails.BTC.open || posDetails.ETH.open || posDetails.SOL.open));

        const secLeft = get15mSecondsRemaining();
        const inTwapCrunch = squadOpen && secLeft > 0 && secLeft <= 60 && p.state === 'at_desk' && p.id < 4;
        const crunchStandLift = inTwapCrunch ? 2.1 : 0;

        // Realistic Complexion & Subsurface Color Palette
        const palette = {
            Alex:   { base: '#f6cfae', highlight: '#fff6ed', contour: '#cf9877', ambient: '#8d5639', iris: '#0284c7' },
            Maya:   { base: '#e6a674', highlight: '#fbe2cc', contour: '#b87546', ambient: '#7c431e', iris: '#10b981' },
            Marcus: { base: '#7c5138', highlight: '#ba8868', contour: '#56311e', ambient: '#30180c', iris: '#4f46e5' },
            Leo:    { base: '#ecd3b9', highlight: '#fff4e8', contour: '#c69d7b', ambient: '#8b5b3a', iris: '#9333ea' },
            Sam:    { base: '#f3c7a2', highlight: '#fff3e8', contour: '#cb8e63', ambient: '#87512f', iris: '#059669' }
        }[p.name] || { base: p.skinColor, highlight: '#fff6ed', contour: '#c28e6c', ambient: '#7c431e', iris: '#0284c7' };

        // 0. Soft Raytraced Contact & Ambient Occlusion Shadow
        const shadowScale = Math.max(0.45, 1 - (p.jump / 14));
        const aoGrad = ctx.createRadialGradient(p.x, p.baseY + 10.2, 0.5, p.x, p.baseY + 10.2, 8.8 * CHAR_SCALE * shadowScale);
        aoGrad.addColorStop(0, 'rgba(2, 6, 23, 0.92)');
        aoGrad.addColorStop(0.45, 'rgba(2, 6, 23, 0.55)');
        aoGrad.addColorStop(1, 'rgba(2, 6, 23, 0)');
        ctx.fillStyle = aoGrad;
        ctx.beginPath();
        ctx.ellipse(p.x, p.baseY + 10.2, 8.8 * CHAR_SCALE * shadowScale, 2.5 * CHAR_SCALE * shadowScale, 0, 0, Math.PI * 2);
        ctx.fill();

        const currentY = p.baseY - p.jump - crunchStandLift;
        ctx.translate(p.x, currentY);
        ctx.scale(CHAR_SCALE, CHAR_SCALE);

        // Selection Aura
        if (selectedBotId === p.id) {
            ctx.save();
            ctx.strokeStyle = '#22d3ee';
            ctx.shadowColor = '#06b6d4';
            ctx.shadowBlur = 6;
            ctx.lineWidth = 1.1;
            ctx.beginPath();
            ctx.ellipse(0, 8.4, 8.2, 2.4, 0, 0, Math.PI * 2);
            ctx.stroke();
            ctx.restore();
        }

        if (p.facing === 'left') {
            ctx.scale(-1, 1);
        }

        const isWalking = p.state === 'walking';
        const isHuddling = p.state === 'huddling';
        const isUpset = p.state === 'upset' || p.state === 'researching';
        const walkCycle = p.tick * 6.5;
        const bob = isWalking
            ? Math.abs(Math.sin(walkCycle)) * -1.45
            : (isHuddling ? Math.sin(p.tick * 4.2) * 0.75 : Math.sin(p.tick * (inTwapCrunch ? 5.2 : (squadOpen ? 3.2 : 2.1))) * (inTwapCrunch ? 0.95 : 0.65));
        
        // Ribcage autonomous micro-breathing
        const breathY = Math.sin(p.tick * 2.2 + p.id) * 0.18;

        // 1. ORGANIC LIMB KINEMATICS & LEGS
        const strideA = isWalking ? Math.sin(walkCycle) * 3.8 : 0;
        const strideB = isWalking ? -Math.sin(walkCycle) * 3.8 : 0;
        const kneeLiftA = isWalking ? Math.max(0, Math.cos(walkCycle)) * -1.6 : 0;
        const kneeLiftB = isWalking ? Math.max(0, -Math.cos(walkCycle)) * -1.6 : 0;

        // Back Leg (Thigh -> Knee -> Calf)
        drawJointedLimb(ctx, -2.0, 2.5 + bob * 0.4, -2.0 + strideB * 0.55, 5.3 + kneeLiftB * 0.5, -2.2 + strideB, 7.8 + kneeLiftB, 2.6, 2.2, '#0f172a', p.pantsColor);
        // Front Leg
        drawJointedLimb(ctx, 1.8, 2.5 + bob * 0.4, 1.8 + strideA * 0.55, 5.3 + kneeLiftA * 0.5, 1.8 + strideA, 7.8 + kneeLiftA, 2.7, 2.3, p.pantsColor, p.pantsColor);

        // Modern Ergonomic Sneakers (Streamlined Silhouette + Sculpted Midsole & Outsole)
        [
            { ox: -2.4 + strideB, oy: 7.6 + kneeLiftB },
            { ox: 1.6 + strideA, oy: 7.6 + kneeLiftA }
        ].forEach(sh => {
            ctx.save();
            // Upper shoe body with gradient
            const sGrad = ctx.createLinearGradient(sh.ox - 2, sh.oy, sh.ox + 3.4, sh.oy + 1.8);
            sGrad.addColorStop(0, p.shoeColor);
            sGrad.addColorStop(1, '#090d16');
            ctx.fillStyle = sGrad;
            ctx.beginPath();
            ctx.moveTo(sh.ox - 2.0, sh.oy + 0.3);
            ctx.quadraticCurveTo(sh.ox - 1.2, sh.oy - 0.4, sh.ox + 1.1, sh.oy - 0.2);
            ctx.quadraticCurveTo(sh.ox + 3.2, sh.oy + 0.3, sh.ox + 3.5, sh.oy + 1.6);
            ctx.lineTo(sh.ox - 2.2, sh.oy + 1.6);
            ctx.closePath();
            ctx.fill();

            // Sculpted EVA Curved Midsole
            ctx.fillStyle = '#f8fafc';
            ctx.beginPath();
            ctx.moveTo(sh.ox - 2.2, sh.oy + 1.3);
            ctx.quadraticCurveTo(sh.ox + 0.8, sh.oy + 1.1, sh.ox + 3.6, sh.oy + 1.4);
            ctx.lineTo(sh.ox + 3.5, sh.oy + 1.95);
            ctx.lineTo(sh.ox - 2.2, sh.oy + 1.95);
            ctx.closePath();
            ctx.fill();

            // Rubber Grip Outsole
            ctx.fillStyle = '#020617';
            ctx.fillRect(sh.ox - 2.2, sh.oy + 1.95, 5.7, 0.45);
            ctx.restore();
        });

        // 2. HIGH-END TAILORED TORSO & APPAREL (Natural anatomical curves, folds & seams)
        ctx.save();
        const torsoGrad = ctx.createLinearGradient(-6, -5 + bob + breathY, 6, 4 + bob);
        torsoGrad.addColorStop(0, p.shirtColor);
        torsoGrad.addColorStop(0.65, p.shirtColor);
        torsoGrad.addColorStop(1, '#090d16');
        ctx.fillStyle = torsoGrad;
        ctx.beginPath();
        ctx.moveTo(-5.8, -4.5 + bob + breathY);
        ctx.quadraticCurveTo(0, -5.5 + bob + breathY, 5.8, -4.5 + bob + breathY);
        ctx.quadraticCurveTo(5.2, -0.4 + bob, 4.4, 3.4 + bob);
        ctx.quadraticCurveTo(0, 4.2 + bob, -4.4, 3.4 + bob);
        ctx.quadraticCurveTo(-5.2, -0.4 + bob, -5.8, -4.5 + bob + breathY);
        ctx.closePath();
        ctx.fill();

        // Fine Fabric Texture & Chest Creases
        ctx.strokeStyle = 'rgba(255, 255, 255, 0.12)';
        ctx.lineWidth = 0.5;
        ctx.beginPath();
        ctx.moveTo(-3.2, -1.8 + bob);
        ctx.quadraticCurveTo(0, -1.0 + bob, 3.2, -1.8 + bob);
        ctx.stroke();

        // Polished Leather Belt with Brushed Steel Buckle
        ctx.fillStyle = '#090d16';
        ctx.fillRect(-4.4, 2.6 + bob, 8.8, 1.0);
        ctx.fillStyle = '#e2e8f0';
        ctx.fillRect(-0.9, 2.4 + bob, 1.8, 1.3);
        ctx.fillStyle = '#090d16';
        ctx.fillRect(-0.4, 2.65 + bob, 0.8, 0.8);

        // BESPOKE BLAZER JACKET WITH NOTCHED LAPELS (Alex & Maya)
        if (p.jacketColor) {
            const jGrad = ctx.createLinearGradient(-6, -4 + bob, 6, 4 + bob);
            jGrad.addColorStop(0, p.jacketColor);
            jGrad.addColorStop(0.7, p.jacketColor);
            jGrad.addColorStop(1, '#020617');
            ctx.fillStyle = jGrad;

            // Left curved jacket drape
            ctx.beginPath();
            ctx.moveTo(-5.8, -4.5 + bob + breathY);
            ctx.quadraticCurveTo(-3.5, -4.5 + bob, -1.6, -4.5 + bob);
            ctx.lineTo(-2.2, 3.4 + bob);
            ctx.quadraticCurveTo(-4.2, 3.6 + bob, -4.6, 3.4 + bob);
            ctx.closePath();
            ctx.fill();

            // Right curved jacket drape
            ctx.beginPath();
            ctx.moveTo(5.8, -4.5 + bob + breathY);
            ctx.quadraticCurveTo(3.5, -4.5 + bob, 1.6, -4.5 + bob);
            ctx.lineTo(2.2, 3.4 + bob);
            ctx.quadraticCurveTo(4.2, 3.6 + bob, 4.6, 3.4 + bob);
            ctx.closePath();
            ctx.fill();

            // Lapel Crease & Fold Highlights
            ctx.strokeStyle = 'rgba(255, 255, 255, 0.22)';
            ctx.lineWidth = 0.55;
            ctx.beginPath();
            ctx.moveTo(-1.6, -4.3 + bob);
            ctx.lineTo(-2.8, 0.4 + bob);
            ctx.moveTo(1.6, -4.3 + bob);
            ctx.lineTo(2.8, 0.4 + bob);
            ctx.stroke();
        }

        // STREETWEAR HOODIE COLLAR & AGLETS (Leo)
        if (p.hoodColor) {
            ctx.fillStyle = p.hoodColor;
            ctx.beginPath();
            ctx.ellipse(0, -4.6 + bob, 4.6, 1.6, 0, 0, Math.PI * 2);
            ctx.fill();

            // Flowing hood drawstrings
            ctx.strokeStyle = '#f1f5f9';
            ctx.lineWidth = 0.6;
            ctx.beginPath();
            ctx.moveTo(-1.3, -3.8 + bob);
            ctx.quadraticCurveTo(-1.8, -1.5 + bob, -1.2, 0.3 + bob);
            ctx.moveTo(1.3, -3.8 + bob);
            ctx.quadraticCurveTo(1.8, -1.5 + bob, 1.2, 0.3 + bob);
            ctx.stroke();

            // Metallic tips (aglets)
            ctx.fillStyle = '#94a3b8';
            ctx.fillRect(-1.4, 0.3 + bob, 0.6, 0.9);
            ctx.fillRect(1.0, 0.3 + bob, 0.6, 0.9);
        }

        // QUILTED INSTITUTIONAL PUFFER VEST (Sam)
        if (p.vestColor) {
            ctx.fillStyle = p.vestColor;
            roundRect(ctx, -5.3, -4.4 + bob, 3.6, 7.8, 1.2);
            ctx.fill();
            roundRect(ctx, 1.7, -4.4 + bob, 3.6, 7.8, 1.2);
            ctx.fill();
            // Stitch channels
            ctx.strokeStyle = 'rgba(16, 185, 129, 0.35)';
            ctx.lineWidth = 0.5;
            [-1.9, 0.6].forEach(sy => {
                ctx.beginPath();
                ctx.moveTo(-5.1, sy + bob);
                ctx.lineTo(-1.8, sy + bob);
                ctx.moveTo(1.8, sy + bob);
                ctx.lineTo(5.1, sy + bob);
                ctx.stroke();
            });
        }

        // VIP QUANT LANYARD & HOLO BADGE (Alex)
        if (p.hasLanyard) {
            const sway = isWalking ? Math.sin(walkCycle) * 0.85 : 0;
            ctx.strokeStyle = '#38bdf8';
            ctx.lineWidth = 0.6;
            ctx.beginPath();
            ctx.moveTo(-1.6, -4.4 + bob);
            ctx.lineTo(0 + sway, -0.6 + bob);
            ctx.lineTo(1.6, -4.4 + bob);
            ctx.stroke();

            // Holographic VIP ID Card
            ctx.fillStyle = '#f8fafc';
            roundRect(ctx, -1.2 + sway, -0.6 + bob, 2.4, 2.8, 0.4);
            ctx.fill();
            ctx.fillStyle = '#0284c7';
            ctx.fillRect(-0.9 + sway, -0.3 + bob, 1.8, 0.9);
        }

        // SILK WINDSOR TIE & CRISP SHIRT COLLAR (Marcus)
        if (p.tieColor) {
            // White Collar points
            ctx.fillStyle = '#ffffff';
            ctx.beginPath();
            ctx.moveTo(-2.2, -4.8 + bob);
            ctx.lineTo(-0.3, -3.6 + bob);
            ctx.lineTo(-1.5, -2.8 + bob);
            ctx.closePath();
            ctx.fill();
            ctx.beginPath();
            ctx.moveTo(2.2, -4.8 + bob);
            ctx.lineTo(0.3, -3.6 + bob);
            ctx.lineTo(1.5, -2.8 + bob);
            ctx.closePath();
            ctx.fill();

            // Silk Windsor Knot + Drape
            const tieGrad = ctx.createLinearGradient(0, -4.2 + bob, 0, 2.6 + bob);
            tieGrad.addColorStop(0, p.tieColor);
            tieGrad.addColorStop(1, '#312e81');
            ctx.fillStyle = tieGrad;
            ctx.beginPath();
            ctx.moveTo(-0.9, -4.2 + bob);
            ctx.lineTo(0.9, -4.2 + bob);
            ctx.lineTo(0.6, -3.0 + bob);
            ctx.lineTo(1.3, 1.2 + bob);
            ctx.lineTo(0, 2.6 + bob);
            ctx.lineTo(-1.3, 1.2 + bob);
            ctx.lineTo(-0.6, -3.0 + bob);
            ctx.closePath();
            ctx.fill();
        }
        ctx.restore();

        // 3. ARTICULATED 2-SEGMENT ARMS & SCULPTED HANDS
        const sleeveCol = p.jacketColor || p.shirtColor;
        const forearmCol = p.hasWatch ? palette.base : sleeveCol;
        const speedMultiplier = inTwapCrunch ? 14 : (isUpset ? 11 : (squadOpen ? 11 : 7));
        const typeOsc = Math.sin(p.tick * speedMultiplier) * (squadOpen ? 1.0 : 0.78);

        let lElbow = [-4.6, -1.0 + bob], lWrist = [-2.2, 1.2 + typeOsc];
        let rElbow = [4.6, -1.0 + bob],  rWrist = [2.4, 1.2 - typeOsc];

        if (isWalking && p.carryingAsset) {
            lElbow = [-3.2, -0.8 + bob]; lWrist = [2.2, 1.0 + bob];
            rElbow = [4.2, -0.8 + bob];  rWrist = [4.2, 0.8 + bob];
        } else if (isHuddling) {
            const gest = Math.sin(p.tick * 5.5) * 1.2;
            lElbow = [-4.2, -1.0 + bob]; lWrist = [-1.2, -0.4 + gest];
            rElbow = [4.5, -1.2 + bob];  rWrist = [4.8, -1.6 - gest];
        } else if (p.state === 'celebrating') {
            lElbow = [-5.8, -5.5 + bob]; lWrist = [-5.2, -10.2 + bob];
            rElbow = [5.8, -5.5 + bob];  rWrist = [5.2, -10.2 + bob];
        } else if (p.state === 'dispensing') {
            const toss = Math.sin(p.tick * 7) * 3.2;
            lElbow = [-4.4, -1.0 + bob]; lWrist = [-2.5, 1.0 + bob];
            rElbow = [4.8, -1.2 + bob];  rWrist = [5.5 + toss, 0.5 - toss * 0.4 + bob];
        }

        drawJointedLimb(ctx, -4.8, -3.5 + bob, lElbow[0], lElbow[1], lWrist[0], lWrist[1], 2.2, 1.8, sleeveCol, forearmCol);
        drawJointedLimb(ctx, 4.8, -3.5 + bob, rElbow[0], rElbow[1], rWrist[0], rWrist[1], 2.2, 1.8, sleeveCol, forearmCol);

        // Gold Chronograph on Marcus
        if (p.hasWatch) {
            ctx.fillStyle = '#fbbf24';
            ctx.beginPath();
            ctx.arc(rWrist[0], rWrist[1] - 0.7, 0.9, 0, Math.PI * 2);
            ctx.fill();
            ctx.fillStyle = '#0f172a';
            ctx.beginPath();
            ctx.arc(rWrist[0], rWrist[1] - 0.7, 0.55, 0, Math.PI * 2);
            ctx.fill();
        }

        // Sculpted Hands & Thumbs
        [lWrist, rWrist].forEach((wr, idx) => {
            const hGrad = ctx.createRadialGradient(wr[0], wr[1], 0.2, wr[0], wr[1], 1.4);
            hGrad.addColorStop(0, palette.highlight);
            hGrad.addColorStop(0.6, palette.base);
            hGrad.addColorStop(1, palette.contour);
            ctx.fillStyle = hGrad;
            ctx.beginPath();
            ctx.arc(wr[0], wr[1], 1.25, 0, Math.PI * 2);
            ctx.fill();
            ctx.beginPath();
            ctx.arc(wr[0] + (idx === 0 ? 0.75 : -0.75), wr[1] - 0.4, 0.55, 0, Math.PI * 2);
            ctx.fill();
        });

        // 4. ANATOMICAL HEAD, ORGANIC JAWLINE & SUBSURFACE SKIN
        const headGlanceX = inTwapCrunch ? 1.1 : ((p.state === 'at_desk' && squadOpen) ? Math.sin(p.tick * 1.4 + p.id) * 0.6 : 0);

        // Neck with Sub-Mental Shadow
        const neckGrad = ctx.createLinearGradient(0, -6.6 + bob, 0, -4.2 + bob);
        neckGrad.addColorStop(0, palette.ambient);
        neckGrad.addColorStop(0.5, palette.contour);
        neckGrad.addColorStop(1, palette.base);
        ctx.fillStyle = neckGrad;
        ctx.beginPath();
        ctx.moveTo(-1.6, -6.6 + bob);
        ctx.lineTo(-1.8, -4.2 + bob);
        ctx.lineTo(1.8, -4.2 + bob);
        ctx.lineTo(1.6, -6.6 + bob);
        ctx.closePath();
        ctx.fill();

        // Ears with Inner Concha Cavity
        [-5.1, 5.1].forEach(ex => {
            ctx.fillStyle = palette.base;
            ctx.beginPath();
            ctx.ellipse(ex + headGlanceX, -9.2 + bob, 1.1, 1.6, 0, 0, Math.PI * 2);
            ctx.fill();
            ctx.fillStyle = palette.ambient;
            ctx.beginPath();
            ctx.arc(ex + headGlanceX + (ex < 0 ? 0.2 : -0.2), -9.2 + bob, 0.45, 0, Math.PI * 2);
            ctx.fill();
        });

        // Smooth Organic Cranium & Sculpted Jawline
        const faceGrad = ctx.createRadialGradient(-1.2 + headGlanceX, -11.0 + bob, 0.8, headGlanceX, -9.5 + bob, 6.8);
        faceGrad.addColorStop(0, palette.highlight);
        faceGrad.addColorStop(0.45, palette.base);
        faceGrad.addColorStop(0.85, palette.contour);
        faceGrad.addColorStop(1, palette.ambient);
        ctx.fillStyle = faceGrad;
        ctx.beginPath();
        ctx.moveTo(-5.0 + headGlanceX, -11.2 + bob);
        ctx.bezierCurveTo(-5.2 + headGlanceX, -14.6 + bob, 5.2 + headGlanceX, -14.6 + bob, 5.0 + headGlanceX, -11.2 + bob);
        ctx.bezierCurveTo(4.9 + headGlanceX, -8.6 + bob, 3.4 + headGlanceX, -6.2 + bob, headGlanceX, -6.0 + bob);
        ctx.bezierCurveTo(-3.4 + headGlanceX, -6.2 + bob, -4.9 + headGlanceX, -8.6 + bob, -5.0 + headGlanceX, -11.2 + bob);
        ctx.closePath();
        ctx.fill();

        // Monitor Ambient Rim Light along right cheek/jaw
        if (squadOpen && p.state === 'at_desk') {
            ctx.save();
            ctx.strokeStyle = 'rgba(56, 189, 248, 0.55)';
            ctx.lineWidth = 0.75;
            ctx.beginPath();
            ctx.moveTo(4.6 + headGlanceX, -11.5 + bob);
            ctx.quadraticCurveTo(4.4 + headGlanceX, -8.0 + bob, 1.6 + headGlanceX, -6.2 + bob);
            ctx.stroke();
            ctx.restore();
        }

        // Subsurface Rosy Cheek Flush
        ctx.fillStyle = 'rgba(244, 63, 94, 0.16)';
        ctx.beginPath();
        ctx.ellipse(-3.0 + headGlanceX, -8.2 + bob, 1.25, 0.75, 0, 0, Math.PI * 2);
        ctx.ellipse(3.0 + headGlanceX, -8.2 + bob, 1.25, 0.75, 0, 0, Math.PI * 2);
        ctx.fill();

        // 3D Nose Bridge & Nostril Shadow
        ctx.strokeStyle = palette.ambient;
        ctx.lineWidth = 0.6;
        ctx.beginPath();
        ctx.moveTo(0.3 + headGlanceX, -10.2 + bob);
        ctx.lineTo(0.85 + headGlanceX, -8.3 + bob);
        ctx.lineTo(0.1 + headGlanceX, -8.1 + bob);
        ctx.stroke();

        // 5. LAYERED VOLUMETRIC HAIR & ANISOTROPIC CROWN HIGHLIGHT
        ctx.save();
        const hairGrad = ctx.createLinearGradient(headGlanceX, -14.8 + bob, headGlanceX, -9.5 + bob);
        hairGrad.addColorStop(0, p.hairColor);
        hairGrad.addColorStop(0.7, p.hairColor);
        hairGrad.addColorStop(1, '#020617');
        ctx.fillStyle = hairGrad;

        // Curved organic hair silhouette
        ctx.beginPath();
        ctx.moveTo(-5.2 + headGlanceX, -10.2 + bob);
        ctx.bezierCurveTo(-5.6 + headGlanceX, -15.4 + bob, 5.6 + headGlanceX, -15.4 + bob, 5.2 + headGlanceX, -10.2 + bob);
        ctx.quadraticCurveTo(4.2 + headGlanceX, -12.4 + bob, 0 + headGlanceX, -12.0 + bob);
        ctx.quadraticCurveTo(-4.2 + headGlanceX, -12.4 + bob, -5.2 + headGlanceX, -10.2 + bob);
        ctx.closePath();
        ctx.fill();

        // Anisotropic Sheen Ring
        ctx.strokeStyle = 'rgba(255, 255, 255, 0.28)';
        ctx.lineWidth = 0.85;
        ctx.beginPath();
        ctx.arc(headGlanceX, -13.5 + bob, 3.4, Math.PI * 1.15, Math.PI * 1.85);
        ctx.stroke();

        // Maya's Flowing Dynamic Ponytail
        if (p.name === 'Maya') {
            const ponySway = isWalking ? Math.sin(walkCycle) * 1.1 : Math.sin(p.tick * 2.0) * 0.45;
            ctx.fillStyle = hairGrad;
            ctx.beginPath();
            ctx.moveTo(-4.6 + headGlanceX, -11.0 + bob);
            ctx.bezierCurveTo(-9.2 + headGlanceX, -10.5 + bob + ponySway, -8.2 + headGlanceX, -5.8 + bob + ponySway, -5.2 + headGlanceX, -7.2 + bob + ponySway);
            ctx.quadraticCurveTo(-4.8 + headGlanceX, -9.4 + bob, -4.6 + headGlanceX, -11.0 + bob);
            ctx.closePath();
            ctx.fill();
            // Cyan Hair Tie
            ctx.fillStyle = '#06b6d4';
            ctx.beginPath();
            ctx.arc(-4.9 + headGlanceX, -10.6 + bob, 0.9, 0, Math.PI * 2);
            ctx.fill();
        }

        // Leo's Studio Headphones
        if (p.hasHeadphones) {
            ctx.strokeStyle = '#c084fc';
            ctx.lineWidth = 1.1;
            ctx.beginPath();
            ctx.arc(headGlanceX, -12.2 + bob, 5.8, Math.PI * 1.05, -0.05);
            ctx.stroke();
            ctx.fillStyle = '#1e1b4b';
            ctx.strokeStyle = '#a855f7';
            ctx.lineWidth = 0.75;
            roundRect(ctx, -6.6 + headGlanceX, -11.0 + bob, 2.2, 4.0, 1.0);
            ctx.fill();
            ctx.stroke();
        }
        ctx.restore();

        // 6. DETAILED VECTOR EYES (Almond Sclera, Limbal Ring, Multi-Tone Iris, Pupil, Catchlights & Eyebrows)
        const isBlinking = (Math.sin(p.blinkTimer * 3) > 0.95);

        // Expressive Eyebrows
        ctx.strokeStyle = p.hairColor;
        ctx.lineWidth = 0.75;
        const browTilt = isUpset ? 0.5 : (p.state === 'celebrating' ? -0.45 : 0);
        ctx.beginPath();
        ctx.moveTo(-3.4 + headGlanceX, -11.1 + bob - browTilt);
        ctx.quadraticCurveTo(-2.0 + headGlanceX, -11.6 + bob, -0.7 + headGlanceX, -11.0 + bob + browTilt);
        ctx.moveTo(0.9 + headGlanceX, -11.0 + bob + browTilt);
        ctx.quadraticCurveTo(2.2 + headGlanceX, -11.6 + bob, 3.6 + headGlanceX, -11.1 + bob - browTilt);
        ctx.stroke();

        if (isBlinking) {
            ctx.strokeStyle = palette.ambient;
            ctx.lineWidth = 0.7;
            ctx.beginPath();
            ctx.moveTo(-3.2 + headGlanceX, -9.4 + bob);
            ctx.quadraticCurveTo(-2.0 + headGlanceX, -8.9 + bob, -0.9 + headGlanceX, -9.4 + bob);
            ctx.moveTo(1.1 + headGlanceX, -9.4 + bob);
            ctx.quadraticCurveTo(2.2 + headGlanceX, -8.9 + bob, 3.3 + headGlanceX, -9.4 + bob);
            ctx.stroke();
        } else if (p.state === 'celebrating') {
            ctx.strokeStyle = palette.ambient;
            ctx.lineWidth = 0.8;
            ctx.beginPath();
            ctx.arc(-2.0 + headGlanceX, -9.2 + bob, 1.15, Math.PI, 0);
            ctx.moveTo(1.1 + headGlanceX, -9.2 + bob);
            ctx.arc(2.2 + headGlanceX, -9.2 + bob, 1.15, Math.PI, 0);
            ctx.stroke();
        } else {
            [
                { ex: -2.1 + headGlanceX, ey: -9.5 + bob },
                { ex: 2.1 + headGlanceX,  ey: -9.5 + bob }
            ].forEach(eye => {
                // Sclera with soft ambient shadow
                ctx.fillStyle = '#ffffff';
                ctx.beginPath();
                ctx.ellipse(eye.ex, eye.ey, 1.3, 0.95, 0, 0, Math.PI * 2);
                ctx.fill();

                // Multi-Tone Iris with Limbal Ring
                const irisGrad = ctx.createRadialGradient(eye.ex + 0.18, eye.ey, 0.1, eye.ex + 0.18, eye.ey, 0.78);
                irisGrad.addColorStop(0, '#e0f2fe');
                irisGrad.addColorStop(0.45, palette.iris);
                irisGrad.addColorStop(0.85, palette.iris);
                irisGrad.addColorStop(1, '#020617'); // Limbal ring
                ctx.fillStyle = irisGrad;
                ctx.beginPath();
                ctx.arc(eye.ex + 0.18, eye.ey, 0.75, 0, Math.PI * 2);
                ctx.fill();

                // Pupil
                ctx.fillStyle = '#020617';
                ctx.beginPath();
                ctx.arc(eye.ex + 0.22, eye.ey, 0.36, 0, Math.PI * 2);
                ctx.fill();

                // Dual Corneal Specular Catchlights
                ctx.fillStyle = '#ffffff';
                ctx.beginPath();
                ctx.arc(eye.ex - 0.12, eye.ey - 0.32, 0.25, 0, Math.PI * 2);
                ctx.arc(eye.ex + 0.42, eye.ey + 0.22, 0.12, 0, Math.PI * 2);
                ctx.fill();

                // Eyelash Curvature
                ctx.strokeStyle = '#020617';
                ctx.lineWidth = 0.55;
                ctx.beginPath();
                ctx.arc(eye.ex, eye.ey + 0.05, 1.3, Math.PI * 1.1, Math.PI * 1.9);
                ctx.stroke();
            });
        }

        // AR Glasses with Specular Reflection (Maya)
        if (p.hasGlasses) {
            ctx.fillStyle = 'rgba(56, 189, 248, 0.22)';
            roundRect(ctx, -3.7 + headGlanceX, -10.6 + bob, 3.1, 2.3, 0.6);
            ctx.fill();
            roundRect(ctx, 0.6 + headGlanceX, -10.6 + bob, 3.1, 2.3, 0.6);
            ctx.fill();
            ctx.strokeStyle = '#38bdf8';
            ctx.lineWidth = 0.65;
            roundRect(ctx, -3.7 + headGlanceX, -10.6 + bob, 3.1, 2.3, 0.6);
            ctx.stroke();
            roundRect(ctx, 0.6 + headGlanceX, -10.6 + bob, 3.1, 2.3, 0.6);
            ctx.stroke();
            // Reflection glints
            ctx.strokeStyle = 'rgba(255, 255, 255, 0.75)';
            ctx.lineWidth = 0.5;
            ctx.beginPath();
            ctx.moveTo(-3.1 + headGlanceX, -10.2 + bob);
            ctx.lineTo(-2.2 + headGlanceX, -8.7 + bob);
            ctx.moveTo(1.2 + headGlanceX, -10.2 + bob);
            ctx.lineTo(2.1 + headGlanceX, -8.7 + bob);
            ctx.stroke();
        }

        // Market Maker Boom Headset (Sam)
        if (p.hasHeadset) {
            ctx.strokeStyle = '#94a3b8';
            ctx.lineWidth = 0.85;
            ctx.beginPath();
            ctx.arc(headGlanceX, -12.0 + bob, 5.6, Math.PI, 0);
            ctx.stroke();
            ctx.beginPath();
            ctx.moveTo(4.2 + headGlanceX, -10.8 + bob);
            ctx.quadraticCurveTo(6.8 + headGlanceX, -9.5 + bob, 6.6 + headGlanceX, -7.6 + bob);
            ctx.stroke();
            ctx.fillStyle = '#10b981';
            ctx.beginPath();
            ctx.arc(6.6 + headGlanceX, -7.6 + bob, 1.0, 0, Math.PI * 2);
            ctx.fill();
        }

        // 7. SCULPTED LIPS & NATURAL EXPRESSIONS
        if (p.state === 'celebrating') {
            ctx.fillStyle = '#ffffff';
            ctx.strokeStyle = '#e11d48';
            ctx.lineWidth = 0.6;
            ctx.beginPath();
            ctx.arc(headGlanceX, -7.2 + bob, 1.5, 0, Math.PI);
            ctx.closePath();
            ctx.fill();
            ctx.stroke();
        } else if (isUpset) {
            ctx.strokeStyle = '#9f1239';
            ctx.lineWidth = 0.65;
            ctx.beginPath();
            ctx.arc(headGlanceX, -6.3 + bob, 1.3, Math.PI + 0.25, -0.25);
            ctx.stroke();
        } else {
            // Natural upper and lower lip definition
            ctx.strokeStyle = '#be123c';
            ctx.lineWidth = 0.65;
            ctx.beginPath();
            ctx.arc(headGlanceX, -7.4 + bob, 1.35, 0.2, Math.PI - 0.2);
            ctx.stroke();
        }

        // 8. TRI-ASSET HOLOGRAPHIC DOSSIER (BTC, ETH, SOL, HARVEST)
        if (p.carryingAsset) {
            const isBtc = p.carryingAsset === 'BTC';
            const isSol = p.carryingAsset === 'SOL';
            const isHarvest = p.walkPurpose === 'early_harvest';
            const folderFill = isHarvest ? '#10b981' : (isBtc ? '#f59e0b' : (isSol ? '#a855f7' : '#6366f1'));
            const folderGlow = isHarvest ? '#34d399' : (isBtc ? '#fbbf24' : (isSol ? '#14f195' : '#818cf8'));
            const folderSym = isHarvest ? '$' : (isBtc ? '₿' : (isSol ? '◎' : 'Ξ'));

            ctx.save();
            ctx.translate(3.5, 0 + bob);
            ctx.fillStyle = folderFill;
            ctx.shadowColor = folderGlow;
            ctx.shadowBlur = 8;
            roundRect(ctx, -2, -4, 7.2, 9.2, 1.6);
            ctx.fill();

            ctx.fillStyle = '#ffffff';
            ctx.font = 'bold 5.5px sans-serif';
            ctx.textAlign = 'center';
            ctx.fillText(folderSym, 1.6, 2.5);
            ctx.shadowBlur = 0;
            ctx.restore();
        }

        // 9. THOUGHT BUBBLES
        if (p.state === 'celebrating') {
            const text = p.id === 4 ? 'HAHA! 💰' : `${p.carryingAsset || p.squad} WIN! 🎉`;
            drawThoughtBubble(ctx, 0, -17.8 + bob, text, '#fbbf24', p.facing);
        } else if (isUpset) {
            drawThoughtBubble(ctx, 0, -17.8 + bob, `${p.squad} TUNE 📈`, '#f59e0b', p.facing);
        } else if (p.state === 'dispensing') {
            drawThoughtBubble(ctx, 0, -17.8 + bob, 'PAYOUT 💵', '#10b981', p.facing);
        } else if (p.state === 'filling') {
            const fillTxt = p.walkPurpose === 'early_harvest_fill' ? 'CASHED! 💵' : `${p.carryingAsset || ''} FILLED!`.trim();
            drawThoughtBubble(ctx, 0, -17.8 + bob, fillTxt, '#10b981', p.facing);
        } else if (p.state === 'spotted') {
            const sideLbl = p.orderSide || 'BUY';
            const symChar = p.carryingAsset === 'BTC' ? '₿' : (p.carryingAsset === 'SOL' ? '◎' : 'Ξ');
            const symColor = p.carryingAsset === 'BTC' ? '#fbbf24' : (p.carryingAsset === 'SOL' ? '#14f195' : '#818cf8');
            drawThoughtBubble(ctx, 0, -17.8 + bob, `! ${symChar} ${sideLbl}`, symColor, p.facing);
        } else if (p.busyBubbleText && p.busyBubbleUntil > Date.now()) {
            drawThoughtBubble(ctx, 0, -17.8 + bob, p.busyBubbleText, p.busyBubbleColor || '#38bdf8', p.facing);
        }

        ctx.restore();
    }

    function drawThoughtBubble(c, x, y, text, color, facing) {
        c.save();
        if (facing === 'left') {
            c.scale(-1, 1);
        }
        c.font = 'bold 6.2px monospace';
        const textWidth = c.measureText(text).width;
        c.fillStyle = 'rgba(15, 23, 42, 0.94)';
        c.strokeStyle = color;
        c.lineWidth = 0.85;
        roundRect(c, x - textWidth / 2 - 3.2, y - 6.2, textWidth + 6.4, 8.4, 2.2);
        c.fill();
        c.stroke();
        c.fillStyle = color;
        c.textAlign = 'center';
        c.fillText(text, x, y);
        c.restore();
    }

    function updateHuman(p) {
        if (p.state === 'walking') {
            const isFastSprint = p.walkPurpose === 'early_harvest';
            const speed = isFastSprint ? 1.05 : ((p.walkPurpose === 'huddle' || p.walkPurpose === 'mm_check' || p.walkPurpose === 'return_home') ? 0.65 : 0.78);
            if (isFastSprint && Math.random() < 0.65) {
                afterimages.push({
                    x: p.x,
                    y: p.baseY,
                    color: '#10b981',
                    alpha: 0.48
                });
            }
            if (p.x < p.walkTarget) {
                p.facing = 'right';
                p.x = Math.min(p.walkTarget, p.x + speed);
            } else if (p.x > p.walkTarget) {
                p.facing = 'left';
                p.x = Math.max(p.walkTarget, p.x - speed);
            }

            if (Math.abs(p.x - p.walkTarget) < 0.5) {
                p.x = p.walkTarget;
                onWalkComplete(p);
            }
        } else if (p.state === 'celebrating') {
            p.jump = Math.abs(Math.sin(p.tick * 4.2)) * 6.2;
        } else {
            p.jump = 0;
        }
    }

    function onWalkComplete(p) {
        const asset = p.carryingAsset;

        // Case A: Squad teammate huddle or Kalshi orderbook check completed outbound leg
        if (p.id < 4 && (p.walkPurpose === 'huddle' || p.walkPurpose === 'mm_check') && Math.abs(p.x - p.stationX) > 6) {
            const isMmCheck = p.walkPurpose === 'mm_check';
            p.state = 'huddling';
            p.facing = isMmCheck ? 'right' : (p.id % 2 === 1 ? 'left' : 'right');
            spawnSparks(p.x, p.baseY - 4, p.squad === 'BTC' ? '#fbbf24' : '#38bdf8');

            if (isMmCheck && humans[4].state === 'at_desk') {
                spawnTransferBeam(p.x, p.baseY - 6, humans[4].x - 8, humans[4].baseY - 6, '#38bdf8');
                setBusyBubble(humans[4], 'LIQ OK 📊', '#10b981', 1600);
            }

            const tId = setTimeout(() => {
                if (p.state === 'huddling') {
                    p.walkPurpose = 'return_home';
                    p.walkTarget = p.stationX;
                    p.state = 'walking';
                }
            }, 1750);
            huddleTimeouts.push(tId);
            return;
        }

        // Case B: Mid-Candle Early AI Profit Harvest Sprint to Sam
        if (p.id < 4 && p.walkPurpose === 'early_harvest' && Math.abs(p.x - p.stationX) > 15) {
            const targetStation = (asset === 'ETH') ? 'ETH' : (asset === 'BTC' ? 'BTC' : 'BOTH');
            p.carryingAsset = null;
            spawnTransferBeam(p.x + 4, p.baseY - 4, humans[4].x - 6, humans[4].baseY - 6, '#10b981');
            spawnSparks(humans[4].x - 6, humans[4].baseY, '#10b981');
            throwTargetedGreenCash(humans[4].x, humans[4].baseY - 2, targetStation);
            setTimeout(() => throwTargetedGreenCash(humans[4].x, humans[4].baseY - 2, targetStation), 220);

            if (humans[4].state !== 'dispensing' && humans[4].state !== 'celebrating') {
                humans[4].walkPurpose = 'early_harvest_fill';
                humans[4].state = 'filling';
                if (samFillResetTimeout) clearTimeout(samFillResetTimeout);
                samFillResetTimeout = setTimeout(() => {
                    if (humans[4].state === 'filling') {
                        humans[4].walkPurpose = null;
                        humans[4].carryingAsset = null;
                        humans[4].state = 'at_desk';
                    }
                }, 1600);
            }

            p.walkPurpose = 'return_home';
            p.walkTarget = p.stationX;
            p.state = 'walking';
            return;
        }

        // Case C: Real Order Delivery to Kalshi Market Maker (Sam)
        if (p.id < 4 && Math.abs(p.x - p.stationX) > 15 && p.walkPurpose !== 'return_home') {
            p.carryingAsset = null;
            const sparkCol = asset === 'BTC' ? '#fbbf24' : (asset === 'SOL' ? '#14f195' : '#818cf8');
            spawnTransferBeam(p.x + 4, p.baseY - 4, humans[4].x - 6, humans[4].baseY - 6, sparkCol);
            spawnSparks(humans[4].x - 6, humans[4].baseY, sparkCol);

            if (humans[4].state !== 'dispensing' && humans[4].state !== 'celebrating') {
                humans[4].walkPurpose = null;
                humans[4].carryingAsset = asset || 'ORDER';
                humans[4].state = 'filling';
                if (samFillResetTimeout) clearTimeout(samFillResetTimeout);
                samFillResetTimeout = setTimeout(() => {
                    if (humans[4].state === 'filling') {
                        humans[4].carryingAsset = null;
                        humans[4].state = 'at_desk';
                    }
                }, 1400);
            }

            p.walkPurpose = 'return_home';
            p.walkTarget = p.stationX;
            p.state = 'walking';
        } else if (Math.abs(p.x - p.stationX) <= 15) {
            p.x = p.stationX;
            p.facing = (p.id === 4) ? 'left' : 'right';
            p.carryingAsset = null;
            p.walkPurpose = null;
            p.state = 'at_desk';
        }
    }

    function setBusyBubble(bot, text, color, durationMs) {
        if (!bot) return;
        bot.busyBubbleText = text;
        bot.busyBubbleColor = color;
        bot.busyBubbleUntil = Date.now() + (durationMs || 2300);
    }

    function recallAllHuddlingBotsToDesks() {
        clearHuddleTimeouts();
        for (let i = 0; i < 4; i++) {
            const h = humans[i];
            if (h.state === 'huddling' || (h.state === 'walking' && (h.walkPurpose === 'huddle' || h.walkPurpose === 'mm_check'))) {
                h.carryingAsset = null;
                h.walkPurpose = 'return_home';
                h.walkTarget = h.stationX;
                h.state = 'walking';
            }
        }
    }

    function runBusyFloorTick() {
        if (!isCryptoUniverse()) return;
        const inSettlement = humans.some(h => h.state === 'celebrating' || h.state === 'dispensing' || h.state === 'upset');
        if (inSettlement || cashRainInterval) return;

        busyTickCounter++;
        const pos = getOpenPositionDetails();
        const btcOpen = pos.BTC.open;
        const ethOpen = pos.ETH.open;
        const solOpen = pos.SOL.open;
        const anyOpen = btcOpen || ethOpen || solOpen;
        const now = Date.now();
        const secLeft = get15mSecondsRemaining();
        const inCrunch = secLeft > 0 && secLeft <= 60;

        ['BTC', 'ETH', 'SOL'].forEach(assetKey => {
            const pObj = pos[assetKey];
            if (!pObj.open) {
                lastAnnouncedRatchetTier[assetKey] = 0;
                return;
            }
            if (pObj.ratchetTier > 0 && (lastAnnouncedRatchetTier[assetKey] === 0 || pObj.ratchetTier < lastAnnouncedRatchetTier[assetKey])) {
                lastAnnouncedRatchetTier[assetKey] = pObj.ratchetTier;
                const specialist = (assetKey === 'BTC') ? humans[1] : humans[3];
                setBusyBubble(specialist, pObj.ratchetLabel, '#fbbf24', 2800);
                spawnSparks(specialist.stationX, 24, '#fbbf24');
            }
        });

        if (btcOpen) {
            const alex = humans[0];
            const maya = humans[1];
            const pnlStr = `${pos.BTC.pnl >= 0 ? '+' : '-'}$${Math.abs(pos.BTC.pnl).toFixed(2)}`;
            const pnlColor = pos.BTC.pnl >= 0 ? '#10b981' : '#f59e0b';
            const bFloor = pos.BTC.floor;
            const bMax = pos.BTC.maxSeen;
            const btcCallouts = inCrunch ? [
                { bot: alex, text: `⏱️ ${secLeft}s TWAP ${pnlStr}`, color: '#fbbf24' },
                { bot: maya, text: bFloor > 0 ? `FLOOR $${bFloor.toFixed(2)} 🔒` : `FINAL ${secLeft}s ⚡`, color: '#10b981' }
            ] : [
                { bot: alex, text: `₿ ${pnlStr} ${pos.BTC.pnl >= 0 ? '🔥' : '🛡️'}`, color: pnlColor },
                { bot: maya, text: bFloor > 0 ? `RATCHET $${bFloor.toFixed(2)} 🔒` : '5-TIER ARMED 🧠', color: '#10b981' },
                { bot: alex, text: bMax > pos.BTC.entry ? `PEAK $${bMax.toFixed(2)} 🎯` : 'CVD FLOW ▲', color: '#38bdf8' },
                { bot: maya, text: `HOLD ₿ ${pos.BTC.side}`, color: '#fbbf24' },
                { bot: alex, text: bFloor > pos.BTC.entry ? 'FLOOR LOCKED 🔒' : 'VWAP HOLD 📊', color: '#10b981' },
                { bot: maya, text: pos.BTC.peakGainPct >= 0.20 ? 'TIER 3 LOCK 🛡️' : 'CUSHION $35 OK', color: '#38bdf8' }
            ];
            const pick = btcCallouts[busyTickCounter % btcCallouts.length];
            if (pick.bot.state === 'at_desk' || pick.bot.state === 'huddling') {
                setBusyBubble(pick.bot, pick.text, pick.color, 2100);
                if (Math.random() < 0.45) spawnSparks(pick.bot.stationX - 5, 26, pick.color);
            }
        }

        if (ethOpen) {
            const marcus = humans[2];
            const leo = humans[3];
            const pnlStr = `${pos.ETH.pnl >= 0 ? '+' : '-'}$${Math.abs(pos.ETH.pnl).toFixed(2)}`;
            const pnlColor = pos.ETH.pnl >= 0 ? '#10b981' : '#f59e0b';
            const eFloor = pos.ETH.floor;
            const eMax = pos.ETH.maxSeen;
            const ethCallouts = inCrunch ? [
                { bot: marcus, text: `⏱️ ${secLeft}s TWAP ${pnlStr}`, color: '#fbbf24' },
                { bot: leo, text: eFloor > 0 ? `FLOOR $${eFloor.toFixed(2)} 🔒` : `CF-TWAP ${secLeft}s ⚡`, color: '#10b981' }
            ] : [
                { bot: marcus, text: `Ξ ${pnlStr} ${pos.ETH.pnl >= 0 ? '🔥' : '🛡️'}`, color: pnlColor },
                { bot: leo, text: eFloor > 0 ? `RATCHET $${eFloor.toFixed(2)} 🔒` : '5-TIER ARMED 🧠', color: '#10b981' },
                { bot: marcus, text: eMax > pos.ETH.entry ? `PEAK $${eMax.toFixed(2)} 🎯` : `HOLD Ξ ${pos.ETH.side}`, color: '#818cf8' },
                { bot: leo, text: pos.ETH.currentBid >= 0.88 ? 'DEEP ITM 100¢ 💎' : 'CUSHION $3.50 OK', color: '#38bdf8' },
                { bot: marcus, text: eFloor > pos.ETH.entry ? 'BREAKEVEN+ ✅' : 'OB FLOW ▲', color: '#10b981' },
                { bot: leo, text: 'NO-CHOP LOCK ⚡', color: '#c084fc' }
            ];
            const pick = ethCallouts[(busyTickCounter + 1) % ethCallouts.length];
            if (pick.bot.state === 'at_desk' || pick.bot.state === 'huddling') {
                setBusyBubble(pick.bot, pick.text, pick.color, 2100);
                if (Math.random() < 0.45) spawnSparks(pick.bot.stationX - 5, 26, pick.color);
            }
        }

        if (solOpen && (!btcOpen || !ethOpen || busyTickCounter % 3 === 2)) {
            const leo = humans[3];
            const maya = humans[1];
            const pnlStr = `${pos.SOL.pnl >= 0 ? '+' : '-'}$${Math.abs(pos.SOL.pnl).toFixed(2)}`;
            const pnlColor = pos.SOL.pnl >= 0 ? '#14f195' : '#f59e0b';
            const sFloor = pos.SOL.floor;
            const solCallouts = [
                { bot: leo, text: `◎ ${pnlStr} ${pos.SOL.pnl >= 0 ? '🔥' : '🛡️'}`, color: pnlColor },
                { bot: maya, text: sFloor > 0 ? `◎ FLOOR $${sFloor.toFixed(2)} 🔒` : '◎ CUSHION $0.35', color: '#14f195' },
                { bot: leo, text: `HOLD ◎ ${pos.SOL.side}`, color: '#c084fc' },
                { bot: maya, text: 'SOL FLOW ▲', color: '#14f195' }
            ];
            const pick = solCallouts[busyTickCounter % solCallouts.length];
            if (pick.bot.state === 'at_desk') {
                setBusyBubble(pick.bot, pick.text, pick.color, 2100);
            }
        }

        if (anyOpen && busyTickCounter % 3 === 0 && humans[4].state === 'at_desk') {
            const mmMsgs = inCrunch
                ? [`TWAP ${secLeft}s ⏱️`, 'CF-INDEX LIVE', 'SETTLE LOCK 🔒']
                : ['AI RATIO OK 🧠', 'MM HEDGING', 'BOOK LIVE 📊', 'FLOOR WATCH 🔒', 'SPREAD 1¢', 'LIQ READY'];
            setBusyBubble(humans[4], mmMsgs[busyTickCounter % mmMsgs.length], inCrunch ? '#fbbf24' : '#10b981', 1900);
        }

        if (anyOpen && !inCrunch && (now - lastMicroMoveTime > 16000)) {
            const anyWalking = humans.slice(0, 4).some(h => h.state !== 'at_desk');
            if (!anyWalking) {
                lastMicroMoveTime = now;
                if (btcOpen && (!ethOpen || busyTickCounter % 2 === 0)) {
                    if (busyTickCounter % 4 === 0) {
                        const alex = humans[0];
                        alex.walkPurpose = 'mm_check';
                        alex.walkTarget = humans[4].stationX - 36;
                        alex.state = 'walking';
                        setBusyBubble(alex, 'DEPTH? 👀', '#38bdf8', 2400);
                    } else {
                        const maya = humans[1];
                        maya.walkPurpose = 'huddle';
                        maya.walkTarget = humans[0].stationX + 15;
                        maya.state = 'walking';
                        const huddleMsg = pos.BTC.floor > 0 ? 'RATCHET OK? 🔒' : 'SYNC ₿ 📊';
                        setBusyBubble(maya, huddleMsg, '#fbbf24', 2500);
                        setBusyBubble(humans[0], pos.BTC.floor > 0 ? 'FLOOR SET ✅' : 'EDGE OK ⚡', '#10b981', 2500);
                    }
                } else if (ethOpen) {
                    if (busyTickCounter % 4 === 1) {
                        const leo = humans[3];
                        leo.walkPurpose = 'mm_check';
                        leo.walkTarget = humans[4].stationX - 26;
                        leo.state = 'walking';
                        setBusyBubble(leo, 'Ξ DEPTH? 👀', '#818cf8', 2400);
                    } else {
                        const leo = humans[3];
                        leo.walkPurpose = 'huddle';
                        leo.walkTarget = humans[2].stationX + 15;
                        leo.state = 'walking';
                        const huddleMsg = pos.ETH.floor > 0 ? 'RATCHET LOCK? 🔒' : 'SYNC Ξ 📊';
                        setBusyBubble(leo, huddleMsg, '#818cf8', 2500);
                        setBusyBubble(humans[2], pos.ETH.currentBid >= 0.88 ? 'HOLD 100¢ 💎' : 'FLOW OK ⚡', '#38bdf8', 2500);
                    }
                } else if (solOpen) {
                    const leo = humans[3];
                    leo.walkPurpose = 'huddle';
                    leo.walkTarget = humans[1].stationX + 15;
                    leo.state = 'walking';
                    setBusyBubble(leo, 'SOL TRAIL? 🚀', '#14f195', 2500);
                    setBusyBubble(humans[1], 'HARVEST ON 🧠', '#10b981', 2500);
                }
            }
        }

        if (!anyOpen && busyTickCounter % 3 === 0) {
            const scanIdx = (busyTickCounter / 3) % 4 | 0;
            const scanBot = humans[scanIdx];
            if (scanBot && scanBot.state === 'at_desk') {
                const scanMsgs = ['SCAN 15M 🔍', 'AI ARMED 🧠', 'WAIT CUSHION', 'CHECK RVOL', 'TAPE SCAN 📊'];
                setBusyBubble(scanBot, scanMsgs[busyTickCounter % scanMsgs.length], '#64748b', 1800);
            }
        }
    }

    function sendBotWithOrder(botIdx, asset, side, targetOffset, delayMs) {
        const bot = humans[botIdx];
        if (!bot) return;
        bot.walkPurpose = 'order_delivery';
        bot.busyBubbleUntil = 0;
        bot.orderSide = String(side || 'BUY').toUpperCase();
        bot.carryingAsset = asset;
        bot.state = 'spotted';
        bot.jump = 0;
        const sparkCol = asset === 'BTC' ? '#fbbf24' : (asset === 'SOL' ? '#14f195' : '#818cf8');
        spawnSparks(bot.x, bot.baseY, sparkCol);
        setTimeout(() => {
            if (!humans[4].stationX) initLayout();
            bot.state = 'walking';
            bot.walkTarget = humans[4].stationX - targetOffset;
        }, delayMs);
    }

    function triggerOrderDelivery(assetInput, tradeId, sideInfo) {
        if (tradeId != null && tradeId !== '') {
            const tidKey = String(tradeId);
            if (animatedTradeIds.has(tidKey)) return;
            animatedTradeIds.add(tidKey);
        }

        clearHuddleTimeouts();
        const norm = String(assetInput || 'BTC').toUpperCase();
        const now = Date.now();

        const dispatchSol = (norm === 'SOL');
        const dispatchBtc = (!dispatchSol && (norm === 'BTC' || norm === 'BOTH' || (!norm.includes('ETH'))));
        const dispatchEth = (norm === 'ETH' || norm === 'BOTH');

        if (dispatchBtc && (now - lastOrderDeliveryByAsset.BTC > 1800)) {
            lastOrderDeliveryByAsset.BTC = now;
            const btcSide = (typeof sideInfo === 'object' && sideInfo !== null) ? (sideInfo.BTC || 'YES') : (sideInfo || 'YES');
            sendBotWithOrder(0, 'BTC', btcSide, 32, 150);
            sendBotWithOrder(1, 'BTC', btcSide, 18, 420);
        }

        if (dispatchEth && (now - lastOrderDeliveryByAsset.ETH > 1800)) {
            lastOrderDeliveryByAsset.ETH = now;
            const ethSide = (typeof sideInfo === 'object' && sideInfo !== null) ? (sideInfo.ETH || 'YES') : (sideInfo || 'YES');
            sendBotWithOrder(2, 'ETH', ethSide, 25, dispatchBtc ? 280 : 150);
            sendBotWithOrder(3, 'ETH', ethSide, 12, dispatchBtc ? 560 : 420);
        }

        if (dispatchSol && (now - (lastOrderDeliveryByAsset.SOL || 0) > 1800)) {
            lastOrderDeliveryByAsset.SOL = now;
            const solSide = (typeof sideInfo === 'object' && sideInfo !== null) ? (sideInfo.SOL || 'YES') : (sideInfo || 'YES');
            sendBotWithOrder(1, 'SOL', solSide, 22, 150);
            sendBotWithOrder(3, 'SOL', solSide, 12, 380);
        }
    }

    function triggerEarlyHarvest(assetInput, pnlAmount, exitReason) {
        clearHuddleTimeouts();
        const norm = String(assetInput || 'BTC').toUpperCase();
        const botIdx = norm === 'ETH' ? 3 : (norm === 'SOL' ? 3 : 1);
        const bot = humans[botIdx];
        if (!bot) return;

        if (!humans[4].stationX) initLayout();
        const pnlVal = parseFloat(pnlAmount || 0) || 0;
        const pnlTag = pnlVal > 0 ? `+$${pnlVal.toFixed(2)}` : 'PROFIT';
        bot.walkPurpose = 'early_harvest';
        bot.carryingAsset = norm;
        bot.harvestPnl = pnlVal;
        bot.state = 'walking';
        bot.walkTarget = humans[4].stationX - 18;
        setBusyBubble(bot, `HARVEST ${pnlTag} 🔒`, '#10b981', 3000);
        spawnSparks(bot.x, bot.baseY, '#10b981');
    }

    function triggerSettlement(outcomesInput) {
        let outcomes = { btc: null, eth: null, sol: null };
        if (typeof outcomesInput === 'string') {
            if (outcomesInput === 'btc_win_eth_loss') outcomes = { btc: 'win', eth: 'loss', sol: null };
            else if (outcomesInput === 'btc_loss_eth_win') outcomes = { btc: 'loss', eth: 'win', sol: null };
            else if (outcomesInput === 'both_win') outcomes = { btc: 'win', eth: 'win', sol: null };
            else if (outcomesInput === 'both_loss') outcomes = { btc: 'loss', eth: 'loss', sol: null };
            else if (outcomesInput === 'sol_win') outcomes = { btc: null, eth: null, sol: 'win' };
            else if (outcomesInput === 'sol_loss') outcomes = { btc: null, eth: null, sol: 'loss' };
        } else if (outcomesInput && typeof outcomesInput === 'object') {
            outcomes.btc = outcomesInput.btc || null;
            outcomes.eth = outcomesInput.eth || null;
            outcomes.sol = outcomesInput.sol || null;
        }

        if (!outcomes.btc && !outcomes.eth && !outcomes.sol) return;

        recallAllHuddlingBotsToDesks();

        function waitForTradersAtDesks() {
            const stillWalking = humans.slice(0, 4).some(h => h.state === 'walking' || h.state === 'spotted' || h.state === 'huddling' || Math.abs(h.x - h.stationX) > 2);
            if (stillWalking) {
                setTimeout(waitForTradersAtDesks, 120);
                return;
            }

            for (let i = 0; i < 4; i++) {
                humans[i].x = humans[i].stationX;
                humans[i].facing = 'right';
                humans[i].carryingAsset = null;
                humans[i].walkPurpose = null;
                humans[i].busyBubbleUntil = 0;
            }
            humans[4].busyBubbleUntil = 0;

            setTimeout(() => {
                applySettlementVisuals(outcomes);
            }, 250);
        }

        waitForTradersAtDesks();
    }

    function applySettlementVisuals(outcomes) {
        if (cashRainInterval) {
            clearInterval(cashRainInterval);
            cashRainInterval = null;
        }
        if (settlementResetTimeout) {
            clearTimeout(settlementResetTimeout);
            settlementResetTimeout = null;
        }

        const btcWon = outcomes.btc === 'win';
        const btcLost = outcomes.btc === 'loss';
        const ethWon = outcomes.eth === 'win';
        const ethLost = outcomes.eth === 'loss';
        const solWon = outcomes.sol === 'win';
        const solLost = outcomes.sol === 'loss';

        if (btcWon || (solWon && !btcLost)) {
            humans[0].state = 'celebrating';
            humans[1].state = 'celebrating';
        } else if (btcLost || (solLost && !btcWon)) {
            humans[0].state = 'upset';
            humans[1].state = 'upset';
        } else {
            humans[0].state = 'at_desk';
            humans[1].state = 'at_desk';
        }

        if (ethWon || (solWon && !ethLost)) {
            humans[2].state = 'celebrating';
            humans[3].state = 'celebrating';
        } else if (ethLost || (solLost && !ethWon)) {
            humans[2].state = 'upset';
            humans[3].state = 'upset';
        } else {
            humans[2].state = 'at_desk';
            humans[3].state = 'at_desk';
        }

        if ((btcWon && ethWon) || (solWon && (btcWon || ethWon))) {
            humans[4].state = 'dispensing';
            cashRainInterval = setInterval(() => {
                throwTargetedGreenCash(humans[4].x, humans[4].baseY - 2, 'BOTH');
            }, 250);
        } else if (btcWon && !ethWon) {
            humans[4].state = 'dispensing';
            cashRainInterval = setInterval(() => {
                throwTargetedGreenCash(humans[4].x, humans[4].baseY - 2, 'BTC');
            }, 250);
        } else if (!btcWon && ethWon) {
            humans[4].state = 'dispensing';
            cashRainInterval = setInterval(() => {
                throwTargetedGreenCash(humans[4].x, humans[4].baseY - 2, 'ETH');
            }, 250);
        } else if (solWon) {
            humans[4].state = 'dispensing';
            cashRainInterval = setInterval(() => {
                throwTargetedGreenCash(humans[4].x, humans[4].baseY - 2, 'BOTH');
            }, 250);
        } else if (btcLost || ethLost || solLost) {
            humans[4].state = 'celebrating';
        }

        settlementResetTimeout = setTimeout(() => {
            if (cashRainInterval) {
                clearInterval(cashRainInterval);
                cashRainInterval = null;
            }
            humans.forEach(h => {
                h.state = 'at_desk';
                h.x = h.stationX;
                h.facing = (h.id === 4) ? 'left' : 'right';
                h.carryingAsset = null;
                h.walkPurpose = null;
                h.jump = 0;
            });
        }, 5500);
    }

    function ensureDossierCardElement() {
        let el = document.getElementById('crypto-floor-bot-dossier');
        if (el) return el;
        el = document.createElement('div');
        el.id = 'crypto-floor-bot-dossier';
        el.style.cssText = 'position:fixed;z-index:99999;display:none;width:270px;background:rgba(9,14,26,0.97);border:1px solid rgba(56,189,248,0.45);border-radius:12px;padding:10px 12px;box-shadow:0 14px 34px rgba(0,0,0,0.75);backdrop-filter:blur(12px);color:#f8fafc;font-family:ui-monospace,SFMono-Regular,Menlo,Monaco,Consolas,monospace;font-size:11px;pointer-events:auto;';
        document.body.appendChild(el);

        document.addEventListener('click', function(ev) {
            if (!el || el.style.display === 'none') return;
            if (el.contains(ev.target)) return;
            if (canvas && canvas.contains(ev.target)) return;
            closeBotDossier();
        });
        return el;
    }

    function closeBotDossier() {
        selectedBotId = null;
        if (popoverAutoRefreshTimer) {
            clearInterval(popoverAutoRefreshTimer);
            popoverAutoRefreshTimer = null;
        }
        const el = document.getElementById('crypto-floor-bot-dossier');
        if (el) el.style.display = 'none';
    }

    function renderBotDossierContent(botId) {
        const el = ensureDossierCardElement();
        const bot = humans[botId];
        if (!bot || !el) return;

        const pos = getOpenPositionDetails();
        const secLeft = get15mSecondsRemaining();
        const minPart = Math.floor(secLeft / 60);
        const secPart = String(secLeft % 60).padStart(2, '0');
        const clockStr = `${minPart}:${secPart}`;

        let badgeColor = '#38bdf8';
        let primaryAsset = 'BTC';
        let secondaryAsset = null;
        if (bot.id === 0) { badgeColor = '#f59e0b'; primaryAsset = 'BTC'; }
        else if (bot.id === 1) { badgeColor = '#fbbf24'; primaryAsset = 'BTC'; secondaryAsset = 'SOL'; }
        else if (bot.id === 2) { badgeColor = '#6366f1'; primaryAsset = 'ETH'; }
        else if (bot.id === 3) { badgeColor = '#a855f7'; primaryAsset = 'ETH'; secondaryAsset = 'SOL'; }
        else if (bot.id === 4) { badgeColor = '#10b981'; primaryAsset = 'KALSHI'; }

        let bodyHtml = '';
        if (bot.id === 4) {
            const openCount = (pos.BTC.open ? 1 : 0) + (pos.ETH.open ? 1 : 0) + (pos.SOL.open ? 1 : 0);
            const totalOpenPnl = (pos.BTC.open ? pos.BTC.pnl : 0) + (pos.ETH.open ? pos.ETH.pnl : 0) + (pos.SOL.open ? pos.SOL.pnl : 0);
            bodyHtml = `
                <div style="display:flex;justify-content:space-between;margin-bottom:4px;"><span style="color:#94a3b8;">Orderbook Stream:</span><span style="color:#10b981;font-weight:700;">KALSHI WS LIVE (1¢)</span></div>
                <div style="display:flex;justify-content:space-between;margin-bottom:4px;"><span style="color:#94a3b8;">Active 15m Books:</span><span style="color:#f8fafc;font-weight:700;">${openCount} Open / ${clockStr} left</span></div>
                <div style="display:flex;justify-content:space-between;margin-bottom:4px;"><span style="color:#94a3b8;">Net Open Desk PnL:</span><span style="color:${totalOpenPnl >= 0 ? '#10b981' : '#f43f5e'};font-weight:700;">${totalOpenPnl >= 0 ? '+' : '-'}$${Math.abs(totalOpenPnl).toFixed(2)}</span></div>
                <div style="display:flex;justify-content:space-between;"><span style="color:#94a3b8;">Session Dispensed:</span><span style="color:#34d399;font-weight:700;">+$${pos.sessionPayouts.toFixed(2)} (${pos.sessionTradesClosed} settled)</span></div>
            `;
        } else {
            const pData = (secondaryAsset && pos[secondaryAsset].open && !pos[primaryAsset].open) ? pos[secondaryAsset] : pos[primaryAsset];
            const activeSym = (secondaryAsset && pos[secondaryAsset].open && !pos[primaryAsset].open) ? secondaryAsset : primaryAsset;
            const cushionTarget = activeSym === 'BTC' ? '$35 / $75' : (activeSym === 'ETH' ? '$3.50 / $7.50' : '$0.35 / $0.75');
            const pnlCol = pData.pnl >= 0 ? '#10b981' : '#f43f5e';
            const statusStr = pData.open ? `${pData.side} × ${pData.contracts} @ $${pData.entry.toFixed(2)}` : 'SCANNING 15M TAPE';
            const pnlStr = pData.open ? `${pData.pnl >= 0 ? '+' : '-'}$${Math.abs(pData.pnl).toFixed(2)} (Bid $${pData.currentBid.toFixed(2)})` : 'FLAT / WAITING EDGE';
            const ratchetStr = pData.open ? (pData.floor > 0 ? `$${pData.floor.toFixed(2)} (${pData.ratchetLabel})` : pData.ratchetLabel) : '5-TIER ARMED';
            const streakStr = `${pData.streak}W Streak (${pData.wins}W - ${pData.losses}L)`;

            bodyHtml = `
                <div style="display:flex;justify-content:space-between;margin-bottom:4px;"><span style="color:#94a3b8;">Desk Assignment:</span><span style="color:#f8fafc;font-weight:700;">${activeSym} 15m (${clockStr})</span></div>
                <div style="display:flex;justify-content:space-between;margin-bottom:4px;"><span style="color:#94a3b8;">Position:</span><span style="color:#38bdf8;font-weight:700;">${statusStr}</span></div>
                <div style="display:flex;justify-content:space-between;margin-bottom:4px;"><span style="color:#94a3b8;">Live PnL / Bid:</span><span style="color:${pData.open ? pnlCol : '#94a3b8'};font-weight:700;">${pnlStr}</span></div>
                <div style="display:flex;justify-content:space-between;margin-bottom:4px;"><span style="color:#94a3b8;">AI Ratchet Floor:</span><span style="color:#fbbf24;font-weight:700;">${ratchetStr}</span></div>
                <div style="display:flex;justify-content:space-between;margin-bottom:4px;"><span style="color:#94a3b8;">Cushion / Disaster:</span><span style="color:#cbd5e1;">${cushionTarget}</span></div>
                <div style="display:flex;justify-content:space-between;"><span style="color:#94a3b8;">Squad Record:</span><span style="color:#10b981;font-weight:700;">${streakStr} ${pData.streak >= 2 ? '🔥' : ''}</span></div>
            `;

            if (secondaryAsset && pos[secondaryAsset].open && pos[primaryAsset].open) {
                const sData = pos[secondaryAsset];
                bodyHtml += `
                    <div style="margin-top:6px;padding-top:6px;border-top:1px dashed rgba(148,163,184,0.2);display:flex;justify-content:space-between;">
                        <span style="color:#14f195;font-weight:700;">◎ SOL Co-Pilot:</span>
                        <span style="color:${sData.pnl >= 0 ? '#14f195' : '#f43f5e'};font-weight:700;">${sData.side} ${sData.pnl >= 0 ? '+' : '-'}$${Math.abs(sData.pnl).toFixed(2)}</span>
                    </div>
                `;
            }
        }

        el.innerHTML = `
            <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:7px;padding-bottom:5px;border-bottom:1px solid rgba(148,163,184,0.2);">
                <div style="display:flex;align-items:center;gap:6px;">
                    <span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:${badgeColor};box-shadow:0 0 8px ${badgeColor};"></span>
                    <strong style="font-size:12px;color:#ffffff;">${bot.name}</strong>
                    <span style="font-size:9.5px;color:#94a3b8;">• ${bot.roleTitle}</span>
                </div>
                <button type="button" id="close-bot-dossier-btn" style="background:none;border:none;color:#94a3b8;cursor:pointer;font-size:12px;line-height:1;padding:0 2px;">✕</button>
            </div>
            ${bodyHtml}
        `;

        const closeBtn = document.getElementById('close-bot-dossier-btn');
        if (closeBtn) {
            closeBtn.onclick = function(e) {
                e.stopPropagation();
                closeBotDossier();
            };
        }
    }

    function handleCanvasTap(ev) {
        if (!canvas || !isCryptoUniverse()) return;
        const rect = canvas.getBoundingClientRect();
        const clientX = (ev.touches && ev.touches.length > 0) ? ev.touches[0].clientX : ev.clientX;
        const relX = clientX - rect.left;

        let closestBot = null;
        let minDist = 9999;
        humans.forEach(h => {
            const dist = Math.abs(relX - h.x);
            if (dist < minDist) {
                minDist = dist;
                closestBot = h;
            }
        });

        if (!closestBot || minDist > 42) {
            closeBotDossier();
            return;
        }

        if (selectedBotId === closestBot.id) {
            closeBotDossier();
            return;
        }

        selectedBotId = closestBot.id;
        spawnSparks(closestBot.x, closestBot.baseY - 6, '#22d3ee');
        const el = ensureDossierCardElement();
        renderBotDossierContent(closestBot.id);
        el.style.display = 'block';

        const cardWidth = 270;
        const leftPos = Math.max(8, Math.min(window.innerWidth - cardWidth - 8, rect.left + closestBot.x - cardWidth / 2));
        const topPos = Math.min(window.innerHeight - 190, rect.bottom + 6);
        el.style.left = `${Math.round(leftPos)}px`;
        el.style.top = `${Math.round(topPos)}px`;

        if (popoverAutoRefreshTimer) clearInterval(popoverAutoRefreshTimer);
        popoverAutoRefreshTimer = setInterval(() => {
            if (selectedBotId === null) return;
            renderBotDossierContent(selectedBotId);
        }, 1200);
    }

    function render() {
        if (!isCryptoUniverse()) {
            animFrameId = requestAnimationFrame(render);
            return;
        }

        if (!canvas || !ctx) {
            animFrameId = requestAnimationFrame(render);
            return;
        }

        const w = canvas.width / dpr;
        const h = canvas.height / dpr;
        if (w <= 0 || h <= 0) {
            animFrameId = requestAnimationFrame(render);
            return;
        }

        ctx.clearRect(0, 0, w, h);
        bgTick += 0.024;

        // 1. 3D PERSPECTIVE FLOOR & TICKER WALL BACKGROUND
        drawWallStreetBackground(w, h);

        // 2. Glowing Horizon Floor Trim Line
        ctx.strokeStyle = 'rgba(56, 189, 248, 0.42)';
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(0, FLOOR_Y);
        ctx.lineTo(w, FLOOR_Y);
        ctx.stroke();

        // 3. Draw Ergonomic Trading Chairs Behind Desks
        for (let i = 0; i < 4; i++) {
            drawErgonomicChair(humans[i].stationX, DESK_Y, humans[i]);
        }

        // 4. Draw Ultrawide Candlestick Desks & Kalshi Broker Terminal
        for (let i = 0; i < 4; i++) {
            drawSquadTradingDesk(humans[i].stationX, DESK_Y, humans[i]);
        }
        drawKalshiBrokerDesk(humans[4].stationX, DESK_Y, humans[4]);

        // 5. Render Sprint Afterimages (Early AI Profit Harvest)
        for (let i = afterimages.length - 1; i >= 0; i--) {
            const ai = afterimages[i];
            ai.alpha -= 0.045;
            if (ai.alpha <= 0) {
                afterimages.splice(i, 1);
                continue;
            }
            ctx.save();
            ctx.globalAlpha = ai.alpha;
            ctx.fillStyle = ai.color;
            roundRect(ctx, ai.x - 4, ai.y - 8, 8, 14, 2);
            ctx.fill();
            ctx.restore();
        }

        // 6. Update & Draw Humans
        humans.forEach(p => {
            p.tick += 0.042;
            p.blinkTimer += 0.016;
            updateHuman(p);
            drawHumanFigure(p);
        });

        // 7. Holographic Order Transfer Beams
        for (let i = transferBeams.length - 1; i >= 0; i--) {
            const bm = transferBeams[i];
            bm.progress += 0.08;
            bm.alpha -= 0.04;
            if (bm.alpha <= 0) {
                transferBeams.splice(i, 1);
                continue;
            }
            ctx.save();
            ctx.globalAlpha = Math.max(0, bm.alpha);
            ctx.strokeStyle = bm.color;
            ctx.lineWidth = 1.4;
            ctx.beginPath();
            const midX = (bm.fromX + bm.toX) * 0.5;
            const midY = Math.min(bm.fromY, bm.toY) - 10;
            ctx.moveTo(bm.fromX, bm.fromY);
            ctx.quadraticCurveTo(midX, midY, bm.toX, bm.toY);
            ctx.stroke();
            ctx.restore();
        }

        // 8. 3D Tumbling Green Dollar Bills & Emerald Cash Coins
        for (let i = floatingCash.length - 1; i >= 0; i--) {
            const c = floatingCash[i];
            c.x += c.vx + Math.sin(c.spinPhase || 0) * 0.25;
            c.y += c.vy;
            c.vy += 0.085;
            c.spinPhase = (c.spinPhase || 0) + (c.spinSpeed || 0.09);
            if (c.y > FLOOR_Y - 1.5) {
                c.y = FLOOR_Y - 1.5;
                c.vy = -c.vy * 0.42;
            }
            c.alpha -= 0.011;

            ctx.save();
            ctx.globalAlpha = Math.max(0, c.alpha);
            ctx.translate(c.x, c.y);
            if (c.isBill) {
                const flipScaleX = Math.max(0.28, Math.abs(Math.cos(c.spinPhase)));
                ctx.rotate(Math.sin(c.spinPhase * 0.7) * 0.35);
                ctx.scale(flipScaleX, 1);
                ctx.fillStyle = '#10b981';
                ctx.strokeStyle = '#047857';
                ctx.lineWidth = 0.65;
                roundRect(ctx, -4.5, -2.2, 9, 4.4, 0.8);
                ctx.fill();
                ctx.stroke();
                ctx.fillStyle = '#ffffff';
                ctx.font = 'bold 3.8px sans-serif';
                ctx.fillText('$', -1.2, 1.3);
            } else {
                ctx.fillStyle = '#34d399';
                ctx.strokeStyle = '#059669';
                ctx.lineWidth = 0.8;
                ctx.beginPath();
                ctx.arc(0, 0, 2.8, 0, Math.PI * 2);
                ctx.fill();
                ctx.stroke();
                ctx.fillStyle = '#064e3b';
                ctx.font = 'bold 4.5px sans-serif';
                ctx.fillText('$', -1.2, 1.3);
            }
            ctx.restore();

            if (c.alpha <= 0) floatingCash.splice(i, 1);
        }

        // 9. Particles
        for (let i = particles.length - 1; i >= 0; i--) {
            const pt = particles[i];
            pt.x += pt.vx;
            pt.y += pt.vy;
            pt.alpha -= 0.035;
            ctx.fillStyle = pt.color;
            ctx.globalAlpha = Math.max(0, pt.alpha);
            ctx.beginPath();
            ctx.arc(pt.x, pt.y, pt.size, 0, Math.PI * 2);
            ctx.fill();
            ctx.globalAlpha = 1;
            if (pt.alpha <= 0) particles.splice(i, 1);
        }

        animFrameId = requestAnimationFrame(render);
    }

    function initTradingFloor() {
        canvas = document.getElementById('cryptoFloorCanvas');
        if (!canvas) return;
        ctx = canvas.getContext('2d');
        resizeCanvas();
        window.addEventListener('resize', resizeCanvas);

        if (!canvas.__botTapBound) {
            canvas.__botTapBound = true;
            canvas.addEventListener('click', handleCanvasTap);
        }

        if (busyFloorInterval) clearInterval(busyFloorInterval);
        busyFloorInterval = setInterval(runBusyFloorTick, 3600);

        if (!isRunning) {
            isRunning = true;
            animFrameId = requestAnimationFrame(render);
        }
    }

    window.CryptoTradingFloor = {
        markTradeAnimated: function(tradeId) {
            if (tradeId != null && tradeId !== '') animatedTradeIds.add(String(tradeId));
        },
        triggerOrderDelivery: triggerOrderDelivery,
        triggerEarlyHarvest: triggerEarlyHarvest,
        triggerSettlement: triggerSettlement,
        triggerTrade: function(scenario) {
            triggerOrderDelivery('BOTH');
            setTimeout(() => triggerSettlement(scenario || 'both_win'), 2200);
        },
        resize: resizeCanvas
    };

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', initTradingFloor);
    } else {
        setTimeout(initTradingFloor, 100);
    }
})();
