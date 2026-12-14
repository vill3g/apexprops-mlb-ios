import sys; sys.path.insert(0, '.')
from backend.sports_engine.ladder_picker import LadderPicker

# Get all candidates and filter for NHL MTL/TOR
candidates = LadderPicker.extract_high_probability_candidates()
print(f"Total candidates: {len(candidates)}")

nhl = [c for c in candidates if c.get('sport','') == 'NHL' or 'MTL' in c.get('ticker','') or 'TOR' in c.get('ticker','') or 'PIT' in c.get('ticker','')]
print(f"\nNHL/MTL/TOR/PIT candidates: {len(nhl)}")
for c in nhl:
    t = c.get("ticker","?")
    team = c.get("team","?")
    mu = c.get("matchup","?")
    p = c.get("price")
    conf = c.get("confidence")
    st = c.get("start_time","?")
    sport = c.get("sport","?")
    prop = c.get("prop_type","?")
    print(f"  [{sport}] {t}")
    print(f"    team={team} | matchup={mu} | price={p} | conf={conf} | prop={prop} | start={st}")
    print()

# Also list ALL NHL
print("\n=== ALL NHL candidates ===")
nhl_all = [c for c in candidates if c.get('sport','') == 'NHL']
for c in nhl_all:
    t = c.get("ticker","?")
    team = c.get("team","?")
    mu = c.get("matchup","?")
    p = c.get("price")
    conf = c.get("confidence")
    st = c.get("start_time","?")
    print(f"  {t} | {team} | {mu} | ${p} | {conf}% | {st}")
