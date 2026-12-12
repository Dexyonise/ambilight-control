"""
core/app_paths.py
Resolución de rutas para ejecución normal y empaquetada (PyInstaller).

- resource_root(): archivos de solo lectura (assets, etc.)
- app_root(): carpeta base de la distribución (junto al .exe cuando está frozen)
- profiles_dir(): datos escribibles del usuario (perfiles + settings)
"""
from __future__ import annotations

import sys
from pathlib import Path


def _is_frozen() -> bool:
    return getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")


def resource_root() -> Path:
    """
    Raíz de recursos empaquetados (solo lectura).
    En PyInstaller onedir/onefile apunta a sys._MEIPASS.
    En desarrollo: carpeta que contiene main.py / core / ui / assets.
    """
    if _is_frozen():
        return Path(sys._MEIPASS)
    # core/app_paths.py → parent = core → parent = raíz del proyecto
    return Path(__file__).resolve().parent.parent


def app_root() -> Path:
    """
    Carpeta base de la aplicación (escribible / portable).
    - Frozen: directorio que contiene AmbilightControl.exe
    - Desarrollo: raíz del proyecto (junto a main.py)
    """
    if _is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def assets_dir() -> Path:
    return resource_root() / "assets"


def profiles_dir() -> Path:
    """Carpeta de perfiles y settings (siempre escribible, junto al exe o proyecto)."""
    d = app_root() / "profiles"
    d.mkdir(parents=True, exist_ok=True)
    return d
