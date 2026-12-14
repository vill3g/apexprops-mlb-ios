"""
Atomically publishes Zero-PASS Swarm Desk decisions (YES or NO only) into
backend/data/agent_signal_override.json for immediate Auto-Trader consumption.
Usage:
  python scripts/publish_swarm_override.py '{"BTC":{"ticker":"...","direction":"YES","confidence":78,"reason":"..."}}'
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
OVERRIDE_PATH = REPO_ROOT / "backend" / "data" / "agent_signal_override.json"


def publish(decisions: dict) -> dict:
    now = time.time()
    payload = {}
    if OVERRIDE_PATH.exists():
        try:
            with open(OVERRIDE_PATH, "r", encoding="utf-8") as f:
                existing = json.load(f)
            if isinstance(existing, dict):
                # Keep only fresh entries
                for k, v in existing.items():
                    if isinstance(v, dict) and now < float(v.get("expires_at") or 0):
                        payload[k] = v
        except Exception:
            pass

    published = {}

    # BTC + ETH Correlation Sync Guard:
    # In 15M binary trading, BTC and ETH move together 85-90% of the time.
    # Trading them on opposing sides (one YES, one NO) creates unhedged chop risk
    # and is strictly forbidden unless an explicit, verified divergence is justified.
    btc_entry = decisions.get("BTC")
    eth_entry = decisions.get("ETH")
    if btc_entry and eth_entry:
        btc_dir = str(btc_entry.get("direction") or "").upper().strip()
        eth_dir = str(eth_entry.get("direction") or "").upper().strip()
        if btc_dir in ("YES", "NO") and eth_dir in ("YES", "NO") and btc_dir != eth_dir:
            is_explicit_div = bool(
                "divergence" in str(btc_entry.get("reason", "")).lower()
                or "divergence" in str(eth_entry.get("reason", "")).lower()
                or btc_entry.get("allow_divergence")
                or eth_entry.get("allow_divergence")
            )
            if not is_explicit_div:
                print(f"[Correlation Guard] Reconciling ETH {eth_dir} -> {btc_dir} to maintain BTC/ETH sync (no verified divergence).")
                eth_entry["direction"] = btc_dir
                eth_entry["reason"] = f"[BTC-Sync] Aligned to BTC {btc_dir} (macro beta): " + str(eth_entry.get("reason", ""))

    for asset, item in decisions.items():
        asset_u = str(asset).upper().strip()
        direction = str(item.get("direction") or "").upper().strip()
        if direction not in ("YES", "NO", "PASS"):
            raise ValueError(f"{asset_u}: direction={direction!r} must be YES, NO, or PASS")
        ticker = str(item.get("ticker") or "").strip()
        if direction == "PASS":
            conf = 50.0
        else:
            conf = max(65.0, min(95.0, float(item.get("confidence") or 75.0)))
        reason = str(item.get("reason") or f"Swarm Desk {asset_u} {direction}").strip()
        ttl = float(item.get("ttl_seconds") or 840.0)

        entry = {
            "asset": asset_u,
            "ticker": ticker,
            "interval_id": ticker,
            "direction": direction,
            "confidence": conf,
            "tier": int(item.get("tier") or 2),
            "reason": reason,
            "playbook": "SWARM_DESK",
            "model": "Shadow_AI (Swarm Desk)",
            "timestamp": now,
            "ttl_seconds": ttl,
            "expires_at": now + ttl,
        }
        payload[asset_u] = entry
        if ticker:
            payload[ticker] = entry
        published[asset_u] = {"ticker": ticker, "direction": direction, "confidence": conf}

    OVERRIDE_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(OVERRIDE_PATH.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        os.replace(tmp_path, OVERRIDE_PATH)
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise

    return {"status": "PUBLISHED", "published": published, "path": str(OVERRIDE_PATH)}


def main():
    if len(sys.argv) < 2:
        print("Usage: python scripts/publish_swarm_override.py '<json_or_path_or_ASSET:TICKER:DIR:CONF:REASON>'", file=sys.stderr)
        sys.exit(1)
    arg = sys.argv[1].strip()
    if os.path.exists(arg):
        with open(arg, "r", encoding="utf-8") as f:
            decisions = json.load(f)
    elif arg.startswith("{"):
        decisions = json.loads(arg)
    else:
        decisions = {}
        for token in sys.argv[1:]:
            parts = token.split(":", 4)
            if len(parts) >= 4:
                a_u, tkr, d_u, c_u = parts[0].upper().strip(), parts[1].strip(), parts[2].upper().strip(), float(parts[3])
                rsn = parts[4].strip() if len(parts) > 4 else f"Swarm Desk {a_u} {d_u} ({c_u:.0f}%)"
                decisions[a_u] = {"ticker": tkr, "direction": d_u, "confidence": c_u, "reason": rsn}
        if not decisions:
            decisions = json.loads(arg)
    res = publish(decisions)
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
