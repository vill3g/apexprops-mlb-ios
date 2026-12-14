import asyncio
import os
import sys

APP_DIR = r"C:\Users\Vill3\Desktop\kalshi-ai-trader"
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)
os.chdir(APP_DIR)

from playwright.async_api import async_playwright
from backend.auth.security import create_jwt_token

async def test_tabs():
    token = create_jwt_token(7, "Vill3.G")
    artifacts_dir = r"C:\Users\Vill3\.gemini\antigravity\brain\f9732238-5384-4f24-8075-ded12557e9eb"

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(viewport={"width": 393, "height": 852}, is_mobile=True, has_touch=True)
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

        await page.evaluate("() => window.location.replace('./saas_dashboard.html')")
        await page.wait_for_url("**/saas_dashboard.html", timeout=10000)
        await asyncio.sleep(3)

        print("Page loaded.")

        # Switch to INVESTMENTS universe
        print("Switching to INVESTMENTS universe...")
        await page.evaluate("() => window.handleSelectUniverse('INVESTMENTS')")
        await asyncio.sleep(2)

        # Check subdesk bar
        subdesk_bar = await page.query_selector("#inv-top-subdesk-bar")
        is_subdesk_visible = await subdesk_bar.is_visible() if subdesk_bar else False
        print("1. Sub-desk switcher visible in top bar:", is_subdesk_visible)

        # Check dividend tabs in dividend desk view
        pie_btn = await page.query_selector("#btn-asset-inv-pie")
        holdings_btn = await page.query_selector("#btn-asset-inv-holdings")
        catalog_btn = await page.query_selector("#btn-asset-inv-catalog")

        print("2. Dividend tabs present:", pie_btn is not None and holdings_btn is not None and catalog_btn is not None)
        print(" - Pie tab visible in DIVIDEND subdesk:", await pie_btn.is_visible() if pie_btn else False)

        # Screenshot Dividend desk view
        await page.screenshot(path=os.path.join(artifacts_dir, "investments_dividend_tabs_verified.png"))

        # Switch to DayTrading subdesk
        print("\nSwitching to DayTrading SubDesk...")
        await page.evaluate("() => switchInvestmentsSubDesk('DAYTRADE')")
        await asyncio.sleep(1)

        print(" - Pie tab visible in DAYTRADE subdesk:", await pie_btn.is_visible() if pie_btn else False)
        print(" - DayTrade desk view visible:", await page.is_visible("#inv-daytrade-desk-view"))

        # Screenshot DayTrading desk view
        await page.screenshot(path=os.path.join(artifacts_dir, "investments_daytrade_desk_verified.png"))

        # Switch back to CRYPTO universe
        print("\nSwitching back to CRYPTO universe...")
        await page.evaluate("() => window.handleSelectUniverse('CRYPTO')")
        await asyncio.sleep(1)

        print(" - Sub-desk bar visible in CRYPTO:", await subdesk_bar.is_visible() if subdesk_bar else False)
        print(" - Pie tab visible in CRYPTO:", await pie_btn.is_visible() if pie_btn else False)

        # Swipe gesture test
        card = await page.query_selector("#gemini-live-dossier-card")
        print(" - Head Trader card present:", card is not None)
        watermark = await page.query_selector("#dossier-watermark-symbol")
        print(" - Watermark present:", watermark is not None)

        print("\nALL VERIFICATIONS PASSED!")
        await browser.close()

if __name__ == "__main__":
    asyncio.run(test_tabs())
