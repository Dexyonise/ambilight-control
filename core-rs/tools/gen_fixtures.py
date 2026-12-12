"""
Genera los fixtures de equivalencia Rust <-> Python (fase 2) en
core-rs/tests/fixtures/ usando el codigo Python REAL (codigo-fuente/core).

Uso (desde cualquier carpeta):
    python core-rs/tools/gen_fixtures.py

Salida (todo determinista, semilla fija; se puede regenerar y debe dar el
mismo resultado byte a byte):
    extract_cases.json  casos de extract_led_colors / generate_preview_colors
                        (parametros, forma de las bandas por frame y salida
                        esperada en hex)
    extract_bands.bin   bandas BGR uint8 concatenadas (offsets en el JSON)
    blackbars_cases.json secuencias de _apply_blackbars (sondas + resultado)
    blackbars_probes.bin sondas BGR uint8 concatenadas

Las bandas son sinteticas (ruido, degradados, zonas negras, saturadas,
repeticiones para el atajo de pantalla estatica); no hay capturas reales del
escritorio del usuario en el repositorio.
"""
import json
import os
import random
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
PROJ = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(PROJ, "codigo-fuente"))
OUT = os.path.join(os.path.dirname(HERE), "tests", "fixtures")

for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "1")

from core.capture import ScreenCapture  # noqa: E402
from core.core_process import CoreProcess  # noqa: E402

SIDES = ("top", "right", "bottom", "left")
rng = np.random.default_rng(20261210)
prng = random.Random(20261210)


class Bin:
    """Acumula bandas; el contenido repetido se guarda una sola vez."""

    def __init__(self):
        self.buf = bytearray()
        self.seen = {}

    def add(self, arr: np.ndarray) -> int:
        data = np.ascontiguousarray(arr, dtype=np.uint8).tobytes()
        off = self.seen.get(data)
        if off is None:
            off = len(self.buf)
            self.buf += data
            self.seen[data] = off
        return off


# ---------------------------------------------------------------- bandas

def make_band(h, w, kind):
    if kind == "noise":
        return rng.integers(0, 256, (h, w, 3), dtype=np.uint8)
    if kind == "dark":
        return rng.integers(0, 14, (h, w, 3), dtype=np.uint8)
    if kind == "black":
        return np.zeros((h, w, 3), dtype=np.uint8)
    if kind == "white":
        return np.full((h, w, 3), 255, dtype=np.uint8)
    if kind == "sat":
        base = rng.integers(0, 256, (1, 1, 3), dtype=np.uint8)
        base[0, 0, rng.integers(0, 3)] = 255
        base[0, 0, rng.integers(0, 3)] = 0
        return np.broadcast_to(base, (h, w, 3)).copy()
    # "grad": degradado con zonas de color y trozos oscuros
    out = np.zeros((h, w, 3), dtype=np.float64)
    segs = max(1, int(rng.integers(1, 9)))
    cuts = np.linspace(0, max(w, h), segs + 1).astype(int)
    long_axis = 1 if w >= h else 0
    for s in range(segs):
        col = rng.integers(0, 256, 3).astype(np.float64)
        if rng.random() < 0.25:
            col *= 0.03
        a, b = cuts[s], cuts[s + 1]
        if long_axis == 1:
            out[:, a:b] = col
        else:
            out[a:b, :] = col
    out += rng.normal(0, 6, out.shape)
    return np.clip(out, 0, 255).astype(np.uint8)


KINDS = ["grad", "grad", "grad", "noise", "sat", "dark", "black", "white"]


def frame_bands(layout, prev=None, repeat=False, jitter=0.0):
    """layout: {side: (h, w)} -> {side: ndarray|None}"""
    if repeat and prev is not None:
        return {k: (None if v is None else v.copy()) for k, v in prev.items()}
    out = {}
    for s in SIDES:
        hw = layout.get(s)
        if hw is None:
            out[s] = None
        elif prev is not None and prev.get(s) is not None and jitter > 0:
            p = prev[s].astype(np.int32)
            p += rng.integers(-int(jitter), int(jitter) + 1, p.shape)
            out[s] = np.clip(p, 0, 255).astype(np.uint8)
        else:
            out[s] = make_band(hw[0], hw[1], prng.choice(KINDS))
    return out


def realistic_layout(sides, W=1826, H=867):
    D = max(6, min(28, H * 4 // 100, W * 4 // 100))
    D = min(D, max(1, H // 2), max(1, W // 2))
    lay = {}
    for s in SIDES:
        if s not in sides:
            lay[s] = None
        elif s in ("top", "bottom"):
            lay[s] = (min(D, D), min(W, 256))
        else:
            lay[s] = (min(H, 256), min(D, D))
    return lay


# ---------------------------------------------------------------- casos

BASE = dict(top_n=8, right_n=5, bottom_n=8, left_n=5, top_inv=False,
            right_inv=True, bottom_inv=False, left_inv=False, brightness=1.0,
            saturation=1.0, smoothing=0.15, blur=0.0, gamma=1.4,
            brightness_gain=1.0, saturation_gain=1.0, color_temp=6500,
            red_gain=1.0, green_gain=1.0, blue_gain=1.0)


def py_extract(cap, bands, p):
    """Llama a extract_led_colors como core_process._tick_capture."""
    r = cap.extract_led_colors(
        bands=bands, top_n=p["top_n"], right_n=p["right_n"], bottom_n=p["bottom_n"],
        left_n=p["left_n"], top_inv=p["top_inv"], right_inv=p["right_inv"],
        bottom_inv=p["bottom_inv"], left_inv=p["left_inv"], brightness=p["brightness"],
        saturation=p["saturation"], smoothing=float(p["smoothing"]) * 0.45,
        prev_colors=None, blur=p["blur"], gamma=p["gamma"],
        brightness_gain=p["brightness_gain"], saturation_gain=p["saturation_gain"],
        color_temp=int(p["color_temp"]), red_gain=p["red_gain"],
        green_gain=p["green_gain"], blue_gain=p["blue_gain"])
    if not r:
        return b""
    return r[0]


def build_case(name, params, layouts, binf, nframes=10, repeat_from=None,
               resets=(), param_changes=None):
    """layouts: lista de layout por frame (o uno solo repetido)."""
    cap = ScreenCapture(lambda m, l="INFO": None)
    frames = []
    prev = None
    p = dict(params)
    for i in range(nframes):
        lay = layouts[i] if isinstance(layouts, list) else layouts
        if param_changes and i in param_changes:
            p.update(param_changes[i])
        rep = repeat_from is not None and i >= repeat_from
        bands = frame_bands(lay, prev, repeat=rep, jitter=0 if i % 3 else 6)
        if i in resets:
            cap._zone_color_prev = None
            cap._zone_luma_prev = None
        out = py_extract(cap, bands, p)
        prev_counts = (p["top_n"], p["right_n"], p["bottom_n"], p["left_n"])
        pv = cap.generate_preview_colors(bands, *prev_counts)
        fr = {"params": dict(p) if (param_changes and i in param_changes) or i == 0 else None,
              "reset": i in resets, "bands": {}, "out": out.hex(),
              "preview": {k: [list(map(int, c)) for c in v] for k, v in pv.items()}}
        for s in SIDES:
            b = bands[s]
            fr["bands"][s] = None if b is None else {"h": int(b.shape[0]), "w": int(b.shape[1]),
                                                     "off": binf.add(b)}
        frames.append(fr)
        prev = bands
    return {"name": name, "frames": frames, "static_hits": cap._static_hits}


def main():
    os.makedirs(OUT, exist_ok=True)
    binf = Bin()
    cases = []
    real = realistic_layout({"top", "right", "left"})
    real4 = realistic_layout(set(SIDES))
    small = {"top": (8, 64), "right": (64, 8), "bottom": (8, 64), "left": (64, 8)}

    # Perfil del usuario (OLED) con bandas del tamano real
    prof = json.load(open(os.path.join(PROJ, "codigo-fuente", "profiles", "OLED.ambilight.json"),
                          encoding="utf-8"))["config"]
    oled = dict(BASE)
    oled.update({k: prof[k] for k in BASE if k in prof})
    oled.update(top_n=prof["top_leds"], right_n=prof["right_leds"], bottom_n=0,
                left_n=prof["left_leds"])
    cases.append(build_case("oled_real", oled, real, binf, nframes=10))
    cases.append(build_case("oled_static", oled, real, binf, nframes=300, repeat_from=3))
    v = dict(oled); v.update(bottom_n=12)
    cases.append(build_case("oled_4lados", v, real4, binf, nframes=5))

    def var(name, layout=small, n=7, **kw):
        p = dict(BASE); p.update(kw)
        cases.append(build_case(name, p, layout, binf, nframes=n))

    var("defecto")
    var("inv_todas", top_inv=True, right_inv=True, bottom_inv=True, left_inv=True)
    var("sin_inv", right_inv=False)
    for b in (0.0, 0.005, 0.05, 0.3, 0.6, 1.0):
        var(f"blur_{b}", top_n=40, bottom_n=33, right_n=21, left_n=18, blur=b)
    for sg in (0.0, 0.5, 0.9995, 1.0, 1.5, 2.0, 3.0, 4.0):
        var(f"satgain_{sg}", saturation_gain=sg)
    for g in (0.0, 1.0, 1.4, 1.8, 2.2, 3.0, 5.0):
        var(f"gamma_{g}", gamma=g)
    for ct in (0, 2000, 3000, 5000, 6500, 7500, 9000, 12000):
        var(f"temp_{ct}", color_temp=ct)
    for bg in (0.1, 0.5, 1.0004, 1.2, 3.0, 9.0):
        var(f"bgain_{bg}", brightness_gain=bg)
    for br in (0.0, 0.2, 0.5, 1.0, 2.0):
        var(f"bright_{br}", brightness=br)
    var("rgbgain", red_gain=0.5, green_gain=1.7, blue_gain=2.5)
    for sm in (0.0, 0.1, 0.3, 0.7, 1.0, 2.0):
        var(f"smooth_{sm}", smoothing=sm, n=12)
    var("n_grande", top_n=300, bottom_n=300, right_n=200, left_n=200)
    var("n_cero_con_banda", top_n=0, bottom_n=0)
    var("un_lado", top_n=10, right_n=0, bottom_n=0, left_n=0)
    var("todo_cero", top_n=0, right_n=0, bottom_n=0, left_n=0)
    tiny = {"top": (1, 1), "right": (2, 1), "bottom": (1, 3), "left": (3, 2)}
    var("bandas_diminutas", layout=tiny, top_n=4, right_n=3, bottom_n=2, left_n=5)
    for d in (1, 2, 6, 13, 28):
        var(f"profundidad_{d}", layout={"top": (d, 100), "right": (90, d), "bottom": (d, 77),
                                        "left": (60, d)}, top_n=9, right_n=7, bottom_n=6,
            left_n=5, n=8)
    var("lado_sin_banda", layout={"top": (8, 64), "right": None, "bottom": (8, 64), "left": (64, 8)})

    # Reset de estado de zonas y cambio de numero de LEDs a mitad de secuencia
    p = dict(BASE)
    cases.append(build_case("reset_y_cambio_n", p, small, binf, nframes=14, resets=(5,),
                            param_changes={8: {"top_n": 11, "left_n": 9},
                                           11: {"smoothing": 0.4, "gamma": 2.0}}))

    # Aleatorios (parametros y tamanos)
    for i in range(50):
        lay = {}
        for s in SIDES:
            if prng.random() < 0.15:
                lay[s] = None
            else:
                d = prng.randint(1, 28)
                L = prng.randint(1, 90)
                lay[s] = (d, L) if s in ("top", "bottom") else (L, d)
        p = dict(BASE)
        p.update(top_n=prng.randint(0, 50), right_n=prng.randint(0, 30),
                 bottom_n=prng.randint(0, 50), left_n=prng.randint(0, 30),
                 top_inv=prng.random() < .3, right_inv=prng.random() < .5,
                 bottom_inv=prng.random() < .3, left_inv=prng.random() < .3,
                 brightness=round(prng.uniform(0, 1), 3), smoothing=round(prng.uniform(0, 1), 3),
                 blur=round(prng.choice([0, 0, prng.uniform(0, 1)]), 3),
                 gamma=round(prng.uniform(0.5, 3.5), 3),
                 brightness_gain=round(prng.uniform(0.3, 3.5), 3),
                 saturation_gain=round(prng.uniform(0, 3.5), 3),
                 color_temp=prng.randint(1500, 12000),
                 red_gain=round(prng.uniform(0, 2.2), 3), green_gain=round(prng.uniform(0, 2.2), 3),
                 blue_gain=round(prng.uniform(0, 2.2), 3))
        cases.append(build_case(f"aleatorio_{i:02d}", p, lay, binf, nframes=6))

    json.dump(cases, open(os.path.join(OUT, "extract_cases.json"), "w"), separators=(",", ":"))
    open(os.path.join(OUT, "extract_bands.bin"), "wb").write(bytes(binf.buf))
    print(f"extract: {len(cases)} casos, {sum(len(c['frames']) for c in cases)} frames, "
          f"{len(binf.buf)} bytes de bandas; static_hits oled_static="
          f"{[c['static_hits'] for c in cases if c['name'] == 'oled_static'][0]}")

    gen_blackbars()


# ------------------------------------------------------------ barras negras

class _StubCapture:
    def __init__(self):
        self.queue = []

    def _grab_scaled(self, *a):
        return self.queue.pop(0)


_LB_CACHE = {}


def letterbox_probe(probe, w, black_rows, kind="grad", noise=0):
    key = (probe, w, kind)
    if key not in _LB_CACHE:
        _LB_CACHE[key] = make_band(probe, w, kind)
    b = _LB_CACHE[key].copy()
    if black_rows > 0:
        b[:black_rows] = (rng.integers(0, 3, (black_rows, w, 3), dtype=np.uint8)
                          if noise else 0)
    return b


def gen_blackbars():
    binf = Bin()
    cases = []
    cfg_base = {"blackbars_threshold": 0.12, "blackbars_mode": "Predeterminado",
                "blackbars_stable": 3, "blackbars_unknown": 20, "blackbars_inconsist": 3,
                "blackbars_border": 2}
    regions = [(0, 0, 1920, 1080), (47, 213, 1826, 867), (0, 0, 800, 480), (10, 20, 16, 16),
               (0, 0, 15, 100)]
    for ci in range(24):
        cfg = dict(cfg_base)
        cfg["blackbars_mode"] = prng.choice(["Predeterminado", "OSD", "Clásico"])
        cfg["blackbars_threshold"] = round(prng.uniform(0.01, 0.3), 3)
        cfg["blackbars_stable"] = prng.randint(1, 5)
        cfg["blackbars_unknown"] = prng.randint(1, 30)
        cfg["blackbars_inconsist"] = prng.randint(1, 5)
        cfg["blackbars_border"] = prng.randint(0, 4)
        reg = prng.choice(regions)
        L, T, W, H = reg
        probe = max(4, min(48, H // 8))
        pw = min(W, 320)
        stub = _StubCapture()
        cp = CoreProcess.__new__(CoreProcess)
        CoreProcess.__init__(cp, None, None, "", 0)
        cp._capture = stub
        steps = []
        top_b = prng.randint(0, probe)
        bot_b = prng.randint(0, probe)
        for k in range(prng.randint(6, 14)):
            if prng.random() < 0.2:
                top_b = prng.randint(0, probe)
                bot_b = prng.randint(0, probe)
            fail = prng.random() < 0.05
            noise = False
            tb = letterbox_probe(probe, pw, top_b, noise=noise)
            bb = letterbox_probe(probe, pw, 0, noise=noise)
            if bot_b:
                bb[probe - bot_b:] = 0
            if fail:
                stub.queue += [None, None]
            else:
                stub.queue += [tb, bb]
            res = cp._apply_blackbars({"left": L, "top": T, "width": W, "height": H}, cfg)
            steps.append({
                "fail": fail,
                "top": None if fail else {"h": probe, "w": pw, "off": binf.add(tb)},
                "bot": None if fail else {"h": probe, "w": pw, "off": binf.add(bb)},
                "result": [res["left"], res["top"], res["width"], res["height"]],
                "confirmed": None if cp._bb_confirmed is None else list(cp._bb_confirmed),
                "candidate": None if cp._bb_candidate is None else list(cp._bb_candidate),
                "stable": cp._bb_stable_count, "unknown": cp._bb_unknown_count,
                "inconsist": cp._bb_inconsist_count})
        cases.append({"name": f"bb_{ci:02d}", "cfg": cfg, "region": list(reg), "steps": steps})
    json.dump(cases, open(os.path.join(OUT, "blackbars_cases.json"), "w"), separators=(",", ":"))
    open(os.path.join(OUT, "blackbars_probes.bin"), "wb").write(bytes(binf.buf))
    print(f"blackbars: {len(cases)} casos, {sum(len(c['steps']) for c in cases)} pasos")


if __name__ == "__main__":
    main()
