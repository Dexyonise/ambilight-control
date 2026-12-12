"""
ui/zone_selector.py
Overlay de selección y ajuste de zona de captura.

Ambos modos comparten el mismo diseño:
  - Fondo negro semitransparente
  - Guías de resolución con líneas de corte (morado neón)
  - Zona con marco morado + handles (cuadrados) para redimensionar
  - Clic derecho + arrastrar para mover la zona
  - Botones Aceptar / Cancelar · ESC para salir
"""

from PyQt6.QtWidgets import QWidget, QApplication
from PyQt6.QtCore import Qt, QPoint, QRect, QTimer, pyqtSignal
from PyQt6.QtGui import QPainter, QColor, QPen, QFont, QCursor, QBrush


GUIDE_RESOLUTIONS = [
    (1920, 1080, "1920×1080"),
    (1600,  900, "1600×900"),
    (1280,  720, "1280×720"),
]

GUIDE_NEON = QColor(155, 95, 255, 220)
HANDLE_SIZE = 10


class ZoneSelectorOverlay(QWidget):
    zone_confirmed = pyqtSignal(dict)
    cancelled = pyqtSignal()

    def __init__(self, monitor: dict, mode: str = "select",
                 existing_region: dict = None):
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.WindowStaysOnTopHint |
            Qt.WindowType.Tool
        )
        self._monitor = monitor
        self._mode = mode
        self._mw = monitor["width"]
        self._mh = monitor["height"]
        self._ml = monitor["left"]
        self._mt = monitor["top"]

        # Arrastre libre (solo al dibujar la primera vez en select)
        self._origin = None
        self._current = None
        self._drawing = False

        # Zona editable
        self._zone = None          # QRect en coords del widget
        self._action = None        # "move" | "resize_*" | None
        self._drag_start = None
        self._drag_orig = None
        self._show_confirm = False
        self._right_moving = False

        if mode == "adjust" and existing_region:
            rx = existing_region["left"] - self._ml
            ry = existing_region["top"] - self._mt
            self._zone = QRect(
                rx, ry,
                existing_region["width"],
                existing_region["height"],
            )
            self._show_confirm = True

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setMouseTracking(True)
        self.setGeometry(self._ml, self._mt, self._mw, self._mh)

    def show_and_focus(self):
        self.show()
        self.raise_()
        self.activateWindow()
        QApplication.processEvents()
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        self.raise_()
        self.activateWindow()

    # ── Hit-test / cursores ───────────────────────────────────────────────────

    def _hit_test(self, pos: QPoint) -> str | None:
        if self._zone is None:
            return None
        r = self._zone.normalized()
        hs = HANDLE_SIZE + 5
        x, y = pos.x(), pos.y()

        def near(v, t):
            return abs(v - t) <= hs

        if near(x, r.left()) and near(y, r.top()):
            return "resize_tl"
        if near(x, r.right()) and near(y, r.top()):
            return "resize_tr"
        if near(x, r.left()) and near(y, r.bottom()):
            return "resize_bl"
        if near(x, r.right()) and near(y, r.bottom()):
            return "resize_br"
        if near(x, r.left()) and r.top() < y < r.bottom():
            return "resize_l"
        if near(x, r.right()) and r.top() < y < r.bottom():
            return "resize_r"
        if near(y, r.top()) and r.left() < x < r.right():
            return "resize_t"
        if near(y, r.bottom()) and r.left() < x < r.right():
            return "resize_b"
        if r.contains(pos):
            return "inside"
        return None

    def _cursor_for(self, action: str) -> Qt.CursorShape:
        return {
            "move": Qt.CursorShape.SizeAllCursor,
            "inside": Qt.CursorShape.SizeAllCursor,
            "resize_tl": Qt.CursorShape.SizeFDiagCursor,
            "resize_br": Qt.CursorShape.SizeFDiagCursor,
            "resize_tr": Qt.CursorShape.SizeBDiagCursor,
            "resize_bl": Qt.CursorShape.SizeBDiagCursor,
            "resize_l": Qt.CursorShape.SizeHorCursor,
            "resize_r": Qt.CursorShape.SizeHorCursor,
            "resize_t": Qt.CursorShape.SizeVerCursor,
            "resize_b": Qt.CursorShape.SizeVerCursor,
        }.get(action, Qt.CursorShape.CrossCursor)

    # ── Eventos ───────────────────────────────────────────────────────────────

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.cancelled.emit()
            self.close()
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self._zone is not None:
                self._accept()

    def mousePressEvent(self, event):
        pos = event.pos()

        # Botones Aceptar / Cancelar
        if self._show_confirm and self._zone is not None:
            if hasattr(self, "_btn_accept_rect") and self._btn_accept_rect.contains(pos):
                self._accept()
                return
            if hasattr(self, "_btn_reject_rect") and self._btn_reject_rect.contains(pos):
                self.cancelled.emit()
                self.close()
                return

        # Clic derecho: mover zona existente
        if event.button() == Qt.MouseButton.RightButton and self._zone is not None:
            self._right_moving = True
            self._action = "move"
            self._drag_start = pos
            self._drag_orig = QRect(self._zone)
            self.setCursor(QCursor(Qt.CursorShape.SizeAllCursor))
            return

        if event.button() != Qt.MouseButton.LeftButton:
            return

        # Si hay zona: handles o empezar a dibujar de nuevo (solo select sin zona)
        if self._zone is not None:
            action = self._hit_test(pos)
            if action and action.startswith("resize"):
                self._action = action
                self._drag_start = pos
                self._drag_orig = QRect(self._zone)
                self.setCursor(QCursor(self._cursor_for(action)))
                return
            # Clic izquierdo fuera de handles: no mueve (mover = clic derecho)
            return

        # Select sin zona aún: empezar a dibujar
        if self._mode == "select":
            self._origin = pos
            self._current = pos
            self._drawing = True
            self._show_confirm = False
            self.update()

    def mouseMoveEvent(self, event):
        pos = event.pos()

        if self._drawing and self._origin is not None:
            self._current = pos
            self.update()
            return

        if self._action and self._drag_start is not None:
            self._apply_drag(pos)
            self.update()
            return

        # Cursor al pasar sobre handles
        if self._zone is not None and not self._drawing:
            action = self._hit_test(pos)
            if action and action.startswith("resize"):
                self.setCursor(QCursor(self._cursor_for(action)))
            elif action == "inside":
                self.setCursor(QCursor(Qt.CursorShape.SizeAllCursor))
            else:
                self.setCursor(QCursor(Qt.CursorShape.CrossCursor))

    def mouseReleaseEvent(self, event):
        pos = event.pos()

        if event.button() == Qt.MouseButton.RightButton and self._right_moving:
            self._right_moving = False
            self._action = None
            self._show_confirm = True
            self.setCursor(QCursor(Qt.CursorShape.CrossCursor))
            self.update()
            return

        if event.button() != Qt.MouseButton.LeftButton:
            return

        if self._drawing:
            self._drawing = False
            self._current = pos
            x1 = min(self._origin.x(), self._current.x())
            y1 = min(self._origin.y(), self._current.y())
            x2 = max(self._origin.x(), self._current.x())
            y2 = max(self._origin.y(), self._current.y())
            if x2 - x1 < 10 or y2 - y1 < 10:
                self._origin = None
                self._current = None
                self.update()
                return
            self._zone = QRect(x1, y1, x2 - x1, y2 - y1)
            self._origin = None
            self._current = None
            self._show_confirm = True
            self.update()
            return

        if self._action:
            self._action = None
            self._show_confirm = True
            self.setCursor(QCursor(Qt.CursorShape.CrossCursor))
            self.update()

    def _apply_drag(self, pos: QPoint):
        if not self._drag_orig or not self._drag_start:
            return
        dx = pos.x() - self._drag_start.x()
        dy = pos.y() - self._drag_start.y()
        r = QRect(self._drag_orig)
        a = self._action
        MIN = 40

        if a == "move":
            r.translate(dx, dy)
        elif a == "resize_tl":
            r.setLeft(min(r.right() - MIN, r.left() + dx))
            r.setTop(min(r.bottom() - MIN, r.top() + dy))
        elif a == "resize_tr":
            r.setRight(max(r.left() + MIN, r.right() + dx))
            r.setTop(min(r.bottom() - MIN, r.top() + dy))
        elif a == "resize_bl":
            r.setLeft(min(r.right() - MIN, r.left() + dx))
            r.setBottom(max(r.top() + MIN, r.bottom() + dy))
        elif a == "resize_br":
            r.setRight(max(r.left() + MIN, r.right() + dx))
            r.setBottom(max(r.top() + MIN, r.bottom() + dy))
        elif a == "resize_l":
            r.setLeft(min(r.right() - MIN, r.left() + dx))
        elif a == "resize_r":
            r.setRight(max(r.left() + MIN, r.right() + dx))
        elif a == "resize_t":
            r.setTop(min(r.bottom() - MIN, r.top() + dy))
        elif a == "resize_b":
            r.setBottom(max(r.top() + MIN, r.bottom() + dy))

        # Mantener dentro del monitor
        r = r.intersected(QRect(0, 0, self._mw, self._mh))
        if r.width() < MIN or r.height() < MIN:
            return
        self._zone = r

    def _accept(self):
        if self._zone is None:
            self.cancelled.emit()
            self.close()
            return
        r = self._zone.normalized()
        self.zone_confirmed.emit({
            "left": self._ml + r.x(),
            "top": self._mt + r.y(),
            "width": r.width(),
            "height": r.height(),
        })
        self.close()

    # ── Pintura ───────────────────────────────────────────────────────────────

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = self.width(), self.height()

        # Fondo negro semitransparente (mismo en ambos modos)
        painter.fillRect(0, 0, W, H, QColor(0, 0, 0, 140))

        # Guías de resolución
        self._paint_guides(painter, W, H)

        # Zona en arrastre libre
        if self._drawing and self._origin and self._current:
            x1 = min(self._origin.x(), self._current.x())
            y1 = min(self._origin.y(), self._current.y())
            x2 = max(self._origin.x(), self._current.x())
            y2 = max(self._origin.y(), self._current.y())
            self._paint_zone_rect(painter, QRect(x1, y1, x2 - x1, y2 - y1),
                                  handles=False)

        # Zona confirmada / editable
        if self._zone is not None:
            self._paint_zone_rect(painter, self._zone.normalized(), handles=True)
            if self._show_confirm:
                self._paint_confirm_buttons(painter, self._zone.normalized())

        # Instrucciones
        painter.setFont(QFont("Noto Sans", 12))
        painter.setPen(QPen(QColor(230, 225, 255, 220)))
        if self._zone is None:
            instr = ("Arrastra para seleccionar la zona  ·  "
                     "ESC para cancelar")
        else:
            instr = ("Cuadrados = redimensionar  ·  "
                     "Clic derecho + arrastrar = mover  ·  "
                     "Aceptar / Cancelar  ·  ESC para salir")
        painter.drawText(
            self.rect(),
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter,
            f"\n  {instr}",
        )
        painter.end()

    def _paint_guides(self, painter, W, H):
        cx, cy = W // 2, H // 2
        for rw, rh, label in GUIDE_RESOLUTIONS:
            if rw > W or rh > H:
                continue
            gx = cx - rw // 2
            gy = cy - rh // 2
            self._draw_crop_marks(painter, gx, gy, rw, rh)
            painter.setFont(QFont("Noto Sans", 9, QFont.Weight.Bold))
            painter.setPen(QPen(GUIDE_NEON))
            painter.drawText(gx + 10, gy + 18, label)

    def _draw_crop_marks(self, painter, gx, gy, rw, rh):
        mark, over = 22, 10
        painter.setPen(QPen(GUIDE_NEON, 1.8, Qt.PenStyle.SolidLine))
        corners = [
            (gx, gy, 1, 1),
            (gx + rw, gy, -1, 1),
            (gx, gy + rh, 1, -1),
            (gx + rw, gy + rh, -1, -1),
        ]
        for cx, cy, dx, dy in corners:
            painter.drawLine(cx - dx * over, cy, cx + dx * mark, cy)
            painter.drawLine(cx, cy - dy * over, cx, cy + dy * mark)

    def _paint_zone_rect(self, painter, r: QRect, handles: bool):
        if r.width() < 2 or r.height() < 2:
            return

        # Marco + relleno sutil (sin agujero transparente)
        painter.setPen(QPen(QColor(155, 95, 255), 2))
        painter.setBrush(QBrush(QColor(123, 63, 242, 40)))
        painter.drawRect(r)

        # Marcas de esquina decorativas
        c = 16
        painter.setPen(QPen(QColor(190, 150, 255), 2.5))
        for px, py, sx, sy in [
            (r.left(), r.top(), 1, 1),
            (r.right(), r.top(), -1, 1),
            (r.left(), r.bottom(), 1, -1),
            (r.right(), r.bottom(), -1, -1),
        ]:
            painter.drawLine(px, py, px + sx * c, py)
            painter.drawLine(px, py, px, py + sy * c)

        # Handles cuadrados (esquinas + centros de borde)
        if handles:
            hs = HANDLE_SIZE
            positions = [
                (r.left(), r.top()),
                (r.right(), r.top()),
                (r.left(), r.bottom()),
                (r.right(), r.bottom()),
                (r.center().x(), r.top()),
                (r.center().x(), r.bottom()),
                (r.left(), r.center().y()),
                (r.right(), r.center().y()),
            ]
            painter.setBrush(QBrush(QColor(155, 95, 255)))
            painter.setPen(QPen(QColor(255, 255, 255), 1))
            for hx, hy in positions:
                painter.drawRect(int(hx) - hs // 2, int(hy) - hs // 2, hs, hs)

        # Dimensiones
        if r.width() > 60 and r.height() > 24:
            painter.setFont(QFont("Noto Sans", 10, QFont.Weight.Bold))
            painter.setPen(QPen(QColor(220, 200, 255)))
            dim = f"{r.width()} × {r.height()} px"
            tx = r.left() + max(0, (r.width() - len(dim) * 7) // 2)
            ty = (r.top() - 12) if r.top() > 28 else (r.bottom() + 18)
            painter.drawText(tx, ty, dim)

    def _paint_confirm_buttons(self, painter, zone_rect: QRect):
        bw, bh, gap = 130, 36, 12
        total_w = bw * 2 + gap
        bx = zone_rect.center().x() - total_w // 2
        by = zone_rect.bottom() + 20
        if by + bh > self._mh - 10:
            by = zone_rect.top() - bh - 20

        self._btn_accept_rect = QRect(bx, by, bw, bh)
        self._btn_reject_rect = QRect(bx + bw + gap, by, bw, bh)

        painter.setBrush(QBrush(QColor(91, 47, 191)))
        painter.setPen(QPen(QColor(155, 95, 255), 1))
        painter.drawRoundedRect(self._btn_accept_rect, 6, 6)
        painter.setFont(QFont("Noto Sans", 11, QFont.Weight.Bold))
        painter.setPen(QPen(QColor(255, 255, 255)))
        painter.drawText(self._btn_accept_rect, Qt.AlignmentFlag.AlignCenter, "✓  Aceptar")

        painter.setBrush(QBrush(QColor(50, 52, 70)))
        painter.setPen(QPen(QColor(120, 122, 150), 1))
        painter.drawRoundedRect(self._btn_reject_rect, 6, 6)
        painter.setPen(QPen(QColor(220, 220, 230)))
        painter.drawText(self._btn_reject_rect, Qt.AlignmentFlag.AlignCenter, "✕  Cancelar")


def open_zone_selector(monitor: dict, on_confirmed, on_cancel):
    overlay = ZoneSelectorOverlay(monitor, mode="select")
    overlay.zone_confirmed.connect(on_confirmed)
    overlay.cancelled.connect(on_cancel)
    QTimer.singleShot(200, overlay.show_and_focus)
    return overlay


def open_zone_adjuster(monitor: dict, existing_region: dict,
                       on_confirmed, on_cancel):
    overlay = ZoneSelectorOverlay(
        monitor, mode="adjust", existing_region=existing_region
    )
    overlay.zone_confirmed.connect(on_confirmed)
    overlay.cancelled.connect(on_cancel)
    QTimer.singleShot(200, overlay.show_and_focus)
    return overlay
