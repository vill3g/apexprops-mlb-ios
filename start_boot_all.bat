@echo off
cd /d "C:\Users\Vill3\Desktop\kalshi-ai-trader"
:: Start server watchdog in background
start "" /B wscript.exe "C:\Users\Vill3\Desktop\kalshi-ai-trader\start_btc_server.vbs"
:: Start tunnel in background if not already running
timeout /t 3 /nobreak >nul
start "" /B cloudflared tunnel --config "C:\Users\Vill3\.cloudflared\config.yml" run shadowtrade
exit
