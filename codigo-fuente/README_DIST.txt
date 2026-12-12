Ambilight Control — Distribución portable
=========================================

Requisitos
----------
- Windows 10 / 11 (64-bit)
- Drivers del dispositivo USB (CH340 u otros según el modelo) si el sistema
  no los detecta automáticamente.

Primera vez
-----------
1. Copie la carpeta completa a cualquier ubicación (por ejemplo
   C:\Aplicaciones\AmbilightControl\ o una unidad USB).
2. Ejecute "Setup Application.bat".
3. Lea el mensaje y pulse una tecla.
4. Se creará el acceso directo en el Escritorio y se configurará el
   inicio automático con Windows (minimizado en la bandeja del sistema).

Uso diario
----------
- Doble clic en el acceso directo "Ambilight Control" del Escritorio, o
- Ejecutar ambilight-control.exe directamente.

Al iniciar Windows la aplicación arranca sola, minimizada en la bandeja
del sistema. Haga clic en el icono de la bandeja para abrir la ventana.

Reconfigurar / mover la carpeta
------------------------------
Si mueve la carpeta a otra ruta, vuelva a ejecutar "Setup Application.bat".
El Setup es idempotente: detecta y reemplaza accesos directos y entradas
antiguas sin crear duplicados.

Desinstalar el inicio automático
--------------------------------
Abra el Editor del Registro (regedit) y elimine la entrada:

  HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Run
  → AmbilightControl

O borre el acceso directo del Escritorio. La carpeta de la aplicación
se puede eliminar libremente.

Perfiles y configuración
------------------------
Se guardan en la subcarpeta "profiles\" junto al ejecutable
(portable). Puede copiar esa carpeta para respaldar o transferir perfiles.

Notas técnicas
--------------
- No requiere Python ni pip instalados en el sistema.
- Todas las dependencias van incluidas en la carpeta.
- Una sola instancia (si ya está abierta, no se lanza otra).
- Inicio con Windows usa el flag --autostart → bandeja del sistema.
