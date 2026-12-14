# -*- coding: utf-8 -*-
path_html = r"C:\Users\Vill3\Desktop\kalshi-ai-trader\static\saas_dashboard.html"
with open(path_html, "r", encoding="utf-8") as f:
    text = f.read()

# Replace the ribbon & chip rendering block in renderPortfolioBuilder
p_start = text.find("const barEl = document.getElementById('pb-allocation-visual-bar');")
p_end = text.find("if (typeof renderPbDonut === 'function') renderPbDonut(holdings);", p_start)

new_render_code = """const barEl = document.getElementById('pb-allocation-visual-bar');
    const legEl = document.getElementById('pb-allocation-legend');
    const totBadge = document.getElementById('pb-pie-total-badge');
    const lineHudBadge = document.getElementById('pb-line-hud-badge');

    const GRADIENTS = [
        'linear-gradient(135deg, rgba(16,185,129,0.95), rgba(5,150,105,0.85))', // Emerald
        'linear-gradient(135deg, rgba(56,189,248,0.95), rgba(2,132,199,0.85))',  // Sky
        'linear-gradient(135deg, rgba(129,140,248,0.95), rgba(79,70,229,0.85))', // Indigo
        'linear-gradient(135deg, rgba(245,158,11,0.95), rgba(217,119,6,0.85))',  // Amber
        'linear-gradient(135deg, rgba(236,72,153,0.95), rgba(190,24,93,0.85))',  // Pink/Rose
        'linear-gradient(135deg, rgba(6,182,212,0.95), rgba(14,116,144,0.85))',  // Cyan
        'linear-gradient(135deg, rgba(168,85,247,0.95), rgba(126,34,206,0.85))', // Purple
        'linear-gradient(135deg, rgba(249,115,22,0.95), rgba(194,65,12,0.85))',  // Orange
    ];
    const GLOWS = [
        '0 0 16px rgba(16,185,129,0.4)',
        '0 0 16px rgba(56,189,248,0.4)',
        '0 0 16px rgba(129,140,248,0.4)',
        '0 0 16px rgba(245,158,11,0.4)',
        '0 0 16px rgba(236,72,153,0.4)',
        '0 0 16px rgba(6,182,212,0.4)',
        '0 0 16px rgba(168,85,247,0.4)',
        '0 0 16px rgba(249,115,22,0.4)',
    ];

    const totalWeight = holdings.reduce((sum, h) => sum + Math.max(0, Number(h.target_weight_pct || 0)), 0);
    const isExact100 = Math.abs(totalWeight - 100.0) < 0.5;
    const badgeText = `${totalWeight.toFixed(0)}% Target`;

    if (totBadge) {
        totBadge.textContent = badgeText;
        totBadge.className = isExact100
            ? 'px-2.5 py-0.5 rounded-full text-[10px] font-mono font-bold bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 shadow-[0_0_10px_rgba(16,185,129,0.15)]'
            : 'px-2.5 py-0.5 rounded-full text-[10px] font-mono font-bold bg-amber-500/15 text-amber-300 border border-amber-500/30 animate-pulse';
    }
    if (lineHudBadge) {
        lineHudBadge.textContent = badgeText;
        lineHudBadge.className = isExact100
            ? 'px-2 py-0.5 rounded-full text-[9.5px] font-mono font-bold bg-emerald-500/15 text-emerald-300 border border-emerald-500/30'
            : 'px-2 py-0.5 rounded-full text-[9.5px] font-mono font-bold bg-amber-500/15 text-amber-300 border border-amber-500/30 animate-pulse';
    }

    if (barEl && legEl) {
        // High-end segmented glass bar with glowing capsules
        barEl.innerHTML = holdings.map((h, i) => {
            const grad = GRADIENTS[i % GRADIENTS.length];
            const glow = GLOWS[i % GLOWS.length];
            const w = Math.max(0, Number(h.target_weight_pct || 0));
            const color = PB_PIE_COLORS[i % PB_PIE_COLORS.length];
            return `
            <div id="pb-bar-seg-${h.symbol}"
                 style="flex:${w}; min-width: 28px; background:${grad};"
                 onclick="focusPortfolioSymbol('${h.symbol}')"
                 onmouseenter="hoverPbSegment(${i})"
                 onmouseleave="hoverPbSegment(null)"
                 title="${h.symbol}: ${w.toFixed(1)}% Target (Actual ${h.actual_weight_pct}%)"
                 class="h-full rounded-lg transition-all duration-300 hover:brightness-125 cursor-pointer relative flex items-center justify-center overflow-hidden border border-white/20 group shadow-sm">
                <!-- Gloss highlight sweep -->
                <div class="absolute inset-0 bg-gradient-to-b from-white/25 via-transparent to-black/20 pointer-events-none"></div>
                <!-- Symbol & percentage label -->
                <div class="relative z-10 flex items-center gap-1 px-1 pointer-events-none">
                    <span class="font-mono text-[10px] sm:text-[11px] font-black text-white tracking-wider drop-shadow-[0_1px_2px_rgba(0,0,0,0.8)]">${h.symbol}</span>
                    <span class="hidden md:inline font-mono text-[9px] font-bold text-white/90 drop-shadow-[0_1px_2px_rgba(0,0,0,0.8)]">${w.toFixed(0)}%</span>
                </div>
            </div>`;
        }).join('');

        // Glass Cards Grid for Holdings
        legEl.innerHTML = holdings.map((h, i) => {
            const color = PB_PIE_COLORS[i % PB_PIE_COLORS.length];
            const targetWt = Number(h.target_weight_pct || 0);
            const actualWt = Number(h.actual_weight_pct || 0);
            const drift = actualWt - targetWt;
            const driftSign = drift > 0 ? '+' : '';
            const driftClass = Math.abs(drift) < 1.0 ? 'text-gray-400' : (drift > 0 ? 'text-emerald-400' : 'text-amber-400');
            const driftBadge = Math.abs(drift) < 1.0
                ? `<span class="text-[8.5px] px-1 py-0.2 rounded bg-white/5 text-gray-400">Balanced</span>`
                : (drift > 0
                    ? `<span class="text-[8.5px] px-1.5 py-0.2 rounded font-bold bg-emerald-500/15 text-emerald-300">+${drift.toFixed(1)}%</span>`
                    : `<span class="text-[8.5px] px-1.5 py-0.2 rounded font-bold bg-amber-500/15 text-amber-300">${drift.toFixed(1)}%</span>`);

            return `
            <div id="pb-chip-${h.symbol}" class="group relative flex flex-col justify-between p-3 rounded-2xl bg-[#0c121e]/80 hover:bg-[#121b2d] border border-white/10 hover:border-emerald-500/40 transition-all duration-200 cursor-pointer shadow-md select-none backdrop-blur-md"
                 onmouseenter="hoverPbSegment(${i})"
                 onmouseleave="hoverPbSegment(null)"
                 onclick="focusPortfolioSymbol('${h.symbol}')">
                <!-- Top Row: Color indicator, Symbol, Remove Button -->
                <div class="flex items-start justify-between gap-1.5">
                    <div class="flex items-center gap-1.5">
                        <span class="w-2.5 h-2.5 rounded-full inline-block shrink-0 shadow-[0_0_8px_currentColor]" style="background:${color}; color:${color}"></span>
                        <strong class="font-mono text-xs sm:text-sm font-black text-white group-hover:text-emerald-300 transition-colors">${h.symbol}</strong>
                    </div>
                    <button type="button" onclick="event.stopPropagation(); removeHoldingFromPie('${h.symbol}')"
                            title="Remove ${h.symbol} from portfolio pie"
                            class="w-5 h-5 rounded-md bg-white/5 hover:bg-rose-500/25 text-gray-400 hover:text-rose-300 flex items-center justify-center text-[10px] transition-colors cursor-pointer">
                        ✕
                    </button>
                </div>

                <!-- Middle Row: Target weight vs Actual weight -->
                <div class="mt-2 flex items-baseline justify-between font-mono">
                    <span class="text-[10px] text-gray-400 uppercase font-semibold">Target</span>
                    <span class="text-xs sm:text-sm font-black text-emerald-400">${targetWt.toFixed(1)}%</span>
                </div>

                <!-- Bottom Row: Actual % and Drift status pill -->
                <div class="mt-1 flex items-center justify-between text-[9px] font-mono text-gray-400 pt-1.5 border-t border-white/5">
                    <span>Act: ${actualWt.toFixed(1)}%</span>
                    ${driftBadge}
                </div>
            </div>`;
        }).join('');
    }

    // Hover sync handler between bar segments and cards
    window.hoverPbSegment = function(idx) {
        const hud = document.getElementById('pb-line-hud-inspect');
        holdings.forEach((h, i) => {
            const barSeg = document.getElementById('pb-bar-seg-' + h.symbol);
            const chip = document.getElementById('pb-chip-' + h.symbol);
            if (idx === null) {
                if (barSeg) { barSeg.style.opacity = '1'; barSeg.style.transform = 'scale(1)'; }
                if (chip) { chip.classList.remove('ring-2', 'ring-emerald-400', 'border-emerald-500', 'bg-[#141f33]'); }
                if (hud) hud.innerHTML = 'Hover position to inspect target vs actual drift';
            } else if (i === idx) {
                if (barSeg) { barSeg.style.opacity = '1'; barSeg.style.transform = 'scale(1.02)'; barSeg.style.zIndex = '10'; }
                if (chip) { chip.classList.add('ring-2', 'ring-emerald-400', 'border-emerald-500', 'bg-[#141f33]'); }
                if (hud) {
                    const tw = Number(h.target_weight_pct || 0);
                    const aw = Number(h.actual_weight_pct || 0);
                    const d = aw - tw;
                    const dStr = (d >= 0 ? '+' : '') + d.toFixed(1) + '%';
                    hud.innerHTML = `<span class="text-white font-bold">${h.symbol}</span>: <span class="text-emerald-400 font-bold">${tw.toFixed(1)}% Target</span> • Actual: <span class="text-cyan-300 font-bold">${aw.toFixed(1)}%</span> (Drift: <span class="${Math.abs(d) < 1 ? 'text-gray-300' : (d > 0 ? 'text-emerald-400' : 'text-amber-400')}">${dStr}</span>)`;
                }
            } else {
                if (barSeg) { barSeg.style.opacity = '0.35'; barSeg.style.transform = 'scale(1)'; }
                if (chip) { chip.classList.remove('ring-2', 'ring-emerald-400', 'border-emerald-500', 'bg-[#141f33]'); }
            }
        });
    };

    """

if p_start != -1 and p_end != -1:
    text = text[:p_start] + new_render_code + "\n\n    " + text[p_end:]
    print("Replaced ribbon and legend rendering logic successfully!")
else:
    print(f"Error locating renderPbDonut bounds: p_start={p_start}, p_end={p_end}")

with open(path_html, "w", encoding="utf-8") as f:
    f.write(text)

print("Updated saas_dashboard.html successfully!")
