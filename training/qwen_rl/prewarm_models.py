import urllib.request
import json
import time

def prewarm(model_name: str, context: int = 4096):
    payload = {
        "model": model_name,
        "prompt": "Hello",
        "stream": False,
        "keep_alive": -1,
        "options": {
            "num_ctx": context,
            "num_gpu": 99
        }
    }
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        "http://127.0.0.1:11434/api/generate",
        data=data,
        headers={"Content-Type": "application/json"}
    )
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            body = resp.read().decode("utf-8")
            elapsed = time.time() - t0
            print(f"[{model_name}] Prewarm OK ({elapsed:.2f}s): {body[:80]}...")
    except Exception as e:
        print(f"[{model_name}] Prewarm failed: {e}")

if __name__ == "__main__":
    print("Pre-warming models into VRAM...")
    prewarm("qwen3-vl-surveys:latest", 8192)
    prewarm("qwen-trader-14b", 4096)
