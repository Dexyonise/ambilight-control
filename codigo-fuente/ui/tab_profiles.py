"""
ui/tab_profiles.py
Pestaña de gestión de perfiles guardados.

- Lista en carpeta profiles/ (raíz de la app)
- Perfil activo: morado neón oscuro
- Perfil seleccionado: morado neón más claro
- Cargar / Borrar actúan sobre el perfil seleccionado
"""

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QListWidget, QListWidgetItem,
    QPushButton, QLabel, QGridLayout
)
from PyQt6.QtCore import pyqtSignal, Qt
from PyQt6.QtGui import QColor, QBrush

from core.profiles import load_profile
from .dialogs import ask_text, confirm, inform


# Morado neón oscuro = perfil activo
_CLR_ACTIVE_BG = QColor(58, 24, 110)      # #3A186E
_CLR_ACTIVE_FG = QColor(200, 170, 255)    # texto claro

# Morado neón más claro = perfil seleccionado (foco de lista)
_CLR_SELECTED_BG = QColor(123, 63, 242)   # #7B3FF2
_CLR_SELECTED_FG = QColor(255, 255, 255)

_CLR_NORMAL_FG = QColor(192, 194, 216)    # #C0C2D8

# Resumen del perfil seleccionado: (etiqueta, clave, formato)
_SUMMARY = (
    ("Brillo", "brightness", lambda v: f"{v * 100:.0f}%"),
    ("Saturación", "saturation_gain", lambda v: f"{v:.1f}x"),
    ("Velocidad", "fps_target", lambda v: f"{v} FPS"),
    ("Suavizado", "smoothing", lambda v: f"{v * 100:.0f}%"),
    ("Gamma", "gamma", lambda v: f"{v:.1f}"),
    ("Temperatura", "color_temp", lambda v: f"{v} K"),
)
_SUMMARY_SIDES = (("Arriba", "top"), ("Derecha", "right"),
                  ("Abajo", "bottom"), ("Izquierda", "left"))


class ProfilesTab(QWidget):
    load_profile = pyqtSignal(str)   # nombre del perfil a cargar
    save_profile = pyqtSignal(str)   # nombre con que guardar
    delete_profile = pyqtSignal(str) # nombre a eliminar
    reset_config = pyqtSignal()      # restablecer a valores predeterminados

    def __init__(self, parent=None):
        super().__init__(parent)
        self._active_name: str = ""
        self._setup_ui()

    def _setup_ui(self):
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 6, 14, 14)
        lay.setSpacing(12)

        def panel(margins):
            box = QWidget()
            box.setObjectName("card")
            box.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            v = QVBoxLayout(box)
            v.setContentsMargins(*margins)
            v.setSpacing(12)
            return box, v

        # ── Izquierda: lista y acciones ──────────────────────────────────
        left, llay = panel((16, 12, 16, 14))
        title = QLabel("Perfiles guardados")
        title.setObjectName("lbl_card_title")
        llay.addWidget(title)

        self.list_widget = QListWidget()
        self.list_widget.setObjectName("profiles_list")
        self.list_widget.setMinimumHeight(200)
        self.list_widget.setToolTip(
            "Cada perfil es un archivo .ambilight.json en la carpeta profiles/.\n"
            "Puedes copiarlos o crearlos a mano (deben incluir "
            "\"format\": \"ambilight_profile\").")
        # Estilos: selected = morado claro; el activo se pinta por ítem
        self.list_widget.setStyleSheet("""
            QListWidget#profiles_list {
                background-color: #13152A;
                border: 1px solid #2E2A50;
                border-radius: 8px;
                color: #C0C2D8;
                outline: none;
                font-size: 15px;
            }
            QListWidget#profiles_list::item {
                padding: 10px 14px;
                border-left: 3px solid transparent;
            }
            QListWidget#profiles_list::item:selected {
                background-color: #1E1535;
                border-left-color: #C084FC;
                color: #E8E4FF;
            }
            QListWidget#profiles_list::item:hover:!selected {
                background-color: #1A1830;
                border-left-color: #7B3FF2;
                color: #E0D4FF;
            }
        """)
        llay.addWidget(self.list_widget, stretch=1)

        self.btn_load = QPushButton("Cargar perfil")
        self.btn_save = QPushButton("Guardar como…")
        self.btn_delete = QPushButton("Borrar perfil")
        self.btn_reset = QPushButton("Restablecer configuración")
        for btn in (self.btn_load, self.btn_save):
            btn.setStyleSheet("font-size: 14px;")
        self.btn_delete.setStyleSheet(
            "QPushButton { color: #F87171; background-color: #1A0A0A; border: 1px solid #5A1A1A; border-radius: 8px; font-size: 14px; }"
            "QPushButton:hover { background-color: #2A0F0F; border-color: #F87171; }"
        )
        self.btn_reset.setStyleSheet(
            "QPushButton { color: #FBB040; background-color: #1A1200; border: 1px solid #5A3A00; border-radius: 8px; font-size: 14px; }"
            "QPushButton:hover { background-color: #2A1E00; border-color: #FBB040; }"
        )
        for btn in (self.btn_load, self.btn_save, self.btn_delete, self.btn_reset):
            btn.setFixedHeight(40)

        row = QHBoxLayout()
        row.setSpacing(8)
        for btn in (self.btn_load, self.btn_save, self.btn_delete):
            row.addWidget(btn)
        llay.addLayout(row)

        self.lbl_status = QLabel(
            "Selecciona un perfil y pulsa Cargar perfil o Borrar perfil."
        )
        self.lbl_status.setStyleSheet("color: #7B7E99; font-size: 11px;")
        llay.addWidget(self.lbl_status)

        # ── Derecha: qué contiene el perfil seleccionado ─────────────────
        right, rlay = panel((20, 16, 20, 16))
        self.lbl_summary_name = QLabel("—")
        self.lbl_summary_name.setObjectName("lbl_app_title")
        rlay.addWidget(self.lbl_summary_name)
        self.lbl_summary_state = QLabel("")
        self.lbl_summary_state.setStyleSheet("color: #7B7E99; font-size: 14px;")
        rlay.addWidget(self.lbl_summary_state)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(12)
        self.summary = {}
        rows = [(text, key) for text, key, _ in _SUMMARY] + [(None, None)] + list(_SUMMARY_SIDES)
        for i, (text, key) in enumerate(rows):
            if text is None:
                grid.setRowMinimumHeight(i, 18)
                continue
            name = QLabel(text)
            name.setStyleSheet("color: #7B7E99; font-size: 14px;")
            value = QLabel("—")
            value.setStyleSheet("color: #C084FC; font-size: 14px; font-weight: 600;")
            grid.addWidget(name, i, 0)
            grid.addWidget(value, i, 1, Qt.AlignmentFlag.AlignRight)
            self.summary[key] = value
        rlay.addLayout(grid)
        rlay.addStretch()
        rlay.addWidget(self.btn_reset)

        lay.addWidget(left, stretch=62)
        lay.addWidget(right, stretch=38)

        self.btn_save.clicked.connect(self._on_save)
        self.btn_load.clicked.connect(self._on_load)
        self.btn_delete.clicked.connect(self._on_delete)
        self.btn_reset.clicked.connect(self._on_reset)
        # Doble clic = cargar (mismo flujo que el botón)
        self.list_widget.doubleClicked.connect(self._on_load)
        self.list_widget.currentItemChanged.connect(lambda *_: self._show_summary())

    def _show_summary(self):
        """Rellena el panel derecho con el contenido del perfil seleccionado."""
        name = self._selected_name()
        cfg = (load_profile(name) if name else None) or {}
        self.lbl_summary_name.setText(name or "—")
        self.lbl_summary_state.setText(
            "Perfil en uso" if name and name == self._active_name else "Sin cargar")
        for _, key, fmt in _SUMMARY:
            self.summary[key].setText(fmt(cfg[key]) if key in cfg else "—")
        for _, side in _SUMMARY_SIDES:
            if not cfg:
                text = "—"
            elif cfg.get(f"{side}_enabled", False):
                text = f"{cfg.get(f'{side}_leds', 0)} LEDs"
            else:
                text = "Apagado"
            self.summary[side].setText(text)

    def set_active_profile(self, name: str):
        """Marca el perfil actualmente aplicado (morado neón oscuro)."""
        self._active_name = name or ""
        self._restyle_items()
        self._show_summary()

    def refresh_profiles(self, names: list[str], active_name: str = ""):
        """
        Rellena la lista.
        active_name: perfil en uso (morado oscuro).
        """
        if active_name:
            self._active_name = active_name

        prev = self._selected_name()
        self.list_widget.blockSignals(True)
        self.list_widget.clear()

        for name in names:
            item = QListWidgetItem(name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
            self.list_widget.addItem(item)

        self.list_widget.blockSignals(False)
        self._restyle_items()

        # Seleccionar el perfil activo (prioridad); si no, el previo; si no, el primero
        select_name = self._active_name or prev
        if select_name:
            matches = self.list_widget.findItems(select_name, Qt.MatchFlag.MatchExactly)
            if matches:
                self.list_widget.setCurrentItem(matches[0])
            elif self.list_widget.count() > 0:
                self.list_widget.setCurrentRow(0)
        elif self.list_widget.count() > 0:
            self.list_widget.setCurrentRow(0)
        self._show_summary()

    def _restyle_items(self):
        """Aplica color de perfil activo (el selected lo maneja el stylesheet)."""
        for i in range(self.list_widget.count()):
            item = self.list_widget.item(i)
            name = item.text()
            if name == self._active_name:
                item.setBackground(QBrush(_CLR_ACTIVE_BG))
                item.setForeground(QBrush(_CLR_ACTIVE_FG))
                # Marca visual en el texto
                if not name.endswith(" ●"):
                    item.setText(name)  # nombre limpio; color ya indica activo
                item.setToolTip("Perfil activo")
            else:
                item.setBackground(QBrush(QColor(0, 0, 0, 0)))
                item.setForeground(QBrush(_CLR_NORMAL_FG))
                item.setToolTip("")

    def _selected_name(self) -> str:
        item = self.list_widget.currentItem()
        return item.text() if item else ""

    def _on_save(self):
        name, ok = ask_text(
            self, "Guardar perfil", "Nombre del perfil:",
            self._selected_name() or "Mi Perfil")
        if ok and name.strip():
            self.save_profile.emit(name.strip())

    def _on_load(self):
        name = self._selected_name()
        if not name:
            inform(self, "Cargar perfil",
                   "Selecciona un perfil de la lista y luego pulsa Cargar perfil.")
            return
        self.load_profile.emit(name)

    def _on_delete(self):
        name = self._selected_name()
        if not name:
            inform(self, "Borrar perfil",
                   "Selecciona un perfil de la lista y luego pulsa Borrar perfil.")
            return
        if name == "Default Profile":
            inform(self, "Borrar perfil",
                   "El perfil \"Default Profile\" no se puede eliminar.")
            return
        if confirm(self, "Confirmar eliminación",
                   f"¿Eliminar el perfil \"{name}\"? Esta acción no se puede deshacer.",
                   ok="Eliminar"):
            self.delete_profile.emit(name)

    def _on_reset(self):
        if confirm(self, "Restablecer configuración",
                   "¿Restablecer todos los parámetros a los valores predeterminados?\n"
                   "El estado del motor (encendido/apagado) no se modificará.",
                   ok="Restablecer"):
            self.reset_config.emit()

    def set_status(self, msg: str, color: str = "#7B7E99"):
        self.lbl_status.setText(msg)
        self.lbl_status.setStyleSheet(f"color: {color}; font-size: 11px;")
