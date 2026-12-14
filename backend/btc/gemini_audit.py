"""
Centralized Gemini API Audit Logger.
Persists every Gemini API request, latency, token consumption, cost, and decision to SQLite (trading.db).
"""

import sqlite3
import os
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Optional, Dict, Any

DB_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "data", "trading.db")
)

# Pricing per million tokens
MODEL_PRICING = {
    "gemini-3.1-pro-preview": {"input": 1.25, "output": 5.00},
    "gemini-pro-latest": {"input": 1.25, "output": 5.00},
    "gemini-3.8-flash": {"input": 0.075, "output": 0.30},
    "gemini-3.5-flash": {"input": 0.075, "output": 0.30},
    "gemini-3.5-flash-lite": {"input": 0.0375, "output": 0.15},
    "default": {"input": 0.075, "output": 0.30}
}


def log_gemini_call(
    model: str,
    caller_module: str,
    asset: Optional[str] = None,
    interval_id: Optional[str] = None,
    input_tokens: int = 0,
    output_tokens: int = 0,
    latency_sec: float = 0.0,
    status_code: int = 200,
    decision: Optional[str] = None,
    confidence: Optional[float] = None,
    raw_response_snippet: Optional[str] = None
) -> None:
    """Logs a single Gemini call directly into SQLite gemini_audit_log."""
    try:
        p = MODEL_PRICING.get(model, MODEL_PRICING["default"])
        cost_usd = ((input_tokens / 1_000_000.0) * p["input"]) + ((output_tokens / 1_000_000.0) * p["output"])
        
        now_ts = datetime.now(ZoneInfo("UTC")).isoformat()
        
        conn = sqlite3.connect(DB_PATH, timeout=10.0)
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO gemini_audit_log (
                timestamp, model, caller_module, asset, interval_id,
                input_tokens, output_tokens, cost_usd, latency_sec,
                status_code, decision, confidence, raw_response_snippet
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            now_ts, model, caller_module, asset, interval_id,
            int(input_tokens), int(output_tokens), round(cost_usd, 6), round(latency_sec, 3),
            int(status_code), decision, confidence, (raw_response_snippet or "")[:500]
        ))
        conn.commit()
        conn.close()
    except Exception as e:
        # Never break production trading on logger error
        pass


def get_audit_summary() -> Dict[str, Any]:
    """Retrieves high-level stats for auditing Gemini usage."""
    try:
        conn = sqlite3.connect(DB_PATH, timeout=5.0)
        cur = conn.cursor()
        cur.execute("""
            SELECT 
                COUNT(*) as total_calls,
                SUM(input_tokens) as total_in_tokens,
                SUM(output_tokens) as total_out_tokens,
                SUM(cost_usd) as total_cost,
                AVG(latency_sec) as avg_latency
            FROM gemini_audit_log
        """)
        row = cur.fetchone()
        
        cur.execute("""
            SELECT model, COUNT(*), SUM(cost_usd)
            FROM gemini_audit_log
            GROUP BY model
        """)
        by_model = {r[0]: {"calls": r[1], "cost": round(r[2] or 0.0, 4)} for r in cur.fetchall()}
        
        conn.close()
        return {
            "total_calls": row[0] or 0,
            "total_input_tokens": row[1] or 0,
            "total_output_tokens": row[2] or 0,
            "total_cost_usd": round(row[3] or 0.0, 4),
            "avg_latency_sec": round(row[4] or 0.0, 2),
            "by_model": by_model
        }
    except Exception as e:
        return {"error": str(e)}
