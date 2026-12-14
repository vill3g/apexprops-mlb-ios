
        (function() {
            function initSplash() {
                const splash = document.getElementById("splash-screen");
                const bar = document.getElementById("splash-bar");
                const statusLabel = splash ? splash.querySelector("div[style*='font-size:11px']") : null;

                if (bar) {
                    bar.style.transition = "width 2.2s cubic-bezier(0.2, 0.8, 0.2, 1)";
                    requestAnimationFrame(() => { 
                        bar.style.width = "100%"; 
                    });
                }

                if (statusLabel) {
                    setTimeout(() => { if (splash && !splash._dismissed) statusLabel.textContent = "Connecting to Engine..."; }, 300);
                    setTimeout(() => { if (splash && !splash._dismissed) statusLabel.textContent = "Syncing Live Markets..."; }, 1100);
                    setTimeout(() => { if (splash && !splash._dismissed) statusLabel.textContent = "Calibrating AI Models..."; }, 1800);
                }

                const forceDismiss = () => {
                    const s = document.getElementById("splash-screen");
                    if (!s || s._dismissed) return;
                    s._dismissed = true;
                    if (statusLabel) statusLabel.textContent = "Ready";
                    s.style.opacity = "0";
                    s.style.transform = "scale(1.03)";
                    setTimeout(() => { try { s.remove(); } catch(e){} }, 700);
                };

                window.dismissSplash = forceDismiss;

                // Guaranteed smooth dismissal at 2.4 seconds (after bar fills)
                setTimeout(forceDismiss, 2400);

                // Ultimate fallback timer
                setTimeout(forceDismiss, 3200);
            }

            if (document.readyState === "loading") {
                document.addEventListener("DOMContentLoaded", initSplash);
            } else {
                initSplash();
            }
            window.addEventListener("load", () => {
                setTimeout(() => {
                    const s = document.getElementById("splash-screen");
                    if (s) {
                        s.style.opacity = "0";
                        setTimeout(() => { try { s.remove(); } catch(e){} }, 700);
                    }
                }, 2400);
            });
        })();
    