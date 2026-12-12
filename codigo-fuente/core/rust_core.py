"""
core/rust_core.py
Puente hacia el nucleo Rust (core-rs / core-ambilight.exe).

Lanza el exe con subprocess (stdin/stdout por pipes, sin consola, sin shell) y
lo envuelve con una interfaz de proceso (is_alive/pid/join/terminate/exitcode)
y de conexión (send/recv/poll/close) que usan ``StateReader`` y
``_on_core_exit`` en engine.py.

Protocolo: JSON Lines (ver core-rs/PROTOCOLO.md).
  UI -> nucleo : {"cmd": "<start|stop|config|colorfull|quit>", "payload": ...}
  nucleo -> UI : {"msg": "<log|status|fps|preview|device>", "payload": ...}

Ruta del exe: AMBILIGHT_CORE_EXE (opcional); si no, junto al exe de la app
(build congelado: motor\ambilight-control.exe) o core-rs/target/release (desarrollo).
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional

CORE_EXE_NAME = "core-ambilight.exe"        # nombre del binario de cargo (desarrollo)
PACKAGED_CORE_DIR = "motor"                  # subcarpeta junto al exe de la UI (empaquetado)
PACKAGED_CORE_EXE_NAME = "ambilight-control.exe"  # mismo nombre que la UI: agrupa en el Administrador de tareas
_CREATE_NO_WINDOW = 0x08000000
_EOF = object()          # centinela: stdout del hijo cerrado


# ─── Localización del motor ─────────────────────────────────────────────────────

def find_core_exe() -> Optional[Path]:
    """Ruta del exe Rust, o None si no existe."""
    env = os.environ.get("AMBILIGHT_CORE_EXE", "").strip()
    if env:
        p = Path(env)
        return p if p.is_file() else None
    if getattr(sys, "frozen", False):
        p = Path(sys.executable).resolve().parent / PACKAGED_CORE_DIR / PACKAGED_CORE_EXE_NAME
        return p if p.is_file() else None
    # <proyecto>/core-rs/target/release/core-ambilight.exe
    project = Path(__file__).resolve().parents[2]
    p = project / "core-rs" / "target" / "release" / CORE_EXE_NAME
    return p if p.is_file() else None


# ─── Envoltorio de proceso + tuberías ─────────────────────────────────────────

class RustCore:
    """Proceso Rust + sus dos 'conexiones' (cmd/state). Ver ``cmd_conn``/``state_conn``."""

    def __init__(self, exe: str | os.PathLike, name: str = "core-ambilight",
                 args: tuple = ()):
        self.name = name
        flags = _CREATE_NO_WINDOW if sys.platform == "win32" else 0
        self._popen = subprocess.Popen(
            [str(exe), *args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            shell=False,
            bufsize=0,
        )
        self._q: "queue.Queue" = queue.Queue()
        self._eof = False
        self._closed_state = False
        self._closed_cmd = False
        self._send_lock = threading.Lock()
        self._reader = threading.Thread(
            target=self._read_loop, name="RustCoreStdout", daemon=True)
        self._reader.start()
        self.cmd_conn = _CmdConn(self)
        self.state_conn = _StateConn(self)

    # -- interfaz tipo mp.Process --------------------------------------------

    @property
    def pid(self) -> Optional[int]:
        return self._popen.pid

    @property
    def exitcode(self) -> Optional[int]:
        return self._popen.poll()

    def is_alive(self) -> bool:
        return self._popen.poll() is None

    def join(self, timeout: Optional[float] = None) -> None:
        try:
            self._popen.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            pass

    def terminate(self) -> None:
        try:
            self._popen.terminate()
        except OSError:
            pass

    def kill(self) -> None:
        try:
            self._popen.kill()
        except OSError:
            pass

    # -- lectura de stdout ---------------------------------------------------

    def _read_loop(self) -> None:
        out = self._popen.stdout
        try:
            while True:
                line = out.readline()
                if not line:
                    break
                try:
                    obj = json.loads(line)
                    self._q.put((obj["msg"], obj.get("payload")))
                except (ValueError, KeyError, TypeError):
                    continue          # línea corrupta: se ignora
        except (OSError, ValueError):
            pass
        finally:
            # stdout cerrado = el hijo terminó: liberar ambos extremos aquí.
            for f in (self._popen.stdout, self._popen.stdin):
                try:
                    f.close()
                except Exception:
                    pass
            self._q.put(_EOF)

    def _close_stdin(self) -> None:
        try:
            self._popen.stdin.close()
        except Exception:
            pass


class _CmdConn:
    """Lado UI->núcleo: imita ``Connection.send``/``close``."""

    def __init__(self, core: RustCore):
        self._c = core

    def send(self, obj) -> None:
        cmd, payload = obj
        if self._c._closed_cmd:
            raise OSError("tubería de comandos cerrada")
        line = (json.dumps({"cmd": cmd, "payload": payload},
                           separators=(",", ":")) + "\n").encode("utf-8")
        with self._c._send_lock:
            try:
                self._c._popen.stdin.write(line)
                self._c._popen.stdin.flush()
            except (OSError, ValueError) as e:       # BrokenPipe, handle cerrado
                raise OSError(f"el núcleo Rust no responde: {e}") from e

    def close(self) -> None:
        if self._c._closed_cmd:
            return
        self._c._closed_cmd = True
        self._c._close_stdin()      # EOF en stdin: el núcleo apaga la tira y sale


class _StateConn:
    """Lado núcleo->UI: imita ``Connection.poll``/``recv``/``close``."""

    def __init__(self, core: RustCore):
        self._c = core
        self._pending = None

    def poll(self, timeout: float = 0.0) -> bool:
        if self._c._closed_state:
            raise OSError("tubería de estado cerrada")
        if self._pending is not None or self._c._eof:
            return True
        try:
            self._pending = self._c._q.get(timeout=max(0.0, timeout)) \
                if timeout else self._c._q.get_nowait()
        except queue.Empty:
            return False
        return True

    def recv(self):
        if self._c._closed_state:
            raise OSError("tubería de estado cerrada")
        item, self._pending = self._pending, None
        if item is None:
            if self._c._eof:
                raise EOFError
            item = self._c._q.get()
        if item is _EOF:
            self._c._eof = True       # pegajoso: todo recv/poll posterior da EOF
            raise EOFError
        return item

    def close(self) -> None:
        self._c._closed_state = True   # el hilo lector cierra stdout al llegar a EOF
