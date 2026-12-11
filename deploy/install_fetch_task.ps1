# The morning refresh: a Windows Scheduled Task that fetches the last 40 days of POS bill lines and the petty-cash vouchers from the ERP
# into the warehouse every day at 07:00 (scripts\erp_daily_fetch.py). FETCH ONLY - it never starts a reconciliation (CLAUDE.md 6.51).
# Runs as SYSTEM: no Windows password is needed or stored, the ERP / database secrets are machine-encrypted (decryptable on this server
# by any account) and the fetch needs no NAS access. Run once, as Administrator.   -Time / -Days change the schedule; -Remove deletes it.
param([string]$Time = '07:00', [int]$Days = 40, [switch]$Remove)
$name = 'MOP-ERP-Daily-Fetch'
if ($Remove) { Unregister-ScheduledTask -TaskName $name -Confirm:$false; Write-Host "Removed $name"; return }
$root = Split-Path $PSScriptRoot -Parent
$action = New-ScheduledTaskAction -Execute 'powershell.exe' -WorkingDirectory $root `
    -Argument ('-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{0}" "{1}" --days {2}' -f (Join-Path $PSScriptRoot 'run_in_app_env.ps1'), (Join-Path $root 'scripts\erp_daily_fetch.py'), $Days)
$trigger = New-ScheduledTaskTrigger -Daily -At $Time
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Hours 4) -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
Write-Host "Registered '$name': every day at $Time, last $Days days ending yesterday, as SYSTEM. Log: logs\erp_daily_fetch_<date>.log, status: logs\erp_daily_fetch_status.json"
Write-Host "Run now: Start-ScheduledTask -TaskName $name      Remove: powershell -File deploy\install_fetch_task.ps1 -Remove"
