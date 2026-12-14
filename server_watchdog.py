"""
BTC 15M Kalshi AI Trader - Auto-Restarting Watchdog Supervisor
Monitors the FastAPI / Uvicorn server process and automatically restarts it
with backoff if it ever crashes, exits, or fails.
"""

import os
import sys
import time
import subprocess
import logging
from logging.handlers import RotatingFileHandler

APP_DIR = os.environ.get("APP_DIR", os.path.dirname(os.path.abspath(__file__)))
venv_python = os.path.join(APP_DIR, ".venv", "Scripts", "python.exe")
if os.path.exists(venv_python):
    PYTHON_EXE = venv_python
elif sys.executable.lower().endswith("pythonw.exe"):
    cand = sys.executable[:-9] + "python.exe"
    PYTHON_EXE = cand if os.path.exists(cand) else sys.executable
else:
    PYTHON_EXE = sys.executable

LOG_FILE = os.path.join(APP_DIR, "server_watchdog.log")

# Rotating log handler retains up to ~1.6 GB (100 MB x 16 files) so multi-day crypto & sports audit logs are preserved
log_handlers = [RotatingFileHandler(LOG_FILE, maxBytes=100 * 1024 * 1024, backupCount=15, encoding="utf-8")]
if sys.stdout is not None:
    log_handlers.append(logging.StreamHandler(sys.stdout))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=log_handlers
)
logging.raiseExceptions = False
logger = logging.getLogger("Watchdog")


def run_sports_bridge():
    bridge_dir = os.path.abspath(os.path.join(APP_DIR, '..', '..', '.gemini', 'antigravity', 'scratch', 'apexprops-mlb-ios'))
    if not os.path.exists(bridge_dir):
        logger.warning(f"[Watchdog] Sports bridge directory not found: {bridge_dir}")
        return None

    cmd = [
        PYTHON_EXE,
        "-m", "uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8057"
    ]
    
    flags = 0
    if sys.platform == "win32":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

    sub_env = os.environ.copy()
    sub_env["PYTHONIOENCODING"] = "utf-8"
    sub_env["PYTHONUTF8"] = "1"
    sub_env["PYTHONUNBUFFERED"] = "1"
    sub_env["PYTHONFAULTHANDLER"] = "1"
    sub_env["IN_PROCESS_WORKER"] = "0"

    logger.info("Starting Sports Bridge Server process: %s", " ".join(cmd))
    proc = subprocess.Popen(
        cmd,
        cwd=bridge_dir,
        env=sub_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
        bufsize=1,
        creationflags=flags,
        close_fds=True
    )
    return proc

def _sports_bridge_monitor():
    restart_count = 0
    while True:
        start_time = time.time()
        try:
            if _check_http_health(8057):
                logger.info('[Watchdog] Existing Sports Bridge on port 8057 is healthy. Monitoring...')
                consecutive_fails = 0
                while True:
                    time.sleep(20.0)
                    if _check_http_health(8057):
                        consecutive_fails = 0
                    else:
                        consecutive_fails += 1
                        logger.warning(f'[Watchdog] Port 8057 health check FAILED ({consecutive_fails}/3)')
                        if consecutive_fails >= 3:
                            logger.error('[Watchdog] Port 8057 failed 3 consecutive health checks. Terminating and respawning...')
                            _kill_port_owner(8057)
                            break
                continue

            proc = run_sports_bridge()
            if not proc:
                logger.error("[Watchdog] Failed to start sports bridge. Retrying in 60s...")
                time.sleep(60)
                continue
                
            try:
                while True:
                    line = proc.stdout.readline()
                    if line:
                        line_str = line.strip()
                        if line_str:
                            logger.info("[SportsBridge] %s", line_str)
                    elif proc.poll() is not None:
                        break
                    else:
                        time.sleep(0.02)
            except Exception as stream_err:
                logger.warning(f"[Watchdog] SportsBridge stream error: {stream_err}")

            proc.wait()
            exit_code = proc.returncode
            uptime = round(time.time() - start_time, 1)

            logger.warning(
                f"[Watchdog] Sports bridge terminated with exit code {exit_code} (Uptime: {uptime}s)."
            )

            if uptime > 60:
                restart_count = 0

            restart_count += 1
            backoff_delay = min(2.0 * (1.5 ** (min(restart_count, 15) - 1)), 60.0)
            logger.info(f"[Watchdog] Automatically restarting sports bridge in {backoff_delay:.1f} seconds... (Attempt #{restart_count})")
            time.sleep(backoff_delay)

        except Exception as e:
            logger.error(f"[Watchdog] Sports bridge supervisor error: {e}")
            time.sleep(3)


def _check_qwen_health(timeout: float = 3.0) -> bool:
    """Return True if the local Qwen tunnel on 127.0.0.1:11435 responds HTTP 200 on /api/tags."""
    try:
        import urllib.request
        req = urllib.request.Request("http://127.0.0.1:11435/api/tags")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def _qwen_l4_monitor():
    """Ensure GCP VM qwen-7b-l4 is RUNNING, its model server is up, and the 11435 SSH tunnel stays connected."""
    gcloud_bin = r"C:\Users\Vill3\AppData\Local\Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd"
    if not os.path.exists(gcloud_bin):
        gcloud_bin = "gcloud"
    ssh_bin = r"C:\WINDOWS\System32\OpenSSH\ssh.exe"
    if not os.path.exists(ssh_bin):
        ssh_bin = "ssh"
    ssh_key = r"C:\Users\Vill3\.ssh\google_compute_engine"
    vm_name = "qwen-7b-l4"
    vm_zone = "us-east1-c"
    vm_project = "gen-lang-client-0020468385"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if sys.platform == "win32" else 0
    last_ip = ""

    def _describe_vm():
        r = subprocess.run(
            [
                gcloud_bin, "compute", "instances", "describe", vm_name,
                f"--zone={vm_zone}", f"--project={vm_project}",
                "--format=value(status,networkInterfaces[0].accessConfigs[0].natIP)",
            ],
            capture_output=True, text=True, timeout=25, creationflags=flags,
        )
        parts = (r.stdout or "").strip().split()
        status = parts[0].upper() if parts else "UNKNOWN"
        ip = parts[1] if len(parts) > 1 else ""
        return status, ip

    restart_count = 0
    while True:
        try:
            if _check_qwen_health(timeout=2.5):
                logger.info("[QwenL4] Existing tunnel on 127.0.0.1:11435 is healthy. Monitoring...")
                fails = 0
                while True:
                    time.sleep(20.0)
                    if _check_qwen_health(timeout=3.0):
                        fails = 0
                    else:
                        fails += 1
                        logger.warning(f"[QwenL4] Port 11435 health check FAILED ({fails}/2)")
                        if fails >= 2:
                            break
                continue

            status, ip = _describe_vm()
            if status != "RUNNING":
                logger.info(f"[QwenL4] VM {vm_name} status is {status}. Starting GCP instance...")
                subprocess.run(
                    [gcloud_bin, "compute", "instances", "start", vm_name, f"--zone={vm_zone}", f"--project={vm_project}"],
                    capture_output=True, text=True, timeout=180, creationflags=flags,
                )
                for _ in range(12):
                    status, ip = _describe_vm()
                    if status == "RUNNING" and ip:
                        break
                    time.sleep(3.0)

            if ip:
                last_ip = ip
            target_ip = ip or last_ip
            if not target_ip:
                logger.warning("[QwenL4] Could not resolve external IP for qwen-7b-l4; retrying in 15s...")
                time.sleep(15.0)
                continue

            # Ensure remote Ollama service is running on the VM before opening tunnel
            try:
                subprocess.run(
                    [
                        ssh_bin, "-i", ssh_key, "-o", "BatchMode=yes",
                        "-o", "ConnectTimeout=10", "-o", "StrictHostKeyChecking=accept-new",
                        f"Vill3@{target_ip}",
                        "curl -sf -m 2 http://127.0.0.1:11435/api/tags >/dev/null || sudo systemctl start ollama.service",
                    ],
                    capture_output=True, text=True, timeout=20, creationflags=flags,
                )
            except Exception as svc_err:
                logger.warning(f"[QwenL4] Remote service check warning: {svc_err}")

            cmd = [
                ssh_bin, "-N", "-i", ssh_key,
                "-L", "127.0.0.1:11435:127.0.0.1:11435",
                "-o", "BatchMode=yes",
                "-o", "ExitOnForwardFailure=yes",
                "-o", "ServerAliveInterval=30",
                "-o", "ServerAliveCountMax=3",
                "-o", "ConnectTimeout=10",
                "-o", "StrictHostKeyChecking=accept-new",
                f"Vill3@{target_ip}",
            ]
            logger.info(f"[QwenL4] Starting SSH tunnel to Vill3@{target_ip} (127.0.0.1:11435 -> 11435)...")
            proc = subprocess.Popen(
                cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace",
                creationflags=flags, close_fds=True,
            )

            ready = False
            for _ in range(15):
                if proc.poll() is not None:
                    break
                if _check_qwen_health(timeout=2.0):
                    ready = True
                    break
                time.sleep(1.0)

            if ready:
                restart_count = 0
                logger.info("[QwenL4] qwen-7b-l4 is READY on http://127.0.0.1:11435")

            consec_fails = 0
            while proc.poll() is None:
                time.sleep(20.0)
                if _check_qwen_health(timeout=3.0):
                    consec_fails = 0
                else:
                    consec_fails += 1
                    logger.warning(f"[QwenL4] Health check FAILED ({consec_fails}/3)")
                    if consec_fails >= 3:
                        logger.error("[QwenL4] Tunnel unresponsive; restarting SSH tunnel...")
                        try:
                            proc.terminate()
                        except Exception:
                            pass
                        break

            err_txt = ""
            try:
                err_txt = (proc.stderr.read() or "").strip() if proc.stderr else ""
            except Exception:
                pass
            proc.wait()
            restart_count += 1
            delay = min(5.0 * (1.5 ** (min(restart_count, 8) - 1)), 60.0)
            logger.warning(f"[QwenL4] Tunnel exited (code={proc.returncode}) {err_txt}; reconnecting in {delay:.1f}s...")
            time.sleep(delay)
        except Exception as e:
            logger.error(f"[QwenL4] Monitor error: {e}")
            time.sleep(10.0)

def run_server():
    cmd = [
        PYTHON_EXE,
        "-m", "uvicorn", "backend.main:app",
        "--host", "0.0.0.0",
        "--port", str(APP_PORT),
        "--no-access-log"
    ]
    if os.path.exists(os.path.join(APP_DIR, "key.pem")) and os.path.exists(os.path.join(APP_DIR, "cert.pem")):
        cmd.extend([
            "--ssl-keyfile", os.path.join(APP_DIR, "key.pem"),
            "--ssl-certfile", os.path.join(APP_DIR, "cert.pem")
        ])
    
    flags = 0
    if sys.platform == "win32":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

    sub_env = os.environ.copy()
    sub_env["PYTHONIOENCODING"] = "utf-8"
    sub_env["PYTHONUTF8"] = "1"
    sub_env["PYTHONUNBUFFERED"] = "1"
    sub_env["PYTHONFAULTHANDLER"] = "1"
    sub_env["IN_PROCESS_WORKER"] = "1"

    logger.info("Starting BTC 15M Server process: %s", " ".join(cmd))
    proc = subprocess.Popen(
        cmd,
        cwd=APP_DIR,
        env=sub_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
        bufsize=1,
        creationflags=flags,
        close_fds=True
    )
    return proc

NGROK_DOMAIN = os.environ.get("NGROK_DOMAIN", "moneyprinter.ngrok.app")
APP_PORT = 8058  # keep in sync with PORT in launch_desktop.py


import psutil

def ensure_tunnels():
    import psutil, subprocess
    domains = [
        (NGROK_DOMAIN, APP_PORT),
        ("mlb-predictz.ngrok.app", 8057)
    ]
    for domain, port in domains:
        ok = False
        try:
            for p in psutil.process_iter(['pid', 'name', 'cmdline']):
                if p.info['name'] == 'ngrok.exe':
                    cmdline = ' '.join(p.info['cmdline'] or [])
                    if domain in cmdline:
                        if f" {port} " in f" {cmdline} " or f":{port} " in f" {cmdline} " or f":{port}" in f" {cmdline}":
                            ok = True
                        else:
                            subprocess.call(["taskkill", "/F", "/PID", str(p.info['pid'])], creationflags=0x08000000)
        except:
            pass
        if not ok:
            logger.info(f"[Watchdog] Starting ngrok tunnel {domain} -> port {port}...")
            ngrok_bin = r"C:\Users\Vill3\AppData\Local\ngrok\ngrok.exe" if os.path.exists(r"C:\Users\Vill3\AppData\Local\ngrok\ngrok.exe") else "ngrok"
            subprocess.Popen([ngrok_bin, "http", "127.0.0.1:" + str(port), f"--url={domain}"], creationflags=0x08000000, close_fds=True)

def _ngrok_monitor():
    # Legacy ngrok monitor disabled - Tunnels are managed by Cloudflare tunnel worker
    while True:
        time.sleep(3600)


import atexit
import signal

_watchdog_mutex = None

def _release_watchdog_lock():
    global _watchdog_mutex
    if _watchdog_mutex and sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.kernel32.CloseHandle(_watchdog_mutex)
            _watchdog_mutex = None
        except Exception as e:
            logger.debug(f"[Watchdog] Error releasing mutex handle: {e}")

atexit.register(_release_watchdog_lock)

def _is_another_watchdog_running():
    import psutil
    current_pid = os.getpid()
    parent_pid = os.getppid()
    for p in psutil.process_iter(['pid', 'name', 'cmdline']):
        try:
            if p.info['pid'] in (current_pid, parent_pid):
                continue
            pname = str(p.info.get('name') or '').lower()
            if not pname.startswith('python'):
                continue
            cmdline = p.info.get('cmdline') or []
            if len(cmdline) >= 2 and os.path.basename(cmdline[1]).lower() == 'server_watchdog.py':
                return True
        except Exception:
            pass
    return False

def _acquire_watchdog_lock():
    global _watchdog_mutex
    if sys.platform != "win32":
        return not _is_another_watchdog_running()
    
    import ctypes
    mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "KalshiAITraderWatchdogLock")
    if ctypes.windll.kernel32.GetLastError() == 183: # ERROR_ALREADY_EXISTS
        ctypes.windll.kernel32.CloseHandle(mutex)
        return None
        
    _watchdog_mutex = mutex
    return mutex

def _terminate_conflicting_watchdogs():
    """If another watchdog or legacy instance is running, allow graceful takeover if requested."""
    import psutil
    current_pid = os.getpid()
    parent_pid = os.getppid()
    targets = ["server_watchdog.py", "launch_desktop.py", "backend/worker.py", "backend\\worker.py", "backend.main:app"]
    for p in psutil.process_iter(['pid', 'name', 'cmdline']):
        try:
            if p.info['pid'] in (current_pid, parent_pid):
                continue
            pname = str(p.info.get('name') or '').lower()
            if not pname.startswith('python'):
                continue
            cmdline = ' '.join(p.info['cmdline'] or [])
            if any(t in cmdline for t in targets):
                logger.warning(f"[Watchdog] Graceful restart: Terminating existing process {cmdline[:60]} (PID {p.info['pid']})...")
                if sys.platform == "win32":
                    subprocess.call(["taskkill", "/F", "/T", "/PID", str(p.info['pid'])], creationflags=0x08000000)
                else:
                    p.kill()
        except Exception:
            pass


def _check_http_health(port: int = 8058, timeout: float = 10.0) -> bool:
    """True if port responds to HTTP/HTTPS GET /api/health with status < 500."""
    import urllib.request, ssl
    use_ssl = os.path.exists(os.path.join(APP_DIR, "key.pem")) and os.path.exists(os.path.join(APP_DIR, "cert.pem"))
    schemes = [("https", ssl._create_unverified_context())] if use_ssl else [("http", None)]
    schemes.append(("http" if use_ssl else "https", None if use_ssl else ssl._create_unverified_context()))
    for s_name, s_ctx in schemes:
        try:
            req = urllib.request.Request(f"{s_name}://127.0.0.1:{port}/api/health", headers={"User-Agent": "WatchdogHealthCheck"})
            with urllib.request.urlopen(req, timeout=timeout, context=s_ctx) as resp:
                if resp.status < 500:
                    return True
        except Exception:
            pass
    return False

def _kill_port_owner(port: int = 8058):
    """Kills any process currently listening on or holding the target port."""
    import psutil
    try:
        for conn in psutil.net_connections(kind="inet"):
            if conn.laddr and conn.laddr.port == port and conn.status == psutil.CONN_LISTEN:
                pid = conn.pid
                if pid and pid != os.getpid():
                    logger.warning(f"[Watchdog] Killing orphan process PID {pid} holding port {port}...")
                    if sys.platform == "win32":
                        subprocess.call(["taskkill", "/F", "/T", "/PID", str(pid)], creationflags=0x08000000)
                    else:
                        psutil.Process(pid).kill()
    except Exception as e:
        logger.debug(f"[Watchdog] Error clearing port {port}: {e}")

def main():
    if "--restart" in sys.argv or "--force" in sys.argv or os.environ.get("WATCHDOG_RESTART") == "1":
        logger.info("[Watchdog] Restart requested. Terminating conflicting watchdogs for graceful restart...")
        _terminate_conflicting_watchdogs()
        time.sleep(1.0)

    lock_socket = _acquire_watchdog_lock()
    if lock_socket is None:
        logger.info("[Watchdog] Another server_watchdog instance is already active. Exiting duplicate process cleanly.")
        return 0

    def _sig_handler(sig, frame):
        logger.info(f"[Watchdog] Received signal {sig}. Exiting gracefully...")
        _release_watchdog_lock()
        sys.exit(0)

    try:
        signal.signal(signal.SIGINT, _sig_handler)
        signal.signal(signal.SIGTERM, _sig_handler)
    except Exception:
        pass

    logger.info("==================================================")
    logger.info("  BTC 15M WATCHDOG SUPERVISOR INITIATED")
    logger.info("  Auto-Reboot on Crash Enabled")
    logger.info("==================================================")

    # Start Cloudflare Tunnel Worker in background for free remote access
    import threading
    try:
        from remote_tunnel import start_tunnel_in_background
        start_tunnel_in_background()
        logger.info("[Watchdog] Cloudflare Tunnel Worker started successfully.")
    except Exception as e:
        logger.error(f"[Watchdog] Failed to start Cloudflare Tunnel Worker: {e}")
    threading.Thread(target=_sports_bridge_monitor, daemon=True, name="SportsBridgeMonitor").start()
    # Qwen L4 monitor disabled per user request (COUNCIL_MODE=GEMINI_ONLY)
    # threading.Thread(target=_qwen_l4_monitor, daemon=True, name="QwenL4Monitor").start()

    restart_count = 0

    while True:
        start_time = time.time()
        try:
            if _check_http_health(APP_PORT):
                logger.info(f'[Watchdog] Existing server on port {APP_PORT} is healthy. Monitoring...')
                consecutive_fails = 0
                while True:
                    time.sleep(20.0)
                    if _check_http_health(APP_PORT, timeout=10.0):
                        consecutive_fails = 0
                    else:
                        consecutive_fails += 1
                        logger.warning(f'[Watchdog] Port {APP_PORT} health check FAILED ({consecutive_fails}/10)')
                        if consecutive_fails >= 10:
                            logger.error(f'[Watchdog] Port {APP_PORT} failed 10 consecutive health checks. Terminating and respawning...')
                            _kill_port_owner(APP_PORT)
                            break
                continue

            proc = run_server()
            
            last_health_check = time.time()
            consecutive_health_fails = 0
            HEALTH_STARTUP_GRACE_SEC = 180.0  # Allow server 180s to load weights & connect WS
            try:
                def _stream_drainer(pipe):
                    try:
                        for line in iter(pipe.readline, ""):
                            line_str = line.strip()
                            if line_str:
                                logger.info("[Server] %s", line_str)
                    except Exception as s_err:
                        logger.warning(f"[Watchdog] Stream error: {s_err}")
                    finally:
                        try:
                            pipe.close()
                        except Exception:
                            pass

                t_drain = threading.Thread(target=_stream_drainer, args=(proc.stdout,), daemon=True, name="ServerStdoutDrainer")
                t_drain.start()

                while proc.poll() is None:
                    time.sleep(1.0)
                    now_ts = time.time()
                    if (now_ts - last_health_check) >= 20.0:
                        last_health_check = now_ts
                        elapsed_uptime = now_ts - start_time
                        if elapsed_uptime > HEALTH_STARTUP_GRACE_SEC:
                            healthy = _check_http_health(APP_PORT, timeout=10.0)
                            if healthy:
                                consecutive_health_fails = 0
                            else:
                                consecutive_health_fails += 1
                                logger.warning(f"[Watchdog] Port {APP_PORT} health check FAILED ({consecutive_health_fails}/10)")
                                if consecutive_health_fails >= 10:
                                    logger.error(f"[Watchdog] Port {APP_PORT} unresponsive for >200s! Killing frozen process tree & respawning...")
                                    try:
                                        if sys.platform == "win32":
                                            subprocess.call(["taskkill", "/F", "/T", "/PID", str(proc.pid)], creationflags=0x08000000)
                                        else:
                                            proc.kill()
                                    except Exception:
                                        pass
                                    _kill_port_owner(APP_PORT)
                                    break
            except Exception as stream_err:
                logger.debug(f"[Watchdog] Server supervisor loop error: {stream_err}")

            proc.wait()
            exit_code = proc.returncode
            uptime = round(time.time() - start_time, 1)

            logger.warning(
                f"[Watchdog] Server process terminated with exit code {exit_code} (Uptime: {uptime}s)."
            )

            if uptime > 60:
                restart_count = 0

            restart_count += 1
            backoff_delay = min(2.0 * (1.5 ** (min(restart_count, 15) - 1)), 60.0)
            logger.info(f"[Watchdog] Automatically restarting server in {backoff_delay:.1f} seconds... (Attempt #{restart_count})")
            time.sleep(backoff_delay)

        except Exception as e:
            logger.error(f"[Watchdog] Supervisor error: {e}")
            time.sleep(3)

if __name__ == "__main__":
    main()
