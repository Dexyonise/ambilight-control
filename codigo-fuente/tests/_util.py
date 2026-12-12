"""Utilidades comunes de las pruebas: nunca se toca profiles/ ni logs/ reales."""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def use_temp_app_root() -> Path:
    """Redirige app_root() (perfiles, settings, game_rules, logs) a una carpeta temporal."""
    import core.app_paths as ap
    tmp = Path(tempfile.mkdtemp(prefix="ambilight_test_"))
    ap.app_root = lambda: tmp
    return tmp


def no_device():
    """El motor real arranca con --no-device: las pruebas nunca abren la tira."""
    import functools
    from unittest import mock
    from core import rust_core
    return mock.patch.object(
        rust_core, "RustCore",
        functools.partial(rust_core.RustCore, args=("--no-device",)),
    )
