import requests

headers = {'Accept': 'application/json'}
series_list = [
    'KXNHLGAME', 'KXNHLTEAMTOTAL', 'KXNHL1PTOTAL', 'KXNHLTOTAL',
    'KXNBAGAME', 'KXNBATOTAL', 'KXNCAAFGAME', 'KXNCAAFTOTAL',
    'KXMLSGAME', 'KXMLS1HTOTAL', 'KXMLSTOTAL', 'KXUFCFIGHT', 'KXUFCDISTANCE',
    'KXWTAMATCH', 'KXATPMATCH'
]

for s in series_list:
    try:
        r = requests.get(f'https://api.elections.kalshi.com/trade-api/v2/events?series_ticker={s}&status=open', headers=headers, timeout=6)
        if r.status_code == 200:
            events = r.json().get('events', [])
            tonight_events = [e for e in events if 'OCT31' in (e.get('event_ticker') or e.get('ticker') or '')]
            if tonight_events:
                print(f"\n{s}: {len(tonight_events)} open tonight events")
                for te in tonight_events:
                    et = te.get('event_ticker') or te.get('ticker')
                    title = te.get('title')
                    print(f"   {et} | {title}")
    except Exception as e:
        pass
