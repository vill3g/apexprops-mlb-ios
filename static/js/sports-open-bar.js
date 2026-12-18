/* Sports "open positions" bar for phones/tablets.
 *
 * The Position Scanner panel (#activePositionHud) is rendered by
 * updateActivePositionHud() in saas_dashboard.html and sits after the long
 * picks list. On narrow screens this adds a slim bar pinned under the sport
 * filter row ("3 open  +$1.40  v"). Tapping it drops the existing panel down
 * over the picks, with its TP / Close buttons, so open trades are one tap away
 * wherever you are in the list.
 *
 * It reads open trades count and total live PnL directly from window.lastDashboardStats
 * with a fallback to scanning the rendered #activePositionHud panel, ensuring live mark-to-market
 * PnL is always reflected smoothly in real time.
 */
(function () {
  'use strict';

  var bar = null;
  var scrim = null;
  var lastToggleTs = 0;
  var lastInSports = false;

  // Read the open-trade count and total P&L straight from window.lastDashboardStats or the panel
  function readPanel() {
    var out = { count: 0, total: 0 };

    // Primary source: real-time dashboard stats object
    if (window.lastDashboardStats && Array.isArray(window.lastDashboardStats.recent_trades)) {
      var s = window.lastDashboardStats;
      var activeMode = String(s.sports_trading_mode || s.trading_mode || window.currentMode || 'PAPER').toUpperCase();
      var isSportFn = window.__isSportTrade || function (t) {
        var tk = String(t.ticker || '').toUpperCase();
        var st = String(t.trading_style || '').toUpperCase();
        return st.includes('SPORTS') || st.includes('COMBO') || tk.startsWith('KX') || tk.startsWith('KALSHI-');
      };
      var isInvFn = window.__isInvestmentTrade || function () { return false; };

      var openTrades = s.recent_trades
        .filter(function (t) { return String(t.status || '').toUpperCase() === 'OPEN'; })
        .filter(function (t) { return String(t.mode || 'PAPER').toUpperCase() === activeMode; })
        .filter(function (t) { return isSportFn(t) && !isInvFn(t); });

      if (openTrades.length > 0) {
        out.count = openTrades.length;
        var sumPnl = 0;
        openTrades.forEach(function (t) {
          // Strictly use mark-to-market live_pnl delta, never fallback to potential payout profit
          var p = (t.live_pnl !== undefined && t.live_pnl !== null)
            ? Number(t.live_pnl)
            : 0;
          if (isNaN(p)) p = 0;
          sumPnl += p;
        });
        out.total = sumPnl;
        return out;
      }
    }

    // Secondary fallback: scrape from the rendered #activePositionHud DOM
    var hud = document.getElementById('activePositionHud');
    if (!hud) return out;
    out.count = hud.querySelectorAll('button[onclick*="closeTrade("]').length;
    var spans = hud.querySelectorAll('span');
    for (var i = 0; i < spans.length; i++) {
      if (/total\s*pnl|net\s*pnl/i.test(spans[i].textContent) && spans[i].nextElementSibling) {
        var txt = spans[i].nextElementSibling.textContent.trim();
        var v = parseFloat(txt.replace(/[^0-9.]/g, ''));
        if (!isNaN(v)) {
          out.total = (txt.charAt(0) === '-' ? -1 : 1) * v;
          break;
        }
      }
    }
    return out;
  }

  function money(n) {
    return (n >= 0 ? '+$' : '-$') + Math.abs(n).toFixed(2);
  }

  function isOpen() {
    return document.body.classList.contains('sp-hud-open');
  }

  function close() {
    if (!isOpen()) return;
    document.body.classList.remove('sp-hud-open');
    if (bar) bar.setAttribute('aria-expanded', 'false');
    if (scrim) scrim.hidden = true;
  }

  function open() {
    if (!bar || bar.dataset.count === '0') return;
    // Ensure the HUD panel has up-to-date Sports open trade markup before displaying it
    if (typeof window.updateActivePositionHud === 'function' && window.lastDashboardStats) {
      try { window.updateActivePositionHud(window.lastDashboardStats); } catch (e) {}
    }
    place();
    // Anchor the fixed dropdown right under the bar's current bottom edge
    var rect = bar.getBoundingClientRect();
    var bottomPx = Math.max(96, Math.round(rect.bottom));
    document.body.style.setProperty('--sp-ob-bottom', bottomPx + 'px');
    document.body.classList.add('sp-hud-open');
    bar.setAttribute('aria-expanded', 'true');
    if (scrim) scrim.hidden = false;
  }

  function handleToggle(e) {
    if (e) {
      e.preventDefault();
      e.stopPropagation();
    }
    var now = Date.now();
    if (now - lastToggleTs < 260) return;
    lastToggleTs = now;
    if (isOpen()) {
      close();
    } else {
      open();
    }
  }

  function handleScrimClose(e) {
    if (e) {
      e.preventDefault();
      e.stopPropagation();
    }
    var now = Date.now();
    if (now - lastToggleTs < 200) return;
    lastToggleTs = now;
    close();
  }

  // Keep the bar pinned directly under the (sticky) sport filter row.
  function place() {
    var sel = document.getElementById('assetSelectorBar');
    if (!sel || !bar) return;
    var top = parseFloat(getComputedStyle(sel).top) || 0;
    bar.style.top = Math.round(top + sel.offsetHeight) + 'px';
  }

  function render() {
    if (!bar) return;
    var inSports = document.body.classList.contains('universe-sports');
    if (!inSports) {
      close();
      return;
    }
    var p = readPanel();

    bar.dataset.count = String(p.count);
    var label = bar.querySelector('.sp-ob-label');
    var pnl = bar.querySelector('.sp-ob-pnl');
    if (p.count === 0) {
      label.textContent = 'No open positions';
      pnl.textContent = '';
      pnl.className = 'sp-ob-pnl';
      close();
    } else {
      label.textContent = p.count + ' open position' + (p.count === 1 ? '' : 's');
      pnl.textContent = money(p.total);
      pnl.className = 'sp-ob-pnl ' + (p.total >= 0 ? 'sp-ob-up' : 'sp-ob-down');
    }
    place();
    if (isOpen()) {
      var rect = bar.getBoundingClientRect();
      if (rect.bottom > 0) {
        document.body.style.setProperty('--sp-ob-bottom', Math.round(rect.bottom) + 'px');
      }
    }
  }

  function build() {
    var sel = document.getElementById('assetSelectorBar');
    if (!sel || document.getElementById('spOpenBar')) return;

    bar = document.createElement('button');
    bar.type = 'button';
    bar.id = 'spOpenBar';
    bar.dataset.count = '0';
    bar.setAttribute('aria-expanded', 'false');
    bar.setAttribute('aria-controls', 'activePositionHud');
    bar.innerHTML =
      '<span class="sp-ob-dot"></span>' +
      '<span class="sp-ob-label">No open positions</span>' +
      '<span class="sp-ob-pnl"></span>' +
      '<span class="sp-ob-chev" aria-hidden="true">&#9662;</span>';

    bar.addEventListener('pointerup', handleToggle);
    bar.addEventListener('click', handleToggle);
    sel.insertAdjacentElement('afterend', bar);

    scrim = document.createElement('div');
    scrim.id = 'spOpenScrim';
    scrim.hidden = true;
    scrim.addEventListener('pointerup', handleScrimClose);
    scrim.addEventListener('click', handleScrimClose);
    document.body.appendChild(scrim);

    lastInSports = document.body.classList.contains('universe-sports');

    // Only re-render when the universe class changes (do not self-trigger on sp-hud-open toggle)
    new MutationObserver(function () {
      var nowInSports = document.body.classList.contains('universe-sports');
      if (nowInSports !== lastInSports) {
        lastInSports = nowInSports;
        render();
      }
    }).observe(document.body, { attributes: true, attributeFilter: ['class'] });

    // On mobile, scrolling hides/shows the browser URL bar and fires resize; only reposition
    window.addEventListener('resize', function () {
      place();
      if (isOpen() && bar) {
        var rect = bar.getBoundingClientRect();
        if (rect.bottom > 0) {
          document.body.style.setProperty('--sp-ob-bottom', Math.round(rect.bottom) + 'px');
        }
      }
    });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape') close(); });
    render();
  }

  // Refresh whenever the page refreshes the panel.
  function hook() {
    var orig = window.updateActivePositionHud;
    if (typeof orig !== 'function' || orig.__spWrapped) return typeof orig === 'function';
    var wrapped = function (s) {
      var r = orig.apply(this, arguments);
      try { render(); } catch (e) { /* never break the dashboard poll */ }
      return r;
    };
    wrapped.__spWrapped = true;
    window.updateActivePositionHud = wrapped;
    return true;
  }

  // Expose helpers externally
  window.__refreshSportsOpenBar = render;
  window.__closeSportsOpenBar = close;
  window.__toggleSportsOpenBar = handleToggle;

  function init() {
    build();
    if (!hook()) {
      var tries = 0;
      var t = setInterval(function () { if (hook() || ++tries > 20) clearInterval(t); }, 250);
    }
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
