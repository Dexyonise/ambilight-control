"""
core/device.py
Gestión de dispositivos LED Skydimo: detección, conexión y envío de frames.
Soporta tanto Serial (CDC) como HID (USB RAW).

OPTIMIZACIONES v4:
  - write_timeout=0 en Serial → escritura no bloqueante (como NtWriteFile async en Skydimo).
  - reset_output_buffer() expuesto para que SerialWorker pueda hacer PurgeComm tras stall.
  - _lock de envío eliminado del hot path: el SerialWorker es el único escritor serial
    (single-producer), así que el lock solo protege la conexión/desconexión.
  - Timeout de lectura en probe reducido a 0.5 s (era 1.0 s) para acelerar escaneo.
"""

import logging
import sys
import threading
from dataclasses import dataclass
from typing import Optional, Callable

logger = logging.getLogger(__name__)


@dataclass
class SkydimoDevice:
    port: str
    model: str = "Unknown"
    serial_id: str = "000000"
    device_type: str = "serial"       # "serial" | "hid"
    led_count: int = 66
    is_connected: bool = False
    _serial_conn = None
    _hid_device = None


class DeviceManager:
    """Gestiona la detección y comunicación con dispositivos Skydimo."""

    def __init__(self, log_callback: Optional[Callable] = None):
        self.log_cb = log_callback or (lambda msg, level="INFO": logger.info(msg))
        self.current_device: Optional[SkydimoDevice] = None
        # Lock solo para connect/disconnect — NO para send_frame (single-writer pattern)
        self._conn_lock = threading.Lock()
        self._perm_denied_ports: set = set()

    # ── Detección ─────────────────────────────────────────────────────────────

    def scan_devices(
        self,
        skip_active_port: bool = True,
        quiet: bool = False,
    ) -> list[SkydimoDevice]:
        """
        quiet=True: sin logs por puerto (solo INFO al encontrar dispositivo
        o ERROR si falla algo importante). Usar con conexión ya estable.
        """
        found = []
        found += self._scan_serial(skip_active_port=skip_active_port, quiet=quiet)
        found += self._scan_hid(quiet=quiet)
        return found

    def _scan_serial(
        self,
        skip_active_port: bool = True,
        quiet: bool = False,
    ) -> list[SkydimoDevice]:
        """
        Cadena de identificación tipo Skydimo:

          1) SetupAPI — clase "Ports" (solo COM presentes)
          2) Instance ID — filtro VID/PID exactos (QinHeng / Skydimo)
          3) CfgMgr32 — nodo PnP activo (DN_STARTED, problem=0)
          4) Registro — PortName (COMx) desde DIREG_DEV
          5) Probe protocolo Moni-A (apertura breve + respuesta SK…)

        Fallback: pyserial.list_ports si SetupAPI no está disponible.
        """
        devices = []
        already_connected = (
            self.current_device and self.current_device.device_type == "serial"
        )
        active_port = self.current_device.port if already_connected else None

        # ── Pasos 1–4: candidatos COM vía SetupAPI ──────────────────────────
        candidates: list[dict] = []
        if sys.platform == "win32":
            try:
                candidates = self._setupapi_skydimo_com_ports(quiet=quiet)
            except Exception as e:
                if not quiet:
                    self.log_cb(f"SetupAPI scan falló, fallback pyserial: {e}", "DEBUG")
                candidates = []

        if not candidates:
            candidates = self._pyserial_skydimo_candidates(quiet=quiet)

        if not quiet:
            self.log_cb(
                f"Candidatos Skydimo (COM): {len(candidates)}",
                "DEBUG",
            )

        seen_ports: set[str] = set()
        for cand in candidates:
            port = cand.get("port") or ""
            if not port or port in seen_ports:
                continue
            seen_ports.add(port)

            if active_port and port == active_port and skip_active_port:
                devices.append(self.current_device)
                continue

            if port in self._perm_denied_ports:
                continue

            if not quiet:
                self.log_cb(
                    f"  Probando {port} "
                    f"(VID={cand.get('vid')} PID={cand.get('pid')})",
                    "DEBUG",
                )

            # Paso 5: apertura + protocolo (solo candidatos ya filtrados)
            dev = self._probe_serial_port(port, quiet=quiet)
            if dev:
                devices.append(dev)
                self.log_cb(
                    f"Dispositivo Skydimo encontrado: {dev.model} en {dev.port}",
                    "INFO",
                )

        return devices

    def _setupapi_skydimo_com_ports(self, quiet: bool = False) -> list[dict]:
        """
        SetupAPI + CfgMgr32 + registro (pasos 1–4).
        Retorna lista de {port, vid, pid, instance_id}.
        """
        import ctypes
        import re
        from ctypes import wintypes

        setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
        cfgmgr = ctypes.WinDLL("cfgmgr32", use_last_error=True)
        advapi = ctypes.WinDLL("advapi32", use_last_error=True)

        DIGCF_PRESENT = 0x00000002
        DICS_FLAG_GLOBAL = 0x00000001
        DIREG_DEV = 0x00000001
        KEY_READ = 0x20019
        INVALID_HANDLE = wintypes.HANDLE(-1).value
        DN_STARTED = 0x00000008
        CR_SUCCESS = 0

        class GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        class SP_DEVINFO_DATA(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("ClassGuid", GUID),
                ("DevInst", wintypes.DWORD),
                ("Reserved", ctypes.POINTER(ctypes.c_ulong)),
            ]

        SetupDiClassGuidsFromNameW = setupapi.SetupDiClassGuidsFromNameW
        SetupDiClassGuidsFromNameW.argtypes = [
            wintypes.LPCWSTR, ctypes.POINTER(GUID), wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        SetupDiClassGuidsFromNameW.restype = wintypes.BOOL

        SetupDiGetClassDevsW = setupapi.SetupDiGetClassDevsW
        SetupDiGetClassDevsW.argtypes = [
            ctypes.POINTER(GUID), wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD,
        ]
        SetupDiGetClassDevsW.restype = wintypes.HANDLE

        SetupDiEnumDeviceInfo = setupapi.SetupDiEnumDeviceInfo
        SetupDiEnumDeviceInfo.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(SP_DEVINFO_DATA),
        ]
        SetupDiEnumDeviceInfo.restype = wintypes.BOOL

        SetupDiGetDeviceInstanceIdW = setupapi.SetupDiGetDeviceInstanceIdW
        SetupDiGetDeviceInstanceIdW.argtypes = [
            wintypes.HANDLE, ctypes.POINTER(SP_DEVINFO_DATA),
            wintypes.LPWSTR, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
        ]
        SetupDiGetDeviceInstanceIdW.restype = wintypes.BOOL

        SetupDiOpenDevRegKey = setupapi.SetupDiOpenDevRegKey
        SetupDiOpenDevRegKey.argtypes = [
            wintypes.HANDLE, ctypes.POINTER(SP_DEVINFO_DATA),
            wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
        ]
        SetupDiOpenDevRegKey.restype = wintypes.HKEY

        SetupDiDestroyDeviceInfoList = setupapi.SetupDiDestroyDeviceInfoList
        SetupDiDestroyDeviceInfoList.argtypes = [wintypes.HANDLE]
        SetupDiDestroyDeviceInfoList.restype = wintypes.BOOL

        CM_Get_DevNode_Status = cfgmgr.CM_Get_DevNode_Status
        CM_Get_DevNode_Status.argtypes = [
            ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
            wintypes.DWORD, wintypes.ULONG,
        ]
        CM_Get_DevNode_Status.restype = wintypes.DWORD

        RegQueryValueExW = advapi.RegQueryValueExW
        RegCloseKey = advapi.RegCloseKey

        # Paso 1: GUID clase "Ports"
        guid = GUID()
        req = wintypes.DWORD(0)
        if not SetupDiClassGuidsFromNameW("Ports", ctypes.byref(guid), 1, ctypes.byref(req)):
            return []

        hdev = SetupDiGetClassDevsW(ctypes.byref(guid), None, None, DIGCF_PRESENT)
        if not hdev or hdev == INVALID_HANDLE:
            return []

        # VID/PID Skydimo (QinHeng CH340 y variantes usadas por las tiras)
        SKY_VID = 0x1A86
        SKY_PIDS = {0x7523, 0x55D4, 0x7522, 0x7520, 0xE316}
        vidpid_re = re.compile(
            r"VID_([0-9A-Fa-f]{4}).*PID_([0-9A-Fa-f]{4})",
            re.IGNORECASE,
        )

        out: list[dict] = []
        try:
            index = 0
            while True:
                data = SP_DEVINFO_DATA()
                data.cbSize = ctypes.sizeof(SP_DEVINFO_DATA)
                if not SetupDiEnumDeviceInfo(hdev, index, ctypes.byref(data)):
                    break
                index += 1

                # Paso 2: Instance ID → VID/PID
                buf = ctypes.create_unicode_buffer(512)
                if not SetupDiGetDeviceInstanceIdW(
                    hdev, ctypes.byref(data), buf, 512, None
                ):
                    continue
                instance_id = buf.value or ""
                m = vidpid_re.search(instance_id)
                if not m:
                    continue
                vid = int(m.group(1), 16)
                pid = int(m.group(2), 16)
                if vid != SKY_VID or pid not in SKY_PIDS:
                    if not quiet:
                        self.log_cb(
                            f"  SetupAPI: {instance_id[:60]}… "
                            f"VID={vid:#06x} PID={pid:#06x} — no Skydimo",
                            "DEBUG",
                        )
                    continue

                # Paso 3: estado PnP
                status = wintypes.DWORD(0)
                problem = wintypes.DWORD(0)
                cr = CM_Get_DevNode_Status(
                    ctypes.byref(status), ctypes.byref(problem), data.DevInst, 0
                )
                if cr != CR_SUCCESS or not (status.value & DN_STARTED) or problem.value != 0:
                    if not quiet:
                        self.log_cb(
                            f"  SetupAPI: dispositivo no listo "
                            f"(status={status.value:#x} problem={problem.value})",
                            "DEBUG",
                        )
                    continue

                # Paso 4: PortName desde registro del dispositivo
                hkey = SetupDiOpenDevRegKey(
                    hdev, ctypes.byref(data),
                    DICS_FLAG_GLOBAL, 0, DIREG_DEV, KEY_READ,
                )
                if not hkey or hkey == INVALID_HANDLE:
                    continue
                try:
                    port_buf = ctypes.create_unicode_buffer(64)
                    size = wintypes.DWORD(ctypes.sizeof(port_buf))
                    reg_type = wintypes.DWORD(0)
                    err = RegQueryValueExW(
                        hkey, "PortName", None,
                        ctypes.byref(reg_type), port_buf, ctypes.byref(size),
                    )
                    if err != 0:
                        continue
                    port_name = (port_buf.value or "").strip()
                    if not port_name.upper().startswith("COM"):
                        continue
                finally:
                    RegCloseKey(hkey)

                out.append({
                    "port": port_name,
                    "vid": vid,
                    "pid": pid,
                    "instance_id": instance_id,
                })
                if not quiet:
                    self.log_cb(
                        f"  SetupAPI OK: {port_name} "
                        f"VID={vid:#06x} PID={pid:#06x}",
                        "DEBUG",
                    )
        finally:
            SetupDiDestroyDeviceInfoList(hdev)

        return out

    def _pyserial_skydimo_candidates(self, quiet: bool = False) -> list[dict]:
        """Fallback si SetupAPI no enumera (o no-Windows)."""
        out: list[dict] = []
        try:
            import serial.tools.list_ports
            for port_info in serial.tools.list_ports.comports():
                vid = getattr(port_info, "vid", None)
                pid = getattr(port_info, "pid", None)
                desc = (port_info.description or "").lower()
                mfg = (getattr(port_info, "manufacturer", None) or "").lower()
                product = (getattr(port_info, "product", None) or "").lower()
                hwid = (getattr(port_info, "hwid", None) or "").lower()
                if not self._is_skydimo_serial_candidate(vid, pid, desc, mfg, product, hwid):
                    continue
                out.append({
                    "port": port_info.device,
                    "vid": vid,
                    "pid": pid,
                    "instance_id": hwid,
                })
        except ImportError:
            self.log_cb("pyserial no instalado (pip install pyserial)", "ERROR")
        except Exception as e:
            self.log_cb(f"Error listando puertos (pyserial): {e}", "ERROR")
        return out

    @staticmethod
    def _is_skydimo_serial_candidate(
        vid, pid, desc: str, mfg: str = "", product: str = "", hwid: str = ""
    ) -> bool:
        """
        True solo si el puerto es un candidato razonable a tira Skydimo.

        Criterios (cualquiera basta):
          - Nombre/desc/mfg/product contiene "skydimo"
          - Chip QinHeng CH340/CH341 típico de Skydimo (VID 0x1A86 + PID conocidos)
          - HWID con VID_1A86 y PID de la lista Skydimo

        Explicitamente NO se consideran candidatos genéricos "USB Serial",
        CP210x, FTDI, Arduino, etc. — así no se abre la pantalla de temperatura.
        """
        text = f"{desc} {mfg} {product} {hwid}".lower()
        if "skydimo" in text:
            return True

        # QinHeng Electronics (CH340/CH341) — hardware habitual de las tiras
        SKYDIMO_PIDS = {0x7523, 0x55D4, 0x7522, 0x7520, 0xE316}
        try:
            if vid is not None and int(vid) == 0x1A86:
                if pid is not None and int(pid) in SKYDIMO_PIDS:
                    return True
                # Algunos firmwares solo reportan CH340 en la descripción
                if "ch340" in text or "ch341" in text:
                    return True
        except (TypeError, ValueError):
            pass

        # HWID estilo Windows: USB VID_1A86&PID_7523
        if "vid_1a86" in text:
            for p in ("pid_7523", "pid_55d4", "pid_7522", "pid_7520", "pid_e316"):
                if p in text:
                    return True

        return False

    def _probe_serial_port(self, port: str, quiet: bool = False) -> Optional[SkydimoDevice]:
        """
        Probe breve: solo acepta respuesta del protocolo Skydimo.
        Abre el puerto el mínimo tiempo posible y siempre lo cierra
        (incluso si el dispositivo no responde o no es Skydimo).
        """
        ser = None
        try:
            import serial
            from .protocol import serial_query_info_cmd, serial_parse_info

            # timeout corto: no dejar el puerto tomado si no es nuestra tira
            ser = serial.Serial(port, 115200, timeout=0.25, write_timeout=0.25)
            try:
                ser.reset_input_buffer()
                ser.reset_output_buffer()
            except Exception:
                pass
            ser.write(serial_query_info_cmd())
            try:
                ser.flush()
            except Exception:
                pass

            response = ""
            for _ in range(6):  # ~1.5 s máx
                chunk = ser.read(64).decode("latin-1", errors="ignore")
                if not chunk:
                    break
                response += chunk
                if "\n" in response or "\r" in response or len(response) >= 63:
                    break

            if not quiet:
                self.log_cb(f"  Respuesta de {port}: {repr(response[:40])}", "DEBUG")
            info = serial_parse_info(response)
            if info:
                self._perm_denied_ports.discard(port)
                return SkydimoDevice(
                    port=port,
                    model=info["model"],
                    serial_id=info["serial_id"],
                    device_type="serial",
                    led_count=self._led_count_for_model(info["model"]),
                )
            if not quiet:
                self.log_cb(f"  {port} no es Skydimo (sin protocolo válido)", "DEBUG")

        except Exception as e:
            err_str = str(e)
            is_perm = (
                "PermissionError" in err_str
                or "Acceso denegado" in err_str
                or "Access is denied" in err_str
                or "Busy" in err_str
                or "could not open port" in err_str.lower()
            )
            if is_perm:
                if port not in self._perm_denied_ports:
                    if not quiet:
                        self.log_cb(f"  {port}: acceso denegado / ocupado — se omite", "DEBUG")
                    self._perm_denied_ports.add(port)
            else:
                if not quiet:
                    self.log_cb(f"  {port}: {e}", "DEBUG")
        finally:
            if ser is not None:
                try:
                    ser.close()
                except Exception:
                    pass
        return None

    def _scan_hid(self, quiet: bool = False) -> list[SkydimoDevice]:
        devices = []
        try:
            import hid as hidapi
            from .protocol import HID_VID, HID_PID
            for dev_info in hidapi.enumerate():
                if dev_info["vendor_id"] == HID_VID and dev_info["product_id"] == HID_PID:
                    serial = dev_info.get("serial_number", "000000")
                    product = dev_info.get("product_string", "LED HID")
                    port_key = f"HID:{HID_VID:04X}:{HID_PID:04X}:{serial}"
                    devices.append(SkydimoDevice(
                        port=port_key, model=product or "LED HID",
                        serial_id=serial, device_type="hid", led_count=66,
                    ))
        except ImportError:
            if not quiet:
                self.log_cb("Librería 'hid' no disponible (pip install hidapi)", "WARNING")
        except Exception as e:
            self.log_cb(f"Error escaneando HID: {e}", "ERROR")
        return devices

    def _led_count_for_model(self, model_id: str) -> int:
        MODEL_LEDS = {
            "SK0121": 51, "SK0124": 54, "SK0127": 65, "SK0132": 77,
            "SK0134": 71, "SK0149": 107,
            "SK0201": 40, "SK0202": 60, "SK0204": 50,
            "SK0402": 72, "SK0403": 96, "SK0404": 144,
            "SK0L21": 76, "SK0L24": 80, "SK0L27": 96, "SK0L32": 114,
            "SKB124": 104, "SKB127": 122, "SKB132": 138,
        }
        return MODEL_LEDS.get(model_id.upper(), 66)

    # ── Conexión ──────────────────────────────────────────────────────────────

    def connect(self, device: SkydimoDevice) -> bool:
        with self._conn_lock:
            self.disconnect()
            try:
                if device.device_type == "serial":
                    ok = self._connect_serial(device)
                else:
                    ok = self._connect_hid(device)
                if ok:
                    device.is_connected = True
                    self.current_device = device
                    self.log_cb(f"Conectado: {device.model} ({device.port})", "INFO")
                return ok
            except Exception as e:
                self.log_cb(f"Error al conectar {device.port}: {e}", "ERROR")
                return False

    def _connect_serial(self, device: SkydimoDevice) -> bool:
        import serial
        device._serial_conn = serial.Serial(
            device.port,
            115200,
            timeout=1,
            # ── OPTIMIZACIÓN CLAVE: write_timeout=0 ──────────────────────────
            # Con write_timeout=0, pyserial entrega los datos al buffer del driver
            # del SO y retorna inmediatamente sin esperar confirmación.
            # Equivalente a NtWriteFile con FILE_FLAG_OVERLAPPED en Skydimo.
            # Si el buffer está lleno, lanza SerialTimeoutException en lugar de
            # bloquear el hilo de envío. SerialWorker lo captura y hace PurgeComm.
            write_timeout=0,
        )
        return device._serial_conn.is_open

    def _connect_hid(self, device: SkydimoDevice) -> bool:
        import hid as hidapi
        from .protocol import HID_VID, HID_PID, hid_build_offline_cfg
        h = hidapi.Device()
        h.open(HID_VID, HID_PID)
        device._hid_device = h
        pkt = hid_build_offline_cfg(0, 0, True)
        h.write(b"\x00" + pkt)
        return True

    def disconnect(self):
        dev = self.current_device
        if dev is None:
            return
        try:
            if dev.device_type == "serial" and dev._serial_conn:
                # Limpiar buffer serial antes de cerrar (equivalente a PurgeComm en Skydimo)
                try:
                    dev._serial_conn.reset_output_buffer()
                    dev._serial_conn.reset_input_buffer()
                except Exception:
                    pass
                dev._serial_conn.close()
            elif dev.device_type == "hid" and dev._hid_device:
                dev._hid_device.close()
        except Exception:
            pass
        dev.is_connected = False
        self.current_device = None
        self._perm_denied_ports.clear()
        self.log_cb("Dispositivo desconectado", "INFO")

    # ── Envío de frames ───────────────────────────────────────────────────────
    # NOTA: send_frame NO usa _conn_lock en el hot path.
    # Single-writer pattern: solo SerialWorker llama send_frame.
    # Si el dispositivo se desconecta mientras se envía, la excepción
    # se captura en SerialWorker y marca dev.is_connected = False.

    def send_frame(self, rgb_bytes: bytes) -> bool:
        dev = self.current_device
        if dev is None or not dev.is_connected:
            return False
        if dev.device_type == "serial":
            return self._send_serial(dev, rgb_bytes)
        else:
            return self._send_hid(dev, rgb_bytes)

    def _send_serial(self, dev: SkydimoDevice, rgb_bytes: bytes) -> bool:
        from .protocol import serial_encode_frame
        # Si hay menos LEDs configurados que el hardware, rellenar en negro
        # (no truncar: truncar apagaba tramos de la tira).
        need = max(1, int(dev.led_count or 0)) * 3
        if need > 0 and len(rgb_bytes) < need:
            rgb_bytes = rgb_bytes + bytes(need - len(rgb_bytes))
        packet = serial_encode_frame(rgb_bytes)
        dev._serial_conn.write(packet)
        # No flush() explícito: con write_timeout=0 el SO gestiona el envío.
        return True

    def _send_hid(self, dev: SkydimoDevice, rgb_bytes: bytes) -> bool:
        from .protocol import hid_send_frame_packets
        packets = hid_send_frame_packets(rgb_bytes)
        for pkt in packets:
            dev._hid_device.write(b"\x00" + pkt)
        return True

    def send_black(self) -> bool:
        dev = self.current_device
        if dev is None:
            return False
        black = bytes(dev.led_count * 3)
        return self.send_frame(black)
