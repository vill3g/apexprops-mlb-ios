import urllib.request
import json
import sys

prompt = "Asset: BTC | Spot: $90000 | Strike: $89950 | Action?"
req_data = json.dumps({
    "model": "qwen-trader-14b",
    "prompt": prompt,
    "stream": False,
    "options": {"num_predict": 30}
}).encode()

print("Sending request to Ollama...")
req = urllib.request.Request("http://127.0.0.1:11434/api/generate", data=req_data, headers={"Content-Type": "application/json"})
try:
    with urllib.request.urlopen(req, timeout=90) as resp:
        data = json.loads(resp.read().decode())
        print("Response received:")
        print(data.get("response"))
except Exception as e:
    print(f"Error: {e}")
