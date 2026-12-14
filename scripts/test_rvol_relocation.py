import sys
import os

APP_DIR = r"C:\Users\Vill3\Desktop\kalshi-ai-trader"
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)
os.chdir(APP_DIR)

import asyncio
from playwright.async_api import async_playwright
from backend.auth.security import create_jwt_token

async def test_rvol_relocation():
    artifacts_dir = r"C:\Users\Vill3\.gemini\antigravity\brain\f9732238-5384-4f24-8075-ded12557e9eb"
    screenshot_path = os.path.join(artifacts_dir, "barometer_rvol_verified.png")
    token = create_jwt_token(7, "Vill3.G")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(viewport={"width": 393, "height": 852})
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

        await page.goto("http://127.0.0.1:8058/saas_dashboard.html", wait_until="networkidle", timeout=15000)
        await asyncio.sleep(4)

        # Check that won badge and dots are hidden/gone from view
        won_badge = await page.query_selector("#gemini-dossier-won-badge")
        dots = await page.query_selector("#gemini-dossier-dots")
        rvol_bar = await page.query_selector("#crypto-rvol-bar")

        print("=== RELOCATION VERIFICATION ===")
        print("1. Won badge visible:", await won_badge.is_visible() if won_badge else "Not present")
        print("2. Dots visible:", await dots.is_visible() if dots else "Not present")
        print("3. RVOL bar visible in barometer:", await rvol_bar.is_visible() if rvol_bar else "Not present")

        if rvol_bar:
            text_content = await rvol_bar.text_content()
            print(" - RVOL bar text content:", text_content.strip())

        # Screenshot the reasoning barometer area
        dossier_card = await page.query_selector("#gemini-live-dossier-card")
        if dossier_card:
            await dossier_card.screenshot(path=screenshot_path)
            print(f"Barometer screenshot captured at: {screenshot_path}")

        await browser.close()

if __name__ == "__main__":
    asyncio.run(test_rvol_relocation())
