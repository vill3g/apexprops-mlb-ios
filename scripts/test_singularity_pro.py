import sys
sys.path.insert(0, r"C:\Users\Vill3\Desktop\kalshi-ai-trader")

from backend.btc.gemini_15m_gate import resolve_5_tier_authority, calculate_brownian_survival_buffer

# Test 1: Tier 1 Drift-adjusted Brownian test
b_test = calculate_brownian_survival_buffer(
    spot=96550.0,
    strike=96480.0,
    sec_elapsed=120.0,
    atr=140.0,
    asset="BTC",
    drift_roc=0.25,
    cvd_momentum=450.0
)
print("Brownian Buffer Test:")
print(f"  Dynamic Clearance: ${b_test['dynamic_clearance']}")
print(f"  First Passage Survival: {b_test['first_passage_survival_prob']*100:.2f}%")
print(f"  Cleared: {b_test['is_tier1_cushion_cleared']} -> Mandate: {b_test['tier1_mandate']}")

# Test 2: Full resolve_5_tier_authority test with synthetic dossier
res = resolve_5_tier_authority(
    dossier={"asset": "BTC", "contract": {"current_spot": 96550.0, "strike": 96480.0}},
    spot=96550.0,
    strike=96480.0,
    sec_elapsed=120.0,
    asset="BTC"
)
print("\nAuthority Resolution Test:")
print(f"  Tier: {res.get('tier')} - {res.get('tier_name')}")
print(f"  Direction: {res.get('direction')} (Confidence: {res.get('confidence')}%)")
print(f"  Reason: {res.get('reason')}")
print(f"  Playbook: {res.get('playbook')}")
