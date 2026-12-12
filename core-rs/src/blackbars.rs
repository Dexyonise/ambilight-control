//! Port de `_apply_blackbars` y del reaplicado del recorte confirmado de
//! `_tick_capture` (`core/core_process.py`): deteccion de barras negras
//! superior/inferior con validacion temporal.

use crate::capture::{Band, CaptureSource, Region, Req};
use crate::config::{get_f64, get_i64, get_str};
use crate::npcompat::{pairwise, percentile_linear, round_half_even};
use serde_json::Value;

/// Cada cuantos frames se vuelve a sondear (el resto reaplica el ultimo recorte).
pub const PROBE_EVERY: u32 = 15;

#[derive(Default)]
pub struct BlackBars {
    confirmed: Option<(i64, i64)>,
    candidate: Option<(i64, i64)>,
    stable: i64,
    unknown: i64,
    inconsist: i64,
    probe_counter: u32,
    top: Band,
    bot: Band,
    luma: Vec<f64>,
    sorted: Vec<f64>,
}

impl BlackBars {
    /// Estado nuevo (`CMD_START`).
    pub fn reset(&mut self) {
        self.confirmed = None;
        self.candidate = None;
        self.stable = 0;
        self.unknown = 0;
        self.inconsist = 0;
    }

    /// Contador de sonda a 0 (inicio del hilo de captura).
    pub fn reset_counter(&mut self) {
        self.probe_counter = 0;
    }

    /// Logica de `_tick_capture`: sonda cada 15 frames o hasta tener un recorte
    /// confirmado; entre sondas reaplica el ultimo confirmado.
    pub fn tick(&mut self, cap: &mut dyn CaptureSource, region: Region, cfg: &Value) -> Region {
        self.probe_counter += 1;
        if self.probe_counter >= PROBE_EVERY || self.confirmed.is_none() {
            self.probe_counter = 0;
            self.apply(cap, region, cfg)
        } else if let Some((top_c, bot_c)) = self.confirmed {
            let border = get_i64(cfg, "blackbars_border", 2).max(0);
            let (l, t, w, h) = (region.left as i64, region.top as i64, region.width as i64, region.height as i64);
            let top_c = (h - 8).min(top_c + border);
            let bot_c = (h - 8 - top_c).min(bot_c + border);
            let new_h = h - top_c - bot_c;
            if new_h >= 16 { make_region(l, t + top_c, w, new_h).unwrap_or(region) } else { region }
        } else {
            region
        }
    }

    /// Filas negras desde arriba (`from_top`) o abajo de la sonda.
    fn black_rows(&mut self, which_top: bool, from_top: bool, thr: f64, osd: bool, probe: i64) -> i64 {
        let band = if which_top { &self.top } else { &self.bot };
        let (w, h) = (band.width, band.height);
        if w == 0 || h == 0 || band.bgra.len() < w * h * 4 {
            return 0;
        }
        // row_mean[i] por fila (luma.mean(axis=1) u OSD: percentil 30)
        let mut means: Vec<f64> = Vec::with_capacity(h);
        for row in band.bgra.chunks_exact(w * 4).take(h) {
            self.luma.clear();
            self.luma.extend(
                row.as_chunks::<4>().0
                    .iter()
                    .map(|px| 0.114 * f64::from(px[0]) + 0.587 * f64::from(px[1]) + 0.299 * f64::from(px[2])),
            );
            means.push(if osd {
                percentile_linear(&self.luma, 30.0, &mut self.sorted)
            } else {
                pairwise(&self.luma) / w as f64
            });
        }
        let mut n = 0i64;
        if from_top {
            for &v in &means {
                if v <= thr {
                    n += 1;
                } else {
                    break;
                }
            }
        } else {
            for &v in means.iter().rev() {
                if v <= thr {
                    n += 1;
                } else {
                    break;
                }
            }
        }
        round_half_even(n as f64 * (probe as f64 / (h.max(1)) as f64))
    }

    /// `_apply_blackbars`.
    pub fn apply(&mut self, cap: &mut dyn CaptureSource, region: Region, cfg: &Value) -> Region {
        let thr = get_f64(cfg, "blackbars_threshold", 0.12) * 255.0;
        let mode = get_str(cfg, "blackbars_mode", "Predeterminado");
        let mode = if mode.is_empty() { "Predeterminado" } else { mode };
        let osd = mode == "OSD";
        let need_stable = get_i64(cfg, "blackbars_stable", 10).max(1);
        let max_unknown = get_i64(cfg, "blackbars_unknown", 200).max(1);
        let max_inconsist = get_i64(cfg, "blackbars_inconsist", 5).max(1);
        let border = get_i64(cfg, "blackbars_border", 2).max(0);

        let (l, t, w, h) = (region.left as i64, region.top as i64, region.width as i64, region.height as i64);
        if w < 16 || h < 16 {
            return region;
        }
        let probe = 4.max(48.min(h / 8));
        let pw = w.min(320);
        // Sonda GDI de las franjas superior e inferior
        let (l32, w32, p32, pw32) = (l as i32, w as i32, probe as i32, pw as i32);
        let q_top = Req { sx: l32, sy: t as i32, sw: w32, sh: p32, dw: pw32, dh: p32 };
        let q_bot = Req { sy: (t + h - probe) as i32, ..q_top };
        let ok_top = cap.grab_scaled(q_top, &mut self.top);
        let ok_bot = cap.grab_scaled(q_bot, &mut self.bot);
        if !ok_top || !ok_bot {
            self.unknown += 1;
            if self.unknown > max_unknown {
                self.candidate = None;
                self.stable = 0;
            }
            return region;
        }

        let top_c = self.black_rows(true, true, thr, osd, probe).min(h * 40 / 100);
        let bot_c = self.black_rows(false, false, thr, osd, probe).min(h * 40 / 100);
        let candidate = (top_c, bot_c);

        match self.candidate {
            None => {
                self.candidate = Some(candidate);
                self.stable = 1;
                self.inconsist = 0;
                self.unknown = 0;
            }
            Some((ct, cb)) => {
                if (ct - top_c).abs() <= 2 && (cb - bot_c).abs() <= 2 {
                    self.stable += 1;
                    self.inconsist = 0;
                    self.unknown = 0;
                } else {
                    self.inconsist += 1;
                    if self.inconsist > max_inconsist {
                        self.candidate = Some(candidate);
                        self.stable = 1;
                        self.inconsist = 0;
                    } else {
                        self.unknown += 1;
                    }
                }
            }
        }
        if self.stable >= need_stable && self.candidate.is_some() {
            self.confirmed = self.candidate;
        }
        if self.unknown > max_unknown {
            // Timeout: mantener confirmado, descartar candidato
            self.candidate = None;
            self.stable = 0;
            self.unknown = 0;
        }
        let Some((top_c, bot_c)) = self.confirmed else { return region };
        // Borde de seguridad hacia el contenido
        let top_c = (h - 8).min(top_c + border);
        let bot_c = (h - 8 - top_c).min(bot_c + border);
        let new_h = h - top_c - bot_c;
        if new_h < 16 {
            return region;
        }
        make_region(l, t + top_c, w, new_h).unwrap_or(region)
    }
}

fn make_region(l: i64, t: i64, w: i64, h: i64) -> Option<Region> {
    Some(Region {
        left: i32::try_from(l).ok()?,
        top: i32::try_from(t).ok()?,
        width: i32::try_from(w).ok()?,
        height: i32::try_from(h).ok()?,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::capture::{Bands, ExtractParams, LedCounts, Preview, Sides};
    use std::path::PathBuf;

    /// Captura de pruebas: devuelve sondas pregrabadas en orden.
    struct Stub {
        queue: std::collections::VecDeque<Option<Band>>,
    }
    impl CaptureSource for Stub {
        fn set_capture_mode(&mut self, _: &str) {}
        fn set_expected_fps(&mut self, _: f64) {}
        fn resolve_region(&mut self, r: Option<Region>, _: i64) -> Option<Region> {
            r
        }
        fn capture_region(&mut self, _: Region, _: i64, _: Sides) -> bool {
            false
        }
        fn grab_scaled(&mut self, _: Req, out: &mut Band) -> bool {
            match self.queue.pop_front() {
                Some(Some(b)) => {
                    *out = b;
                    true
                }
                _ => false,
            }
        }
        fn extract_led_colors(&mut self, _: &ExtractParams, _: &mut Vec<u8>) -> bool {
            false
        }
        fn generate_preview_colors(&mut self, _: LedCounts) -> Preview {
            Preview::default()
        }
        fn reset_fail_counters(&mut self) {}
        fn reset_zone_state(&mut self) {}
        fn release(&mut self) {}
    }

    fn load(bin: &[u8], d: &Value) -> Band {
        let (w, h, off) = (d["w"].as_u64().unwrap_or(0) as usize, d["h"].as_u64().unwrap_or(0) as usize, d["off"].as_u64().unwrap_or(0) as usize);
        let mut b = Band::default();
        b.resize(w, h);
        for i in 0..w * h {
            let s = off + i * 3;
            b.bgra[i * 4..i * 4 + 4].copy_from_slice(&[bin[s], bin[s + 1], bin[s + 2], 255]);
        }
        b
    }

    #[test]
    fn barras_negras_identicas_a_python() {
        let dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests").join("fixtures");
        let cases: Vec<Value> =
            serde_json::from_slice(&std::fs::read(dir.join("blackbars_cases.json")).expect("json")).expect("parse");
        let bin = std::fs::read(dir.join("blackbars_probes.bin")).expect("bin");
        let mut steps_total = 0;
        let mut distintos = 0;
        for case in &cases {
            let cfg = &case["cfg"];
            let r = case["region"].as_array().expect("region");
            let reg = Region {
                left: r[0].as_i64().unwrap_or(0) as i32,
                top: r[1].as_i64().unwrap_or(0) as i32,
                width: r[2].as_i64().unwrap_or(0) as i32,
                height: r[3].as_i64().unwrap_or(0) as i32,
            };
            let mut bb = BlackBars::default();
            for (si, st) in case["steps"].as_array().expect("steps").iter().enumerate() {
                let mut stub = Stub { queue: Default::default() };
                if st["fail"].as_bool().unwrap_or(false) {
                    stub.queue.push_back(None);
                } else {
                    stub.queue.push_back(Some(load(&bin, &st["top"])));
                    stub.queue.push_back(Some(load(&bin, &st["bot"])));
                }
                let got = bb.apply(&mut stub, reg, cfg);
                let exp = st["result"].as_array().expect("result");
                let exp = [exp[0].as_i64().unwrap_or(0), exp[1].as_i64().unwrap_or(0), exp[2].as_i64().unwrap_or(0), exp[3].as_i64().unwrap_or(0)];
                let g = [got.left as i64, got.top as i64, got.width as i64, got.height as i64];
                let conf = bb.confirmed.map(|(a, b)| vec![a, b]);
                let expc = st["confirmed"].as_array().map(|a| a.iter().map(|v| v.as_i64().unwrap_or(0)).collect::<Vec<_>>());
                let cand = bb.candidate.map(|(a, b)| vec![a, b]);
                let expcand = st["candidate"].as_array().map(|a| a.iter().map(|v| v.as_i64().unwrap_or(0)).collect::<Vec<_>>());
                steps_total += 1;
                if g != exp
                    || conf != expc
                    || cand != expcand
                    || bb.stable != st["stable"].as_i64().unwrap_or(-1)
                    || bb.unknown != st["unknown"].as_i64().unwrap_or(-1)
                    || bb.inconsist != st["inconsist"].as_i64().unwrap_or(-1)
                {
                    distintos += 1;
                    eprintln!("{} paso {si}: rust {g:?} {conf:?} {cand:?} s{} u{} i{} / py {exp:?} {expc:?} {expcand:?} {st}", case["name"], bb.stable, bb.unknown, bb.inconsist);
                }
            }
        }
        eprintln!("barras negras: pasos={steps_total} distintos={distintos}");
        assert_eq!(distintos, 0);
        let _ = Bands::default();
    }
}
