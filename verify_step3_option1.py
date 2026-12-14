import requests, json

r = requests.get('http://localhost:8058/api/engine/sports/ladder/current?user_id=7', timeout=10)
data = r.json()
print("=== ACTIVE CHALLENGE ===")
print("Challenge ID:", data.get('challenge', {}).get('challenge_id'))
print("Status:", data.get('challenge', {}).get('status'))
print("Current Step Number:", data.get('current_step_number'))
print("Bankroll: $", data.get('challenge', {}).get('current_bankroll'))

print("\n=== CURRENT STEP (STEP 3) ===")
step = data.get('current_step', {})
print("Step Number:", step.get('step_number'))
print("Status:", step.get('status'))
print("Wager: $", step.get('wager'))
print("Combined Price: $", step.get('combined_price'))
print("Projected Payout: $", step.get('projected_payout'))
print("Profit Pct: +", step.get('profit_pct'), "%")
print("Legs count:", len(step.get('legs', [])))
for i, l in enumerate(step.get('legs', [])):
    print(f"  Leg {i+1}: {l.get('ticker')} | {l.get('matchup')} | {l.get('team')} | ${l.get('price')} | conf={l.get('confidence')}%")

print("\n=== ROADMAP VERIFICATION ===")
for rm in data.get('roadmap', [])[:4]:
    print(f"Step {rm.get('step_number')}: status={rm.get('status')}, wager=${rm.get('wager')}, payout=${rm.get('projected_payout')}")
