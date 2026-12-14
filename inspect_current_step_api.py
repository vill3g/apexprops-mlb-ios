import requests, json

for ltype in ['STANDARD', 'ROLLOVER_90']:
    url = f"http://localhost:8058/api/engine/sports/ladder/current?ladder_type={ltype}&user_id=7"
    r = requests.get(url, timeout=8)
    data = r.json()
    cs = data.get('current_step') or {}
    print(f"=== {ltype} | current_step_number={data.get('current_step_number')} | step status={cs.get('status')} ===")
    for idx, l in enumerate(cs.get('legs', [])):
        print(f"  Leg {idx+1}: status={l.get('status')} | live_price={l.get('live_price')} | score={l.get('live_score')} | {l.get('ticker')} | {l.get('matchup') or l.get('title')}")
    rm = data.get('roadmap', [])
    for r_step in rm[:4]:
        print(f"  Roadmap Step {r_step.get('step_number')}: status={r_step.get('status')} | wager={r_step.get('wager')} -> {r_step.get('potential_payout')}")
