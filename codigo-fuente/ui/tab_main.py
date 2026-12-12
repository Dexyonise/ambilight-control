"""
ui/tab_main.py
Pestaña Principal con todos los controles de Ambilight.
"""

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLabel, QComboBox, QSpinBox, QPushButton,
    QSlider, QCheckBox, QLineEdit, QColorDialog, QSizePolicy, QFrame, QScrollArea
)
from PyQt6.QtCore import Qt, pyqtSignal, pyqtSlot, QPoint, QPropertyAnimation, QEasingCurve, pyqtProperty, QEvent, QObject
from PyQt6.QtGui import QColor, QIcon, QPainter, QPainterPath, QBrush, QPen

from .preview_widget import LEDPreviewWidget


class _NoWheelFilter(QObject):
    """Ignora la rueda del ratón en sliders/combos/spins (evita cambios al hacer scroll)."""
    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Wheel:
            return True  # consumir: no cambiar valor
        return super().eventFilter(obj, event)


def _block_wheel(widget):
    if not hasattr(widget, "_no_wheel_filter"):
        filt = _NoWheelFilter(widget)
        widget._no_wheel_filter = filt
        widget.installEventFilter(filt)


class ToggleSwitch(QWidget):
    """Toggle switch morado neón (ON/OFF)."""
    toggled = pyqtSignal(bool)

    def __init__(self, checked: bool = False, parent=None):
        super().__init__(parent)
        self._checked = checked
        self._offset = 1.0 if checked else 0.0
        self.setFixedSize(42, 22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Activar / desactivar")

        self._anim = QPropertyAnimation(self, b"offset", self)
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, checked: bool):
        if self._checked == checked:
            return
        self._checked = checked
        self._anim.stop()
        self._anim.setStartValue(self._offset)
        self._anim.setEndValue(1.0 if checked else 0.0)
        self._anim.start()
        self.toggled.emit(checked)

    def get_offset(self) -> float:
        return self._offset

    def set_offset(self, value: float):
        self._offset = value
        self.update()

    offset = pyqtProperty(float, get_offset, set_offset)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.setChecked(not self._checked)
        super().mousePressEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        w, h = self.width(), self.height()
        track_h = 18
        track_y = (h - track_h) / 2
        radius = track_h / 2

        # Track
        track = QPainterPath()
        track.addRoundedRect(0, track_y, w, track_h, radius, radius)

        if self._checked or self._offset > 0.01:
            # Neon purple when on (blend by offset)
            r = int(28 + (123 - 28) * self._offset)
            g = int(31 + (63 - 31) * self._offset)
            b = int(53 + (242 - 53) * self._offset)
            p.fillPath(track, QColor(r, g, b))
            # Soft neon glow border
            glow = QColor(155, 95, 255, int(180 * self._offset))
            p.setPen(QPen(glow, 1.5))
            p.drawPath(track)
        else:
            p.fillPath(track, QColor(0x1C, 0x1F, 0x35))
            p.setPen(QPen(QColor(0x3A, 0x3D, 0x5A), 1))
            p.drawPath(track)

        # Knob
        knob_d = 14
        margin = 2
        travel = w - knob_d - margin * 2
        kx = margin + travel * self._offset
        ky = (h - knob_d) / 2

        # Knob shadow / glow
        if self._offset > 0.2:
            p.setBrush(QColor(180, 120, 255, int(90 * self._offset)))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(int(kx - 1), int(ky - 1), knob_d + 2, knob_d + 2)

        p.setBrush(QColor(0xE8, 0xE9, 0xF0) if self._offset < 0.5 else QColor(0xFF, 0xFF, 0xFF))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(int(kx), int(ky), knob_d, knob_d)

        p.end()


class SliderRow(QWidget):
    """Fila de slider con etiqueta y valor actual."""
    valueChanged = pyqtSignal(int)

    def __init__(self, label: str, min_val: int, max_val: int, default: int, unit: str = "",
                 parent=None, label_width: int = 180):
        super().__init__(parent)
        self.unit = unit
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        lbl = QLabel(label)
        # Ancho fijo de etiqueta (180 en general; más estrecho en grillas de 3)
        lbl.setMinimumWidth(label_width)
        lbl.setMaximumWidth(label_width)
        lbl.setWordWrap(False)
        layout.addWidget(lbl)

        # Slider + valor pegados (sin hueco grande)
        slide_wrap = QHBoxLayout()
        slide_wrap.setContentsMargins(0, 0, 0, 0)
        slide_wrap.setSpacing(4)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(min_val, max_val)
        self.slider.setValue(default)
        _block_wheel(self.slider)
        slide_wrap.addWidget(self.slider, stretch=1)

        self.lbl_val = QLabel("")
        self.lbl_val.setObjectName("lbl_slider_val")
        self.lbl_val.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        # Ancho fijo para el valor más largo ("10000K") → barras siempre alineadas
        self.lbl_val.setFixedWidth(72)
        self.lbl_val.setMinimumWidth(72)
        self.lbl_val.setMaximumWidth(72)
        slide_wrap.addWidget(self.lbl_val)
        layout.addLayout(slide_wrap, stretch=1)

        self.slider.valueChanged.connect(self._on_change)
        # Mismo formato al iniciar y al arrastrar (evita 14 vs 1.4)
        self.lbl_val.setText(self._format_value(default))

    def _format_value(self, val: int) -> str:
        """Formato único del valor mostrado junto al slider."""
        if self.unit == "x":
            return f"{val / 10.0:.1f}x"
        if self.unit == "K":
            return f"{val}K"
        if self.unit == "%":
            return f"{val}%"
        if self.unit == "fps":
            return f"{val}"
        if self.unit == "px":
            return f"{val}px"
        # Escala 0.1 para rangos tipo ganancia/gamma/brillo canal (máx <= 30)
        if self.unit == "" and self.slider.maximum() <= 30 and self.slider.minimum() >= 0:
            return f"{val / 10.0:.1f}"
        return f"{val}{self.unit}"

    def _on_change(self, val):
        self.lbl_val.setText(self._format_value(val))
        self.valueChanged.emit(val)

    def value(self) -> int:
        return self.slider.value()

    def setValue(self, val: int):
        self.slider.setValue(val)
        self.lbl_val.setText(self._format_value(val))

    def setEnabled(self, enabled: bool):
        super().setEnabled(enabled)
        self.slider.setEnabled(enabled)


class LEDSideControl(QWidget):
    """Columna de un lado: etiqueta, toggle, LEDs, hex, selector de color."""
    changed = pyqtSignal()
    CTRL_W = 80  # ancho uniforme de controles en la columna

    def __init__(self, label: str, default_count: int, default_color=(128, 0, 255), enabled=True, parent=None):
        super().__init__(parent)
        self._color = default_color
        w = self.CTRL_W

        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(w + 8)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(5)
        layout.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        self.lbl_side = QLabel(label)
        self.lbl_side.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_side.setStyleSheet(
            "font-family: 'Noto Sans'; font-size: 10px; font-weight: 700; "
            "letter-spacing: 0.4px; color: #9B9EC8;"
        )
        self.lbl_side.setFixedWidth(w)
        layout.addWidget(self.lbl_side, alignment=Qt.AlignmentFlag.AlignHCenter)

        self.chk = ToggleSwitch(checked=enabled)
        sw_wrap = QWidget()
        sw_wrap.setFixedWidth(w)
        sw_lay = QHBoxLayout(sw_wrap)
        sw_lay.setContentsMargins(0, 0, 0, 0)
        sw_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sw_lay.addWidget(self.chk)
        layout.addWidget(sw_wrap, alignment=Qt.AlignmentFlag.AlignHCenter)

        self.spin = QSpinBox()
        self.spin.setRange(0, 300)
        self.spin.setValue(default_count)
        self.spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.spin.setFixedWidth(w)
        _block_wheel(self.spin)
        layout.addWidget(self.spin, alignment=Qt.AlignmentFlag.AlignHCenter)

        self.hex_edit = QLineEdit(self._rgb_to_hex(default_color))
        self.hex_edit.setPlaceholderText("#ffffff")
        self.hex_edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hex_edit.setFixedWidth(w)
        layout.addWidget(self.hex_edit, alignment=Qt.AlignmentFlag.AlignHCenter)

        self.btn_color = QPushButton()
        self.btn_color.setObjectName("btn_color")
        self.btn_color.setToolTip("Seleccionar color")
        self.btn_color.setFixedSize(w, 28)
        self._update_btn_color()
        layout.addWidget(self.btn_color, alignment=Qt.AlignmentFlag.AlignHCenter)

        layout.addStretch()

        self.chk.toggled.connect(lambda _: self.changed.emit())
        self.spin.valueChanged.connect(self.changed)
        self.hex_edit.editingFinished.connect(self._on_hex_edit)
        self.btn_color.clicked.connect(self._open_color_dialog)

    def set_color_widgets_visible(self, visible: bool):
        """En Color Full: solo casilla de color (sin hex)."""
        self.hex_edit.setVisible(False)
        self.btn_color.setVisible(visible)
        if visible:
            self.btn_color.setFixedSize(36, 28)
            self._update_btn_color()

    def _rgb_to_hex(self, rgb) -> str:
        r, g, b = rgb
        return f"#{r:02X}{g:02X}{b:02X}"

    def _update_btn_color(self):
        r, g, b = self._color
        self.btn_color.setStyleSheet(
            f"background-color: rgb({r},{g},{b}); "
            f"border: 2px solid #3A3D5A; border-radius: 4px; "
            f"min-width: {self.CTRL_W}px; max-width: {self.CTRL_W}px; "
            f"min-height: 28px; max-height: 28px;"
        )

    def _on_hex_edit(self):
        text = self.hex_edit.text().strip()
        try:
            if text.startswith("#"):
                text = text[1:]
            if len(text) == 6:
                r = int(text[0:2], 16)
                g = int(text[2:4], 16)
                b = int(text[4:6], 16)
                self._color = (r, g, b)
                self._update_btn_color()
                self.changed.emit()
        except ValueError:
            pass

    def _open_color_dialog(self):
        r, g, b = self._color
        dlg = QColorDialog(QColor(r, g, b), self)
        if dlg.exec():
            c = dlg.selectedColor()
            self._color = (c.red(), c.green(), c.blue())
            self.hex_edit.setText(self._rgb_to_hex(self._color))
            self._update_btn_color()
            self.changed.emit()

    def is_enabled(self) -> bool:
        return self.chk.isChecked()

    def count(self) -> int:
        return self.spin.value()

    def color(self) -> tuple:
        return self._color

    def set_color(self, rgb: tuple):
        self._color = rgb
        self.hex_edit.setText(self._rgb_to_hex(rgb))
        self._update_btn_color()

    def set_count(self, n: int):
        self.spin.setValue(n)

    def set_enabled_state(self, v: bool):
        self.chk.setChecked(v)

    def set_color_controls_enabled(self, enabled: bool):
        """Activa/desactiva hex y selector de color (modo Color Full vs Ambilight)."""
        self.hex_edit.setEnabled(enabled)
        self.btn_color.setEnabled(enabled)
        if enabled:
            self.hex_edit.setStyleSheet("")
            self._update_btn_color()
        else:
            # Aspecto opaco / deshabilitado
            self.hex_edit.setStyleSheet(
                "QLineEdit { color: #4A4D65; background-color: #12141F; "
                "border: 1px solid #2A2D4A; }"
            )
            r, g, b = self._color
            # Oscurecer el color del botón ~40%
            dr, dg, db = max(0, r // 3), max(0, g // 3), max(0, b // 3)
            self.btn_color.setStyleSheet(
                f"background-color: rgb({dr},{dg},{db}); "
                f"border: 2px solid #2A2D4A; border-radius: 4px; "
                f"min-width: {self.CTRL_W}px; max-width: {self.CTRL_W}px; "
                f"min-height: 28px; max-height: 28px;"
            )


class InvertControl(QWidget):
    """Control de inversión: label + botón arriba, estado debajo."""
    toggled = pyqtSignal(bool)

    # Colores activos / opacos (deshabilitado)
    _CLR_LABEL_ON = "#C0C2D8"
    _CLR_LABEL_OFF = "#4A4D65"
    _CLR_NORMAL_ON = "#5A9060"
    _CLR_NORMAL_OFF = "#2E4830"
    _CLR_INV_ON = "#C070FF"
    _CLR_INV_OFF = "#5A3A80"

    def __init__(self, label: str, arrow_char: str, default_inverted: bool = False, parent=None):
        super().__init__(parent)
        self._inverted = False
        self._enabled = True
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

        main_lay = QVBoxLayout(self)
        main_lay.setContentsMargins(2, 1, 2, 1)
        main_lay.setSpacing(2)

        # Fila superior: nombre centrado en altura con la casilla + casilla
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(4)

        self.lbl = QLabel(label)
        self.lbl.setMinimumWidth(52)
        self.lbl.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.lbl)

        self.btn = QPushButton(arrow_char)
        self.btn.setObjectName("btn_inv")
        self.btn.setToolTip("Invertir dirección")
        self.btn.clicked.connect(self._toggle)
        top.addWidget(self.btn)
        top.addStretch(0)

        main_lay.addLayout(top)

        # Fila inferior: estado centrado debajo de la casilla
        bottom = QHBoxLayout()
        bottom.setContentsMargins(0, 0, 0, 0)
        bottom.setSpacing(4)

        # Espaciador del mismo ancho que la etiqueta para alinear el estado bajo el botón
        spacer = QLabel("")
        spacer.setMinimumWidth(52)
        bottom.addWidget(spacer)

        self.lbl_state = QLabel("Normal")
        self.lbl_state.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter)
        bottom.addWidget(self.lbl_state)
        bottom.addStretch(0)

        main_lay.addLayout(bottom)

        # Aplicar estado inicial sin emitir señal
        if default_inverted:
            self._inverted = True
            self.lbl_state.setText("Invertido")

        self._apply_colors()

    def _apply_colors(self):
        """Aplica colores activos u opacos según enabled + inverted."""
        if self._enabled:
            self.lbl.setStyleSheet(f"color: {self._CLR_LABEL_ON}; font-size: 12px;")
            if self._inverted:
                self.lbl_state.setStyleSheet(
                    f"color: {self._CLR_INV_ON}; font-size: 12px; font-weight: 600;"
                )
            else:
                self.lbl_state.setStyleSheet(
                    f"color: {self._CLR_NORMAL_ON}; font-size: 12px; font-weight: 600;"
                )
        else:
            self.lbl.setStyleSheet(f"color: {self._CLR_LABEL_OFF}; font-size: 12px;")
            if self._inverted:
                self.lbl_state.setStyleSheet(
                    f"color: {self._CLR_INV_OFF}; font-size: 12px; font-weight: 600;"
                )
            else:
                self.lbl_state.setStyleSheet(
                    f"color: {self._CLR_NORMAL_OFF}; font-size: 12px; font-weight: 600;"
                )

    def _toggle(self):
        if not self._enabled:
            return
        self._inverted = not self._inverted
        self.lbl_state.setText("Invertido" if self._inverted else "Normal")
        self._apply_colors()
        self.toggled.emit(self._inverted)

    def is_inverted(self) -> bool:
        return self._inverted

    def set_inverted(self, v: bool):
        if v != self._inverted:
            self._inverted = v
            self.lbl_state.setText("Invertido" if self._inverted else "Normal")
            self._apply_colors()

    def setEnabled(self, enabled: bool):
        self._enabled = enabled
        super().setEnabled(enabled)
        self.btn.setEnabled(enabled)
        self._apply_colors()


class MainTab(QWidget):
    """Pestaña Principal completa."""

    # Señales hacia la ventana principal
    start_requested = pyqtSignal()
    stop_requested = pyqtSignal()
    config_changed = pyqtSignal()
    select_zone_requested = pyqtSignal()
    adjust_zone_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._setup_ui()
        self._running = False
        self._equalized = False
        self._ui_mode = "ambilight"  # pestaña: "ambilight" | "colorfull"
        self._active_motor = None    # motor real: "ambilight" | "colorfull" | None
        self._connect_signals()
        self._on_mode_changed()
        # Modo por defecto: Ambilight → color fijo deshabilitado
        self.set_ambilight_mode()

    def showEvent(self, event):
        super().showEvent(event)


    def _setup_ui(self):
        self._ensure_led_controls()
        root = QHBoxLayout(self)
        root.setContentsMargins(14, 6, 14, 14)
        root.setSpacing(12)

        # Izquierda: escena con la pantalla, zona de captura y botón principal
        left = QVBoxLayout()
        left.setSpacing(10)
        left.addWidget(self._build_preview_panel(), stretch=1)
        left.addWidget(self._build_capture_panel())
        left.addWidget(self._build_start_btn())
        root.addLayout(left, stretch=62)

        # Derecha: ajustes con desplazamiento
        column = QWidget()
        column.setObjectName("panel_settings")
        column.setStyleSheet(
            "QWidget#panel_settings QLabel { font-size: 14px; } "
            "QWidget#panel_settings QComboBox { font-size: 14px; }")
        col = QVBoxLayout(column)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(10)
        col.addWidget(self._build_group_intensity())
        col.addWidget(self._build_group_color())
        col.addWidget(self._build_group_response())
        col.addWidget(self._build_group_blackbars())
        col.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(column)
        root.addWidget(scroll, stretch=38)
        self.chk_test_pattern = None   # patrón de prueba: solo por configuración

    # ── Paneles ──────────────────────────────────────────────────────────

    def _build_capture_panel(self) -> QWidget:
        def fix(widget):
            # La hoja de estilos manda sobre la altura: igual para todos
            # Con selector: sin él, la regla también encoge la lista desplegable
            widget.setStyleSheet(
                f"{type(widget).__name__} {{ min-height: 24px; max-height: 24px; "
                "padding: 5px 8px; }")
            widget.setFixedHeight(36)
            widget.setMinimumWidth(60)
            widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            return widget

        def muted(text):
            lbl = QLabel(text)
            lbl.setObjectName("lbl_muted")
            return lbl

        self.cmb_monitor = QComboBox()
        self.cmb_monitor.addItem("⬛ Detectando...")
        self.cmb_monitor.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        fix(self.cmb_monitor)
        _block_wheel(self.cmb_monitor)

        self.cmb_resolution = QComboBox()
        for r in ["Pantalla completa", "1920x1080", "1600x900", "1280x720", "Personalizada"]:
            self.cmb_resolution.addItem(r)
        self.cmb_resolution.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        fix(self.cmb_resolution)
        _block_wheel(self.cmb_resolution)

        # Método de captura: vive aquí (perfil/señales), pero se muestra en
        # la cabecera de MainWindow.
        self.cmb_capture_mode = QComboBox()
        for text, key in (("Captura: Automática", "auto"),
                          ("Captura: GDI", "gdi"), ("Captura: DXGI", "dxgi")):
            self.cmb_capture_mode.addItem(text, key)
        self.cmb_capture_mode.setToolTip(
            "Método de captura\n"
            "Automática: juego → GDI, escritorio → DXGI")
        _block_wheel(self.cmb_capture_mode)

        def reg_spin(min_v, max_v, val):
            sp = QSpinBox()
            sp.setRange(min_v, max_v)
            sp.setValue(val)
            sp.setAlignment(Qt.AlignmentFlag.AlignCenter)
            sp.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
            _block_wheel(sp)
            return fix(sp)

        self.spin_reg_x = reg_spin(-20000, 20000, 0)
        self.spin_reg_y = reg_spin(-20000, 20000, 0)
        self.spin_reg_w = reg_spin(1, 20000, 1920)
        self.spin_reg_h = reg_spin(1, 20000, 1080)

        self.btn_select_zone = fix(QPushButton("Seleccionar zona"))
        self.btn_select_zone.clicked.connect(self.select_zone_requested)
        self.btn_adjust_zone = fix(QPushButton("Ajustar zona"))
        self.btn_adjust_zone.clicked.connect(self.adjust_zone_requested)

        self.lbl_region = QLabel("Región: —")
        self.lbl_region.setObjectName("lbl_region")

        # Izquierda: monitor y resolución, con sus botones justo debajo
        picks = QGridLayout()
        picks.setContentsMargins(0, 0, 0, 0)
        picks.setHorizontalSpacing(8)
        picks.setVerticalSpacing(10)
        picks.addWidget(muted("Monitor"), 0, 0)
        picks.addWidget(self.cmb_monitor, 0, 1)
        picks.addWidget(muted("Resolución"), 0, 2)
        picks.addWidget(self.cmb_resolution, 0, 3)
        picks.addWidget(self.btn_select_zone, 1, 0, 1, 2)
        picks.addWidget(self.btn_adjust_zone, 1, 2, 1, 2)
        picks.setColumnStretch(1, 7)
        picks.setColumnStretch(3, 4)

        # Derecha: posición arriba, tamaño abajo
        self.widget_custom_region = QWidget()
        coords = QGridLayout(self.widget_custom_region)
        coords.setContentsMargins(0, 0, 0, 0)
        coords.setHorizontalSpacing(8)
        coords.setVerticalSpacing(10)
        for row, pair in enumerate(((("X", self.spin_reg_x), ("Y", self.spin_reg_y)),
                                    (("Ancho", self.spin_reg_w), ("Alto", self.spin_reg_h)))):
            for i, (name, spin) in enumerate(pair):
                coords.addWidget(muted(name), row, 2 * i)
                coords.addWidget(spin, row, 2 * i + 1)
        coords.setColumnStretch(1, 1)
        coords.setColumnStretch(3, 1)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(24)
        body.addLayout(picks, stretch=9)
        body.addWidget(self.widget_custom_region, stretch=4)

        self._panel_capture = self._card(body, title="Zona de captura",
                                         aside=self.lbl_region)
        return self._panel_capture

    def _build_preview_panel(self) -> QWidget:
        self.preview = LEDPreviewWidget()
        self.preview.set_side_panels({
            "top": self._side_panel("Arriba", self.ctrl_top, self.inv_top, False),
            "right": self._side_panel("Derecha", self.ctrl_right, self.inv_right, True),
            "bottom": self._side_panel("Abajo", self.ctrl_bottom, self.inv_bottom, False),
            "left": self._side_panel("Izquierda", self.ctrl_left, self.inv_left, True),
        })
        return self.preview

    def _side_panel(self, name, ctrl, inv, vertical) -> QWidget:
        """Controles de un lado, para colocarlos en ese borde de la pantalla."""
        panel = QWidget()
        lay = QVBoxLayout(panel) if vertical else QHBoxLayout(panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        center = Qt.AlignmentFlag.AlignCenter

        lbl = QLabel(name)
        lbl.setStyleSheet("font-size: 13px; font-weight: 700; color: #E8E9F0;")
        ctrl.spin.setFixedWidth(72)
        ctrl.spin.setStyleSheet("QSpinBox { font-size: 13px; }")
        inv.lbl_state.setAlignment(center)

        lay.addStretch()
        for widget in (lbl, ctrl.chk, ctrl.spin, inv.btn, inv.lbl_state, ctrl.btn_color):
            lay.addWidget(widget, alignment=center)
        lay.addStretch()
        # Inversión en Ambilight, color en Color Full (lo alterna el modo)
        ctrl.btn_color.setVisible(False)
        return panel

    def _ensure_led_controls(self):
        """Crea controles LED si aún no existen."""
        if hasattr(self, "ctrl_top"):
            return
        self.ctrl_left = LEDSideControl("Izquierda", 17, enabled=True)
        self.ctrl_right = LEDSideControl("Derecha", 17, enabled=True)
        self.ctrl_top = LEDSideControl("Arriba", 32, enabled=True)
        self.ctrl_bottom = LEDSideControl("Abajo", 0, enabled=False)
        self.inv_left = InvertControl("Izquierda", "→")
        self.inv_right = InvertControl("Derecha", "←", default_inverted=True)  # cable esquina inf-der
        self.inv_top = InvertControl("Arriba", "↓")
        self.inv_bottom = InvertControl("Abajo", "↑")

    def _card(self, *items, title=None, aside=None) -> QWidget:
        """Panel con título, mismo aspecto que los GroupBox."""
        box = QWidget()
        box.setObjectName("card")
        box.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        lay = QVBoxLayout(box)
        lay.setContentsMargins(16, 12, 16, 14)
        lay.setSpacing(12)
        if title:
            head = QHBoxLayout()
            lbl = QLabel(title)
            lbl.setObjectName("lbl_card_title")
            head.addWidget(lbl)
            head.addStretch()
            if aside is not None:
                head.addWidget(aside)
            lay.addLayout(head)
        for item in items:
            if isinstance(item, QWidget):
                lay.addWidget(item)
            else:
                lay.addLayout(item)
        return box

    def _slider(self, label, min_val, max_val, default, unit="") -> SliderRow:
        return SliderRow(label, min_val, max_val, default, unit, label_width=190)

    def _build_group_intensity(self) -> QWidget:
        self.slider_brightness = self._slider("Brillo", 0, 100, 50, "%")
        self.slider_brightness_gain = self._slider("Ganancia de brillo", 10, 30, 10, "x")
        self.slider_sat_gain = self._slider("Ganancia de saturación", 10, 30, 20, "x")
        self.slider_saturation = self.slider_sat_gain
        return self._card(self.slider_brightness, self.slider_brightness_gain,
                          self.slider_sat_gain, title="Intensidad")

    def _build_group_color(self) -> QWidget:
        self.slider_temp = self._slider("Temperatura (K)", 2000, 10000, 6500, "K")
        self.slider_gamma = self._slider("Gamma", 10, 30, 20)
        self.slider_red = self._slider("Brillo rojo", 0, 20, 10)
        self.slider_green = self._slider("Brillo verde", 0, 20, 10)
        self.slider_blue = self._slider("Brillo azul", 0, 20, 10)
        return self._card(self.slider_temp, self.slider_gamma, self.slider_red,
                          self.slider_green, self.slider_blue, title="Color")

    def _build_group_response(self) -> QWidget:
        self.slider_fps = self._slider("Velocidad (FPS)", 10, 60, 30, "fps")
        self.slider_smoothing = self._slider("Suavizado", 0, 100, 80, "%")
        self.slider_blur = self._slider("Desenfoque", 0, 100, 15, "%")
        return self._card(self.slider_fps, self.slider_smoothing, self.slider_blur,
                          title="Respuesta")

    def _build_group_blackbars(self) -> QWidget:
        self.sw_blackbars = ToggleSwitch(False)
        self.sw_blackbars.toggled.connect(self._on_blackbars_toggled)

        self.widget_bb = QWidget()
        bb = QVBoxLayout(self.widget_bb)
        bb.setContentsMargins(0, 0, 0, 0)
        bb.setSpacing(6)
        self.cmb_bb_mode = QComboBox()
        self.cmb_bb_mode.addItems(["Predeterminado", "Clásico", "OSD", "Letterbox"])
        _block_wheel(self.cmb_bb_mode)
        mode_row = QHBoxLayout()
        mode_row.setSpacing(6)
        mode_lbl = QLabel("Modo de detección")
        mode_lbl.setFixedWidth(190)
        mode_row.addWidget(mode_lbl)
        mode_row.addWidget(self.cmb_bb_mode, stretch=1)
        bb.addLayout(mode_row)
        self.slider_bb_threshold = self._slider("Umbral", 0, 100, 5, "%")
        self.slider_bb_stable = self._slider("Fotogramas estables", 0, 100, 50)
        self.slider_bb_unknown = self._slider("Fotogramas desconocidos", 0, 2000, 600)
        self.slider_bb_inconsist = self._slider("Máx. inconsistentes", 0, 50, 10)
        self.slider_bb_border = self._slider("Borde seguridad desenfoque", 0, 10, 1, "px")
        for w in (self.slider_bb_threshold, self.slider_bb_stable,
                  self.slider_bb_unknown, self.slider_bb_inconsist, self.slider_bb_border):
            bb.addWidget(w)
        self.widget_bb.setVisible(False)

        head = QHBoxLayout()
        title = QLabel("Recortar barras negras")
        title.setObjectName("lbl_card_title")
        head.addWidget(title)
        head.addStretch()
        head.addWidget(self.sw_blackbars)
        self._panel_blackbars = self._card(head, self.widget_bb)
        return self._panel_blackbars

    def _on_blackbars_toggled(self, on: bool):
        self.widget_bb.setVisible(on)
        self.config_changed.emit()

    def _build_start_btn(self) -> QPushButton:
        self.btn_start_stop = QPushButton("▶  Iniciar Ambilight")
        self.btn_start_stop.setObjectName("btn_start_stop")
        self.btn_start_stop.setFixedHeight(56)
        self.btn_start_stop.setStyleSheet(
            'font-family: "Noto Sans"; font-size: 18px; font-weight: 700; letter-spacing: 0.6px;'
        )
        self.btn_start_stop.clicked.connect(self._on_start_stop)
        return self.btn_start_stop

    # ── Señales internas ─────────────────────────────────────────────────

    def _connect_signals(self):
        for ctrl in [self.ctrl_left, self.ctrl_right, self.ctrl_top, self.ctrl_bottom]:
            ctrl.changed.connect(self._on_led_config_changed)
        # Inversión: solo propaga config al motor; NO debe alterar la vista previa
        for inv in [self.inv_left, self.inv_right, self.inv_top, self.inv_bottom]:
            inv.toggled.connect(lambda _: self.config_changed.emit())
        self.cmb_resolution.currentIndexChanged.connect(self._on_resolution_changed)
        self.cmb_monitor.currentIndexChanged.connect(self._on_monitor_changed)

        # Sliders — emiten config_changed en tiempo real mientras el usuario arrastra
        for name in (
            "slider_fps", "slider_brightness", "slider_brightness_gain",
            "slider_sat_gain", "slider_smoothing", "slider_gamma", "slider_temp",
            "slider_red", "slider_green", "slider_blue", "slider_blur",
            "slider_bb_threshold", "slider_bb_stable", "slider_bb_unknown",
            "slider_bb_inconsist", "slider_bb_border",
        ):
            w = getattr(self, name, None)
            if w is not None:
                w.valueChanged.connect(lambda _: self.config_changed.emit())
        if hasattr(self, "cmb_bb_mode"):
            self.cmb_bb_mode.currentIndexChanged.connect(lambda _: self.config_changed.emit())
        self.cmb_capture_mode.currentIndexChanged.connect(lambda _: self.config_changed.emit())

        # Coordenadas manuales de zona → actualizar motor al instante
        for sp in (self.spin_reg_x, self.spin_reg_y, self.spin_reg_w, self.spin_reg_h):
            sp.valueChanged.connect(self._on_region_spin_changed)

    def _on_start_stop(self):
        if self._running:
            self.stop_requested.emit()
        else:
            self.start_requested.emit()

    def set_running(self, running: bool, active_motor: str = None):
        """
        Actualiza el estado del botón Iniciar/Detener.
        active_motor: motor realmente en ejecución ("ambilight" | "colorfull" | None).
        El texto del botón se basa en el motor activo si está en marcha;
        si no, en la pestaña actual (_ui_mode).
        """
        self._running = bool(running)
        if active_motor in ("ambilight", "colorfull"):
            self._active_motor = active_motor
        elif not running:
            self._active_motor = None
        self._refresh_start_stop_label()

    def _refresh_start_stop_label(self):
        """Texto del botón: Detener <motor activo> o Iniciar <pestaña actual>."""
        if getattr(self, "_running", False) and getattr(self, "_active_motor", None) in ("ambilight", "colorfull"):
            label = "Ambilight" if self._active_motor == "ambilight" else "Color Full"
            self.btn_start_stop.setText(f"⏹  Detener {label}")
            self.btn_start_stop.setProperty("running", "true")
        else:
            label = "Ambilight" if getattr(self, "_ui_mode", "ambilight") == "ambilight" else "Color Full"
            self.btn_start_stop.setText(f"▶  Iniciar {label}")
            self.btn_start_stop.setProperty("running", "false")
        self.btn_start_stop.style().unpolish(self.btn_start_stop)
        self.btn_start_stop.style().polish(self.btn_start_stop)

    def _on_mode_changed(self):
        """Llamado cuando cambia el modo de operación desde la cabecera."""
        pass  # Lógica en MainWindow

    def _on_led_config_changed(self):
        self._update_total_leds()
        # Preview sigue al motor activo, no a la pestaña.
        active = getattr(self, "_active_motor", None)
        if active == "colorfull":
            self._update_preview_colorfull()
        elif active == "ambilight":
            # Motor ambilight: la preview la alimenta el core; solo layout
            self.preview.update()
        elif self._ui_mode == "colorfull":
            self._update_preview_colorfull()
        else:
            self.preview.update()
        self.config_changed.emit()

    def _update_total_leds(self):
        self.preview.set_led_counts(
            self.ctrl_top.count() if self.ctrl_top.is_enabled() else 0,
            self.ctrl_right.count() if self.ctrl_right.is_enabled() else 0,
            self.ctrl_bottom.count() if self.ctrl_bottom.is_enabled() else 0,
            self.ctrl_left.count() if self.ctrl_left.is_enabled() else 0,
        )

    def _update_preview_colorfull(self):
        self.preview.set_colorfull_colors(
            self.ctrl_top.color(),
            self.ctrl_right.color(),
            self.ctrl_bottom.color(),
            self.ctrl_left.color(),
        )

    def _on_region_spin_changed(self, _val=None):
        """Usuario editó X/Y/W/H a mano → modo Personalizada + motor."""
        if self.cmb_resolution.currentText() != "Personalizada":
            self.cmb_resolution.blockSignals(True)
            idx = self.cmb_resolution.findText("Personalizada")
            if idx >= 0:
                self.cmb_resolution.setCurrentIndex(idx)
            self.cmb_resolution.blockSignals(False)
        region = {
            "left": self.spin_reg_x.value(),
            "top": self.spin_reg_y.value(),
            "width": self.spin_reg_w.value(),
            "height": self.spin_reg_h.value(),
        }
        self.update_region_label(region)
        self.config_changed.emit()

    def _on_monitor_changed(self, _idx=None):
        """Al cambiar de monitor, reubicar la zona de captura en la pantalla nueva.

        - Preset de lista / Pantalla completa → se recalcula centrado en el nuevo monitor.
        - Personalizada → se intenta mapear la zona relativa (misma posición
          proporcional) al nuevo monitor; si no cabe, pantalla completa del nuevo.
        """
        text = self.cmb_resolution.currentText()
        mon = self.cmb_monitor.currentData()
        if mon is None:
            self.config_changed.emit()
            return

        if text == "Personalizada":
            # Mapear zona actual (relativa al monitor anterior no disponible aquí)
            # → misma fracción del nuevo monitor, o pantalla completa si era casi full.
            old = {
                "left": self.spin_reg_x.value(),
                "top": self.spin_reg_y.value(),
                "width": self.spin_reg_w.value(),
                "height": self.spin_reg_h.value(),
            }
            mw = max(1, int(mon.get("width", 1920)))
            mh = max(1, int(mon.get("height", 1080)))
            ml = int(mon.get("left", 0))
            mt = int(mon.get("top", 0))
            # Si la zona era casi del tamaño del monitor anterior, usar full del nuevo
            # (no conocemos el monitor anterior; usamos tamaño de zona vs nuevo)
            if old["width"] >= mw * 0.9 and old["height"] >= mh * 0.9:
                new_region = {"left": ml, "top": mt, "width": mw, "height": mh}
            else:
                w = min(max(1, int(old["width"])), mw)
                h = min(max(1, int(old["height"])), mh)
                # Centrar la misma caja en el monitor nuevo
                left = ml + max(0, (mw - w) // 2)
                top = mt + max(0, (mh - h) // 2)
                new_region = {"left": left, "top": top, "width": w, "height": h}
            self.spin_reg_x.blockSignals(True)
            self.spin_reg_y.blockSignals(True)
            self.spin_reg_w.blockSignals(True)
            self.spin_reg_h.blockSignals(True)
            self.spin_reg_x.setValue(new_region["left"])
            self.spin_reg_y.setValue(new_region["top"])
            self.spin_reg_w.setValue(new_region["width"])
            self.spin_reg_h.setValue(new_region["height"])
            self.spin_reg_x.blockSignals(False)
            self.spin_reg_y.blockSignals(False)
            self.spin_reg_w.blockSignals(False)
            self.spin_reg_h.blockSignals(False)
            self.widget_custom_region.setVisible(True)
            self.update_region_label(new_region)
        else:
            # Lista de resoluciones / pantalla completa → sobre el monitor elegido
            self._apply_region_for_current_settings(force_monitor_geometry=True)

        self.config_changed.emit()

    def _on_resolution_changed(self, idx):
        text = self.cmb_resolution.currentText()
        self.widget_custom_region.setVisible(True)
        self._apply_region_for_current_settings()
        self.config_changed.emit()

    def _monitor_full_region(self) -> dict | None:
        mon = self.cmb_monitor.currentData()
        if not mon:
            return None
        return {
            "left": int(mon.get("left", 0)),
            "top": int(mon.get("top", 0)),
            "width": int(mon.get("width", 1920)),
            "height": int(mon.get("height", 1080)),
        }

    def _apply_region_for_current_settings(self, force_monitor_geometry: bool = False):
        """Actualiza spins y etiqueta de región según monitor + resolución actuales."""
        text = self.cmb_resolution.currentText()
        region = self._region_for_resolution(text)
        if region is not None:
            self.spin_reg_x.blockSignals(True)
            self.spin_reg_y.blockSignals(True)
            self.spin_reg_w.blockSignals(True)
            self.spin_reg_h.blockSignals(True)
            self.spin_reg_x.setValue(region["left"])
            self.spin_reg_y.setValue(region["top"])
            self.spin_reg_w.setValue(region["width"])
            self.spin_reg_h.setValue(region["height"])
            self.spin_reg_x.blockSignals(False)
            self.spin_reg_y.blockSignals(False)
            self.spin_reg_w.blockSignals(False)
            self.spin_reg_h.blockSignals(False)
            self.update_region_label(region)
        elif text == "Pantalla completa" or force_monitor_geometry:
            full = self._monitor_full_region()
            if full:
                self.spin_reg_x.blockSignals(True)
                self.spin_reg_y.blockSignals(True)
                self.spin_reg_w.blockSignals(True)
                self.spin_reg_h.blockSignals(True)
                self.spin_reg_x.setValue(full["left"])
                self.spin_reg_y.setValue(full["top"])
                self.spin_reg_w.setValue(full["width"])
                self.spin_reg_h.setValue(full["height"])
                self.spin_reg_x.blockSignals(False)
                self.spin_reg_y.blockSignals(False)
                self.spin_reg_w.blockSignals(False)
                self.spin_reg_h.blockSignals(False)
                self.update_region_label(full)
            else:
                self.lbl_region.setText("Región: —")
        elif text == "Personalizada":
            # Mantener coords actuales; solo refrescar etiqueta
            region = {
                "left": self.spin_reg_x.value(),
                "top": self.spin_reg_y.value(),
                "width": self.spin_reg_w.value(),
                "height": self.spin_reg_h.value(),
            }
            self.update_region_label(region)

    def _region_for_resolution(self, text: str) -> dict | None:
        """Zona centrada en el monitor para un preset WxH. None si no aplica."""
        presets = {
            "1920x1080": (1920, 1080),
            "1600x900": (1600, 900),
            "1280x720": (1280, 720),
        }
        if text not in presets:
            return None
        rw, rh = presets[text]
        mon = self.cmb_monitor.currentData()
        if mon:
            mw = mon.get("width", rw)
            mh = mon.get("height", rh)
            ml = mon.get("left", 0)
            mt = mon.get("top", 0)
        else:
            mw, mh, ml, mt = max(rw, 1920), max(rh, 1080), 0, 0
        # Centrar; si el preset es mayor que el monitor, limitar al tamaño del monitor
        w = min(rw, mw)
        h = min(rh, mh)
        left = ml + max(0, (mw - w) // 2)
        top = mt + max(0, (mh - h) // 2)
        return {"left": left, "top": top, "width": w, "height": h}

    # ── Habilitación por modo ────────────────────────────────────────────

    def set_ambilight_mode(self):
        """UI modo Ambilight: captura e inversión activos; sin casillas de color."""
        self._ui_mode = "ambilight"

        # FPS activo
        self.slider_fps.setEnabled(True)
        self.slider_fps.setGraphicsEffect(None)

        # Zona de captura: habilitada y opacidad normal
        if hasattr(self, "_panel_capture"):
            self._panel_capture.setEnabled(True)
            self._panel_capture.setGraphicsEffect(None)
            self._panel_capture.setVisible(True)
        for w in (self.btn_select_zone, self.btn_adjust_zone, self.cmb_monitor,
                  self.cmb_resolution, self.spin_reg_x, self.spin_reg_y,
                  self.spin_reg_w, self.spin_reg_h):
            w.setEnabled(True)

        # Recorte barras negras visible
        if hasattr(self, "_panel_blackbars"):
            self._panel_blackbars.setVisible(True)

        # LED: inversión visible, color oculto (misma altura de fila)
        for inv in (self.inv_left, self.inv_right, self.inv_top, self.inv_bottom):
            inv.btn.setVisible(True)
            inv.lbl_state.setVisible(True)
            inv.setEnabled(True)
        for ctrl in (self.ctrl_left, self.ctrl_right, self.ctrl_top, self.ctrl_bottom):
            ctrl.btn_color.setVisible(False)
            ctrl.hex_edit.setVisible(False)
            if hasattr(ctrl, "set_color_controls_enabled"):
                ctrl.set_color_controls_enabled(False)

        self._update_total_leds()
        # Preview solo cambia por pestaña si NO hay motor activo
        active = getattr(self, "_active_motor", None)
        if active is None and hasattr(self.preview, "set_ambilight_mode"):
            self.preview.set_ambilight_mode()
        self._refresh_start_stop_label()

    def set_colorfull_mode(self):
        """UI modo Color Full: FPS/captura opacos; color por zona; sin inversión ni blackbars."""
        self._ui_mode = "colorfull"

        # FPS deshabilitado (opaco)
        self.slider_fps.setEnabled(False)
        self._set_dim_effect(self.slider_fps, True)

        # Zona de captura: visible pero deshabilitada/opaca
        if hasattr(self, "_panel_capture"):
            self._panel_capture.setVisible(True)
            self._panel_capture.setEnabled(False)
            self._set_dim_effect(self._panel_capture, True)

        # Recorte de barras negras: oculto por completo
        if hasattr(self, "_panel_blackbars"):
            self._panel_blackbars.setVisible(False)

        # LED: ocultar inversión/estado; mostrar casilla de color (misma altura de fila)
        for inv in (self.inv_left, self.inv_right, self.inv_top, self.inv_bottom):
            inv.btn.setVisible(False)
            inv.lbl_state.setVisible(False)
        for ctrl in (self.ctrl_left, self.ctrl_right, self.ctrl_top, self.ctrl_bottom):
            ctrl.hex_edit.setVisible(False)
            ctrl.btn_color.setVisible(True)
            ctrl.btn_color.setFixedSize(36, 28)
            ctrl.btn_color.setEnabled(True)
            if hasattr(ctrl, "set_color_controls_enabled"):
                ctrl.set_color_controls_enabled(True)
            if hasattr(ctrl, "_update_btn_color"):
                ctrl._update_btn_color()

        self._update_total_leds()
        # Preview solo cambia por pestaña si NO hay motor activo
        active = getattr(self, "_active_motor", None)
        if active is None and hasattr(self, "_update_preview_colorfull"):
            self._update_preview_colorfull()
        self._refresh_start_stop_label()

    def reset_to_defaults(self):
        """Restaura todos los parámetros configurables a los valores predeterminados."""
        defaults = {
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
            "resolution": "Pantalla completa",
            "region": None,
            "test_pattern": False,
        }
        self.apply_config(defaults)
        if hasattr(self, "sw_blackbars"):
            self.sw_blackbars.setChecked(False)
        if hasattr(self, "cmb_bb_mode"):
            idx = self.cmb_bb_mode.findText("Predeterminado")
            if idx >= 0:
                self.cmb_bb_mode.setCurrentIndex(idx)
        if hasattr(self, "slider_bb_threshold"):
            self.slider_bb_threshold.setValue(5)
        if hasattr(self, "slider_bb_stable"):
            self.slider_bb_stable.setValue(50)
        if hasattr(self, "slider_bb_unknown"):
            self.slider_bb_unknown.setValue(600)
        if hasattr(self, "slider_bb_inconsist"):
            self.slider_bb_inconsist.setValue(10)
        if hasattr(self, "slider_bb_border"):
            self.slider_bb_border.setValue(1)
        self.config_changed.emit()

    def _set_dim_effect(self, widget, dim: bool):
        """Aplica opacidad reducida (apagado) sin cambiar la paleta base."""
        from PyQt6.QtWidgets import QGraphicsOpacityEffect
        if not dim:
            widget.setGraphicsEffect(None)
            return
        eff = QGraphicsOpacityEffect(widget)
        eff.setOpacity(0.45)
        widget.setGraphicsEffect(eff)

    # ── Accesores ────────────────────────────────────────────────────────

    def update_monitors(self, monitors: list):
        # Evitar que currentIndexChanged dispare recálculos intermedios al limpiar
        self.cmb_monitor.blockSignals(True)
        prev_idx = self.cmb_monitor.currentIndex()
        self.cmb_monitor.clear()
        for m in monitors:
            self.cmb_monitor.addItem(f"⬛ {m['name']}", userData=m)
        if not monitors:
            self.cmb_monitor.addItem("Sin monitor detectado")
        elif 0 <= prev_idx < self.cmb_monitor.count():
            self.cmb_monitor.setCurrentIndex(prev_idx)
        self.cmb_monitor.blockSignals(False)
        # Aplicar región del monitor (ahora) seleccionado
        self._apply_region_for_current_settings()
        self.config_changed.emit()

    def update_region_label(self, region: dict):
        self.lbl_region.setText(
            f"Región: {region['width']}x{region['height']} @ ({region['left']},{region['top']})"
        )

    def get_config(self) -> dict:
        """Devuelve la configuración completa actual (todo lo configurable por el usuario)."""
        res_text = self.cmb_resolution.currentText()
        mon_data = self.cmb_monitor.currentData()
        # Zona real = valores X/Y/W/H visibles (actualizados por monitor/resolución/selección)
        region = {
            "left": self.spin_reg_x.value(),
            "top": self.spin_reg_y.value(),
            "width": max(1, self.spin_reg_w.value()),
            "height": max(1, self.spin_reg_h.value()),
        }
        return {
            "monitor_index": mon_data["index"] if mon_data else 1,
            "resolution": res_text,
            "region": region,
            "fps_target": self.slider_fps.value(),
            "capture_mode": self.cmb_capture_mode.currentData() or "auto",
            "brightness": self.slider_brightness.value() / 100.0,
            "brightness_gain": self.slider_brightness_gain.value() / 10.0,
            "saturation": self.slider_sat_gain.value() / 10.0,
            "saturation_gain": self.slider_sat_gain.value() / 10.0,
            "smoothing": self.slider_smoothing.value() / 100.0,
            "gamma": self.slider_gamma.value() / 10.0,
            "color_temp": self.slider_temp.value(),
            "red_gain": self.slider_red.value() / 10.0,
            "green_gain": self.slider_green.value() / 10.0,
            "blue_gain": self.slider_blue.value() / 10.0,
            "blur": self.slider_blur.value() / 100.0,
            "blackbars_enabled": bool(getattr(self, "sw_blackbars", None) and self.sw_blackbars.isChecked()),
            "blackbars_mode": self.cmb_bb_mode.currentText() if hasattr(self, "cmb_bb_mode") else "Predeterminado",
            "blackbars_threshold": self.slider_bb_threshold.value() / 100.0 if hasattr(self, "slider_bb_threshold") else 0.12,
            "blackbars_stable": self.slider_bb_stable.value() if hasattr(self, "slider_bb_stable") else 10,
            "blackbars_unknown": self.slider_bb_unknown.value() if hasattr(self, "slider_bb_unknown") else 200,
            "blackbars_inconsist": self.slider_bb_inconsist.value() if hasattr(self, "slider_bb_inconsist") else 5,
            "blackbars_border": self.slider_bb_border.value() if hasattr(self, "slider_bb_border") else 2,
            "top_leds": self.ctrl_top.count(),
            "right_leds": self.ctrl_right.count(),
            "bottom_leds": self.ctrl_bottom.count(),
            "left_leds": self.ctrl_left.count(),
            "top_enabled": self.ctrl_top.is_enabled(),
            "right_enabled": self.ctrl_right.is_enabled(),
            "bottom_enabled": self.ctrl_bottom.is_enabled(),
            "left_enabled": self.ctrl_left.is_enabled(),
            "top_inv": self.inv_top.is_inverted(),
            "right_inv": self.inv_right.is_inverted(),
            "bottom_inv": self.inv_bottom.is_inverted(),
            "left_inv": self.inv_left.is_inverted(),
            "test_pattern": bool(getattr(self, "chk_test_pattern", None) is not None and self.chk_test_pattern.isChecked()),
            "top_color": list(self.ctrl_top.color()),
            "right_color": list(self.ctrl_right.color()),
            "bottom_color": list(self.ctrl_bottom.color()),
            "left_color": list(self.ctrl_left.color()),
        }

    def apply_config(self, cfg: dict):
        """Aplica una configuración guardada a los controles."""
        self.ctrl_top.set_count(cfg.get("top_leds", 32))
        self.ctrl_right.set_count(cfg.get("right_leds", 17))
        self.ctrl_bottom.set_count(cfg.get("bottom_leds", 0))
        self.ctrl_left.set_count(cfg.get("left_leds", 17))

        self.ctrl_top.set_enabled_state(cfg.get("top_enabled", True))
        self.ctrl_right.set_enabled_state(cfg.get("right_enabled", True))
        self.ctrl_bottom.set_enabled_state(cfg.get("bottom_enabled", False))
        self.ctrl_left.set_enabled_state(cfg.get("left_enabled", True))

        if "top_color" in cfg:
            self.ctrl_top.set_color(tuple(cfg["top_color"]))
        if "right_color" in cfg:
            self.ctrl_right.set_color(tuple(cfg["right_color"]))
        if "bottom_color" in cfg:
            self.ctrl_bottom.set_color(tuple(cfg["bottom_color"]))
        if "left_color" in cfg:
            self.ctrl_left.set_color(tuple(cfg["left_color"]))

        self.inv_top.set_inverted(cfg.get("top_inv", False))
        self.inv_right.set_inverted(cfg.get("right_inv", False))
        self.inv_bottom.set_inverted(cfg.get("bottom_inv", False))
        self.inv_left.set_inverted(cfg.get("left_inv", False))

        self.slider_fps.setValue(int(cfg.get("fps_target", 30)))
        self.slider_brightness.setValue(int(float(cfg.get("brightness", 0.50)) * 100))
        if hasattr(self, "slider_brightness_gain"):
            self.slider_brightness_gain.setValue(int(float(cfg.get("brightness_gain", 1.0)) * 10))
        if hasattr(self, "slider_sat_gain"):
            self.slider_sat_gain.setValue(int(float(cfg.get("saturation_gain", 2.0)) * 10))
        if hasattr(self, "slider_smoothing"):
            self.slider_smoothing.setValue(int(float(cfg.get("smoothing", 0.80)) * 100))
        if hasattr(self, "slider_gamma"):
            self.slider_gamma.setValue(int(float(cfg.get("gamma", 2.0)) * 10))
        if hasattr(self, "slider_temp"):
            self.slider_temp.setValue(int(cfg.get("color_temp", 6500)))
        if hasattr(self, "slider_red"):
            self.slider_red.setValue(int(float(cfg.get("red_gain", 1.0)) * 10))
            self.slider_green.setValue(int(float(cfg.get("green_gain", 1.0)) * 10))
            self.slider_blue.setValue(int(float(cfg.get("blue_gain", 1.0)) * 10))
        if hasattr(self, "slider_blur"):
            self.slider_blur.setValue(int(float(cfg.get("blur", 0.15)) * 100))

        if "capture_mode" in cfg:
            idx = self.cmb_capture_mode.findData(str(cfg["capture_mode"]).lower())
            self.cmb_capture_mode.setCurrentIndex(idx if idx >= 0 else 0)

        # Blackbars / recorte
        if hasattr(self, "sw_blackbars") and "blackbars_enabled" in cfg:
            self.sw_blackbars.setChecked(bool(cfg["blackbars_enabled"]))
        if hasattr(self, "cmb_bb_mode") and "blackbars_mode" in cfg:
            idx = self.cmb_bb_mode.findText(str(cfg["blackbars_mode"]))
            if idx >= 0:
                self.cmb_bb_mode.setCurrentIndex(idx)
        if hasattr(self, "slider_bb_threshold") and "blackbars_threshold" in cfg:
            self.slider_bb_threshold.setValue(int(float(cfg["blackbars_threshold"]) * 100))
        if hasattr(self, "slider_bb_stable") and "blackbars_stable" in cfg:
            self.slider_bb_stable.setValue(int(cfg["blackbars_stable"]))
        if hasattr(self, "slider_bb_unknown") and "blackbars_unknown" in cfg:
            self.slider_bb_unknown.setValue(int(cfg["blackbars_unknown"]))
        if hasattr(self, "slider_bb_inconsist") and "blackbars_inconsist" in cfg:
            self.slider_bb_inconsist.setValue(int(cfg["blackbars_inconsist"]))
        if hasattr(self, "slider_bb_border") and "blackbars_border" in cfg:
            self.slider_bb_border.setValue(int(cfg["blackbars_border"]))

        # ── Monitor + zona de captura (crítico en multi-monitor) ──────────
        mon_idx = int(cfg.get("monitor_index", 1) or 1)
        self.cmb_monitor.blockSignals(True)
        matched = False
        for i in range(self.cmb_monitor.count()):
            data = self.cmb_monitor.itemData(i)
            if data and int(data.get("index", -1)) == mon_idx:
                self.cmb_monitor.setCurrentIndex(i)
                matched = True
                break
        self.cmb_monitor.blockSignals(False)

        resolution = str(cfg.get("resolution") or "").strip()
        region = cfg.get("region")
        has_region = (
            isinstance(region, dict)
            and all(k in region for k in ("left", "top", "width", "height"))
        )

        self.cmb_resolution.blockSignals(True)
        if resolution:
            idx = self.cmb_resolution.findText(resolution)
            if idx >= 0:
                self.cmb_resolution.setCurrentIndex(idx)
            elif has_region:
                idx = self.cmb_resolution.findText("Personalizada")
                if idx >= 0:
                    self.cmb_resolution.setCurrentIndex(idx)
            else:
                idx = self.cmb_resolution.findText("Pantalla completa")
                if idx >= 0:
                    self.cmb_resolution.setCurrentIndex(idx)
        elif has_region:
            idx = self.cmb_resolution.findText("Personalizada")
            if idx >= 0:
                self.cmb_resolution.setCurrentIndex(idx)
        else:
            idx = self.cmb_resolution.findText("Pantalla completa")
            if idx >= 0:
                self.cmb_resolution.setCurrentIndex(idx)
        self.cmb_resolution.blockSignals(False)

        res_text = self.cmb_resolution.currentText()
        self.widget_custom_region.setVisible(True)

        if res_text == "Personalizada" and has_region:
            self.spin_reg_x.setValue(int(region["left"]))
            self.spin_reg_y.setValue(int(region["top"]))
            self.spin_reg_w.setValue(int(region["width"]))
            self.spin_reg_h.setValue(int(region["height"]))
            self.update_region_label({
                "left": int(region["left"]),
                "top": int(region["top"]),
                "width": int(region["width"]),
                "height": int(region["height"]),
            })
        else:
            # Pantalla completa / preset: recalcular sobre el monitor seleccionado
            self._apply_region_for_current_settings(force_monitor_geometry=(res_text == "Pantalla completa"))

        self._update_total_leds()
