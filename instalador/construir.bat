@echo off
rem 0.20.0: construye SKYNET.exe y, si Inno Setup 6 esta instalado, el instalador SKYNET-Setup-x.y.z.exe.
rem Uso: descomprime el ZIP de SKYNET en una carpeta (por ejemplo Documentos\SKYNET-fuente) y ejecuta
rem este archivo con doble clic. Necesita internet la primera vez (descarga PyInstaller y librerias).
setlocal
cd /d "%~dp0.."
if not exist "app.py" (
  echo Este archivo debe estar en la carpeta "instalador" de SKYNET, junto a SKYNET.spec.
  echo Ahora esta en: %~dp0
  pause
  exit /b 1
)
set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not exist "%PY%" set "PY=python"

echo == 1/4 Entorno de construccion ==
if not exist "build\venv\Scripts\python.exe" (
  "%PY%" -m venv build\venv || goto :error
)
set "BPY=build\venv\Scripts\python.exe"

echo == 2/4 Librerias ==
"%BPY%" -m pip install --upgrade pip || goto :error
"%BPY%" -m pip install -r requirements.txt "PySide6>=6.8,<7" "pyinstaller>=6.10,<7" || goto :error

echo == 3/4 SKYNET.exe ==
"%BPY%" -m PyInstaller --noconfirm --clean --distpath dist --workpath build\pyinstaller instalador\SKYNET.spec || goto :error

rem Version desde version.json (por archivo: "for /f" falla con rutas entre comillas)
"%BPY%" -c "import json;print(json.load(open('version.json'))['version'])" > build\version.txt || goto :error
set /p VER=<build\version.txt

echo == 4/4 Instalador ==
rem Busca ISCC.exe de Inno Setup 6 o 7 en las carpetas habituales y en el PATH
set "ISCC="
for %%d in ("%ProgramFiles(x86)%" "%ProgramFiles%" "%LOCALAPPDATA%\Programs") do (
  for %%n in ("Inno Setup 7" "Inno Setup 6") do (
    if not defined ISCC if exist "%%~d\%%~n\ISCC.exe" set "ISCC=%%~d\%%~n\ISCC.exe"
  )
)
if not defined ISCC for /f "delims=" %%p in ('where ISCC.exe 2^>nul') do if not defined ISCC set "ISCC=%%p"
if not defined ISCC (
  echo No se encontro Inno Setup ^(ISCC.exe^): se omite el instalador.
  echo Descargalo de https://jrsoftware.org/isdl.php y vuelve a ejecutar este archivo.
  echo Mientras tanto puedes probar: dist\SKYNET\SKYNET.exe
  goto :done
)
"%ISCC%" /DAppVersion=%VER% instalador\SKYNET.iss || goto :error
echo.
echo LISTO: dist\SKYNET-Setup-%VER%.exe

:done
echo.
pause
exit /b 0

:error
echo.
echo ERROR: la construccion fallo. Revisa los mensajes de arriba.
pause
exit /b 1
