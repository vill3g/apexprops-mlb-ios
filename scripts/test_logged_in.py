import asyncio
from playwright.async_api import async_playwright

TOKEN = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJWaWxsMy5HIiwidXNlcl9pZCI6Nywicm9sZSI6InVzZXIiLCJleHAiOjE3OTUwNjkzNTV9.38OxV2WvT_MQBqLBFu1mWsVUzGyHGIvoy78X3qbspbI"

async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(viewport={'width': 390, 'height': 844})
        await context.add_cookies([{'name': 'saas_token', 'value': TOKEN, 'domain': '127.0.0.1', 'path': '/'}])
        await context.add_init_script(f"""
            localStorage.setItem("saas_token", "{TOKEN}");
            localStorage.setItem("saas_username", "Vill3.G");
            localStorage.setItem("preferred_universe", "INVESTMENTS");
        """)
        page = await context.new_page()
        await page.goto('http://127.0.0.1:8058/static/saas_dashboard.html', wait_until='load')
        await page.wait_for_timeout(3000)

        scripts_info = await page.evaluate("""() => {
            return {
                url: window.location.href,
                hasFetchFn: typeof window.fetchInvestmentsPortfolio !== 'undefined',
                fetchFnDirect: typeof fetchInvestmentsPortfolio !== 'undefined',
                currentUniverse: window.currentUniverse,
                cachedOrders: window.cachedInvestmentsOrders ? window.cachedInvestmentsOrders.length : 0,
                cardsCount: document.querySelectorAll('#recent-executions-panel .rx-card').length,
                subDesk: window.invActiveSubDesk
            };
        }""")
        print('LOGGED IN PAGE STATE:', scripts_info)
        await browser.close()

if __name__ == '__main__':
    asyncio.run(main())
