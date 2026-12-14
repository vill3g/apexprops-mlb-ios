

      (function () {

        function syncHeaderLayout() {

          var hdr = document.getElementById('main-header');

          if (!hdr) return;

          var h = hdr.getBoundingClientRect().height;

          if (!(h > 0)) return;

          var px = (Math.round(h * 100) / 100) + 'px';

          document.documentElement.style.setProperty('--actual-header-h', px);

          var m = document.querySelector('main');

          if (m) m.style.paddingTop = px;

          var bar = document.getElementById('assetSelectorBar');

          if (bar) bar.style.top = px;

          var dd = document.getElementById('profileDropdown');

          if (dd) dd.style.top = (Math.round(h * 100) / 100 + 4) + 'px';

        }

        if (document.readyState === 'loading') {

          document.addEventListener('DOMContentLoaded', syncHeaderLayout);

        } else {

          syncHeaderLayout();

        }

        window.addEventListener('load', syncHeaderLayout);

        window.addEventListener('resize', syncHeaderLayout, { passive: true });

        window.addEventListener('orientationchange', function () { setTimeout(syncHeaderLayout, 80); }, { passive: true });

        window.addEventListener('pageshow', syncHeaderLayout, { passive: true });

        requestAnimationFrame(syncHeaderLayout);

        if (typeof ResizeObserver !== 'undefined') {

          var hdrEl = document.getElementById('main-header');

          if (hdrEl) new ResizeObserver(syncHeaderLayout).observe(hdrEl);

        }

      })();

    