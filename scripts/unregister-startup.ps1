# Portfolio Nepse - Unregister Windows Tray & Startup Monitor
# Stops PortfolioNepseTray.exe (and any nepse_notifier.py child) and removes the PortfolioNepseTray scheduled task.
[CmdletBinding()]
param(
    [switch]$Silent = $false
)

$ErrorActionPreference = "Continue"
$TaskName = "PortfolioNepseTray"

function Write-Info([string]$Msg, [string]$Color = "Gray") {
    if (-not $Silent) {
        Write-Host $Msg -ForegroundColor $Color
    }
}

# 1. Stop running PortfolioNepseTray.exe processes
$trayProcs = Get-Process -Name "PortfolioNepseTray" -ErrorAction SilentlyContinue
if ($trayProcs) {
    foreach ($p in $trayProcs) {
        try {
            Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
            Write-Info "Stopped PortfolioNepseTray.exe (PID $($p.Id))." "Gray"
        } catch {}
    }
}

# 2. Stop any orphaned nepse_notifier.py Python processes
try {
    $notifierProcs = Get-CimInstance Win32_Process -Filter "Name LIKE 'python%'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and $_.CommandLine -like "*nepse_notifier.py*" }
    foreach ($np in $notifierProcs) {
        try {
            Stop-Process -Id $np.ProcessId -Force -ErrorAction SilentlyContinue
            Write-Info "Stopped nepse_notifier.py process (PID $($np.ProcessId))." "Gray"
        } catch {}
    }
} catch {}

# 3. Remove the PortfolioNepseTray scheduled task if registered
$existingTask = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($existingTask) {
    try {
        if ($existingTask.State -eq "Running") {
            Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        }
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction Stop
        Write-Info "[+] Removed scheduled task '$TaskName'." "Green"
    } catch {
        Write-Warning "Could not remove scheduled task '$TaskName': $_"
    }
} else {
    Write-Info "Scheduled task '$TaskName' is not currently registered." "DarkGray"
}
