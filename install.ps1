# Installer for Light Controller - run by double-clicking "Install Light Controller.bat"
$ErrorActionPreference = "Stop"
$src = Join-Path $PSScriptRoot "dist\LightController.exe"
if (-not (Test-Path $src)) { Write-Host "ERROR: $src not found - build the exe first."; Read-Host Press Enter to exit; exit 1 }

$dest = Join-Path $env:LOCALAPPDATA "LightController"
New-Item -ItemType Directory -Force -Path $dest | Out-Null

Copy-Item $src (Join-Path $dest "LightController.exe") -Force
Copy-Item (Join-Path $PSScriptRoot "icon.ico") (Join-Path $dest "icon.ico") -Force
Copy-Item (Join-Path $PSScriptRoot "uninstall.ps1") (Join-Path $dest "uninstall.ps1") -Force

# Start Menu + Desktop shortcuts
$ws = New-Object -ComObject WScript.Shell
$smDir = Join-Path $ws.SpecialFolders("Programs") "Light Controller"
New-Item -ItemType Directory -Force -Path $smDir | Out-Null
foreach ($target in @($smDir, $ws.SpecialFolders("Desktop"))) {
  $exeLnk = $ws.CreateShortcut((Join-Path $target "Light Controller.lnk"))
  $exeLnk.TargetPath = Join-Path $dest "LightController.exe"
  $exeLnk.IconLocation = Join-Path $dest "icon.ico"
  $exeLnk.Description = "BLE LED strip bass light controller"
  $exeLnk.Save()
}
$unLnk = $ws.CreateShortcut((Join-Path $smDir "Uninstall Light Controller.lnk"))
$unLnk.TargetPath = "powershell.exe"
$unLnk.Arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$dest\uninstall.ps1`""
$unLnk.Save()

# Add/Remove Programs entry (per-user, no admin needed)
$reg = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\LightController"
New-Item -Path $reg -Force | Out-Null
Set-ItemProperty $reg DisplayName "Light Controller"
Set-ItemProperty $reg DisplayVersion "1.0"
Set-ItemProperty $reg Publisher "bass_light project"
Set-ItemProperty $reg InstallLocation $dest
Set-ItemProperty $reg DisplayIcon (Join-Path $dest "icon.ico")
Set-ItemProperty $reg UninstallString "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$dest\uninstall.ps1`""
Set-ItemProperty $reg NoModify 1 -Type DWord
Set-ItemProperty $reg NoRepair 1 -Type DWord

Write-Host ""
Write-Host "Installed successfully."
Write-Host "  App location: $dest"
Write-Host "  Shortcuts:    Start Menu > Light Controller, Desktop"
Write-Host "  Uninstall:    Settings > Apps, or the Start Menu uninstall shortcut"
Read-Host Press Enter to exit
