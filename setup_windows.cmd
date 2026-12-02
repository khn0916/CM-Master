@echo off
setlocal
cd /d "%~dp0"
py -3.12 -m venv .venv
if errorlevel 1 goto failed
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto failed
echo Setup complete. Run start_server.cmd, then open http://127.0.0.1:8765 in your browser.
pause
exit /b 0
:failed
echo Setup failed. Review the error above. Python 3.12 is required on the server PC.
pause
exit /b 1
