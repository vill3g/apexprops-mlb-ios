import json
from backend.sports_engine.ladder_picker import LadderPicker

picker = LadderPicker()
# Scan markets and generate candidates
try:
    candidates = picker.generate_candidates(limit=15)
    print(f"Generated {len(candidates)} parlay candidates for Step 1:")
    for idx, c in enumerate(candidates):
        print(f"\n--- Option {idx + 1} ---")
        print(f"  Combined Price: ${c.get('combined_price', 0):.4f} (Profit: +{c.get('profit_pct', 0):.1f}%)")
        print(f"  Projected $50 Payout: ${50.0 / c.get('combined_price', 0.55):.2f}")
        print(f"  Legs ({len(c.get('legs', []))} legs):")
        for leg in c.get('legs', []):
            print(f"    • [{leg.get('league', 'SPORT')}] {leg.get('title')} | Pick: {leg.get('side')} @ {leg.get('price')}¢ (Kalshi Prob: {leg.get('kalshi_prob')}%, AI Conf: {leg.get('confidence')}%) - Start: {leg.get('start_time')}")
except Exception as e:
    import traceback
    traceback.print_exc()
