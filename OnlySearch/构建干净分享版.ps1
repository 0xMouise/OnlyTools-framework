param(
    [string]$Version = "1.0.0",
    [string]$OutputDirectory = [Environment]::GetFolderPath("Desktop")
)

$ErrorActionPreference = "Stop"
$source = $PSScriptRoot
$releaseName = "OnlySearch-v$Version"
$archiveName = "$releaseName-share.zip"
$archivePath = Join-Path $OutputDirectory $archiveName
$tempBase = Join-Path ([System.IO.Path]::GetTempPath()) ("OnlySearch-release-" + [guid]::NewGuid().ToString("N"))
$releaseRoot = Join-Path $tempBase $releaseName
$destination = Join-Path $releaseRoot "OnlySearch"

try {
    New-Item -ItemType Directory -Path $destination -Force | Out-Null
    New-Item -ItemType Directory -Path (Join-Path $destination "data") -Force | Out-Null

    foreach ($directory in @("foxtools", "vendor", "assets")) {
        Copy-Item -LiteralPath (Join-Path $source $directory) -Destination $destination -Recurse
    }

    foreach ($file in @(
        "app.py",
        "README.md",
        "使用说明-别名与参数模板.md",
        "分享版-安装与注意事项.md",
        "启动OnlySearch.vbs",
        "启动OnlySearch-调试.bat",
        "启动OnlyTools+OnlySearch.vbs",
        "安装开机启动.ps1",
        "移除开机启动.ps1"
    )) {
        Copy-Item -LiteralPath (Join-Path $source $file) -Destination $destination
    }

    $cleanConfig = [ordered]@{
        onefox_root = ""
        hotkey = "Alt+Space"
        max_results = 10
        theme = "system"
        terminal = "cmd"
    }
    $cleanConfig | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $destination "config.json") -Encoding utf8

    $genericAliases = [ordered]@{
        "Fscan_V2.0" = @("内网扫描", "端口扫描", "存活探测", "横向")
        "中国蚁剑" = @("蚁剑", "WebShell管理")
        "冰蝎3" = @("冰蝎", "WebShell管理")
        "哥斯拉" = @("WebShell管理")
    }
    $genericAliases | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $destination "data\aliases.json") -Encoding utf8
    "{}" | Set-Content -LiteralPath (Join-Path $destination "data\usage.json") -Encoding utf8
    "{}" | Set-Content -LiteralPath (Join-Path $destination "data\pins.json") -Encoding utf8
    "{}" | Set-Content -LiteralPath (Join-Path $destination "data\parameters.json") -Encoding utf8

    Copy-Item -LiteralPath (Join-Path $source "分享版-安装与注意事项.md") -Destination (Join-Path $releaseRoot "请先阅读-安装与注意事项.md")

    Get-ChildItem -LiteralPath $releaseRoot -Directory -Recurse -Force |
        Where-Object { $_.Name -eq "__pycache__" } |
        Sort-Object FullName -Descending |
        ForEach-Object { Remove-Item -LiteralPath $_.FullName -Recurse -Force }
    Get-ChildItem -LiteralPath $releaseRoot -File -Recurse -Force |
        Where-Object { $_.Extension -in @(".pyc", ".pyo") } |
        ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force }

    $manifest = Get-ChildItem -LiteralPath $releaseRoot -File -Recurse |
        Sort-Object FullName |
        ForEach-Object {
            $relative = $_.FullName.Substring($releaseRoot.Length + 1)
            $hash = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash
            "$hash  $relative"
        }
    $manifest | Set-Content -LiteralPath (Join-Path $releaseRoot "MANIFEST-SHA256.txt") -Encoding utf8

    if (Test-Path -LiteralPath $archivePath) {
        Remove-Item -LiteralPath $archivePath -Force
    }
    Compress-Archive -LiteralPath $releaseRoot -DestinationPath $archivePath -CompressionLevel Optimal
    Write-Host "分享版已生成：$archivePath"
}
finally {
    if (
        (Test-Path -LiteralPath $tempBase) -and
        $tempBase.StartsWith([System.IO.Path]::GetTempPath(), [System.StringComparison]::OrdinalIgnoreCase)
    ) {
        Remove-Item -LiteralPath $tempBase -Recurse -Force
    }
}
