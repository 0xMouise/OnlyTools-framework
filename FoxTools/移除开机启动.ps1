$ErrorActionPreference = "Stop"

$startup = [Environment]::GetFolderPath("Startup")
$shortcutPath = Join-Path $startup "FoxTools.lnk"

if (Test-Path -LiteralPath $shortcutPath) {
    Remove-Item -LiteralPath $shortcutPath
    Write-Host "已移除 FoxTools 开机启动。"
} else {
    Write-Host "未找到 FoxTools 开机启动项。"
}

