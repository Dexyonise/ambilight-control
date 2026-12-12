"""
ui/dialogs.py
Ventanas emergentes con el estilo de la app (sin marco de Windows).
"""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
)

_ICON_CLOSE = "\ue8bb"


class AppDialog(QDialog):
    """Diálogo base: título, mensaje, campo opcional y botones."""

    def __init__(self, parent, title: str, message: str, *, ok="Aceptar",
                 cancel="Cancelar", text=None, danger=False):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._drag = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = QWidget()
        card.setObjectName("dialog_card")
        card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        card.setMinimumWidth(360)
        outer.addWidget(card)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(1, 1, 1, 16)
        lay.setSpacing(0)

        head = QHBoxLayout()
        head.setContentsMargins(17, 0, 0, 0)
        lbl_title = QLabel(title)
        lbl_title.setObjectName("lbl_card_title")
        head.addWidget(lbl_title)
        head.addStretch()
        self.btn_close = QPushButton(_ICON_CLOSE)
        self.btn_close.setObjectName("btn_win_close")
        self.btn_close.setFixedSize(46, 32)
        self.btn_close.setAutoDefault(False)
        self.btn_close.clicked.connect(self.reject)
        head.addWidget(self.btn_close)
        lay.addLayout(head)

        body = QVBoxLayout()
        body.setContentsMargins(17, 10, 17, 0)
        body.setSpacing(12)
        lay.addLayout(body)
        lbl = QLabel(message)
        lbl.setObjectName("lbl_dialog_text")
        lbl.setWordWrap(True)
        body.addWidget(lbl)

        self.edit = None
        if text is not None:
            self.edit = QLineEdit(text)
            self.edit.selectAll()
            body.addWidget(self.edit)

        row = QHBoxLayout()
        row.setContentsMargins(0, 6, 0, 0)
        row.setSpacing(8)
        row.addStretch()
        self.btn_ok = QPushButton(ok)
        self.btn_ok.setObjectName("btn_dialog_danger" if danger else "btn_dialog_primary")
        self.btn_ok.clicked.connect(self.accept)
        row.addWidget(self.btn_ok)
        self.btn_cancel = None
        if cancel:
            self.btn_cancel = QPushButton(cancel)
            self.btn_cancel.clicked.connect(self.reject)
            row.addWidget(self.btn_cancel)
        for btn in (self.btn_ok, self.btn_cancel):
            if btn is not None:
                btn.setMinimumSize(96, 34)
        body.addLayout(row)

        # Intro: en acciones que borran o sobrescriben gana "Cancelar"
        (self.btn_cancel if danger and self.btn_cancel else self.btn_ok).setDefault(True)
        if self.edit is not None:
            self.edit.setFocus()

    # Sin marco del sistema: se arrastra desde el propio diálogo
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event):
        if self._drag is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, event):
        self._drag = None


def _run(dialog: AppDialog) -> bool:
    accepted = dialog.exec() == QDialog.DialogCode.Accepted
    dialog.deleteLater()
    return accepted


def ask_text(parent, title: str, message: str, text: str = "") -> tuple[str, bool]:
    dialog = AppDialog(parent, title, message, text=text)
    accepted = _run(dialog)
    return dialog.edit.text(), accepted


def confirm(parent, title: str, message: str, ok: str = "Aceptar") -> bool:
    return _run(AppDialog(parent, title, message, ok=ok, danger=True))


def inform(parent, title: str, message: str) -> None:
    _run(AppDialog(parent, title, message, cancel=None))
