@echo off
rem Keepalive launcher: NO --restart flag, so it never kills a healthy running server.
rem server_watchdog.py holds a mutex; extra launches exit immediately.
cd /d "C:\Users\Vill3\Desktop\kalshi-ai-trader"
"C:\Users\Vill3\Desktop\kalshi-ai-trader\.venv\Scripts\python.exe" "C:\Users\Vill3\Desktop\kalshi-ai-trader\server_watchdog.py"
