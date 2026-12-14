# -*- coding: utf-8 -*-
path_html = r"C:\Users\Vill3\Desktop\kalshi-ai-trader\static\saas_dashboard.html"
with open(path_html, "r", encoding="utf-8") as f:
    text = f.read()

# 1. Remove Preset Strategy Selector Pills from HTML
marker_preset_start = "<!-- Right: Preset Strategy Selector Pills -->"
marker_preset_end = "<!-- Hidden legacy compat elements so no background scripts break -->"

p_start = text.find(marker_preset_start)
p_end = text.find(marker_preset_end, p_start)

if p_start != -1 and p_end != -1:
    user_controlled_badge = """<!-- Right: User-Controlled Indicator -->
                            <div class="flex items-center gap-1.5 px-3 py-1 rounded-xl bg-emerald-500/10 border border-emerald-500/25">
                                <span class="w-2 h-2 rounded-full bg-emerald-400 animate-pulse"></span>
                                <span class="text-[10px] font-mono font-bold text-emerald-300 uppercase tracking-wider">User-Controlled Portfolio</span>
                            </div>
                        </div>

                        """
    text = text[:p_start] + user_controlled_badge + text[p_end:]
    print("Replaced preset strategy selector pills with user-controlled indicator.")
else:
    print("Warning: could not locate preset strategy selector pills in HTML.")

# 2. Add Research Stock Modal markup before closing body or near other modals
research_modal_html = """
<!-- Stock Deep Research & Dividend Modal -->
<div id="stock-research-modal" class="hidden fixed inset-0 z-50 overflow-y-auto bg-black/80 backdrop-blur-md flex items-center justify-center p-3 sm:p-5">
    <div class="relative w-full max-w-2xl bg-[#0c121e] border border-white/15 rounded-2xl shadow-2xl p-4 sm:p-6 space-y-4">
        <!-- Close Button -->
        <button type="button" onclick="closeStockResearchModal()" class="absolute top-4 right-4 text-gray-400 hover:text-white text-base bg-white/5 hover:bg-white/10 w-8 h-8 rounded-full flex items-center justify-center cursor-pointer transition-all">✕</button>

        <!-- Header: Symbol, Name, Badges -->
        <div class="flex items-start justify-between pr-8 flex-wrap gap-2">
            <div>
                <div class="flex items-center gap-2 flex-wrap">
                    <span id="srm-symbol" class="text-xl sm:text-2xl font-black text-white font-mono">--</span>
                    <span id="srm-asset-type" class="px-2 py-0.5 rounded text-[9.5px] font-bold uppercase bg-cyan-500/15 text-cyan-300 border border-cyan-500/30">EQUITY</span>
                    <span id="srm-badge" class="px-2 py-0.5 rounded text-[9.5px] font-bold bg-amber-500/15 text-amber-300 border border-amber-500/30">👑 Dividend King</span>
                </div>
                <div id="srm-name" class="text-xs sm:text-sm text-gray-400 font-medium mt-0.5">--</div>
            </div>
            <div class="text-right font-mono">
                <div id="srm-price" class="text-xl sm:text-2xl font-black text-white">$0.00</div>
                <div id="srm-change" class="text-xs font-bold text-gray-400">+0.00%</div>
            </div>
        </div>

        <!-- Metric Badges Row -->
        <div class="grid grid-cols-2 sm:grid-cols-4 gap-2 pt-1 font-mono">
            <div class="p-2.5 rounded-xl bg-white/[0.03] border border-white/5">
                <div class="text-[9px] uppercase tracking-wider text-gray-400 font-bold">Dividend Yield</div>
                <div id="srm-yield" class="text-sm sm:text-base font-black text-emerald-400 mt-0.5">--</div>
            </div>
            <div class="p-2.5 rounded-xl bg-white/[0.03] border border-white/5">
                <div class="text-[9px] uppercase tracking-wider text-gray-400 font-bold">Payout Cycle</div>
                <div id="srm-freq" class="text-xs font-bold text-cyan-300 mt-1 truncate">Quarterly</div>
            </div>
            <div class="p-2.5 rounded-xl bg-white/[0.03] border border-white/5">
                <div class="text-[9px] uppercase tracking-wider text-gray-400 font-bold">Growth Streak</div>
                <div id="srm-streak" class="text-sm sm:text-base font-black text-purple-300 mt-0.5">--</div>
            </div>
            <div class="p-2.5 rounded-xl bg-white/[0.03] border border-white/5">
                <div class="text-[9px] uppercase tracking-wider text-gray-400 font-bold">Dip Radar</div>
                <div id="srm-dip" class="text-xs font-bold text-cyan-300 mt-1 truncate">--</div>
            </div>
        </div>

        <!-- 12-Month Calendar Payout Visualizer -->
        <div class="p-3 rounded-xl bg-black/40 border border-white/10 space-y-1.5">
            <div class="flex items-center justify-between text-[10px] font-bold text-gray-300 uppercase tracking-wider">
                <span>🗓️ Annual Payout Schedule (12-Month Calendar)</span>
                <span id="srm-payout-desc" class="text-emerald-400 font-mono text-[9.5px]">--</span>
            </div>
            <div id="srm-schedule-grid" class="grid grid-cols-6 sm:grid-cols-12 gap-1 pt-1">
                <!-- 12 month pills dynamically generated -->
            </div>
        </div>

        <!-- Investment Thesis / Description -->
        <div class="p-3 rounded-xl bg-white/[0.02] border border-white/5 space-y-1">
            <div class="text-[10px] font-bold text-gray-400 uppercase tracking-wider flex items-center gap-1.5">
                <span>💡 Investment Moat &amp; Dividend Thesis</span>
            </div>
            <div id="srm-thesis" class="text-xs text-gray-300 leading-relaxed font-sans">--</div>
        </div>

        <!-- Superinvestor Backing -->
        <div id="srm-super-row" class="text-[10.5px] font-mono text-purple-300 bg-purple-500/10 border border-purple-500/20 px-3 py-1.5 rounded-xl">
            🏛️ Backed by: <span id="srm-superinvestors" class="text-purple-200">--</span>
        </div>

        <!-- 52-Week Range & Support -->
        <div class="flex items-center justify-between text-[10.5px] font-mono text-gray-400 px-1 pt-1 flex-wrap gap-2">
            <div>52W Range: <span id="srm-52w" class="text-white font-bold">$0.00 – $0.00</span></div>
            <div>Support Level: <span id="srm-support" class="text-cyan-300 font-bold">$0.00</span></div>
            <div>RSI: <span id="srm-rsi" class="text-gray-200 font-bold">--</span></div>
        </div>

        <!-- Footer Actions: Weight Setting + Add to Pie / Buy Button -->
        <div class="flex items-center justify-between pt-3 border-t border-white/10 flex-wrap gap-3">
            <div class="flex items-center gap-2">
                <span class="text-[10.5px] font-mono text-gray-400 uppercase">Target Weight:</span>
                <div class="flex items-center gap-1 bg-black/60 border border-white/15 rounded-lg px-2 py-1">
                    <button type="button" onclick="adjustModalWeight(-5)" class="w-5 h-5 rounded bg-white/10 hover:bg-white/20 text-white text-[11px] font-bold flex items-center justify-center cursor-pointer select-none">−</button>
                    <input type="number" id="srm-weight-input" value="16.67" min="1" max="100" step="0.5" class="w-12 bg-transparent text-xs font-mono font-bold text-emerald-300 text-center outline-none">
                    <span class="text-[10.5px] font-mono text-emerald-400">%</span>
                    <button type="button" onclick="adjustModalWeight(5)" class="w-5 h-5 rounded bg-white/10 hover:bg-white/20 text-white text-[11px] font-bold flex items-center justify-center cursor-pointer select-none">+</button>
                </div>
            </div>
            <div class="flex items-center gap-2">
                <button type="button" id="srm-action-btn" onclick="modalAddStockToPie()" class="px-4 py-2 rounded-xl bg-emerald-500 hover:bg-emerald-400 active:bg-emerald-600 text-slate-950 font-black text-xs transition-all shadow-md cursor-pointer flex items-center gap-1.5 active:scale-95">
                    <span>+</span> <span>Add to Portfolio Pie</span>
                </button>
            </div>
        </div>
    </div>
</div>
"""

if 'id="stock-research-modal"' not in text:
    p_body = text.rfind("</body>")
    if p_body != -1:
        text = text[:p_body] + research_modal_html + "\n\n" + text[p_body:]
        print("Injected stock-research-modal markup successfully!")
    else:
        print("Warning: </body> not found.")

# 3. Add Discover Tab search input & interactive filter pills
discover_search_bar = """
                        <!-- Discover Tab Interactive Search & Filter Controls -->
                        <div id="pb-discover-controls" class="space-y-2 pb-2">
                            <div class="flex items-center gap-2 p-1.5 rounded-xl bg-black/60 border border-white/15 focus-within:border-emerald-500/60 focus-within:ring-2 focus-within:ring-emerald-500/20 transition-all">
                                <span class="pl-2.5 pr-2 text-gray-400 text-xs">🔍</span>
                                <input type="text" id="pb-discover-search-input" oninput="onDiscoverSearchInput(this.value)" placeholder="Search any stock, ETF, or Dividend King to research & add (e.g. MO, PG, JNJ, O, JEPI)..." class="w-full bg-transparent text-xs font-mono font-bold text-white placeholder-gray-500 outline-none pr-4">
                            </div>
                        </div>
"""

p_cat_filters = text.find('id="pb-catalog-filters"')
if p_cat_filters != -1 and 'id="pb-discover-search-input"' not in text:
    p_div_start = text.rfind('<div id="pb-catalog-filters"', 0, p_cat_filters + 30)
    text = text[:p_div_start] + discover_search_bar + "\n\n                        " + text[p_div_start:]
    print("Injected Discover Tab search input!")

# 4. Update Discover tab filter buttons to include Monthly Income, Dividend Kings, High Yield, 13F Moats
p_filters_inner = text.find('onclick="filterPortfolioCatalog(\'ALL\')"', p_cat_filters)
if p_filters_inner != -1:
    p_wrap_end = text.find('</div>\n\n\n\n                        </div>', p_filters_inner)
    updated_filter_buttons = """<button type="button" onclick="filterPortfolioCatalog('ALL')" data-cat="ALL" class="pb-cat-filter-btn px-2.5 py-1 rounded-lg text-[9.5px] font-bold bg-emerald-500/20 text-emerald-300 cursor-pointer">All</button>
                                <button type="button" onclick="filterPortfolioCatalog('MONTHLY_INCOME')" data-cat="MONTHLY_INCOME" class="pb-cat-filter-btn px-2.5 py-1 rounded-lg text-[9.5px] font-bold bg-white/5 text-gray-400 cursor-pointer">💵 Monthly Income</button>
                                <button type="button" onclick="filterPortfolioCatalog('DIVIDEND_KING')" data-cat="DIVIDEND_KING" class="pb-cat-filter-btn px-2.5 py-1 rounded-lg text-[9.5px] font-bold bg-white/5 text-gray-400 cursor-pointer">👑 Dividend Kings</button>
                                <button type="button" onclick="filterPortfolioCatalog('DIVIDEND_GROWTH')" data-cat="DIVIDEND_GROWTH" class="pb-cat-filter-btn px-2.5 py-1 rounded-lg text-[9.5px] font-bold bg-white/5 text-gray-400 cursor-pointer">📈 Dividend Growth</button>
                                <button type="button" onclick="filterPortfolioCatalog('SUPERINVESTOR_13F')" data-cat="SUPERINVESTOR_13F" class="pb-cat-filter-btn px-2.5 py-1 rounded-lg text-[9.5px] font-bold bg-white/5 text-gray-400 cursor-pointer">🏛️ Buffett &amp; 13F</button>"""
    p_btn_start = text.rfind('<button type="button"', p_cat_filters, p_filters_inner + 10)
    text = text[:p_btn_start] + updated_filter_buttons + text[p_wrap_end:]
    print("Updated Discover tab filter buttons!")

with open(path_html, "w", encoding="utf-8") as f:
    f.write(text)

print("Updated saas_dashboard.html markup successfully!")
