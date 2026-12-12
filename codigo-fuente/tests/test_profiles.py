"""Perfiles editados a mano con valores inválidos no deben impedir arrancar."""
import json
import unittest

from tests._util import use_temp_app_root

TMP = use_temp_app_root()
from core import profiles  # noqa: E402

NUMERIC = ("brightness_gain", "saturation_gain", "gamma", "color_temp", "red_gain",
           "green_gain", "blue_gain", "blur", "blackbars_threshold", "blackbars_stable",
           "blackbars_unknown", "blackbars_inconsist", "blackbars_border",
           "brightness", "saturation", "smoothing", "fps_target", "top_leds")


class NormalizeConfig(unittest.TestCase):
    def test_valores_invalidos_vuelven_al_predeterminado(self):
        base = profiles._default_profile_config()
        for bad in (None, "abc", [], {}):
            raw = {k: bad for k in NUMERIC}
            out = profiles._normalize_config(raw)
            for k in NUMERIC:
                self.assertEqual(out[k], base[k], f"{k}={bad!r}")
                self.assertIsInstance(out[k], (int, float))

    def test_color_invalido_vuelve_al_predeterminado(self):
        base = profiles._default_profile_config()
        for bad in (None, "x", [1, 2], [1, "a", 3], 7):
            out = profiles._normalize_config({"top_color": bad})
            self.assertEqual(out["top_color"], base["top_color"], repr(bad))

    def test_valores_validos_se_conservan(self):
        raw = {"gamma": 1.7, "color_temp": 5000, "blur": "0.4", "blackbars_stable": 12,
               "top_color": [1, 2, 3], "brightness_gain": 2}
        out = profiles._normalize_config(raw)
        self.assertEqual(out["gamma"], 1.7)
        self.assertEqual(out["color_temp"], 5000)
        self.assertEqual(out["blur"], 0.4)
        self.assertEqual(out["blackbars_stable"], 12)
        self.assertEqual(out["top_color"], [1, 2, 3])
        self.assertEqual(out["brightness_gain"], 2.0)

    def test_perfil_real_no_cambia_al_normalizar(self):
        cfg = profiles._default_profile_config()
        cfg.update(gamma=1.4, smoothing=0.3, fps_target=20, capture_mode="dxgi",
                   region={"left": 0, "top": 0, "width": 1920, "height": 1080})
        self.assertEqual(profiles._normalize_config(cfg), cfg)

    def test_archivo_con_basura_se_carga_saneado(self):
        doc = {"format": "ambilight_profile", "name": "Roto",
               "config": {"gamma": None, "blur": "mucho", "top_color": None}}
        (profiles.profiles_dir() / "Roto.ambilight.json").write_text(json.dumps(doc), encoding="utf-8")
        cfg = profiles.load_profile("Roto")
        float(cfg["gamma"]); float(cfg["blur"]); tuple(cfg["top_color"])


if __name__ == "__main__":
    unittest.main()
