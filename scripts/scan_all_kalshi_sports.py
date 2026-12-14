import requests
import json

def scan_all_open_sports():
    print("Scanning Kalshi open events across all sports...")
    series_list = [
        "KXNBAGAME", "KXNHLGAME", "KXNFLGAME", "KXSOCGAME", "KXEPLGAME", 
        "KXSERIEAGAME", "KXLLIGAGAME", "KXUCLGAME", "KXCBBGAME", "KXCFBGAME",
        "KXTENNIS", "KXWTAGAME", "KXATPGAME"
    ]
    all_events = []
    for s in series_list:
        try:
            r = requests.get(f"https://api.elections.kalshi.com/trade-api/v2/events?series_ticker={s}&status=open", timeout=4)
            if r.status_code == 200:
                evs = r.json().get("events", [])
                for ev in evs:
                    all_events.append((s, ev))
        except Exception:
            pass

    print(f"Total open events found: {len(all_events)}")
    for s, ev in all_events:
        title = ev.get("title")
        sub = ev.get("sub_title")
        tk = ev.get("ticker") or ev.get("event_ticker")
        print(f"[{s}] {title} | {sub} | {tk}")

scan_all_open_sports()
