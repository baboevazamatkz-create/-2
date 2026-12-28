@echo off
setlocal
cd /d "%~dp0"
set "NODEDIR=%CD%\.data\windows-tools\node\node-v24.24.0-win-x64"
if not exist "%NODEDIR%\npm.cmd" (
    echo First install BIS with START-BIS-AI.cmd.
    pause
    exit /b 1
)
if not exist "node_modules\vite\package.json" (
    echo The dependencies are missing. Run the original setup first.
    pause
    exit /b 1
)
set "PATH=%NODEDIR%;%PATH%"
echo Rebuilding the local BIS interface. All models and databases are preserved.
call "%NODEDIR%\npm.cmd" run build
if errorlevel 1 (
    echo Build failed. Review the error above. No database was changed.
    pause
    exit /b 1
)
if /I "%~1"=="--build-only" exit /b 0
echo Start the updated test program without login.
call "%~dp0START-BIS-TEST.cmd" %*
exit /b %ERRORLEVEL%
