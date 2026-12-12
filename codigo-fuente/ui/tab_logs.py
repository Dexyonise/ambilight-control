"""
ui/tab_logs.py
Pestaña de registro de eventos y errores del sistema.
Muestra todos los mensajes (DEBUG, INFO, WARNING, ERROR) en una sola ventana
con colores por nivel, sin filtros que descarten el historial.
"""

import logging
from datetime import datetime

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QTextEdit, QLabel
)
from PyQt6.QtCore import pyqtSlot, pyqtSignal, Qt, QObject
from PyQt6.QtGui import QTextCursor, QColor, QTextCharFormat, QFont


LEVEL_COLORS = {
    "DEBUG":    "#5A5D8A",
    "INFO":     "#C0C2D8",
    "WARNING":  "#D4A020",
    "ERROR":    "#E05555",
    "CRITICAL": "#FF3030",
    "SUCCESS":  "#2ECC71",
}

LEVEL_LABELS = {
    "DEBUG":    "DBG",
    "INFO":     "INF",
    "WARNING":  "WRN",
    "ERROR":    "ERR",
    "CRITICAL": "CRT",
    "SUCCESS":  "OK ",
}


class LogsTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._count = 0
        self._setup_ui()
        self._setup_logger()

    def _setup_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 6, 14, 14)

        panel = QWidget()
        panel.setObjectName("card")
        panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        outer.addWidget(panel)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(16, 12, 16, 14)
        lay.setSpacing(12)

        lbl = QLabel("Registro de eventos")
        lbl.setObjectName("lbl_card_title")
        lay.addWidget(lbl)

        # Leyenda de colores + botones
        ctrl = QHBoxLayout()
        ctrl.setSpacing(14)
        for level, color in [("DEBUG", "#5A5D8A"), ("INFO", "#C0C2D8"),
                              ("WARNING", "#D4A020"), ("ERROR", "#E05555")]:
            dot = QLabel(f"● {level}")
            dot.setStyleSheet(f"color: {color}; font-size: 13px; font-weight: 600;")
            ctrl.addWidget(dot)
        ctrl.addStretch()

        self.btn_copy = QPushButton("Copiar todo")
        self.btn_copy.clicked.connect(self._copy_all)
        ctrl.addWidget(self.btn_copy)
        self.btn_clear = QPushButton("Limpiar")
        self.btn_clear.clicked.connect(self._clear)
        ctrl.addWidget(self.btn_clear)
        for btn in (self.btn_copy, self.btn_clear):
            btn.setStyleSheet("font-size: 14px;")
        lay.addLayout(ctrl)

        # Área de texto — una sola, sin filtros. El tamaño se fija en la hoja
        # de estilos porque manda sobre setFont()
        self.text = QTextEdit()
        self.text.setReadOnly(True)
        # Las líneas largas saltan de renglón en vez de salirse del panel
        self.text.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.text.setStyleSheet(
            'font-family: "Consolas", "Courier New", monospace; font-size: 13px;')
        lay.addWidget(self.text, stretch=1)

        # Pie: contador
        self.lbl_stats = QLabel("0 mensajes")
        self.lbl_stats.setStyleSheet("color: #7B7E99; font-size: 13px;")
        lay.addWidget(self.lbl_stats)

    def _setup_logger(self):
        """Conecta el handler de logging al widget. Captura TODOS los niveles."""
        handler = _QtLogHandler(self)
        handler.setLevel(logging.DEBUG)
        formatter = logging.Formatter("%(levelname)s|%(message)s")
        handler.setFormatter(formatter)
        root_logger = logging.getLogger()
        # Evitar añadir el handler múltiples veces si se recrea la ventana
        for h in root_logger.handlers[:]:
            if isinstance(h, _QtLogHandler):
                root_logger.removeHandler(h)
        root_logger.addHandler(handler)
        root_logger.setLevel(logging.DEBUG)

    @pyqtSlot(str, str)
    def append_log(self, message: str, level: str = "INFO"):
        """
        Añade un mensaje al log. Se llama siempre desde el hilo UI
        gracias al signal bridge en _QtLogHandler.
        Todos los niveles se muestran — no hay filtro.
        """
        timestamp = datetime.now().strftime("%H:%M:%S")
        color = LEVEL_COLORS.get(level, "#C0C2D8")
        label = LEVEL_LABELS.get(level, level[:3])

        cursor = self.text.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)

        fmt = QTextCharFormat()

        # Timestamp — gris tenue
        fmt.setForeground(QColor("#4A4D6A"))
        fmt.setFontWeight(QFont.Weight.Normal)
        cursor.insertText(f"[{timestamp}] ", fmt)

        # Etiqueta de nivel — color por nivel, negrita si es warning/error
        fmt.setForeground(QColor(color))
        fmt.setFontWeight(
            QFont.Weight.Bold
            if level in ("WARNING", "ERROR", "CRITICAL")
            else QFont.Weight.Normal
        )
        cursor.insertText(f"{label}  ", fmt)

        # Mensaje
        fmt.setFontWeight(QFont.Weight.Normal)
        fmt.setForeground(QColor(color))
        cursor.insertText(message + "\n", fmt)

        self.text.setTextCursor(cursor)
        self.text.ensureCursorVisible()

        self._count += 1
        self.lbl_stats.setText(f"{self._count} mensajes")

    def _copy_all(self):
        from PyQt6.QtWidgets import QApplication
        QApplication.clipboard().setText(self.text.toPlainText())

    def _clear(self):
        self.text.clear()
        self._count = 0
        self.lbl_stats.setText("0 mensajes")


# ── Handler thread-safe ───────────────────────────────────────────────────────

class _LogSignalEmitter(QObject):
    """Puente de señal Qt para hacer thread-safe el handler de logging."""
    log_ready = pyqtSignal(str, str)  # (message, level)


class _QtLogHandler(logging.Handler):
    """
    Handler que redirige logging de Python al widget usando señales Qt.
    Puede ser llamado desde cualquier hilo — la señal se enruta al hilo UI.
    """

    def __init__(self, tab: LogsTab):
        super().__init__()
        self._emitter = _LogSignalEmitter()
        self._emitter.log_ready.connect(tab.append_log)

    def emit(self, record: logging.LogRecord):
        try:
            msg = self.format(record)
            # El formatter produce "LEVELNAME|mensaje" — separar por el primer |
            parts = msg.split("|", 1)
            clean_msg = parts[1] if len(parts) > 1 else msg
            level = record.levelname
            self._emitter.log_ready.emit(clean_msg, level)
        except Exception:
            pass
