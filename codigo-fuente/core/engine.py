"""
core/engine.py  —  v6.0  "Motor Rust"

  Proceso UI (main.py, PyQt6)          Motor (core-ambilight.exe, Rust)
  ───────────────────────────          ────────────────────────────────
  MainWindow                           captura GDI/DXGI híbrida, colores,
    └─ AmbilightEngine                 detector de juegos, envío serie/HID
        ├─ cmd  (stdin,  JSON Lines) →→→
        └─ state(stdout, JSON Lines) ←←←   (ver core-rs/PROTOCOLO.md)

AmbilightEngine mantiene la misma API pública: la UI no sabe en qué lenguaje
está el motor. Desde 2026-12-10 el motor Python ya no existe; core/rust_core.py
lanza el exe y adapta sus tuberías a la interfaz send/recv/poll que usa esto.
"""

from __future__ import annotations

import logging
import sys
import threading
import time
from typing import Optional

from . import rust_core

# ── Protocolo (nombres compartidos con core-rs/src/ipc.rs) ───────────────────
CMD_START     = "start"
CMD_STOP      = "stop"
CMD_CONFIG    = "config"
CMD_COLORFULL = "colorfull"
CMD_QUIT      = "quit"

MSG_LOG     = "log"
MSG_STATUS  = "status"
MSG_FPS     = "fps"
MSG_PREVIEW = "preview"
MSG_DEVICE  = "device"

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# EngineConfig — idéntico a v4, se serializa como dict para el proceso core
# ─────────────────────────────────────────────────────────────────────────────

class EngineConfig:
    __slots__ = [
        "mode", "monitor_index", "region", "fps_target", "capture_mode",
        "top_leds", "right_leds", "bottom_leds", "left_leds",
        "top_inv", "right_inv", "bottom_inv", "left_inv",
        "top_enabled", "right_enabled", "bottom_enabled", "left_enabled",
        "top_color", "right_color", "bottom_color", "left_color",
        "brightness", "brightness_gain", "saturation", "saturation_gain", "smoothing", "blur", "gamma", "color_temp", "red_gain", "green_gain", "blue_gain", "sample_depth",
        "dynamic_fps", "cpu_throttle_threshold", "fps_min",
        "window_hidden", "test_pattern",
        "blackbars_enabled", "blackbars_mode", "blackbars_threshold",
        "blackbars_stable", "blackbars_unknown", "blackbars_inconsist", "blackbars_border",
    ]

    def __init__(self):
        self.mode            = "ambilight"
        self.monitor_index   = 1
        self.region          = None
        self.fps_target      = 15
        self.capture_mode    = "auto"   # auto (híbrido) | gdi | dxgi
        self.top_leds        = 32
        self.right_leds      = 17
        self.bottom_leds     = 0
        self.left_leds       = 17
        self.top_inv         = False
        self.right_inv       = True
        self.bottom_inv      = False
        self.left_inv        = False
        self.top_enabled     = True
        self.right_enabled   = True
        self.bottom_enabled  = False
        self.left_enabled    = True
        self.top_color       = (255, 0, 128)
        self.right_color     = (255, 0, 128)
        self.bottom_color    = (255, 0, 128)
        self.left_color      = (255, 0, 128)
        self.brightness      = 0.50
        self.brightness_gain = 1.0
        self.saturation      = 2.0
        self.saturation_gain = 2.0
        self.smoothing       = 0.80
        self.blur            = 0.15
        self.gamma           = 2.0
        self.color_temp      = 6500
        self.red_gain        = 1.0
        self.green_gain      = 1.0
        self.blue_gain       = 1.0
        self.sample_depth    = 60
        self.dynamic_fps     = True
        self.cpu_throttle_threshold = 75.0
        self.fps_min         = 15
        self.window_hidden   = False
        self.test_pattern    = False
        self.blackbars_enabled = False
        self.blackbars_mode = "Predeterminado"
        self.blackbars_threshold = 0.05
        self.blackbars_stable = 50
        self.blackbars_unknown = 600
        self.blackbars_inconsist = 10
        self.blackbars_border = 1

    def to_dict(self) -> dict:
        return {s: getattr(self, s) for s in self.__slots__}


# ─────────────────────────────────────────────────────────────────────────────
# StateReader — hilo liviano que lee mensajes del proceso core
# ─────────────────────────────────────────────────────────────────────────────

class StateReader(threading.Thread):
    """
    Hilo del proceso GUI que lee mensajes del proceso core por state_pipe.
    Es el único hilo extra en el proceso GUI — muy liviano (solo lectura de pipe).
    """

    def __init__(self, state_pipe, log_cb, status_cb, preview_cb, device_cb,
                 exit_cb=None):
        super().__init__(daemon=True, name="StateReader")
        self._pipe      = state_pipe
        self._log_cb    = log_cb
        self._status_cb = status_cb
        self._preview_cb= preview_cb
        self._device_cb = device_cb
        self._exit_cb   = exit_cb
        self._running   = False
        self._fps: float = 0.0

    @property
    def fps_real(self) -> float:
        return self._fps

    def stop(self):
        self._running = False

    def run(self):
        self._running = True
        while self._running:
            try:
                # poll() vuelve en cuanto llega un mensaje; el timeout solo
                # marca cada cuánto se mira _running (antes 10 despertares/s).
                if not self._pipe.poll(0.5):
                    continue
                msg, payload = self._pipe.recv()
            except (EOFError, OSError):
                # Tubería cerrada: el core terminó. En Windows poll() lanza
                # BrokenPipeError (OSError), que antes caía en el except
                # genérico y dejaba este hilo girando 20 veces/s para siempre.
                break
            except Exception:
                time.sleep(0.05)
                continue

            if   msg == MSG_LOG     and self._log_cb:
                self._log_cb(payload[0], payload[1])
            elif msg == MSG_STATUS  and self._status_cb:
                self._status_cb(payload)
            elif msg == MSG_FPS:
                self._fps = payload
            elif msg == MSG_PREVIEW and self._preview_cb:
                self._preview_cb(payload, None)
            elif msg == MSG_DEVICE  and self._device_cb:
                self._device_cb(*payload)

        # Salida sin stop(): el core murió por su cuenta
        if self._running and self._exit_cb:
            self._running = False
            try:
                self._exit_cb()
            except Exception:
                pass


# ─────────────────────────────────────────────────────────────────────────────
# AmbilightEngine — API pública idéntica a v4
# ─────────────────────────────────────────────────────────────────────────────

class AmbilightEngine:
    """
    Mantiene exactamente la misma API pública que v4.
    La UI (main_window.py) no necesita ningún cambio.

    Internamente gestiona el proceso core y la comunicación por pipes.
    """

    def __init__(self, device_manager, log_callback=None,
                 preview_callback=None, preview_colors_callback=None,
                 status_callback=None):
        # device_manager se mantiene en el proceso GUI solo para scan/connect UI.
        # El proceso core tiene su PROPIO DeviceManager — no comparten el objeto.
        self.device   = device_manager
        self.log_cb   = log_callback   or (lambda m, l="INFO": logger.info(m))
        self.status_cb= status_callback
        self._preview_colors_cb = preview_colors_callback

        self.config   = EngineConfig()
        self._running = False
        self._bridge_ref = None   # se asigna desde main_window después de crear el bridge
        # (motor_estaba_en_marcha, modo) cuando el core muere solo. Lo llama
        # el hilo StateReader: quien lo use debe pasar al hilo de UI.
        self.core_died_cb = None

        # Proceso core y canales de comunicación
        self._process: Optional[rust_core.RustCore] = None
        self._cmd_pipe_gui  = None
        self._state_pipe_gui= None
        self._state_reader: Optional[StateReader] = None

        # main_window.py usa engine.capture solo para listar monitores. Se usa
        # MonitorLister y no ScreenCapture para no cargar numpy en la UI.
        from .monitors import MonitorLister
        self.capture = MonitorLister(log_callback)


    # ── API pública ────────────────────────────────────────────────────────

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def fps_real(self) -> float:
        if self._state_reader:
            return self._state_reader.fps_real
        return 0.0

    def start(self):
        if self._running:
            return
        # El mismo proceso core sirve para Ambilight y Color Full (CMD_START
        # lleva el mode). Ya no se reinicia al cambiar de motor: el core usa el
        # mismo exe que la UI (agrupación en el Administrador de tareas), así
        # que no hay nombre que cambiar, y reiniciar volvía a buscar la tira.
        try:
            self._ensure_process_alive()
            if not self._process or not self._process.is_alive():
                self.log_cb("No se pudo iniciar el motor (proceso core inactivo)", "ERROR")
                if self.status_cb:
                    self.status_cb(False)
                return
            self._running = True
            cfg_dict = self.config.to_dict()
            # Siempre CMD_START: el core ya soporta mode="colorfull" y
            # activa _running=True + keep-alive. CMD_COLORFULL solo se usa
            # para actualizar colores en caliente (notify_colorfull_change).
            self._send(CMD_START, cfg_dict)
            if self.status_cb:
                self.status_cb(True)
        except Exception as e:
            self._running = False
            self.log_cb(f"Error al iniciar motor: {e}", "ERROR")
            if self.status_cb:
                self.status_cb(False)

    def stop(self):
        if not self._running:
            return
        self._running = False
        self._send(CMD_STOP, None)
        if self.status_cb:
            self.status_cb(False)

    def shutdown(self):
        """Terminar el proceso core limpiamente."""
        if self._running:
            self.stop()
            time.sleep(0.3)   # dar tiempo a send_black()
        self._kill_process()
        self.capture.release()

    # ── Gestión del proceso core ───────────────────────────────────────────

    def _ensure_process_alive(self):
        """Arrancar el motor Rust si no está corriendo."""
        if self._process and self._process.is_alive():
            return
        self._kill_process()   # limpiar estado anterior si existía

        exe = rust_core.find_core_exe()
        if exe is None:
            self.log_cb(
                "No se encuentra el motor (motor\\ambilight-control.exe) junto a la aplicación",
                "ERROR",
            )
            return
        try:
            core = rust_core.RustCore(exe)
        except Exception as e:
            self.log_cb(f"No se pudo lanzar el motor ({exe}): {e}", "ERROR")
            return
        time.sleep(0.12)
        if not core.is_alive():
            self.log_cb(
                f"El motor terminó al arrancar (código {core.exitcode})", "ERROR"
            )
            core.cmd_conn.close()
            core.state_conn.close()
            return

        self._process = core
        self._cmd_pipe_gui = core.cmd_conn
        self._state_pipe_gui = core.state_conn
        self.log_cb(f"Proceso core iniciado (PID {core.pid}, {core.name})", "INFO")

        # Agrupar bajo ambilight-control en el Administrador de tareas
        if sys.platform == "win32" and core.pid:
            try:
                from .win_process_group import assign_pid_to_job
                if assign_pid_to_job(core.pid):
                    self.log_cb(
                        f"Proceso core (PID {core.pid}) unido al grupo de la UI",
                        "DEBUG",
                    )
            except Exception:
                pass

        self._state_reader = StateReader(
            state_pipe  = self._state_pipe_gui,
            log_cb      = self.log_cb,
            status_cb   = None,   # el status lo maneja AmbilightEngine directamente
            preview_cb  = self._preview_colors_cb,
            device_cb   = self._on_device_status,
            exit_cb     = self._on_core_exit,
        )
        self._state_reader.start()

    def _on_core_exit(self):
        """El core terminó sin que se lo pidiéramos (hilo StateReader)."""
        proc = self._process
        code = None
        if proc is not None:
            try:
                proc.join(timeout=1)
                code = proc.exitcode
            except Exception:
                pass
        was_running = self._running
        self._running = False
        self.log_cb(f"El proceso motor terminó inesperadamente (código {code})", "ERROR")
        if self.status_cb:
            self.status_cb(False)
        if self.core_died_cb:
            self.core_died_cb(was_running, self.config.mode)

    def _kill_process(self):
        """Terminar el proceso core limpiamente."""
        reader = self._state_reader
        self._state_reader = None
        if reader:
            reader.stop()     # cierre pedido: no es una muerte del core

        if self._cmd_pipe_gui:
            try:
                self._cmd_pipe_gui.send((CMD_QUIT, None))
            except Exception:
                pass
            try:
                self._cmd_pipe_gui.close()
            except Exception:
                pass
            self._cmd_pipe_gui = None

        # Tras CMD_QUIT el core cierra su extremo y el lector sale solo
        if reader and reader is not threading.current_thread():
            reader.join(timeout=1)

        if self._state_pipe_gui:
            try:
                self._state_pipe_gui.close()
            except Exception:
                pass
            self._state_pipe_gui = None

        if self._process:
            self._process.join(timeout=3)
            if self._process.is_alive():
                self._process.terminate()
                self._process.join(timeout=2)
            self._process = None

    def _send(self, cmd: str, payload):
        """Enviar comando al proceso core por pipe."""
        if self._cmd_pipe_gui:
            try:
                self._cmd_pipe_gui.send((cmd, payload))
            except Exception as e:
                self.log_cb(f"Pipe send error: {e}", "ERROR")

    def _send_config_update(self):
        """Propagar config actualizada al proceso core en caliente (sin restart)."""
        self._send(CMD_CONFIG, self.config.to_dict())

    def notify_colorfull_change(self):
        """Re-enviar frame de color fijo tras cambio de config (solo Color Full:
        CMD_COLORFULL con Ambilight activo pararía la captura)."""
        if self._running and self.config.mode == "colorfull":
            self._send(CMD_COLORFULL, self.config.to_dict())

    def set_window_hidden(self, hidden: bool):
        """
        Cuando la ventana está en la bandeja, el Core salta el preview.
        Ahorra 1 pipe.send() cada 3 frames — pequeño pero real.
        """
        self.config.window_hidden = hidden
        if self._running:
            self._send(CMD_CONFIG, self.config.to_dict())

    def total_leds(self) -> int:
        cfg = self.config
        total = 0
        if cfg.top_enabled:    total += cfg.top_leds
        if cfg.right_enabled:  total += cfg.right_leds
        if cfg.bottom_enabled: total += cfg.bottom_leds
        if cfg.left_enabled:   total += cfg.left_leds
        return total

    def _on_device_status(self, connected: bool, model: str, port: str):
        """
        El proceso core reporta estado del dispositivo via state_pipe.

        FIX DEVICE STATUS: antes se actualizaba el ghost device pero nunca
        se emitía device_status_signal → la UI nunca pintaba el dot verde.
        Ahora emitimos la señal Qt a través del bridge (thread-safe).
        """
        if connected:
            from .device import SkydimoDevice
            ghost = SkydimoDevice(port=port, model=model)
            ghost.is_connected = True
            self.device.current_device = ghost
        else:
            self.device.current_device = None

        # Emitir señal Qt para actualizar el indicador visual de la UI
        if self._bridge_ref is not None:
            try:
                self._bridge_ref.device_status_signal.emit(connected, model, port)
            except Exception as e:
                self.log_cb(f"device_status_signal emit error: {e}", "WARNING")

