# -*- coding: utf-8 -*-
path_html = r"C:\Users\Vill3\Desktop\kalshi-ai-trader\static\saas_dashboard.html"
with open(path_html, "r", encoding="utf-8") as f:
    text = f.read()

p_card = text.find('relative rounded-2xl bg-gradient-to-b from-[#0e1626] to-[#090d16]')
p_end = text.find('<!-- Category Filter Pills (When Discover 13F & Dividends tab is active) -->')

if p_card != -1 and p_end != -1:
    new_card_markup = """relative rounded-3xl bg-[#090d16]/80 border border-white/10 p-5 sm:p-6 shadow-[0_20px_50px_rgba(0,0,0,0.5)] space-y-5 backdrop-blur-2xl ring-1 ring-white/5">

                            <!-- Top Header: Title, Total Weight & Quick Allocation Actions -->
                            <div class="flex items-center justify-between gap-3 flex-wrap">
                                <div class="flex items-center gap-3 flex-wrap">
                                    <div class="flex items-center gap-2">
                                        <div class="w-8 h-8 rounded-xl bg-gradient-to-br from-emerald-500/20 to-cyan-500/10 border border-emerald-500/30 flex items-center justify-center text-sm shadow-[0_0_15px_rgba(16,185,129,0.2)]">
                                            🥧
                                        </div>
                                        <span class="text-sm font-black tracking-wider uppercase text-white font-sans">Target Portfolio Pie</span>
                                    </div>
                                    <span id="pb-pie-total-badge" class="px-2.5 py-0.5 rounded-full text-[10px] font-mono font-bold bg-emerald-500/15 text-emerald-300 border border-emerald-500/30 shadow-[0_0_10px_rgba(16,185,129,0.15)]">100% Target</span>
                                    <span class="text-[10.5px] font-mono text-gray-400 flex items-center gap-1.5 bg-white/[0.03] px-2.5 py-0.5 rounded-full border border-white/5">
                                        <span class="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse"></span>
                                        <strong id="pb-kpi-holdings-count" class="text-white font-bold">0 / 6</strong> funded
                                    </span>
                                </div>

                                <!-- Action Buttons: Sync Robinhood, Equal Weight, Normalize 100% -->
                                <div class="flex items-center gap-2 flex-wrap">
                                    <button type="button" onclick="syncRobinhoodHoldings()" id="pb-sync-rh-btn" title="Sync real-time positions from your Robinhood brokerage account" class="px-3 py-1.5 rounded-xl bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-300 border border-emerald-500/30 text-[10.5px] font-mono font-bold transition-all cursor-pointer flex items-center gap-1.5 shadow-sm active:scale-95 hover:shadow-[0_0_12px_rgba(16,185,129,0.25)]">
                                        <span id="pb-sync-rh-icon">🔄</span> Sync Robinhood
                                    </button>
                                    <button type="button" onclick="equalWeightPortfolioPie()" title="Set equal percentage across all active holdings" class="px-3 py-1.5 rounded-xl bg-white/[0.04] hover:bg-white/[0.08] text-gray-300 hover:text-white border border-white/10 text-[10.5px] font-mono font-bold transition-all cursor-pointer active:scale-95">
                                        ⚖️ Equal Weight
                                    </button>
                                    <button type="button" onclick="normalizePortfolioPieTo100()" title="Proportionally scale all weights so sum equals exactly 100%" class="px-3 py-1.5 rounded-xl bg-gradient-to-r from-emerald-500/20 to-teal-500/20 hover:from-emerald-500/30 hover:to-teal-500/30 text-emerald-300 border border-emerald-500/35 text-[10.5px] font-mono font-bold transition-all cursor-pointer active:scale-95 shadow-sm">
                                        🎯 Auto-100%
                                    </button>
                                </div>
                            </div>

                            <!-- Glassy Search & Custom Weight Allocation Bar -->
                            <div class="relative z-30" id="pb-search-container">
                                <div class="flex items-center gap-2.5 p-2 rounded-2xl bg-black/40 border border-white/10 backdrop-blur-xl focus-within:border-emerald-500/50 focus-within:ring-2 focus-within:ring-emerald-500/20 transition-all flex-wrap sm:flex-nowrap shadow-inner">
                                    <!-- Search Input with Live Autocomplete Trigger -->
                                    <div class="relative flex-1 min-w-[200px] flex items-center">
                                        <span class="pl-2.5 pr-2.5 text-gray-400 text-sm">🔍</span>
                                        <input type="text" id="pb-ticker-search-input" autocomplete="off" spellcheck="false"
                                            placeholder="Search symbol, company, or ETF (e.g. NVDA, Apple, SCHD, MO)..."
                                            class="w-full bg-transparent text-xs font-mono font-bold text-white placeholder-gray-500 outline-none pr-7">
                                        <button type="button" id="pb-ticker-clear-btn" onclick="clearTickerSearch()" class="hidden absolute right-2 text-gray-400 hover:text-white text-xs cursor-pointer p-0.5">✕</button>
                                    </div>

                                    <!-- Custom Initial Weight Stepper -->
                                    <div class="flex items-center gap-1.5 bg-white/[0.04] border border-white/10 rounded-xl px-2.5 py-1.5 shrink-0" title="Initial Target Weight % for newly added position">
                                        <span class="text-[9.5px] font-mono text-gray-400 uppercase tracking-wider font-bold">Weight:</span>
                                        <button type="button" onclick="adjustCustomWeight(-5)" class="w-5 h-5 rounded-md bg-white/10 hover:bg-white/20 active:bg-white/30 text-white text-[11px] font-bold flex items-center justify-center cursor-pointer select-none">−</button>
                                        <input type="number" id="pb-custom-weight-input" value="16.67" min="1" max="100" step="0.5"
                                            class="w-12 bg-transparent text-xs font-mono font-bold text-emerald-300 text-center outline-none">
                                        <span class="text-[10px] font-mono text-emerald-400 font-bold">%</span>
                                        <button type="button" onclick="adjustCustomWeight(5)" class="w-5 h-5 rounded-md bg-white/10 hover:bg-white/20 active:bg-white/30 text-white text-[11px] font-bold flex items-center justify-center cursor-pointer select-none">+</button>
                                    </div>

                                    <!-- Add Button -->
                                    <button type="button" id="pb-add-ticker-btn" onclick="addCustomPortfolioStock()" class="px-4 py-2 rounded-xl bg-gradient-to-r from-emerald-500 to-teal-400 hover:from-emerald-400 hover:to-teal-300 active:from-emerald-600 active:to-teal-500 text-slate-950 font-black text-xs font-mono transition-all shadow-[0_0_15px_rgba(16,185,129,0.3)] cursor-pointer shrink-0 flex items-center gap-1 active:scale-95">
                                        <span>+</span> Add to Pie
                                    </button>
                                </div>

                                <!-- Autocomplete Dropdown Popover -->
                                <div id="pb-ticker-search-dropdown" class="hidden absolute left-0 right-0 top-full mt-2 max-h-80 overflow-y-auto rounded-2xl bg-[#090d16]/95 border border-white/15 shadow-[0_20px_50px_rgba(0,0,0,0.8)] z-50 divide-y divide-white/5 backdrop-blur-2xl">
                                    <!-- Populated dynamically by renderTickerSearchResults -->
                                </div>
                            </div>

                            <!-- Upgraded Modern Glassy Allocation Spectrum Section -->
                            <div class="space-y-4 pt-1">
                                <!-- Top Bar Summary HUD -->
                                <div class="flex items-center justify-between flex-wrap gap-2 px-1">
                                    <div class="flex items-center gap-2">
                                        <span class="text-[10px] font-bold uppercase tracking-wider text-gray-400 flex items-center gap-1.5 font-mono">
                                            <span>📊</span> Allocation Spectrum
                                        </span>
                                        <span id="pb-line-hud-badge" class="px-2 py-0.5 rounded-full text-[9.5px] font-mono font-bold bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">100% Target</span>
                                    </div>
                                    <div id="pb-line-hud-inspect" class="text-[10px] font-mono text-gray-400">
                                        Hover position to inspect target vs actual drift
                                    </div>
                                </div>

                                <!-- Ultra-sleek Unified Glass Ribbon with Dynamic Glow Slices -->
                                <div class="relative w-full rounded-2xl bg-black/50 p-2 border border-white/10 shadow-[inset_0_2px_8px_rgba(0,0,0,0.6)] backdrop-blur-md">
                                    <div id="pb-allocation-visual-bar" class="w-full h-10 rounded-xl overflow-hidden flex items-stretch gap-1 select-none">
                                        <!-- Dynamically generated glowing gradient capsules -->
                                    </div>
                                </div>

                                <!-- Stepped Line Spectrum Chart (hidden/harmonized with unified ribbon) -->
                                <div class="hidden">
                                    <svg id="pb-donut" viewBox="0 0 400 36" preserveAspectRatio="none" class="w-full h-9 rounded-lg overflow-hidden select-none"></svg>
                                </div>

                                <!-- Interactive Modern Glass Legend & Holdings Chips -->
                                <div class="w-full min-w-0 space-y-2.5 pt-1">
                                    <div class="flex items-center justify-between text-[10px] font-mono text-gray-400 pb-1.5 border-b border-white/5">
                                        <span class="uppercase tracking-wider font-semibold">Active Allocations &amp; Drift</span>
                                        <span class="text-gray-400 text-[9.5px]">Hover to highlight • Click chip to focus • Click ✕ to remove</span>
                                    </div>
                                    <div id="pb-allocation-legend" class="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2.5">
                                        <!-- Dynamically populated with frosted glass cards -->
                                    </div>
                                </div>
                            </div>

                        </div>

                        """
    text = text[:p_card] + new_card_markup + text[p_end:]
    print("Replaced Target Portfolio Pie card markup with modern glassy design!")
else:
    print(f"Error locating card: p_card={p_card}, p_end={p_end}")

with open(path_html, "w", encoding="utf-8") as f:
    f.write(text)

print("Updated HTML successfully!")
