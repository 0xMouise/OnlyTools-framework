@echo off
setlocal
title OnlySearch Debug
cd /d "%~dp0"

set "PYTHON_EXE=%~dp0..\python3\python.exe"
set "APP_FILE=%~dp0app.py"
set "LOG_FILE=%~dp0logs\foxtools.log"

echo ============================================================
echo                    OnlySearch Debug
echo ============================================================
echo OnlySearch directory : %~dp0
echo Python executable  : %PYTHON_EXE%
echo Application file   : %APP_FILE%
echo.

if not exist "%PYTHON_EXE%" (
    echo [ERROR] OnlyTools Python was not found:
    echo         %PYTHON_EXE%
    echo.
    echo Put the complete OnlySearch folder directly inside the OnlyTools
    echo root directory. The expected layout is:
    echo   OnlyTools\OnlySearch\app.py
    echo   OnlyTools\python3\python.exe
    goto :finish
)

if not exist "%APP_FILE%" (
    echo [ERROR] OnlySearch app.py was not found:
    echo         %APP_FILE%
    goto :finish
)

echo [INFO] Starting OnlySearch...
echo [INFO] This window will remain open after OnlySearch exits.
echo.
"%PYTHON_EXE%" -u "%APP_FILE%"
set "EXIT_CODE=%ERRORLEVEL%"

echo.
echo ============================================================
echo OnlySearch process ended. Exit code: %EXIT_CODE%
if "%EXIT_CODE%"=="0" (
    echo [INFO] No Python error was reported.
    echo [INFO] If no search window appeared, OnlySearch may already be
    echo        running in the system tray. Press Alt+Space to test it.
) else (
    echo [ERROR] OnlySearch failed to start. Copy or screenshot all text
    echo         shown in this window and send it to the developer.
)

:finish
echo.
if exist "%LOG_FILE%" (
    echo Runtime log:
    echo   %LOG_FILE%
) else (
    echo Runtime log has not been created yet.
)
echo.
echo Press any key to close this debug window...
pause >nul
endlocal
