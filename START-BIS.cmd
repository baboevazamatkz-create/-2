@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\windows.ps1" %*
if errorlevel 1 (
    echo.
    echo BIS could not start. See the error above. This window will stay open.
    pause
    exit /b 1
)
