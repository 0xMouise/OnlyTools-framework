@echo off
setlocal
title OnlyTools Debug
cd /d "%~dp0"

echo ============================================================
echo                    OnlyTools Debug
echo ============================================================
echo Development root: %~dp0
echo.
echo [SAFE MODE] The tools directory points to production assets.
echo [SAFE MODE] Tool execution is disabled in this development copy.
echo.

if not exist "%~dp0python3\python.exe" (
    echo [ERROR] Bundled Python runtime was not found.
    goto :finish
)

"%~dp0python3\python.exe" "%~dp0main.py"
echo.
echo OnlyTools ended. Exit code: %ERRORLEVEL%

:finish
echo.
echo Press any key to close...
pause >nul
endlocal
