"""
core/log_file.py
Log en disco: logs/ambilight.log junto al exe (o al proyecto en desarrollo).

El archivo dura lo que dura la sesión de Windows: al arrancar, si el arranque
del sistema o el inicio de sesión del usuario cambiaron desde que se escribió,
se vacía. Si es la misma sesión (p. ej. la app se cerró y se volvió a abrir),
se sigue escribiendo al final.
"""
from __future__ import annotations

import ctypes
import logging
import sys
import time
from ctypes import wintypes

from .app_paths import app_root

_HEADER_PREFIX = "# sesion "
_BOOT_TOLERANCE_S = 10   # el boot calculado varía unos ms entre lecturas


def _boot_time() -> int:
    ticks_ms = ctypes.windll.kernel32.GetTickCount64
    ticks_ms.restype = ctypes.c_ulonglong
    return int(time.time() - ticks_ms() / 1000)


class _WTSINFOW(ctypes.Structure):
    _fields_ = [
        ("State", ctypes.c_int),
        ("SessionId", wintypes.DWORD),
        ("IncomingBytes", wintypes.DWORD),
        ("OutgoingBytes", wintypes.DWORD),
        ("IncomingFrames", wintypes.DWORD),
        ("OutgoingFrames", wintypes.DWORD),
        ("IncomingCompressedBytes", wintypes.DWORD),
        ("OutgoingCompressedBytes", wintypes.DWORD),
        ("WinStationName", wintypes.WCHAR * 32),
        ("Domain", wintypes.WCHAR * 17),
        ("UserName", wintypes.WCHAR * 21),
        ("ConnectTime", ctypes.c_longlong),
        ("DisconnectTime", ctypes.c_longlong),
        ("LastInputTime", ctypes.c_longlong),
        ("LogonTime", ctypes.c_longlong),
        ("CurrentTime", ctypes.c_longlong),
    ]


def _logon_time() -> int:
    """LogonTime (FILETIME) de la sesión actual; 0 si no se puede leer."""
    wts = ctypes.windll.wtsapi32
    buf = ctypes.c_void_p()
    size = wintypes.DWORD()
    WTSSessionInfo = 24
    if not wts.WTSQuerySessionInformationW(None, wintypes.DWORD(-1 & 0xFFFFFFFF),
                                           WTSSessionInfo, ctypes.byref(buf),
                                           ctypes.byref(size)):
        return 0
    try:
        return ctypes.cast(buf, ctypes.POINTER(_WTSINFOW)).contents.LogonTime
    finally:
        wts.WTSFreeMemory(buf)


def _same_session(header: str, boot: int, logon: int) -> bool:
    try:
        old_boot, old_logon = header[len(_HEADER_PREFIX):].split()
        return abs(int(old_boot) - boot) <= _BOOT_TOLERANCE_S and int(old_logon) == logon
    except ValueError:
        return False


def install(level: int = logging.DEBUG) -> None:
    """Añade al logger raíz un handler que escribe en logs/ambilight.log."""
    try:
        log_dir = app_root() / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        path = log_dir / "ambilight.log"

        boot, logon = (_boot_time(), _logon_time()) if sys.platform == "win32" else (0, 0)
        header = f"{_HEADER_PREFIX}{boot} {logon}"

        mode = "w"
        if path.exists():
            with open(path, encoding="utf-8", errors="replace") as f:
                if _same_session(f.readline().strip(), boot, logon):
                    mode = "a"

        handler = logging.FileHandler(path, mode=mode, encoding="utf-8")
        if mode == "w":
            handler.stream.write(header + "\n")
        handler.setLevel(level)
        handler.setFormatter(logging.Formatter(
            "[%(asctime)s] %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S"))
        logging.getLogger().addHandler(handler)
        logging.getLogger(__name__).info("── App iniciada (log en %s) ──", path)
    except Exception as e:  # el log en disco nunca debe impedir arrancar
        logging.getLogger(__name__).warning("No se pudo abrir el log en disco: %s", e)
