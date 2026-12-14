import urllib.request
import json
import time

payload = {
    "model": "qwen3-vl-surveys:latest",
    "prompt": "Ready for Edge Lane",
    "stream": False,
    "keep_alive": -1,
    "options": {
        "num_predict": 5
    }
}
data = json.dumps(payload).encode("utf-8")
req = urllib.request.Request(
    "http://127.0.0.1:11435/api/generate",
    data=data,
    headers={"Content-Type": "application/json"}
)
t0 = time.time()
print("Warming Edge Lane (port 11435)...")
try:
    with urllib.request.urlopen(req, timeout=90) as resp:
        body = json.loads(resp.read().decode())
        print(f"Edge Lane READY in {time.time() - t0:.2f}s! Response: {body.get('response')[:60]}")
except Exception as e:
    print(f"Edge Lane error: {e}")
