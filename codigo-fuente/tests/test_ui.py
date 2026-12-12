"""Pruebas de la interfaz: nunca abren la tira ni tocan profiles/ reales."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from tests import _util  # noqa: F401  (añade la raíz a sys.path)

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QApplication

from ui.tab_main import MainTab

APP = QApplication.instance() or QApplication([])

SAMPLE = {
    "monitor_index": 1, "resolution": "Personalizada",
    "region": {"left": 47, "top": 213, "width": 1826, "height": 867},
    "fps_target": 20, "capture_mode": "dxgi", "brightness": 0.2,
    "brightness_gain": 1.2, "saturation": 3.0, "saturation_gain": 3.0,
    "smoothing": 0.3, "gamma": 1.8, "color_temp": 5000, "red_gain": 1.1,
    "green_gain": 0.9, "blue_gain": 1.3, "blur": 0.25,
    "blackbars_enabled": True, "blackbars_mode": "Letterbox",
    "blackbars_threshold": 0.07, "blackbars_stable": 40,
    "blackbars_unknown": 700, "blackbars_inconsist": 12, "blackbars_border": 3,
    "top_leds": 30, "right_leds": 16, "bottom_leds": 8, "left_leds": 15,
    "top_enabled": True, "right_enabled": True, "bottom_enabled": True,
    "left_enabled": False,
    "top_inv": True, "right_inv": False, "bottom_inv": True, "left_inv": False,
    "top_color": [1, 2, 3], "right_color": [4, 5, 6],
    "bottom_color": [7, 8, 9], "left_color": [10, 11, 12],
}


class MainTabBehaviour(unittest.TestCase):
    def setUp(self):
        self.tab = MainTab()

    def shown(self, widget):
        return widget.isVisibleTo(self.tab)

    def test_config_roundtrip(self):
        self.tab.apply_config(SAMPLE)
        cfg = self.tab.get_config()
        for key, value in SAMPLE.items():
            got = cfg[key]
            if isinstance(value, float):
                self.assertAlmostEqual(got, value, delta=0.051, msg=key)
            else:
                self.assertEqual(got, value, key)

    def test_every_control_is_on_screen(self):
        self.tab.sw_blackbars.setChecked(True)
        names = (
            "slider_fps slider_brightness slider_brightness_gain slider_sat_gain "
            "slider_smoothing slider_gamma slider_temp slider_red slider_green "
            "slider_blue slider_blur slider_bb_threshold slider_bb_stable "
            "slider_bb_unknown slider_bb_inconsist slider_bb_border cmb_bb_mode "
            "sw_blackbars cmb_monitor cmb_resolution spin_reg_x spin_reg_y "
            "spin_reg_w spin_reg_h btn_select_zone btn_adjust_zone "
            "btn_start_stop preview lbl_region"
        ).split()
        for name in names:
            self.assertTrue(self.shown(getattr(self.tab, name)), name)
        for side in ("top", "right", "bottom", "left"):
            ctrl = getattr(self.tab, f"ctrl_{side}")
            inv = getattr(self.tab, f"inv_{side}")
            for widget in (ctrl.chk, ctrl.spin, inv.btn, inv.lbl_state):
                self.assertTrue(self.shown(widget), side)
            self.assertFalse(self.shown(ctrl.btn_color), side)

    def test_colorfull_mode(self):
        self.tab.set_colorfull_mode()
        self.assertFalse(self.tab.slider_fps.isEnabled())
        self.assertFalse(self.tab.cmb_monitor.isEnabled())
        self.assertFalse(self.shown(self.tab.sw_blackbars))
        for side in ("top", "right", "bottom", "left"):
            self.assertTrue(self.shown(getattr(self.tab, f"ctrl_{side}").btn_color))
            self.assertFalse(self.shown(getattr(self.tab, f"inv_{side}").btn))
        self.assertIn("Color Full", self.tab.btn_start_stop.text())
        self.tab.set_ambilight_mode()
        self.assertTrue(self.tab.slider_fps.isEnabled())
        self.assertTrue(self.tab.cmb_monitor.isEnabled())
        self.assertTrue(self.shown(self.tab.sw_blackbars))

    def test_start_stop_label_follows_motor(self):
        self.tab.set_running(True, "ambilight")
        self.assertIn("Detener Ambilight", self.tab.btn_start_stop.text())
        self.tab.set_running(False, None)
        self.assertIn("Iniciar Ambilight", self.tab.btn_start_stop.text())


class NewDesign(unittest.TestCase):
    def test_side_controls_live_around_the_screen(self):
        tab = MainTab()
        tab.resize(1450, 800)
        for side in ("top", "right", "bottom", "left"):
            ctrl = getattr(tab, f"ctrl_{side}")
            self.assertTrue(tab.preview.isAncestorOf(ctrl.spin), side)

    def test_preview_repaints_only_on_the_timer_while_running(self):
        tab = MainTab()
        preview = tab.preview
        preview.resize(800, 500)
        preview.grab()
        preview.set_active_mode(True)
        before = preview.renders
        preview.update_preview({"top": [(255, 0, 0)] * 32})
        preview.grab()
        self.assertEqual(preview.renders, before)
        preview._flush_if_dirty()
        preview.grab()
        self.assertEqual(preview.renders, before + 1)
        preview.set_active_mode(False)

    def test_preview_skips_redraw_when_colours_do_not_change(self):
        tab = MainTab()
        preview = tab.preview
        preview.resize(800, 500)
        colors = {"top": [(255, 0, 0)] * 32}
        preview.update_preview(colors)
        preview.grab()
        before = preview.renders
        preview.update_preview(dict(colors))
        preview.grab()
        self.assertEqual(preview.renders, before)

    def test_area_below_the_screen_follows_the_colours(self):
        """Con Abajo apagado, la franja del panel inferior también se anima."""
        tab = MainTab()
        preview = tab.preview
        preview.resize(880, 570)
        preview.set_led_counts(32, 17, 0, 17)

        def floor(rgb):
            preview.update_preview({"top": [rgb] * 32, "right": [rgb] * 17,
                                    "left": [rgb] * 17, "bottom": []})
            image = preview.grab().toImage()
            # A ambos lados del panel de Abajo, dentro del mueble
            y = image.height() - 30
            return [image.pixelColor(x, y) for x in (200, image.width() - 200)]

        for red, blue in zip(floor((255, 0, 0)), floor((0, 0, 255))):
            self.assertGreater(red.red() - blue.red(), 12)
            self.assertGreater(blue.blue() - red.blue(), 12)

    def test_fixed_layers_are_built_once(self):
        tab = MainTab()
        preview = tab.preview
        preview.resize(800, 500)
        preview.update_preview({"top": [(255, 0, 0)] * 32})
        preview.grab()
        built, drawn = preview.layer_builds, preview.renders
        preview.update_preview({"top": [(0, 255, 0)] * 32})
        preview.grab()
        self.assertEqual((preview.layer_builds, preview.renders), (built, drawn + 1))
        preview.set_led_counts(30, 17, 0, 17)
        preview.grab()
        self.assertEqual(preview.layer_builds, built + 1)

    def test_logs_are_readable(self):
        from ui.styles import APP_STYLE
        from ui.tab_logs import LogsTab
        APP.setStyleSheet(APP_STYLE)
        try:
            logs = LogsTab()
            logs.text.ensurePolished()
            self.assertEqual(logs.text.font().pixelSize(), 13)
            self.assertEqual(logs.text.lineWrapMode(), logs.text.LineWrapMode.WidgetWidth)
        finally:
            APP.setStyleSheet("")

    def test_profile_summary(self):
        _util.use_temp_app_root()
        from core.profiles import save_profile
        from ui.tab_profiles import ProfilesTab
        save_profile("Cine", SAMPLE)
        tab = ProfilesTab()
        tab.refresh_profiles(["Cine"], "Cine")
        self.assertEqual(tab.lbl_summary_name.text(), "Cine")
        self.assertEqual(tab.summary["fps_target"].text(), "20 FPS")
        self.assertEqual(tab.summary["left"].text(), "Apagado")


class Typography(unittest.TestCase):
    def test_interface_uses_the_bundled_font(self):
        from PyQt6.QtGui import QFontInfo
        from PyQt6.QtWidgets import QLabel, QPushButton
        from ui.styles import apply_theme
        apply_theme(APP)
        tab = MainTab()
        tab.ensurePolished()
        for widget in (tab.findChildren(QLabel) + tab.findChildren(QPushButton)):
            widget.ensurePolished()
            self.assertEqual(QFontInfo(widget.font()).family(), "Noto Sans",
                             widget.objectName() or widget.text())

    def test_led_total_keeps_its_font(self):
        from ui.preview_widget import CHIP_FONT
        self.assertEqual(CHIP_FONT, "Segoe UI")


class WindowChrome(unittest.TestCase):
    """Ventana completa, sin abrir la tira ni arrancar el motor."""

    @classmethod
    def setUpClass(cls):
        _util.use_temp_app_root()
        from unittest import mock
        import ui.main_window as mw
        from ui.styles import apply_theme
        apply_theme(APP)
        with mock.patch.object(mw.MainWindow, "_first_scan"), \
                mock.patch.object(mw.MainWindow, "_try_autostart"):
            cls.win = mw.MainWindow()
        cls.win.tray.hide()
        cls.win.resize(1450, 860)
        cls.win.show()
        APP.processEvents()

    @classmethod
    def tearDownClass(cls):
        cls.win.hide()
        APP.setStyleSheet("")

    def test_drop_down_lists_show_every_option(self):
        tab = self.win.tab_main
        tab.sw_blackbars.setChecked(True)
        APP.processEvents()
        for combo in (tab.cmb_capture_mode, tab.cmb_resolution,
                      tab.cmb_bb_mode, self.win.cmb_device):
            combo.showPopup()
            APP.processEvents()
            view = combo.view()
            needed = sum(view.sizeHintForRow(i) for i in range(combo.count()))
            shown = view.viewport().height()
            combo.hidePopup()
            self.assertGreaterEqual(shown, needed, combo.currentText())

    def test_drop_down_lists_open_below_the_box(self):
        # La de la cabecera: hay sitio debajo en la pantalla de pruebas
        combo = self.win.tab_main.cmb_capture_mode
        combo.setCurrentIndex(combo.count() - 1)
        combo.showPopup()
        APP.processEvents()
        top = combo.view().window().geometry().top()
        combo.hidePopup()
        self.assertGreaterEqual(top, combo.mapToGlobal(combo.rect().bottomLeft()).y() - 1)
        self.assertFalse(APP.isEffectEnabled(Qt.UIEffect.UI_AnimateCombo))

    def test_header_boxes_are_uniform(self):
        boxes = (self.win.cmb_device, self.win.tab_main.cmb_capture_mode,
                 self.win.btn_app_status)
        for refresh in (self.win._update_profile_status_btn,
                        lambda: self.win._show_profile_error("x")):
            refresh()
            APP.processEvents()
            self.assertEqual({(b.height(), b.y()) for b in boxes},
                             {(36, boxes[0].y())})

    def test_window_buttons_look_native(self):
        bar = self.win.title_bar
        buttons = (bar.btn_min, bar.btn_max, bar.btn_close)
        for button in buttons:
            self.assertEqual((button.width(), button.height()), (46, 32))
            button.ensurePolished()
            self.assertIn("Segoe", button.font().family())
        corner = bar.btn_close.mapTo(self.win, bar.btn_close.rect().topRight())
        self.assertEqual((corner.x(), corner.y()), (self.win.width() - 2, 1))


class Dialogs(unittest.TestCase):
    """Ventanas emergentes propias: sin marco de Windows y en español."""

    def answer(self, button, text=None):
        def act():
            dlg = APP.activeModalWidget()
            self.seen = dlg
            if text is not None:
                dlg.edit.setText(text)
            getattr(dlg, button).click()
        QTimer.singleShot(0, act)

    def test_ask_text(self):
        from ui.dialogs import ask_text
        self.answer("btn_ok", "Cine")
        self.assertEqual(ask_text(None, "Guardar perfil", "Nombre:", "x"), ("Cine", True))
        self.assertTrue(self.seen.windowFlags() & Qt.WindowType.FramelessWindowHint)
        self.assertEqual(self.seen.btn_cancel.text(), "Cancelar")
        self.answer("btn_cancel", "Cine")
        self.assertFalse(ask_text(None, "Guardar perfil", "Nombre:")[1])

    def test_confirm_and_inform(self):
        from ui.dialogs import confirm, inform
        self.answer("btn_ok")
        self.assertTrue(confirm(None, "Borrar", "¿Seguro?"))
        self.answer("btn_close")
        self.assertFalse(confirm(None, "Borrar", "¿Seguro?"))
        self.answer("btn_ok")
        inform(None, "Aviso", "Nada que cargar.")
        self.assertIsNone(self.seen.btn_cancel)


if __name__ == "__main__":
    unittest.main()
