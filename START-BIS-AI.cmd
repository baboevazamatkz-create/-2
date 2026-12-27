@echo off
call "%~dp0START-BIS.cmd" -WithModel %*
exit /b %ERRORLEVEL%
