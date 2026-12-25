@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\setup_project.ps1" %*
set "setup_exit_code=%ERRORLEVEL%"
if not "%setup_exit_code%"=="0" pause
exit /b %setup_exit_code%
