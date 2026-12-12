"""Envoltorio del núcleo Rust (core/rust_core.py) y selección de núcleo en engine.py."""
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from tests._util import no_device, use_temp_app_root

TMP = use_temp_app_root()
from core import rust_core  # noqa: E402
from core.device import DeviceManager  # noqa: E402
from core.engine import AmbilightEngine  # noqa: E402

FAKE = str(Path(__file__).resolve().parent / "_fake_core.py")
REAL_EXE = rust_core.find_core_exe()   # None si no se ha compilado core-rs


def fake_core():
    return rust_core.RustCore(sys.executable, name="fake", args=("-I", FAKE))


def drain(conn, until_eof=False, timeout=5.0):
    """Lee mensajes hasta que no haya más (o hasta EOF)."""
    msgs, t0 = [], time.time()
    while time.time() - t0 < timeout:
        if not conn.poll(0.3):
            if not until_eof:
                break
            continue
        try:
            msgs.append(conn.recv())
        except EOFError:
            msgs.append("EOF")
            break
    return msgs


class Seleccion(unittest.TestCase):
    def test_ruta_exe_por_variable(self):
        with mock.patch.dict(os.environ, {"AMBILIGHT_CORE_EXE": sys.executable}):
            self.assertEqual(rust_core.find_core_exe(), Path(sys.executable))
        with mock.patch.dict(os.environ, {"AMBILIGHT_CORE_EXE": str(TMP / "no_existe.exe")}):
            self.assertIsNone(rust_core.find_core_exe())

    def test_sin_exe_da_error_y_no_arranca(self):
        logs = []
        eng = AmbilightEngine(DeviceManager(lambda m, l="INFO": None),
                              log_callback=lambda m, l="INFO": logs.append((l, m)))
        with mock.patch.dict(os.environ, {"AMBILIGHT_CORE_EXE": str(TMP / "no_existe.exe")}):
            eng.start()
        self.assertFalse(eng.is_running)
        self.assertIsNone(eng._process)
        self.assertTrue(any(l == "ERROR" and "ambilight-control.exe" in m for l, m in logs), logs)


class Envoltorio(unittest.TestCase):
    def test_start_stop_quit(self):
        core = fake_core()
        try:
            self.assertTrue(core.is_alive())
            self.assertIsInstance(core.pid, int)
            self.assertIsNone(core.exitcode)
            self.assertEqual(drain(core.state_conn), [("log", ["fake listo", "INFO"])])
            core.cmd_conn.send(("start", {"mode": "colorfull"}))
            self.assertEqual(drain(core.state_conn), [
                ("status", True),
                ("log", ["start modo=colorfull", "INFO"]),
                ("device", [True, "SK0204", "COM9"]),
                ("preview", {"top": [[1, 2, 3]], "right": [], "bottom": [], "left": []}),
                ("fps", 20.0),
            ])
            core.cmd_conn.send(("stop", None))
            self.assertEqual(drain(core.state_conn), [("status", False)])
            core.cmd_conn.send(("quit", None))
            self.assertEqual(drain(core.state_conn, until_eof=True),
                             [("log", ["adios", "INFO"]), "EOF"])
            core.join(5)
            self.assertFalse(core.is_alive())
            self.assertEqual(core.exitcode, 0)
        finally:
            core.kill()
            core.state_conn.close()

    def test_eof_al_matar_el_hijo(self):
        core = fake_core()
        try:
            drain(core.state_conn)
            core.kill()
            msgs = drain(core.state_conn, until_eof=True)
            self.assertEqual(msgs[-1], "EOF")
            # EOF pegajoso
            self.assertTrue(core.state_conn.poll(0))
            with self.assertRaises(EOFError):
                core.state_conn.recv()
            core.join(5)
            self.assertFalse(core.is_alive())
            with self.assertRaises(OSError):
                for _ in range(50):          # el SO puede tardar en notar la rotura
                    core.cmd_conn.send(("config", {"x": 1}))
                    time.sleep(0.02)
        finally:
            core.state_conn.close()
        with self.assertRaises(OSError):     # poll tras close()
            core.state_conn.poll(0)

    def test_cerrar_cmd_equivale_a_eof_en_stdin(self):
        core = fake_core()
        try:
            drain(core.state_conn)
            core.cmd_conn.close()
            self.assertEqual(drain(core.state_conn, until_eof=True),
                             [("log", ["eof", "INFO"]), "EOF"])
            core.join(5)
            self.assertEqual(core.exitcode, 0)
            with self.assertRaises(OSError):
                core.cmd_conn.send(("stop", None))
        finally:
            core.kill()
            core.state_conn.close()

    def test_terminate(self):
        core = fake_core()
        try:
            core.terminate()
            core.join(5)
            self.assertFalse(core.is_alive())
            self.assertIsNotNone(core.exitcode)
        finally:
            core.state_conn.close()


@unittest.skipIf(REAL_EXE is None, "core-rs sin compilar (cargo build --release)")
class ExeReal(unittest.TestCase):
    """Usa el exe Rust real (sin captura: colorfull y patrón de prueba)."""

    def _wait(self, core, pred, timeout=8.0):
        msgs, t0 = [], time.time()
        while time.time() - t0 < timeout:
            if core.state_conn.poll(0.2):
                try:
                    m = core.state_conn.recv()
                except EOFError:
                    msgs.append("EOF")
                    break
                msgs.append(m)
                if pred(msgs):
                    break
        return msgs

    def test_colorfull_y_quit(self):
        core = rust_core.RustCore(REAL_EXE)
        try:
            cfg = {"mode": "colorfull", "fps_target": 15, "right_leds": 2, "top_leds": 3,
                   "left_leds": 2, "bottom_leds": 0, "right_enabled": True, "top_enabled": True,
                   "left_enabled": True, "bottom_enabled": False, "brightness": 0.05,
                   "saturation": 1.0, "right_color": [255, 0, 128], "top_color": [255, 0, 128],
                   "left_color": [255, 0, 128], "bottom_color": [255, 0, 128]}
            core.cmd_conn.send(("start", cfg))
            msgs = self._wait(core, lambda m: ("status", True) in m)
            self.assertIn(("status", True), msgs)
            self.assertTrue(any(k == "log" and "color full" in p[0] for k, p in
                                (x for x in msgs if x != "EOF")), msgs)
            core.cmd_conn.send(("stop", None))
            msgs = self._wait(core, lambda m: ("status", False) in m)
            self.assertIn(("status", False), msgs)
            core.cmd_conn.send(("quit", None))
            msgs = self._wait(core, lambda m: "EOF" in m)
            self.assertEqual(msgs[-1], "EOF")
            core.join(5)
            self.assertEqual(core.exitcode, 0)
        finally:
            core.kill()
            core.state_conn.close()

    def test_eof_stdin_apaga_y_sale(self):
        core = rust_core.RustCore(REAL_EXE)
        try:
            core.cmd_conn.close()
            core.join(8)
            self.assertFalse(core.is_alive())
            self.assertEqual(core.exitcode, 0)
        finally:
            core.kill()
            core.state_conn.close()

    def test_engine_con_rust_patron_de_prueba_y_muerte(self):
        logs, previews, died, status = [], [], [], []
        eng = AmbilightEngine(DeviceManager(lambda m, l="INFO": None),
                              log_callback=lambda m, l="INFO": logs.append((l, m)),
                              preview_callback=None,
                              preview_colors_callback=lambda c, _x=None: previews.append(c),
                              status_callback=status.append)
        eng.core_died_cb = lambda was, mode: died.append((was, mode))
        eng.config.test_pattern = True
        eng.config.brightness = 0.05
        eng.config.window_hidden = False
        try:
            with no_device():
                eng.start()
            self.assertTrue(eng.is_running)
            self.assertIsInstance(eng._process, rust_core.RustCore)
            t0 = time.time()
            while time.time() - t0 < 6 and not previews:
                time.sleep(0.05)
            self.assertTrue(previews, f"sin preview: {logs}")
            p = previews[0]
            self.assertEqual(set(p), {"top", "right", "bottom", "left"})
            self.assertEqual(len(p["top"]), eng.config.top_leds)
            self.assertEqual(p["top"][0], [255, 0, 0])
            eng._process.kill()
            t0 = time.time()
            while time.time() - t0 < 3 and eng.is_running:
                time.sleep(0.05)
            self.assertFalse(eng.is_running)
            self.assertEqual(died, [(True, "ambilight")])
        finally:
            eng.shutdown()


if __name__ == "__main__":
    unittest.main()
