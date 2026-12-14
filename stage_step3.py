import backend.sports_engine.ladder_manager as lm

legs_3 = [
    {
        "ticker": "KXNHLTEAMTOTAL-26OCT31CGYCOL-COL3",
        "event_ticker": "KXNHLTEAMTOTAL-26OCT31CGYCOL",
        "game_key": "26OCT31CGYCOL",
        "sport": "NHL",
        "team": "Colorado over 2.5",
        "side": "YES",
        "price": 0.83,
        "odds_pct": 83,
        "confidence": 82.1,
        "historical_hit_rate": 87.8,
        "prop_type": "Floor Totals",
        "priority_tier": 1,
        "line": "O/U 2.5 goals",
        "matchup": "Calgary Flames vs Colorado Avalanche",
        "start_time": "2026-10-31T21:30:00-04:00"
    },
    {
        "ticker": "KXUFCFIGHT-26OCT31REEGAL-REE",
        "event_ticker": "KXUFCFIGHT-26OCT31REEGAL",
        "game_key": "26OCT31REEGAL",
        "sport": "UFC",
        "team": "Zach Reese",
        "side": "YES",
        "price": 0.82,
        "odds_pct": 82,
        "confidence": 82.0,
        "historical_hit_rate": 78.5,
        "prop_type": "Heavy Moneyline",
        "priority_tier": 3,
        "line": "Moneyline",
        "matchup": "Zach Reese vs Mickey Gall",
        "start_time": "2026-10-31T22:00:00-04:00"
    },
    {
        "ticker": "KXUFCFIGHT-26OCT31SZALIS-SZA",
        "event_ticker": "KXUFCFIGHT-26OCT31SZALIS",
        "game_key": "26OCT31SZALIS",
        "sport": "UFC",
        "team": "Lucia Szabova",
        "side": "YES",
        "price": 0.75,
        "odds_pct": 75,
        "confidence": 75.0,
        "historical_hit_rate": 78.5,
        "prop_type": "Heavy Moneyline",
        "priority_tier": 3,
        "line": "Moneyline",
        "matchup": "Lucia Szabova vs Tainara Lisboa",
        "start_time": "2026-10-31T22:20:00-04:00"
    }
]

res = lm.LadderManager.save_step(
    challenge_id='lad_1793474618_43fb65',
    step_number=3,
    wager=15.83,
    combined_odds=0.5104,
    potential_payout=31.01,
    legs=legs_3,
    status='PENDING',
    start_time='2026-10-31T21:30:00-04:00'
)
print("Saved Step 3:", res)
