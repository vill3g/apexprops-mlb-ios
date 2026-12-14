# -*- coding: utf-8 -*-
path_html = r"C:\Users\Vill3\Desktop\kalshi-ai-trader\static\saas_dashboard.html"
with open(path_html, "r", encoding="utf-8") as f:
    text = f.read()

# Replace renderPortfolioCatalog and add research modal support
old_fn_start = text.find("function renderPortfolioCatalog(catalog) {")
old_fn_end = text.find("function renderInvestmentsHoldingsTab() {", old_fn_start)

new_js = """function renderPortfolioCatalog(catalog) {
    const container = document.getElementById('pb-curated-catalog-container');
    if (!container) return;
    const filter = window.currentCatalogCategoryFilter || 'ALL';
    const searchQuery = (window.__discoverSearchQuery || '').trim().toUpperCase();

    let filtered = catalog.filter(c => {
        if (searchQuery) {
            const sym = (c.symbol || '').toUpperCase();
            const nm = (c.name || '').toUpperCase();
            const th = (c.thesis || '').toUpperCase();
            if (!sym.includes(searchQuery) && !nm.includes(searchQuery) && !th.includes(searchQuery)) return false;
        }
        if (filter === 'ALL') return true;
        if (filter === 'DIVIDEND_KING') return c.category === 'DIVIDEND_KING';
        if (filter === 'DIVIDEND_GROWTH') return c.category === 'DIVIDEND_GROWTH' || c.category === 'DIVIDEND_KING';
        return c.category === filter;
    });

    if (!filtered.length) {
        container.innerHTML = `
            <div class="col-span-full py-10 text-center space-y-2">
                <div class="text-gray-400 text-xs font-mono">No stocks matched query "${searchQuery || filter}".</div>
                <button type="button" onclick="openStockResearchModal('${searchQuery}')" class="px-3.5 py-1.5 rounded-xl bg-cyan-500/20 hover:bg-cyan-500/30 text-cyan-300 font-bold text-xs border border-cyan-500/40 cursor-pointer">
                    🔍 Deep Research "${searchQuery}" &amp; Add to Pie
                </button>
            </div>
        `;
        return;
    }

    container.innerHTML = filtered.map(c => {
        const inPie = Boolean(c.in_user_pie);
        const superList = (c.superinvestors || []).join(' · ');
        const freq = c.payout_frequency || 'Quarterly';
        const isMonthly = freq.toLowerCase().includes('monthly');
        const freqPill = isMonthly
            ? `<span class="px-1.5 py-0.5 rounded text-[8.5px] font-bold bg-emerald-500/20 text-emerald-300 border border-emerald-500/30">Monthly Payout</span>`
            : `<span class="px-1.5 py-0.5 rounded text-[8.5px] font-bold bg-white/5 text-gray-300 border border-white/10">${freq}</span>`;

        return `
        <div class="p-3.5 rounded-2xl bg-[#0c121e] flex flex-col justify-between gap-2.5 shadow-lg border border-white/5 hover:border-white/15 transition-all">
            <div>
                <div class="flex items-start justify-between gap-2">
                    <div>
                        <div class="flex items-center gap-1.5 flex-wrap">
                            <span class="text-sm font-black text-white font-mono cursor-pointer hover:text-cyan-300" onclick="openStockResearchModal('${c.symbol}')">${c.symbol}</span>
                            <span class="text-[8.5px] font-bold px-1.5 py-0.2 rounded bg-amber-500/15 text-amber-300">${c.badge}</span>
                            ${freqPill}
                        </div>
                        <div class="text-[10.5px] text-gray-400 mt-0.5">${c.name}</div>
                    </div>
                    <div class="text-right font-mono">
                        <div class="text-xs font-black text-white">$${Number(c.price).toFixed(2)}</div>
                        <div class="text-[9.5px] font-bold text-emerald-400">${Number(c.dividend_yield_pct).toFixed(2)}% Yield</div>
                    </div>
                </div>
                ${superList ? `<div class="mt-1.5 text-[9px] font-mono text-purple-300 truncate">🏛️ ${superList}</div>` : ''}
                <div class="mt-1 text-[9.5px] text-gray-400 line-clamp-2 leading-relaxed">${c.thesis}</div>
            </div>
            <div class="flex items-center justify-between pt-2 border-t border-white/5 flex-wrap gap-2">
                <span class="text-[9px] font-mono text-cyan-300">${c.dip_label || 'DIP RADAR'}</span>
                <div class="flex items-center gap-1.5">
                    <button type="button" onclick="openStockResearchModal('${c.symbol}')" class="px-2.5 py-1 rounded-xl bg-white/10 hover:bg-white/20 text-gray-200 hover:text-white text-[9.5px] font-bold cursor-pointer transition-all flex items-center gap-1">
                        <span>🔍 Research</span>
                    </button>
                    ${inPie
                        ? `<button type="button" onclick="quickBuyPortfolioSymbol('${c.symbol}', 25)" class="px-2.5 py-1 rounded-xl bg-emerald-500/20 text-emerald-300 text-[9.5px] font-black cursor-pointer transition-all">✓ In Pie · +$25</button>`
                        : `<button type="button" onclick="addCatalogStockToPie('${c.symbol}')" class="px-2.5 py-1 rounded-xl bg-cyan-500/20 hover:bg-cyan-500/35 text-cyan-300 text-[9.5px] font-black cursor-pointer transition-all">+ Add to Pie</button>`
                    }
                </div>
            </div>
        </div>`;
    }).join('');
}

function onDiscoverSearchInput(val) {
    window.__discoverSearchQuery = val;
    if (window.currentPortfolioBuilderData) {
        renderPortfolioCatalog(window.currentPortfolioBuilderData.curated_catalog || []);
    }
}

// --- Deep Stock Research & Dividend Modal System ---
window.currentResearchData = null;

async function openStockResearchModal(symbol) {
    if (!symbol) return;
    const sym = String(symbol).trim().toUpperCase();
    const modal = document.getElementById('stock-research-modal');
    if (!modal) return;

    modal.classList.remove('hidden');
    document.getElementById('srm-symbol').textContent = sym;
    document.getElementById('srm-name').textContent = 'Loading live financials & dividend history...';
    document.getElementById('srm-price').textContent = '...';
    document.getElementById('srm-yield').textContent = '...';
    document.getElementById('srm-schedule-grid').innerHTML = '<div class="col-span-full text-center text-xs text-gray-400 py-2">Fetching payout calendar...</div>';

    const token = localStorage.getItem('saas_token');
    try {
        const res = await fetch((window.API_BASE_URL || '') + `/api/engine/investments/portfolio-builder/research?symbol=${encodeURIComponent(sym)}`, {
            headers: token ? { 'Authorization': `Bearer ${token}` } : {}
        });
        if (!res.ok) throw new Error('Research failed');
        const data = await res.json();
        window.currentResearchData = data;

        document.getElementById('srm-symbol').textContent = data.symbol;
        document.getElementById('srm-name').textContent = data.name;
        document.getElementById('srm-asset-type').textContent = data.asset_type;
        document.getElementById('srm-badge').textContent = data.badge;
        document.getElementById('srm-price').textContent = '$' + Number(data.price || 0).toFixed(2);
        
        const chg = Number(data.change_pct || 0);
        const chgEl = document.getElementById('srm-change');
        chgEl.textContent = (chg >= 0 ? '+' : '') + chg.toFixed(2) + '% Today';
        chgEl.className = 'text-xs font-bold font-mono ' + (chg >= 0 ? 'text-emerald-400' : 'text-rose-400');

        document.getElementById('srm-yield').textContent = Number(data.dividend_yield_pct || 0).toFixed(2) + '%';
        document.getElementById('srm-freq').textContent = data.payout_frequency || 'Quarterly';
        document.getElementById('srm-streak').textContent = (data.div_growth_streak_yrs || 0) + ' Yrs';
        document.getElementById('srm-dip').textContent = data.dip_label || 'STEADY DCA';

        // Payout Schedule 12-month calendar
        const pDesc = document.getElementById('srm-payout-desc');
        pDesc.textContent = data.payout_frequency || '';
        const grid = document.getElementById('srm-schedule-grid');
        const schedule = data.payout_schedule || [];
        grid.innerHTML = schedule.map(m => {
            if (m.pays) {
                return `<div class="p-1 rounded bg-emerald-500/25 border border-emerald-500/50 text-center font-mono">
                    <div class="text-[8.5px] font-black text-emerald-300 uppercase">${m.month}</div>
                    <div class="text-[7.5px] font-bold text-emerald-400">💰 PAY</div>
                </div>`;
            } else {
                return `<div class="p-1 rounded bg-white/[0.02] border border-white/5 text-center font-mono opacity-50">
                    <div class="text-[8.5px] font-bold text-gray-500 uppercase">${m.month}</div>
                    <div class="text-[7.5px] text-gray-600">—</div>
                </div>`;
            }
        }).join('');

        document.getElementById('srm-thesis').textContent = data.thesis || 'User-selected dividend asset.';
        const superEl = document.getElementById('srm-superinvestors');
        const superRow = document.getElementById('srm-super-row');
        if (data.superinvestors && data.superinvestors.length) {
            superEl.textContent = data.superinvestors.join(', ');
            superRow.classList.remove('hidden');
        } else {
            superRow.classList.add('hidden');
        }

        document.getElementById('srm-52w').textContent = `$${Number(data.low_52w || 0).toFixed(2)} – $${Number(data.high_52w || 0).toFixed(2)}`;
        document.getElementById('srm-support').textContent = `$${Number(data.support_level || 0).toFixed(2)}`;
        document.getElementById('srm-rsi').textContent = String(data.rsi || 50);

        const wtInput = document.getElementById('srm-weight-input');
        if (wtInput) {
            wtInput.value = data.user_target_weight > 0 ? data.user_target_weight : 16.67;
        }

        const actBtn = document.getElementById('srm-action-btn');
        if (data.in_user_pie) {
            actBtn.innerHTML = `<span>✓</span> <span>Update Weight (${data.user_target_weight || 16.67}%)</span>`;
            actBtn.className = 'px-4 py-2 rounded-xl bg-emerald-500/20 text-emerald-300 font-black text-xs transition-all border border-emerald-500/40 cursor-pointer active:scale-95';
        } else {
            actBtn.innerHTML = `<span>+</span> <span>Add to Portfolio Pie</span>`;
            actBtn.className = 'px-4 py-2 rounded-xl bg-emerald-500 hover:bg-emerald-400 active:bg-emerald-600 text-slate-950 font-black text-xs transition-all shadow-md cursor-pointer active:scale-95';
        }
    } catch (e) {
        console.error('[PortfolioBuilder] openStockResearchModal error:', e);
        document.getElementById('srm-name').textContent = 'Could not load data for ' + sym;
    }
}

function closeStockResearchModal() {
    const modal = document.getElementById('stock-research-modal');
    if (modal) modal.classList.add('hidden');
}

function adjustModalWeight(delta) {
    const wtIn = document.getElementById('srm-weight-input');
    if (!wtIn) return;
    let val = parseFloat(wtIn.value || '16.67') + delta;
    val = Math.max(1, Math.min(100, Math.round(val * 10) / 10));
    wtIn.value = val;
}

async function modalAddStockToPie() {
    if (!window.currentResearchData) return;
    const sym = window.currentResearchData.symbol;
    const wtIn = document.getElementById('srm-weight-input');
    const weight = wtIn ? parseFloat(wtIn.value || '16.67') : 16.67;

    const token = localStorage.getItem('saas_token');
    try {
        const res = await fetch((window.API_BASE_URL || '') + '/api/engine/investments/portfolio-builder/targets', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                ...(token ? { 'Authorization': `Bearer ${token}` } : {})
            },
            body: JSON.stringify({
                action: 'ADD_SYMBOL',
                symbol: sym,
                weight: weight,
                name: window.currentResearchData.name,
                dividend_yield_pct: window.currentResearchData.dividend_yield_pct,
                thesis: window.currentResearchData.thesis
            })
        });
        if (res.ok) {
            const data = await res.json();
            window.currentPortfolioBuilderData = data;
            renderPortfolioBuilder(data);
            closeStockResearchModal();
        }
    } catch (e) {
        console.error('[PortfolioBuilder] modalAddStockToPie error:', e);
    }
}

"""

if old_fn_start != -1 and old_fn_end != -1:
    text = text[:old_fn_start] + new_js + "\n\n" + text[old_fn_end:]
    print("Replaced renderPortfolioCatalog and added research modal js!")
else:
    print("Warning: could not locate renderPortfolioCatalog in JS.")

with open(path_html, "w", encoding="utf-8") as f:
    f.write(text)

print("Updated JS successfully!")
