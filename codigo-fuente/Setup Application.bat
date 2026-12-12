@echo off
setlocal EnableExtensions EnableDelayedExpansion
title Configuracion - Ambilight Control
cd /d "%~dp0"

set "APP_NAME=AmbilightControl"
set "APP_DISPLAY=Ambilight Control"
set "EXE_NAME=ambilight-control.exe"

REM Rutas sin barra final (evita romper comillas de PowerShell -File)
set "APP_DIR=%~dp0"
if "%APP_DIR:~-1%"=="\" set "APP_DIR=%APP_DIR:~0,-1%"

set "EXE_PATH=%APP_DIR%\%EXE_NAME%"
set "HELPERS=%APP_DIR%\_setup_helpers.ps1"

set "ICON_PATH=%APP_DIR%\assets\icon.ico"
if not exist "%ICON_PATH%" set "ICON_PATH=%APP_DIR%\_internal\assets\icon.ico"
if not exist "%ICON_PATH%" set "ICON_PATH=%EXE_PATH%"

echo ==================================================
echo        CONFIGURACION DE LA APLICACION
echo ==================================================
echo.
echo Se creara un acceso directo para ejecutar
echo la aplicacion facilmente sin necesidad de
echo abrir una terminal.
echo.
echo Tambien se configurara la aplicacion para
echo que se inicie automaticamente cuando Windows
echo inicie el sistema.
echo.
echo La aplicacion se iniciara minimizada en la
echo bandeja del sistema ^(System Tray^).
echo.
echo Si ya existe una configuracion anterior,
echo sera reemplazada para evitar duplicados.
echo.
echo --------------------------------------------------
echo  Presione ENTER para continuar...
echo --------------------------------------------------
pause >nul
echo.

REM ── Comprobaciones previas ──────────────────────────────────────────────
echo [0] Comprobaciones previas
echo     Carpeta de trabajo : %APP_DIR%
echo     Ejecutable         : %EXE_PATH%
echo     Helpers            : %HELPERS%
echo     Icono              : %ICON_PATH%
echo.

if not exist "%EXE_PATH%" (
  echo ERROR: No se encontro %EXE_NAME%.
  echo        Ejecute este Setup desde la carpeta que contiene
  echo        ambilight-control.exe
  echo.
  echo --------------------------------------------------
  echo  Presione ENTER para cerrar...
  echo --------------------------------------------------
  pause >nul
  exit /b 1
)
echo     Ejecutable         : encontrado
if not exist "%HELPERS%" (
  echo ERROR: Falta _setup_helpers.ps1 en la carpeta de la aplicacion.
  echo.
  echo --------------------------------------------------
  echo  Presione ENTER para cerrar...
  echo --------------------------------------------------
  pause >nul
  exit /b 1
)
echo     Helpers            : encontrado
if exist "%ICON_PATH%" (
  echo     Icono              : encontrado
) else (
  echo     Icono              : no encontrado ^(se usara el del .exe^)
  set "ICON_PATH=%EXE_PATH%"
)
echo.

set "ERR=0"
set "SHORTCUT_OK=0"
set "AUTOSTART_OK=0"
set "COUNT_CREATED=0"
set "COUNT_REMOVED=0"

REM Escritorio real (incluye OneDrive / redireccion)
set "DESKTOP="
for /f "usebackq delims=" %%i in (`powershell -NoProfile -Command "[Environment]::GetFolderPath('Desktop')"`) do set "DESKTOP=%%i"
if not defined DESKTOP set "DESKTOP=%USERPROFILE%\Desktop"
if "%DESKTOP:~-1%"=="\" set "DESKTOP=%DESKTOP:~0,-1%"

set "START_MENU=%APPDATA%\Microsoft\Windows\Start Menu\Programs"
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"

echo [1/4] Ubicaciones detectadas
echo     Escritorio         : %DESKTOP%
echo     Menu Inicio        : %START_MENU%
echo     Startup            : %STARTUP%
echo     Carpeta app        : %APP_DIR%
echo.

echo [2/4] Limpieza de configuraciones antiguas
echo     Buscando accesos directos obsoletos...
echo.

echo     --- Escritorio ---
powershell -NoProfile -ExecutionPolicy Bypass -File "%HELPERS%" -Action CleanShortcuts -SearchDir "%DESKTOP%" -ExePath "%EXE_PATH%"
echo     --- Menu Inicio ---
powershell -NoProfile -ExecutionPolicy Bypass -File "%HELPERS%" -Action CleanShortcuts -SearchDir "%START_MENU%" -ExePath "%EXE_PATH%"
echo     --- Carpeta de la app ---
powershell -NoProfile -ExecutionPolicy Bypass -File "%HELPERS%" -Action CleanShortcuts -SearchDir "%APP_DIR%" -ExePath "%EXE_PATH%"
echo     --- Carpeta Startup ---
powershell -NoProfile -ExecutionPolicy Bypass -File "%HELPERS%" -Action CleanShortcuts -SearchDir "%STARTUP%" -ExePath "%EXE_PATH%"

if exist "%STARTUP%\%APP_DISPLAY%.lnk" (
  del /f /q "%STARTUP%\%APP_DISPLAY%.lnk" >nul 2>&1
  echo     Eliminado: %STARTUP%\%APP_DISPLAY%.lnk
)
if exist "%STARTUP%\%APP_NAME%.lnk" (
  del /f /q "%STARTUP%\%APP_NAME%.lnk" >nul 2>&1
  echo     Eliminado: %STARTUP%\%APP_NAME%.lnk
)
echo     Limpieza finalizada.
echo.

echo [3/4] Creacion de accesos directos
echo.

set "LNK_DESKTOP=%DESKTOP%\%APP_DISPLAY%.lnk"
echo     [A] Escritorio
echo         Destino del .lnk : %LNK_DESKTOP%
echo         Target           : %EXE_PATH%
echo         WorkingDirectory : %APP_DIR%
echo         Icono            : %ICON_PATH%
powershell -NoProfile -ExecutionPolicy Bypass -File "%HELPERS%" -Action CreateShortcut -LnkPath "%LNK_DESKTOP%" -Target "%EXE_PATH%" -Arguments "" -WorkingDir "%APP_DIR%" -IconPath "%ICON_PATH%"
if exist "%LNK_DESKTOP%" (
  echo         Resultado        : OK
  set "SHORTCUT_OK=1"
  set /a COUNT_CREATED+=1
) else (
  echo         Resultado        : FALLO
  set "ERR=1"
)
echo.

set "LNK_APP=%APP_DIR%\%APP_DISPLAY%.lnk"
echo     [B] Carpeta de la aplicacion
echo         Destino del .lnk : %LNK_APP%
echo         Target           : %EXE_PATH%
echo         WorkingDirectory : %APP_DIR%
echo         Icono            : %ICON_PATH%
powershell -NoProfile -ExecutionPolicy Bypass -File "%HELPERS%" -Action CreateShortcut -LnkPath "%LNK_APP%" -Target "%EXE_PATH%" -Arguments "" -WorkingDir "%APP_DIR%" -IconPath "%ICON_PATH%"
if exist "%LNK_APP%" (
  echo         Resultado        : OK
  set "SHORTCUT_OK=1"
  set /a COUNT_CREATED+=1
) else (
  echo         Resultado        : FALLO
)
echo.

set "LNK_START=%START_MENU%\%APP_DISPLAY%.lnk"
echo     [C] Menu Inicio
echo         Destino del .lnk : %LNK_START%
echo         Target           : %EXE_PATH%
echo         WorkingDirectory : %APP_DIR%
echo         Icono            : %ICON_PATH%
powershell -NoProfile -ExecutionPolicy Bypass -File "%HELPERS%" -Action CreateShortcut -LnkPath "%LNK_START%" -Target "%EXE_PATH%" -Arguments "" -WorkingDir "%APP_DIR%" -IconPath "%ICON_PATH%"
if exist "%LNK_START%" (
  echo         Resultado        : OK
  set "SHORTCUT_OK=1"
  set /a COUNT_CREATED+=1
) else (
  echo         Resultado        : FALLO
)
echo.

echo [4/4] Inicio automatico con Windows ^(Registro Run^)
echo     Clave   : HKCU\Software\Microsoft\Windows\CurrentVersion\Run
echo     Nombre  : %APP_NAME%
echo     Comando : "%EXE_PATH%" --autostart
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%HELPERS%" -Action SetAutostart -ExePath "%EXE_PATH%" -AppName "%APP_NAME%"
if !errorlevel! equ 0 (
  set "AUTOSTART_OK=1"
) else (
  echo     Resultado: FALLO
  set "ERR=1"
)
echo.

echo Verificacion del Registro...
powershell -NoProfile -ExecutionPolicy Bypass -File "%HELPERS%" -Action Verify -AppName "%APP_NAME%"
set "REG_OK=!errorlevel!"
echo.

echo ==================================================
if "!ERR!"=="0" if "!SHORTCUT_OK!"=="1" if "!AUTOSTART_OK!"=="1" if "!REG_OK!"=="0" (
  echo        CONFIGURACION COMPLETADA
  echo ==================================================
  echo.
  echo Accesos directos creados : !COUNT_CREATED!
  echo Inicio automatico        : OK
  echo System Tray              : Configurado ^(flag --autostart^)
  echo.
  echo Rutas de los accesos directos:
  if exist "%LNK_DESKTOP%" echo   - %LNK_DESKTOP%
  if exist "%LNK_APP%"     echo   - %LNK_APP%
  if exist "%LNK_START%"   echo   - %LNK_START%
  echo.
  echo Busque el icono "Ambilight Control" en el Escritorio
  echo o en el Menu Inicio.
  echo.
  echo Al reiniciar Windows la aplicacion se iniciara
  echo minimizada en la bandeja del sistema.
) else (
  echo        CONFIGURACION CON AVISOS
  echo ==================================================
  echo.
  if "!SHORTCUT_OK!"=="1" (echo Acceso directo     : OK) else (echo Acceso directo     : FALLO)
  if "!AUTOSTART_OK!"=="1" (echo Inicio automatico  : OK) else (echo Inicio automatico  : FALLO)
  if "!REG_OK!"=="0" (echo Verificacion Reg   : OK) else (echo Verificacion Reg   : FALLO)
  echo.
  echo Revise los mensajes ERROR / FALLO de arriba.
  echo Puede volver a ejecutar este Setup sin riesgo
  echo ^(es idempotente^).
)
echo.
echo --------------------------------------------------
echo  Presione ENTER para cerrar...
echo --------------------------------------------------
pause >nul
exit /b !ERR!
