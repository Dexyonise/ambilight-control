"""
ui/main_window.py
Ventana principal de Ambilight Control.
"""

import logging
import sys
import threading
from pathlib import Path

from PyQt6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QTabBar, QStackedWidget, QLabel, QComboBox, QPushButton,
    QSystemTrayIcon, QMenu, QApplication, QSizePolicy,
    QFrame
)
from PyQt6.QtCore import Qt, QTimer, pyqtSignal, pyqtSlot, QObject, QPoint
from PyQt6.QtGui import QIcon, QPixmap, QColor, QPainter, QBrush, QAction, QMouseEvent

from .tab_main import MainTab
from .tab_profiles import ProfilesTab
from .tab_logs import LogsTab
from .dialogs import inform

logger = logging.getLogger(__name__)

from core.app_paths import assets_dir
ASSETS_DIR = assets_dir()  # resuelto en import; resource_root


# ── Señales cross-thread ──────────────────────────────────────────────────────

class SignalBridge(QObject):
    """Permite que hilos de trabajo emitan señales seguras para la UI."""
    log_signal = pyqtSignal(str, str)
    preview_signal = pyqtSignal(dict, object)
    status_signal = pyqtSignal(bool)
    device_status_signal = pyqtSignal(bool, str, str)  # connected, model, port
    scan_done_signal = pyqtSignal(list, bool)          # (devices, is_first_scan)
    core_died_signal = pyqtSignal(bool, str)           # (motor en marcha, modo)


# ── Barra de título integrada (estilo ventana moderna) ───────────────────────

ICON_MIN, ICON_MAX = "\ue921", "\ue922"
ICON_RESTORE, ICON_CLOSE = "\ue923", "\ue8bb"


class TitleBar(QWidget):
    """Barra única: arrastre, contenido de la cabecera y min/max/cerrar."""

    def __init__(self, parent_window: QMainWindow):
        super().__init__(parent_window)
        self._win = parent_window
        self._drag_pos: QPoint | None = None
        self.setObjectName("title_bar")
        self.setFixedHeight(56)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 0, 0, 0)
        lay.setSpacing(0)
        self.content = QHBoxLayout()
        self.content.setSpacing(8)
        self.content.setContentsMargins(0, 4, 0, 0)
        lay.addLayout(self.content, stretch=1)
        lay.addSpacing(8)

        self.btn_min = QPushButton(ICON_MIN)
        self.btn_min.setObjectName("btn_win_min")
        self.btn_min.setFixedSize(46, 32)
        self.btn_min.setToolTip("Minimizar")
        self.btn_min.clicked.connect(self._win.showMinimized)

        self.btn_max = QPushButton(ICON_MAX)
        self.btn_max.setObjectName("btn_win_max")
        self.btn_max.setFixedSize(46, 32)
        self.btn_max.setToolTip("Maximizar")
        self.btn_max.clicked.connect(self._toggle_max)

        self.btn_close = QPushButton(ICON_CLOSE)
        self.btn_close.setObjectName("btn_win_close")
        self.btn_close.setFixedSize(46, 32)
        self.btn_close.setToolTip("Cerrar")
        self.btn_close.clicked.connect(self._win.close)

        for b in (self.btn_min, self.btn_max, self.btn_close):
            lay.addWidget(b, alignment=Qt.AlignmentFlag.AlignTop)

    def _toggle_max(self):
        if self._win.isMaximized():
            self._win.showNormal()
            self.btn_max.setText(ICON_MAX)
            self.btn_max.setToolTip("Maximizar")
        else:
            self._win.showMaximized()
            self.btn_max.setText(ICON_RESTORE)
            self.btn_max.setToolTip("Restaurar")

    def mousePressEvent(self, event: QMouseEvent):
        if event.button() == Qt.MouseButton.LeftButton:
            # No iniciar arrastre desde los botones
            child = self.childAt(event.pos())
            if isinstance(child, QPushButton):
                return
            self._drag_pos = event.globalPosition().toPoint() - self._win.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent):
        if self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            if self._win.isMaximized():
                return
            self._win.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent):
        self._drag_pos = None

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # En ventanas estrechas el nombre cede su sitio; queda el icono
        title = getattr(self._win, "lbl_app_title", None)
        if title is not None:
            title.setVisible(self.width() >= 1360)

    def mouseDoubleClickEvent(self, event: QMouseEvent):
        if event.button() == Qt.MouseButton.LeftButton:
            self._toggle_max()


# ── Ventana Principal ─────────────────────────────────────────────────────────

class MainWindow(QMainWindow):
    def __init__(self, autostart: bool = False):
        super().__init__()
        self._autostart = bool(autostart)
        self._autostart_done = False
        self.setWindowTitle("Ambilight Control")
        self.setMinimumSize(1200, 700)
        self.resize(1450, 860)

        # Ventana sin marco nativo + esquinas redondeadas
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowIcon(self._app_icon())
        self._corner_radius = 10

        self.bridge = SignalBridge()
        self._ui_mode = "ambilight"       # pestaña visible: "ambilight" | "colorfull"
        self._active_motor = None         # motor en ejecución: "ambilight" | "colorfull" | None
        self._mode = "ambilight"          # compat: modo del motor (sigue a _active_motor o _ui_mode)
        self._active_profile = "Default Profile"

        # ── Core ──────────────────────────────────────────────────────────
        from core.device import DeviceManager
        from core.engine import AmbilightEngine

        self.device_mgr = DeviceManager(log_callback=self._log)
        self.engine = AmbilightEngine(
            device_manager=self.device_mgr,
            log_callback=self._log,
            preview_callback=None,
            preview_colors_callback=self._on_preview_colors,
            status_callback=self._on_engine_status,
        )
        # Dar al engine una referencia al bridge para emitir señales Qt
        # desde el StateReader (hilo separado) de forma thread-safe.
        self.engine._bridge_ref = self.bridge
        self.engine.core_died_cb = self.bridge.core_died_signal.emit
        self._core_restarts = []          # instantes de los reinicios automáticos
        self._core_restart_pending = False

        # ── UI ────────────────────────────────────────────────────────────
        self._setup_ui()
        self._setup_tray()

        self._connect_signals()

        # ── Timers y estado ───────────────────────────────────────────────
        self._scanning = False  # flag para evitar scans paralelos

        self._scan_timer = QTimer(self)
        self._scan_timer.timeout.connect(self._scan_devices)

        # Monitores ANTES del perfil: apply_config necesita cmb_monitor poblado
        # para restaurar monitor_index + región del perfil (multi-monitor).
        self._load_monitors()

        # Primer escaneo al arrancar; el timer periódico empieza DESPUÉS
        QTimer.singleShot(800, self._first_scan)

        # Cargar configuración guardada (perfil activo + modo + región + motor)
        self._load_settings()

        # Restaurar motor si el perfil/settings lo tenían activo, o si --autostart
        if self._autostart or getattr(self, "_restore_motor_on_start", False):
            QTimer.singleShot(2500, self._try_autostart)

    # ── Construcción UI ───────────────────────────────────────────────────────

    def _setup_ui(self):
        central = QWidget()
        central.setObjectName("central_root")
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(1, 1, 1, 1)  # borde sutil de la ventana frameless
        root.setSpacing(0)

        pages = self._build_pages()   # antes: la cabecera usa tab_main
        root.addWidget(self._build_header())
        root.addWidget(pages, stretch=1)

    def _build_header(self) -> QWidget:
        """Barra única: nombre, pestañas, dispositivo y botones de ventana."""
        self.title_bar = TitleBar(self)
        lay = self.title_bar.content

        icon_path = None
        for _n in ("icon.ico", "icon.png", "icon.jpg"):
            _c = ASSETS_DIR / _n
            if _c.exists():
                icon_path = _c
                break
        if icon_path is not None:
            pix = QPixmap(str(icon_path)).scaled(
                36, 36,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            lbl_icon = QLabel()
            lbl_icon.setPixmap(pix)
            lbl_icon.setFixedSize(36, 36)
            lbl_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lay.addWidget(lbl_icon)

        self.lbl_app_title = QLabel("Ambilight Control")
        self.lbl_app_title.setObjectName("lbl_app_title")
        lay.addWidget(self.lbl_app_title)

        self.tabs = QTabBar()
        for name in ("Ambilight", "Color Full", "Perfil", "Logs"):
            self.tabs.addTab(name)
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.tabs.setUsesScrollButtons(False)
        self.tabs.setElideMode(Qt.TextElideMode.ElideNone)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        lay.addWidget(self.tabs)
        lay.addStretch(1)

        # Estado del dispositivo (modelo y puerto, al pasar el ratón)
        self.device_block = QWidget()
        dlay = QHBoxLayout(self.device_block)
        dlay.setContentsMargins(0, 0, 0, 0)
        dlay.setSpacing(6)
        self.lbl_dot = QLabel("●")
        self.lbl_dot.setStyleSheet("color: #E74C3C; font-size: 12px;")
        dlay.addWidget(self.lbl_dot)
        self.lbl_conn_status = QLabel("Sin dispositivo")
        self.lbl_conn_status.setStyleSheet(
            "color: #E74C3C; font-size: 12px; font-weight: 600;")
        dlay.addWidget(self.lbl_conn_status)
        self.lbl_device_info = QLabel("—", self.device_block)
        self.lbl_device_info.hide()
        lay.addWidget(self.device_block)

        def header_box(widget, min_width, max_width):
            widget.setMinimumWidth(min_width)
            widget.setMaximumWidth(max_width)
            widget.setFixedHeight(36)
            widget.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
            lay.addWidget(widget)

        self.cmb_device = QComboBox()
        self.cmb_device.setObjectName("cmb_header")
        self.cmb_device.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cmb_device.setToolTip("Seleccionar dispositivo LED")
        self.cmb_device.addItem("Buscando dispositivos...")
        header_box(self.cmb_device, 165, 185)

        cm = self.tab_main.cmb_capture_mode
        cm.setObjectName("cmb_header")
        header_box(cm, 170, 185)

        self.btn_app_status = QPushButton("Default Profile")
        self.btn_app_status.setObjectName("btn_app_status")
        self.btn_app_status.setToolTip("Perfil cargado actualmente")
        self.btn_app_status.setEnabled(False)
        header_box(self.btn_app_status, 110, 140)

        return self.title_bar

    def _build_pages(self) -> QStackedWidget:
        # Un solo MainTab: Ambilight y Color Full muestran la misma página
        self.pages = QStackedWidget()
        self.tab_main = MainTab()
        self.tab_profiles = ProfilesTab()
        self.tab_logs = LogsTab()
        for page in (self.tab_main, self.tab_profiles, self.tab_logs):
            self.pages.addWidget(page)
        return self.pages

    def _on_tab_changed(self, index: int):
        """
        Cambio de pestaña = solo vista/configuración de UI.
        NO inicia ni detiene motores. El motor activo es independiente.
        """
        try:
            name = self.tabs.tabText(index)
        except Exception:
            return
        self.pages.setCurrentIndex(max(0, index - 1))
        if "Color Full" in name:
            self._ui_mode = "colorfull"
            self.tab_main.set_colorfull_mode()
        elif "Ambilight" in name:
            self._ui_mode = "ambilight"
            self.tab_main.set_ambilight_mode()
        else:
            # Perfil / Logs: no cambia UI mode ni motor
            if hasattr(self, "btn_app_status"):
                self._update_profile_status_btn()
            return

        # Actualizar etiqueta del botón start/stop según pestaña (sin tocar motor)
        self.tab_main._refresh_start_stop_label()

        # Sincronizar parámetros de configuración al motor solo si está activo
        # (los sliders de la pestaña actual); no cambiar el mode del motor.
        try:
            self._sync_engine_config(preserve_motor_mode=True)
        except Exception:
            pass
        if hasattr(self, "btn_app_status"):
            self._update_profile_status_btn()

    def _setup_tray(self):
        """Configura el icono de la bandeja del sistema."""
        icon = self._app_icon()
        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setToolTip("Ambilight Control")

        menu = QMenu()
        act_show = QAction("Abrir app", self)
        act_show.triggered.connect(self.show_normal)
        menu.addAction(act_show)

        menu.addSeparator()

        act_quit = QAction("Salir", self)
        act_quit.triggered.connect(self._quit_app)
        menu.addAction(act_quit)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _app_icon(self) -> QIcon:
        for name in ("icon.ico", "icon.png", "icon.jpg"):
            icon_path = ASSETS_DIR / name
            if icon_path.exists():
                return QIcon(str(icon_path))
        # Icono generado (cuadrado púrpura)
        pix = QPixmap(32, 32)
        pix.fill(QColor(91, 47, 191))
        return QIcon(pix)

    # ── Señales ───────────────────────────────────────────────────────────────

    def _connect_signals(self):
        # Bridge → UI (thread-safe)
        self.bridge.log_signal.connect(self.tab_logs.append_log)
        self.bridge.preview_signal.connect(self.tab_main.preview.update_preview)
        self.bridge.status_signal.connect(self._on_engine_status_ui)
        self.bridge.device_status_signal.connect(self._on_device_status_ui)
        self.bridge.scan_done_signal.connect(self._on_scan_done)
        self.bridge.core_died_signal.connect(self._on_core_died)

        # Modo
        # mode via tabs: self.tabs.currentChanged → _on_tab_changed

        # Dispositivo
        self.cmb_device.currentIndexChanged.connect(self._on_device_selected)

        # Tab principal
        self.tab_main.start_requested.connect(self._on_start)
        self.tab_main.stop_requested.connect(self._on_stop)
        self.tab_main.config_changed.connect(self._sync_engine_config)
        self.tab_main.config_changed.connect(self._schedule_default_autosave)
        self.tab_main.select_zone_requested.connect(self._on_select_zone)
        self.tab_main.adjust_zone_requested.connect(self._on_adjust_zone)

        # Perfiles
        self.tab_profiles.save_profile.connect(self._save_profile)
        self.tab_profiles.load_profile.connect(self._load_profile)
        self.tab_profiles.delete_profile.connect(self._delete_profile)
        self.tab_profiles.reset_config.connect(self._reset_config)

    # ── Slots de UI ──────────────────────────────────────────────────────────

    @pyqtSlot(int)
    def _on_mode_changed(self, idx):
        new_mode = "ambilight" if idx == 0 else "colorfull"
        # Si el sistema está en marcha, detenerlo antes de cambiar de modo
        if self.engine.is_running and new_mode != self._mode:
            self._log(
                "Sistema en ejecución: deteniendo para cambiar de modo…",
                "INFO",
            )
            self.engine.stop()
            self._set_ui_active(False)
            self.tab_main.set_running(False, new_mode)

        self._mode = new_mode
        if self._mode == "ambilight":
            self.tab_main.set_ambilight_mode()
        else:
            self.tab_main.set_colorfull_mode()
        # Actualizar config del motor
        self.engine.config.mode = self._mode
        # Actualizar info en header
        mode_name = "Ambilight (Captura de Pantalla)" if self._mode == "ambilight" else "Color Full (Manual)"
        self._update_device_info_label()
        self._log(f"Modo cambiado a: {mode_name}", "INFO")

    @pyqtSlot(int)
    def _on_device_selected(self, idx):
        """
        Con proceso separado, el core gestiona su propio DeviceManager.
        Este slot solo actualiza el estado visual de la UI.
        La conexión real ocurre en el proceso core al arrancar.
        """
        dev = self.cmb_device.itemData(idx)
        if dev is None:
            self.device_mgr.current_device = None
            self._set_device_status_ui(False, "", "")
            return
        if (self.device_mgr.current_device and
                self.device_mgr.current_device.port == dev.port):
            return
        # Actualizar el ghost device para que la UI muestre el seleccionado
        self.device_mgr.current_device = dev
        self._set_device_status_ui(True, dev.model, dev.port)

    @pyqtSlot(bool, str, str)
    def _on_device_status_ui(self, connected: bool, model: str, port: str):
        """Señal del core process (MSG_DEVICE) — conexión serial real."""
        self._set_device_status_ui(connected, model, port)

    def _set_device_status_ui(self, connected: bool, model: str, port: str):
        """Actualiza el indicador visual de dispositivo (dot + textos)."""
        if connected and model:
            self.lbl_dot.setStyleSheet("color: #2ECC71; font-size: 12px;")
            self.lbl_conn_status.setText("Dispositivo listo")
            self.lbl_conn_status.setStyleSheet("color: #2ECC71; font-size: 11px; font-weight: 600;")
            motor = self._active_motor or getattr(self, "_ui_mode", self._mode)
            mode_name = "Ambilight" if motor == "ambilight" else "Color Full"
            self.lbl_device_info.setText(f"{model} ({port}) — {mode_name}")
            self.device_block.setToolTip(self.lbl_device_info.text())
        else:
            self.lbl_dot.setStyleSheet("color: #E74C3C; font-size: 12px;")
            self.lbl_conn_status.setText("Sin dispositivo")
            self.lbl_conn_status.setStyleSheet("color: #E74C3C; font-size: 12px; font-weight: 600;")
            self.lbl_device_info.setText("—")
            self.device_block.setToolTip("")

    def _update_device_info_label(self):
        dev = self.device_mgr.current_device
        if dev:
            motor = self._active_motor or getattr(self, "_ui_mode", self._mode)
            mode_name = "Ambilight" if motor == "ambilight" else "Color Full"
            self.lbl_device_info.setText(f"{dev.model} ({dev.port}) — {mode_name}")
            self.device_block.setToolTip(self.lbl_device_info.text())

    def _try_autostart(self):
        """Arranca el motor al iniciar (Windows o restauración de estado)."""
        if getattr(self, "_autostart_done", False):
            return
        # Autostart explícito O restauración de motor_running del perfil/settings
        should_start = (
            getattr(self, "_autostart", False)
            or getattr(self, "_restore_motor_on_start", False)
        )
        if not should_start:
            return
        if self.engine.is_running:
            self._autostart_done = True
            return
        try:
            target = getattr(self, "_restore_motor_mode", None) or getattr(
                self, "_ui_mode", self._mode
            )
            self._mode = target
            self._active_motor = target
            self._sync_engine_config(preserve_motor_mode=False)
            if not self.engine.device.current_device:
                raise RuntimeError("Sin dispositivo todavía")
            self._set_ui_active(True)
            self.engine.start()
            self.tab_main.set_running(True, target)
            self._autostart_done = True
            # El autoguardado de arranque (Default Profile) escribe
            # motor_running=False antes de este punto: dejar el estado real.
            self._save_settings()
            self._log(
                f"Inicio automático: perfil '{getattr(self, '_active_profile', '')}' "
                f"— motor {target}",
                "SUCCESS",
            )
        except Exception as e:
            self._log(f"Inicio automático falló: {e}", "ERROR")
            n = getattr(self, "_autostart_retries", 0) + 1
            self._autostart_retries = n
            if n < 15:
                QTimer.singleShot(2000, self._try_autostart)

    @pyqtSlot()
    def _on_start(self):
        """
        Inicia el motor correspondiente a la pestaña actual (_ui_mode).
        Si el otro motor estaba activo, lo detiene primero (exclusividad).
        """
        if not self.engine.device.current_device:
            inform(self, "Sin dispositivo",
                   "No hay ningún dispositivo LED conectado.\n"
                   "Conecta tu tira LED y espera a que sea detectada.")
            return

        self._core_restart_pending = False
        target = getattr(self, "_ui_mode", "ambilight")
        # Si ya corre el motor pedido, no hacer nada
        if self.engine.is_running and self._active_motor == target:
            return

        # Exclusividad: detener el otro motor si está activo
        if self.engine.is_running and self._active_motor and self._active_motor != target:
            self.engine.stop()
            self._active_motor = None

        self._mode = target
        self._active_motor = target
        self.tab_main._active_motor = target  # preview sigue al motor, no a la pestaña
        self._sync_engine_config(preserve_motor_mode=False)
        self._set_ui_active(True)
        self.engine.start()
        self.tab_main.set_running(True, target)
        # Forzar fuente de preview según motor iniciado
        if target == "colorfull":
            self.tab_main._update_preview_colorfull()
        elif hasattr(self.tab_main.preview, "set_ambilight_mode"):
            self.tab_main.preview.set_ambilight_mode()
        self._log(f"Motor iniciado: {'Ambilight' if target == 'ambilight' else 'Color Full'}", "INFO")
        self._save_settings()

    # Reinicio automático si el proceso motor muere con los LED encendidos
    _CORE_RESTART_MAX = 3            # como mucho 3 reinicios…
    _CORE_RESTART_WINDOW_S = 600.0   # …cada 10 minutos (evita bucles de caída)
    _CORE_RESTART_DELAY_MS = 2000

    @pyqtSlot(bool, str)
    def _on_core_died(self, was_running: bool, mode: str):
        self._set_ui_active(False)
        if not was_running or mode not in ("ambilight", "colorfull"):
            return
        import time
        now = time.monotonic()
        self._core_restarts = [t for t in self._core_restarts
                               if now - t < self._CORE_RESTART_WINDOW_S]
        if len(self._core_restarts) >= self._CORE_RESTART_MAX:
            self._log("El motor ha caído demasiadas veces seguidas: no se reinicia "
                      "solo. Pulsa Iniciar para volver a intentarlo.", "ERROR")
            return
        self._core_restarts.append(now)
        self._core_restart_pending = True
        self._log("Reiniciando el motor en 2 s…", "WARNING")
        QTimer.singleShot(self._CORE_RESTART_DELAY_MS, lambda: self._restart_motor(mode))

    def _restart_motor(self, mode: str):
        if not self._core_restart_pending or self.engine.is_running:
            return      # el usuario lo detuvo o lo arrancó entretanto
        self._core_restart_pending = False
        self._mode = mode
        self._active_motor = mode
        self.tab_main._active_motor = mode
        self._sync_engine_config(preserve_motor_mode=False)
        self._set_ui_active(True)
        self.engine.start()
        ok = self.engine.is_running
        self.tab_main.set_running(ok, mode if ok else None)
        if ok:
            self._log(f"Motor reiniciado ({mode})", "INFO")
        else:
            self._active_motor = None
            self._set_ui_active(False)

    @pyqtSlot()
    def _on_stop(self):
        """Detiene el motor activo. No inicia el otro."""
        self._core_restart_pending = False
        self.engine.stop()
        self._active_motor = None
        self._set_ui_active(False)
        self.tab_main.set_running(False, None)
        # Preview vuelve a la pestaña seleccionada
        if getattr(self, "_ui_mode", "ambilight") == "colorfull":
            self.tab_main._update_preview_colorfull()
        elif hasattr(self.tab_main.preview, "set_ambilight_mode"):
            self.tab_main.preview.set_ambilight_mode()
        self._log("Motor detenido", "INFO")
        self._save_settings()

    def _set_ui_active(self, active: bool):
        """
        Controla el modo pasivo de la UI cuando el motor está corriendo.
        active=True  → preview a 2 FPS, scan timer se ralentiza.
        active=False → preview vuelve a modo normal.
        """
        self.tab_main.preview.set_active_mode(active)
        # Con tira OK → scan silencioso cada 60 s; sin tira → cada 5 s
        if self.device_mgr.current_device:
            self._scan_timer.setInterval(60_000)
        else:
            self._scan_timer.setInterval(5_000)

    def _on_engine_status_ui(self, running: bool):
        if running:
            motor = self._active_motor or self._mode or "ambilight"
            self.tab_main.set_running(True, motor)
        else:
            self._active_motor = None
            self.tab_main.set_running(False, None)

    def _on_engine_status(self, running: bool):
        """Callback del motor (otro hilo) → usar bridge."""
        self.bridge.status_signal.emit(running)

    def _on_preview_colors(self, colors: dict, frame=None):
        """Callback del motor (otro hilo) → bridge → UI."""
        self.bridge.preview_signal.emit(colors, frame)

    @pyqtSlot()
    def _on_select_zone(self):
        """Abre el overlay de selección de zona de captura."""
        self._open_zone_overlay("select")

    @pyqtSlot()
    def _on_adjust_zone(self):
        """Abre el overlay para reajustar la zona."""
        self._open_zone_overlay("adjust")

    def _open_zone_overlay(self, mode: str):
        from .zone_selector import open_zone_selector, open_zone_adjuster

        mon_data = self.tab_main.cmb_monitor.currentData()
        if mon_data is None:
            self._log("No hay monitor seleccionado.", "WARNING")
            return

        if mode == "adjust":
            # Obtener la zona actual guardada
            cfg = self.tab_main.get_config()
            existing = cfg.get("region")
            if not existing:
                # Si no hay zona personalizada, usar el monitor completo
                existing = {
                    "left": mon_data["left"], "top": mon_data["top"],
                    "width": mon_data["width"], "height": mon_data["height"]
                }

        action_label = "seleccionada" if mode == "select" else "ajustada"
        self._log(
            "Arrastra para definir la zona de captura. ESC = cancelar."
            if mode == "select" else
            "Mueve o redimensiona la zona. ENTER o botón Aceptar para confirmar.",
            "INFO"
        )
        self.hide()
        QApplication.processEvents()

        def on_zone(region: dict):
            self.show_normal()
            self.tab_main.cmb_resolution.setCurrentText("Personalizada")
            self.tab_main.spin_reg_x.setValue(region["left"])
            self.tab_main.spin_reg_y.setValue(region["top"])
            self.tab_main.spin_reg_w.setValue(region["width"])
            self.tab_main.spin_reg_h.setValue(region["height"])
            self.tab_main.widget_custom_region.setVisible(True)
            self.tab_main.update_region_label(region)
            self._sync_engine_config()
            self._log(
                f"Zona {action_label}: "
                f"{region['width']}x{region['height']} "
                f"@ ({region['left']},{region['top']})",
                "SUCCESS"
            )

        def on_cancel():
            self.show_normal()
            self._log("Operación de zona cancelada.", "INFO")

        if mode == "select":
            self._zone_overlay = open_zone_selector(mon_data, on_zone, on_cancel)
        else:
            self._zone_overlay = open_zone_adjuster(
                mon_data, existing, on_zone, on_cancel
            )

    # ── Sincronización con motor ──────────────────────────────────────────────

    def _active_main_tab(self):
        """Controles principales: siempre Ambilight (Color Full vacío por ahora)."""
        return self.tab_main


    def _sync_engine_config(self, preserve_motor_mode: bool = False):
        """
        Propaga la configuración de la UI al motor.
        preserve_motor_mode=True: no cambia el motor (solo parámetros).
        Con motor activo, ecfg.mode SIEMPRE es el del motor activo (nunca el de la pestaña).
        """
        cfg_dict = self._active_main_tab().get_config()
        ecfg = self.engine.config

        # Regla de oro: motor activo manda sobre la pestaña.
        if self._active_motor in ("ambilight", "colorfull"):
            ecfg.mode = self._active_motor
            self._mode = self._active_motor
        elif not preserve_motor_mode:
            ecfg.mode = getattr(self, "_ui_mode", self._mode)
            self._mode = ecfg.mode
        ecfg.monitor_index = cfg_dict["monitor_index"]
        ecfg.region = cfg_dict["region"]
        ecfg.fps_target = cfg_dict["fps_target"]
        ecfg.capture_mode = str(cfg_dict.get("capture_mode", "auto"))
        ecfg.dynamic_fps = cfg_dict.get("dynamic_fps", True)
        ecfg.cpu_throttle_threshold = float(cfg_dict.get("cpu_throttle_threshold", 75.0))
        ecfg.fps_min = int(cfg_dict.get("fps_min", 15))

        ecfg.brightness = cfg_dict["brightness"]
        ecfg.brightness_gain = float(cfg_dict.get("brightness_gain", 1.0))
        ecfg.saturation = cfg_dict["saturation"]
        ecfg.saturation_gain = float(cfg_dict.get("saturation_gain", 1.0))
        ecfg.smoothing = cfg_dict["smoothing"]
        ecfg.blur = float(cfg_dict.get("blur", 0.15))
        ecfg.gamma = float(cfg_dict.get("gamma", 1.4))
        ecfg.color_temp = int(cfg_dict.get("color_temp", 6500))
        ecfg.red_gain = float(cfg_dict.get("red_gain", 1.0))
        ecfg.green_gain = float(cfg_dict.get("green_gain", 1.0))
        ecfg.blue_gain = float(cfg_dict.get("blue_gain", 1.0))

        ecfg.blackbars_enabled = bool(cfg_dict.get("blackbars_enabled", False))
        ecfg.blackbars_mode = str(cfg_dict.get("blackbars_mode", "Predeterminado"))
        ecfg.blackbars_threshold = float(cfg_dict.get("blackbars_threshold", 0.12))
        ecfg.blackbars_stable = int(cfg_dict.get("blackbars_stable", 10))
        ecfg.blackbars_unknown = int(cfg_dict.get("blackbars_unknown", 200))
        ecfg.blackbars_inconsist = int(cfg_dict.get("blackbars_inconsist", 5))
        ecfg.blackbars_border = int(cfg_dict.get("blackbars_border", 2))

        ecfg.top_leds = cfg_dict["top_leds"]
        ecfg.right_leds = cfg_dict["right_leds"]
        ecfg.bottom_leds = cfg_dict["bottom_leds"]
        ecfg.left_leds = cfg_dict["left_leds"]

        ecfg.top_enabled = cfg_dict["top_enabled"]
        ecfg.right_enabled = cfg_dict["right_enabled"]
        ecfg.bottom_enabled = cfg_dict["bottom_enabled"]
        ecfg.left_enabled = cfg_dict["left_enabled"]

        ecfg.top_inv = cfg_dict["top_inv"]
        ecfg.right_inv = cfg_dict["right_inv"]
        ecfg.bottom_inv = cfg_dict["bottom_inv"]
        ecfg.left_inv = cfg_dict["left_inv"]
        ecfg.test_pattern = bool(cfg_dict.get("test_pattern", False))

        ecfg.top_color = cfg_dict.get("top_color", (128, 0, 255))
        ecfg.right_color = cfg_dict.get("right_color", (128, 0, 255))
        ecfg.bottom_color = cfg_dict.get("bottom_color", (128, 0, 255))
        ecfg.left_color = cfg_dict.get("left_color", (128, 0, 255))

        # Propagar config completa al core en caliente (sin reiniciar motor)
        if self.engine.is_running:
            self.engine._send_config_update()

        # En modo color full activo: despertar al worker para reenviar el nuevo color.
        if self.engine.is_running and (
            self._active_motor == "colorfull" or ecfg.mode == "colorfull"
        ):
            self.engine.notify_colorfull_change()

    # ── Escaneo de dispositivos ───────────────────────────────────────────────

    def _load_monitors(self):
        monitors = self.engine.capture.get_monitors()
        self.tab_main.update_monitors(monitors)

    def _first_scan(self):
        """Primer escaneo al arrancar. Usa señal Qt para cruzar al hilo UI de forma segura."""
        if self._scanning:
            return
        self._scanning = True

        def _worker():
            try:
                self._log("Escaneando dispositivos Skydimo...", "DEBUG")
                devices = self.device_mgr.scan_devices(quiet=False)
                # Señal Qt → garantiza ejecución en hilo UI (queued connection automática)
                self.bridge.scan_done_signal.emit(devices, True)
            finally:
                self._scanning = False

        t = threading.Thread(target=_worker, daemon=True, name="DeviceScan-First")
        t.start()

    def _first_scan_done(self, devices):
        """Callback en hilo UI: procesa resultado del primer scan y arranca timer."""
        self._update_device_combo(devices)
        # Arrancar timer periódico DESPUÉS de que auto-connect se ejecutó
        self._scan_timer.start(60000)

    def _scan_devices(self):
        """
        Escaneo periódico en hilo de fondo.
        - Con dispositivo OK: silencio total (quiet), solo comprueba presencia.
        - Sin dispositivo: logs normales, reintento de detección.
        """
        if self._scanning:
            return
        # Con el motor en marcha la tira es del proceso core (que se reconecta
        # solo y avisa por MSG_DEVICE). Escanear aquí abriría COMx y podría
        # chocar con un reintento de conexión del core.
        if self.engine.is_running:
            return
        self._scanning = True
        has_device = self.device_mgr.current_device is not None

        def _worker():
            try:
                if not has_device:
                    self._log("Escaneando dispositivos Skydimo...", "DEBUG")
                # Si ya hay tira, no spamear logs de COM1/COM4 ignorados
                devices = self.device_mgr.scan_devices(quiet=has_device)
                self.bridge.scan_done_signal.emit(devices, False)
            finally:
                self._scanning = False

        t = threading.Thread(target=_worker, daemon=True, name="DeviceScan")
        t.start()

    @pyqtSlot(list, bool)
    def _on_scan_done(self, devices: list, is_first: bool):
        """Recibe el resultado del scan en el hilo UI (via señal Qt)."""
        was_connected = self.device_mgr.current_device is not None

        self._update_device_combo(devices)

        if is_first:
            # Arrancar timer periódico solo tras el primer scan completo
            # 60 s si hay dispositivo; 5 s si no (buscar sin spamear)
            interval = 60_000 if self.device_mgr.current_device else 5_000
            self._scan_timer.start(interval)
            if getattr(self, "_autostart", False) and not getattr(self, "_autostart_done", False):
                QTimer.singleShot(800, self._try_autostart)
        else:
            # Ajustar ritmo según estado actual
            if self.device_mgr.current_device:
                self._scan_timer.setInterval(60_000)
            else:
                self._scan_timer.setInterval(5_000)

        # Solo loggear cambios de estado relevantes
        if was_connected and self.device_mgr.current_device is not None:
            pass  # silencio — todo OK, ya conectado
        elif was_connected and self.device_mgr.current_device is None:
            self._log("Dispositivo Skydimo desconectado — reanudando detección", "ERROR")
        elif not was_connected and self.device_mgr.current_device is None and not is_first:
            # Como máximo un aviso cada ciclo de scan (ya rate-limited por el timer)
            self._log("Sin dispositivo Skydimo detectado", "ERROR")
        elif not was_connected and self.device_mgr.current_device is not None:
            self._log(
                f"Dispositivo listo: {self.device_mgr.current_device.model} "
                f"({self.device_mgr.current_device.port})",
                "INFO",
            )

    def _update_device_combo(self, devices):
        # Puerto actualmente conectado (para restaurar o saltar auto-connect)
        current_port = (
            self.device_mgr.current_device.port
            if self.device_mgr.current_device else None
        )

        # Bloquear señales durante TODA la actualización del combo
        # para que setCurrentIndex no dispare _on_device_selected
        self.cmb_device.blockSignals(True)
        self.cmb_device.clear()

        if not devices:
            self.cmb_device.addItem("Sin dispositivos detectados")
            self.cmb_device.blockSignals(False)
            # Sin dispositivos: limpiar ghost y estado visual
            self.device_mgr.current_device = None
            self._set_device_status_ui(False, "", "")
            return

        for d in devices:
            label = f"{d.model} — {d.port}"
            self.cmb_device.addItem(label, userData=d)

        # Restaurar selección visual del dispositivo ya conectado
        target_idx = 0
        if current_port:
            for i in range(self.cmb_device.count()):
                dev = self.cmb_device.itemData(i)
                if dev and dev.port == current_port:
                    target_idx = i
                    break

        self.cmb_device.setCurrentIndex(target_idx)
        self.cmb_device.blockSignals(False)  # Desbloquear DESPUÉS de setCurrentIndex

        # El proceso core hace su propio scan+autoconnect al arrancar.
        # El proceso GUI solo actualiza el ghost device para mostrar estado en la UI.
        # No llamar device_mgr.connect() aquí — abriría el puerto COM y
        # rompería la conexión que el proceso core ya tiene abierta.
        dev = self.cmb_device.itemData(target_idx)
        if dev:
            # Ghost: solo para display — no abre el puerto
            self.device_mgr.current_device = dev
            # Actualizar indicador visual YA (sin esperar a que el core arranque)
            self._set_device_status_ui(True, dev.model, dev.port)
        else:
            self.device_mgr.current_device = None
            self._set_device_status_ui(False, "", "")

    # ── Perfiles ──────────────────────────────────────────────────────────────

    def _refresh_profiles_list(self):
        from core.profiles import list_profile_names, ensure_default_profile
        ensure_default_profile()
        names = list_profile_names()
        active = getattr(self, "_active_profile", "") or ""
        self.tab_profiles.refresh_profiles(names, active_name=active)

    def _update_profile_status_btn(self):
        """Perfil cargado OK → nombre en verde neón."""
        if not hasattr(self, "btn_app_status"):
            return
        name = getattr(self, "_active_profile", None) or "Default Profile"
        self.btn_app_status.setText(name)
        self.btn_app_status.setToolTip(f"Perfil cargado: {name}")
        self.btn_app_status.setStyleSheet("")

    def _show_profile_error(self, name: str):
        """Error de carga → 'Error: (nombre)' en rojo neón (discreto)."""
        if not hasattr(self, "btn_app_status"):
            return
        self.btn_app_status.setText(f"Error: {name}")
        self.btn_app_status.setToolTip(f"Error al cargar el perfil: {name}")
        self.btn_app_status.setStyleSheet(
            "QPushButton#btn_app_status { color: #FF2A2A; }")

    def _save_profile(self, name: str):
        from core.profiles import save_profile
        cfg = self.tab_main.get_config()
        if self._active_motor in ("ambilight", "colorfull"):
            cfg["mode"] = self._active_motor
            cfg["motor_running"] = True
        else:
            cfg["mode"] = getattr(self, "_ui_mode", self._mode)
            cfg["motor_running"] = False
        if save_profile(name, cfg):
            self._active_profile = name
            self._update_profile_status_btn()
            self.tab_profiles.set_active_profile(name)
            self._save_settings()
            self._log(f"Perfil guardado: {name}", "SUCCESS")
            self.tab_profiles.set_status(f"✅ Perfil '{name}' guardado correctamente.", "#2ECC71")
            self._refresh_profiles_list()
        else:
            self._log(f"Error guardando perfil: {name}", "ERROR")

    def _schedule_default_autosave(self):
        """
        Con "Default Profile" activo, cada cambio se guarda en él solo
        (1 s después del último, para no escribir en cada paso de un slider).
        Con un perfil propio activo no se guarda: hay que pulsar "Guardar".
        """
        t = getattr(self, "_autosave_timer", None)
        if t is None:
            t = QTimer(self)
            t.setSingleShot(True)
            t.setInterval(1000)
            t.timeout.connect(self._autosave_default_profile)
            self._autosave_timer = t
        t.start()

    def _autosave_default_profile(self):
        from core.profiles import save_profile, DEFAULT_PROFILE_NAME
        # Se comprueba al disparar: si entretanto se cargó otro perfil, no se toca
        if getattr(self, "_active_profile", DEFAULT_PROFILE_NAME) != DEFAULT_PROFILE_NAME:
            return
        cfg = self.tab_main.get_config()
        if self._active_motor in ("ambilight", "colorfull"):
            cfg["mode"] = self._active_motor
            cfg["motor_running"] = True
        else:
            cfg["mode"] = getattr(self, "_ui_mode", self._mode)
            cfg["motor_running"] = False
        if save_profile(DEFAULT_PROFILE_NAME, cfg):
            self._save_settings()

    @pyqtSlot(str)
    def _load_profile(self, name: str):
        from core.profiles import load_profile
        cfg = load_profile(name)
        if cfg:
            mode = cfg.get("mode", "ambilight")
            motor_running = bool(cfg.get("motor_running", False))
            if hasattr(self, "tabs"):
                self.tabs.setCurrentIndex(0 if mode == "ambilight" else 1)
            self.tab_main.apply_config(cfg)
            self._active_profile = name
            self._update_profile_status_btn()
            self.tab_profiles.set_active_profile(name)
            self._save_settings()
            self._log(f"Perfil cargado: {name}", "SUCCESS")
            self.tab_profiles.set_status(f"✅ Perfil '{name}' cargado.", "#2ECC71")
            self._refresh_profiles_list()

            if motor_running and mode in ("ambilight", "colorfull"):
                if self.engine.is_running and self._active_motor != mode:
                    self.engine.stop()
                    self._active_motor = None
                self._ui_mode = mode
                self._mode = mode
                self._active_motor = mode
                self._sync_engine_config(preserve_motor_mode=False)
                if not self.engine.is_running:
                    if self.engine.device.current_device:
                        self._set_ui_active(True)
                        self.engine.start()
                        self.tab_main.set_running(True, mode)
                    else:
                        self._log("Perfil pide motor ON pero no hay dispositivo.", "WARNING")
                        self._active_motor = None
                        self.tab_main.set_running(False, None)
                else:
                    self.tab_main.set_running(True, mode)
            else:
                if self.engine.is_running:
                    self.engine.stop()
                self._active_motor = None
                self._set_ui_active(False)
                self.tab_main.set_running(False, None)
                self._sync_engine_config(preserve_motor_mode=True)
        else:
            self._log(f"Perfil no encontrado: {name}", "WARNING")
            self._show_profile_error(name)
            self.tab_profiles.set_status(f"❌ Error al cargar '{name}'.", "#E05555")

    def _reset_config(self):
        """Restablecer a valores predeterminados sin cambiar pestaña ni motor."""
        self.tab_main.reset_to_defaults()
        self._sync_engine_config(preserve_motor_mode=True)
        self._log("Configuración restablecida a valores predeterminados.", "SUCCESS")
        self.tab_profiles.set_status("✅ Configuración restablecida.", "#2ECC71")

    @pyqtSlot(str)
    def _delete_profile(self, name: str):
        from core.profiles import delete_profile, DEFAULT_PROFILE_NAME, load_profile
        if name == DEFAULT_PROFILE_NAME:
            self.tab_profiles.set_status("❌ Default Profile no se puede eliminar.", "#E05555")
            return
        if delete_profile(name):
            self._log(f"Perfil eliminado: {name}", "INFO")
            self.tab_profiles.set_status(f"🗑 Perfil '{name}' eliminado.", "#E05555")
            if getattr(self, "_active_profile", "") == name:
                self._active_profile = DEFAULT_PROFILE_NAME
                self.tab_profiles.set_active_profile(self._active_profile)
                cfg = load_profile(DEFAULT_PROFILE_NAME)
                if cfg:
                    mode = cfg.get("mode", "ambilight")
                    if hasattr(self, "tabs"):
                        self.tabs.setCurrentIndex(0 if mode == "ambilight" else 1)
                    self.tab_main.apply_config(cfg)
                    self._sync_engine_config(preserve_motor_mode=True)
            self._update_profile_status_btn()
            self._save_settings()
            self._refresh_profiles_list()

    # ── Configuración persistente ─────────────────────────────────────────────

    def _save_settings(self):
        from core.profiles import save_settings
        cfg = self.tab_main.get_config()
        if self._active_motor in ("ambilight", "colorfull"):
            cfg["mode"] = self._active_motor
            cfg["motor_running"] = True
        else:
            cfg["mode"] = getattr(self, "_ui_mode", self._mode)
            cfg["motor_running"] = False
        cfg["window_w"] = self.width()
        cfg["window_h"] = self.height()
        cfg["active_profile"] = getattr(self, "_active_profile", "") or ""
        save_settings(cfg)

    def _load_settings(self):
        """
        Al arrancar (app o Windows):
        1) Lee el último perfil activo desde settings.json
        2) Carga ese perfil desde profiles/*.ambilight.json
        3) Lo marca como activo y seleccionado en la lista
        """
        from core.profiles import (
            load_settings, load_profile, DEFAULT_PROFILE_NAME,
            ensure_default_profile, list_profile_names,
        )
        ensure_default_profile()
        settings = load_settings() or {}

        active = settings.get("active_profile") or DEFAULT_PROFILE_NAME
        names = list_profile_names()
        if active not in names:
            active = DEFAULT_PROFILE_NAME if DEFAULT_PROFILE_NAME in names else (names[0] if names else DEFAULT_PROFILE_NAME)
        self._active_profile = active
        self._update_profile_status_btn()

        # Preferir el JSON del perfil nombrado; si no existe, settings.json
        cfg = load_profile(active) or settings
        motor_running = False
        mode = "ambilight"
        if cfg:
            mode = cfg.get("mode", settings.get("mode", "ambilight"))
            # Preferir motor_running del settings (más reciente) o del perfil
            motor_running = bool(
                settings.get("motor_running", cfg.get("motor_running", False))
            )
            if hasattr(self, "tabs"):
                self.tabs.setCurrentIndex(0 if mode == "ambilight" else 1)
            self.tab_main.apply_config(cfg)
            self._ui_mode = mode if mode in ("ambilight", "colorfull") else "ambilight"
            self._mode = self._ui_mode
            self._sync_engine_config(preserve_motor_mode=True)
        # Tamaño de ventana desde settings (no depende del perfil)
        if "window_w" in settings and "window_h" in settings:
            self.resize(settings["window_w"], settings["window_h"])

        self.tab_profiles.set_active_profile(self._active_profile)
        self._refresh_profiles_list()
        self._log(f"Perfil activo al inicio: {self._active_profile}", "INFO")

        # Recordar si el motor debe arrancar (autostart o restauración)
        self._restore_motor_on_start = motor_running and mode in ("ambilight", "colorfull")
        self._restore_motor_mode = mode if motor_running else None

    # ── Logging ───────────────────────────────────────────────────────────────

    def _log(self, msg: str, level: str = "INFO"):
        """Registra un mensaje. El widget de logs lo recibe vía _QtLogHandler automáticamente."""
        log_level = {
            "DEBUG": logging.DEBUG, "INFO": logging.INFO,
            "WARNING": logging.WARNING, "ERROR": logging.ERROR,
            "CRITICAL": logging.CRITICAL, "SUCCESS": logging.INFO,
        }.get(level, logging.INFO)
        # Un único logger — el _QtLogHandler del widget lo captura sin duplicar
        logging.getLogger("skydimo").log(log_level, msg)

    # ── Ciclo de vida de la ventana ───────────────────────────────────────────

    def closeEvent(self, event):
        """Al cerrar la ventana, minimizar a la bandeja."""
        if getattr(self, "_quitting", False):
            event.accept()  # salida real: el estado ya se guardó en _quit_app
            return
        event.ignore()
        self._silence_ui(True)
        self.hide()
        self.tray.showMessage(
            "Ambilight Control",
            "La aplicación sigue ejecutándose en la bandeja del sistema.",
            QSystemTrayIcon.MessageIcon.Information,
            2000
        )
        self._save_settings()

    def changeEvent(self, event):
        """Detecta minimización / maximización."""
        from PyQt6.QtCore import QEvent
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            minimized = bool(self.windowState() & Qt.WindowState.WindowMinimized)
            self._silence_ui(minimized)
            if hasattr(self, "title_bar"):
                if self.isMaximized():
                    self.title_bar.btn_max.setText(ICON_RESTORE)
                    self.title_bar.btn_max.setToolTip("Restaurar")
                else:
                    self.title_bar.btn_max.setText(ICON_MAX)
                    self.title_bar.btn_max.setToolTip("Maximizar")
            self._apply_window_mask()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_window_mask()

    def _apply_window_mask(self):
        """Esquinas redondeadas (mismo radio visual que los GroupBox)."""
        from PyQt6.QtGui import QPainterPath, QRegion
        r = 0 if self.isMaximized() else getattr(self, "_corner_radius", 10)
        if r <= 0:
            self.clearMask()
            return
        path = QPainterPath()
        path.addRoundedRect(0, 0, self.width(), self.height(), r, r)
        self.setMask(QRegion(path.toFillPolygon().toPolygon()))

    def _silence_ui(self, silent: bool):
        """
        Activa o desactiva el modo silencioso de la UI.

        silent=True  → el preview deja de repintarse, el scan timer se para.
        silent=False → se restauran los timers y el preview vuelve a dibujar.

        El motor de C++ en su propio hilo no se toca: sigue enviando LEDs sin
        interrupciones independientemente del estado visual de la ventana.
        """
        preview = self.tab_main.preview
        preview.set_silent(silent)

        # Notificar al motor: cuando está silenciosa/oculta, saltar preview
        # generate_preview_colors → ahorra ~300µs/s de CPU cuando nadie la ve.
        self.engine.set_window_hidden(silent)

        if silent:
            # Pausar el scan de dispositivos mientras la ventana no es visible.
            # El motor sigue funcionando — solo la UI queda quieta.
            self._scan_timer.stop()
        else:
            # Restaurar scan timer al volver a ser visible
            if not self._scan_timer.isActive():
                interval = 60_000 if self.device_mgr.current_device else 5_000
                self._scan_timer.start(interval)
            # Forzar un repintado del preview para mostrar el estado actual
            preview.update()

    def _on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.show_normal()

    def start_hidden(self):
        """Arranque en la bandeja: sin esto el motor generaba y enviaba la
        vista previa (4 veces/s) a una ventana que nadie ve, hasta que el
        usuario la abría y cerraba una vez."""
        self.tab_main.preview.set_silent(True)
        self.engine.set_window_hidden(True)

    def show_normal(self):
        self._silence_ui(False)
        self.showNormal()
        self.activateWindow()
        self.raise_()

    def _quit_app(self):
        """Cierre completo de la aplicación."""
        self._save_settings()
        # Qt 6 dispara closeEvent al hacer quit(): sin esto, ese segundo
        # guardado (con el motor ya detenido) sobrescribe motor_running=False.
        self._quitting = True
        self.engine.shutdown()   # termina el proceso core limpiamente
        self.device_mgr.disconnect()
        self.tray.hide()
        QApplication.quit()
