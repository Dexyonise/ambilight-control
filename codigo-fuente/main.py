"""
main.py
Punto de entrada de Ambilight Control.
"""

import logging
import sys
import os

if not getattr(sys, "frozen", False):
    sys.path.insert(0, os.path.dirname(__file__))

# Configuración de logging: INFO en consola (no DEBUG).
# Con nivel DEBUG, comtypes loggea cada Release() de COM → miles de strings
# por segundo que Python tiene que formatear aunque nadie los lea → CPU pura.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(message)s",
    datefmt="%H:%M:%S",
    handlers=[logging.StreamHandler(sys.stdout)],
)
# Silenciar librerías externas que son muy verbosas en DEBUG
logging.getLogger("comtypes").setLevel(logging.WARNING)
logging.getLogger("dxcam").setLevel(logging.WARNING)



def _set_process_name(name: str):
    """Nombre visible del proceso (Task Manager / top). Best-effort."""
    try:
        import setproctitle
        setproctitle.setproctitle(name)
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleTitleW(name)
        except Exception:
            pass


def main():
    # Qt y el log en disco se cargan aquí y no al importar el módulo: el
    # proceso motor re-ejecuta el nivel superior de main.py (spawn) y cargaba
    # Qt6Core/Gui/Widgets sin usarlas, además de abrir otra vez el log.
    from core import log_file
    log_file.install()
    try:
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtCore import Qt
        from PyQt6.QtGui import QIcon
    except ImportError:
        print("ERROR: PyQt6 no está instalado.")
        print("    pip install -r requirements.txt")
        sys.exit(1)

    _set_process_name("ambilight-control")

    # Familia de procesos en el Administrador de tareas (UI = raíz del grupo)
    if sys.platform == "win32":
        try:
            from core.win_process_group import set_app_user_model_id, ensure_job
            set_app_user_model_id()
            ensure_job()
        except Exception:
            pass

    # ── Una sola instancia ────────────────────────────────────────────────
    # Evita varios procesos si el usuario abre el acceso directo dos veces
    # o si Windows y el acceso directo arrancan a la vez.
    from PyQt6.QtCore import QSharedMemory
    _single = QSharedMemory("AmbilightControl_SingleInstance_v1")
    if not _single.create(1):
        # Ya hay una instancia: intentar mostrar su ventana y salir
        try:
            from PyQt6.QtWidgets import QMessageBox
            # Sin QApplication aún no se puede mostrar QMessageBox bien;
            # solo salimos limpiamente.
            print("Ambilight Control ya está en ejecución.")
        except Exception:
            pass
        sys.exit(0)

    # ── Política DPI ──────────────────────────────────────────────────────
    # Round: la ventana queda en coordenadas enteras de píxel.
    # DWM no necesita hacer interpolación → 0% GPU extra por escala fraccionaria.
    # NO usamos AA_UseSoftwareOpenGL: ese atributo mueve el trabajo de la GPU
    # a la CPU (raster software), lo que aumenta el CPU sin reducir el GPU neto.
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.Round
    )

    app = QApplication(sys.argv)
    app._single_instance_guard = _single  # mantener el lock vivo
    app.setApplicationName("Ambilight Control")
    app.setOrganizationName("Ambilight")
    app.setQuitOnLastWindowClosed(False)

    from core.app_paths import assets_dir
    _assets = assets_dir()
    _icon = None
    for _name in ("icon.ico", "icon.png", "icon.jpg"):
        _cand = _assets / _name
        if _cand.exists():
            _icon = _cand
            break
    if _icon is not None:
        app.setWindowIcon(QIcon(str(_icon)))

    from ui.styles import apply_theme
    apply_theme(app)

    from ui.main_window import MainWindow

    # --autostart: inicio con Windows → bandeja, perfil activo, motor ON
    autostart = (
        "--autostart" in sys.argv
        or os.environ.get("AMBILIGHT_AUTOSTART", "").strip() in ("1", "true", "yes")
    )
    # AMBILIGHT_SHOW=0 también oculta la ventana (compatibilidad)
    show_window = (not autostart) and (os.environ.get("AMBILIGHT_SHOW", "1") == "1")

    window = MainWindow(autostart=autostart)

    if show_window:
        window.show()
    else:
        # Solo bandeja; sin popup molesto al arrancar con el sistema
        window.start_hidden()
        try:
            window.tray.show()
        except Exception:
            pass

    sys.exit(app.exec())


if __name__ == "__main__":
    # El motor es core-ambilight.exe (Rust): este proceso solo ejecuta la UI.
    main()
