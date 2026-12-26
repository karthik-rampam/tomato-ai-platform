@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  py -3.12 -m venv .venv
  if errorlevel 1 goto fail
)
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto fail
".venv\Scripts\python.exe" encoder_setup.py
if errorlevel 1 goto fail
".venv\Scripts\python.exe" dashboard.py
if errorlevel 1 goto fail
exit /b 0
:fail
echo Unable to start. Check Python 3.12, the internet connection for setup and the error above.
pause
exit /b 1
