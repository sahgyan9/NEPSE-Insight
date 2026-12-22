' Silent Windows Launcher for Portfolio Nepse
' Delegates directly to compiled native PortfolioNepse.exe when available,
' falling back to launch.ps1 if the executable is absent.

Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")

scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
projectRoot = fso.GetParentFolderName(scriptDir)
WshShell.CurrentDirectory = projectRoot

exePath = fso.BuildPath(scriptDir, "PortfolioNepse.exe")
If fso.FileExists(exePath) Then
    WshShell.Run """" & exePath & """", 1, False
Else
    psScript = fso.BuildPath(scriptDir, "launch.ps1")
    cmd = "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & psScript & """"
    WshShell.Run cmd, 0, False
End If
