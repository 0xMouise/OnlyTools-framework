@echo off
setlocal
title OnlyTools 快捷方式
set "Root=%~dp0"
set "Target=%Root%启动OnlyTools.vbs"
set "Icon=%Root%config\fox.ico"
if not exist "%Target%" (
  echo 找不到启动文件：%Target%
  pause
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$shell=New-Object -ComObject WScript.Shell; $link=$shell.CreateShortcut([Environment]::GetFolderPath('Desktop') + '\\OnlyTools.lnk'); $link.TargetPath='wscript.exe'; $link.Arguments='""%Target%""'; $link.WorkingDirectory='%Root%'; $link.Description='OnlyTools 工具箱'; $link.IconLocation='%Icon%,0'; $link.Save()"
echo 已创建桌面快捷方式：OnlyTools.lnk
pause
