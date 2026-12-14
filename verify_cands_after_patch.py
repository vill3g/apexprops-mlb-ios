from backend.sports_engine.ladder_picker import LadderPicker

cands = LadderPicker.extract_high_probability_candidates()
print(f"Total qualified candidates after H2H gate: {len(cands)}")
for c in cands:
    print(f"[{c.get('sport')}] {c.get('ticker')} | {c.get('matchup')} | {c.get('line')} | conf={c.get('confidence')}% | price=${c.get('price')}")
