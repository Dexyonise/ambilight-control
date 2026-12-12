"""
ui/preview_widget.py
Vista previa de LEDs: sala con la pantalla y la luz que sale por cada lado.
Sin miniatura de vídeo: la imagen es un difuminado de los colores de la tira.

Coste:
- La escena se dibuja en una imagen guardada y solo se rehace cuando cambian
  colores, LEDs o tamaño. Lo que no depende de los colores (pared, mueble,
  peana, marcos) va en capas que se dibujan una vez y luego solo se copian.
  Los repintados provocados por los controles que van
  encima (hover, animaciones) solo copian esa imagen.
- La luz se calcula a un octavo de resolución (es un degradado suave).
- Si los colores no cambian (pantalla quieta) no se redibuja nada.

Modo pasivo:
- Con el motor en marcha los colores se guardan sin repintar y un QTimer a
  5 FPS como máximo repinta una sola vez.
- Con la ventana oculta el timer se detiene y paintEvent no hace nada.
"""

from PyQt6.QtWidgets import QWidget
from PyQt6.QtCore import Qt, QTimer, QRectF, QPointF, pyqtSlot
from PyQt6.QtGui import (
    QPainter, QColor, QPen, QImage, QPixmap, QRadialGradient, QLinearGradient,
    QPolygonF, QPainterPath,
)

# Máximo de repintados por segundo con el motor activo. El motor envía colores
# 4 veces por segundo (cada 5 fotogramas a 20 FPS): el margen hasta 5 evita que
# el timer se salte alguno. Cada repintado cuesta unos 8 ms en la ventana real.
_PREVIEW_ACTIVE_FPS = 5

_SIDES = ("top", "left", "right", "bottom")
_PLACEHOLDER = (48, 52, 78)
_GLOW_SCALE = 8            # la luz se calcula a 1/8 de resolución
_TEXT = QColor(232, 233, 240)
CHIP_FONT = "Segoe UI"     # el total de LEDs conserva esta letra


def _alpha(color, a: int) -> QColor:
    c = QColor(color)
    c.setAlpha(a)
    return c


def _glow(p: QPainter, center: QPointF, rx: float, ry: float, color, strength: int):
    """Mancha de luz elíptica."""
    p.save()
    p.translate(center)
    p.scale(rx, ry)
    g = QRadialGradient(QPointF(0, 0), 1)
    g.setColorAt(0.0, _alpha(color, strength))
    g.setColorAt(0.45, _alpha(color, strength // 2))
    g.setColorAt(1.0, _alpha(color, 0))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(g)
    p.drawEllipse(QPointF(0, 0), 1, 1)
    p.restore()


class LEDPreviewWidget(QWidget):
    """
    Escena con la pantalla; los controles de cada lado se colocan alrededor.

    Modos:
      - idle   : repinta en cuanto llegan colores.
      - active : un QTimer a 5 FPS decide cuándo se repinta.
      - silent : ventana oculta; timer parado y paintEvent sin efecto.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(640, 390)

        self._active = False   # True cuando el motor está corriendo
        self._silent = False   # True cuando la ventana está oculta
        self._dirty = False    # Hay colores nuevos pendientes de dibujar
        self._stale = True     # La imagen guardada ya no vale
        self._cache = QPixmap()
        self.renders = 0       # veces que se ha redibujado la escena
        self._layers: dict[str, QPixmap] = {}   # capas que no cambian con el color
        self._layers_key = None
        self.layer_builds = 0  # veces que se han rehecho esas capas
        self._panels: dict[str, QWidget] = {}

        self._repaint_timer = QTimer(self)
        self._repaint_timer.timeout.connect(self._flush_if_dirty)
        # No arranca aquí; se controla desde MainWindow

        self.top_leds = 32
        self.right_leds = 17
        self.bottom_leds = 0
        self.left_leds = 17

        # Colores actuales por lado (lista de tuplas RGB)
        self.top_colors: list = []
        self.right_colors: list = []
        self.bottom_colors: list = []
        self.left_colors: list = []

        # Modo ColorFull
        self.colorfull_mode = False
        self.cf_top = (128, 0, 255)
        self.cf_right = (128, 0, 255)
        self.cf_bottom = (128, 0, 255)
        self.cf_left = (128, 0, 255)

    # ── Paneles de controles ───────────────────────────────────────────────

    def set_side_panels(self, panels: dict):
        """panels: {"top"|"right"|"bottom"|"left": widget}."""
        self._panels = panels
        for w in panels.values():
            w.setParent(self)
        self._place_panels()

    def _place_panels(self):
        if not self._panels:
            return
        cx, cy = self.width() // 2, int(self._screen_rect().center().y())
        self._panels["top"].setGeometry(cx - 210, 24, 420, 52)
        self._panels["bottom"].setGeometry(cx - 210, self.height() - 70, 420, 52)
        self._panels["left"].setGeometry(28, cy - 112, 112, 224)
        self._panels["right"].setGeometry(self.width() - 140, cy - 112, 112, 224)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._stale = True
        self._place_panels()

    # ── Control de modo pasivo ─────────────────────────────────────────────

    def set_active_mode(self, active: bool):
        """
        Llamar con True cuando el motor arranca, False al detenerse.
        En modo activo el timer interno limita el repintado (_PREVIEW_ACTIVE_FPS).
        """
        self._active = active
        if active and self._silent:
            return   # ventana oculta: set_silent(False) arrancará el timer
        if active:
            self._repaint_timer.start(int(1000 / _PREVIEW_ACTIVE_FPS))
        else:
            self._repaint_timer.stop()
            # Repintado final para mostrar el estado actual
            self._invalidate()

    def set_silent(self, silent: bool):
        """Llamar con True cuando la ventana se oculta o minimiza."""
        self._silent = silent
        if silent:
            self._repaint_timer.stop()
            return
        self._stale = True
        if self._active:
            self._repaint_timer.start(int(1000 / _PREVIEW_ACTIVE_FPS))

    def _invalidate(self):
        self._stale = True
        if not self._silent:
            self.update()

    def _flush_if_dirty(self):
        """Callback del timer: repinta solo si llegaron colores nuevos."""
        if self._dirty:
            self._dirty = False
            self._invalidate()

    # ── Recepción de colores y ajustes ─────────────────────────────────────

    @pyqtSlot(dict, object)
    def update_preview(self, colors: dict, frame=None):
        """Actualiza los colores de los LEDs. El parámetro frame se ignora."""
        sides = ("top", "right", "bottom", "left")
        if not self.colorfull_mode and all(
                list(colors.get(s, [])) == list(getattr(self, f"{s}_colors")) for s in sides):
            return
        self.top_colors = colors.get("top", [])
        self.right_colors = colors.get("right", [])
        self.bottom_colors = colors.get("bottom", [])
        self.left_colors = colors.get("left", [])
        # Frames del motor Ambilight: modo captura (no color fijo)
        self.colorfull_mode = False

        if self._active or self._silent:
            self._dirty = True   # el timer (o nadie, si está oculta) repintará
        else:
            self._invalidate()

    def set_colorfull_colors(self, top, right, bottom, left):
        self.cf_top, self.cf_right = top, right
        self.cf_bottom, self.cf_left = bottom, left
        self.colorfull_mode = True
        self._invalidate()

    def set_ambilight_mode(self):
        self.colorfull_mode = False
        self._invalidate()

    def set_led_counts(self, top, right, bottom, left):
        self.top_leds, self.right_leds = top, right
        self.bottom_leds, self.left_leds = bottom, left
        self._invalidate()

    # ── Geometría y color ──────────────────────────────────────────────────

    def _lit(self, side: str) -> bool:
        """El lado emite luz: tiene LEDs y un color que mostrar."""
        if not self._count(side):
            return False
        return self.colorfull_mode or bool(len(getattr(self, f"{side}_colors")))

    def _screen_rect(self) -> QRectF:
        w = self.width() - 2 * 190
        h = self.height() - 215
        w = min(w, h * 16 / 9)
        h = w * 9 / 16
        return QRectF((self.width() - w) / 2,
                      108 + (self.height() - 215 - h) / 2, w, h)

    def _count(self, side: str) -> int:
        return getattr(self, f"{side}_leds")

    def _color(self, side: str, t: float) -> QColor:
        """Color del lado en la posición t (0..1)."""
        if self.colorfull_mode:
            return QColor(*getattr(self, f"cf_{side}")[:3])
        colors = getattr(self, f"{side}_colors")
        if not len(colors):
            return QColor(*_PLACEHOLDER)
        c = colors[min(int(t * len(colors)), len(colors) - 1)]
        return QColor(int(c[0]), int(c[1]), int(c[2]))

    @staticmethod
    def _along(r: QRectF, side: str, t: float) -> QPointF:
        if side == "top":
            return QPointF(r.left() + r.width() * t, r.top())
        if side == "bottom":
            return QPointF(r.left() + r.width() * t, r.bottom())
        if side == "left":
            return QPointF(r.left(), r.top() + r.height() * t)
        return QPointF(r.right(), r.top() + r.height() * t)

    # ── Dibujo ─────────────────────────────────────────────────────────────

    def paintEvent(self, event):
        if self._silent:
            return
        ratio = self.devicePixelRatioF()
        size = self.size() * ratio
        if self._stale or self._cache.size() != size:
            if self._cache.size() != size:
                # Se reutiliza en cada redibujo: reservarla es lo más caro
                self._cache = QPixmap(size)
                self._cache.setDevicePixelRatio(ratio)
                self._cache.fill(Qt.GlobalColor.transparent)
            self._render_scene(self._cache)
            self._stale = False
            self.renders += 1
        QPainter(self).drawPixmap(0, 0, self._cache)

    def _build_layers(self):
        """Capas fijas: solo se rehacen si cambia el tamaño o algún nº de LEDs."""
        ratio = self.devicePixelRatioF()
        key = (self.width(), self.height(), ratio,
               tuple(self._count(s) for s in _SIDES),
               tuple(w.geometry().getRect() for w in self._panels.values()))
        if key == self._layers_key:
            return
        self._layers_key = key
        self.layer_builds += 1
        width, height = self.width(), self.height()
        tv = self._screen_rect()

        def layer(paint) -> QPixmap:
            pix = QPixmap(self.size() * ratio)
            pix.setDevicePixelRatio(ratio)
            pix.fill(Qt.GlobalColor.transparent)
            p = QPainter(pix)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setFont(self.font())
            p.setClipPath(self._frame_path())
            paint(p)
            p.end()
            return pix

        def wall(p):
            g = QLinearGradient(0, 0, 0, height)
            g.setColorAt(0, QColor("#1C1F35"))
            g.setColorAt(1, QColor("#13152A"))
            p.fillRect(0, 0, width, height, g)

        def overlay(p):
            sheen = QLinearGradient(tv.topLeft(), tv.bottomRight())
            sheen.setColorAt(0.0, QColor(255, 255, 255, 26))
            sheen.setColorAt(0.4, QColor(255, 255, 255, 4))
            sheen.setColorAt(0.41, QColor(255, 255, 255, 0))
            p.fillRect(tv, sheen)
            self._paint_chip(p, tv)
            self._paint_corners(p, tv.adjusted(-14, -14, 14, 14), 26)
            self._paint_panel_frames(p)

        self._layers = {
            "wall": layer(wall),
            "furniture": layer(lambda p: self._paint_furniture(p, tv, height)),
            "shell": layer(lambda p: self._paint_shell(p, tv)),
            "overlay": layer(overlay),
        }

    def _frame_path(self) -> QPainterPath:
        path = QPainterPath()
        path.addRoundedRect(QRectF(0, 0, self.width(), self.height()), 6, 6)
        return path

    def _glow_layer(self, paint) -> QImage:
        """Imagen pequeña donde `paint` dibuja la luz en coordenadas del widget."""
        img = QImage(max(1, self.width() // _GLOW_SCALE),
                     max(1, self.height() // _GLOW_SCALE),
                     QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(0)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(img.width() / max(1, self.width()), img.height() / max(1, self.height()))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Screen)
        paint(p)
        p.end()
        return img

    def _blend_layer(self, p: QPainter, img: QImage):
        p.save()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Screen)
        p.drawImage(QRectF(0, 0, self.width(), self.height()), img)
        p.restore()

    def _render_scene(self, target: QPixmap):
        """Capas fijas y, entre ellas, lo único que depende de los colores."""
        self._build_layers()
        tv = self._screen_rect()
        p = QPainter(target)
        # La pared sustituye por completo a la imagen anterior
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.drawPixmap(0, 0, self._layers["wall"])
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setClipPath(self._frame_path())

        def wall_light(q):
            for side in _SIDES:
                if not self._lit(side):
                    continue
                flat = side in ("top", "bottom")
                for t in (0.12, 0.5, 0.88):
                    _glow(q, self._along(tv, side, t),
                          tv.width() * (0.30 if flat else 0.34),
                          tv.height() * (0.55 if flat else 0.40),
                          self._color(side, t), 112)

        self._blend_layer(p, self._glow_layer(wall_light))
        p.drawPixmap(0, 0, self._layers["furniture"])
        self._paint_reflection(p, tv)
        p.drawPixmap(0, 0, self._layers["shell"])
        self._paint_picture(p, tv)
        self._paint_leds(p, tv)
        p.drawPixmap(0, 0, self._layers["overlay"])
        p.end()

    def _furniture_surface(self, tv: QRectF) -> QPolygonF:
        top = tv.bottom() + 30
        inset = 46
        return QPolygonF([
            QPointF(tv.left() - inset, top), QPointF(tv.right() + inset, top),
            QPointF(tv.right() + inset + 34, top + 24),
            QPointF(tv.left() - inset - 34, top + 24)])

    def _paint_furniture(self, p: QPainter, tv: QRectF, height: int):
        top = tv.bottom() + 30
        inset = 46
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#1A1730"))
        p.drawPolygon(self._furniture_surface(tv))

        front = QRectF(tv.left() - inset - 34, top + 24,
                       tv.width() + 2 * inset + 68, height - top - 24)
        body = QLinearGradient(0, front.top(), 0, front.bottom())
        body.setColorAt(0, QColor("#13152A"))
        body.setColorAt(1, QColor("#0D0F1A"))
        p.setBrush(body)
        p.drawRect(front)
        p.setPen(QPen(QColor("#2A2D4A"), 1))
        p.drawLine(front.topLeft(), front.topRight())

    def _paint_reflection(self, p: QPainter, tv: QRectF):
        """Luz reflejada en la tapa y en el frente del mueble.

        Con Abajo apagado toma los colores de los otros lados, para que la
        parte inferior de la escena no se quede quieta.
        """
        top = tv.bottom() + 30
        surface = QPainterPath()
        surface.addPolygon(self._furniture_surface(tv))
        front = QPainterPath()
        front.addRect(QRectF(tv.left() - 80, top + 24,
                             tv.width() + 160, self.height() - top - 24))
        # (zona, posiciones, altura del centro, radio x, radio y, intensidad)
        for clip, stops, y, rx, ry, strength in (
                (surface, (0.15, 0.5, 0.85), top + 6, 0.22, 26, 90),
                (front, (0.04, 0.5, 0.96), self.height() - 36, 0.26, 72, 85)):
            p.save()
            p.setClipPath(clip, Qt.ClipOperation.IntersectClip)
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Screen)
            for i, t in enumerate(stops):
                side = "bottom" if self._count("bottom") else ("left", "top", "right")[i]
                if self._lit(side):
                    _glow(p, QPointF(tv.left() + tv.width() * t, y),
                          tv.width() * rx, ry, self._color(side, t), strength)
            p.restore()

    def _paint_shell(self, p: QPainter, tv: QRectF):
        """Cuerpo de la pantalla: sombra, canto y peana."""
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 90))
        p.drawRoundedRect(tv.translated(0, 12).adjusted(8, 0, -8, 0), 6, 6)
        p.setBrush(QColor("#050610"))
        p.drawRect(tv.adjusted(-5, -5, 5, 7))

        # Peana (sin sitio para ella en ventanas bajas)
        if self.height() >= 470:
            cx = tv.center().x()
            p.setBrush(QColor("#2A2D4A"))
            p.drawPolygon(QPolygonF([
                QPointF(cx - 16, tv.bottom() + 7), QPointF(cx + 16, tv.bottom() + 7),
                QPointF(cx + 22, tv.bottom() + 36), QPointF(cx - 22, tv.bottom() + 36)]))
            p.drawRoundedRect(QRectF(cx - 74, tv.bottom() + 34, 148, 6), 3, 3)

    def _paint_picture(self, p: QPainter, tv: QRectF):
        """Imagen: difuminado de los colores que van a la tira."""
        def picture(q):
            for side in _SIDES:
                if not self._lit(side):
                    continue
                for t in (0.1, 0.4, 0.7, 0.95):
                    _glow(q, self._along(tv, side, t), tv.width() * 0.36,
                          tv.height() * 0.55, self._color(side, t), 170)

        p.save()
        p.setClipRect(tv, Qt.ClipOperation.IntersectClip)
        p.fillRect(tv, QColor("#0A0C18"))
        self._blend_layer(p, self._glow_layer(picture))
        p.restore()

    def _paint_leds(self, p: QPainter, tv: QRectF):
        p.setPen(Qt.PenStyle.NoPen)
        edge = tv.adjusted(-3, -3, 3, 3)
        for side in _SIDES:
            n = self._count(side)
            for i in range(n):
                t = (i + 0.5) / n
                p.setBrush(self._color(side, t).lighter(125))
                p.drawEllipse(self._along(edge, side, t), 2.4, 2.4)

    def _paint_chip(self, p: QPainter, tv: QRectF):
        total = sum(self._count(s) for s in _SIDES)
        font = p.font()
        font.setFamily(CHIP_FONT)
        font.setPixelSize(13)
        font.setBold(True)
        p.setFont(font)
        chip = QRectF(tv.right() - 92, tv.bottom() - 32, 82, 22)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(13, 15, 26, 190))
        p.drawRoundedRect(chip, 11, 11)
        p.setPen(_TEXT)
        p.drawText(chip, Qt.AlignmentFlag.AlignCenter, f"{total} LEDs")

    def _paint_corners(self, p: QPainter, r: QRectF, size: int):
        p.setPen(QPen(_alpha(_TEXT, 150), 1.5))
        for x, dx in ((r.left(), 1), (r.right(), -1)):
            for y, dy in ((r.top(), 1), (r.bottom(), -1)):
                p.drawLine(QPointF(x, y), QPointF(x + size * dx, y))
                p.drawLine(QPointF(x, y), QPointF(x, y + size * dy))

    def _paint_panel_frames(self, p: QPainter):
        """Marcos inclinados y barra que compara los LEDs de cada lado."""
        most = max((self._count(s) for s in _SIDES), default=0) or 1
        for side, panel in self._panels.items():
            r = QRectF(panel.geometry()).adjusted(-10, -8, 10, 8)
            on = self._count(side) > 0
            if side in ("left", "right"):
                a, b = (0, 14) if side == "left" else (14, 0)
                quad = [QPointF(r.left(), r.top() + a), QPointF(r.right(), r.top() + b),
                        QPointF(r.right(), r.bottom() - b), QPointF(r.left(), r.bottom() - a)]
            else:
                a, b = (16, 0) if side == "top" else (0, 16)
                quad = [QPointF(r.left() + a, r.top()), QPointF(r.right() - a, r.top()),
                        QPointF(r.right() - b, r.bottom()), QPointF(r.left() + b, r.bottom())]
            p.setBrush(QColor(13, 15, 26, 165))
            p.setPen(QPen(QColor("#5040A0" if on else "#2A2D4A"), 1.2))
            p.drawPolygon(QPolygonF(quad))

            filled = round(5 * self._count(side) / most)
            y = r.bottom() + 6 if side != "bottom" else r.top() - 12
            x = r.center().x() - 29
            p.setPen(Qt.PenStyle.NoPen)
            for i in range(5):
                p.setBrush(QColor("#C084FC") if i < filled else _alpha(_TEXT, 45))
                p.drawRect(QRectF(x + i * 12, y, 10, 6))
