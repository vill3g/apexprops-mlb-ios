
  (function() {
    'use strict';

    // Seed live simulated dashboard state so candlesticks, ratchets, streaks, and SOL co-pilot are active immediately
    window.forceTwapCrunch = false;
    window.lastDashboardStats = {
      trading_mode: 'PAPER',
      ai_dynamic_exits_enabled: true,
      recent_trades: [
        { id: 't_btc_open', asset: 'BTC', ticker: 'KXBTC15M-26NOV091700-00', status: 'OPEN', mode: 'PAPER', side: 'YES', count: 35, entry_price: 0.50, current_bid: 0.72, max_seen_bid: 0.76, live_pnl: 7.70 },
        { id: 't_eth_open', asset: 'ETH', ticker: 'KXETH15M-26NOV091700-00', status: 'OPEN', mode: 'PAPER', side: 'YES', count: 38, entry_price: 0.48, current_bid: 0.90, max_seen_bid: 0.91, live_pnl: 15.96 },
        { id: 't_sol_open', asset: 'SOL', ticker: 'KXSOL15M-26NOV091700-00', status: 'OPEN', mode: 'PAPER', side: 'NO', count: 39, entry_price: 0.49, current_bid: 0.64, max_seen_bid: 0.67, live_pnl: 5.85 },
        { id: 't_btc_w1', asset: 'BTC', status: 'CLOSED', mode: 'PAPER', pnl: 6.40 },
        { id: 't_btc_w2', asset: 'BTC', status: 'CLOSED', mode: 'PAPER', pnl: 8.10 },
        { id: 't_btc_w3', asset: 'BTC', status: 'CLOSED', mode: 'PAPER', pnl: 5.20 },
        { id: 't_eth_w1', asset: 'ETH', status: 'CLOSED', mode: 'PAPER', pnl: 4.90 },
        { id: 't_eth_w2', asset: 'ETH', status: 'CLOSED', mode: 'PAPER', pnl: 7.30 },
        { id: 't_sol_w1', asset: 'SOL', status: 'CLOSED', mode: 'PAPER', pnl: 3.80 },
        { id: 't_sol_w2', asset: 'SOL', status: 'CLOSED', mode: 'PAPER', pnl: 4.50 }
      ]
    };

    let canvas = null;
    let ctx = null;
    let dpr = window.devicePixelRatio || 1;
    const PANEL_H = 50;
    const FLOOR_Y = 48.5;
    const DESK_Y = 39;
    const HUMAN_BASE_Y = 36.5;
    const CHAR_SCALE = 1.18;

    const humans = [
      { id: 0, name: 'Alex', roleTitle: 'BTC Lead Quant (Blazer + VIP Lanyard)', squad: 'BTC', x: 0, baseY: HUMAN_BASE_Y, hairColor: '#451a03', skinColor: '#fbd4b4', shirtColor: '#0284c7', jacketColor: '#0f172a', pantsColor: '#1e293b', shoeColor: '#38bdf8', state: 'at_desk', tick: 0, carryingAsset: null, orderSide: 'YES', jump: 0, blinkTimer: 0, facing: 'right', hasLanyard: true, busyBubbleText: '₿ +$7.70 🔥', busyBubbleColor: '#10b981', busyBubbleUntil: Date.now() + 4000, walkPurpose: null, harvestPnl: 0 },
      { id: 1, name: 'Maya', roleTitle: 'BTC/SOL Risk & Ratchet (AR Glasses)', squad: 'BTC', x: 0, baseY: HUMAN_BASE_Y, hairColor: '#b45309', skinColor: '#fde047', shirtColor: '#d97706', jacketColor: '#78350f', pantsColor: '#334155', shoeColor: '#fbbf24', state: 'at_desk', tick: 1.2, carryingAsset: null, orderSide: 'YES', jump: 0, blinkTimer: 0.5, facing: 'right', hasGlasses: true, busyBubbleText: 'RATCHET $0.70 🔒', busyBubbleColor: '#fbbf24', busyBubbleUntil: Date.now() + 4500, walkPurpose: null, harvestPnl: 0 },
      { id: 2, name: 'Marcus', roleTitle: 'ETH Lead Quant (Silk Tie + Gold Watch)', squad: 'ETH', x: 0, baseY: HUMAN_BASE_Y, hairColor: '#1e1b4b', skinColor: '#fca5a5', shirtColor: '#f8fafc', tieColor: '#6366f1', pantsColor: '#0f172a', shoeColor: '#4f46e5', state: 'at_desk', tick: 2.4, carryingAsset: null, orderSide: 'YES', jump: 0, blinkTimer: 1.1, facing: 'right', hasWatch: true, busyBubbleText: 'HOLD 100¢ 💎', busyBubbleColor: '#38bdf8', busyBubbleUntil: Date.now() + 4200, walkPurpose: null, harvestPnl: 0 },
      { id: 3, name: 'Leo', roleTitle: 'ETH/SOL Flow Sniper (Hoodie + Cans)', squad: 'ETH', x: 0, baseY: HUMAN_BASE_Y, hairColor: '#0f172a', skinColor: '#fed7aa', shirtColor: '#7c3aed', hoodColor: '#4c1d95', pantsColor: '#1e1b4b', shoeColor: '#c084fc', state: 'at_desk', tick: 3.6, carryingAsset: null, orderSide: 'YES', jump: 0, blinkTimer: 1.7, facing: 'right', hasHeadphones: true, busyBubbleText: '◎ +$5.85 🔥', busyBubbleColor: '#14f195', busyBubbleUntil: Date.now() + 4800, walkPurpose: null, harvestPnl: 0 },
      { id: 4, name: 'Sam', roleTitle: 'Kalshi Market Maker (Holo K Orb)', squad: 'KALSHI', x: 0, baseY: HUMAN_BASE_Y, hairColor: '#eab308', skinColor: '#ffedd5', shirtColor: '#047857', vestColor: '#064e3b', pantsColor: '#064e3b', shoeColor: '#10b981', state: 'at_desk', tick: 0.8, carryingAsset: null, jump: 0, blinkTimer: 0.3, facing: 'left', hasHeadset: true, busyBubbleText: 'MM LIVE 1¢ 📊', busyBubbleColor: '#10b981', busyBubbleUntil: Date.now() + 4000, walkPurpose: null, harvestPnl: 0 }
    ];

    let particles = [];
    let floatingCash = [];
    let transferBeams = [];
    let afterimages = [];
    let bgTick = 0;
    let cashRainInterval = null;
    let settlementResetTimeout = null;
    let samFillResetTimeout = null;
    let huddleTimeouts = [];
    let busyTickCounter = 0;
    let selectedBotId = 1; // Default highlight Maya

    function get15mSecondsRemaining() {
      if (window.forceTwapCrunch) {
        return 42 - (Math.floor(Date.now() / 1000) % 30);
      }
      const nowSec = Math.floor(Date.now() / 1000);
      const rem = 900 - (nowSec % 900);
      return rem === 900 ? 0 : rem;
    }

    function resizeCanvas() {
      canvas = document.getElementById('cryptoFloorCanvas');
      if (!canvas) return;
      const rect = canvas.getBoundingClientRect();
      const w = rect.width > 0 ? rect.width : 640;
      const h = PANEL_H;
      // 4K Ultra-HD 3x Sub-Pixel Supersampling
      dpr = Math.max(window.devicePixelRatio || 1, 3);
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
      ctx = canvas.getContext('2d');
      ctx.imageSmoothingEnabled = true;
      ctx.imageSmoothingQuality = 'high';
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      initLayout();
    }

    function initLayout() {
      if (!canvas) return;
      const w = (canvas.width / dpr) || 640;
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

    function spawnTransferBeam(fromX, fromY, toX, toY, color) {
      transferBeams.push({ fromX, fromY, toX, toY, color: color || '#22d3ee', progress: 0, alpha: 1.0 });
    }

    function throwTargetedGreenCash(x, y, targetStation) {
      let minVx = -5.5, maxVx = -1.4;
      if (targetStation === 'BTC') { minVx = -5.8; maxVx = -3.8; }
      else if (targetStation === 'ETH') { minVx = -3.4; maxVx = -1.5; }
      for (let i = 0; i < 6; i++) {
        floatingCash.push({
          x: x - 6, y: y,
          vx: (Math.random() * (maxVx - minVx) + minVx),
          vy: -Math.random() * 4.8 - 2.2,
          isBill: (Math.random() > 0.32),
          spinPhase: Math.random() * Math.PI * 2,
          spinSpeed: 0.08 + Math.random() * 0.07,
          alpha: 1
        });
      }
    }

    function getOpenPositionDetails() {
      const info = {
        BTC: { open: true, side: 'YES', pnl: 7.70, count: 1, contracts: 35, entry: 0.50, currentBid: 0.72, maxSeen: 0.76, peakGain: 0.26, peakGainPct: 0.52, gainPct: 0.44, floor: 0.70, ratchetTier: 2, ratchetLabel: 'TIER 2 RUNNER (+30%) 🔒', streak: 3, wins: 3, losses: 0 },
        ETH: { open: true, side: 'YES', pnl: 15.96, count: 1, contracts: 38, entry: 0.48, currentBid: 0.90, maxSeen: 0.91, peakGain: 0.43, peakGainPct: 0.89, gainPct: 0.87, floor: 0.85, ratchetTier: 1, ratchetLabel: 'DEEP ITM 100¢ HOLD 💎', streak: 2, wins: 2, losses: 0 },
        SOL: { open: true, side: 'NO', pnl: 5.85, count: 1, contracts: 39, entry: 0.49, currentBid: 0.64, maxSeen: 0.67, peakGain: 0.18, peakGainPct: 0.36, gainPct: 0.30, floor: 0.61, ratchetTier: 2, ratchetLabel: 'TIER 2 RUNNER (+30%) 🔒', streak: 2, wins: 2, losses: 0 },
        sessionPayouts: 40.20,
        sessionTradesClosed: 7
      };
      return info;
    }

    function drawWallStreetBackground(w, h) {
      const bgGrad = ctx.createLinearGradient(0, 0, 0, h);
      bgGrad.addColorStop(0, '#040812');
      bgGrad.addColorStop(0.68, '#091122');
      bgGrad.addColorStop(1, '#0d182e');
      ctx.fillStyle = bgGrad;
      ctx.fillRect(0, 0, w, h);

      // Ultra-HD NYC Night Skyline Silhouette & Glowing Skyscraper Windows behind glass wall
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
        ctx.fillStyle = (idx % 3 === 0) ? 'rgba(56, 189, 248, 0.16)' : 'rgba(251, 191, 36, 0.14)';
        for (let wy = by + 2.2; wy < FLOOR_Y - 10; wy += 3.2) {
          ctx.fillRect(bx + 2, wy, 1.4, 1.2);
          if (bw > 8) ctx.fillRect(bx + 5.5, wy, 1.4, 1.2);
        }
      });
      ctx.restore();

      ctx.strokeStyle = 'rgba(51, 65, 85, 0.52)';
      ctx.lineWidth = 0.65;
      for (let px = 48; px < w; px += 48) {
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

      ctx.strokeStyle = 'rgba(56, 189, 248, 0.14)';
      ctx.lineWidth = 0.6;
      const centerX = w * 0.5;
      for (let gx = -w * 0.2; gx <= w * 1.2; gx += 34) {
        ctx.beginPath();
        ctx.moveTo(gx, floorTopY);
        ctx.lineTo(centerX + (gx - centerX) * 1.28, h);
        ctx.stroke();
      }
      [floorTopY + 3, floorTopY + 6.2].forEach(hy => {
        ctx.beginPath();
        ctx.moveTo(0, hy);
        ctx.lineTo(w, hy);
        ctx.stroke();
      });

      ctx.fillStyle = '#020610';
      ctx.strokeStyle = '#1e293b';
      ctx.lineWidth = 0.8;
      ctx.fillRect(0, 1.5, w, 11);
      ctx.strokeRect(0, 1.5, w, 11);

      ctx.save();
      ctx.beginPath();
      ctx.rect(0, 1.5, w, 11);
      ctx.clip();

      const posInfo = getOpenPositionDetails();
      const secLeft = get15mSecondsRemaining();
      const inCrunch = secLeft > 0 && secLeft <= 60;
      const scrollOffset = (bgTick * 18) % 420;
      ctx.font = 'bold 7.2px monospace';

      const tickerItems = [
        { sym: 'BTC', tag: 'LIVE YES +$7.70 (3x STREAK 🔥)', up: true },
        { sym: 'ETH', tag: 'LIVE YES +$15.96 (100¢ HOLD 💎)', up: true },
        { sym: 'SOL', tag: 'LIVE NO +$5.85 ◎', up: true },
        { sym: 'AI RATCHET', tag: 'FLOOR $0.85 🔒', up: true },
        { sym: 'KALSHI', tag: inCrunch ? `TWAP CRUNCH ${secLeft}s ⏱️` : `15M (${secLeft}s)`, up: true }
      ];

      let curX = 12 - scrollOffset;
      for (let repeat = 0; repeat < 3; repeat++) {
        tickerItems.forEach(item => {
          ctx.fillStyle = item.up ? '#10b981' : '#f43f5e';
          ctx.fillText(item.sym + ' ' + item.tag + ' ▲', curX, 9.8);
          curX += ctx.measureText(item.sym + ' ' + item.tag + ' ▲').width + 18;
        });
      }
      ctx.restore();
    }

    function drawErgonomicChair(stationX, y, person) {
      ctx.save();
      ctx.translate(stationX - 4.5, y);
      const accent = person.squad === 'BTC' ? '#f59e0b' : '#6366f1';
      ctx.strokeStyle = '#334155';
      ctx.lineWidth = 1.1;
      ctx.beginPath();
      ctx.moveTo(-4, 8.5);
      ctx.lineTo(4, 8.5);
      ctx.moveTo(0, 4.5);
      ctx.lineTo(0, 8.5);
      ctx.stroke();

      ctx.fillStyle = '#0f172a';
      ctx.strokeStyle = accent;
      ctx.lineWidth = 0.8;
      roundRect(ctx, -4.5, -10.5, 7.5, 14, 2);
      ctx.fill();
      ctx.stroke();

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
      const squadPos = primaryPos;
      const isPosOpen = true;
      const isProfit = true;
      const trimColor = isBtc ? '#f59e0b' : '#6366f1';
      const liveChartColor = '#10b981';

      ctx.fillStyle = 'rgba(2, 6, 23, 0.65)';
      ctx.beginPath();
      ctx.ellipse(0, 7.2, 15, 2.2, 0, 0, Math.PI * 2);
      ctx.fill();

      const ambGrad = ctx.createRadialGradient(-2, -5, 1, -2, -5, 16);
      ambGrad.addColorStop(0, 'rgba(16, 185, 129, 0.28)');
      ambGrad.addColorStop(1, 'rgba(15, 23, 42, 0)');
      ctx.fillStyle = ambGrad;
      ctx.beginPath();
      ctx.arc(-2, -5, 16, 0, Math.PI * 2);
      ctx.fill();

      const squadStreak = isBtc ? 3 : 2;
      ctx.save();
      ctx.strokeStyle = squadStreak >= 3 ? '#fbbf24' : '#10b981';
      ctx.lineWidth = 0.8;
      ctx.globalAlpha = 0.4 + 0.28 * Math.abs(Math.sin(bgTick * 3 + person.id));
      roundRect(ctx, -15, -11, 30, 19, 2.8);
      ctx.stroke();
      ctx.restore();

      ctx.fillStyle = '#1e293b';
      ctx.fillRect(-11.5, 3.5, 1.6, 4.2);
      ctx.fillRect(9.9, 3.5, 1.6, 4.2);

      const deskGrad = ctx.createLinearGradient(0, -1, 0, 6);
      deskGrad.addColorStop(0, '#1e293b');
      deskGrad.addColorStop(1, '#090f1d');
      ctx.fillStyle = deskGrad;
      ctx.strokeStyle = liveChartColor;
      ctx.lineWidth = 0.9;
      roundRect(ctx, -13.5, 0, 27, 6.5, 1.5);
      ctx.fill();
      ctx.stroke();

      ctx.strokeStyle = trimColor;
      ctx.lineWidth = 0.9;
      ctx.beginPath();
      ctx.moveTo(-12, 0.3);
      ctx.lineTo(12, 0.3);
      ctx.stroke();

      ctx.fillStyle = '#475569';
      ctx.fillRect(-6.5, -1.2, 2, 1.4);
      ctx.fillRect(4.8, -1.2, 1.8, 1.4);

      ctx.fillStyle = '#09101f';
      ctx.strokeStyle = liveChartColor;
      ctx.lineWidth = 0.85;
      roundRect(ctx, -11.5, -9.6, 11.2, 8.6, 1.2);
      ctx.fill();
      ctx.stroke();

      ctx.fillStyle = trimColor;
      ctx.font = 'bold 4.8px sans-serif';
      ctx.fillText(isBtc ? '₿' : 'Ξ', -10.3, -5.2);

      for (let ci = 0; ci < 4; ci++) {
        const cx = -7.2 + ci * 1.9;
        const osc = Math.sin(bgTick * 3.2 + person.id + ci * 1.3);
        const cUp = ci !== 1;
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

      ctx.fillStyle = '#09101f';
      ctx.strokeStyle = isSolCoPilot ? '#14f195' : '#38bdf8';
      roundRect(ctx, 1.2, -9.6, 8.8, 8.6, 1.2);
      ctx.fill();
      ctx.stroke();

      if (isSolCoPilot) {
        ctx.fillStyle = '#14f195';
        ctx.font = 'bold 4.5px sans-serif';
        ctx.fillText('◎', 2.2, -5.5);
        const solWave = Math.sin(bgTick * 4.5 + person.id) * 1.3;
        ctx.strokeStyle = '#14f195';
        ctx.lineWidth = 0.8;
        ctx.beginPath();
        ctx.moveTo(2.4, -2.6);
        ctx.lineTo(5.2, -4.4 + solWave);
        ctx.lineTo(8.8, -3.2 - solWave * 0.6);
        ctx.stroke();
      } else {
        const bar1W = 3 + Math.abs(Math.sin(bgTick * 3 + person.id)) * 3.8;
        const bar2W = 2.2 + Math.abs(Math.cos(bgTick * 2.6 + person.id)) * 4.2;
        const bar3W = 2.5 + Math.abs(Math.sin(bgTick * 4.1 + person.id)) * 3.2;
        ctx.fillStyle = '#10b981';
        ctx.fillRect(2.3, -7.8, bar1W, 1.1);
        ctx.fillStyle = '#38bdf8';
        ctx.fillRect(2.3, -5.6, bar2W, 1.1);
        ctx.fillStyle = '#f43f5e';
        ctx.fillRect(2.3, -3.4, bar3W, 1.1);
      }

      ctx.save();
      ctx.fillStyle = '#fbbf24';
      ctx.shadowColor = '#fbbf24';
      ctx.shadowBlur = 4;
      ctx.beginPath();
      ctx.arc(0.2, -10.8, 1.7, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();

      ctx.fillStyle = '#fbbf24';
      ctx.fillRect(10.8, -3.4, 2.2, 2.6);
      ctx.fillRect(10.3, -0.8, 3.1, 0.8);

      ctx.fillStyle = '#38bdf8';
      ctx.fillRect(-4.2, 1.8, 8.4, 2);
      ctx.restore();
    }

    function drawKalshiBrokerDesk(x, y, person) {
      ctx.save();
      ctx.translate(x, y);
      ctx.scale(CHAR_SCALE, CHAR_SCALE);

      const secLeft = get15mSecondsRemaining();
      const inCrunch = secLeft > 0 && secLeft <= 60;

      ctx.fillStyle = 'rgba(2, 6, 23, 0.7)';
      ctx.beginPath();
      ctx.ellipse(0, 7.2, 16, 2.3, 0, 0, Math.PI * 2);
      ctx.fill();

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
      ctx.fillText(inCrunch ? `TWAP ${secLeft}s` : 'MM LIVE', -8.2, -4.2);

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

      const barW = 18.5;
      ctx.fillStyle = '#f43f5e';
      roundRect(ctx, -11.2, -13, barW, 2.3, 0.8);
      ctx.fill();
      ctx.fillStyle = '#10b981';
      roundRect(ctx, -11.2, -13, barW * 0.82, 2.3, 0.8);
      ctx.fill();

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
      if (facing === 'left') c.scale(-1, 1);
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
        const speed = isFastSprint ? 1.05 : 0.78;
        if (isFastSprint && Math.random() < 0.65) {
          afterimages.push({ x: p.x, y: p.baseY, color: '#10b981', alpha: 0.48 });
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
      if (p.id < 4 && p.walkPurpose === 'early_harvest' && Math.abs(p.x - p.stationX) > 15) {
        p.carryingAsset = null;
        spawnTransferBeam(p.x + 4, p.baseY - 4, humans[4].x - 6, humans[4].baseY - 6, '#10b981');
        spawnSparks(humans[4].x - 6, humans[4].baseY, '#10b981');
        throwTargetedGreenCash(humans[4].x, humans[4].baseY - 2, 'BOTH');
        setTimeout(() => throwTargetedGreenCash(humans[4].x, humans[4].baseY - 2, 'BOTH'), 220);
        humans[4].walkPurpose = 'early_harvest_fill';
        humans[4].state = 'filling';
        setTimeout(() => { humans[4].walkPurpose = null; humans[4].state = 'at_desk'; }, 1500);
        p.walkPurpose = 'return_home';
        p.walkTarget = p.stationX;
        p.state = 'walking';
        return;
      }
      if (p.id < 4 && Math.abs(p.x - p.stationX) > 15 && p.walkPurpose !== 'return_home') {
        const sparkCol = asset === 'BTC' ? '#fbbf24' : (asset === 'SOL' ? '#14f195' : '#818cf8');
        p.carryingAsset = null;
        spawnTransferBeam(p.x + 4, p.baseY - 4, humans[4].x - 6, humans[4].baseY - 6, sparkCol);
        spawnSparks(humans[4].x - 6, humans[4].baseY, sparkCol);
        humans[4].carryingAsset = asset || 'ORDER';
        humans[4].state = 'filling';
        setTimeout(() => { humans[4].carryingAsset = null; humans[4].state = 'at_desk'; }, 1400);
        p.walkPurpose = 'return_home';
        p.walkTarget = p.stationX;
        p.state = 'walking';
      } else {
        p.x = p.stationX;
        p.facing = (p.id === 4) ? 'left' : 'right';
        p.carryingAsset = null;
        p.walkPurpose = null;
        p.state = 'at_desk';
      }
    }

    function updateInlineDossier(botId) {
      const bot = humans[botId];
      const box = document.getElementById('inline-dossier-preview');
      if (!bot || !box) return;
      const pos = getOpenPositionDetails();
      const secLeft = get15mSecondsRemaining();
      const clockStr = `${Math.floor(secLeft / 60)}:${String(secLeft % 60).padStart(2, '0')}`;

      if (bot.id === 4) {
        box.innerHTML = `
          <div class="flex items-center justify-between border-b border-[var(--border)] pb-1.5 mb-2">
            <div><strong class="text-emerald-400">${bot.name}</strong> <span class="text-[var(--muted-foreground)]">• ${bot.roleTitle}</span></div>
            <span class="text-emerald-400 font-bold">KALSHI WS LIVE (1¢ SPREAD)</span>
          </div>
          <div class="grid grid-cols-3 gap-2 text-xs">
            <div><span class="text-[var(--muted-foreground)]">Active Books:</span> <strong>3 Open (${clockStr})</strong></div>
            <div><span class="text-[var(--muted-foreground)]">Net Desk PnL:</span> <strong class="text-emerald-400">+$29.51</strong></div>
            <div><span class="text-[var(--muted-foreground)]">Session Dispensed:</span> <strong class="text-emerald-300">+$40.20 (7 settled)</strong></div>
          </div>
        `;
      } else {
        const isBtc = bot.squad === 'BTC';
        const pData = isBtc ? pos.BTC : pos.ETH;
        const sym = isBtc ? 'BTC' : 'ETH';
        const solNote = (bot.id === 1 || bot.id === 3) ? `<span class="text-teal-300 font-bold ml-2">| ◎ SOL Co-Pilot: NO +$5.85 (Floor $0.61)</span>` : '';
        box.innerHTML = `
          <div class="flex items-center justify-between border-b border-[var(--border)] pb-1.5 mb-2">
            <div><strong class="text-cyan-300">${bot.name}</strong> <span class="text-[var(--muted-foreground)]">• ${bot.roleTitle}</span></div>
            <span class="text-amber-300 font-bold">${pData.ratchetLabel}</span>
          </div>
          <div class="grid grid-cols-3 gap-2 text-xs">
            <div><span class="text-[var(--muted-foreground)]">${sym} Position:</span> <strong>${pData.side} × ${pData.contracts} @ $${pData.entry.toFixed(2)}</strong></div>
            <div><span class="text-[var(--muted-foreground)]">Live PnL / Bid:</span> <strong class="text-emerald-400">+$${pData.pnl.toFixed(2)} ($${pData.currentBid.toFixed(2)})</strong></div>
            <div><span class="text-[var(--muted-foreground)]">Ratchet Floor:</span> <strong class="text-amber-300">$${pData.floor.toFixed(2)}</strong> ${solNote}</div>
          </div>
        `;
      }
    }

    function render() {
      if (!canvas || !ctx) return;
      const w = canvas.width / dpr;
      const h = canvas.height / dpr;
      ctx.clearRect(0, 0, w, h);
      bgTick += 0.024;

      drawWallStreetBackground(w, h);

      ctx.strokeStyle = 'rgba(56, 189, 248, 0.42)';
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(0, FLOOR_Y);
      ctx.lineTo(w, FLOOR_Y);
      ctx.stroke();

      for (let i = 0; i < 4; i++) drawErgonomicChair(humans[i].stationX, DESK_Y, humans[i]);
      for (let i = 0; i < 4; i++) drawSquadTradingDesk(humans[i].stationX, DESK_Y, humans[i]);
      drawKalshiBrokerDesk(humans[4].stationX, DESK_Y, humans[4]);

      for (let i = afterimages.length - 1; i >= 0; i--) {
        const ai = afterimages[i];
        ai.alpha -= 0.045;
        if (ai.alpha <= 0) { afterimages.splice(i, 1); continue; }
        ctx.save();
        ctx.globalAlpha = ai.alpha;
        ctx.fillStyle = ai.color;
        roundRect(ctx, ai.x - 4, ai.y - 8, 8, 14, 2);
        ctx.fill();
        ctx.restore();
      }

      humans.forEach(p => {
        p.tick += 0.042;
        p.blinkTimer += 0.016;
        updateHuman(p);
        drawHumanFigure(p);
      });

      for (let i = transferBeams.length - 1; i >= 0; i--) {
        const bm = transferBeams[i];
        bm.alpha -= 0.04;
        if (bm.alpha <= 0) { transferBeams.splice(i, 1); continue; }
        ctx.save();
        ctx.globalAlpha = Math.max(0, bm.alpha);
        ctx.strokeStyle = bm.color;
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.moveTo(bm.fromX, bm.fromY);
        ctx.quadraticCurveTo((bm.fromX + bm.toX) * 0.5, Math.min(bm.fromY, bm.toY) - 12, bm.toX, bm.toY);
        ctx.stroke();
        ctx.restore();
      }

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
        }
        ctx.restore();
        if (c.alpha <= 0) floatingCash.splice(i, 1);
      }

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

      // Render 2.5x HD Close-Up Loupe of the selected character
      const loupe = document.getElementById('hdLoupeCanvas');
      if (loupe && selectedBotId !== null && humans[selectedBotId]) {
        const lctx = loupe.getContext('2d');
        const bot = humans[selectedBotId];
        lctx.clearRect(0, 0, loupe.width, loupe.height);
        lctx.drawImage(
          canvas,
          Math.max(0, (bot.x - 28) * dpr),
          Math.max(0, 11 * dpr),
          56 * dpr,
          38 * dpr,
          0,
          0,
          loupe.width,
          loupe.height
        );
      }

      requestAnimationFrame(render);
    }

    window.simOrder = function(asset) {
      const botIdx = asset === 'BTC' ? 0 : (asset === 'ETH' ? 2 : 1);
      const bot = humans[botIdx];
      bot.carryingAsset = asset;
      bot.walkPurpose = 'order_delivery';
      bot.busyBubbleText = `! ${asset === 'BTC' ? '₿' : (asset === 'SOL' ? '◎' : 'Ξ')} BUY`;
      bot.busyBubbleColor = asset === 'BTC' ? '#fbbf24' : (asset === 'SOL' ? '#14f195' : '#818cf8');
      bot.busyBubbleUntil = Date.now() + 2500;
      bot.state = 'walking';
      bot.walkTarget = humans[4].stationX - 20;
      spawnSparks(bot.x, bot.baseY, bot.busyBubbleColor);
    };

    window.simHarvest = function() {
      const bot = humans[3]; // Leo sprints to cash in early profit
      bot.carryingAsset = 'ETH';
      bot.walkPurpose = 'early_harvest';
      bot.busyBubbleText = 'HARVEST +$15.96 🔒';
      bot.busyBubbleColor = '#10b981';
      bot.busyBubbleUntil = Date.now() + 3000;
      bot.state = 'walking';
      bot.walkTarget = humans[4].stationX - 18;
      spawnSparks(bot.x, bot.baseY, '#10b981');
    };

    window.simSettle = function() {
      if (cashRainInterval) clearInterval(cashRainInterval);
      humans.slice(0, 4).forEach(h => {
        h.x = h.stationX;
        h.state = 'celebrating';
      });
      humans[4].state = 'dispensing';
      cashRainInterval = setInterval(() => {
        throwTargetedGreenCash(humans[4].x, humans[4].baseY - 2, 'BOTH');
      }, 240);
      setTimeout(() => {
        if (cashRainInterval) { clearInterval(cashRainInterval); cashRainInterval = null; }
        humans.forEach(h => { h.state = 'at_desk'; h.jump = 0; });
      }, 4500);
    };

    window.toggleTwapCrunch = function() {
      window.forceTwapCrunch = !window.forceTwapCrunch;
      const pill = document.getElementById('sim-status-pill');
      if (window.forceTwapCrunch) {
        pill.textContent = '⏱️ FINAL 60S CF-BENCHMARKS TWAP CRUNCH';
        pill.className = 'px-2.5 py-1 rounded-md text-xs font-mono font-semibold bg-amber-500/20 text-amber-300 border border-amber-500/40';
        humans[0].busyBubbleText = '⏱️ 42s TWAP +$7.70';
        humans[0].busyBubbleColor = '#fbbf24';
        humans[0].busyBubbleUntil = Date.now() + 5000;
        humans[2].busyBubbleText = '⏱️ 42s TWAP +$15.96';
        humans[2].busyBubbleColor = '#fbbf24';
        humans[2].busyBubbleUntil = Date.now() + 5000;
      } else {
        pill.textContent = 'LIVE 3-ASSET OPEN (TIER 1 & 2 RATCHET)';
        pill.className = 'px-2.5 py-1 rounded-md text-xs font-mono font-semibold bg-emerald-500/15 text-emerald-400 border border-emerald-500/30';
      }
    };

    window.addEventListener('DOMContentLoaded', () => {
      resizeCanvas();
      window.addEventListener('resize', resizeCanvas);
      canvas.addEventListener('click', (ev) => {
        const rect = canvas.getBoundingClientRect();
        const relX = ev.clientX - rect.left;
        let closest = humans[0], minDist = 9999;
        humans.forEach(h => {
          const d = Math.abs(relX - h.x);
          if (d < minDist) { minDist = d; closest = h; }
        });
        selectedBotId = closest.id;
        spawnSparks(closest.x, closest.baseY - 6, '#22d3ee');
        updateInlineDossier(closest.id);
      });
      updateInlineDossier(selectedBotId);
      requestAnimationFrame(render);
    });
  })();
  