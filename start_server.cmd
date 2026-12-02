@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo 먼저 setup_windows.cmd를 실행해 Python 환경을 준비하세요.
    pause
    exit /b 1
)
.venv\Scripts\python.exe server.py %*
if errorlevel 1 (
    echo 서버를 시작하지 못했습니다. 위의 오류를 확인하세요.
    pause
    exit /b 1
)
