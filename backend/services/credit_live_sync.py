"""
Credit Karma Live Sync Engine for ShadowAI Trader.
Provides automated headless and interactive browser synchronization
for live Equifax & TransUnion scores and tradelines.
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

logger = logging.getLogger("credit_karma_sync")

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "credit_reports.db")
USER_DATA_DIR = os.path.join(DATA_DIR, "browser_profiles", "credit_karma_profile")

os.makedirs(os.path.join(DATA_DIR, "browser_profiles"), exist_ok=True)

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def update_scores_in_db(user_id: int, tu_score: Optional[int], eq_score: Optional[int], report_date: Optional[str] = None):
    """Update TransUnion and Equifax scores in credit_reports.db."""
    if not report_date:
        report_date = datetime.date.today().strftime("%B %d, %Y")
    
    conn = get_db()
    cursor = conn.cursor()
    
    if tu_score and 300 <= tu_score <= 850:
        cursor.execute("SELECT id FROM credit_scores WHERE user_id = ? AND bureau = 'TransUnion'", (user_id,))
        row = cursor.fetchone()
        if row:
            cursor.execute("""
                UPDATE credit_scores 
                SET score = ?, report_date = ?, created_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (tu_score, report_date, row["id"]))
        else:
            cursor.execute("""
                INSERT INTO credit_scores (user_id, bureau, score, score_model, report_date)
                VALUES (?, 'TransUnion', ?, 'VantageScore 3.0', ?)
            """, (user_id, tu_score, report_date))
            
    if eq_score and 300 <= eq_score <= 850:
        cursor.execute("SELECT id FROM credit_scores WHERE user_id = ? AND bureau = 'Equifax'", (user_id,))
        row = cursor.fetchone()
        if row:
            cursor.execute("""
                UPDATE credit_scores 
                SET score = ?, report_date = ?, created_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (eq_score, report_date, row["id"]))
        else:
            cursor.execute("""
                INSERT INTO credit_scores (user_id, bureau, score, score_model, report_date)
                VALUES (?, 'Equifax', ?, 'VantageScore 3.0', ?)
            """, (user_id, eq_score, report_date))
            
    conn.commit()
    conn.close()

async def sync_credit_karma_headless(user_id: int = 7) -> Dict[str, Any]:
    """
    Headless sync using persistent browser profile.
    Extracts live TransUnion & Equifax scores from Credit Karma.
    """
    from playwright.async_api import async_playwright
    
    result = {
        "status": "pending",
        "transunion_score": None,
        "equifax_score": None,
        "message": ""
    }
    
    async with async_playwright() as p:
        context = await p.chromium.launch_persistent_context(
            user_data_dir=USER_DATA_DIR,
            headless=True,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox"
            ],
            viewport={"width": 1280, "height": 800}
        )
        
        page = context.pages[0] if context.pages else await context.new_page()
        
        try:
            logger.info("Navigating to Credit Karma dashboard...")
            # Use domcontentloaded with a reasonable timeout so React app loads without infinite networkidle stall
            try:
                await page.goto("https://www.creditkarma.com/today", timeout=25000, wait_until="domcontentloaded")
            except Exception as nav_e:
                logger.warning(f"Initial navigation slow/partial: {nav_e}")
            await page.wait_for_timeout(3000)
            
            # Check if redirected to login
            curr_url = page.url
            if "auth/logon" in curr_url or "login" in curr_url:
                await context.close()
                return {
                    "status": "auth_required",
                    "message": "Session expired or not logged in. Please launch one-time interactive login.",
                    "login_url": "https://www.creditkarma.com/auth/logon"
                }
                
            page_text = await page.evaluate("() => document.body.innerText")
            
            # Regex extraction from Credit Karma 'today' page:
            # Pattern: 561 \n TransUnion \n ... 556 \n Equifax
            tu_match = re.search(r'([3-8]\d{2})\s+TransUnion', page_text)
            eq_match = re.search(r'([3-8]\d{2})\s+Equifax', page_text)
            
            tu_score = int(tu_match.group(1)) if tu_match else None
            eq_score = int(eq_match.group(1)) if eq_match else None
            
            # Fallback scan if pattern is reversed (TransUnion \n 561)
            if not tu_score:
                tu_rev = re.search(r'TransUnion\s+([3-8]\d{2})', page_text)
                if tu_rev: tu_score = int(tu_rev.group(1))
            if not eq_score:
                eq_rev = re.search(r'Equifax\s+([3-8]\d{2})', page_text)
                if eq_rev: eq_score = int(eq_rev.group(1))
                
            if tu_score or eq_score:
                update_scores_in_db(user_id, tu_score, eq_score)
                result["status"] = "success"
                result["transunion_score"] = tu_score
                result["equifax_score"] = eq_score
                result["message"] = f"Successfully synced live scores: TransUnion: {tu_score}, Equifax: {eq_score}"
            else:
                result["status"] = "partial"
                result["message"] = "Logged in, but scores could not be parsed from page text."
                
        except Exception as e:
            logger.error(f"Error during headless Credit Karma sync: {e}")
            result["status"] = "error"
            result["message"] = str(e)
        finally:
            await context.close()
            
    return result

def launch_interactive_login():
    """
    Launches a visible Chromium window so the user can securely log in once,
    complete 2FA, and store the session in USER_DATA_DIR.
    """
    from playwright.sync_api import sync_playwright
    print(f"\n[Credit Karma Session Setup]")
    print(f"Profile directory: {USER_DATA_DIR}")
    print("Launching browser window. Please log in to your Credit Karma account and complete 2FA.")
    print("Once logged in to your dashboard, close the browser window.\n")
    
    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=USER_DATA_DIR,
            headless=False,
            args=["--disable-blink-features=AutomationControlled"],
            viewport={"width": 1280, "height": 850}
        )
        page = context.pages[0] if context.pages else context.new_page()
        page.goto("https://www.creditkarma.com/auth/logon")
        
        try:
            page.wait_for_timeout(300000) # 5 minutes max
        except Exception:
            pass
        finally:
            context.close()
            print("Session saved successfully!")

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--login":
        launch_interactive_login()
    else:
        res = asyncio.run(sync_credit_karma_headless(7))
        print("Headless Sync Result:", res)
