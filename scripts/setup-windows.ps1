# Portfolio Nepse - Windows Integration Script
# Creates Start Menu, Desktop shortcuts, and Uninstaller registration
param(
    [switch]$NoDesktop = $false,
    [switch]$NoStartMenu = $false,
    [switch]$EnableStartupMonitor = $false
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$StartMenuPath = [System.IO.Path]::Combine($env:APPDATA, "Microsoft\Windows\Start Menu\Programs")
$DesktopPath = [System.Environment]::GetFolderPath('Desktop')
$AltDesktopPath = [System.IO.Path]::Combine($env:USERPROFILE, "Desktop")
$OneDriveDesktop = if ($env:OneDrive) { [System.IO.Path]::Combine($env:OneDrive, "Desktop") } else { $null }

# 1. Compile fresh multi-resolution icons from assets/icon.svg if Node and generator exist
$IconGenerator = [System.IO.Path]::Combine($ProjectRoot, "scripts\generate-icons.cjs")
if (Test-Path $IconGenerator) {
    try {
        Write-Host "Compiling fresh multi-resolution icons from assets\icon.svg..." -ForegroundColor Cyan
        & node $IconGenerator
    } catch {
        Write-Warning "Could not compile icons: $_"
    }
}

$VbsLauncher = [System.IO.Path]::Combine($ProjectRoot, "scripts\launch.vbs")
$ExeLauncher = [System.IO.Path]::Combine($ProjectRoot, "scripts\PortfolioNepse.exe")
$LauncherCs  = [System.IO.Path]::Combine($ProjectRoot, "scripts\Launcher.cs")
$TrayExe     = [System.IO.Path]::Combine($ProjectRoot, "scripts\PortfolioNepseTray.exe")
$TrayCs      = [System.IO.Path]::Combine($ProjectRoot, "scripts\TrayNotifier.cs")
$IconPath = [System.IO.Path]::Combine($ProjectRoot, "assets\icon.ico")

# 1b. Compile native launcher executable (instant splash startup) if csc.exe is available
$CscExe = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if ((Test-Path $LauncherCs) -and (Test-Path $CscExe)) {
    $needsCompile = (-not (Test-Path $ExeLauncher)) -or
                    ((Get-Item $LauncherCs).LastWriteTimeUtc -gt (Get-Item $ExeLauncher).LastWriteTimeUtc)
    if ($needsCompile) {
        Write-Host "Compiling fast native launcher (PortfolioNepse.exe)..." -ForegroundColor Cyan
        $cscArgs = @("/nologo", "/optimize+", "/target:winexe", "/out:$ExeLauncher",
                     "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll")
        if (Test-Path $IconPath) { $cscArgs += "/win32icon:$IconPath" }
        $cscArgs += $LauncherCs
        & $CscExe @cscArgs | Out-Null
        if ($LASTEXITCODE -ne 0) {
            Write-Warning "Native launcher compilation failed; shortcuts will fall back to launch.vbs."
        }
    }
}

# 1c. Compile Windows Tray Monitor executable (PortfolioNepseTray.exe) if csc.exe is available
if ((Test-Path $TrayCs) -and (Test-Path $CscExe)) {
    $needsTrayCompile = (-not (Test-Path $TrayExe)) -or
                        ((Get-Item $TrayCs).LastWriteTimeUtc -gt (Get-Item $TrayExe).LastWriteTimeUtc)
    if ($needsTrayCompile) {
        Write-Host "Compiling Windows tray monitor (PortfolioNepseTray.exe)..." -ForegroundColor Cyan
        $trayCscArgs = @("/nologo", "/optimize+", "/target:winexe", "/out:$TrayExe",
                         "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll")
        if (Test-Path $IconPath) { $trayCscArgs += "/win32icon:$IconPath" }
        $trayCscArgs += $TrayCs
        & $CscExe @trayCscArgs | Out-Null
        if ($LASTEXITCODE -ne 0) {
            Write-Warning "Tray monitor compilation failed."
        }
    }
}

$UseExe = Test-Path $ExeLauncher

Write-Host "Setting up Portfolio Nepse shortcuts with custom brand icon..." -ForegroundColor Cyan

$WshShell = New-Object -ComObject WScript.Shell

$TargetLocations = @(
    @{ Name = "Project Folder"; Path = [System.IO.Path]::Combine($ProjectRoot, "Portfolio Nepse.lnk") }
)

if (-not $NoStartMenu) {
    $TargetLocations += @{ Name = "Start Menu (Windows Search)"; Path = [System.IO.Path]::Combine($StartMenuPath, "Portfolio Nepse.lnk") }
}

if (-not $NoDesktop) {
    $TargetLocations += @{ Name = "Desktop"; Path = [System.IO.Path]::Combine($DesktopPath, "Portfolio Nepse.lnk") }
    if ($AltDesktopPath -ne $DesktopPath -and (Test-Path $AltDesktopPath)) {
        $TargetLocations += @{ Name = "User Desktop"; Path = [System.IO.Path]::Combine($AltDesktopPath, "Portfolio Nepse.lnk") }
    }
    if ($OneDriveDesktop -and (Test-Path $OneDriveDesktop) -and ($OneDriveDesktop -ne $DesktopPath)) {
        $TargetLocations += @{ Name = "OneDrive Desktop"; Path = [System.IO.Path]::Combine($OneDriveDesktop, "Portfolio Nepse.lnk") }
    }
}

foreach ($loc in $TargetLocations) {
    if (Test-Path $loc.Path) {
        Remove-Item $loc.Path -Force -ErrorAction SilentlyContinue
    }

    $Shortcut = $WshShell.CreateShortcut($loc.Path)
    if ($UseExe) {
        $Shortcut.TargetPath = $ExeLauncher
        $Shortcut.Arguments = ""
    } else {
        $Shortcut.TargetPath = "wscript.exe"
        $Shortcut.Arguments = "`"$VbsLauncher`""
    }
    $Shortcut.WorkingDirectory = $ProjectRoot
    $Shortcut.Description = "Portfolio Nepse - Intelligent NEPSE Stock Portfolio Tracker & Valuation Insights"

    if (Test-Path $IconPath) {
        $Shortcut.IconLocation = "$IconPath,0"
    }

    $Shortcut.Save()
    (Get-Item $loc.Path).LastWriteTime = Get-Date
    Write-Host "[+] Created shortcut in $($loc.Name): $($loc.Path)" -ForegroundColor Green
}

if ((-not $NoStartMenu) -and (Test-Path $TrayExe)) {
    $trayShortcutPath = [System.IO.Path]::Combine($StartMenuPath, "Portfolio Nepse Monitor.lnk")
    if (Test-Path $trayShortcutPath) {
        Remove-Item $trayShortcutPath -Force -ErrorAction SilentlyContinue
    }
    $TrayShortcut = $WshShell.CreateShortcut($trayShortcutPath)
    $TrayShortcut.TargetPath = $TrayExe
    $TrayShortcut.Arguments = ""
    $TrayShortcut.WorkingDirectory = $ProjectRoot
    $TrayShortcut.Description = "Portfolio Nepse Monitor - Mon-Fri NEPSE Market & Dividend Tray Alerts"
    if (Test-Path $IconPath) {
        $TrayShortcut.IconLocation = "$IconPath,0"
    }
    $TrayShortcut.Save()
    (Get-Item $trayShortcutPath).LastWriteTime = Get-Date
    Write-Host "[+] Created Start Menu shortcut: $trayShortcutPath" -ForegroundColor Green
}

if ($EnableStartupMonitor) {
    $registerStartup = Join-Path $ProjectRoot "scripts\register-startup.ps1"
    if (Test-Path $registerStartup) {
        Write-Host "Registering Mon-Fri tray monitor scheduled task..." -ForegroundColor Cyan
        & $registerStartup
    }
}

# 2. Register Uninstaller in Windows Settings -> Installed Apps
try {
    Write-Host "Registering in Windows Installed Apps & Features..." -ForegroundColor Cyan
    $uninstallKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\PortfolioNepse"
    if (-not (Test-Path $uninstallKey)) {
        New-Item -Path $uninstallKey -Force | Out-Null
    }
    $uninstallBat = Join-Path $ProjectRoot "Uninstall-Portfolio-Nepse.bat"
    $uninstallPs1 = Join-Path $ProjectRoot "scripts\uninstall.ps1"

    Set-ItemProperty -Path $uninstallKey -Name "DisplayName" -Value "Portfolio Nepse"
    Set-ItemProperty -Path $uninstallKey -Name "DisplayVersion" -Value "1.0.0"
    Set-ItemProperty -Path $uninstallKey -Name "Publisher" -Value "Portfolio Nepse"
    Set-ItemProperty -Path $uninstallKey -Name "InstallLocation" -Value $ProjectRoot
    if (Test-Path $IconPath) { Set-ItemProperty -Path $uninstallKey -Name "DisplayIcon" -Value "$IconPath,0" }
    Set-ItemProperty -Path $uninstallKey -Name "UninstallString" -Value "`"$uninstallBat`""
    Set-ItemProperty -Path $uninstallKey -Name "QuietUninstallString" -Value "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$uninstallPs1`" -Silent"
    Set-ItemProperty -Path $uninstallKey -Name "EstimatedSize" -Value 350000 -Type DWord
    Set-ItemProperty -Path $uninstallKey -Name "NoModify" -Value 1 -Type DWord
    Set-ItemProperty -Path $uninstallKey -Name "NoRepair" -Value 1 -Type DWord
    Write-Host "[+] Registered 'Portfolio Nepse' in Windows Installed Apps" -ForegroundColor Green
} catch {
    Write-Warning "Could not register in registry: $_"
}

# 3. Register App Execution Alias in HKCU App Paths for instant Run (Win+R) & search indexing
try {
    foreach ($alias in @("portfolio-nepse.exe", "portfolionepse.exe")) {
        $appPathsKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\App Paths\$alias"
        if (-not (Test-Path $appPathsKey)) {
            New-Item -Path $appPathsKey -Force | Out-Null
        }
        $appPathsVal = if ($UseExe) { "`"$ExeLauncher`"" } else { "wscript.exe `"$VbsLauncher`"" }
        Set-ItemProperty -Path $appPathsKey -Name "(Default)" -Value $appPathsVal
        Set-ItemProperty -Path $appPathsKey -Name "Path" -Value $ProjectRoot
    }
} catch {}

# 4. Invalidate Windows Shell icon cache
Write-Host "Refreshing Windows icon cache..." -ForegroundColor Cyan
try {
    if (-not ([System.Management.Automation.PSTypeName]'Win32.ShellNotification').Type) {
        $code = @'
        [System.Runtime.InteropServices.DllImport("Shell32.dll")]
        public static extern void SHChangeNotify(int eventId, int flags, IntPtr item1, IntPtr item2);
'@
        Add-Type -MemberDefinition $code -Name "ShellNotification" -Namespace "Win32" -ErrorAction SilentlyContinue
    }
    [Win32.ShellNotification]::SHChangeNotify(0x08000000, 0, [IntPtr]::Zero, [IntPtr]::Zero) # SHCNE_ASSOCCHANGED
} catch {}

Write-Host ""
Write-Host "==========================================================" -ForegroundColor Green
Write-Host "PORTFOLIO NEPSE IS READY!" -ForegroundColor Green
Write-Host "1. Press Windows Key and search 'portfolio nepse' to open." -ForegroundColor Cyan
Write-Host "2. Or double-click the 'Portfolio Nepse' shortcut on Desktop." -ForegroundColor Cyan
if (-not $EnableStartupMonitor) {
    Write-Host "3. Optional: Run 'scripts\register-startup.ps1' to enable Mon-Fri tray alerts." -ForegroundColor Cyan
}
Write-Host "==========================================================" -ForegroundColor Green
