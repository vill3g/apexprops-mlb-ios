import os

os.chdir(r"C:\Users\Vill3\Desktop\kalshi-ai-trader")

with open("static/saas_dashboard.html", "r", encoding="utf-8") as f:
    text = f.read()

# 1. Remove the old #crypto-rvol-bar from the top assetSelectorBar
# Target to remove from asset-scroll-track:
old_top_rvol_target = """                <!-- BTC 15m RVOL Volume Surge Bar (Active in CRYPTO Universe) -->

                <div id="crypto-rvol-bar" class="shrink-0 flex items-center gap-2 px-2.5 rounded-lg bg-black/40 border border-white/10 text-xs font-mono shadow-sm transition-all select-none" title="BTC 15-Minute Relative Volume (RVOL) Pace Meter vs 20-period historical average">

                    <div class="flex items-center gap-1.5 shrink-0">

                        <span class="text-[10px]">📊</span>

                        <span class="text-[9.5px] uppercase font-bold text-gray-400 tracking-wider">15m RVOL:</span>

                        <strong id="crypto-rvol-val" class="font-bold tabular-nums text-cyan-300">--x</strong>

                    </div>

                    <!-- Visual 10-Segment Progress Meter -->

                    <div class="flex items-center gap-0.5 shrink-0" id="crypto-rvol-meter">

                        <span class="w-1.5 h-3 rounded-xs bg-white/10"></span>

                        <span class="w-1.5 h-3 rounded-xs bg-white/10"></span>

                        <span class="w-1.5 h-3 rounded-xs bg-white/10"></span>

                        <span class="w-1.5 h-3 rounded-xs bg-white/10"></span>

                        <span class="w-1.5 h-3 rounded-xs bg-white/10"></span>

                        <span class="w-1.5 h-3 rounded-xs bg-white/10"></span>

                        <span class="w-1.5 h-3 rounded-xs bg-white/10"></span>

                        <span class="w-1.5 h-3 rounded-xs bg-white/10"></span>

                        <span class="w-1.5 h-3 rounded-xs bg-white/10"></span>

                        <span class="w-1.5 h-3 rounded-xs bg-white/10"></span>

                    </div>

                    <!-- State Tag: NORMAL, ELEVATED, or SURGE -->

                    <span id="crypto-rvol-badge" class="px-1.5 py-0.5 rounded text-[8.5px] font-black uppercase tracking-wider bg-white/5 text-gray-400 border border-white/10">

                        CALC...

                    </span>

                </div>"""

if old_top_rvol_target in text:
    text = text.replace(old_top_rvol_target, "<!-- Top RVOL bar moved to Head Trader Barometer -->", 1)
    print("1. Removed old #crypto-rvol-bar from top asset track.")
else:
    print("1. Substring search for old_top_rvol_target...")
    idx_top = text.find('id="crypto-rvol-bar"')
    if idx_top != -1 and idx_top < text.find('<!-- Sports Universe Status Pill'):
        start_div = text.rfind('<div', 0, idx_top)
        end_div = text.find('</div>', idx_top)
        # It has nested divs:
        # let's find the closing </div> of the container
        end_tag = text.find('<!-- Sports Universe Status Pill', idx_top)
        end_div_actual = text.rfind('</div>', 0, end_tag) + len('</div>')
        text = text[:start_div] + "<!-- Top RVOL bar moved to Head Trader Barometer -->\n" + text[end_div_actual:]
        print("1. Removed old #crypto-rvol-bar via substring indices.")

# 2. In Head Trader Barometer gd-head row:
# Replace the left group (won % and 6 indicator dots) with the compact 15m RVOL meter
# Notice we keep hidden spans with IDs so no JS functions throw null errors
old_left_group = """                        <!-- Left Group: Won %, 6 dots, Cushion badge -->
                        <div class="gd-row gd-left" style="display:flex; align-items:center; gap:5px; flex-shrink:0;">
                            <span id="gemini-dossier-won-badge" class="gd-chip gd-mono gd-won hidden" style="font-size:9px;padding:1px 5px;"></span>
                            <span id="gemini-dossier-dots" class="gd-row" style="gap:2px" title="Signals: green supports YES, red supports NO"></span>
                            <span id="gemini-dossier-cushion-badge" class="gd-chip gd-mono hidden" style="font-size:8.5px;padding:1px 5px;font-weight:700;border-radius:2px;letter-spacing:0.02em;">cushion</span>
                            <!-- Hidden elements to preserve ID bindings for JS -->
                            <span id="gemini-dossier-numbers" style="display:none !important;"></span>
                            <span id="gemini-dossier-record" style="display:none !important;"></span>
                            <span id="gemini-dossier-model-badge" class="hidden" style="display:none !important;"></span>
                            <span id="gemini-dossier-playbook-badge" class="hidden" style="display:none !important;"></span>
                            <span id="gemini-dossier-council-badge" class="hidden" style="display:none !important;"></span>
                            <span id="gemini-dossier-force-badge" class="hidden" style="display:none !important;"></span>
                        </div>"""

new_left_group = """                        <!-- Left Group: Compact 15m RVOL Meter (Replaced Won % and dots) -->
                        <div class="gd-row gd-left" style="display:flex; align-items:center; gap:4px; flex-shrink:0;">
                            <div id="crypto-rvol-bar" class="flex items-center gap-1.5 px-1.5 py-0.5 rounded bg-black/40 border border-white/10 text-[9.5px] font-mono select-none" title="15-Minute Relative Volume (RVOL) Pace Meter vs 20-period historical average">
                                <span class="font-bold text-gray-400 tracking-wider">15M RVOL:</span>
                                <strong id="crypto-rvol-val" class="font-bold tabular-nums text-cyan-300">--x</strong>
                                <!-- Compact Visual Progress Meter -->
                                <div class="flex items-center gap-0.5" id="crypto-rvol-meter">
                                    <span class="w-1 h-2 rounded-xs bg-white/10"></span>
                                    <span class="w-1 h-2 rounded-xs bg-white/10"></span>
                                    <span class="w-1 h-2 rounded-xs bg-white/10"></span>
                                    <span class="w-1 h-2 rounded-xs bg-white/10"></span>
                                    <span class="w-1 h-2 rounded-xs bg-white/10"></span>
                                    <span class="w-1 h-2 rounded-xs bg-white/10"></span>
                                    <span class="w-1 h-2 rounded-xs bg-white/10"></span>
                                    <span class="w-1 h-2 rounded-xs bg-white/10"></span>
                                </div>
                                <span id="crypto-rvol-badge" class="px-1 py-0.2 rounded text-[8px] font-bold uppercase tracking-wider bg-white/5 text-gray-400 border border-white/10">
                                    CALC...
                                </span>
                            </div>
                            <!-- Hidden elements to preserve ID bindings for JS -->
                            <span id="gemini-dossier-won-badge" style="display:none !important;"></span>
                            <span id="gemini-dossier-dots" style="display:none !important;"></span>
                            <span id="gemini-dossier-cushion-badge" style="display:none !important;"></span>
                            <span id="gemini-dossier-numbers" style="display:none !important;"></span>
                            <span id="gemini-dossier-record" style="display:none !important;"></span>
                            <span id="gemini-dossier-model-badge" style="display:none !important;"></span>
                            <span id="gemini-dossier-playbook-badge" style="display:none !important;"></span>
                            <span id="gemini-dossier-council-badge" style="display:none !important;"></span>
                            <span id="gemini-dossier-force-badge" style="display:none !important;"></span>
                        </div>"""

if old_left_group in text:
    text = text.replace(old_left_group, new_left_group, 1)
    print("2. Replaced Won % and dots with compact 15m RVOL meter in gd-head.")
else:
    print("2. Substring search for old_left_group...")
    idx_won = text.find('id="gemini-dossier-won-badge"')
    if idx_won != -1:
        start_left = text.rfind('<div class="gd-row gd-left"', 0, idx_won)
        end_left = text.find('<!-- Center Group:', idx_won)
        end_div_left = text.rfind('</div>', 0, end_left) + len('</div>')
        text = text[:start_left] + new_left_group + "\n\n" + text[end_left:]
        print("2. Replaced Won % and dots with compact 15m RVOL meter via substring indices.")

# 3. Clean emoji from updateBtcRvolBar badgeText and adjust segment height for the compact meter
old_rvol_js = """            if (rvol >= 1.8) {

                segColor = '#34d399';

                badgeText = '🔥 SURGE';

                badgeClass = 'px-1.5 py-0.5 rounded text-[8.5px] font-black uppercase tracking-wider bg-emerald-500/25 text-emerald-300 border border-emerald-400/50 shadow-[0_0_10px_rgba(52,211,153,0.4)] animate-pulse';

                glowClass = 'shadow-[0_0_8px_rgba(52,211,153,0.5)]';

            } else if (rvol >= 1.3) {

                segColor = '#fbbf24';

                badgeText = 'ELEVATED';

                badgeClass = 'px-1.5 py-0.5 rounded text-[8.5px] font-black uppercase tracking-wider bg-amber-500/20 text-amber-300 border border-amber-500/40';

            } else if (rvol < 0.7) {

                segColor = '#94a3b8';

                badgeText = 'LOW VOL';

                badgeClass = 'px-1.5 py-0.5 rounded text-[8.5px] font-black uppercase tracking-wider bg-white/5 text-gray-400 border border-white/10';

            }"""

new_rvol_js = """            if (rvol >= 1.8) {
                segColor = '#34d399';
                badgeText = 'SURGE';
                badgeClass = 'px-1 py-0.2 rounded text-[8px] font-bold uppercase tracking-wider bg-emerald-500/25 text-emerald-300 border border-emerald-400/50 shadow-[0_0_6px_rgba(52,211,153,0.3)] animate-pulse';
                glowClass = 'shadow-[0_0_6px_rgba(52,211,153,0.4)]';
            } else if (rvol >= 1.3) {
                segColor = '#fbbf24';
                badgeText = 'ELEVATED';
                badgeClass = 'px-1 py-0.2 rounded text-[8px] font-bold uppercase tracking-wider bg-amber-500/20 text-amber-300 border border-amber-500/40';
            } else if (rvol < 0.7) {
                segColor = '#94a3b8';
                badgeText = 'LOW VOL';
                badgeClass = 'px-1 py-0.2 rounded text-[8px] font-bold uppercase tracking-wider bg-white/5 text-gray-400 border border-white/10';
            }"""

if old_rvol_js in text:
    text = text.replace(old_rvol_js, new_rvol_js, 1)
    print("3. Removed emoji from badgeText in updateBtcRvolBar.")
else:
    # Substring search for SURGE
    idx_surge = text.find('SURGE')
    if idx_surge != -1:
        # replace any 🔥 SURGE with SURGE
        text = text.replace("🔥 SURGE", "SURGE").replace("⚡ SURGE", "SURGE")
        print("3. Replaced emoji in SURGE badgeText.")

# 4. Update the segment loop in updateBtcRvolBar to use w-1 h-2 rounded-xs
old_seg_code = """                    segHtml += `<span class="w-1.5 h-3 rounded-xs ${glowClass}" style="background-color: ${segColor};"></span>`;

                } else {

                    segHtml += `<span class="w-1.5 h-3 rounded-xs bg-white/10"></span>`;"""

new_seg_code = """                    segHtml += `<span class="w-1 h-2 rounded-xs ${glowClass}" style="background-color: ${segColor};"></span>`;
                } else {
                    segHtml += `<span class="w-1 h-2 rounded-xs bg-white/10"></span>`;"""

if old_seg_code in text:
    text = text.replace(old_seg_code, new_seg_code, 1)
    print("4. Updated segment sizes to compact w-1 h-2.")
else:
    text = text.replace('w-1.5 h-3 rounded-xs', 'w-1 h-2 rounded-xs')
    print("4. Replaced w-1.5 h-3 rounded-xs globally with w-1 h-2 rounded-xs.")

with open("static/saas_dashboard.html", "w", encoding="utf-8") as f:
    f.write(text)

print("All modifications written to static/saas_dashboard.html successfully!")
