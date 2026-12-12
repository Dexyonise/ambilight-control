"""
Genera el fixture de equivalencia del detector de juegos (fase 3) Rust <-> Python
en core-rs/tests/fixtures/ usando el codigo Python REAL (codigo-fuente/core):
GameDetector + HybridSwitch + ScreenCapture._update_backend.

Uso:
    python core-rs/tools/gen_detector_fixtures.py [--tmp DIR] [--check <salida_rust.json>]

Salida (determinista, semilla fija):
    detector_replay_input.json     secuencia de "mundos" (ventanas, procesos, modulos,
                                   reglas, tiempo) que se alimenta a ambos lados
    detector_replay_expected.json  decisiones/logs/veredictos de Python por paso

`--check` compara una salida de `core-ambilight --replay-detector` con la esperada.
`--tmp` = carpeta para el game_rules.json temporal del Python (por defecto, la
temporal del sistema; el script solo escribe ahi y la borra al terminar).
"""
import json
import os
import random
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PROJ = os.path.dirname(os.path.dirname(HERE))
FIX = os.path.join(os.path.dirname(HERE), "tests", "fixtures")
sys.path.insert(0, os.path.join(PROJ, "codigo-fuente"))
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

REGION = {"left": 0, "top": 0, "width": 1920, "height": 1080}

# ------------------------------------------------------------------ escenarios


def proc(path, ctime, h_ok=True, mods=None, age=500.0):
    return {"path": path, "ctime": ctime, "h_ok": h_ok, "mods": mods, "age": age}


BASE_MODS = ["ntdll.dll", "kernel32.dll", "user32.dll"]
GFX = BASE_MODS + ["d3d11.dll", "dxgi.dll"]
RULES_T = {"_info": "x", "exclude": ["LosslessScaling.exe"], "include": []}


def rules(mtime, **kw):
    d = dict(RULES_T)
    d.update(kw)
    return {"mtime": mtime, "text": json.dumps(d)}


class Timeline:
    """Constructor de pasos con estado persistente (como el 'mundo' real)."""

    def __init__(self, t0=1000.0):
        self.t = t0
        self.steps = []

    def step(self, dt=1.0, **kw):
        self.t = round(self.t + dt, 3)
        s = {"t": self.t, "region": REGION, "fg": 0, "center": 0, "fg_pid": 0,
             "windows": [], "procs": {}, "iconic": [], "covers": [], "nqs": 0}
        s.update(kw)
        self.steps.append(s)
        return s

    def hold(self, n, dt=1.0, **kw):
        for _ in range(n):
            self.step(dt, **kw)


def hand_written():
    tl = Timeline()
    EXPL = proc(r"C:\Windows\explorer.exe", 101)
    CHROME = proc(r"C:\Program Files\Google\Chrome\Application\chrome.exe", 102, mods=GFX)
    NOTE = proc(r"C:\Windows\System32\notepad.exe", 103, mods=BASE_MODS)
    LOSS = proc(r"C:\Program Files\Lossless Scaling\LosslessScaling.exe", 104, h_ok=False)
    LOSS2 = proc(r"D:\Apps\LosslessScaling.exe", 105, h_ok=False)
    desk = {"1": EXPL, "2": CHROME, "3": NOTE}
    dwin = [[11, 1], [21, 2], [31, 3]]
    # P1: escritorio (decision inicial inmediata a DXGI; reglas con plantilla)
    tl.step(rules=rules(1), store=[], procs=desk, windows=dwin, fg=31, center=31, fg_pid=3)
    tl.hold(8, procs=desk, windows=dwin, fg=31, center=31, fg_pid=3)
    # P2: juego en biblioteca de Steam, en primer plano
    G1 = proc(r"D:\Steam\steamapps\common\Foo\foo.exe", 201)
    p2 = dict(desk, **{"4": G1})
    w2 = dwin + [[41, 4], [42, 4]]
    tl.hold(1, procs=p2, windows=w2, fg=41, center=41, fg_pid=4)
    tl.hold(1, 0.5, procs=p2, windows=w2, fg=41, center=41, fg_pid=4)
    tl.hold(1, 1.4, procs=p2, windows=w2, fg=41, center=41, fg_pid=4)   # 2.9 s -> GDI
    tl.hold(10, procs=p2, windows=w2, fg=31, center=31, fg_pid=3)        # Alt-Tab: sigue siendo juego
    # P3: Lossless Scaling elevado + el juego (ignorados)
    p3 = dict(p2, **{"5": LOSS, "6": LOSS2})
    w3 = w2 + [[51, 5], [61, 6]]
    tl.hold(4, procs=p3, windows=w3, fg=51, center=51, fg_pid=5)
    # juego se cierra: DXGI tras 5 s (min. 8 s en GDI)
    tl.hold(3, 1.0, procs=dict(desk, **{"5": LOSS}), windows=dwin + [[51, 5]], fg=51, center=51, fg_pid=5)
    tl.hold(8, procs=dict(desk, **{"5": LOSS}), windows=dwin + [[51, 5]], fg=51, center=51, fg_pid=5)
    # P4: app 3D desconocida a pantalla completa en primer plano (heuristica) y Alt-Tab
    G2 = proc(r"E:\Juegos\Bar\bar.exe", 202, mods=GFX)
    p4 = dict(desk, **{"7": G2})
    w4 = dwin + [[71, 7]]
    tl.hold(5, procs=p4, windows=w4, fg=71, center=71, fg_pid=7, covers=[71])
    tl.hold(12, procs=p4, windows=w4, fg=31, center=31, fg_pid=3, covers=[71])
    tl.hold(12, procs=desk, windows=dwin, fg=31, center=31, fg_pid=3)
    # P5: proceso protegido (no inspeccionable) a pantalla completa en primer plano
    PROT = proc(r"E:\Juegos\Prot\prot.exe", 203, h_ok=False)
    p5 = dict(desk, **{"8": PROT})
    w5 = dwin + [[81, 8]]
    tl.hold(5, procs=p5, windows=w5, fg=81, center=81, fg_pid=8, covers=[81])
    tl.hold(12, procs=desk, windows=dwin, fg=31, center=31, fg_pid=3)
    # P6: navegador a pantalla completa con D3D11 (no es juego), minimizado, y D3D exclusivo
    tl.hold(5, procs=desk, windows=dwin, fg=21, center=21, fg_pid=2, covers=[21])
    tl.hold(5, procs=p4, windows=w4, fg=71, center=71, fg_pid=7, covers=[71], iconic=[71])
    tl.hold(5, procs=p4, windows=w4, fg=71, center=71, fg_pid=7, covers=[71], nqs=3)
    tl.hold(12, procs=desk, windows=dwin, fg=31, center=31, fg_pid=3)
    # centro del monitor capturado: ventana 3D que no esta en primer plano
    tl.hold(5, procs=p4, windows=w4, fg=31, center=71, fg_pid=3, covers=[71])
    tl.hold(12, procs=desk, windows=dwin, fg=31, center=31, fg_pid=3)
    # P7: reglas: JSON invalido (un solo aviso), incluir/excluir, objeto no valido
    tl.hold(6, procs=p4, windows=w4, fg=31, center=31, fg_pid=3, rules={"mtime": 2, "text": "{ esto no es json"})
    tl.hold(6, procs=p4, windows=w4, fg=31, center=31, fg_pid=3, rules={"mtime": 3, "text": '["x.exe"]'})
    tl.hold(8, procs=p4, windows=w4, fg=31, center=31, fg_pid=3,
            rules=rules(4, include=["NOTEPAD.exe", "\\steamapps\\"], exclude=["bar.exe", " ", "/escape/"]))
    tl.hold(14, procs=p4, windows=w4, fg=31, center=31, fg_pid=3, rules=rules(5, include=[], exclude=[]))
    # P8: reutilizacion de pid (ctime distinto) y proceso que desaparece
    A = proc(r"D:\Steam\steamapps\common\Baz\baz.exe", 301)
    B = proc(r"C:\Windows\System32\calc.exe", 302, mods=BASE_MODS)
    tl.hold(10, procs=dict(desk, **{"9": A}), windows=dwin + [[91, 9]], fg=91, center=91, fg_pid=9)
    tl.hold(10, procs=dict(desk, **{"9": B}), windows=dwin + [[91, 9]], fg=91, center=91, fg_pid=9)
    tl.hold(8, procs=desk, windows=dwin + [[91, 9]], fg=91, center=91, fg_pid=9)   # pid sin info (proceso muerto)
    # P9: GameConfigStore: cambia el registro; se aplica al refrescar (>=120 s)
    S = proc(r"C:\Games\Qux\qux.exe", 303, mods=BASE_MODS)
    ps = dict(desk, **{"10": S})
    ws = dwin + [[101, 10]]
    tl.hold(5, procs=ps, windows=ws, fg=101, center=101, fg_pid=10, store=[r"c:\games\qux\qux.exe"])
    tl.hold(3, 50.0, procs=ps, windows=ws, fg=101, center=101, fg_pid=10)
    tl.hold(3, 50.0, procs=ps, windows=ws, fg=101, center=101, fg_pid=10)
    tl.hold(10, procs=desk, windows=dwin, fg=31, center=31, fg_pid=3)
    # Un proceso nuevo con la ruta del store se detecta (store ya cargado)
    S2 = proc(r"C:\Games\Qux\qux.exe", 304, mods=BASE_MODS)
    tl.hold(8, procs=dict(desk, **{"10": S2}), windows=ws, fg=101, center=101, fg_pid=10)
    tl.hold(12, procs=desk, windows=dwin, fg=31, center=31, fg_pid=3)
    # P10: proceso joven que carga un SDK de juego mas tarde (re-escaneo cada 5 s)
    Y0 = proc(r"C:\Temp\yy.exe", 401, mods=BASE_MODS, age=3.0)
    Y1 = proc(r"C:\Temp\yy.exe", 401, mods=BASE_MODS + ["steam_api64.dll"], age=9.0)
    tl.hold(4, procs=dict(desk, **{"11": Y0}), windows=dwin + [[111, 11]], fg=31, center=31, fg_pid=3)
    tl.hold(12, procs=dict(desk, **{"11": Y1}), windows=dwin + [[111, 11]], fg=31, center=31, fg_pid=3)
    OLD = proc(r"C:\Temp\yy.exe", 402, mods=BASE_MODS + ["unityplayer.dll"], age=500.0)
    tl.hold(5, procs=dict(desk, **{"11": OLD}), windows=dwin + [[111, 11]], fg=31, center=31, fg_pid=3)
    tl.hold(12, procs=desk, windows=dwin, fg=31, center=31, fg_pid=3)
    # P11: dos juegos a la vez; el cierre de uno no vuelve a DXGI
    G3 = proc(r"D:\Steam\steamapps\common\Zed\zed.exe", 501)
    G4 = proc(r"D:\Epic Games\Alpha\alpha.exe", 502)
    pp = dict(desk, **{"12": G3, "13": G4})
    ww = dwin + [[121, 12], [131, 13]]
    tl.hold(5, procs=pp, windows=ww, fg=131, center=131, fg_pid=13)
    tl.hold(10, procs=dict(desk, **{"12": G3}), windows=dwin + [[121, 12]], fg=121, center=121, fg_pid=12)
    # P12: cambio de modo (reset): la decision inicial vuelve a ser inmediata
    s = tl.step(procs=desk, windows=dwin, fg=31, center=31, fg_pid=3)
    s["reset"] = True
    tl.hold(4, procs=desk, windows=dwin, fg=31, center=31, fg_pid=3)
    # sin region util / sin ventanas
    tl.hold(3, procs={}, windows=[], fg=0, center=0)
    return tl.steps


KINDS = [
    # (path, h_ok, mods, covers_prob, count)
    (r"C:\Windows\explorer.exe", True, BASE_MODS, 0.0),
    (r"C:\Program Files\Mozilla Firefox\firefox.exe", True, GFX, 0.5),
    (r"C:\Windows\System32\notepad.exe", True, BASE_MODS, 0.1),
    (r"C:\Program Files\Lossless Scaling\LosslessScaling.exe", False, None, 0.9),
    (r"D:\Steam\steamapps\common\R1\r1.exe", True, GFX, 0.8),
    (r"D:\Steam\steamapps\common\wallpaper_engine\we.exe", True, GFX, 0.5),
    (r"E:\Juegos\U1\u1.exe", True, BASE_MODS + ["unityplayer.dll"], 0.8),
    (r"E:\Juegos\T3\t3.exe", True, GFX, 0.8),
    (r"E:\Juegos\T4\t4.exe", True, GFX + ["vulkan-1.dll"], 0.8),
    (r"E:\Juegos\P1\p1.exe", False, None, 0.8),
    (r"C:\Games\Store\st.exe", True, BASE_MODS, 0.3),
    (r"C:\Users\x\AppData\Local\app\app.exe", True, BASE_MODS + ["d3d12.dll"], 0.6),
    ("", False, None, 0.0),                      # sin permiso (ruta desconocida)
    (r"D:\Epic Games\E1\e1.exe", True, BASE_MODS, 0.7),
    (r"C:\Windows\System32\Ñandú\ñ.exe", True, GFX, 0.7),   # nombre no ASCII
]
RULE_OPTS = [
    lambda m: rules(m),
    lambda m: rules(m, include=["t3.exe"]),
    lambda m: rules(m, exclude=["t4.exe", "\\steamapps\\common\\r1\\"]),
    lambda m: rules(m, include=["\\Juegos\\U1\\", "ñ.exe"], exclude=["firefox.exe"]),
    lambda m: {"mtime": m, "text": "{ roto"},
    lambda m: {"mtime": m, "text": "[1, 2]"},
    lambda m: {"mtime": m, "text": json.dumps({"exclude": "ab", "include": None})},
    lambda m: {"mtime": m, "text": json.dumps({"exclude": {"t3.exe": 1}, "include": [5, True]})},
]


def random_phase(seed, n, pid_base, t0, rule_base):
    rnd = random.Random(seed)
    npids = 9
    procs = {}
    for i in range(npids):
        pid = pid_base + i
        k = rnd.choice(range(len(KINDS)))
        procs[pid] = {"kind": k, "ctime": 10000 + pid * 1000, "present": rnd.random() < 0.3,
                      "mods_extra": [], "age": rnd.choice([3.0, 60.0, 500.0])}
    tl = Timeline(t0)
    mtime = rule_base
    first = True
    for i in range(n):
        dt = rnd.choice([0.2, 0.5, 1.0, 1.0, 1.0, 1.0, 1.5, 2.0, 3.0, 7.0, 130.0 if rnd.random() < 0.02 else 1.0])
        extra = {}
        if first or rnd.random() < 0.03:
            mtime += 1
            extra["rules"] = rnd.choice(RULE_OPTS)(mtime)
            if first:
                extra["rules"] = RULE_OPTS[0](mtime)
        if first or rnd.random() < 0.04:
            extra["store"] = [r"c:\games\store\st.exe"] if rnd.random() < 0.5 else []
        if first:
            extra["reset"] = True
        first = False
        world_procs, windows, covers, iconic = {}, [], [], []
        for pid, p in procs.items():
            if rnd.random() < (0.12 if p["present"] else 0.04):
                p["present"] = not p["present"]
            if rnd.random() < 0.01:                       # reutilizacion de pid
                p["ctime"] += 1
                p["kind"] = rnd.choice(range(len(KINDS)))
                p["mods_extra"] = []
            if rnd.random() < 0.03 and "steam_api64.dll" not in p["mods_extra"]:
                p["mods_extra"].append("steam_api64.dll")
            elif rnd.random() < 0.05:
                p["mods_extra"] = []
            if rnd.random() < 0.02:
                p["age"] = rnd.choice([3.0, 60.0, 130.0, 500.0])
            if not p["present"]:
                continue
            path, h_ok, mods, cp = KINDS[p["kind"]]
            m = None if mods is None else sorted(set(mods + p["mods_extra"]))
            world_procs[str(pid)] = proc(path, p["ctime"] if path else 0, h_ok, m, p["age"])
            for k in range(rnd.choice([1, 1, 2])):
                hw = pid * 10 + k
                windows.append([hw, pid])
                if rnd.random() < cp:
                    covers.append(hw)
                if rnd.random() < 0.07:
                    iconic.append(hw)
        rnd.shuffle(windows)
        ws = [w[0] for w in windows]
        fg = rnd.choice(ws) if ws and rnd.random() < 0.85 else rnd.choice([0, 999999])
        center = rnd.choice(ws) if ws and rnd.random() < 0.7 else 0
        fg_pid = next((w[1] for w in windows if w[0] == fg), pid_base)
        tl.step(dt, procs=world_procs, windows=windows, covers=covers, iconic=iconic,
                fg=fg, center=center, fg_pid=fg_pid, nqs=3 if rnd.random() < 0.05 else 0, **extra)
    return tl.steps


def scenario():
    steps = hand_written()
    t = steps[-1]["t"] + 1.0
    for seed, (pidb, n) in enumerate([(1000, 700), (2000, 700), (3000, 500)]):
        ph = random_phase(seed + 7, n, pidb, t, 100 * (seed + 1))
        steps += ph
        t = ph[-1]["t"] + 1.0
    return {"steps": steps}


# ------------------------------------------------------------------ Python real


def run_python(scn, tmpdir):
    import ctypes  # noqa: F401  (el modulo real lo usa)
    from core import game_detector as gd
    from core.capture import ScreenCapture

    world = {}
    cur = {"t": 0.0}
    rules_path = os.path.join(tmpdir, "game_rules.json")

    class FakeUser32:
        def GetForegroundWindow(self):
            return world["fg"]

        def WindowFromPoint(self, pt):
            return world["center"]

        def GetAncestor(self, h, flag):
            return h

        def IsIconic(self, hwnd):
            return hwnd in world["iconic"]

    class FakeGD(gd.GameDetector):
        def __init__(self, log_cb):
            super().__init__(log_cb)
            self._user32 = FakeUser32()
            self.store_now = set()

        def _rules_path(self):
            from pathlib import Path
            return Path(rules_path)

        def _enum_windows(self):
            return [(h, p) for h, p in world["windows"]]

        def _pid_of(self, hwnd):
            return world["fg_pid"]

        def _p(self, pid):
            return world["procs"].get(str(pid))

        def _process_info(self, pid):
            p = self._p(pid)
            if p is None:
                return "", 0, False
            return p["path"], p["ctime"], p["h_ok"]

        def _enum_modules(self, pid):
            p = self._p(pid)
            if p is None or p["mods"] is None:
                return None
            return set(p["mods"])

        def _process_age_s(self, ctime):
            if not ctime:
                return 0.0
            for p in world["procs"].values():
                if p["ctime"] == ctime:
                    return p["age"]
            return 0.0

        def _covers_monitor(self, hwnd):
            return hwnd in world["covers"]

        def _notification_state(self):
            return world["nqs"]

        def _read_game_config_store(self):
            return set(world["store"])

    logs = []
    time.monotonic = lambda: cur["t"]
    cap = ScreenCapture(lambda m, level="INFO": logs.append((level, m)))
    cap._detector = FakeGD(cap.log_cb)
    cap._switch = gd.HybridSwitch()
    world["store"] = []
    out = []
    for s in scn["steps"]:
        cur["t"] = s["t"]
        for k in ("fg", "center", "fg_pid", "windows", "procs", "iconic", "covers", "nqs"):
            world[k] = s[k]
        if "store" in s:
            world["store"] = s["store"]
        if "rules" in s:
            with open(rules_path, "w", encoding="utf-8") as f:
                f.write(s["rules"]["text"])
            os.utime(rules_path, (s["rules"]["mtime"], s["rules"]["mtime"]))
        if s.get("reset"):
            cap.set_capture_mode("gdi")
            cap.set_capture_mode("auto")
        logs.clear()
        cap._update_backend(s["region"])
        v = cap._last_verdict
        lines = [["WARNING", "WARN:rules"] if lv == "WARNING" else [lv, m]
                 for lv, m in logs if not m.startswith("[Capture] Modo de captura")]
        out.append({
            "backend": cap._backend.upper() if cap._backend else None,
            "game_active": cap._switch.game_active,
            "verdict": [v.game_count, list(v.excluded)] if v else [0, []],
            "logs": lines,
        })
    return out


def main():
    args = sys.argv[1:]
    tmp_root = None
    if "--tmp" in args:
        tmp_root = args[args.index("--tmp") + 1]
    scn = scenario()
    if "--check" in args:
        got = json.load(open(args[args.index("--check") + 1], encoding="utf-8"))
        want = json.load(open(os.path.join(FIX, "detector_replay_expected.json"), encoding="utf-8"))
        bad = [i for i, (a, b) in enumerate(zip(got, want)) if a != b]
        print(f"pasos Rust={len(got)} Python={len(want)}; distintos={len(bad)}", bad[:10])
        sys.exit(0 if not bad and len(got) == len(want) else 1)
    tmpdir = tempfile.mkdtemp(prefix="detfix_", dir=tmp_root)
    try:
        expected = run_python(scn, tmpdir)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    os.makedirs(FIX, exist_ok=True)
    with open(os.path.join(FIX, "detector_replay_input.json"), "w", encoding="utf-8") as f:
        json.dump(scn, f, ensure_ascii=False, separators=(",", ":"))
    with open(os.path.join(FIX, "detector_replay_expected.json"), "w", encoding="utf-8") as f:
        json.dump(expected, f, ensure_ascii=False, separators=(",", ":"))
    n_gdi = sum(1 for e in expected if e["backend"] == "GDI")
    n_chg = sum(1 for a, b in zip(expected, expected[1:]) if a["backend"] != b["backend"])
    print(f"pasos={len(expected)} en GDI={n_gdi} cambios de motor={n_chg}")


if __name__ == "__main__":
    main()
