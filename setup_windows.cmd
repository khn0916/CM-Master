@echo off
setlocal
cd /d "%~dp0"
py -3.12 -m venv .venv
if errorlevel 1 goto failed
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto failed
echo Setup complete. Use start_windows.vbs to open the app.
pause
exit /b 0
:failed
echo Setup failed. Review the error above. Python 3.12 is required on the source development PC.
pause
exit /b 1
