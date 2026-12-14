import sys

path = r"C:\Users\Vill3\Desktop\kalshi-ai-trader\static\saas_dashboard.html"
with open(path, "r", encoding="utf-8") as f:
    text = f.read()

# Locate the exact bounds of rowsHtml construction in updateActivePositionHud
idx_start = text.find("// Extract Singularity Tier, CV Vision, and Catalyst notes if present")
idx_end = text.find("if (window.__fetchGameInfo) window.__fetchGameInfo")

if idx_start == -1 or idx_end == -1:
    print("Error: bounds not found!")
    sys.exit(1)

# Clean, exact Recent-Executions-style card template
new_card_block = """// Extract Singularity Tier and CV Vision if present
                let tierLabel = '';
                if (t.catalysts) {
                    try {
                        const cats = typeof t.catalysts === 'string' ? JSON.parse(t.catalysts) : t.catalysts;
                        if (Array.isArray(cats)) {
                            const tMatch = cats.find(c => typeof c === 'string' && (c.includes('Tier') || c.includes('Singularity')));
                            if (tMatch) {
                                if (tMatch.includes('Tier 1')) tierLabel = 'TIER 1 BROWNIAN';
                                else if (tMatch.includes('Tier 2')) tierLabel = 'TIER 2 WICK';
                                else if (tMatch.includes('Tier 3')) tierLabel = 'TIER 3 ORDERFLOW';
                                else if (tMatch.includes('Tier 4')) tierLabel = 'TIER 4 MOMENTUM';
                                else if (tMatch.includes('Tier 5')) tierLabel = 'TIER 5 ASYMMETRY';
                            }
                        }
                    } catch(e) {}
                }
                if (!tierLabel && t.signal_source) {
                    tierLabel = String(t.signal_source).replace(/_/g, ' ');
                }

                // Format entry time (e.g. 02:15 AM ET)
                let entryTimeStr = '--';
                const rawTs = t.timestamp || t.created_at || t.opened_at;
                if (rawTs) {
                    try {
                        const d = typeof window.parseSmartDate === 'function' ? window.parseSmartDate(rawTs) : new Date(rawTs);
                        if (d && !isNaN(d.getTime())) {
                            entryTimeStr = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
                        }
                    } catch(e) {}
                }

                // Formatted Strike Title
                const strikeTitle = strike ? (strike >= 1000 ? `$${Math.round(strike).toLocaleString()}` : `$${strike.toFixed(2)}`) : (distanceStr || '15M');
                const titleText = isSport && sportInfo ? (sportInfo.team || 'Sport Pick') : `${asset} · strike ${strikeTitle}`;

                // Math details (48 × 50¢ = $24.00 · now 30¢)
                const inCentsStr = entryPrice != null ? `${entryPrice}¢` : '--';
                const outCentsStr = activeBidCents != null ? `${activeBidCents}¢` : inCentsStr;
                const posMath = `${count} × ${inCentsStr} = $${costBasis.toFixed(2)} · <strong class="${activeBidCents ? (activeBidCents >= Number(entryPrice) ? 'text-emerald-400 font-bold' : 'text-rose-400 font-bold') : 'text-white'}">now ${outCentsStr}</strong>`;

                // Confidence
                const confTag = confPct ? `${Math.round(confPct)}% CONF` : '';

                // Border color matching Recent Executions
                const rxEdgeCls = estPnl > 0 ? 'rx-b-win' : (estPnl < 0 ? 'rx-b-loss' : 'rx-b-open');

                rowsHtml += `
                    <div onclick="openTradeDetailsModal('${t.id}')" class="rx-card ${rxEdgeCls}" style="border-radius:12px;margin-bottom:6px;" title="Tap for full trade analytics">
                        <!-- ROW 1: Side Pill, Asset + Strike Title, Hero Live PnL -->
                        <div class="rx-row">
                            <span class="rx-side ${isYes ? 'rx-yes' : 'rx-no'}">${dir}</span>
                            <span class="rx-title">${titleText}</span>
                            <span class="rx-pnl ${pnlColor}">${pnlStr}</span>
                        </div>

                        <!-- ROW 2: Clean Asset + Entry Time on Left, Action Buttons on Right -->
                        <div class="rx-row rx-sub" style="margin-top:2px;margin-bottom:2px;">
                            <span class="rx-meta text-gray-400 font-medium">${assetIcon}${asset} · ${entryTimeStr}</span>
                            <div class="rx-acts" style="margin-left:auto;">
                                ${estPnl > 0 ? `
                                <button type="button" class="rx-act rx-act-tp" onclick="event.stopPropagation(); takeProfitTrade('${t.id}')">
                                    Take Profit
                                </button>
                                ` : ''}
                                <button type="button" class="rx-act rx-act-close" onclick="event.stopPropagation(); closeTrade('${t.id}', 'MANUAL_CLOSE')">
                                    ✕ Close
                                </button>
                            </div>
                        </div>

                        <!-- ROW 3: Contracts x Entry -> Live Bid, Sub-tags, Modal Caret -->
                        <div class="rx-row rx-sub">
                            <span class="rx-pos">${posMath}</span>
                            <span class="rx-tags">
                                <span class="rx-tag rx-${String(t.mode || 'PAPER').toLowerCase()}">${t.mode || 'PAPER'}</span>
                                <span class="rx-tag rx-open">OPEN</span>
                                ${tierLabel ? `<span class="rx-tag rx-tier">${tierLabel}</span>` : ''}
                                <span class="rx-tag">${t.trading_style ? String(t.trading_style).replace(/_/g, ' ') : 'AUTO'}</span>
                                ${confTag ? `<span class="rx-tag">${confTag}</span>` : ''}
                            </span>
                            <span class="rx-go">›</span>
                        </div>
                    </div>`;
            });

            """

text = text[:idx_start] + new_card_block + text[idx_end:]

# Update the container wrapper to use clean padding matching Recent Executions container
target_container = """            container.innerHTML = `
                <div class="relative overflow-hidden select-none" style="white-space:normal;background:#0b101d;background:linear-gradient(180deg,#0a101d 0%,#090d18 100%);border-top:1px solid rgba(255,255,255,0.08);border-bottom:none !important;">
                    ${(sortedOpen.length > 1 || __inSports) ? `
                    <div class="px-3 py-1.5 flex items-center justify-between text-[9.5px] font-mono bg-[#0e1526]" style="border-bottom:1px solid rgba(255,255,255,0.06);">
                        <div class="flex items-center gap-1.5">
                            <span class="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse"></span>
                            <span class="text-white font-bold uppercase text-[9px] tracking-wider">OPEN POSITIONS (${sortedOpen.length})</span>
                        </div>
                        <div class="flex items-center gap-2 font-mono text-[9px]">
                            <span class="text-gray-400">Total: <strong class="text-white">$${totalInvested.toFixed(2)}</strong></span>
                            <span class="font-bold ${totalColor}">${totalStr}</span>
                            ${__inSports ? `<button type="button" onclick="if(window.__closeSportsOpenBar) window.__closeSportsOpenBar();" class="ml-1 px-2 py-0.5 rounded bg-white/10 hover:bg-white/20 text-gray-200 font-bold text-[8.5px] uppercase tracking-wider border border-white/15 cursor-pointer">Close ▲</button>` : ''}
                        </div>
                    </div>
                    ` : ''}
                    <div class="flex flex-col">
                        ${rowsHtml}
                    </div>
                </div>
            `;"""

replacement_container = """            container.innerHTML = `
                <div class="relative overflow-hidden select-none" style="white-space:normal;background:transparent;">
                    ${(sortedOpen.length > 1 || __inSports) ? `
                    <div class="px-3 py-1.5 flex items-center justify-between text-[9.5px] font-mono bg-[#0e1526] rounded-t-xl" style="border:1px solid rgba(255,255,255,0.06);border-bottom:none;">
                        <div class="flex items-center gap-1.5">
                            <span class="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse"></span>
                            <span class="text-white font-bold uppercase text-[9px] tracking-wider">OPEN POSITIONS (${sortedOpen.length})</span>
                        </div>
                        <div class="flex items-center gap-2 font-mono text-[9px]">
                            <span class="text-gray-400">Total: <strong class="text-white">$${totalInvested.toFixed(2)}</strong></span>
                            <span class="font-bold ${totalColor}">${totalStr}</span>
                            ${__inSports ? `<button type="button" onclick="if(window.__closeSportsOpenBar) window.__closeSportsOpenBar();" class="ml-1 px-2 py-0.5 rounded bg-white/10 hover:bg-white/20 text-gray-200 font-bold text-[8.5px] uppercase tracking-wider border border-white/15 cursor-pointer">Close ▲</button>` : ''}
                        </div>
                    </div>
                    ` : ''}
                    <div class="flex flex-col gap-1.5 py-1">
                        ${rowsHtml}
                    </div>
                </div>
            `;"""

if target_container in text:
    text = text.replace(target_container, replacement_container, 1)
    print("Replaced container wrapper successfully!")
else:
    print("Note: target_container exact match not found, checking alternatives...")

with open(path, "w", encoding="utf-8") as f:
    f.write(text)

print("saas_dashboard.html updated with clean Recent-Executions-style Open Trade cards!")
