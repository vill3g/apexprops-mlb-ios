import requests

for group in ['', '?groups=80', '?groups=81']:
    url = f'https://site.api.espn.com/apis/site/v2/sports/football/college-football/scoreboard{group}'
    r = requests.get(url, timeout=10)
    if r.status_code == 200:
        for e in r.json().get('events', []):
            name = e.get('name', '')
            if any(k in name.upper() for k in ['UTEP', 'NDSU', 'NORTH DAKOTA']):
                comp = e.get('competitions', [{}])[0]
                status = comp.get('status', {}).get('type', {}).get('detail', '')
                scores = [f"{c.get('team',{}).get('abbreviation')}: {c.get('score')}" for c in comp.get('competitors', [])]
                print(f"Group {group}: {name} | {status} | {scores}")
