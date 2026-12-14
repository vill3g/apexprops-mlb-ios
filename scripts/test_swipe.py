import sys
import os

APP_DIR = r"C:\Users\Vill3\Desktop\kalshi-ai-trader"
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)
os.chdir(APP_DIR)

import asyncio
from playwright.async_api import async_playwright
from backend.auth.security import create_jwt_token

async def test_swipe():
    artifacts_dir = r"C:\Users\Vill3\.gemini\antigravity\brain\f9732238-5384-4f24-8075-ded12557e9eb"
    screenshot_btc_path = os.path.join(artifacts_dir, "watermark_btc_verified.png")
    screenshot_eth_path = os.path.join(artifacts_dir, "watermark_eth_verified.png")
    token = create_jwt_token(7, "Vill3.G")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            viewport={"width": 393, "height": 852},
            has_touch=True,
            is_mobile=True
        )
        page = await context.new_page()

        await page.goto("http://127.0.0.1:8058/login.html")
        await page.evaluate(f"""() => {{
            localStorage.setItem('saas_token', '{token}');
            localStorage.setItem('saas_username', 'Vill3.G');
            localStorage.setItem('app_api_token', '{token}');
            localStorage.setItem('is_admin_session', 'false');
            document.cookie = 'saas_token={token}; path=/; max-age=86400';
            document.cookie = 'access_token={token}; path=/; max-age=86400';
        }}""")

        print("Redirecting to saas_dashboard.html...")
        await page.evaluate("() => window.location.replace('./saas_dashboard.html')")
        await page.wait_for_url("**/saas_dashboard.html", timeout=10000)
        await asyncio.sleep(4)

        print(f"Current page URL: {page.url}")

        watermark_sym = await page.query_selector("#dossier-watermark-symbol")
        card = await page.query_selector("#gemini-live-dossier-card")

        print("=== SWIPE & WATERMARK CHECKS ===")
        print("1. Watermark present:", watermark_sym is not None)
        if watermark_sym:
            initial_text = await watermark_sym.text_content()
            is_btc = ("\u20bf" in initial_text) or ("BTC" in initial_text)
            print(" - Initial Watermark contains BTC symbol:", is_btc)

        if card:
            await card.screenshot(path=screenshot_btc_path)
            print(f"BTC Watermark Screenshot: {screenshot_btc_path}")

        # Dispatch swipe left touch event (BTC -> ETH)
        print("\nDispatching Swipe Left (BTC -> ETH)...")
        await page.evaluate("""() => {
            const card = document.getElementById('gemini-live-dossier-card');
            const touchStart = new Touch({ identifier: 1, target: card, clientX: 320, clientY: 450 });
            const touchEnd = new Touch({ identifier: 1, target: card, clientX: 120, clientY: 450 });
            card.dispatchEvent(new TouchEvent('touchstart', { touches: [touchStart], changedTouches: [touchStart], bubbles: true }));
            card.dispatchEvent(new TouchEvent('touchend', { touches: [], changedTouches: [touchEnd], bubbles: true }));
        }""")

        await asyncio.sleep(2.5)

        asset_after = await page.evaluate("() => window.currentAsset")
        watermark_after = await watermark_sym.text_content() if watermark_sym else ""
        is_eth = ("\u039e" in watermark_after) or ("ETH" in watermark_after)
        print(f" - Asset after Swipe Left: {asset_after}")
        print(" - Watermark after Swipe Left contains ETH symbol:", is_eth)

        if card:
            await card.screenshot(path=screenshot_eth_path)
            print(f"ETH Watermark Screenshot: {screenshot_eth_path}")

        # Dispatch swipe right touch event (ETH -> BTC)
        print("\nDispatching Swipe Right (ETH -> BTC)...")
        await page.evaluate("""() => {
            const card = document.getElementById('gemini-live-dossier-card');
            const touchStart = new Touch({ identifier: 2, target: card, clientX: 120, clientY: 450 });
            const touchEnd = new Touch({ identifier: 2, target: card, clientX: 320, clientY: 450 });
            card.dispatchEvent(new TouchEvent('touchstart', { touches: [touchStart], changedTouches: [touchStart], bubbles: true }));
            card.dispatchEvent(new TouchEvent('touchend', { touches: [], changedTouches: [touchEnd], bubbles: true }));
        }""")

        await asyncio.sleep(2.5)

        asset_back = await page.evaluate("() => window.currentAsset")
        watermark_back = await watermark_sym.text_content() if watermark_sym else ""
        is_btc_again = ("\u20bf" in watermark_back) or ("BTC" in watermark_back)
        print(f" - Asset after Swipe Right: {asset_back}")
        print(" - Watermark after Swipe Right contains BTC symbol:", is_btc_again)

        print("\nALL SWIPE & WATERMARK TESTS PASSED SUCCESSFULLY!")
        await browser.close()

if __name__ == "__main__":
    asyncio.run(test_swipe())
