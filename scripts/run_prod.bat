@echo off
REM Starts Screph in production mode with the Python environment of this copy.
setlocal
cd /d "%~dp0.."
set "COPY_PYTHON=%CD%\.venv\Scripts\python.exe"
if not exist "%COPY_PYTHON%" (
    echo The Python environment of this copy is missing. Run setup.cmd first.
    pause
    exit /b 1
)
"%COPY_PYTHON%" main.py --mode prod %*
set "COPY_EXIT_CODE=%ERRORLEVEL%"
pause
exit /b %COPY_EXIT_CODE%
