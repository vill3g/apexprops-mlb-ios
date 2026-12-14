with open('C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/btc/gemini_15m_gate.py', 'r', encoding='utf-8') as f:
    content = f.read()

target = """    contract = dossier.get("contract", {})



    asset = contract.get("asset", "BTC")"""

replacement = """    contract = dossier.get("contract", {})



    asset = str(contract.get("asset", "BTC")).upper().strip()

    if asset not in ("BTC", "ETH"):
        logger.warning(f"[GeminiMaster] Blocked paid API call for non-BTC/ETH asset: {asset}")
        return {"direction": "PASS", "confidence": 50.0, "reason": f"Paid Gemini API strictly reserved for BTC & ETH (blocked {asset})"}"""

if target in content:
    content = content.replace(target, replacement, 1)
    with open('C:/Users/Vill3/Desktop/kalshi-ai-trader/backend/btc/gemini_15m_gate.py', 'w', encoding='utf-8') as f:
        f.write(content)
    print("Hard guard for BTC & ETH added to _call_gemini_master_decision!")
else:
    print("Target not found in gemini_15m_gate.py")
