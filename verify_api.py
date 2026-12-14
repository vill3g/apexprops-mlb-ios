import urllib.request, json

res = urllib.request.urlopen('http://localhost:8058/api/engine/sports/ladder/current?user_id=7')
data = json.loads(res.read())
print('Current Step Number:', data.get('current_step_number'))
roadmap = data.get('roadmap', [])
print(f'Total Roadmap Steps: {len(roadmap)}')
for s in roadmap[:4]:
    s_num = s['step_number']
    status = s['status']
    st = s.get('start_time')
    wager = s.get('wager')
    price = s.get('combined_price')
    payout = s.get('projected_payout')
    profit = s.get('profit_pct')
    print(f"\n--- STEP {s_num} ({status}) ---")
    print(f"Start: {st} | Wager: ${wager} | Price: {price} | Profit: +{profit}% | Payout: ${payout}")
    for l in s.get('legs', []):
        sport = l.get('sport')
        matchup = l.get('matchup')
        team = l.get('team')
        p = l.get('price')
        pct = l.get('odds_pct')
        start = l.get('start_time')
        conf = l.get('confidence')
        hist = l.get('historical_hit_rate')
        print(f"   * {sport} | {matchup} | {team} | ${p} ({pct}%) | Conf: {conf}% | Hist: {hist}% | {start}")
