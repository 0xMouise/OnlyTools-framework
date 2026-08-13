$ErrorActionPreference = "Stop"

$startup = [Environment]::GetFolderPath("Startup")
$shortcutPath = Join-Path $startup "OnlyTools.lnk"

if (Test-Path -LiteralPath $shortcutPath) {
    Remove-Item -LiteralPath $shortcutPath
    Write-Host "已移除 OnlyTools 开机启动。"
} else {
    Write-Host "未找到 OnlyTools 开机启动项。"
}
