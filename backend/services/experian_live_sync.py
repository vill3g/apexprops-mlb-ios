"""
Experian Live Sync Engine for ShadowAI Trader.
Integrates:
1. Automated credentials login from .env (EXPERIAN_USERNAME & EXPERIAN_PASSWORD)
2. NopeCHA AI CAPTCHA Solver extension & API key from .env (NOPECHA_API_KEY)
3. Headless Chrome persistent context
4. Live FICO 8 score extraction & database update
"""

import os
import sys
import re
import json
import logging
import sqlite3
import datetime
import asyncio
from typing import Dict, Any, Optional
from dotenv import load_dotenv

logger = logging.getLogger("experian_sync")

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
load_dotenv(os.path.join(BASE_DIR, ".env"), override=True)

DATA_DIR = os.path.join(BASE_DIR, "backend", "data")
DB_PATH = os.path.join(DATA_DIR, "credit_reports.db")
USER_DATA_DIR = os.path.join(DATA_DIR, "browser_profiles", "experian_profile")
NOPECHA_EXT_DIR = r"C:\Users\Vill3\.gemini\antigravity\scratch\survey-navigator\extensions\nopecha"

os.makedirs(os.path.join(DATA_DIR, "browser_profiles"), exist_ok=True)

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def update_experian_score_in_db(user_id: int, ex_score: Optional[int], report_date: Optional[str] = None):
    """Update Experian FICO 8 score in credit_reports.db."""
    if not report_date:
        report_date = datetime.date.today().strftime("%B %d, %Y")
    
    conn = get_db()
    cursor = conn.cursor()
    
    if ex_score and 300 <= ex_score <= 850:
        cursor.execute("SELECT id FROM credit_scores WHERE user_id = ? AND bureau = 'Experian'", (user_id,))
        row = cursor.fetchone()
        if row:
            cursor.execute("""
                UPDATE credit_scores 
                SET score = ?, report_date = ?, created_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (ex_score, report_date, row["id"]))
        else:
            cursor.execute("""
                INSERT INTO credit_scores (user_id, bureau, score, score_model, report_date)
                VALUES (?, 'Experian', ?, 'FICO 8', ?)
            """, (user_id, ex_score, report_date))
            
    conn.commit()
    conn.close()

async def sync_experian_headless(user_id: int = 7) -> Dict[str, Any]:
    """
    Headless sync using credentials, NopeCHA extension, and persistent browser profile.
    """
    from playwright.async_api import async_playwright
    
    exp_username = os.environ.get("EXPERIAN_USERNAME", "").strip()
    exp_password = os.environ.get("EXPERIAN_PASSWORD", "").strip()
    nopecha_key = os.environ.get("NOPECHA_API_KEY", "").strip()
    
    result = {
        "status": "pending",
        "experian_score": None,
        "message": ""
    }
    
    launch_args = [
        "--disable-blink-features=AutomationControlled",
        "--no-sandbox"
    ]
    if os.path.exists(NOPECHA_EXT_DIR):
        launch_args.append(f"--load-extension={NOPECHA_EXT_DIR}")
        launch_args.append(f"--disable-extensions-except={NOPECHA_EXT_DIR}")
        
    async with async_playwright() as p:
        context = await p.chromium.launch_persistent_context(
            user_data_dir=USER_DATA_DIR,
            headless=False,
            channel="chrome",
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36",
            args=launch_args,
            viewport={"width": 1366, "height": 768}
        )
        
        page = context.pages[0] if context.pages else await context.new_page()
        
        try:
            # 1. Setup NopeCHA API Key in extension settings
            try:
                setup_page = await context.new_page()
                await setup_page.goto(f"https://nopecha.com/setup#{nopecha_key}", timeout=10000)
                await setup_page.wait_for_timeout(1500)
                await setup_page.close()
            except Exception as e:
                logger.warning(f"NopeCHA key setup check: {e}")
                
            logger.info("Navigating to Experian member dashboard...")
            await page.goto("https://usa.experian.com/mfe/member/dashboard", timeout=45000, wait_until="domcontentloaded")
            await page.wait_for_timeout(4000)
            
            # Check if login is required
            if "login" in page.url or "initial" in page.url:
                if not exp_username or not exp_password:
                    await context.close()
                    return {
                        "status": "credentials_needed",
                        "message": "EXPERIAN_USERNAME and EXPERIAN_PASSWORD not configured in .env."
                    }
                    
                logger.info("Filling Experian credentials...")
                user_input = page.locator("input#username, input[type='email'], input[name='username'], input[placeholder*='phone' i], input[type='text']").first
                await user_input.fill(exp_username)
                await page.wait_for_timeout(500)
                
                atlas_submit = page.locator("atlas-button[data-qa='signin__button--submit'], atlas-button:has-text('Sign In'), [data-qa='signin__button--submit']").first
                if await atlas_submit.is_visible(timeout=3000):
                    await atlas_submit.click()
                else:
                    await user_input.press("Enter")
                    
                await page.wait_for_timeout(3500)
                
                pwd_input = page.locator("input[type='password'], input#password, input[name='password']").first
                if await pwd_input.is_visible(timeout=6000):
                    await pwd_input.fill(exp_password)
                    await page.wait_for_timeout(500)
                    
                    pwd_submit = page.locator("[data-qa='password-page__button--submit'], atlas-button[data-ecs-tms='submit-password']").first
                    if await pwd_submit.is_visible(timeout=3000):
                        await pwd_submit.click(force=True)
                    else:
                        await pwd_input.press("Enter")
                        
                    logger.info("Credentials submitted. Waiting for dashboard navigation...")
                    await page.wait_for_timeout(10000)
                    
            # Check for Captcha / Imperva challenge and let NopeCHA solve
            for _ in range(6):
                if "Additional security check" in await page.title() or "challenge" in page.url:
                    logger.info("Security challenge detected. Waiting for NopeCHA auto-solver...")
                    await page.wait_for_timeout(4000)
                else:
                    break
                    
            # Allow Angular / React microfrontend cards to render
            await page.wait_for_timeout(6000)
            
            # Extract FICO 8 score from dashboard using robust DOM queries
            ex_score = await page.evaluate('''() => {
                // Strategy 1: Look for prominent text node containing a 3-digit score
                function scanTextNodes(root) {
                    let walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, null, false);
                    let node;
                    while (node = walker.nextNode()) {
                        let val = node.nodeValue.trim();
                        // Find 3 digit score in 300-850 range
                        if (/^[3-8]\\d{2}$/.test(val)) {
                            // verify parent context is related to score or experian
                            let context = (node.parentElement ? node.parentElement.closest('section, div, article')?.innerText : '') || '';
                            if (context.includes('Experian') || context.includes('FICO') || context.includes('Poor') || context.includes('Fair') || context.includes('Good')) {
                                return parseInt(val);
                            }
                        }
                    }
                    const all = root.querySelectorAll('*');
                    for (let el of all) {
                        if (el.shadowRoot) {
                            let s = scanTextNodes(el.shadowRoot);
                            if (s) return s;
                        }
                    }
                    return null;
                }
                
                // Strategy 2: Check full body text
                let direct = scanTextNodes(document.body);
                if (direct) return direct;
                
                let bodyText = document.body.innerText || '';
                let match = bodyText.match(/Experian[\\s\\n\\r]+([3-8]\\d{2})/i) || bodyText.match(/([3-8]\\d{2})[\\s\\n\\r]+(?:Poor|Fair|Good|Very Good|Exceptional)/i);
                if (match) return parseInt(match[1]);
                
                return null;
            }''')
            
            if ex_score and 300 <= ex_score <= 850:
                update_experian_score_in_db(user_id, ex_score)
                result["status"] = "success"
                result["experian_score"] = ex_score
                result["message"] = f"Successfully synced live Experian FICO 8 score: {ex_score}"
            else:
                debug_img = os.path.join(DATA_DIR, "experian_sync_debug.png")
                await page.screenshot(path=debug_img)
                result["status"] = "partial"
                result["message"] = "Logged into Experian, but score was not identified in page elements."
                
        except Exception as e:
            logger.error(f"Error during Experian sync: {e}")
            result["status"] = "error"
            result["message"] = str(e)
        finally:
            await context.close()
            
    return result

if __name__ == "__main__":
    res = asyncio.run(sync_experian_headless(7))
    print("Experian Sync Result with NopeCHA:", res)
