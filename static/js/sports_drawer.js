// --- SPORTS DRAWER HELPER FUNCTIONS ---
window.__drawerLadderCfg = {
    STANDARD: { starting_stake: 10, legs_per_step: 2, target_odds: 0.54, active_leagues: ['NBA', 'NHL', 'NCAAF', 'NFL', 'SOC'], market_types: ['MONEYLINE', 'SPREAD', 'TOTAL', 'PLAYER_PROP'], auto_rollover: true, is_enabled: false },
    COMPOUNDER_100: { starting_stake: 10, legs_per_step: 5, min_leg_floor: 0.88, target_steps: 15, guards: ['BAN_NBA_OVERS', 'Q4_CLOCK_GUARD', 'ALT_SPREADS_UNDERS', 'NBA_NHL_MLB', 'NFL_NCAAF', 'SOCCER_9'], auto_rollover: true, is_enabled: false }
};

function _sportsAuthHeaders() {
    const token = localStorage.getItem('saas_token') || localStorage.getItem('app_api_token') || '';
    return { 'Content-Type': 'application/json', ...(token ? { 'Authorization': `Bearer ${token}` } : {}) };
}

window.toggleLadderMasterEnabled = async function(ladderType, checked) {
    const lType = String(ladderType || 'STANDARD').toUpperCase();
    window.__drawerLadderCfg[lType].is_enabled = !!checked;
    try {
        const uid = window.currentUserId || 7;
        await fetch((window.API_BASE_URL || '') + `/api/engine/sports/ladder/toggle?ladder_type=${lType}&is_enabled=${!!checked}&user_id=${uid}`, {
            method: 'POST', headers: _sportsAuthHeaders()
        });
        if (typeof window.updateSportsNavStatus === 'function') window.updateSportsNavStatus();
        if (typeof loadSportsLadder === 'function') await loadSportsLadder(true);
    } catch(e) { console.error('Failed to toggle ladder enabled:', e); }
};

window.setLadderStartingStake = async function(amount) {
    window.__drawerLadderCfg.STANDARD.starting_stake = amount;
    document.querySelectorAll('.ladder-stake-btn').forEach(b => {
        b.className = b.textContent.includes('$' + amount)
            ? 'ladder-stake-btn py-1.5 rounded-lg font-mono font-bold text-xs bg-emerald-500/20 text-emerald-300 border border-emerald-500/40'
            : 'ladder-stake-btn py-1.5 rounded-lg font-mono font-bold text-xs bg-white/5 text-gray-400 border border-white/10 hover:text-white';
    });
    await window.saveCoreLadderDrawerConfig();
};

window.setCoreDrawerLegs = async function(legs) {
    window.__drawerLadderCfg.STANDARD.legs_per_step = legs;
    document.querySelectorAll('.core-legs-btn').forEach(b => {
        const active = Number(b.dataset.coreLegs) === legs;
        b.className = active
            ? 'core-legs-btn py-1.5 rounded-lg font-mono font-bold text-xs bg-cyan-500/20 text-cyan-300 border border-cyan-500/40'
            : 'core-legs-btn py-1.5 rounded-lg font-mono font-bold text-xs bg-white/5 text-gray-400 border border-white/10 hover:text-white';
    });
    const badge = document.getElementById('drawer-core-legs-badge');
    if (badge) badge.textContent = `${legs} Leg${legs > 1 ? 's' : ''}`;
    await window.saveCoreLadderDrawerConfig();
};

window.onCoreDrawerOddsInput = function(cents) {
    const val = Math.max(40, Math.min(85, Number(cents) || 53));
    window.__drawerLadderCfg.STANDARD.target_odds = val / 100.0;
    const badge = document.getElementById('drawer-core-odds-badge');
    if (badge) badge.textContent = `${val}¢`;
};

window.saveCoreLadderDrawerConfig = async function() {
    const c = window.__drawerLadderCfg.STANDARD;
    try {
        localStorage.setItem('core_ladder_custom_config', JSON.stringify({
            legs_per_step: c.legs_per_step, target_odds: c.target_odds, active_leagues: c.active_leagues, market_types: c.market_types
        }));
    } catch(_) {}
    try {
        const uid = window.currentUserId || 7;
        await fetch((window.API_BASE_URL || '') + `/api/engine/sports/ladder/start?ladder_type=STANDARD&starting_stake=${c.starting_stake}&auto_rollover=${c.auto_rollover}&is_enabled=${c.is_enabled}&user_id=${uid}`, {
            method: 'POST',
            headers: _sportsAuthHeaders(),
            body: JSON.stringify({
                starting_stake: c.starting_stake, ladder_type: 'STANDARD',
                auto_rollover: c.auto_rollover, is_enabled: c.is_enabled, user_id: uid,
                preserve_active: true,
                custom_config: { legs_per_step: c.legs_per_step, target_odds: c.target_odds, active_leagues: c.active_leagues, market_types: c.market_types }
            })
        });
        window.__ladderData = null;
        try {
            localStorage.removeItem('sports_ladder_cache_STANDARD');
            localStorage.removeItem('saas_sports_ladder_cache_STANDARD');
            localStorage.removeItem('sports_ladder_roadmap');
        } catch(_) {}
        if (typeof loadSportsLadder === 'function') await loadSportsLadder(true);
    } catch(e) { console.error('Failed to save Core Ladder config:', e); }
};

window.setR90DrawerStake = async function(amount) {
    window.__drawerLadderCfg.COMPOUNDER_100.starting_stake = amount;
    document.querySelectorAll('.r90-stake-btn').forEach(b => {
        b.className = Number(b.dataset.r90Stake) === amount
            ? 'r90-stake-btn py-1.5 rounded-lg font-mono font-bold text-xs bg-emerald-500/20 text-emerald-300 border border-emerald-500/40'
            : 'r90-stake-btn py-1.5 rounded-lg font-mono font-bold text-xs bg-white/5 text-gray-400 border border-white/10 hover:text-white';
    });
    await window.saveR90LadderDrawerConfig();
};

window.setR90DrawerLegs = async function(legs) {
    window.__drawerLadderCfg.COMPOUNDER_100.legs_per_step = legs;
    document.querySelectorAll('.r90-legs-btn').forEach(b => {
        b.className = Number(b.dataset.r90Legs) === legs
            ? 'r90-legs-btn py-1.5 rounded-lg font-mono font-bold text-xs bg-emerald-500/20 text-emerald-300 border border-emerald-500/40'
            : 'r90-legs-btn py-1.5 rounded-lg font-mono font-bold text-xs bg-white/5 text-gray-400 border border-white/10 hover:text-white';
    });
    const badge = document.getElementById('drawer-r90-legs-badge');
    if (badge) badge.textContent = `${legs} Legs`;
    await window.saveR90LadderDrawerConfig();
};

window.setR90DrawerFloor = async function(floorVal) {
    window.__drawerLadderCfg.COMPOUNDER_100.min_leg_floor = floorVal;
    document.querySelectorAll('.r90-floor-btn').forEach(b => {
        b.className = Math.abs(Number(b.dataset.r90Floor) - floorVal) < 0.005
            ? 'r90-floor-btn py-1.5 rounded-lg font-mono font-bold text-[10px] bg-emerald-500/20 text-emerald-300 border border-emerald-500/40'
            : 'r90-floor-btn py-1.5 rounded-lg font-mono font-bold text-[10px] bg-white/5 text-gray-400 border border-white/10 hover:text-white';
    });
    await window.saveR90LadderDrawerConfig();
};

window.setR90DrawerSteps = async function(steps) {
    window.__drawerLadderCfg.COMPOUNDER_100.target_steps = steps;
    document.querySelectorAll('.r90-steps-btn').forEach(b => {
        b.className = Number(b.dataset.r90Steps) === steps
            ? 'r90-steps-btn py-1.5 rounded-lg font-mono font-bold text-[10px] bg-emerald-500/20 text-emerald-300 border border-emerald-500/40'
            : 'r90-steps-btn py-1.5 rounded-lg font-mono font-bold text-[10px] bg-white/5 text-gray-400 border border-white/10 hover:text-white';
    });
    const badge = document.getElementById('drawer-r90-steps-badge');
    if (badge) badge.textContent = `${steps}-STEP`;
    await window.saveR90LadderDrawerConfig();
};

window.toggleR90DrawerGuard = async function(btn) {
    const g = btn.dataset.guard;
    const SLATES = ['NBA_NHL_MLB', 'NFL_NCAAF', 'SOCCER_9'];
    const guards = window.__drawerLadderCfg.COMPOUNDER_100.guards || [];
    const idx = guards.indexOf(g);
    if (idx >= 0 && SLATES.includes(g)) {
        const activeSlates = SLATES.filter(s => guards.includes(s));
        if (activeSlates.length <= 1) {
            if (typeof showToast === 'function') showToast('Keep at least 1 sport slate enabled.', 'warning');
            return;
        }
    }
    if (idx >= 0) guards.splice(idx, 1);
    else guards.push(g);
    window.__drawerLadderCfg.COMPOUNDER_100.guards = guards;
    btn.className = idx < 0
        ? 'r90-guard-btn px-2 py-1 rounded-lg text-[10px] font-bold bg-emerald-500/20 text-emerald-300 border border-emerald-500/40'
        : 'r90-guard-btn px-2 py-1 rounded-lg text-[10px] font-bold bg-white/5 text-gray-400 border border-white/10 hover:text-white';
    await window.saveR90LadderDrawerConfig();
};

window.saveR90LadderDrawerConfig = async function() {
    const c = window.__drawerLadderCfg.COMPOUNDER_100;
    try {
        localStorage.setItem('rollover_90_custom_config', JSON.stringify({
            r90_legs_per_step: c.legs_per_step, r90_min_leg_floor: c.min_leg_floor,
            r90_target_steps: c.target_steps, r90_guards: c.guards
        }));
    } catch(_) {}
    try {
        const uid = window.currentUserId || 7;
        await fetch((window.API_BASE_URL || '') + `/api/engine/sports/ladder/start?ladder_type=COMPOUNDER_100&starting_stake=${c.starting_stake}&auto_rollover=${c.auto_rollover}&is_enabled=${c.is_enabled}&user_id=${uid}`, {
            method: 'POST',
            headers: _sportsAuthHeaders(),
            body: JSON.stringify({
                starting_stake: c.starting_stake, ladder_type: 'COMPOUNDER_100',
                auto_rollover: c.auto_rollover, is_enabled: c.is_enabled, user_id: uid,
                preserve_active: true,
                custom_config: {
                    legs_per_step: c.legs_per_step, min_leg_floor: c.min_leg_floor,
                    max_leg_ceiling: (Number(c.min_leg_floor) <= 0.855 ? 0.92 : 0.95),
                    target_steps: c.target_steps, guards: c.guards
                }
            })
        });
        window.__rollover90Data = null;
        try {
            localStorage.removeItem('sports_ladder_cache_COMPOUNDER_100');
            localStorage.removeItem('saas_sports_ladder_cache_COMPOUNDER_100');
            localStorage.removeItem('sports_ladder_roadmap');
        } catch(_) {}
        if (typeof loadSportsLadder === 'function') await loadSportsLadder(true);
    } catch(e) { console.error('Failed to save R90 Ladder config:', e); }
};

window.toggleLadderAutoRollover = async function(checked, ladderType) {
    const lType = String(ladderType || window.__currentLadderType || 'STANDARD').toUpperCase();
    if (!window.__drawerLadderCfg) window.__drawerLadderCfg = { STANDARD: {}, COMPOUNDER_100: {}, SHADOW_INCOME: {} };
    if (!window.__drawerLadderCfg[lType]) window.__drawerLadderCfg[lType] = {};

    let targetState;
    if (typeof checked === 'boolean') {
        targetState = checked;
    } else {
        const activeData = (lType === 'COMPOUNDER_100') ? window.__rollover90Data : (lType === 'SHADOW_INCOME' ? window.__shadowIncomeData : window.__ladderData);
        const cur = (activeData && activeData.challenge && activeData.challenge.auto_rollover !== undefined)
            ? Boolean(activeData.challenge.auto_rollover)
            : Boolean(window.__drawerLadderCfg[lType].auto_rollover);
        targetState = !cur;
    }
    window.__drawerLadderCfg[lType].auto_rollover = targetState;
    const activeData = (lType === 'COMPOUNDER_100') ? window.__rollover90Data : (lType === 'SHADOW_INCOME' ? window.__shadowIncomeData : window.__ladderData);
    if (activeData && activeData.challenge) {
        activeData.challenge.auto_rollover = targetState ? 1 : 0;
    }

    try {
        const uid = window.currentUserId || 7;
        const val = targetState ? 1 : 0;
        const token = localStorage.getItem('saas_token') || localStorage.getItem('app_api_token') || '';
        const fetchOpts = {
            method: 'POST',
            headers: token ? { 'Authorization': `Bearer ${token}` } : {}
        };
        const res = await fetch((window.API_BASE_URL || '') + `/api/engine/sports/ladder/toggle_auto?user_id=${uid}&auto_rollover=${val}&ladder_type=${lType}`, fetchOpts);
        const label = lType === 'COMPOUNDER_100' ? '90% Rollover' : (lType === 'SHADOW_INCOME' ? 'Shadow Income' : 'Core Ladder');
        if (typeof showToast === 'function') {
            showToast(`${label} Auto-Rollover is now ${targetState ? 'ACTIVE' : 'OFF'}`, 'success');
        }
        if (typeof renderLadderGameBoard === 'function' && activeData) {
            renderLadderGameBoard(activeData);
        }
        if (typeof loadSportsLadder === 'function') await loadSportsLadder(true);
    } catch(e) { console.error('Failed to toggle ladder auto-rollover:', e); }
};

window.resetActiveLadderChallenge = async function(ladderType) {
    const lType = String(ladderType || 'STANDARD').toUpperCase();
    const label = lType === 'COMPOUNDER_100' ? '90% Rollover Ladder' : 'Core Ladder';
    if (!confirm(`Are you sure you want to reset ${label} back to Step 1?`)) return;
    try {
        const uid = window.currentUserId || 7;
        const c = window.__drawerLadderCfg[lType] || {};
        await fetch((window.API_BASE_URL || '') + `/api/engine/sports/ladder/reset?ladder_type=${lType}&starting_stake=${c.starting_stake || 10}&auto_rollover=${c.auto_rollover !== false}&is_enabled=${c.is_enabled !== false}&user_id=${uid}`, {
            method: 'POST', headers: _sportsAuthHeaders()
        });
        window.__rollover90Data = null;
        window.__ladderData = null;
        if (typeof loadSportsLadder === 'function') await loadSportsLadder(true);
        closeSettings();
    } catch(e) { console.error('Failed to reset ladder:', e); }
};

window.setShadowDailyTarget = async function(target) {
    document.querySelectorAll('.shadow-target-btn').forEach(b => {
        if (b.textContent.includes('$' + target)) {
            b.className = 'shadow-target-btn py-1.5 rounded-lg font-mono font-bold text-xs bg-amber-500/20 text-amber-300 border border-amber-500/40';
        } else {
            b.className = 'shadow-target-btn py-1.5 rounded-lg font-mono font-bold text-xs bg-white/5 text-gray-400 border border-white/10 hover:text-white';
        }
    });
    if (window.__shadowIncomeData) {
        window.__shadowIncomeData.daily_target = target;
    }
    try {
        const cached = localStorage.getItem('shadow_income_cache');
        if (cached) {
            const parsed = JSON.parse(cached);
            parsed.daily_target = target;
            localStorage.setItem('shadow_income_cache', JSON.stringify(parsed));
        }
    } catch(_) {}
    try { window.syncSportsUniverseBar(); } catch(_) {}
    try {
        const uid = window.currentUserId || 7;
        await fetch((window.API_BASE_URL || '') + `/api/engine/sports/shadow-income/config?user_id=${uid}&daily_wage_target=${target}`, { method: 'POST' });
        if (typeof loadShadowIncomeData === 'function') await loadShadowIncomeData();
        try { window.syncSportsUniverseBar(); } catch(_) {}
    } catch(e) { console.error('Failed to set shadow daily target:', e); }
};

window.setShadowStageMode = async function(mode) {
    document.querySelectorAll('.shadow-stage-btn').forEach(b => {
        if (b.textContent.trim() === mode) {
            b.className = 'shadow-stage-btn py-1.5 rounded-lg font-mono font-bold text-xs bg-amber-500/20 text-amber-300 border border-amber-500/40';
        } else {
            b.className = 'shadow-stage-btn py-1.5 rounded-lg font-mono font-bold text-xs bg-white/5 text-gray-400 border border-white/10 hover:text-white';
        }
    });
    const badge = document.getElementById('shadow-drawer-stage-badge');
    if (badge) badge.textContent = 'STAGE: ' + mode;
    try {
        const uid = window.currentUserId || 7;
        await fetch((window.API_BASE_URL || '') + `/api/engine/sports/shadow-income/config?user_id=${uid}&stage_mode=${mode}`, { method: 'POST' });
        if (typeof loadShadowIncomeData === 'function') await loadShadowIncomeData();
    } catch(e) { console.error('Failed to set shadow stage mode:', e); }
};

window.toggleShadowAutoLock = async function(checked) {
    try {
        const uid = window.currentUserId || 7;
        const val = checked ? 1 : 0;
        await fetch((window.API_BASE_URL || '') + `/api/engine/sports/shadow-income/config?user_id=${uid}&auto_lock_on_target=${val}`, { method: 'POST' });
        if (typeof loadShadowIncomeData === 'function') await loadShadowIncomeData();
    } catch(e) { console.error('Failed to toggle shadow auto-lock:', e); }
};

window.syncSportsDrawerState = async function() {
    try {
        if (typeof window.applySportsLadderTabVisibility === 'function') {
            window.applySportsLadderTabVisibility();
        }
        const uid = window.currentUserId || 7;
        // 1. Sync Shadow Income Settings
        const res = await fetch((window.API_BASE_URL || '') + `/api/engine/sports/shadow-income/daily?user_id=${uid}&t=` + Date.now());
        if (res.ok) {
            const data = await res.json();
            const tgt = Number(data.daily_target || 500);
            document.querySelectorAll('.shadow-target-btn').forEach(b => {
                if (b.textContent.includes('$' + tgt)) {
                    b.className = 'shadow-target-btn py-1.5 rounded-lg font-mono font-bold text-xs bg-amber-500/20 text-amber-300 border border-amber-500/40';
                } else {
                    b.className = 'shadow-target-btn py-1.5 rounded-lg font-mono font-bold text-xs bg-white/5 text-gray-400 border border-white/10 hover:text-white';
                }
            });
            const st = String(data.stage || 'AUTO').toUpperCase();
            document.querySelectorAll('.shadow-stage-btn').forEach(b => {
                if (b.textContent.trim() === st) {
                    b.className = 'shadow-stage-btn py-1.5 rounded-lg font-mono font-bold text-xs bg-amber-500/20 text-amber-300 border border-amber-500/40';
                } else {
                    b.className = 'shadow-stage-btn py-1.5 rounded-lg font-mono font-bold text-xs bg-white/5 text-gray-400 border border-white/10 hover:text-white';
                }
            });
            const badge = document.getElementById('shadow-drawer-stage-badge');
            if (badge) badge.textContent = 'STAGE: ' + st;
        }

        // 2. Sync Core Ladder (STANDARD) & 90% Rollover (COMPOUNDER_100) Settings
        const allRes = await fetch((window.API_BASE_URL || '') + `/api/engine/sports/ladder/all?user_id=${uid}&t=` + Date.now());
        if (allRes.ok) {
            const allData = await allRes.json();
            const ladders = allData.ladders || {};

            const stdChal = (ladders.STANDARD && ladders.STANDARD.challenge) || {};
            const stdStake = Number(stdChal.starting_stake || 10);
            window.__drawerLadderCfg.STANDARD.starting_stake = stdStake;
            window.__drawerLadderCfg.STANDARD.auto_rollover = stdChal.auto_rollover !== undefined ? Boolean(stdChal.auto_rollover) : true;
            window.__drawerLadderCfg.STANDARD.is_enabled = stdChal.is_enabled !== undefined ? Boolean(stdChal.is_enabled) : true;
            document.querySelectorAll('.ladder-stake-btn').forEach(b => {
                b.className = b.textContent.includes('$' + stdStake)
                    ? 'ladder-stake-btn py-1.5 rounded-lg font-mono font-bold text-xs bg-emerald-500/20 text-emerald-300 border border-emerald-500/40'
                    : 'ladder-stake-btn py-1.5 rounded-lg font-mono font-bold text-xs bg-white/5 text-gray-400 border border-white/10 hover:text-white';
            });
            const stdAuto = document.getElementById('sports-ladder-autorollover-toggle');
            if (stdAuto) stdAuto.checked = window.__drawerLadderCfg.STANDARD.auto_rollover;
            const stdEn = document.getElementById('sports-core-enabled-toggle');
            if (stdEn) stdEn.checked = window.__drawerLadderCfg.STANDARD.is_enabled;

            try {
                const srvStd = (ladders.STANDARD && ladders.STANDARD.custom_config) || {};
                const savedCore = JSON.parse(localStorage.getItem('core_ladder_custom_config') || '{}');
                const cLegs = Number(srvStd.legs_per_step || savedCore.legs_per_step || 2);
                const cOddsCents = Math.round((Number(srvStd.target_odds || savedCore.target_odds || 0.54)) * 100);
                window.__drawerLadderCfg.STANDARD.legs_per_step = cLegs;
                window.__drawerLadderCfg.STANDARD.target_odds = cOddsCents / 100.0;
                window.__drawerLadderCfg.STANDARD.active_leagues = Array.isArray(srvStd.active_leagues) && srvStd.active_leagues.length
                    ? srvStd.active_leagues
                    : (Array.isArray(savedCore.active_leagues) && savedCore.active_leagues.length ? savedCore.active_leagues : ['NBA', 'NHL', 'NCAAF', 'NFL']);
                window.__drawerLadderCfg.STANDARD.market_types = Array.isArray(srvStd.market_types) && srvStd.market_types.length
                    ? srvStd.market_types
                    : (Array.isArray(savedCore.market_types) && savedCore.market_types.length ? savedCore.market_types : ['MONEYLINE', 'SPREAD', 'TOTAL', 'PLAYER_PROP']);
                document.querySelectorAll('.core-legs-btn').forEach(b => {
                    b.className = Number(b.dataset.coreLegs) === cLegs
                        ? 'core-legs-btn py-1.5 rounded-lg font-mono font-bold text-xs bg-cyan-500/20 text-cyan-300 border border-cyan-500/40'
                        : 'core-legs-btn py-1.5 rounded-lg font-mono font-bold text-xs bg-white/5 text-gray-400 border border-white/10 hover:text-white';
                });
                const cLegsBadge = document.getElementById('drawer-core-legs-badge');
                if (cLegsBadge) cLegsBadge.textContent = `${cLegs} Leg${cLegs > 1 ? 's' : ''}`;
                const cSlider = document.getElementById('drawer-core-odds-slider');
                if (cSlider) cSlider.value = cOddsCents;
                const cOddsBadge = document.getElementById('drawer-core-odds-badge');
                if (cOddsBadge) cOddsBadge.textContent = `${cOddsCents}¢`;
            } catch(_) {}

            const r90Chal = (ladders.COMPOUNDER_100 && ladders.COMPOUNDER_100.challenge) || {};
            const r90Stake = Number(r90Chal.starting_stake || 10);
            window.__drawerLadderCfg.COMPOUNDER_100.starting_stake = r90Stake;
            window.__drawerLadderCfg.COMPOUNDER_100.auto_rollover = r90Chal.auto_rollover !== undefined ? Boolean(r90Chal.auto_rollover) : true;
            window.__drawerLadderCfg.COMPOUNDER_100.is_enabled = r90Chal.is_enabled !== undefined ? Boolean(r90Chal.is_enabled) : true;
            document.querySelectorAll('.r90-stake-btn').forEach(b => {
                b.className = Number(b.dataset.r90Stake) === r90Stake
                    ? 'r90-stake-btn py-1.5 rounded-lg font-mono font-bold text-xs bg-emerald-500/20 text-emerald-300 border border-emerald-500/40'
                    : 'r90-stake-btn py-1.5 rounded-lg font-mono font-bold text-xs bg-white/5 text-gray-400 border border-white/10 hover:text-white';
            });
            const r90Auto = document.getElementById('sports-r90-autorollover-toggle');
            if (r90Auto) r90Auto.checked = window.__drawerLadderCfg.COMPOUNDER_100.auto_rollover;
            const r90En = document.getElementById('sports-r90-enabled-toggle');
            if (r90En) r90En.checked = window.__drawerLadderCfg.COMPOUNDER_100.is_enabled;

            try {
                const srvR90 = (ladders.COMPOUNDER_100 && ladders.COMPOUNDER_100.custom_config) || {};
                const savedR90 = JSON.parse(localStorage.getItem('rollover_90_custom_config') || '{}');
                const rLegs = Number(srvR90.legs_per_step || savedR90.r90_legs_per_step || srvR90.r90_legs_per_step || 5);
                const rFloor = Number(srvR90.min_leg_floor || savedR90.r90_min_leg_floor || srvR90.r90_min_leg_floor || 0.88);
                const rSteps = Number(srvR90.target_steps || savedR90.r90_target_steps || srvR90.r90_target_steps || 15);
                const rGuards = Array.isArray(srvR90.guards) ? srvR90.guards : (Array.isArray(savedR90.r90_guards) ? savedR90.r90_guards : window.__drawerLadderCfg.COMPOUNDER_100.guards);
                window.__drawerLadderCfg.COMPOUNDER_100.legs_per_step = rLegs;
                window.__drawerLadderCfg.COMPOUNDER_100.min_leg_floor = rFloor;
                window.__drawerLadderCfg.COMPOUNDER_100.target_steps = rSteps;
                window.__drawerLadderCfg.COMPOUNDER_100.guards = rGuards;
                document.querySelectorAll('.r90-legs-btn').forEach(b => {
                    b.className = Number(b.dataset.r90Legs) === rLegs
                        ? 'r90-legs-btn py-1.5 rounded-lg font-mono font-bold text-xs bg-emerald-500/20 text-emerald-300 border border-emerald-500/40'
                        : 'r90-legs-btn py-1.5 rounded-lg font-mono font-bold text-xs bg-white/5 text-gray-400 border border-white/10 hover:text-white';
                });
                const rLegsBadge = document.getElementById('drawer-r90-legs-badge');
                if (rLegsBadge) rLegsBadge.textContent = `${rLegs} Legs`;
                document.querySelectorAll('.r90-floor-btn').forEach(b => {
                    b.className = Math.abs(Number(b.dataset.r90Floor) - rFloor) < 0.005
                        ? 'r90-floor-btn py-1.5 rounded-lg font-mono font-bold text-[10px] bg-emerald-500/20 text-emerald-300 border border-emerald-500/40'
                        : 'r90-floor-btn py-1.5 rounded-lg font-mono font-bold text-[10px] bg-white/5 text-gray-400 border border-white/10 hover:text-white';
                });
                document.querySelectorAll('.r90-steps-btn').forEach(b => {
                    b.className = Number(b.dataset.r90Steps) === rSteps
                        ? 'r90-steps-btn py-1.5 rounded-lg font-mono font-bold text-[10px] bg-emerald-500/20 text-emerald-300 border border-emerald-500/40'
                        : 'r90-steps-btn py-1.5 rounded-lg font-mono font-bold text-[10px] bg-white/5 text-gray-400 border border-white/10 hover:text-white';
                });
                const rStepsBadge = document.getElementById('drawer-r90-steps-badge');
                if (rStepsBadge) rStepsBadge.textContent = `${rSteps}-STEP`;
                document.querySelectorAll('.r90-guard-btn').forEach(b => {
                    const active = rGuards.includes(b.dataset.guard);
                    b.className = active
                        ? 'r90-guard-btn px-2 py-1 rounded-lg text-[10px] font-bold bg-emerald-500/20 text-emerald-300 border border-emerald-500/40'
                        : 'r90-guard-btn px-2 py-1 rounded-lg text-[10px] font-bold bg-white/5 text-gray-400 border border-white/10 hover:text-white';
                });
            } catch(_) {}
        }
    } catch(e) { console.error('Failed to sync sports drawer state:', e); }
};
