//! Port de `ScreenCapture.extract_led_colors` y `generate_preview_colors`
//! (`core/capture.py`, nucleo v7 "zonas independientes").
//!
//! Equivalencia byte a byte con numpy: mismos tipos (float64 por zona, float32
//! en el pipeline global) y mismo orden de operaciones, incluida la suma por
//! parejas de numpy y el producto escalar de OpenBLAS (ver `npcompat`).
//! Camino caliente sin asignaciones: todos los buffers viven en `Extractor`.

use crate::capture::{Band, Bands, ExtractParams, LedCounts, Preview};
use crate::npcompat::{ddot_haswell, pairwise, round_half_even};

/// Umbral de luma por zona (< umbral -> LED apagado). Valor por defecto de Python.
const LUMA_THRESHOLD: f64 = 15.0;
/// `saturation_boost` por defecto de Python.
const SATURATION_BOOST: f64 = 0.20;

/// Limites `[a, b)` de la zona `i` de `n` sobre `length` px: `round(i*L/n)` (mitad
/// al par), zona minima de 1 px.
fn zone_bounds(i: usize, n: usize, length: usize) -> (usize, usize) {
    let a = round_half_even((i * length) as f64 / n as f64) as usize;
    let mut b = round_half_even(((i + 1) * length) as f64 / n as f64) as usize;
    if b <= a {
        b = length.min(a + 1);
    }
    (a, b)
}

#[inline]
fn luma_bgr(b: u8, g: u8, r: u8) -> f64 {
    // 0.299*R + 0.587*G + 0.114*B (float64, sin FMA)
    0.299 * f64::from(r) + 0.587 * f64::from(g) + 0.114 * f64::from(b)
}

/// Estado y buffers de trabajo de la extraccion.
#[derive(Default)]
pub struct Extractor {
    // Estado temporal por zona (orden espacial clockwise)
    zone_prev: Vec<f64>, // n*3
    luma_prev: Vec<f64>, // n
    have_prev: bool,
    // Atajo de pantalla estatica
    static_valid: bool,
    static_key: Option<ExtractParams>,
    static_bands: Bands,
    static_out: Vec<u8>,
    // Buffers de trabajo
    per: Vec<[f64; 4]>,
    cs: Vec<[f64; 4]>,
    col: [Vec<f64>; 4],
    side_c: [Vec<f64>; 4], // n*3 por lado (orden de muestreo)
    side_l: [Vec<f64>; 4],
    blur_pad: Vec<f64>,
    blur_kernel: Vec<f64>,
    blur_out: Vec<f64>,
    all_c: Vec<f64>,
    all_l: Vec<f64>,
    led: Vec<f32>,
    // Preview
    pv: [Vec<f64>; 4],
    /// Aciertos del atajo estatico (diagnostico y pruebas).
    pub static_hits: u64,
    pub static_shortcut: bool,
}

impl Extractor {
    pub fn new() -> Self {
        Extractor { static_shortcut: true, ..Default::default() }
    }

    /// Olvida color/luma previos y el atajo (cambio de monitor/region).
    pub fn reset_zone_state(&mut self) {
        self.have_prev = false;
        self.static_valid = false;
    }

    /// Zonas de un lado: colores RGB (n*3, f64) y luma media por zona.
    /// Devuelve las filas producidas (0 si no hay banda o n == 0).
    fn side_zones(&mut self, side: usize, band: Option<&Band>, n: usize, horizontal: bool) -> usize {
        self.side_c[side].clear();
        self.side_l[side].clear();
        let Some(band) = band else { return 0 };
        if n == 0 || band.is_empty() || band.bgra.len() < band.width * band.height * 4 {
            return 0;
        }
        let (w, h) = (band.width, band.height);
        let (length, depth) = if horizontal { (w, h) } else { (h, w) };
        self.per.clear();
        if horizontal {
            // Suma por filas, secuencial (numpy: reduccion eje 0)
            self.per.resize(length, [0.0; 4]);
            for (i, row) in band.bgra.chunks_exact(w * 4).enumerate().take(h) {
                for (j, px) in row.as_chunks::<4>().0.iter().enumerate() {
                    let (b, g, r) = (f64::from(px[0]), f64::from(px[1]), f64::from(px[2]));
                    let l = luma_bgr(px[0], px[1], px[2]);
                    let v = [l, r * l, g * l, b * l];
                    let p = &mut self.per[j];
                    if i == 0 {
                        *p = v;
                    } else {
                        p[0] += v[0];
                        p[1] += v[1];
                        p[2] += v[2];
                        p[3] += v[3];
                    }
                }
            }
        } else {
            // Suma a lo largo de la profundidad (eje contiguo): pairwise de numpy
            for c in self.col.iter_mut() {
                c.clear();
                c.resize(depth, 0.0);
            }
            for row in band.bgra.chunks_exact(w * 4).take(h) {
                for (j, px) in row.as_chunks::<4>().0.iter().enumerate() {
                    let (b, g, r) = (f64::from(px[0]), f64::from(px[1]), f64::from(px[2]));
                    let l = luma_bgr(px[0], px[1], px[2]);
                    self.col[0][j] = l;
                    self.col[1][j] = r * l;
                    self.col[2][j] = g * l;
                    self.col[3][j] = b * l;
                }
                self.per.push([
                    pairwise(&self.col[0]),
                    pairwise(&self.col[1]),
                    pairwise(&self.col[2]),
                    pairwise(&self.col[3]),
                ]);
            }
        }
        // Sumas acumuladas (np.cumsum) y reparto en zonas
        self.cs.clear();
        self.cs.push([0.0; 4]);
        let mut acc = [0.0f64; 4];
        for (k, p) in self.per.iter().enumerate() {
            if k == 0 {
                acc = *p;
            } else {
                for c in 0..4 {
                    acc[c] += p[c];
                }
            }
            self.cs.push(acc);
        }
        let sc = &mut self.side_c[side];
        let sl = &mut self.side_l[side];
        for i in 0..n {
            let (a, b) = zone_bounds(i, n, length);
            let (ca, cb) = (self.cs[a], self.cs[b]);
            let s = [cb[0] - ca[0], cb[1] - ca[1], cb[2] - ca[2], cb[3] - ca[3]];
            let count = (b - a) * depth;
            let lumas = if count > 0 { s[0] / count as f64 } else { 0.0 };
            let lit = count > 0 && lumas >= LUMA_THRESHOLD && s[0] >= 1e-6;
            sl.push(lumas);
            if lit {
                sc.extend_from_slice(&[s[1] / s[0], s[2] / s[0], s[3] / s[0]]);
            } else {
                sc.extend_from_slice(&[0.0, 0.0, 0.0]);
            }
        }
        n
    }

    /// `_spatial_blur` sobre el lado `side` (n*3 RGB).
    fn spatial_blur(&mut self, side: usize, amount: f64) {
        let n = self.side_c[side].len() / 3;
        if n < 2 {
            return;
        }
        let a = amount.clamp(0.0, 1.0);
        if a < 0.01 {
            return;
        }
        let radius = round_half_even(a * (n as f64 * 0.45).max(1.0)).max(1) as usize;
        let k = 2 * radius + 1;
        self.blur_kernel.clear();
        self.blur_kernel.resize(k, 1.0 / k as f64);
        self.blur_out.clear();
        self.blur_out.resize(n * 3, 0.0);
        for c in 0..3 {
            self.blur_pad.clear();
            let first = self.side_c[side][c];
            let last = self.side_c[side][(n - 1) * 3 + c];
            self.blur_pad.extend(std::iter::repeat_n(first, radius));
            self.blur_pad.extend((0..n).map(|i| self.side_c[side][i * 3 + c]));
            self.blur_pad.extend(std::iter::repeat_n(last, radius));
            for i in 0..n {
                self.blur_out[i * 3 + c] = ddot_haswell(&self.blur_pad[i..i + k], &self.blur_kernel);
            }
        }
        self.side_c[side].copy_from_slice(&self.blur_out);
    }

    /// `_sat_boost_rgb` (vectorizado de Python) in situ sobre n*3 f64.
    fn sat_boost(colors: &mut [f64], boost: f64) {
        if colors.is_empty() || boost < 1e-6 {
            return;
        }
        for c in colors.as_chunks_mut::<3>().0 {
            let (r, g, b) = (c[0], c[1], c[2]);
            let mx = r.max(g).max(b);
            let mn = r.min(g).min(b);
            // out.sum(axis=1) en numpy: a0 + (0 + a1 + a2)
            let sum = r + (g + b);
            let mut ok = sum >= 1e-6 && mx >= 1e-6;
            let s = if ok { (mx - mn) / mx } else { 0.0 };
            let s_new = (s + boost).min(1.0);
            ok = ok && s >= 1e-6 && (s_new - s).abs() >= 1e-9;
            if ok {
                let luma = 0.299 * r + 0.587 * g + 0.114 * b;
                let scale = s_new / s.max(1e-9);
                c[0] = luma + (r - luma) * scale;
                c[1] = luma + (g - luma) * scale;
                c[2] = luma + (b - luma) * scale;
            }
            for v in c.iter_mut() {
                *v = v.clamp(0.0, 255.0);
            }
        }
    }

    /// Colores LED en orden de cable para las ultimas bandas. `false` si no hay LEDs/bandas.
    pub fn extract(&mut self, bands: &Bands, p: &ExtractParams, out: &mut Vec<u8>) -> bool {
        out.clear();
        // --- Atajo de pantalla estatica ---
        if self.static_shortcut && self.static_valid {
            let mut key = p.clone();
            key.frame_dt = 0.0;
            if self.static_key.as_ref() == Some(&key) && *bands == self.static_bands {
                self.static_hits += 1;
                out.extend_from_slice(&self.static_out);
                return !out.is_empty();
            }
        }
        self.static_valid = false;

        let counts = [p.counts.top, p.counts.right, p.counts.bottom, p.counts.left];
        // [1] zonas por lado: top (H), right (V), bottom (H), left (V)
        let rows = [
            self.side_zones(0, bands.get(0), counts[0], true),
            self.side_zones(1, bands.get(1), counts[1], false),
            self.side_zones(2, bands.get(2), counts[2], true),
            self.side_zones(3, bands.get(3), counts[3], false),
        ];
        // Desenfoque espacial entre LEDs vecinos del mismo lado
        if p.blur >= 0.01 {
            for (s, &r) in rows.iter().enumerate() {
                if r > 0 {
                    self.spatial_blur(s, p.blur);
                }
            }
        }
        // [4] Saturacion HSV por zona
        let mut boost = SATURATION_BOOST.clamp(0.0, 0.5);
        let sg = p.saturation_gain.clamp(0.0, 3.0);
        if sg > 1.0 {
            boost = (boost + (sg - 1.0) * 0.15).min(0.5);
        }
        for side in self.side_c.iter_mut() {
            Self::sat_boost(side, boost);
        }

        // Orden pantalla clockwise (left invertido): top, right, bottom, left[::-1]
        self.all_c.clear();
        self.all_l.clear();
        let mut off = [0usize; 4];
        for s in 0..4 {
            off[s] = self.all_l.len();
            if rows[s] == 0 {
                continue;
            }
            if s == 3 {
                for i in (0..rows[s]).rev() {
                    self.all_c.extend_from_slice(&self.side_c[s][i * 3..i * 3 + 3]);
                    self.all_l.push(self.side_l[s][i]);
                }
            } else {
                self.all_c.extend_from_slice(&self.side_c[s]);
                self.all_l.extend_from_slice(&self.side_l[s]);
            }
        }
        let n_total = self.all_l.len();
        if n_total == 0 {
            return false;
        }

        // [5] Suavizado temporal por zona
        let sm = p.smoothing.clamp(0.0, 1.0);
        let mut fixed_point = false;
        if !self.have_prev || self.zone_prev.len() != n_total * 3 {
            self.zone_prev.clear();
            self.zone_prev.extend_from_slice(&self.all_c);
            self.luma_prev.clear();
            self.luma_prev.extend_from_slice(&self.all_l);
            self.have_prev = true;
        } else {
            let adaptive = sm > 1e-6;
            let mut same = self.static_shortcut;
            for i in 0..n_total {
                let f = if adaptive {
                    let delta = (self.all_l[i] - self.luma_prev[i]).abs();
                    (sm - delta / 255.0 * 0.5).clamp(0.0, 1.0)
                } else {
                    sm
                };
                for c in 0..3 {
                    let k = i * 3 + c;
                    let v = self.zone_prev[k] * f + self.all_c[k] * (1.0 - f);
                    if v != self.zone_prev[k] {
                        same = false;
                    }
                    self.all_c[k] = v;
                }
                if self.all_l[i] != self.luma_prev[i] {
                    same = false;
                }
            }
            fixed_point = same;
            self.zone_prev.copy_from_slice(&self.all_c);
            self.luma_prev.copy_from_slice(&self.all_l);
        }

        // Orden de cable right -> top -> left -> bottom (+ inversiones de UI) a f32
        let total = n_total;
        self.led.clear();
        let all_c = &self.all_c;
        let led = &mut self.led;
        let mut push = |idx: usize| {
            let k = idx * 3;
            led.extend_from_slice(&[all_c[k] as f32, all_c[k + 1] as f32, all_c[k + 2] as f32]);
        };
        let (nr, nt, nl, nb) = (rows[1], rows[0], rows[3], rows[2]);
        for i in 0..nr {
            push(off[1] + if p.right_inv { nr - 1 - i } else { i });
        }
        for i in 0..nt {
            push(off[0] + if p.top_inv { i } else { nt - 1 - i });
        }
        for i in 0..nl {
            push(off[3] + if p.left_inv { i } else { nl - 1 - i });
        }
        for i in 0..nb {
            push(off[2] + if p.bottom_inv { nb - 1 - i } else { i });
        }
        debug_assert_eq!(self.led.len(), total * 3);

        // --- Pipeline global (float32) ---
        let ac = &mut self.led;
        let ct = if p.color_temp != 0 { p.color_temp } else { 6500 };
        if ct < 6500 {
            let tfac = (6500 - ct) as f64 / 4500.0;
            let (mr, mb) = ((1.0 + 0.25 * tfac) as f32, (1.0 - 0.25 * tfac) as f32);
            for px in ac.as_chunks_mut::<3>().0 {
                px[0] *= mr;
                px[2] *= mb;
            }
        } else if ct > 6500 {
            let tfac = (ct - 6500) as f64 / 3500.0;
            let (mb, mr) = ((1.0 + 0.25 * tfac) as f32, (1.0 - 0.20 * tfac) as f32);
            for px in ac.as_chunks_mut::<3>().0 {
                px[2] *= mb;
                px[0] *= mr;
            }
        }
        if sg < 1.0 - 1e-3 {
            let (k0, k1, k2, sgf) = (0.299f64 as f32, 0.587f64 as f32, 0.114f64 as f32, sg as f32);
            for px in ac.as_chunks_mut::<3>().0 {
                let luma = k0 * px[0] + k1 * px[1] + k2 * px[2];
                for v in px.iter_mut() {
                    *v = luma + (*v - luma) * sgf;
                }
            }
        }
        let bg = p.brightness_gain.clamp(0.5, 3.0);
        if (bg - 1.0).abs() > 1e-3 {
            let bgf = bg as f32;
            for v in ac.iter_mut() {
                *v *= bgf;
            }
        }
        let g = (if p.gamma != 0.0 { p.gamma } else { 1.4 }).clamp(1.0, 3.0) as f32;
        for v in ac.iter_mut() {
            let x = v.clamp(0.0, 255.0).max(0.0);
            *v = 255.0f32 * (x / 255.0f32).powf(g);
        }
        let (rg, gg, bgn) = (
            p.red_gain.clamp(0.0, 2.0) as f32,
            p.green_gain.clamp(0.0, 2.0) as f32,
            p.blue_gain.clamp(0.0, 2.0) as f32,
        );
        for px in ac.as_chunks_mut::<3>().0 {
            px[0] *= rg;
            px[1] *= gg;
            px[2] *= bgn;
        }
        let br = p.brightness.clamp(0.0, 1.0);
        if br != 1.0 {
            let brf = br as f32;
            for v in ac.iter_mut() {
                *v *= brf;
            }
        }
        out.extend(ac.iter().map(|v| v.clamp(0.0, 255.0) as u8));

        if fixed_point {
            let mut key = p.clone();
            key.frame_dt = 0.0;
            self.static_key = Some(key);
            copy_bands(&mut self.static_bands, bands);
            self.static_out.clear();
            self.static_out.extend_from_slice(out);
            self.static_valid = true;
        }
        !out.is_empty()
    }

    /// `generate_preview_colors`: promedio ponderado por luma, orden espacial.
    pub fn preview(&mut self, bands: &Bands, counts: LedCounts) -> Preview {
        let mut pv = Preview::default();
        let sides: [(usize, usize, bool); 4] =
            [(0, counts.top, true), (1, counts.right, false), (2, counts.bottom, true), (3, counts.left, false)];
        for (s, n, horizontal) in sides {
            let out = match s {
                0 => &mut pv.top,
                1 => &mut pv.right,
                2 => &mut pv.bottom,
                _ => &mut pv.left,
            };
            let Some(band) = bands.get(s) else { continue };
            if n == 0 || band.is_empty() || band.bgra.len() < band.width * band.height * 4 {
                continue;
            }
            let (w, h) = (band.width, band.height);
            let length = if horizontal { w } else { h };
            for i in 0..n {
                let (a, b) = zone_bounds(i, n, length);
                let (cols, rows_) = if horizontal { (a..b, 0..h) } else { (0..w, a..b) };
                if cols.is_empty() || rows_.is_empty() {
                    out.push([0, 0, 0]);
                    continue;
                }
                for v in self.pv.iter_mut() {
                    v.clear();
                }
                for y in rows_ {
                    for x in cols.clone() {
                        let o = (y * w + x) * 4;
                        let (bb, gg, rr) = (band.bgra[o], band.bgra[o + 1], band.bgra[o + 2]);
                        let l = luma_bgr(bb, gg, rr);
                        self.pv[0].push(l);
                        self.pv[1].push(f64::from(rr) * l);
                        self.pv[2].push(f64::from(gg) * l);
                        self.pv[3].push(f64::from(bb) * l);
                    }
                }
                let ls = pairwise(&self.pv[0]);
                let mean = ls / self.pv[0].len() as f64;
                if mean < LUMA_THRESHOLD || ls < 1e-6 {
                    out.push([0, 0, 0]);
                } else {
                    let wr = pairwise(&self.pv[1]) / ls;
                    let wg = pairwise(&self.pv[2]) / ls;
                    let wb = pairwise(&self.pv[3]) / ls;
                    out.push([wr as u8, wg as u8, wb as u8]);
                }
            }
        }
        pv
    }
}

fn copy_bands(dst: &mut Bands, src: &Bands) {
    for i in 0..4 {
        match (dst.slot(i).as_mut(), src.get(i)) {
            (Some(d), Some(s)) => d.copy_from(s),
            (_, Some(s)) => *dst.slot(i) = Some(s.clone()),
            (_, None) => *dst.slot(i) = None,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::Value;
    use std::path::PathBuf;

    fn fixtures() -> PathBuf {
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests").join("fixtures")
    }

    fn jf(v: &Value, k: &str, d: f64) -> f64 {
        v.get(k).and_then(Value::as_f64).unwrap_or(d)
    }
    fn jb(v: &Value, k: &str) -> bool {
        v.get(k).and_then(Value::as_bool).unwrap_or(false)
    }
    fn ju(v: &Value, k: &str) -> usize {
        v.get(k).and_then(Value::as_u64).unwrap_or(0) as usize
    }

    fn params(v: &Value) -> ExtractParams {
        ExtractParams {
            counts: LedCounts {
                top: ju(v, "top_n"),
                right: ju(v, "right_n"),
                bottom: ju(v, "bottom_n"),
                left: ju(v, "left_n"),
            },
            top_inv: jb(v, "top_inv"),
            right_inv: jb(v, "right_inv"),
            bottom_inv: jb(v, "bottom_inv"),
            left_inv: jb(v, "left_inv"),
            brightness: jf(v, "brightness", 1.0),
            saturation: jf(v, "saturation", 1.0),
            smoothing: jf(v, "smoothing", 0.15) * 0.45,
            frame_dt: 0.05,
            blur: jf(v, "blur", 0.0),
            gamma: jf(v, "gamma", 1.4),
            brightness_gain: jf(v, "brightness_gain", 1.0),
            saturation_gain: jf(v, "saturation_gain", 1.0),
            color_temp: jf(v, "color_temp", 6500.0) as i64,
            red_gain: jf(v, "red_gain", 1.0),
            green_gain: jf(v, "green_gain", 1.0),
            blue_gain: jf(v, "blue_gain", 1.0),
        }
    }

    fn load_band(bin: &[u8], d: &Value) -> Option<Band> {
        if d.is_null() {
            return None;
        }
        let (w, h, off) = (ju(d, "w"), ju(d, "h"), ju(d, "off"));
        let mut band = Band::default();
        band.resize(w, h);
        for i in 0..w * h {
            let s = off + i * 3;
            band.bgra[i * 4..i * 4 + 4].copy_from_slice(&[bin[s], bin[s + 1], bin[s + 2], 255]);
        }
        Some(band)
    }

    /// Resultado de recorrer todos los fixtures: (frames, bytes distintos, max dif, hits estaticos).
    fn run(shortcut: bool) -> (usize, usize, usize, i32, u64, Vec<String>) {
        let cases: Vec<Value> = serde_json::from_slice(
            &std::fs::read(fixtures().join("extract_cases.json")).expect("extract_cases.json"),
        )
        .expect("json");
        let bin = std::fs::read(fixtures().join("extract_bands.bin")).expect("extract_bands.bin");
        let (mut frames, mut bad_out, mut bad_prev, mut maxd, mut hits) = (0, 0, 0usize, 0i32, 0u64);
        let mut bad_cases = Vec::new();
        for case in &cases {
            let mut ex = Extractor::new();
            ex.static_shortcut = shortcut;
            let mut p = ExtractParams {
                counts: LedCounts::default(),
                top_inv: false,
                right_inv: false,
                bottom_inv: false,
                left_inv: false,
                brightness: 1.0,
                saturation: 1.0,
                smoothing: 0.0,
                frame_dt: 0.0,
                blur: 0.0,
                gamma: 1.4,
                brightness_gain: 1.0,
                saturation_gain: 1.0,
                color_temp: 6500,
                red_gain: 1.0,
                green_gain: 1.0,
                blue_gain: 1.0,
            };
            let mut out = Vec::new();
            let name = case["name"].as_str().unwrap_or("?").to_string();
            let mut case_bad = false;
            for (fi, fr) in case["frames"].as_array().expect("frames").iter().enumerate() {
                if !fr["params"].is_null() {
                    p = params(&fr["params"]);
                }
                if jb(fr, "reset") {
                    ex.reset_zone_state();
                }
                let mut bands = Bands::default();
                for s in 0..4 {
                    *bands.slot(s) = load_band(&bin, &fr["bands"][crate::capture::SIDE_NAMES[s]]);
                }
                let ok = ex.extract(&bands, &p, &mut out);
                let exp = hex_decode(fr["out"].as_str().unwrap_or(""));
                if !ok {
                    out.clear();
                }
                frames += 1;
                if out.len() != exp.len() {
                    bad_out += out.len().max(exp.len());
                    case_bad = true;
                    eprintln!("{name} frame {fi}: longitud {} != {}", out.len(), exp.len());
                } else {
                    for (a, b) in out.iter().zip(&exp) {
                        if a != b {
                            bad_out += 1;
                            case_bad = true;
                            maxd = maxd.max((i32::from(*a) - i32::from(*b)).abs());
                        }
                    }
                }
                let pv = ex.preview(&bands, p.counts).to_json();
                let expv = &fr["preview"];
                if pv != *expv {
                    bad_prev += 1;
                    case_bad = true;
                    eprintln!("{name} frame {fi}: preview distinto\n rust={pv}\n py  ={expv}");
                }
            }
            hits += ex.static_hits;
            if case_bad {
                bad_cases.push(name);
            }
        }
        (frames, bad_out, bad_prev, maxd, hits, bad_cases)
    }

    fn hex_decode(s: &str) -> Vec<u8> {
        (0..s.len() / 2).map(|i| u8::from_str_radix(&s[i * 2..i * 2 + 2], 16).unwrap_or(0)).collect()
    }

    #[test]
    fn extract_y_preview_identicos_a_python() {
        let (frames, bad_out, bad_prev, maxd, hits, bad_cases) = run(true);
        eprintln!(
            "frames={frames} bytes_distintos={bad_out} (max dif {maxd}) previews_distintos={bad_prev} aciertos_estaticos={hits}"
        );
        assert!(hits > 0, "el atajo estatico no se ejercito");
        assert!(bad_cases.is_empty(), "casos distintos: {bad_cases:?}");
        assert_eq!(bad_out, 0);
        assert_eq!(bad_prev, 0);
    }

    #[test]
    fn atajo_estatico_no_cambia_la_salida() {
        let (_, bad_out, bad_prev, _, hits, bad_cases) = run(false);
        assert_eq!(hits, 0);
        assert!(bad_cases.is_empty(), "{bad_cases:?}");
        assert_eq!((bad_out, bad_prev), (0, 0));
    }

    #[test]
    fn entradas_degeneradas_no_entran_en_panico() {
        let mut ex = Extractor::new();
        let mut out = Vec::new();
        let p = params(&serde_json::json!({"top_n": 5, "right_n": 3, "left_n": 4, "bottom_n": 2}));
        // sin bandas
        assert!(!ex.extract(&Bands::default(), &p, &mut out));
        // banda vacia / buffer corto
        let mut bands = Bands {
            top: Some(Band { width: 10, height: 2, bgra: vec![0; 8] }),
            right: Some(Band { width: 0, height: 5, bgra: vec![] }),
            ..Default::default()
        };
        assert!(!ex.extract(&bands, &p, &mut out));
        assert_eq!(ex.preview(&bands, p.counts), Preview::default());
        // banda diminuta con muchos LEDs
        let mut b1 = Band::default();
        b1.resize(1, 1);
        bands.top = Some(b1);
        let _ = ex.extract(&bands, &p, &mut out);
    }
}
