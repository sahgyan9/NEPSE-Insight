# Portfolio Nepse - Register Mon-Fri Windows Tray & Background Monitor
# Registers a user-level Scheduled Task (no Administrator elevation required)
# to run PortfolioNepseTray.exe on Mon-Fri at StartTime and at user logon.
[CmdletBinding()]
param(
    [switch]$Uninstall = $false,
    [switch]$DryRun = $false,
    [switch]$StartNow = $false,
    [string]$StartTime = "10:45"
)

$ErrorActionPreference = "Stop"

$ScriptDir = if ($PSScriptRoot) { $PSScriptRoot } else { Split-Path -Parent $MyInvocation.MyCommand.Path }
$ProjectRoot = Split-Path -Parent $ScriptDir
$TaskName = "PortfolioNepseTray"
$UnregisterScript = Join-Path $ScriptDir "unregister-startup.ps1"

if ($Uninstall) {
    if ($DryRun) {
        Write-Host "[DryRun] Would stop PortfolioNepseTray.exe / nepse_notifier.py and unregister scheduled task '$TaskName'." -ForegroundColor Yellow
        exit 0
    }
    if (Test-Path $UnregisterScript) {
        & $UnregisterScript
        exit $LASTEXITCODE
    }
    $existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($existing) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "[+] Removed scheduled task '$TaskName'." -ForegroundColor Green
    } else {
        Write-Host "Scheduled task '$TaskName' is not registered." -ForegroundColor Gray
    }
    exit 0
}

# Validate StartTime format (HH:mm or H:mm)
try {
    $parsedTime = [datetime]::ParseExact(
        $StartTime.Trim(),
        [string[]]@("H:mm", "HH:mm"),
        [System.Globalization.CultureInfo]::InvariantCulture,
        [System.Globalization.DateTimeStyles]::None
    )
    $NormalizedTime = $parsedTime.ToString("HH:mm")
} catch {
    throw "Invalid -StartTime '$StartTime'. Expected 24-hour HH:mm format (e.g. '10:45')."
}

$TrayExe = Join-Path $ScriptDir "PortfolioNepseTray.exe"
$PythonwExe = Join-Path $ProjectRoot ".venv\Scripts\pythonw.exe"
$PythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$NotifierPy = Join-Path $ProjectRoot "tools\nepse_notifier.py"

if (Test-Path $TrayExe) {
    $ActionExecute = $TrayExe
    $ActionArgs = ""
    $ActionKind = "TrayExe"
} elseif (Test-Path $PythonwExe) {
    $ActionExecute = $PythonwExe
    $ActionArgs = "`"$NotifierPy`" --daemon"
    $ActionKind = "PythonwFallback"
} else {
    $ActionExecute = "powershell.exe"
    $ActionArgs = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command `"& '$PythonExe' '$NotifierPy' --daemon`""
    $ActionKind = "PowerShellHiddenPythonFallback"
}

$CurrentUser = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name

$Action = if ([string]::IsNullOrWhiteSpace($ActionArgs)) {
    New-ScheduledTaskAction -Execute $ActionExecute -WorkingDirectory $ProjectRoot
} else {
    New-ScheduledTaskAction -Execute $ActionExecute -Argument $ActionArgs -WorkingDirectory $ProjectRoot
}

$WeeklyTrigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday, Tuesday, Wednesday, Thursday, Friday -At $NormalizedTime
$LogonTrigger = New-ScheduledTaskTrigger -AtLogOn -User $CurrentUser

$Settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -MultipleInstances IgnoreNew

$Settings.DisallowStartIfOnBatteries = $false
$Settings.StopIfGoingOnBatteries = $false
$Settings.StartWhenAvailable = $true

$Principal = New-ScheduledTaskPrincipal -UserId $CurrentUser -LogonType Interactive -RunLevel Limited

$TaskDef = New-ScheduledTask `
    -Action $Action `
    -Trigger @($WeeklyTrigger, $LogonTrigger) `
    -Settings $Settings `
    -Principal $Principal `
    -Description "Portfolio Nepse Mon-Fri background market & dividend tray monitor."

if ($DryRun) {
    $StartBoundaryTime = $parsedTime.ToString("HH:mm:00")
    $EscUser = [System.Security.SecurityElement]::Escape($CurrentUser)
    $EscExe = [System.Security.SecurityElement]::Escape($ActionExecute)
    $EscArgs = [System.Security.SecurityElement]::Escape($ActionArgs)
    $EscWorkDir = [System.Security.SecurityElement]::Escape($ProjectRoot)
    $ArgsXml = if ([string]::IsNullOrWhiteSpace($EscArgs)) { "" } else { "`n      <Arguments>$EscArgs</Arguments>" }

    $XmlPreview = @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.3" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Portfolio Nepse Mon-Fri background market &amp; dividend tray monitor.</Description>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>2026-01-01T$StartBoundaryTime</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByWeek>
        <DaysOfWeek>
          <Monday />
          <Tuesday />
          <Wednesday />
          <Thursday />
          <Friday />
        </DaysOfWeek>
        <WeeksInterval>1</WeeksInterval>
      </ScheduleByWeek>
    </CalendarTrigger>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>$EscUser</UserId>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>$EscUser</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>$EscExe</Command>$ArgsXml
      <WorkingDirectory>$EscWorkDir</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"@

    Write-Host "[DryRun] Task definition preview (no changes made to Task Scheduler):" -ForegroundColor Yellow
    Write-Host "  TaskName                  : $TaskName"
    Write-Host "  Principal                 : $CurrentUser (Interactive, Limited)"
    Write-Host "  ActionMode                : $ActionKind"
    Write-Host "  Execute                   : $ActionExecute"
    if (-not [string]::IsNullOrWhiteSpace($ActionArgs)) {
        Write-Host "  Arguments                 : $ActionArgs"
    }
    Write-Host "  WorkingDirectory          : $ProjectRoot"
    Write-Host "  TriggerCount              : $($TaskDef.Triggers.Count) (Weekly Mon-Fri @ $NormalizedTime + AtLogOn)"
    Write-Host "  StartWhenAvailable        : $($TaskDef.Settings.StartWhenAvailable)"
    Write-Host "  DisallowStartIfOnBatteries: $($TaskDef.Settings.DisallowStartIfOnBatteries)"
    Write-Host "  StopIfGoingOnBatteries    : $($TaskDef.Settings.StopIfGoingOnBatteries)"
    Write-Host "  ExecutionTimeLimit        : $($TaskDef.Settings.ExecutionTimeLimit)"
    Write-Host ""
    Write-Host $XmlPreview
    exit 0
}

Register-ScheduledTask -TaskName $TaskName -InputObject $TaskDef -Force | Out-Null
Write-Host "[+] Registered scheduled task '$TaskName' for $CurrentUser (Mon-Fri @ $NormalizedTime + AtLogOn)." -ForegroundColor Green

if ($StartNow) {
    Write-Host "Starting '$TaskName' now..." -ForegroundColor Cyan
    try {
        Start-ScheduledTask -TaskName $TaskName
    } catch {
        if (Test-Path $TrayExe) {
            Start-Process -FilePath $TrayExe -WorkingDirectory $ProjectRoot
        } else {
            throw
        }
    }
}
