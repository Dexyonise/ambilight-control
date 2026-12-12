"""
core/monitors.py
Lista de monitores (nombre EDID, puerto, geometría) con WinAPI + mss.

Vive aparte de capture.py para que el proceso de la UI pueda listar monitores
sin importar numpy (~10 MB de memoria privada que la UI no usa para nada más).
"""

from __future__ import annotations

import logging
import sys
from typing import Callable, Optional

logger = logging.getLogger(__name__)

# Códigos D3DKMDT_VIDEO_OUTPUT_TECHNOLOGY → nombre legible del puerto
_OUTPUT_TECH = {
    0:  "VGA",
    1:  "S-Video",
    2:  "Composite",
    3:  "Component",
    4:  "DVI",
    5:  "HDMI",
    6:  "LVDS",
    8:  "D-JPN",
    9:  "SDI",
    10: "DisplayPort",
    11: "DisplayPort (emb.)",
    12: "UDI",
    13: "UDI (emb.)",
    14: "SDTV Dongle",
    15: "Miracast",
    16: "Indirect",
    2147483648: "Interno",  # D3DKMDT_VOT_INTERNAL
}


def _get_windows_display_info() -> list[dict]:
    """
    Obtiene nombre amigable (EDID) y puerto de conexión de cada monitor activo
    usando QueryDisplayConfig / DisplayConfigGetDeviceInfo (WinAPI puro, sin deps).
    Retorna lista de dicts: {name, port, left, top, width, height}
    """
    if sys.platform != "win32":
        return []

    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32

    # Constantes
    QDC_ONLY_ACTIVE_PATHS = 0x00000002
    DISPLAYCONFIG_DEVICE_INFO_GET_TARGET_NAME = 2
    DISPLAYCONFIG_OUTPUT_TECHNOLOGY_OTHER = -1

    class LUID(ctypes.Structure):
        _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

    class DISPLAYCONFIG_PATH_SOURCE_INFO(ctypes.Structure):
        _fields_ = [
            ("adapterId", LUID),
            ("id", wintypes.UINT),
            ("modeInfoIdx", wintypes.UINT),
            ("statusFlags", wintypes.UINT),
        ]

    class DISPLAYCONFIG_PATH_TARGET_INFO(ctypes.Structure):
        _fields_ = [
            ("adapterId", LUID),
            ("id", wintypes.UINT),
            ("modeInfoIdx", wintypes.UINT),
            ("outputTechnology", wintypes.UINT),
            ("rotation", wintypes.UINT),
            ("scaling", wintypes.UINT),
            ("refreshRate", wintypes.UINT * 2),  # numerator, denominator
            ("scanLineOrdering", wintypes.UINT),
            ("targetAvailable", wintypes.BOOL),
            ("statusFlags", wintypes.UINT),
        ]

    class DISPLAYCONFIG_PATH_INFO(ctypes.Structure):
        _fields_ = [
            ("sourceInfo", DISPLAYCONFIG_PATH_SOURCE_INFO),
            ("targetInfo", DISPLAYCONFIG_PATH_TARGET_INFO),
            ("flags", wintypes.UINT),
        ]

    class DISPLAYCONFIG_RATIONAL(ctypes.Structure):
        _fields_ = [("Numerator", wintypes.UINT), ("Denominator", wintypes.UINT)]

    class DISPLAYCONFIG_2DREGION(ctypes.Structure):
        _fields_ = [("cx", wintypes.UINT), ("cy", wintypes.UINT)]

    class DISPLAYCONFIG_VIDEO_SIGNAL_INFO(ctypes.Structure):
        _fields_ = [
            ("pixelRate", ctypes.c_uint64),
            ("hSyncFreq", DISPLAYCONFIG_RATIONAL),
            ("vSyncFreq", DISPLAYCONFIG_RATIONAL),
            ("activeSize", DISPLAYCONFIG_2DREGION),
            ("totalSize", DISPLAYCONFIG_2DREGION),
            ("videoStandard", wintypes.UINT),
            ("scanLineOrdering", wintypes.UINT),
        ]

    class DISPLAYCONFIG_TARGET_MODE(ctypes.Structure):
        _fields_ = [("targetVideoSignalInfo", DISPLAYCONFIG_VIDEO_SIGNAL_INFO)]

    class DISPLAYCONFIG_SOURCE_MODE(ctypes.Structure):
        _fields_ = [
            ("width", wintypes.UINT),
            ("height", wintypes.UINT),
            ("pixelFormat", wintypes.UINT),
            ("position", wintypes.POINT),
        ]

    class DISPLAYCONFIG_MODE_INFO_UNION(ctypes.Union):
        _fields_ = [
            ("targetMode", DISPLAYCONFIG_TARGET_MODE),
            ("sourceMode", DISPLAYCONFIG_SOURCE_MODE),
        ]

    class DISPLAYCONFIG_MODE_INFO(ctypes.Structure):
        _fields_ = [
            ("infoType", wintypes.UINT),
            ("id", wintypes.UINT),
            ("adapterId", LUID),
            ("u", DISPLAYCONFIG_MODE_INFO_UNION),
        ]

    class DISPLAYCONFIG_DEVICE_INFO_HEADER(ctypes.Structure):
        _fields_ = [
            ("type", wintypes.UINT),
            ("size", wintypes.UINT),
            ("adapterId", LUID),
            ("id", wintypes.UINT),
        ]

    class DISPLAYCONFIG_TARGET_DEVICE_NAME_FLAGS(ctypes.Structure):
        _fields_ = [("value", wintypes.UINT)]

    class DISPLAYCONFIG_TARGET_DEVICE_NAME(ctypes.Structure):
        _fields_ = [
            ("header", DISPLAYCONFIG_DEVICE_INFO_HEADER),
            ("flags", DISPLAYCONFIG_TARGET_DEVICE_NAME_FLAGS),
            ("outputTechnology", wintypes.UINT),
            ("edidManufactureId", wintypes.USHORT),
            ("edidProductCodeId", wintypes.USHORT),
            ("connectorInstance", wintypes.UINT),
            ("monitorFriendlyDeviceName", wintypes.WCHAR * 64),
            ("monitorDevicePath", wintypes.WCHAR * 128),
        ]

    # Tamaño de buffers
    path_count = wintypes.UINT()
    mode_count = wintypes.UINT()
    flags = QDC_ONLY_ACTIVE_PATHS

    res = user32.GetDisplayConfigBufferSizes(flags, ctypes.byref(path_count), ctypes.byref(mode_count))
    if res != 0:
        return []

    paths = (DISPLAYCONFIG_PATH_INFO * path_count.value)()
    modes = (DISPLAYCONFIG_MODE_INFO * mode_count.value)()

    res = user32.QueryDisplayConfig(
        flags,
        ctypes.byref(path_count),
        paths,
        ctypes.byref(mode_count),
        modes,
        None,
    )
    if res != 0:
        return []

    DISPLAYCONFIG_MODE_INFO_TYPE_SOURCE = 1
    results = []

    for i in range(path_count.value):
        path = paths[i]
        # Nombre amigable + tecnología de salida
        name_info = DISPLAYCONFIG_TARGET_DEVICE_NAME()
        name_info.header.size = ctypes.sizeof(DISPLAYCONFIG_TARGET_DEVICE_NAME)
        name_info.header.adapterId = path.targetInfo.adapterId
        name_info.header.id = path.targetInfo.id
        name_info.header.type = DISPLAYCONFIG_DEVICE_INFO_GET_TARGET_NAME

        r = user32.DisplayConfigGetDeviceInfo(ctypes.byref(name_info))
        if r != 0:
            friendly = f"Monitor {i + 1}"
            tech = path.targetInfo.outputTechnology
        else:
            friendly = (name_info.monitorFriendlyDeviceName or "").strip() or f"Monitor {i + 1}"
            tech = name_info.outputTechnology if name_info.outputTechnology else path.targetInfo.outputTechnology

        port = _OUTPUT_TECH.get(tech, f"Puerto {tech}" if tech not in (0, 0xFFFFFFFF) else "Desconocido")

        # Posición y tamaño desde source mode
        left = top = width = height = 0
        src_idx = path.sourceInfo.modeInfoIdx
        # modeInfoIdx puede estar empaquetado; los 16 bits bajos son el índice
        src_mode_idx = src_idx & 0xFFFF
        if src_mode_idx < mode_count.value:
            mode = modes[src_mode_idx]
            if mode.infoType == DISPLAYCONFIG_MODE_INFO_TYPE_SOURCE:
                width = mode.u.sourceMode.width
                height = mode.u.sourceMode.height
                left = mode.u.sourceMode.position.x
                top = mode.u.sourceMode.position.y

        results.append({
            "name": friendly,
            "port": port,
            "left": left,
            "top": top,
            "width": width,
            "height": height,
        })

    return results


def _match_display_info(mss_mon: dict, win_infos: list[dict], used: set) -> tuple[str, str]:
    """Empareja un monitor mss con la info de Windows por posición/tamaño."""
    # 1) Coincidencia exacta de geometría
    for idx, info in enumerate(win_infos):
        if idx in used:
            continue
        if (info["left"] == mss_mon["left"]
                and info["top"] == mss_mon["top"]
                and info["width"] == mss_mon["width"]
                and info["height"] == mss_mon["height"]):
            used.add(idx)
            return info["name"], info["port"]
    # 2) Coincidencia por tamaño
    for idx, info in enumerate(win_infos):
        if idx in used:
            continue
        if info["width"] == mss_mon["width"] and info["height"] == mss_mon["height"]:
            used.add(idx)
            return info["name"], info["port"]
    # 3) Siguiente disponible por orden
    for idx, info in enumerate(win_infos):
        if idx not in used:
            used.add(idx)
            return info["name"], info["port"]
    return "", ""


def list_monitors(mss_monitors: list, log_cb: Callable, silent: bool = False) -> list[dict]:
    """mss_monitors: sct.monitors ([0] = escritorio completo, [1..] = monitores)."""
    monitors = []
    win_infos = _get_windows_display_info() if sys.platform == "win32" else []
    used: set = set()

    for i, mon in enumerate(mss_monitors[1:], start=1):
        name, port = _match_display_info(mon, win_infos, used)
        if not name:
            name = f"Monitor {i}"
        if not port:
            port = "Desconocido"
        # Normalizar puertos emb. / internos
        if port.startswith("DisplayPort"):
            port = "DisplayPort"
        w, h = int(mon["width"]), int(mon["height"])
        resolution = f"{w}x{h}"

        monitors.append({
            "index": i,
            "name":  f"{name} | {port} | {resolution}",   # Nombre | Puerto | Resolución
            "friendly_name": name,
            "port": port,
            "resolution": resolution,
            "left":   mon["left"],
            "top":    mon["top"],
            "width":  w,
            "height": h,
        })
    if not silent:
        log_cb(f"Monitores detectados: {len(monitors)}", "INFO")
        for m in monitors:
            log_cb(f"  -> {m['name']}", "INFO")
    return monitors


class MonitorLister:
    """Lo único que la UI necesita de la captura: listar monitores."""

    def __init__(self, log_callback: Optional[Callable] = None):
        self.log_cb = log_callback or (lambda msg, level="INFO": logger.info(msg))

    def get_monitors(self, silent: bool = False) -> list[dict]:
        try:
            import mss
            with mss.mss() as sct:
                return list_monitors(sct.monitors, self.log_cb, silent)
        except Exception as e:
            self.log_cb(f"get_monitors error: {e}", "WARNING")
            return []

    def release(self):
        pass
