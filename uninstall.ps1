# Uninstaller for Light Controller
$ErrorActionPreference = "SilentlyContinue"
$dest = Join-Path $env:LOCALAPPDATA "LightController"

# stop a running instance
Get-Process LightController | Stop-Process -Force

# remove shortcuts
$ws = New-Object -ComObject WScript.Shell
Remove-Item (Join-Path $ws.SpecialFolders("Programs") "Light Controller") -Recurse -Force
Remove-Item (Join-Path $ws.SpecialFolders("Desktop") "Light Controller.lnk") -Force

# remove Add/Remove Programs entry
Remove-Item "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\LightController" -Force

# remove files (exe may need a moment after kill)
Start-Sleep -Seconds 1
Remove-Item $dest -Recurse -Force

Write-Host "Light Controller uninstalled."
Read-Host Press Enter to exit
