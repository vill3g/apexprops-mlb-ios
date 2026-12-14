import urllib.request
import json
import time

def warm(port: int, lane: str):
    print(f"[{lane}] Warming qwen3-vl-surveys on port {port}...")
    payload = {
        "model": "qwen3-vl-surveys:latest",
        "prompt": f"Ready for {lane}",
        "stream": False,
        "keep_alive": -1,
        "options": {
            "num_predict": 5
        }
    }
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/generate",
        data=data,
        headers={"Content-Type": "application/json"}
    )
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            body = json.loads(resp.read().decode())
            print(f"[{lane}] Port {port} READY in {time.time() - t0:.2f}s! ({body.get('response')[:40]}...)")
    except Exception as e:
        print(f"[{lane}] Port {port} error: {e}")

if __name__ == "__main__":
    warm(11434, "Chrome Lane")
    warm(11435, "Edge Lane")
