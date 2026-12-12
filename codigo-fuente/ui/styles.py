"""
ui/styles.py
Hoja de estilos QSS - Tema oscuro con acento morado neón.

OPTIMIZACIÓN GPU:
  - Se mantienen border-radius solo en GroupBox (6px, estático), el botón principal
    (btn_start_stop) y el slider handle. Los GroupBox no se redibujan en el bucle de
    captura, por lo que el costo de antialiasing es despreciable.
  - Se evita border-radius en QWidget base y la mayoría de botones/controles que sí
    podrían redibujarse con frecuencia.
  - Qt puede usar el fast path GDI/raster en el resto de widgets.
"""

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFontDatabase

from core.app_paths import assets_dir

APP_STYLE = """
/* ── Variables de color ─────────────────────────────────────────────── */
/* Fondo principal:    #0D0F1A  */
/* Fondo panel:        #13152A  */
/* Fondo control:      #1C1F35  */
/* Borde sutil:        #2A2D4A  */
/* Acento púrpura:     #7B3FF2  */
/* Acento hover:       #9B5FF8  */
/* Acento claro:       #C084FC  */
/* Texto principal:    #E8E9F0  */
/* Texto secundario:   #7B7E99  */
/* Verde conectado:    #2ECC71  */
/* Rojo error:         #E74C3C  */

QMainWindow, QDialog {
    background-color: #0D0F1A;
}

QWidget#central_root {
    background-color: #0D0F1A;
    border: 1px solid #2A2D4A;
    border-radius: 10px;
}

/* ── Barra de título integrada ──────────────────────────────────────── */
QWidget#title_bar {
    background-color: #0D0F1A;
    border-bottom: none;
    border-top-left-radius: 10px;
    border-top-right-radius: 10px;
}

QLabel#lbl_app_title {
    font-family: "Noto Sans";
    font-size: 23px;
    font-weight: 700;
    color: #E8E9F0;
    background: transparent;
    letter-spacing: -0.3px;
    padding: 0;
    margin: 0;
}

QWidget#app_title_block {
    background: transparent;
}

QPushButton#btn_win_min,
QPushButton#btn_win_max,
QPushButton#btn_win_close {
    background-color: transparent;
    border: none;
    border-radius: 0;
    color: #E8E9F0;
    font-family: "Segoe Fluent Icons", "Segoe MDL2 Assets";
    font-size: 10px;
    padding: 0;
}

QPushButton#btn_win_min:hover,
QPushButton#btn_win_max:hover {
    background-color: #1C1F35;
}

QPushButton#btn_win_min:pressed,
QPushButton#btn_win_max:pressed {
    background-color: #252848;
}

QPushButton#btn_win_close { border-top-right-radius: 9px; }

QPushButton#btn_win_close:hover {
    background-color: #C42B1C;
    color: #FFFFFF;
}

QPushButton#btn_win_close:pressed {
    background-color: #A52318;
}

QWidget#header {
    background-color: #0D0F1A;
    border-bottom: none;
}

/* Casillas de la cabecera: mismas medidas las tres */
QComboBox#cmb_header,
QPushButton#btn_app_status {
    background-color: #13152A;
    border: 1px solid #2A2D4A;
    border-radius: 6px;
    padding: 6px 10px;
    min-height: 22px;
    max-height: 22px;
    font-size: 12px;
    text-align: left;
}

QComboBox#cmb_header { color: #E8E9F0; }
QComboBox#cmb_header:hover { border-color: #5040A0; }
QComboBox#cmb_header:focus { border-color: #7B3FF2; }

QPushButton#btn_app_status,
QPushButton#btn_app_status:disabled {
    background-color: #13152A;
    color: #39FF14;
    font-weight: 600;
}

QWidget {
    background-color: transparent;
    color: #E8E9F0;
    font-family: "Noto Sans";
    font-size: 12px;
    font-weight: 500;
}

/* ── Tabs ────────────────────────────────────────────────────────────── */
QTabWidget::pane {
    border: none;
    background-color: #0D0F1A;
}

QTabBar {
    background-color: #0D0F1A;
    border: none;
}

QTabBar::tab {
    background-color: transparent;
    color: #8B8EA8;
    padding: 8px 18px;
    margin: 6px 4px 4px 4px;
    border: none;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    font-size: 12px;
    font-weight: 500;
    min-width: 72px;
}

QTabBar::tab:selected {
    background-color: #1A1D32;
    color: #E8E9F0;
    font-weight: 600;
    border-bottom: 2px solid #7B3FF2;
    padding-bottom: 6px;
}

QTabBar::tab:hover:!selected {
    background-color: #141628;
    color: #C0C2D8;
}

QTabBar::scroller { width: 0px; }

/* ── GroupBox ────────────────────────────────────────────────────────── */
QGroupBox {
    border: 1px solid #2A2D4A;
    border-radius: 6px;
    margin-top: 0px;
    padding: 12px 10px 10px 10px;
    background-color: #13152A;
    font-family: "Noto Sans";
    font-size: 15px;
}

QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 0px; top: 0px;
    padding: 0px; margin: 0px;
    min-height: 0px; max-height: 0px;
    color: transparent;
    border: none;
    background: transparent;
}

QLabel#lbl_group_title {
    font-family: "Noto Sans";
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 0.8px;
    color: #C0C2D8;
    text-transform: uppercase;
    background-color: transparent;
    padding: 0 2px 2px 2px;
}

/* ── Botones base ────────────────────────────────────────────────────── */
QPushButton {
    background-color: #1A1730;
    color: #C0C2D8;
    border: 1px solid #2E2A50;
    border-radius: 8px;
    padding: 6px 14px;
    font-size: 12px;
    font-weight: 500;
}

QPushButton:hover {
    background-color: #22193A;
    border-color: #7B3FF2;
    color: #E8E9F0;
    /* Glow sutil */
}

QPushButton:pressed {
    background-color: #1A1535;
    border-color: #C084FC;
}

QPushButton:disabled {
    background-color: #111320;
    color: #3A3D55;
    border-color: #1E2038;
}

/* ── Botón principal Iniciar / Detener ───────────────────────────────── */
QPushButton#btn_start_stop {
    font-family: "Noto Sans";
    background-color: #5B2FBF;
    color: #FFFFFF;
    border: none;
    border-radius: 8px;
    padding: 14px 24px;
    font-size: 18px;
    font-weight: 700;
    letter-spacing: 0.5px;
}

QPushButton#btn_start_stop:hover {
    background-color: #6E3FD8;
}

QPushButton#btn_start_stop:pressed {
    background-color: #4A24A8;
}

QPushButton#btn_start_stop[running="true"] {
    background-color: #8B1A1A;
}

QPushButton#btn_start_stop[running="true"]:hover {
    background-color: #A52020;
}

/* ── Botón invertir (pill pequeño) ──────────────────────────────────── */
QPushButton#btn_inv {
    background-color: #1A1730;
    border: 1px solid #2E2A50;
    border-radius: 8px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 600;
    color: #8A86B8;
    max-width: 40px;
    min-width: 40px;
}

QPushButton#btn_inv:hover {
    border-color: #C084FC;
    color: #E0D4FF;
    background-color: #22193A;
}

/* ── Botón selector de color ─────────────────────────────────────────── */
QPushButton#btn_color {
    border: 2px solid #3A3D5A;
    border-radius: 4px;
    padding: 0;
}

QPushButton#btn_color:hover {
    border-color: #7B3FF2;
}

/* ── Inputs / SpinBox ────────────────────────────────────────────────── */
QLineEdit, QSpinBox, QDoubleSpinBox {
    background-color: #1A1730;
    border: 1px solid #2E2A50;
    border-radius: 6px;
    color: #E8E9F0;
    padding: 5px 8px;
    selection-background-color: #7B3FF2;
}

QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    border-color: #C084FC;
    outline: none;
}

QSpinBox::up-button, QSpinBox::down-button,
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {
    background-color: #252848;
    border: none;
    width: 18px;
    border-radius: 4px;
}

QSpinBox::up-button:hover, QSpinBox::down-button:hover,
QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover {
    background-color: #3A3D5A;
}

/* ── ComboBox ────────────────────────────────────────────────────────── */
QComboBox {
    background-color: #1A1730;
    border: 1px solid #2E2A50;
    border-radius: 6px;
    color: #E8E9F0;
    padding: 5px 10px;
    min-height: 28px;
    combobox-popup: 0;
}

QComboBox:hover { border-color: #7B3FF2; }
QComboBox:focus { border-color: #C084FC; }

QComboBox::drop-down {
    border: none;
    width: 22px;
}

QComboBox::down-arrow {
    width: 10px;
    height: 10px;
}

QComboBox QAbstractItemView {
    background-color: #1A1730;
    border: 1px solid #2E2A50;
    border-radius: 6px;
    selection-background-color: #3A2080;
    color: #E8E9F0;
    outline: none;
}

QComboBox QAbstractItemView::item {
    min-height: 28px;
    padding: 0 10px;
}

/* ── Sliders (neón morado) ───────────────────────────────────────────── */
QSlider::groove:horizontal {
    height: 6px;
    background-color: #1A1730;
    border: 1px solid #2E2A50;
    border-radius: 3px;
}

QSlider::sub-page:horizontal {
    background: qlineargradient(
        x1:0, y1:0, x2:1, y2:0,
        stop:0   #4A1DB0,
        stop:0.5 #7B3FF2,
        stop:1   #C084FC
    );
    border-radius: 3px;
}

QSlider::handle:horizontal {
    background-color: #FFFFFF;
    border: 2px solid #C084FC;
    width: 18px;
    height: 18px;
    margin: -7px 0;
    border-radius: 9px;
}

QSlider::handle:horizontal:hover {
    background-color: #F0E8FF;
    border: 2px solid #E040FB;
    width: 20px;
    height: 20px;
    margin: -8px 0;
    border-radius: 10px;
}

QSlider::handle:horizontal:pressed {
    background-color: #E8D8FF;
    border: 3px solid #A855F7;
}

QSlider::handle:horizontal:disabled {
    background-color: #2A2D4A;
    border-color: #1E2038;
}

QSlider::groove:horizontal:disabled {
    background-color: #111428;
    border-color: #1A1C30;
}

QSlider::sub-page:horizontal:disabled {
    background-color: #2A2D4A;
}

/* ── CheckBox ────────────────────────────────────────────────────────── */
QCheckBox {
    color: #C0C2D8;
    spacing: 6px;
    background-color: transparent;
}

QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border: 1.5px solid #3E2A70;
    border-radius: 4px;
    background-color: #1A1730;
}

QCheckBox::indicator:checked {
    background-color: #7B3FF2;
    border-color: #C084FC;
    image: none;
}

QCheckBox::indicator:hover {
    border-color: #C084FC;
}

/* ── Labels ──────────────────────────────────────────────────────────── */
QLabel {
    color: #C0C2D8;
    background: transparent;
}

QLabel#lbl_title {
    font-family: "Noto Sans";
    font-size: 16px;
    font-weight: 700;
    color: #E8E9F0;
    letter-spacing: -0.3px;
}

QLabel#lbl_section {
    font-family: "Noto Sans";
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.8px;
    color: #9B9EC8;
    text-transform: uppercase;
}

QLabel#lbl_connected {
    color: #2ECC71;
    font-weight: 600;
    font-size: 11px;
}

QLabel#lbl_disconnected {
    color: #E74C3C;
    font-weight: 600;
    font-size: 11px;
}

QLabel#lbl_region {
    color: #7B7E99;
    font-size: 11px;
    font-style: italic;
}

QLabel#lbl_total_leds {
    color: #C084FC;
    font-size: 11px;
    font-weight: 600;
}

/* Valor numérico de slider — pill badge lila neón */
QLabel#lbl_slider_val {
    color: #C084FC;
    font-weight: 700;
    font-size: 11px;
    min-width: 72px;
    max-width: 72px;
}

/* ── Lista de perfiles (variante A: acento izquierdo) ────────────────── */
QListWidget {
    background-color: #13152A;
    border: 1px solid #2E2A50;
    border-radius: 8px;
    color: #C0C2D8;
    outline: none;
}

QListWidget::item {
    padding: 10px 14px;
    border-left: 3px solid transparent;
    border-radius: 0px;
    margin: 0px;
}

QListWidget::item:hover:!selected {
    background-color: #1A1830;
    border-left-color: #7B3FF2;
    color: #E0D4FF;
}

QListWidget::item:selected {
    background-color: #1E1535;
    border-left-color: #C084FC;
    color: #E8E4FF;
}

/* ── ScrollArea / TextEdit (Logs) ────────────────────────────────────── */
QScrollArea {
    border: none;
    background: transparent;
}

QTextEdit {
    background-color: #0A0C18;
    border: 1px solid #1E2038;
    border-radius: 6px;
    color: #C0C2D8;
    font-family: "Consolas", "Courier New", monospace;
    font-size: 11px;
    padding: 6px;
    selection-background-color: #3A2080;
}

/* ── ScrollBar ───────────────────────────────────────────────────────── */
QScrollBar:vertical {
    background-color: #13152A;
    width: 6px;
    margin: 0;
    border-radius: 3px;
}

QScrollBar::handle:vertical {
    background-color: #3A3D5A;
    border-radius: 3px;
    min-height: 20px;
}

QScrollBar::handle:vertical:hover {
    background-color: #7B3FF2;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}

/* ── ToolTip ─────────────────────────────────────────────────────────── */
QToolTip {
    background-color: #1A1730;
    color: #E8E9F0;
    border: 1px solid #3E2A70;
    border-radius: 6px;
    padding: 4px 8px;
    font-size: 11px;
}

/* ── Paneles con título ──────────────────────────────────────────────── */
QWidget#card {
    background-color: #13152A;
    border: 1px solid #2A2D4A;
    border-radius: 6px;
}

QLabel#lbl_card_title {
    font-size: 16px;
    font-weight: 700;
    color: #C084FC;
}

QLabel#lbl_muted {
    color: #7B7E99;
    font-size: 11px;
}

/* ── Ventanas emergentes ─────────────────────────────────────────────── */
QWidget#dialog_card {
    background-color: #13152A;
    border: 1px solid #5040A0;
    border-radius: 10px;
}

QLabel#lbl_dialog_text { font-size: 13px; }

QPushButton#btn_dialog_primary {
    background-color: #5B2FBF;
    border: none;
    color: #FFFFFF;
    font-weight: 600;
}
QPushButton#btn_dialog_primary:hover { background-color: #6E3FD8; }

QPushButton#btn_dialog_danger {
    background-color: #8B1A1A;
    border: none;
    color: #FFFFFF;
    font-weight: 600;
}
QPushButton#btn_dialog_danger:hover { background-color: #A52020; }

/* ── Separadores ─────────────────────────────────────────────────────── */
QFrame[frameShape="4"],
QFrame[frameShape="5"] {
    color: #2A2D4A;
    border: none;
    background: #2A2D4A;
    max-height: 1px;
    max-width: 1px;
}
"""


def apply_theme(app):
    """
    Estilo de toda la app. Base Fusion: el estilo de Windows 11 que Qt usa por
    defecto anima las listas desplegables (aparecen a medias y saltan) y les
    pone su propio resalte.
    """
    for font in sorted((assets_dir() / "fonts").glob("*.ttf")):
        QFontDatabase.addApplicationFont(str(font))
    app.setStyle("Fusion")
    app.setEffectEnabled(Qt.UIEffect.UI_AnimateCombo, False)
    app.setStyleSheet(APP_STYLE)
