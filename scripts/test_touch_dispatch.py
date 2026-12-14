import sys
import os

APP_DIR = r"C:\Users\Vill3\Desktop\kalshi-ai-trader"
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)
os.chdir(APP_DIR)

import asyncio
from playwright.async_api import async_playwright
from backend.auth.security import create_jwt_token

async def test_touch_dispatch():
    token = create_jwt_token(7, "Vill3.G")
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()

        await page.goto("http://127.0.0.1:8058/login.html")
        await page.evaluate(f"""() => {{
            localStorage.setItem('saas_token', '{token}');
            localStorage.setItem('saas_username', 'Vill3.G');
            localStorage.setItem('app_api_token', '{token}');
            localStorage.setItem('is_admin_session', 'false');
            document.cookie = 'saas_token={token}; path=/; max-age=86400';
            document.cookie = 'access_token={token}; path=/; max-age=86400';
        }}""")

        await page.evaluate("() => window.location.replace('./saas_dashboard.html')")
        await page.wait_for_url("**/saas_dashboard.html")
        await asyncio.sleep(4)

        u = await page.evaluate("() => window.currentUniverse")
        a = await page.evaluate("() => window.currentAsset")
        print(f"Initial Universe: {u}, Initial Asset: {a}")

        # Check swipe handler initialization
        is_init = await page.evaluate("() => Boolean(document.getElementById('gemini-live-dossier-card') && document.getElementById('gemini-live-dossier-card')._swipeInitialized)")
        print(f"Card swipe initialized: {is_init}")

        # Test touch swipe simulation by dispatching sequence: touchstart -> touchmove -> touchend
        print("Simulating full touch sequence swipe left...")
        await page.evaluate("""() => {
            const card = document.getElementById('gemini-live-dossier-card');
            const tStart = new Touch({ identifier: 10, target: card, clientX: 300, clientY: 450 });
            card.dispatchEvent(new TouchEvent('touchstart', { touches: [tStart], changedTouches: [tStart], bubbles: true }));

            const tMove = new Touch({ identifier: 10, target: card, clientX: 200, clientY: 450 });
            card.dispatchEvent(new TouchEvent('touchmove', { touches: [tMove], changedTouches: [tMove], bubbles: true }));

            const tEnd = new Touch({ identifier: 10, target: card, clientX: 100, clientY: 450 });
            card.dispatchEvent(new TouchEvent('touchend', { touches: [], changedTouches: [tEnd], bubbles: true }));
        }""")

        await asyncio.sleep(2.5)
        a_swipe = await page.evaluate("() => window.currentAsset")
        print(f"Active Asset after touch swipe left: {a_swipe}")

        watermark_sym = await page.query_selector("#dossier-watermark-symbol")
        text = await watermark_sym.text_content() if watermark_sym else ""
        is_eth = ("\u039e" in text) or ("ETH" in text)
        print(f"Watermark contains ETH symbol: {is_eth}")

        await browser.close()

if __name__ == "__main__":
    asyncio.run(test_touch_dispatch())
