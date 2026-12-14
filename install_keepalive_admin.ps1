#Requires -RunAsAdministrator
$ErrorActionPreference = 'Stop'
$root = 'C:\Users\Vill3\Desktop\kalshi-ai-trader'

function Register-Keepalive($name, $bat) {
    $action   = New-ScheduledTaskAction -Execute $bat -WorkingDirectory $root
    $trigs    = @(
        (New-ScheduledTaskTrigger -AtStartup),
        (New-ScheduledTaskTrigger -AtLogOn -User 'Vill3'),
        (New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1))
    )
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -Hidden
    # S4U = runs at boot with no login and no stored password, as user Vill3
    $principal = New-ScheduledTaskPrincipal -UserId 'Vill3' -LogonType S4U -RunLevel Highest
    Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigs -Settings $settings -Principal $principal -Force | Out-Null
    Write-Host "Registered $name (boot + logon + every 1 min)"
}

Register-Keepalive 'KalshiTraderWatchdog'      "$root\run_watchdog_keepalive.bat"
Register-Keepalive 'KalshiCloudflaredTunnel'   "$root\run_cloudflared_keepalive.bat"

# Cloudflared Windows service: auto-restart on failure and auto-start
sc.exe failure Cloudflared reset= 86400 actions= restart/5000/restart/5000/restart/5000 | Out-Null
sc.exe config Cloudflared start= auto | Out-Null
Write-Host 'Cloudflared service recovery set (restart on failure)'

# Never sleep/hibernate while plugged in
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
powercfg /change monitor-timeout-ac 15
Write-Host 'Power: sleep/hibernate disabled on AC'

Get-ScheduledTask -TaskName KalshiTraderWatchdog,KalshiCloudflaredTunnel | Select-Object TaskName,State | Format-Table -AutoSize
Write-Host 'DONE'
