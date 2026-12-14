import asyncio
import os
import sys

APP_DIR = r"C:\Users\Vill3\Desktop\kalshi-ai-trader"
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)
os.chdir(APP_DIR)

from playwright.async_api import async_playwright
from backend.auth.security import create_jwt_token

async def main():
    token = create_jwt_token(7, "Vill3.G")
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page(viewport={"width": 393, "height": 852})
        await page.goto("http://127.0.0.1:8058/login.html")
        await page.evaluate(f"""() => {{
            localStorage.setItem('saas_token', '{token}');
            localStorage.setItem('saas_username', 'Vill3.G');
            localStorage.setItem('app_api_token', '{token}');
            localStorage.setItem('is_admin_session', 'false');
            localStorage.setItem('selectedUniverse', 'INVESTMENTS');
            localStorage.setItem('investments_active_subdesk', 'DAYTRADE');
            document.cookie = 'saas_token={token}; path=/; max-age=86400';
            document.cookie = 'access_token={token}; path=/; max-age=86400';
        }}""")
        await page.goto("http://127.0.0.1:8058/saas_dashboard.html")
        await asyncio.sleep(5)

        await page.evaluate("""async () => {
            window.handleSelectUniverse('INVESTMENTS');
            await window.fetchInvestmentsPortfolio();
        }""")
        await asyncio.sleep(2)

        info = await page.evaluate("""() => {
            const cards = Array.from(document.querySelectorAll('#tradesContainer .rx-card'));
            return cards.map(c => {
                const rxRow = c.querySelector('.rx-row');
                const pnlEl = c.querySelector('.rx-pnl');
                return {
                    title: c.querySelector('.rx-title')?.innerText,
                    pnlText: pnlEl ? pnlEl.innerText : null,
                    pnlClass: pnlEl ? pnlEl.className : null,
                    topRowSpans: Array.from(rxRow?.children || []).map(s => ({
                        tag: s.tagName,
                        cls: s.className,
                        text: s.innerText
                    }))
                };
            });
        }""")
        print("CARDS COUNT:", len(info))
        for i, c in enumerate(info):
            print(f"--- CARD {i} ---")
            print("Title:", c['title'])
            print("PnlText:", repr(c['pnlText']))
            print("PnlClass:", c['pnlClass'])
            print("Top row spans:", c['topRowSpans'])
        await browser.close()

if __name__ == '__main__':
    asyncio.run(main())
