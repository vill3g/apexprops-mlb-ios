import asyncio
import os
import sys

APP_DIR = r"C:\Users\Vill3\Desktop\kalshi-ai-trader"
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)
os.chdir(APP_DIR)

from playwright.async_api import async_playwright
from backend.auth.security import create_jwt_token

sys.stdout.reconfigure(encoding='utf-8')

async def main():
    token = create_jwt_token(7, "Vill3.G")
    artifacts_dir = r"C:\Users\Vill3\.gemini\antigravity\brain\f9732238-5384-4f24-8075-ded12557e9eb"

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(viewport={"width": 1440, "height": 900})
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

        await page.goto("http://127.0.0.1:8058/saas_dashboard.html")
        await asyncio.sleep(4)

        # Switch to SPORTS universe
        print("Switching to SPORTS universe...")
        await page.evaluate("() => window.handleSelectUniverse('SPORTS')")
        await asyncio.sleep(2)

        curr_u = await page.evaluate("() => window.currentUniverse")
        print(f"Current Universe: {curr_u}")
        assert curr_u == 'SPORTS', f"Expected SPORTS, got {curr_u}"

        # 1. Switch to 90%+ Rollover tab
        print("\nSwitching to ROLLOVER_90 tab...")
        await page.evaluate("() => window.switchLadderType('ROLLOVER_90')")
        await asyncio.sleep(2)

        tab = await page.evaluate("() => window.__currentLadderType")
        print(f"Active Ladder Tab: {tab}")
        assert tab == 'ROLLOVER_90', f"Expected ROLLOVER_90, got {tab}"

        # Check Recent Executions Title
        drawer_title = await page.evaluate("""() => {
            const el = document.getElementById('recent-executions-panel-title');
            return el ? el.textContent.trim() : '';
        }""")
        print(f"Drawer title on ROLLOVER_90: '{drawer_title}'")
        assert "90%+ Rollover Executions" in drawer_title, f"Unexpected title: {drawer_title}"

        # Check Recent Executions cards on ROLLOVER_90
        cards_info = await page.evaluate("""() => {
            const container = document.getElementById('tradesContainer');
            if (!container) return [];
            const cards = Array.from(container.querySelectorAll('.rx-card'));
            return cards.map(c => {
                const title = c.querySelector('.rx-title') ? c.querySelector('.rx-title').textContent.trim() : '';
                const side = c.querySelector('.rx-side') ? c.querySelector('.rx-side').textContent.trim() : '';
                const meta = c.querySelector('.rx-meta') ? c.querySelector('.rx-meta').textContent.trim() : '';
                return { title, side, meta };
            });
        }""")
        print(f"Found {len(cards_info)} cards in ROLLOVER_90 tab:")
        for ci in cards_info:
            print("  Card:", ci)
            assert "ROLLOVER" in ci['side'] or "ROLLOVER" in ci['title'] or "ROLLOVER" in ci['meta'], f"Non-rollover trade found in rollover tab: {ci}"

        # 2. Test clicking "All levels" row while in ROLLOVER_90
        print("\nTesting click on 'All levels' row in ROLLOVER_90...")
        row_clicked = await page.evaluate("""() => {
            const row = document.querySelector('#lgb-bottom table.lgb-tbl tr');
            if (row) {
                row.click();
                return true;
            }
            return false;
        }""")
        print(f"Clicked row: {row_clicked}")
        await asyncio.sleep(1)

        # Verify active tab is STILL ROLLOVER_90
        tab_after_click = await page.evaluate("() => window.__currentLadderType")
        print(f"Active Ladder Tab after row click: {tab_after_click}")
        assert tab_after_click == 'ROLLOVER_90', f"BUG! Switched to {tab_after_click} on row click!"

        # Verify drawer title is STILL 90%+ Rollover Executions
        drawer_title_after = await page.evaluate("""() => {
            const el = document.getElementById('recent-executions-panel-title');
            return el ? el.textContent.trim() : '';
        }""")
        print(f"Drawer title after row click: '{drawer_title_after}'")
        assert "90%+ Rollover Executions" in drawer_title_after

        # 3. Switch to Standard Parlay Ladder tab
        print("\nSwitching to STANDARD tab...")
        await page.evaluate("() => window.switchLadderType('STANDARD')")
        await asyncio.sleep(2)

        std_tab = await page.evaluate("() => window.__currentLadderType")
        print(f"Active Ladder Tab: {std_tab}")
        assert std_tab == 'STANDARD'

        std_title = await page.evaluate("""() => {
            const el = document.getElementById('recent-executions-panel-title');
            return el ? el.textContent.trim() : '';
        }""")
        print(f"Drawer title on STANDARD: '{std_title}'")
        assert "Parlay Ladder Executions" in std_title

        std_cards = await page.evaluate("""() => {
            const container = document.getElementById('tradesContainer');
            if (!container) return [];
            const cards = Array.from(container.querySelectorAll('.rx-card'));
            return cards.map(c => {
                const title = c.querySelector('.rx-title') ? c.querySelector('.rx-title').textContent.trim() : '';
                const side = c.querySelector('.rx-side') ? c.querySelector('.rx-side').textContent.trim() : '';
                return { title, side };
            });
        }""")
        print(f"Found {len(std_cards)} cards in STANDARD tab:")
        for ci in std_cards:
            print("  Card:", ci)
            assert "ROLLOVER" not in ci['title'] and "ROLLOVER" not in ci['side'], f"Rollover leaked into STANDARD tab: {ci}"

        # 4. Switch to Shadow Income tab
        print("\nSwitching to SHADOW_INCOME tab...")
        await page.evaluate("() => window.switchLadderType('SHADOW_INCOME')")
        await asyncio.sleep(2)

        shadow_tab = await page.evaluate("() => window.__currentLadderType")
        print(f"Active Ladder Tab: {shadow_tab}")

        shadow_title = await page.evaluate("""() => {
            const el = document.getElementById('recent-executions-panel-title');
            return el ? el.textContent.trim() : '';
        }""")
        print(f"Drawer title on SHADOW_INCOME: '{shadow_title}'")
        assert "Shadow Income Executions" in shadow_title

        # Switch back to 90%+ Rollover tab and take full screenshot
        print("\nSwitching back to ROLLOVER_90 tab for screenshot...")
        await page.evaluate("() => window.switchLadderType('ROLLOVER_90')")
        await asyncio.sleep(1.5)
        screenshot_path = os.path.join(artifacts_dir, "sports_rollover90_audit_verified.png")
        await page.screenshot(path=screenshot_path)
        print(f"Saved verification screenshot to {screenshot_path}")

        print("\n==========================================")
        print("ALL VERIFICATION CHECKS PASSED CLEANLY! ✅")
        print("==========================================")
        await browser.close()

if __name__ == '__main__':
    asyncio.run(main())
