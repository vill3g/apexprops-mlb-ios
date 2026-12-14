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
        page.on('console', lambda msg: print('CONSOLE:', msg.text))

        await page.goto('http://127.0.0.1:8058/static/saas_dashboard.html', wait_until='load')
        await page.wait_for_timeout(3000)

        info = await page.evaluate("""() => {
            return {
                windowCurrentUniverse: window.currentUniverse,
                bodyClasses: document.body.className,
                invActiveSubDesk: window.invActiveSubDesk,
                cachedPortfolio: !!window.cachedInvestmentsPortfolio,
                cachedOrdersCount: window.cachedInvestmentsOrders ? window.cachedInvestmentsOrders.length : 0
            };
        }""")
        print('INFO ON LOAD:', info)

        # Call selectUniverse('INVESTMENTS') manually
        await page.evaluate("""() => {
            window.selectUniverse('INVESTMENTS');
        }""")
        await page.wait_for_timeout(3000)

        info_after = await page.evaluate("""() => {
            return {
                cachedPortfolio: !!window.cachedInvestmentsPortfolio,
                cachedOrdersCount: window.cachedInvestmentsOrders ? window.cachedInvestmentsOrders.length : 0,
                cardsCount: document.querySelectorAll('#recent-executions-panel .rx-card').length
            };
        }""")
        print('INFO AFTER MANUAL selectUniverse:', info_after)
        await browser.close()

if __name__ == '__main__':
    asyncio.run(main())
