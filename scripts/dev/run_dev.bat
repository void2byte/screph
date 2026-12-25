@echo off
REM Starts Screph in development mode (HTTP)
set "PROJECT_ROOT=%~dp0..\.."
set "PROJECT_PYTHON=%PROJECT_ROOT%\.venv\Scripts\python.exe"
if not exist "%PROJECT_PYTHON%" set "PROJECT_PYTHON=%PROJECT_ROOT%\.python\python.exe"
if not exist "%PROJECT_PYTHON%" set "PROJECT_PYTHON=python"
set "SCREPH_API_BASE_URL=http://127.0.0.1:8000"
set "SCREPH_USE_HTTPS=false"
set "SCREPH_DEV_DISABLE_TLS_VERIFY=false"
set "Screph_MONETIZATION_BACKEND_API_URL=http://127.0.0.1:8000/api/v1/"

echo Starting Screph in DEVELOPMENT mode (HTTP)...
"%PROJECT_PYTHON%" "%~dp0..\..\main.py" --mode dev --verbose
pause
