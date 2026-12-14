import sqlite3, json

conn = sqlite3.connect(r'C:\Users\Vill3\Desktop\kalshi-ai-trader\backend\data\sports_ladder.db')
c = conn.cursor()

c.execute("SELECT challenge_id, user_id, ladder_type, current_step, status FROM sports_ladder_challenge WHERE ladder_type='ROLLOVER_90' ORDER BY created_at DESC")
challenges = c.fetchall()
print('Challenges:', challenges)

for ch in challenges:
    ch_id = ch[0]
    print(f"\n================ CHALLENGE {ch_id} (Type: {ch[2]}, Current Step: {ch[3]}, Status: {ch[4]}) ================")
    c.execute("SELECT step_number, status, potential_payout, legs_json FROM sports_ladder_steps WHERE challenge_id=? ORDER BY step_number ASC", (ch_id,))
    steps = c.fetchall()
    for s in steps:
        step_no, status, payout, legs_str = s
        legs = json.loads(legs_str) if legs_str else []
        prices = []
        for l in legs:
            # price might be float or int
            p = l.get('price', l.get('yes_price', l.get('odds', 0)))
            try:
                prices.append(round(float(p), 3))
            except:
                prices.append(0.0)
                
        avg_price = round(sum(prices)/len(prices), 3) if prices else 0
        min_p = min(prices) if prices else 0
        max_p = max(prices) if prices else 0
        
        below_90 = [p for p in prices if p < 0.88]
        alert = f" *** {len(below_90)} legs < 0.88 ***" if below_90 else " [STRICT 90%+ OK]"
        
        print(f"\nStep {step_no:2d} ({status:10s}) | {len(legs)} legs | Avg: {avg_price:.2f} | Range: [{min_p:.2f} - {max_p:.2f}] | Payout: ${payout:.2f}{alert}")
        for idx, leg in enumerate(legs):
            t = leg.get('title') or leg.get('market_ticker') or leg.get('event_ticker') or leg.get('name')
            p = leg.get('price', leg.get('yes_price', leg.get('odds', 0)))
            side = leg.get('side', '')
            league = leg.get('league') or leg.get('category') or ''
            try:
                flag = " <--- BELOW 90%!" if float(p) < 0.88 else ""
            except:
                flag = ""
            print(f"    Leg {idx+1}: [{float(p):.2f}] ({side:3s}) {str(league):6s} | {str(t)}{flag}")
