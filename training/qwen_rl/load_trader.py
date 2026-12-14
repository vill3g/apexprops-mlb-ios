import urllib.request
import json
import time

payload = {
    "model": "qwen-trader-14b:latest",
    "prompt": "Hello",
    "stream": False,
    "keep_alive": -1
}

data = json.dumps(payload).encode("utf-8")
req = urllib.request.Request(
    "http://127.0.0.1:11434/api/generate",
    data=data,
    headers={"Content-Type": "application/json"}
)

t0 = time.time()
print("Sending request for qwen-trader-14b:latest...")
try:
    with urllib.request.urlopen(req, timeout=60) as resp:
        res = json.loads(resp.read().decode("utf-8"))
        print(f"Loaded successfully in {time.time() - t0:.2f}s! Response: {res.get('response')[:60]}")
except Exception as e:
    print(f"Error loading qwen-trader-14b: {e}")
