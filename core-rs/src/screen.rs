//! `ScreenCapture` (`core/capture.py`): resolucion de monitor/region, captura
//! de bandas por GDI o DXGI, contadores de fallos, resumen periodico en el log
//! y extraccion de colores. Implementa `CaptureSource`.
//!
//! Seleccion de motor: `gdi` y `dxgi` son manuales; `auto` consulta un
//! `BackendPolicy`: la fase 3 usa `game_detector::HybridPolicy` (detector de
//! juegos + `HybridSwitch`); se puede cambiar con `ScreenCapture::set_policy`.

use crate::capture::{Band, Bands, CaptureSource, ExtractParams, LedCounts, Preview, Region, Req, Sides};
use crate::device::LogFn;
use crate::dxgi::Dxgi;
use crate::extract::Extractor;
use crate::game_detector::HybridPolicy;
use crate::game_os::WinOs;
use crate::gdi::GdiGrabber;
use crate::monitors;
use std::time::{Duration, Instant};

/// Profundidad maxima de franja (px fuente). Poco profunda = color del borde real.
const CAPTURE_DEPTH: i64 = 28;
/// Maximo de muestras en el eje largo al capturar.
const CAPTURE_MAX_LONG: i64 = 256;
/// Refresco de la lista de monitores (mss cachea `monitors` de por vida).
const MON_TTL: Duration = Duration::from_secs(10);
/// Resumen "todo normal" como mucho cada 30 min.
const SUMMARY_HEARTBEAT: Duration = Duration::from_secs(1800);

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Backend {
    Gdi,
    Dxgi,
}

impl Backend {
    pub fn name(self) -> &'static str {
        match self {
            Backend::Gdi => "GDI",
            Backend::Dxgi => "DXGI",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Mode {
    Auto,
    Gdi,
    Dxgi,
}

impl Mode {
    fn label(self) -> &'static str {
        match self {
            Mode::Auto => "Automático (híbrido)",
            Mode::Gdi => "GDI",
            Mode::Dxgi => "DXGI",
        }
    }

    fn parse(s: &str) -> Mode {
        match s.to_lowercase().as_str() {
            "gdi" => Mode::Gdi,
            "dxgi" => Mode::Dxgi,
            _ => Mode::Auto,
        }
    }
}

/// Punto de enganche del modo `auto` (`game_detector::HybridPolicy`).
/// Se consulta como `_update_backend` de Python en modo auto.
pub trait BackendPolicy: Send {
    /// Devuelve el motor deseado y el motivo para el log, o `None` para mantener el actual.
    /// `current` es el motor vigente (`None` antes del primer frame).
    fn decide(&mut self, region: Region, now: Instant, current: Option<Backend>) -> Option<(Backend, String)>;
    /// Cambio de modo: olvidar veredictos y temporizadores (`_switch.reset()`).
    fn reset(&mut self);
    /// (juegos activos, ignorados) para el resumen de 60 s.
    fn verdict(&self) -> (usize, Vec<String>) {
        (0, Vec::new())
    }
}

#[derive(Default)]
struct Stats {
    t0: Option<Instant>,
    dxgi: u64,
    gdi: u64,
    fallback: u64,
    /// Motores vistos en la ventana (bit 0 GDI, bit 1 DXGI).
    backends: u8,
    /// Recuentos de juegos vistos en la ventana.
    games: Vec<usize>,
}

pub struct ScreenCapture {
    log: LogFn,
    mons: Vec<Region>,
    mons_t: Option<Instant>,
    gdi: GdiGrabber,
    gdi_bands: Bands,
    dxgi: Option<Dxgi>,
    /// Las ultimas bandas validas vienen de DXGI (`true`) o de GDI.
    bands_from_dxgi: bool,
    extractor: Extractor,
    cap_fail_count: u64,
    cap_fail_last_log: Option<Instant>,
    mode: Mode,
    backend: Option<Backend>,
    policy: Box<dyn BackendPolicy>,
    dxgi_fallback_logged: bool,
    dxgi_fallback_since: Option<Instant>,
    stats: Stats,
    last_summary_log: Option<Instant>,
    expected_fps: f64,
    /// Motor que produjo el ultimo frame (diagnostico: `--dump-bands`).
    pub last_frame_backend: Option<Backend>,
}

impl ScreenCapture {
    pub fn new(log: LogFn) -> Self {
        monitors::set_dpi_awareness();
        ScreenCapture {
            log: log.clone(),
            mons: Vec::new(),
            mons_t: None,
            gdi: GdiGrabber::default(),
            gdi_bands: Bands::default(),
            dxgi: None,
            bands_from_dxgi: false,
            extractor: Extractor::new(),
            cap_fail_count: 0,
            cap_fail_last_log: None,
            mode: Mode::Auto,
            backend: None,
            policy: Box::new(HybridPolicy::new(log.clone(), Box::new(WinOs::new))),
            dxgi_fallback_logged: false,
            dxgi_fallback_since: None,
            stats: Stats::default(),
            last_summary_log: None,
            expected_fps: 0.0,
            last_frame_backend: None,
        }
    }

    /// Sustituye la politica de `auto` (fase 3).
    #[allow(dead_code)]
    pub fn set_policy(&mut self, p: Box<dyn BackendPolicy>) {
        self.policy = p;
    }

    /// Ultimas bandas validas (para diagnostico).
    pub fn bands(&self) -> &Bands {
        match (self.bands_from_dxgi, self.dxgi.as_ref()) {
            (true, Some(d)) => &d.bands,
            _ => &self.gdi_bands,
        }
    }

    fn lg(&self, msg: &str, level: &str) {
        (self.log)(msg, level);
    }

    /// Lista de monitores renovada cada 10 s (`_get_mss`).
    fn monitors(&mut self) -> &[Region] {
        let now = Instant::now();
        let stale = self.mons_t.is_none_or(|t| now.duration_since(t) >= MON_TTL);
        if stale || self.mons.is_empty() {
            self.mons = monitors::enumerate();
            self.mons_t = Some(now);
        }
        &self.mons
    }

    fn backend_or_gdi(&self) -> Backend {
        self.backend.unwrap_or(Backend::Gdi)
    }

    // ------------------------------------------------ Seleccion de backend

    fn update_backend(&mut self, region: Region) {
        match self.mode {
            Mode::Gdi => self.set_backend(Backend::Gdi, "modo manual"),
            Mode::Dxgi => self.set_backend(Backend::Dxgi, "modo manual"),
            Mode::Auto => {
                let now = Instant::now();
                if let Some((b, why)) = self.policy.decide(region, now, self.backend) {
                    self.set_backend(b, &why);
                }
            }
        }
    }

    fn set_backend(&mut self, new: Backend, why: &str) {
        let old = self.backend;
        if Some(new) == old {
            return;
        }
        if new == Backend::Gdi
            && let Some(d) = self.dxgi.as_mut()
        {
            // Liberar duplicacion/D3D11 durante el juego: cero coste DXGI
            d.release();
        }
        self.backend = Some(new);
        self.dxgi_fallback_logged = false;
        self.dxgi_fallback_since = None;
        let src = old.map(|b| b.name()).unwrap_or("inicio");
        self.lg(&format!("[Capture] Motor: {src} -> {} (motivo: {why})", new.name()), "INFO");
    }

    /// Metrica agregada: un resumen por minuto como maximo, nunca una linea por frame.
    fn note_frame(&mut self, b: Backend) {
        let now = Instant::now();
        let cur = self.backend_or_gdi();
        let (games, excluded) = self.policy.verdict();
        let st = &mut self.stats;
        let t0 = *st.t0.get_or_insert(now);
        match b {
            Backend::Dxgi => st.dxgi += 1,
            Backend::Gdi => st.gdi += 1,
        }
        st.backends |= match cur {
            Backend::Gdi => 1,
            Backend::Dxgi => 2,
        };
        if !st.games.contains(&games) {
            st.games.push(games);
        }
        let span = now.duration_since(t0).as_secs_f64();
        if span < 60.0 {
            return;
        }
        let n = st.dxgi + st.gdi;
        let fps = n as f64 / span;
        // La app pasa dias encendida: el resumen solo se escribe si el minuto
        // tuvo algo que contar; si todo fue normal, uno cada 30 min (latido).
        let notable = st.fallback > 0
            || st.backends.count_ones() > 1
            || st.games.len() > 1
            || (self.expected_fps > 0.0 && fps < 0.9 * self.expected_fps);
        let due = self.last_summary_log.is_none_or(|t| now.duration_since(t) >= SUMMARY_HEARTBEAT);
        if notable || due {
            self.last_summary_log = Some(now);
            let mut msg = format!(
                "[Capture] Resumen 60 s: motor {} ({}), {fps:.1} FPS efectivos, frames DXGI {} / GDI {}, fallbacks DXGI->GDI {}, juegos {games}",
                self.backend_or_gdi().name(),
                self.mode.label(),
                self.stats.dxgi,
                self.stats.gdi,
                self.stats.fallback,
            );
            if !excluded.is_empty() {
                msg.push_str(&format!(", ignorados {}", excluded.join(", ")));
            }
            if !notable {
                msg.push_str(" (sin incidencias, próximo en 30 min)");
            }
            self.lg(&msg, "INFO");
        }
        self.stats = Stats { t0: Some(now), ..Default::default() };
    }

    // ------------------------------------------------------ Captura de bandas

    /// Capturas de franjas de borde SIN cursor (solo lados pedidos).
    fn capture_bands(&mut self, region: Region, sides: Sides) -> bool {
        let (l, t, w, h) = (region.left as i64, region.top as i64, region.width as i64, region.height as i64);
        if w <= 0 || h <= 0 {
            return false;
        }
        let mut d = 6.max(CAPTURE_DEPTH.min(h * 4 / 100).min(w * 4 / 100));
        d = d.min(1.max(h / 2)).min(1.max(w / 2));
        let want = [sides.top, sides.right, sides.bottom, sides.left];
        if !want.iter().any(|&s| s) {
            // `{k: None}`: no hay nada que capturar; no es un fallo
            self.gdi_bands = Bands::default();
            self.bands_from_dxgi = false;
            return true;
        }
        // (sx, sy, sw, sh) por lado; destino segun `_capture_bands`
        let src: [(i64, i64, i64, i64); 4] = [(l, t, w, d), (l + w - d, t, d, h), (l, t + h - d, w, d), (l, t, d, h)];
        let mut reqs: [Option<Req>; 4] = [None; 4];
        for i in 0..4 {
            if !want[i] {
                continue;
            }
            let (sx, sy, sw, sh) = src[i];
            let (dw, dh) = if i == 0 || i == 2 {
                (sw.min(CAPTURE_MAX_LONG), sh.min(d))
            } else {
                (sw.min(d), sh.min(CAPTURE_MAX_LONG))
            };
            let c = |v: i64| i32::try_from(v).ok();
            let (Some(sx), Some(sy), Some(sw), Some(sh), Some(dw), Some(dh)) =
                (c(sx), c(sy), c(sw), c(sh), c(dw), c(dh))
            else {
                self.note_capture_failure("capture bands error: region fuera de rango");
                return false;
            };
            reqs[i] = Some(Req { sx, sy, sw, sh, dw, dh });
        }

        if self.backend == Some(Backend::Dxgi) {
            if self.grab_dxgi(&reqs) {
                self.bands_from_dxgi = true;
                self.capture_ok();
                self.note_frame(Backend::Dxgi);
                self.last_frame_backend = Some(Backend::Dxgi);
                return true;
            }
            self.stats.fallback += 1;
        }

        // GDI: orden top, bottom, left, right como Python
        for i in [0usize, 2, 3, 1] {
            let Some(q) = reqs[i] else {
                *self.gdi_bands.slot(i) = None;
                continue;
            };
            let band = self.gdi_bands.slot(i).get_or_insert_with(Band::default);
            if !self.gdi.grab_scaled(q, band) {
                let name = crate::capture::SIDE_NAMES[i];
                self.note_capture_failure(&format!("capture banda '{name}' falló"));
                return false;
            }
        }
        self.bands_from_dxgi = false;
        // Exito: si antes fallaba, avisar una sola vez en INFO
        self.capture_ok();
        self.note_frame(Backend::Gdi);
        self.last_frame_backend = Some(Backend::Gdi);
        true
    }

    fn capture_ok(&mut self) {
        if self.cap_fail_count > 0 {
            self.lg("Captura de pantalla recuperada", "INFO");
        }
        self.cap_fail_count = 0;
    }

    /// Bandas via DXGI o `false` -> este frame va por GDI (fallback).
    fn grab_dxgi(&mut self, reqs: &[Option<Req>; 4]) -> bool {
        let log = self.log.clone();
        let dxgi = self.dxgi.get_or_insert_with(|| Dxgi::new(log));
        let out = dxgi.grab_bands(reqs);
        // Log solo si el fallback dura >1 s (el primer tick de cada sesion
        // siempre va por GDI mientras la primera copia GPU termina).
        let now = Instant::now();
        if !out {
            match self.dxgi_fallback_since {
                None => self.dxgi_fallback_since = Some(now),
                Some(t) => {
                    if !self.dxgi_fallback_logged && now.duration_since(t) >= Duration::from_secs(1) {
                        self.dxgi_fallback_logged = true;
                        self.lg("[Capture] DXGI sin frames: fallback GDI", "WARNING");
                    }
                }
            }
        } else {
            self.dxgi_fallback_since = None;
            if self.dxgi_fallback_logged {
                self.dxgi_fallback_logged = false;
                self.lg("[Capture] DXGI entregando frames de nuevo", "INFO");
            }
        }
        out
    }

    /// Log de fallo de captura agrupado: 1 linea/segundo con (xN).
    fn note_capture_failure(&mut self, msg: &str) {
        self.cap_fail_count += 1;
        let now = Instant::now();
        match self.cap_fail_last_log {
            None => {
                self.cap_fail_last_log = Some(now);
                self.lg(msg, "ERROR");
            }
            Some(t) if now.duration_since(t) >= Duration::from_secs(1) => {
                let n = self.cap_fail_count;
                self.cap_fail_count = 0;
                self.cap_fail_last_log = Some(now);
                let extra = if n > 1 { format!(" (×{n})") } else { String::new() };
                self.lg(&format!("{msg}{extra}"), "ERROR");
            }
            Some(_) => {}
        }
    }
}

impl CaptureSource for ScreenCapture {
    fn set_capture_mode(&mut self, mode: &str) {
        let m = Mode::parse(mode);
        if m == self.mode {
            return;
        }
        self.mode = m;
        self.lg(&format!("[Capture] Modo de captura: {}", m.label()), "INFO");
        self.policy.reset();
    }

    fn set_expected_fps(&mut self, fps: f64) {
        self.expected_fps = fps;
    }

    /// Region valida en coords virtuales. Preferencia: region UI > monitor.
    fn resolve_region(&mut self, region: Option<Region>, monitor_index: i64) -> Option<Region> {
        if let Some(r) = region
            && r.width > 0
            && r.height > 0
        {
            return Some(r);
        }
        let mons = self.monitors();
        monitors::pick(mons, monitor_index)
    }

    fn capture_region(&mut self, region: Region, _monitor_index: i64, sides: Sides) -> bool {
        self.update_backend(region);
        self.capture_bands(region, sides)
    }

    fn grab_scaled(&mut self, q: Req, out: &mut Band) -> bool {
        self.gdi.grab_scaled(q, out)
    }

    fn extract_led_colors(&mut self, params: &ExtractParams, out: &mut Vec<u8>) -> bool {
        // Campos disjuntos: bandas (GDI o DXGI) y extractor.
        let bands = match (self.bands_from_dxgi, self.dxgi.as_ref()) {
            (true, Some(d)) => &d.bands,
            _ => &self.gdi_bands,
        };
        self.extractor.extract(bands, params, out)
    }

    fn generate_preview_colors(&mut self, counts: LedCounts) -> Preview {
        let bands = match (self.bands_from_dxgi, self.dxgi.as_ref()) {
            (true, Some(d)) => &d.bands,
            _ => &self.gdi_bands,
        };
        self.extractor.preview(bands, counts)
    }

    fn reset_fail_counters(&mut self) {
        self.cap_fail_count = 0;
        self.cap_fail_last_log = None;
    }

    fn reset_zone_state(&mut self) {
        self.extractor.reset_zone_state();
    }

    fn release(&mut self) {
        self.gdi.release();
        if let Some(d) = self.dxgi.as_mut() {
            d.release();
        }
        self.mons.clear();
        self.mons_t = None;
    }
}
