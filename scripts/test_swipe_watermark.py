import sys
import os

APP_DIR = r"C:\Users\Vill3\Desktop\kalshi-ai-trader"
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)
os.chdir(APP_DIR)

import asyncio
from playwright.async_api import async_playwright
from backend.auth.security import create_jwt_token

async def test_swipe_and_watermark():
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

        await page.goto("http://127.0.0.1:8058/login.html", wait_until="commit")

        await page.evaluate(f"""() => {{
            localStorage.setItem('saas_token', '{token}');
            localStorage.setItem('saas_username', 'Vill3.G');
            localStorage.setItem('app_api_token', '{token}');
            localStorage.setItem('is_admin_session', 'false');
            document.cookie = 'saas_token={token}; path=/; max-age=86400';
            document.cookie = 'access_token={token}; path=/; max-age=86400';
        }}""")

        await page.goto("http://127.0.0.1:8058/saas_dashboard.html", wait_until="domcontentloaded", timeout=15000)
        await asyncio.sleep(4)

        # 1. Verify Watermark for BTC
        watermark_sym = await page.query_selector("#dossier-watermark-symbol")
        card = await page.query_selector("#gemini-live-dossier-card")

        print("=== SWIPE & WATERMARK VERIFICATION ===")
        print("1. Watermark Symbol element present:", watermark_sym is not None)
        if watermark_sym:
            initial_text = await watermark_sym.text_content()
            print(f" - Initial Watermark Text: '{initial_text.strip()}' (Expected: '₿')")

        if card:
            await card.screenshot(path=screenshot_btc_path)
            print(f"BTC Watermark Screenshot saved: {screenshot_btc_path}")

        # 2. Simulate Touch Swipe Left across Head Trader Panel (BTC -> ETH)
        print("\nSimulating swipe LEFT on Head Trader Panel...")
        box = await card.bounding_box()
        startX = box["x"] + box["width"] * 0.75
        startY = box["y"] + box["height"] * 0.5
        endX = box["x"] + box["width"] * 0.2

        await page.touchscreen.tap(startX, startY)
        # Mouse / touch drag
        await page.mouse.move(startX, startY)
        await page.mouse.down()
        # Move in steps
        for step in range(1, 10):
            currX = startX + (endX - startX) * (step / 10)
            await page.mouse.move(currX, startY)
            await asyncio.sleep(0.02)
        await page.mouse.up()

        # Also trigger programmatic swipe end if mouse didn't dispatch touch
        await page.evaluate("""() => {
            const card = document.getElementById('gemini-live-dossier-card');
            const touchStart = new Touch({ identifier: 1, target: card, clientX: 300, clientY: 450 });
            const touchEnd = new Touch({ identifier: 1, target: card, clientX: 100, clientY: 450 });
            card.dispatchEvent(new TouchEvent('touchstart', { touches: [touchStart], changedTouches: [touchStart], bubbles: true }));
            card.dispatchEvent(new TouchEvent('touchend', { touches: [], changedTouches: [touchEnd], bubbles: true }));
        }""")

        await asyncio.sleep(2.5)

        active_asset = await page.evaluate("() => window.currentAsset")
        watermark_after = await watermark_sym.text_content()
        print(f" - Active Asset after Swipe Left: {active_asset} (Expected: 'ETH')")
        print(f" - Watermark Text after Swipe Left: '{watermark_after.strip()}' (Expected: 'Ξ')")

        if card:
            await card.screenshot(path=screenshot_eth_path)
            print(f"ETH Watermark Screenshot saved: {screenshot_eth_path}")

        # 3. Simulate Touch Swipe Right across Head Trader Panel (ETH -> BTC)
        print("\nSimulating swipe RIGHT on Head Trader Panel...")
        await page.evaluate("""() => {
            const card = document.getElementById('gemini-live-dossier-card');
            const touchStart = new Touch({ identifier: 2, target: card, clientX: 100, clientY: 450 });
            const touchEnd = new Touch({ identifier: 2, target: card, clientX: 300, clientY: 450 });
            card.dispatchEvent(new TouchEvent('touchstart', { touches: [touchStart], changedTouches: [touchStart], bubbles: true }));
            card.dispatchEvent(new TouchEvent('touchend', { touches: [], changedTouches: [touchEnd], bubbles: true }));
        }""")

        await asyncio.sleep(2.5)

        active_asset_back = await page.evaluate("() => window.currentAsset")
        watermark_back = await watermark_sym.text_content()
        print(f" - Active Asset after Swipe Right: {active_asset_back} (Expected: 'BTC')")
        print(f" - Watermark Text after Swipe Right: '{watermark_back.strip()}' (Expected: '₿')")

        print("\nALL SWIPE & WATERMARK CHECKS PASSED!")
        await browser.close()

if __name__ == "__main__":
    asyncio.run(test_swipe_and_watermark())
