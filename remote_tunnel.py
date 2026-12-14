import os
import sys
import time
import logging
import qrcode
import threading
import subprocess
import re
from urllib.parse import quote

logger = logging.getLogger(__name__)

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
except ImportError:
    pass

DESKTOP_DIR = os.path.join(os.path.expanduser("~"), "Desktop")
URL_FILE = os.path.join(DESKTOP_DIR, "REMOTE_ACCESS_URL.txt")
TOKEN_FILE = os.path.join(os.path.dirname(__file__), ".local_token")

CURRENT_TRADER_URL = None
CURRENT_APEX_URL = None

def get_auth_token() -> str:
    token = os.environ.get("APP_API_TOKEN", "").strip()
    if token:
        return token
    if os.path.exists(TOKEN_FILE):
        try:
            with open(TOKEN_FILE, "r", encoding="utf-8") as f:
                return f.read().strip()
        except Exception:
            pass
    return ""

def update_desktop_files():
    try:
        global CURRENT_TRADER_URL, CURRENT_APEX_URL
        token = get_auth_token()
        trader_url = CURRENT_TRADER_URL or "Starting..."
        apex_url = CURRENT_APEX_URL or "Starting..."
        
        full_trader_url = trader_url
        if token and "trycloudflare.com" in trader_url:
            full_trader_url += f"/?token={quote(token)}"

        # 1. Update Kalshi Phone Link shortcut
        shortcut_trader = os.path.join(DESKTOP_DIR, "Remote AI Trader (Phone Link).url")
        with open(shortcut_trader, "w", encoding="utf-8") as f:
            f.write("[InternetShortcut]\n")
            f.write(f"URL={full_trader_url}\n")
            f.write("IconIndex=0\n")

        # 2. Update Sport Predictions App shortcut
        shortcut_apex = os.path.join(DESKTOP_DIR, "Sport Predictions (Phone Link).url")
        with open(shortcut_apex, "w", encoding="utf-8") as f:
            f.write("[InternetShortcut]\n")
            f.write(f"URL={apex_url}\n")
            f.write("IconIndex=0\n")

        # 3. Update QR code
        qr = qrcode.QRCode(version=1, box_size=10, border=4)
        qr.add_data(full_trader_url)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white")
        img.save(os.path.join(DESKTOP_DIR, "REMOTE_ACCESS_QR.png"))

        # 4. Update Desktop text document
        with open(URL_FILE, "w", encoding="utf-8") as f:
            f.write("===================================================================\n")
            f.write("   KALSHI AI TRADER & SPORT PREDICTIONS - REMOTE ACCESS (CLOUDFLARE)\n")
            f.write("===================================================================\n\n")
            f.write("Broadcasting via secure, encrypted Cloudflare HTTPS tunnels (100% Free).\n\n")
            f.write("1. KALSHI AI TRADER (Port 8058):\n")
            f.write(f"   Phone Master Link: {full_trader_url}\n")
            f.write(f"   Public Copilot Link: {trader_url}/login.html\n\n")
            f.write("2. SPORT PREDICTIONS APP / APEXPROPS (Port 8057):\n")
            f.write(f"   Public Link: {apex_url}\n\n")
            f.write("===================================================================\n")
            
        logger.info("[RemoteTunnel] *** Desktop shortcuts & QR updated successfully. ***")
    except Exception as e:
        logger.error(f"[RemoteTunnel] Failed updating desktop files: {e}")

def run_tunnel_for_port(port: int, name: str):
    """Monitors and runs a cloudflared tunnel for a specific local port."""
    global CURRENT_TRADER_URL, CURRENT_APEX_URL
    cloudflared_bin = "cloudflared"
    cmd = [cloudflared_bin, "tunnel", "--url", f"http://127.0.0.1:{port}"]
    flags = 0x08000000 if sys.platform == "win32" else 0
    
    while True:
        try:
            logger.info(f"[RemoteTunnel] Starting cloudflared tunnel for {name} (Port {port})...")
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                creationflags=flags
            )
            
            for line in proc.stdout:
                line_str = line.strip()
                m = re.search(r'https://[a-zA-Z0-9-]+\.trycloudflare\.com', line_str)
                if m:
                    url = m.group(0)
                    if port == 8058:
                        CURRENT_TRADER_URL = url
                        logger.info(f"[RemoteTunnel] *** {name} Live URL: {url} ***")
                    elif port == 8057:
                        CURRENT_APEX_URL = url
                        logger.info(f"[RemoteTunnel] *** {name} Live URL: {url} ***")
                    update_desktop_files()
            
            proc.wait()
            logger.warning(f"[RemoteTunnel] {name} tunnel exited (code {proc.returncode}). Restarting in 5s...")
            time.sleep(5)
        except Exception as e:
            logger.error(f"[RemoteTunnel] {name} tunnel error: {e}. Retrying in 10s...")
            time.sleep(10)

def run_named_shadowtrade_tunnel():
    """Runs the permanent named Cloudflare tunnel 'shadowtrade' for shadowtradeai.com."""
    cmd = ["cloudflared", "tunnel", "--config", r"C:\Users\Vill3\.cloudflared\config.yml", "run", "shadowtrade"]
    flags = 0x08000000 if sys.platform == "win32" else 0
    while True:
        try:
            logger.info("[RemoteTunnel] Starting permanent Cloudflare named tunnel 'shadowtrade'...")
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                creationflags=flags
            )
            for line in proc.stdout:
                line_str = line.strip()
                if line_str:
                    logger.debug(f"[CloudflaredNamed] {line_str}")
            proc.wait()
            logger.warning(f"[RemoteTunnel] Named tunnel exited (code {proc.returncode}). Respawning in 5s...")
            time.sleep(5)
        except Exception as e:
            logger.error(f"[RemoteTunnel] Named tunnel error: {e}. Retrying in 10s...")
            time.sleep(10)

def _is_cloudflared_service_running() -> bool:
    """Return True if the Windows 'Cloudflared' service is already running."""
    if sys.platform != "win32":
        return False
    try:
        res = subprocess.run(
            ["sc", "query", "Cloudflared"],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=0x08000000,
        )
        return "RUNNING" in (res.stdout or "").upper()
    except Exception:
        return False

def start_tunnel_in_background():
    """Launches permanent named tunnel (shadowtradeai.com) unless Windows service Cloudflared is already running."""
    if _is_cloudflared_service_running():
        logger.info("[RemoteTunnel] Windows service 'Cloudflared' is already RUNNING; skipping duplicate cloudflared process.")
        return None
    t_named = threading.Thread(target=run_named_shadowtrade_tunnel, daemon=True, name="CFTunnelNamed")
    t_named.start()
    return t_named

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    t_named = start_tunnel_in_background()
    while True:
        time.sleep(3600)
