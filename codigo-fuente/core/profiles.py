"""
core/profiles.py
Perfiles de Ambilight Control — un archivo por perfil.

Ubicación:  <raíz de la app>/profiles/
Formato:    <nombre>.ambilight.json

Solo se leen archivos con:
  - extensión  .ambilight.json
  - campo JSON "format": "ambilight_profile"

Así se pueden copiar/crear perfiles a mano sin que la app interprete
basura u otros JSON de la carpeta.

settings.json sigue siendo la config de sesión (perfil activo, tamaño ventana).
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

DEFAULT_PROFILE_NAME = "Default Profile"

# Identificador obligatorio en cada archivo de perfil
PROFILE_FORMAT = "ambilight_profile"
PROFILE_FORMAT_VERSION = 1
PROFILE_EXTENSION = ".ambilight.json"

from .app_paths import app_root, profiles_dir as _profiles_dir_from_paths

# Compatibilidad: _APP_ROOT apunta a la raíz escribible (junto al .exe si está frozen)
_APP_ROOT = app_root()

# Claves de configuración que forman un perfil completo
PROFILE_CONFIG_KEYS = (
    "mode",
    "motor_running",
    "monitor_index",
    "resolution",
    "region",
    "fps_target",
    "capture_mode",
    "brightness",
    "brightness_gain",
    "saturation",
    "saturation_gain",
    "smoothing",
    "gamma",
    "color_temp",
    "red_gain", "green_gain", "blue_gain",
    "blur",
    "blackbars_enabled", "blackbars_mode", "blackbars_threshold",
    "blackbars_stable", "blackbars_unknown", "blackbars_inconsist", "blackbars_border",
    "top_leds", "right_leds", "bottom_leds", "left_leds",
    "top_enabled", "right_enabled", "bottom_enabled", "left_enabled",
    "top_inv", "right_inv", "bottom_inv", "left_inv",
    "top_color", "right_color", "bottom_color", "left_color",
)


# Tipos esperados. Un perfil editado a mano con otro tipo ("gamma": null, texto…)
# conserva el valor predeterminado en vez de romper el arranque de la app.
_FLOAT_KEYS = frozenset((
    "brightness", "brightness_gain", "saturation", "saturation_gain", "smoothing",
    "gamma", "red_gain", "green_gain", "blue_gain", "blur", "blackbars_threshold",
))
_INT_KEYS = frozenset((
    "fps_target", "monitor_index", "color_temp",
    "top_leds", "right_leds", "bottom_leds", "left_leds",
    "blackbars_stable", "blackbars_unknown", "blackbars_inconsist", "blackbars_border",
))


def _atomic_write_text(path: Path, text: str) -> None:
    """
    Escribe a <archivo>.tmp y lo sustituye de una vez (os.replace).
    Si el PC se apaga a mitad, queda el archivo anterior intacto en vez de
    uno vacío o truncado.
    """
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _profiles_dir() -> Path:
    """Carpeta profiles/ en la raíz de la aplicación (escribible)."""
    return _profiles_dir_from_paths()


def profiles_dir() -> Path:
    """Ruta pública de la carpeta de perfiles."""
    return _profiles_dir()


# Nota: _settings_file() se resuelve en tiempo de llamada vía _profiles_dir()
# para respetar la ubicación actual del ejecutable portable.
def _settings_file() -> Path:
    return _profiles_dir() / "settings.json"


def _legacy_profiles_file() -> Path:
    return _profiles_dir() / "profiles.json"


def _default_profile_config() -> dict:
    """Config mínima del perfil por defecto (valores de la especificación)."""
    return {
        "mode": "ambilight",
        "motor_running": False,  # estado del motor al guardar
        "monitor_index": 1,
        "resolution": "Pantalla completa",
        "region": None,
        "top_leds": 32,
        "right_leds": 17,
        "bottom_leds": 0,
        "left_leds": 17,
        "top_enabled": True,
        "right_enabled": True,
        "bottom_enabled": False,
        "left_enabled": True,
        "top_inv": False,
        "right_inv": True,
        "bottom_inv": False,
        "left_inv": False,
        "top_color": [255, 0, 128],
        "right_color": [255, 0, 128],
        "bottom_color": [255, 0, 128],
        "left_color": [255, 0, 128],
        "fps_target": 30,
        "capture_mode": "auto",
        "brightness": 0.50,
        "brightness_gain": 1.0,
        "saturation": 2.0,
        "saturation_gain": 2.0,
        "smoothing": 0.80,
        "gamma": 2.0,
        "color_temp": 6500,
        "red_gain": 1.0,
        "green_gain": 1.0,
        "blue_gain": 1.0,
        "blur": 0.15,
        "blackbars_enabled": False,
        "blackbars_mode": "Predeterminado",
        "blackbars_threshold": 0.05,
        "blackbars_stable": 50,
        "blackbars_unknown": 600,
        "blackbars_inconsist": 10,
        "blackbars_border": 1,
    }


def _sanitize_filename(name: str) -> str:
    """Nombre de archivo seguro a partir del nombre de perfil."""
    s = (name or "").strip()
    # Quitar caracteres inválidos en Windows/Unix
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", s)
    s = s.strip(" .")
    if not s:
        s = "perfil"
    # Evitar nombres reservados de Windows
    if s.upper() in {
        "CON", "PRN", "AUX", "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }:
        s = f"_{s}"
    return s[:80]


def _profile_path(name: str) -> Path:
    return _profiles_dir() / f"{_sanitize_filename(name)}{PROFILE_EXTENSION}"


def _normalize_config(raw: dict) -> dict:
    """Fusiona con defaults y deja solo claves conocidas + valores saneados."""
    base = _default_profile_config()
    if not isinstance(raw, dict):
        return base
    out = dict(base)
    for k in PROFILE_CONFIG_KEYS:
        if k not in raw:
            continue
        v = raw[k]
        if k == "region" and v is not None:
            if not isinstance(v, dict):
                continue
            try:
                out["region"] = {
                    "left": int(v["left"]),
                    "top": int(v["top"]),
                    "width": int(v["width"]),
                    "height": int(v["height"]),
                }
            except (KeyError, TypeError, ValueError):
                out["region"] = None
        elif k.endswith("_color"):
            # Tres enteros o se queda el predeterminado (un None llegaba a la UI)
            try:
                out[k] = [int(v[0]), int(v[1]), int(v[2])]
            except (TypeError, ValueError, IndexError, KeyError):
                pass
        elif k in _FLOAT_KEYS:
            try:
                f = float(v)
                if math.isfinite(f):
                    out[k] = f
            except (TypeError, ValueError):
                pass
        elif k in _INT_KEYS:
            try:
                f = float(v)
                if math.isfinite(f):
                    out[k] = int(f)
            except (TypeError, ValueError):
                pass
        elif k.endswith("_enabled") or k.endswith("_inv") or k == "motor_running":
            out[k] = bool(v)
        elif k == "capture_mode":
            out[k] = str(v).lower() if str(v).lower() in ("auto", "gdi", "dxgi") else "auto"
        elif k in ("mode", "resolution", "blackbars_mode"):
            out[k] = str(v) if v is not None else base.get(k, "")
        else:
            out[k] = v
    return out


def _is_valid_profile_document(data) -> bool:
    """Valida que el JSON sea un documento de perfil Ambilight."""
    if not isinstance(data, dict):
        return False
    if data.get("format") != PROFILE_FORMAT:
        return False
    cfg = data.get("config")
    if cfg is None and any(k in data for k in PROFILE_CONFIG_KEYS):
        # Formato plano tolerado (solo config, sin envoltorio)
        return True
    return isinstance(cfg, dict)


def _extract_config(data: dict) -> dict:
    """Obtiene el dict de config desde documento envuelto o plano."""
    if isinstance(data.get("config"), dict):
        return _normalize_config(data["config"])
    return _normalize_config(data)


def _read_profile_file(path: Path) -> Optional[tuple[str, dict]]:
    """
    Lee un .ambilight.json.
    Retorna (nombre, config) o None si no es válido.
    """
    try:
        text = path.read_text(encoding="utf-8")
        data = json.loads(text)
    except Exception as e:
        logger.warning(f"Perfil ilegible '{path.name}': {e}")
        return None

    if not _is_valid_profile_document(data):
        logger.warning(
            f"Archivo ignorado (no es perfil Ambilight): {path.name}"
        )
        return None

    name = ""
    if isinstance(data, dict):
        name = str(data.get("name") or "").strip()
    if not name:
        # Nombre desde el archivo: "Mi Perfil.ambilight.json" → "Mi Perfil"
        name = path.name
        if name.lower().endswith(PROFILE_EXTENSION):
            name = name[: -len(PROFILE_EXTENSION)]
        name = name.strip() or path.stem

    cfg = _extract_config(data)
    return name, cfg


def _write_profile_file(name: str, config_dict: dict) -> Path:
    """Escribe un perfil en su propio archivo .ambilight.json."""
    path = _profile_path(name)
    cfg = _normalize_config(config_dict)
    doc = {
        "format": PROFILE_FORMAT,
        "format_version": PROFILE_FORMAT_VERSION,
        "name": name,
        "config": cfg,
    }
    _atomic_write_text(path, json.dumps(doc, indent=2, ensure_ascii=False))
    return path


def _migrate_legacy_profiles() -> None:
    """
    Si existe el antiguo profiles.json (todos en un solo archivo),
    migra cada entrada a su .ambilight.json y renombra el legado.
    """
    if not _legacy_profiles_file().exists():
        return
    try:
        data = json.loads(_legacy_profiles_file().read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return
        for name, cfg in data.items():
            if not isinstance(name, str) or not name.strip():
                continue
            if not isinstance(cfg, dict):
                continue
            path = _profile_path(name.strip())
            if path.exists():
                continue  # no sobrescribir si ya hay archivo individual
            try:
                _write_profile_file(name.strip(), cfg)
                logger.info(f"Migrado perfil legado -> {path.name}")
            except Exception as e:
                logger.error(f"No se pudo migrar '{name}': {e}")
        # Renombrar legado para no re-migrar
        bak = _legacy_profiles_file().with_suffix(".json.bak")
        try:
            _legacy_profiles_file().rename(bak)
        except Exception:
            pass
    except Exception as e:
        logger.error(f"Error migrando profiles.json legado: {e}")


def load_all_profiles(ensure_default: bool = True) -> dict:
    """
    Escanea profiles/*.ambilight.json y retorna {nombre: config}.
    Solo archivos con format=ambilight_profile.
    """
    _migrate_legacy_profiles()
    result: dict[str, dict] = {}
    directory = _profiles_dir()
    try:
        files = sorted(directory.glob(f"*{PROFILE_EXTENSION}"))
    except Exception as e:
        logger.error(f"No se pudo listar perfiles: {e}")
        files = []

    for path in files:
        parsed = _read_profile_file(path)
        if parsed is None:
            continue
        name, cfg = parsed
        # Si hay colisión de nombre, gana el primero (orden alfabético de archivo)
        if name not in result:
            result[name] = cfg

    if not result and ensure_default:
        save_profile(DEFAULT_PROFILE_NAME, _default_profile_config())
        result = {DEFAULT_PROFILE_NAME: _default_profile_config()}
    return result


def ensure_default_profile() -> None:
    """Si no hay perfiles válidos, crea Default Profile."""
    profiles = load_all_profiles(ensure_default=False)
    if not profiles:
        save_profile(DEFAULT_PROFILE_NAME, _default_profile_config())


def save_profile(name: str, config_dict: dict) -> bool:
    """Guarda o actualiza un perfil en su propio archivo .ambilight.json."""
    name = (name or "").strip()
    if not name:
        return False
    try:
        path = _write_profile_file(name, config_dict)
        logger.info(f"Perfil guardado: {path.name}")
        return True
    except Exception as e:
        logger.error(f"Error guardando perfil '{name}': {e}")
        return False


def load_profile(name: str) -> Optional[dict]:
    """Carga un perfil por nombre (busca en archivos individuales)."""
    name = (name or "").strip()
    if not name:
        return None

    # 1) Ruta esperada por nombre sanitizado
    path = _profile_path(name)
    if path.exists():
        parsed = _read_profile_file(path)
        if parsed is not None:
            return parsed[1]

    # 2) Buscar por campo "name" o stem en todos los archivos
    for p in _profiles_dir().glob(f"*{PROFILE_EXTENSION}"):
        parsed = _read_profile_file(p)
        if parsed is None:
            continue
        n, cfg = parsed
        if n == name or p.stem == _sanitize_filename(name):
            return cfg

    return None


def delete_profile(name: str) -> bool:
    """Elimina el archivo del perfil. Si no queda ninguno, recrea Default.
    Default Profile nunca se puede eliminar.
    """
    name = (name or "").strip()
    if not name:
        return False
    if name == DEFAULT_PROFILE_NAME:
        logger.warning("No se puede eliminar Default Profile")
        return False
    try:
        removed = False
        path = _profile_path(name)
        if path.exists():
            path.unlink()
            removed = True
        # También borrar si el nombre está solo dentro del JSON
        for p in list(_profiles_dir().glob(f"*{PROFILE_EXTENSION}")):
            parsed = _read_profile_file(p)
            if parsed and parsed[0] == name:
                try:
                    p.unlink()
                    removed = True
                except Exception:
                    pass
        if not removed:
            return False
        # Si no queda ninguno, recrear default
        remaining = load_all_profiles(ensure_default=False)
        if not remaining:
            save_profile(DEFAULT_PROFILE_NAME, _default_profile_config())
        return True
    except Exception as e:
        logger.error(f"Error eliminando perfil '{name}': {e}")
        return False


def list_profile_names() -> list[str]:
    """Nombres de perfiles ordenados (Default Profile primero si existe)."""
    names = list(load_all_profiles().keys())
    if DEFAULT_PROFILE_NAME in names:
        names.remove(DEFAULT_PROFILE_NAME)
        names = [DEFAULT_PROFILE_NAME] + sorted(names, key=str.lower)
    else:
        names = sorted(names, key=str.lower)
    return names


def save_settings(settings: dict) -> bool:
    """Guarda la configuración de sesión (perfil activo, tamaño ventana, …)."""
    try:
        _atomic_write_text(_settings_file(),
                           json.dumps(settings, indent=2, ensure_ascii=False))
        return True
    except Exception as e:
        logger.error(f"Error guardando configuración: {e}")
        return False


def load_settings() -> dict:
    """Carga la configuración de sesión."""
    try:
        if _settings_file().exists():
            data = json.loads(_settings_file().read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception as e:
        logger.error(f"Error leyendo configuración: {e}")
    return {}
