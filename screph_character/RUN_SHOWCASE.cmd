@echo off
setlocal
pushd "%~dp0.."
if errorlevel 1 exit /b 1
"%CD%\.venv\Scripts\python.exe" -X utf8 -m screph_character.demos.run_showcase %*
set "character_exit=%errorlevel%"
popd
exit /b %character_exit%
