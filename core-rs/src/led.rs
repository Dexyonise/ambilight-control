//! Calculos puros del nucleo (sin hilos ni E/S): intervalos, interpolacion de
//! salida LED, patron de prueba y frame de Color Full.

use crate::capture::{LedCounts, Preview};
use crate::config::{get_bool, get_color, get_f64, get_i64};
use serde_json::Value;

/// Hz que usa la interpolacion para calcular alpha: `min(40, max(int(fps*1.5), fps))`.
/// Desde 2026-12-10 los LEDs se envian uno por frame capturado (= fps_target);
/// este valor solo fija la intensidad del suavizado, igual que la ve hoy el
/// usuario con el nucleo Python (que tambien enviaba al ritmo de captura).
pub fn led_hz(fps_target: i64) -> i64 {
    40.min(((fps_target as f64 * 1.5) as i64).max(fps_target))
}

/// Constante de tiempo de la interpolacion de salida (28 ms).
pub const TAU: f64 = 0.028;

/// `display += (target - display) * alpha; clip(0,255)` en float32 (como numpy).
pub fn interpolate(display: &mut [f32], target: &[f32], led_dt: f64) {
    let alpha = (1.0 - (-(led_dt.max(0.001)) / TAU).exp()) as f32;
    for (d, t) in display.iter_mut().zip(target) {
        *d += (*t - *d) * alpha;
        *d = d.clamp(0.0, 255.0);
    }
}

/// float32 -> uint8 truncando (como `astype(np.uint8)` en rango 0..255).
pub fn to_u8(buf: &[f32]) -> Vec<u8> {
    buf.iter().map(|&v| v as u8).collect()
}

const TEST_COLORS: [[u8; 3]; 3] = [[255, 0, 0], [0, 255, 0], [0, 0, 255]];

fn third(n: usize) -> Vec<[u8; 3]> {
    (0..n).map(|i| TEST_COLORS[(i * 3 / n.max(1)).min(2)]).collect()
}

/// Frame RGB del patron de prueba (orden de cable right, top, left, bottom;
/// mismas inversiones que `_tick_test_pattern`). `None` si no hay LEDs.
pub fn test_pattern_rgb(counts: LedCounts, cfg: &Value) -> Option<Vec<u8>> {
    let mut rc = third(counts.right);
    let mut tc = third(counts.top);
    let mut lc = third(counts.left);
    let mut bc = third(counts.bottom);

    tc.reverse(); // top cable R->L por defecto
    if get_bool(cfg, "right_inv", true) {
        rc.reverse();
    }
    if get_bool(cfg, "top_inv", false) {
        tc.reverse();
    }
    if get_bool(cfg, "left_inv", false) {
        lc.reverse();
    }
    if get_bool(cfg, "bottom_inv", false) {
        bc.reverse();
    }
    if rc.is_empty() && tc.is_empty() && lc.is_empty() && bc.is_empty() {
        return None;
    }
    let bri = get_f64(cfg, "brightness", 1.0).clamp(0.05, 1.0) as f32;
    let mut out = Vec::with_capacity(counts.total() * 3);
    for part in [&rc, &tc, &lc, &bc] {
        for c in part.iter() {
            for &ch in c {
                let v = (ch as f32 * bri).clamp(0.0, 255.0);
                out.push(v as u8);
            }
        }
    }
    Some(out)
}

/// Preview espacial del patron de prueba (sin inversiones de cable).
pub fn test_pattern_preview(counts: LedCounts) -> Preview {
    Preview {
        top: third(counts.top),
        right: third(counts.right),
        bottom: third(counts.bottom),
        left: third(counts.left),
    }
}

/// Frame de Color Full (`_send_colorfull`). Vacio si no hay LEDs.
pub fn colorfull_frame(cfg: &Value) -> Vec<u8> {
    let br = get_f64(cfg, "brightness", 1.0).clamp(0.0, 1.0);
    let sat = get_f64(cfg, "saturation", 1.0).clamp(0.0, 2.0);
    // (leds, color, habilitado por defecto) en orden de cable
    let sides = [
        ("right", true),
        ("top", true),
        ("left", true),
        ("bottom", false),
    ];
    let mut rgb: Vec<u8> = Vec::new();
    for (name, default_enabled) in sides {
        let count = get_i64(cfg, &format!("{name}_leds"), 0);
        if count == 0 {
            continue;
        }
        let count = count.max(0) as usize;
        let enabled = get_bool(cfg, &format!("{name}_enabled"), default_enabled);
        if !enabled {
            rgb.extend(std::iter::repeat_n(0u8, count * 3));
            continue;
        }
        let [mut r, mut g, mut b] = get_color(cfg, &format!("{name}_color"));
        if sat != 1.0 {
            let gray = r * 0.299 + g * 0.587 + b * 0.114;
            r = gray + sat * (r - gray);
            g = gray + sat * (g - gray);
            b = gray + sat * (b - gray);
        }
        r *= br;
        g *= br;
        b *= br;
        let px = [
            r.clamp(0.0, 255.0) as u8,
            g.clamp(0.0, 255.0) as u8,
            b.clamp(0.0, 255.0) as u8,
        ];
        for _ in 0..count {
            rgb.extend_from_slice(&px);
        }
    }
    rgb
}

#[cfg(test)]
mod tests {
    //! Vectores generados con `CoreProcess` real de Python (script fuera del proyecto).
    use super::*;
    use serde_json::json;

    fn hex(b: &[u8]) -> String {
        b.iter().map(|x| format!("{x:02x}")).collect()
    }

    #[test]
    fn intervalos() {
        assert_eq!(led_hz(20), 30);
        assert_eq!(led_hz(15), 22);
        assert_eq!(led_hz(1), 1);
        assert_eq!(led_hz(30), 40);
        assert_eq!(led_hz(60), 40);
    }

    #[test]
    fn interpolacion_como_python() {
        let cases: [(f64, &[&str]); 3] = [
        (0.03333333333333333, &["b18e4d4186644db180", "e7b61736916417e780", "f7c20733946407f780", "fcc60232956402fc80"]),
        (0.025, &["967a68468164689680", "d4a82a3a8d642ad480", "edba1135926411ed80"]),
        (0.0005, &["0810f6626564f60880", "1117ed606764ed1180"]),
        ];
        for (dt, steps) in cases {
            let mut d: Vec<f32> = vec![0., 10., 255., 100., 100., 100., 255., 0., 128.];
            let t: Vec<f32> = vec![255., 200., 0., 50., 150., 100., 0., 255., 129.];
            for exp in steps {
                interpolate(&mut d, &t, dt);
                assert_eq!(&hex(&to_u8(&d)), exp, "dt={dt}");
            }
        }
    }

    fn counts(t: usize, r: usize, b: usize, l: usize) -> LedCounts {
        LedCounts { top: t, right: r, bottom: b, left: l }
    }

    #[test]
    fn patron_de_prueba_como_python() {
        let f = |cfg: Value, c: LedCounts| hex(&test_pattern_rgb(c, &cfg).unwrap());
        assert_eq!(f(json!({"brightness": 1.0}), counts(5, 4, 0, 3)), "0000ff00ff00ff0000ff00000000ff00ff0000ff00ff0000ff0000ff000000ff000000ff");
        assert_eq!(
            f(
                json!({"brightness": 0.5, "right_inv": false, "top_inv": true, "left_inv": true, "bottom_inv": true}),
                counts(6, 5, 7, 4)
            ),
            "7f00007f0000007f00007f0000007f7f00007f0000007f00007f0000007f00007f00007f007f007f00007f000000007f00007f007f00007f007f00007f00007f0000"
        );
        assert_eq!(f(json!({"brightness": 0.01}), counts(3, 3, 3, 3)), "00000c000c000c000000000c000c000c00000c0000000c0000000c0c0000000c0000000c");
        assert!(test_pattern_rgb(counts(0, 0, 0, 0), &json!({})).is_none());
    }

    #[test]
    fn preview_patron() {
        let p = test_pattern_preview(counts(3, 0, 0, 1));
        assert_eq!(p.top, vec![[255, 0, 0], [0, 255, 0], [0, 0, 255]]);
        assert_eq!(p.left, vec![[255, 0, 0]]);
        assert_eq!(p.to_json()["right"], json!([]));
    }

    #[test]
    fn colorfull_como_python() {
        let f = |cfg: Value| hex(&colorfull_frame(&cfg));
        assert_eq!(
            f(json!({"brightness":0.5,"saturation":2.0,"right_leds":2,"top_leds":3,"left_leds":2,"bottom_leds":2,
                "right_color":[255,0,128],"top_color":[10,200,30],"left_color":[255,255,255],"bottom_color":[1,2,3],
                "right_enabled":true,"top_enabled":true,"left_enabled":false,"bottom_enabled":true})),
            "d10052d10052008a00008a00008a00000000000000000102000102"
        );
        assert_eq!(
            f(json!({"right_leds":1,"top_leds":1,"left_leds":1,"bottom_leds":1,"right_color":[100,150,200],
                "top_color":[100,150,200],"left_color":[100,150,200],"bottom_color":[100,150,200]})),
            "6496c86496c86496c8000000"
        );
        assert_eq!(
            f(json!({"brightness":1.7,"saturation":0.3,"right_leds":2,"right_color":[200,100,50]})),
            "927465927465"
        );
        assert!(colorfull_frame(&json!({})).is_empty());
    }
}
