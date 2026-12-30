@echo off
setlocal
set "PROJECT_ROOT=%~dp0..\.."
set "PROJECT_PYTHON=%PROJECT_ROOT%\.venv\Scripts\python.exe"
if not exist "%PROJECT_PYTHON%" (
    echo Project Python is missing. Run setup.cmd in this checkout first. 1>&2
    exit /b 1
)
"%PROJECT_PYTHON%" "%PROJECT_ROOT%\main.py" --mode dev --verbose %*
set "RESULT=%ERRORLEVEL%"
pause
exit /b %RESULT%
