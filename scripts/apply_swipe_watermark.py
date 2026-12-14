import os

os.chdir(r"C:\Users\Vill3\Desktop\kalshi-ai-trader")

with open("static/saas_dashboard.html", "r", encoding="utf-8") as f:
    text = f.read()

# 1. Add center background watermark inside #gemini-live-dossier-card
# Old:
# <div id="gemini-live-dossier-card" class="w-full">
# New:
# <div id="gemini-live-dossier-card" class="w-full relative overflow-hidden" style="touch-action: pan-y;">
#     <!-- Center Background Asset Watermark -->
#     <div id="dossier-bg-watermark" class="pointer-events-none absolute inset-0 flex items-center justify-center overflow-hidden z-0 select-none transition-all duration-300">
#         <span id="dossier-watermark-symbol" class="text-7xl sm:text-8xl font-black font-mono opacity-[0.07] text-amber-400 transform transition-transform duration-300">₿</span>
#     </div>

old_card_tag = '<div id="gemini-live-dossier-card" class="w-full">'
new_card_markup = """<div id="gemini-live-dossier-card" class="w-full relative overflow-hidden" style="touch-action: pan-y;">
                    <!-- Center Background Asset Watermark -->
                    <div id="dossier-bg-watermark" class="pointer-events-none absolute inset-0 flex items-center justify-center overflow-hidden z-0 select-none transition-all duration-300">
                        <span id="dossier-watermark-symbol" class="text-7xl sm:text-8xl font-black font-mono opacity-[0.08] text-amber-400 transform transition-transform duration-300">₿</span>
                    </div>"""

if old_card_tag in text:
    text = text.replace(old_card_tag, new_card_markup, 1)
    print("1. Added center watermark markup inside #gemini-live-dossier-card.")
else:
    print("WARNING: old_card_tag not found directly.")

# 2. Add updateDossierWatermark function and call it in selectDashboardAsset
# Also trigger immediate updateGeminiLiveDossier() inside selectDashboardAsset
watermark_js = """
        // ── Head Trader Center Watermark & Asset Sync ──
        window.updateDossierWatermark = function(asset) {
            const symEl = document.getElementById('dossier-watermark-symbol');
            if (!symEl) return;
            const a = (asset || window.currentAsset || 'BTC').toUpperCase();
            if (a === 'ETH') {
                symEl.textContent = 'Ξ';
                symEl.className = 'text-7xl sm:text-8xl font-black font-mono opacity-[0.09] text-indigo-400 transform transition-transform duration-300 scale-105';
            } else {
                symEl.textContent = '₿';
                symEl.className = 'text-7xl sm:text-8xl font-black font-mono opacity-[0.08] text-amber-400 transform transition-transform duration-300 scale-100';
            }
        };

        // ── Head Trader Touch-Swipeable Carousel Controller ──
        window.initDossierSwipeController = function() {
            const card = document.getElementById('gemini-live-dossier-card');
            if (!card || card._swipeInitialized) return;
            card._swipeInitialized = true;

            let startX = 0;
            let startY = 0;
            let isTracking = false;
            let isHorizontalSwipe = false;

            card.addEventListener('touchstart', (e) => {
                if (window.currentUniverse !== 'CRYPTO') return;
                if (!e.touches || e.touches.length !== 1) return;
                startX = e.touches[0].clientX;
                startY = e.touches[0].clientY;
                isTracking = true;
                isHorizontalSwipe = false;
            }, { passive: true });

            card.addEventListener('touchmove', (e) => {
                if (!isTracking || !e.touches || e.touches.length !== 1) return;
                const curX = e.touches[0].clientX;
                const curY = e.touches[0].clientY;
                const dx = curX - startX;
                const dy = curY - startY;

                // Determine if gesture is predominantly horizontal
                if (!isHorizontalSwipe && Math.abs(dx) > 12) {
                    if (Math.abs(dx) > Math.abs(dy) * 1.3) {
                        isHorizontalSwipe = true;
                    } else {
                        // User is scrolling vertically, cancel horizontal tracking
                        isTracking = false;
                        return;
                    }
                }

                // If confirmed horizontal swipe, give subtle visual feedback
                if (isHorizontalSwipe) {
                    const dragOffset = Math.max(-30, Math.min(30, dx * 0.3));
                    card.style.transform = `translateX(${dragOffset}px)`;
                    card.style.transition = 'none';
                }
            }, { passive: true });

            const finishSwipe = (endX, endY) => {
                if (!isTracking) return;
                isTracking = false;
                card.style.transform = 'translateX(0px)';
                card.style.transition = 'transform 0.25s cubic-bezier(0.16, 1, 0.3, 1)';

                if (!isHorizontalSwipe) return;
                const dx = endX - startX;
                const dy = endY - startY;

                // Threshold: 40px horizontal distance
                if (Math.abs(dx) >= 40 && Math.abs(dx) > Math.abs(dy) * 1.3) {
                    const curA = (window.currentAsset || 'BTC').toUpperCase();
                    if (dx < 0 && curA === 'BTC') {
                        // Swiped Left on BTC -> Switch to ETH
                        if (typeof navigator.vibrate === 'function') {
                            try { navigator.vibrate(15); } catch(_) {}
                        }
                        if (typeof selectDashboardAsset === 'function') {
                            selectDashboardAsset('ETH');
                        }
                    } else if (dx > 0 && curA === 'ETH') {
                        // Swiped Right on ETH -> Switch to BTC
                        if (typeof navigator.vibrate === 'function') {
                            try { navigator.vibrate(15); } catch(_) {}
                        }
                        if (typeof selectDashboardAsset === 'function') {
                            selectDashboardAsset('BTC');
                        }
                    }
                }
            };

            card.addEventListener('touchend', (e) => {
                if (!e.changedTouches || e.changedTouches.length === 0) {
                    finishSwipe(startX, startY);
                    return;
                }
                finishSwipe(e.changedTouches[0].clientX, e.changedTouches[0].clientY);
            }, { passive: true });

            card.addEventListener('touchcancel', () => {
                isTracking = false;
                card.style.transform = 'translateX(0px)';
                card.style.transition = 'transform 0.25s cubic-bezier(0.16, 1, 0.3, 1)';
            }, { passive: true });
        };
"""

# Insert watermark_js right before window.updateChartStrikeLine = function
target_pos = text.find('window.updateChartStrikeLine = function')
if target_pos != -1:
    text = text[:target_pos] + watermark_js + '\n        ' + text[target_pos:]
    print("2. Inserted updateDossierWatermark & initDossierSwipeController functions.")
else:
    print("WARNING: window.updateChartStrikeLine not found.")

# 3. Inside selectDashboardAsset:
# Call window.updateDossierWatermark(asset); and updateGeminiLiveDossier();
old_select_hook = "window.currentAsset = asset;"
new_select_hook = """window.currentAsset = asset;
            if (typeof window.updateDossierWatermark === 'function') {
                window.updateDossierWatermark(asset);
            }
            if (typeof updateGeminiLiveDossier === 'function') {
                updateGeminiLiveDossier();
            }"""

if old_select_hook in text:
    text = text.replace(old_select_hook, new_select_hook, 1)
    print("3. Hooked updateDossierWatermark and immediate updateGeminiLiveDossier into selectDashboardAsset.")
else:
    print("WARNING: old_select_hook not found.")

# 4. Initialize the swipe controller on page load / DOMContentLoaded
old_init_call = "initChart().then(() => {"
new_init_call = """if (typeof window.initDossierSwipeController === 'function') {
            window.initDossierSwipeController();
        }
        initChart().then(() => {"""

if old_init_call in text:
    text = text.replace(old_init_call, new_init_call, 1)
    print("4. Hooked initDossierSwipeController into page initialization.")
else:
    print("WARNING: old_init_call not found.")

with open("static/saas_dashboard.html", "w", encoding="utf-8") as f:
    f.write(text)

print("All modifications written to static/saas_dashboard.html successfully!")
