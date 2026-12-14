# Auto-reconnecting 24/7 SSH tunnel to qwen-7b-l4 (port 11436 -> 11434)
$ErrorActionPreference = "SilentlyContinue"
$ssh = "C:\WINDOWS\System32\OpenSSH\ssh.exe"
$key = "C:\Users\Vill3\.ssh\google_compute_engine"
$gcloud = "C:\Users\Vill3\AppData\Local\Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd"
$logFile = "C:\Users\Vill3\Desktop\kalshi-ai-trader\logs\qwen_tunnel.log"
$lastIp = "34.73.0.219"

while ($true) {
    $ip = (& $gcloud compute instances describe qwen-7b-l4 --zone=us-east1-c --project=gen-lang-client-0020468385 --format="get(networkInterfaces[0].accessConfigs[0].natIP)" 2>$null | Out-String).Trim()
    if ($ip -match '^\d+\.\d+\.\d+\.\d+$') { $lastIp = $ip }

    $ts = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    Add-Content -Path $logFile -Value "[$ts] Starting SSH tunnel to Vill3@$lastIp (11436->11434)..."

    $errOutput = & $ssh -N `
        -i $key `
        -L "127.0.0.1:11436:127.0.0.1:11434" `
        -o BatchMode=yes `
        -o ExitOnForwardFailure=yes `
        -o ServerAliveInterval=30 `
        -o ServerAliveCountMax=3 `
        -o ConnectTimeout=10 `
        -o StrictHostKeyChecking=accept-new `
        "Vill3@$lastIp" 2>&1

    $exitCode = $LASTEXITCODE
    $ts2 = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    $errMsg = ($errOutput | Out-String).Trim()
    Add-Content -Path $logFile -Value "[$ts2] Tunnel exited (code=$exitCode) $errMsg; reconnecting in 5s..."
    Start-Sleep -Seconds 5
}
