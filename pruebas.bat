@echo off
rem Ejecuta las pruebas automáticas de SKYNET con el Python de la instalación.
setlocal
cd /d "%~dp0"
set "PY=%LOCALAPPDATA%\SkynetCloudDrive\Program\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -m unittest discover -s tests -t . -v
echo.
pause
