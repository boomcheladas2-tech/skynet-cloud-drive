@echo off
setlocal
set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -u "%~dp0updater.py" start
if errorlevel 1 (
 echo ERROR: consulta el registro de instalacion.
 type "%LOCALAPPDATA%\SkynetCloudDrive\instalacion.log"
 pause
 exit /b 1
)
