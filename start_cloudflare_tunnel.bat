@echo off
title Cloudflare Ingress Tunnel (shadowtradeai.com)
cd /d "C:\Users\Vill3\.cloudflared"
"C:\Program Files (x86)\cloudflared\cloudflared.exe" tunnel --config "C:\Users\Vill3\.cloudflared\config.yml" run 8c1db46a-20ea-4294-ab0d-be1673bb6fc4
pause
