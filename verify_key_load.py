import os, dotenv, requests
dotenv.load_dotenv('C:/Users/Vill3/Desktop/kalshi-ai-trader/.env', override=True)
k = os.environ.get('GEMINI_API_KEY')
print("Loaded GEMINI_API_KEY:", k[:12], "...")

url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent?key={k}"
payload = {"contents": [{"parts": [{"text": "Reply with 'GEMINI_CONNECTED'"}]}]}
r = requests.post(url, json=payload, timeout=5)
print("HTTP Status:", r.status_code)
print("Output:", r.text[:100])
