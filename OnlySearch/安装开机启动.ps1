$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$launcher = Join-Path $projectRoot "启动OnlyTools.vbs"
$startup = [Environment]::GetFolderPath("Startup")
$shortcutPath = Join-Path $startup "OnlyTools.lnk"

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = "$env:SystemRoot\System32\wscript.exe"
$shortcut.Arguments = "`"$launcher`" --start-in-tray"
$shortcut.WorkingDirectory = $projectRoot
$shortcut.Description = "OnlyTools 与 OnlySearch 开机静默驻留托盘"
$shortcut.Save()

Write-Host "OnlyTools 已加入开机启动并将在登录后驻留托盘：$shortcutPath"
