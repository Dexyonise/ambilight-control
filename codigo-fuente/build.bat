@echo off
setlocal EnableExtensions
title Ambilight Control - Build
cd /d "%~dp0"

echo ==================================================
echo   Ambilight Control - Build reproducible
echo ==================================================
echo.

REM --- Comprobar Python ---
set "PY_EXE="
where py >nul 2>&1
if %errorlevel%==0 (
  for /f "delims=" %%i in ('py -3 -c "import sys; print(sys.executable)" 2^>nul') do set "PY_EXE=%%i"
)
if not defined PY_EXE (
  where python >nul 2>&1
  if %errorlevel%==0 (
    for /f "delims=" %%i in ('python -c "import sys; print(sys.executable)" 2^>nul') do set "PY_EXE=%%i"
  )
)
if not defined PY_EXE (
  echo ERROR: No se encontro Python 3.
  echo Instala Python 3.10+ y vuelve a ejecutar build.bat
  pause
  exit /b 1
)

echo Python: %PY_EXE%
"%PY_EXE%" -c "import sys; print('Version:', sys.version)"
echo.

REM --- Dependencias de build: solo se comprueban, nunca se instalan ---
REM (no modifica el Python del sistema; si falta algo, se indica que instalar)
echo [1/4] Comprobando dependencias...
"%PY_EXE%" -c "import PyQt6, mss, serial, hid, PyInstaller" 2>nul
if errorlevel 1 (
  echo ERROR: faltan dependencias en este Python. Instalalas tu mismo con:
  echo   "%PY_EXE%" -m pip install -r requirements.txt "pyinstaller>=6.0"
  pause
  exit /b 1
)
echo.

REM --- Limpiar builds anteriores ---
echo [2/4] Limpiando builds anteriores...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
echo.

REM --- Compilar ---
echo [3/4] Ejecutando PyInstaller (onedir)...
"%PY_EXE%" -m PyInstaller --noconfirm AmbilightControl.spec
if errorlevel 1 (
  echo ERROR: PyInstaller fallo.
  pause
  exit /b 1
)
echo.

REM --- Post-build: copiar Setup y README a dist ---
echo [4/4] Preparando carpeta de distribucion...
set "DIST=dist\ambilight-control"
if not exist "%DIST%" (
  echo ERROR: No se genero dist\ambilight-control
  pause
  exit /b 1
)

copy /Y "Setup Application.bat" "%DIST%\" >nul
copy /Y "_setup_helpers.ps1" "%DIST%\" >nul
if exist "README_DIST.txt" copy /Y "README_DIST.txt" "%DIST%\README.txt" >nul
if not exist "%DIST%\profiles" mkdir "%DIST%\profiles"

REM --- Motor Rust (core-rs): obligatorio, la app no funciona sin el ---
where cargo >nul 2>&1
if errorlevel 1 (
  echo ERROR: cargo no encontrado. Instala Rust ^(rustup, toolchain MSVC^).
  pause
  exit /b 1
)
echo Compilando motor Rust...
REM Desde core-rs: solo ahi lee cargo .cargo\config.toml (CRT estatico).
pushd "..\core-rs"
cargo build --release
set "CARGO_EXIT=%errorlevel%"
popd
if not "%CARGO_EXIT%"=="0" (
  echo ERROR: fallo la compilacion del motor Rust.
  pause
  exit /b 1
)
if not exist "%DIST%\motor" mkdir "%DIST%\motor"
copy /Y "..\core-rs\target\release\core-ambilight.exe" "%DIST%\motor\ambilight-control.exe" >nul
if not exist "%DIST%\motor\ambilight-control.exe" (
  echo ERROR: no se copio motor\ambilight-control.exe
  pause
  exit /b 1
)

if not exist "%DIST%\ambilight-control.exe" (
  echo ERROR: No se genero ambilight-control.exe
  pause
  exit /b 1
)

echo.
echo ==================================================
echo   BUILD COMPLETADO
echo ==================================================
echo.
echo Carpeta lista para distribuir:
echo   %CD%\%DIST%
echo.
echo Contenido principal:
dir /b "%DIST%"
echo.
echo Procesos en el Administrador de tareas:
echo   Ambilight Control         - interfaz
echo   Ambilight Control (motor) - motor\ambilight-control.exe (Rust)
echo.
echo El usuario solo necesita:
echo   1. Copiar la carpeta completa a cualquier PC Windows
echo   2. Ejecutar "Setup Application.bat" una vez
echo   3. Usar el acceso directo o ambilight-control.exe
echo.
pause
