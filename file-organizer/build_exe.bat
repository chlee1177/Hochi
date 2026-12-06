@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    py -3.12-64 -m venv .venv || exit /b 1
)
".venv\Scripts\python.exe" -m pip install -r requirements.txt pyinstaller==6.16.0 || exit /b 1
".venv\Scripts\python.exe" build_windows.py %*
exit /b %errorlevel%
