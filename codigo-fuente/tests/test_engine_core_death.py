"""Si el proceso motor muere, la UI debe enterarse (antes seguía "en marcha")."""
import os
import time
import unittest

from tests._util import no_device, use_temp_app_root

TMP = use_temp_app_root()
from core.engine import AmbilightEngine  # noqa: E402
from core.device import DeviceManager  # noqa: E402


class CoreDeath(unittest.TestCase):
    def test_muerte_del_core_se_detecta(self):
        logs, status, died = [], [], []
        eng = AmbilightEngine(DeviceManager(lambda m, l="INFO": None),
                              log_callback=lambda m, l="INFO": logs.append((l, m)),
                              status_callback=status.append)
        eng.core_died_cb = lambda was, mode: died.append((was, mode))
        eng.config.test_pattern = True          # sin captura de pantalla
        eng.config.brightness = 0.05
        try:
            with no_device():
                eng.start()
            self.assertTrue(eng.is_running)
            time.sleep(1.5)
            reader = eng._state_reader
            eng._process.kill()
            t0 = time.time()
            while time.time() - t0 < 3 and eng.is_running:
                time.sleep(0.05)
            self.assertFalse(eng.is_running, "la UI sigue creyendo que el motor está en marcha")
            self.assertEqual(died, [(True, "ambilight")])
            self.assertEqual(status[-1], False)
            self.assertTrue(any(l == "ERROR" and "motor" in m.lower() for l, m in logs), logs)
            reader.join(2)
            self.assertFalse(reader.is_alive(), "el hilo lector sigue girando")
            with no_device():
                eng.start()                      # se puede volver a arrancar
            self.assertTrue(eng.is_running and eng._process.is_alive())
        finally:
            eng.shutdown()


if __name__ == "__main__":
    unittest.main()
