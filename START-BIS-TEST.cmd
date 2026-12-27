@echo off
setlocal
cd /d "%~dp0"
set "PYTHON=%CD%\.venv-win\Scripts\python.exe"
if not exist "%PYTHON%" (
    echo BIS is not installed in this folder. Put this file next to START-BIS-AI.cmd.
    pause
    exit /b 1
)
if not exist "dist\index.html" (
    echo The BIS interface has not been built. Run the original setup first.
    pause
    exit /b 1
)
rem Only the loopback synthetic acceptance profile. Separate database and origin.
set "BIS_AUTH_MODE=demo"
set "BIS_ACCEPTANCE=1"
set "BIS_LAB=0"
set "BIS_WINDOWS_PILOT=1"
set "BIS_LOCAL_LLM_DIR=%CD%\.data\local-intent"
set "STROYSVOD_DB=%CD%\.data\no-login-test.sqlite3"
set "PATH=%CD%\.data\windows-tools\tesseract;%CD%\.venv-win\Scripts;%PATH%"
set "PYTHONUTF8=1"
echo BIS test without login: http://127.0.0.1:3116/
echo Only synthetic test documents. Press Ctrl+C to stop.
"%PYTHON%" -c "import os,sys,socket,time,threading,uvicorn; from server import preview; preview.office=None; url='http://127.0.0.1:3116/'; listener=socket.create_server(('127.0.0.1',3116)); server=uvicorn.Server(uvicorn.Config('server.main:app',host='127.0.0.1',port=3116,proxy_headers=False,access_log=False)); threading.Thread(target=lambda: next((os.startfile(url) for _ in range(300) if server.started or (time.sleep(.1) or False)),None),daemon=True).start() if '--no-browser' not in sys.argv else None; server.run(sockets=[listener])" %*
if errorlevel 1 (
    echo BIS could not start. Stop any previous instance or check the error above.
    pause
    exit /b 1
)
