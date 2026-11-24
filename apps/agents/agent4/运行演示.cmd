@echo off
setlocal
set "PYTHONUTF8=1"
set "PYTHONDONTWRITEBYTECODE=1"
"%~dp0..\.venv\Scripts\python.exe" "%~dp0run.py" %*
set "taskExit=%ERRORLEVEL%"
pause
exit /b %taskExit%
