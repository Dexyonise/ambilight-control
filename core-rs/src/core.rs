//! Port de `core/core_process.py` (`CoreProcess`): bucle de comandos, workers
//! de captura y LED, Color Full, patron de prueba, reconexion y logs.

use crate::blackbars::BlackBars;
use crate::capture::{CaptureSource, ExtractParams, LedCounts, Region, Sides};
use crate::config::{get_bool, get_f64, get_i64, get_i64_or, get_str};
use crate::device::{DeviceManager, DeviceScanner, LogFn, SendError};
use crate::ipc::{
    CMD_COLORFULL, CMD_CONFIG, CMD_QUIT, CMD_START, CMD_STOP, Command, LogAgg, Out,
};
use crate::led;
use crate::ledwatch::{late_wake, slow_capture, Event as WatchEvent, LedWatch};
use serde_json::{Value, json};
use std::collections::{HashSet, VecDeque};
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{Receiver, RecvTimeoutError};
use std::sync::{Arc, Condvar, Mutex, MutexGuard};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

pub const RECONNECT_S: f64 = 30.0;
pub const RECONNECT_REMIND_S: f64 = 300.0;

pub enum Event {
    Cmd(Command),
    /// Linea de stdin que no es un comando valido.
    Bad(String),
    /// stdin cerrado (la UI murio o cerro).
    Eof,
}

/// Bloqueo tolerante a envenenamiento (un panic en un hilo no debe tumbar al resto).
fn lock<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|e| e.into_inner())
}

// ------------------------------------------------------------------ Logger

pub struct Logger {
    out: Out,
    agg: Mutex<LogAgg>,
    t0: Instant,
}

impl Logger {
    pub fn new(out: Out) -> Self {
        Logger { out, agg: Mutex::new(LogAgg::default()), t0: Instant::now() }
    }

    pub fn send(&self, msg: &str, payload: Value) {
        self.out.send(msg, payload);
    }

    pub fn log(&self, msg: &str, level: &str) {
        let now = self.t0.elapsed().as_secs_f64();
        let emit = lock(&self.agg).process(msg, level, now);
        if let Some(text) = emit {
            self.out.send("log", json!([text, level]));
        }
    }
}

// ------------------------------------------------------------ Cola de frames

/// Cola de 2 con "el mas nuevo gana" (`queue.Queue(maxsize=2)` + descartes).
pub struct FrameQueue {
    q: Mutex<VecDeque<Vec<u8>>>,
    cv: Condvar,
}

impl FrameQueue {
    pub fn new() -> Self {
        FrameQueue { q: Mutex::new(VecDeque::new()), cv: Condvar::new() }
    }

    pub fn push(&self, frame: Vec<u8>) {
        let mut q = lock(&self.q);
        while q.len() >= 2 {
            q.pop_front();
        }
        q.push_back(frame);
        self.cv.notify_one();
    }

    /// Espera hasta `timeout` y devuelve el frame mas reciente (vaciando la cola).
    pub fn get_latest(&self, timeout: Duration) -> Option<Vec<u8>> {
        let q = lock(&self.q);
        let (mut q, _) = self
            .cv
            .wait_timeout_while(q, timeout, |q| q.is_empty())
            .unwrap_or_else(|e| e.into_inner());
        let latest = q.pop_back();
        q.clear();
        latest
    }

    pub fn drain(&self) {
        lock(&self.q).clear();
    }

    pub fn wake(&self) {
        self.cv.notify_all();
    }
}

// ----------------------------------------------------------------- Estado

#[derive(Default)]
struct LedState {
    target: Option<Vec<f32>>,
    display: Option<Vec<f32>>,
}

#[derive(Default)]
struct CapState {
    /// Ultimo frame RGB enviado (`_prev_colors` de Python).
    prev_colors: Option<Vec<u8>>,
    /// Buffer reutilizable de salida de `extract_led_colors`.
    out_buf: Vec<u8>,
    preview_counter: u64,
    fps_samples: Vec<f64>,
    last_fps_report: f64,
    null_warned: bool,
}

pub struct Shared {
    log: Arc<Logger>,
    running: AtomicBool,
    mode: Mutex<String>,
    config: Mutex<Value>,
    /// (intervalo de captura, intervalo LED) en segundos.
    intervals: Mutex<(f64, f64)>,
    led: Mutex<LedState>,
    cap_state: Mutex<CapState>,
    /// Estado de la deteccion de barras negras (vive en `CoreProcess` en Python).
    blackbars: Mutex<BlackBars>,
    queue: FrameQueue,
    device: Mutex<DeviceManager>,
    scanner: DeviceScanner,
    perm_denied: Arc<Mutex<HashSet<String>>>,
    reconnecting: AtomicBool,
    reconnect_lock: Mutex<()>,
    quit: (Mutex<bool>, Condvar),
    capture: Mutex<Box<dyn CaptureSource>>,
    clock: Instant,
}

impl Shared {
    fn log(&self, msg: &str, level: &str) {
        self.log.log(msg, level);
    }

    fn mode_is(&self, m: &str) -> bool {
        *lock(&self.mode) == m
    }

    fn is_running(&self) -> bool {
        self.running.load(Ordering::SeqCst)
    }

    fn now_s(&self) -> f64 {
        self.clock.elapsed().as_secs_f64()
    }

    /// Espera `dur`; devuelve true si se pidio cerrar el core.
    fn quit_wait(&self, dur: Duration) -> bool {
        let (m, cv) = &self.quit;
        let g = lock(m);
        let (g, _) = cv.wait_timeout_while(g, dur, |q| !*q).unwrap_or_else(|e| e.into_inner());
        *g
    }

    fn set_quit(&self) {
        let (m, cv) = &self.quit;
        *lock(m) = true;
        cv.notify_all();
    }
}

fn wait_until(deadline: Instant, stop: &AtomicBool) {
    // Un solo sleep largo + micro-ajustes finales (sin spin).
    while !stop.load(Ordering::SeqCst) {
        let now = Instant::now();
        if now >= deadline {
            return;
        }
        let remaining = deadline - now;
        if remaining > Duration::from_millis(3) {
            thread::sleep(remaining - Duration::from_millis(1));
        } else {
            thread::sleep(remaining.min(Duration::from_millis(2)));
        }
    }
}

fn panic_text(e: Box<dyn std::any::Any + Send>) -> String {
    if let Some(s) = e.downcast_ref::<&str>() {
        s.to_string()
    } else if let Some(s) = e.downcast_ref::<String>() {
        s.clone()
    } else {
        "panic".to_string()
    }
}

// ------------------------------------------------------------ Envio / tira

fn send_frame(sh: &Arc<Shared>, rgb: &[u8]) {
    let res = {
        let mut dev = lock(&sh.device);
        if !dev.is_connected() {
            return;
        }
        dev.send_frame(rgb)
    };
    match res {
        Ok(_) => {}
        Err(SendError::Timeout) => {
            lock(&sh.device).reset_output_buffer();
            // Frame posiblemente cortado a medias: puede verse como parpadeo.
            sh.log("Envío a la tira atascado (>100 ms): búfer purgado, frame perdido", "WARNING");
        }
        Err(SendError::Other(e)) => on_device_lost(sh, &format!("Serial error: {e}")),
    }
}

fn send_black(sh: &Arc<Shared>) {
    let _ = lock(&sh.device).send_black();
}

fn send_colorfull(sh: &Arc<Shared>) {
    let cfg = lock(&sh.config).clone();
    let rgb = led::colorfull_frame(&cfg);
    if !rgb.is_empty() {
        send_frame(sh, &rgb);
    }
}

struct ReconnectGuard(Arc<Shared>);
impl Drop for ReconnectGuard {
    fn drop(&mut self) {
        self.0.reconnecting.store(false, Ordering::SeqCst);
    }
}

/// Cierra el puerto, avisa a la UI y arranca los reintentos (una sola vez).
fn on_device_lost(sh: &Arc<Shared>, reason: &str) {
    let _g = lock(&sh.reconnect_lock);
    if sh.reconnecting.load(Ordering::SeqCst) {
        return;
    }
    sh.log(
        &format!("{reason} — tira desconectada, reintento en {} s", RECONNECT_S as i64),
        "ERROR",
    );
    lock(&sh.device).disconnect(); // libera COMx para reabrirlo
    sh.log.send("device", json!([false, "", ""]));
    sh.reconnecting.store(true, Ordering::SeqCst);
    let sh2 = Arc::clone(sh);
    let spawned = thread::Builder::new().name("DeviceReconnect".into()).spawn(move || {
        let _guard = ReconnectGuard(Arc::clone(&sh2));
        reconnect_worker(&sh2);
    });
    if spawned.is_err() {
        sh.reconnecting.store(false, Ordering::SeqCst);
    }
}

/// Reintenta cada 30 s hasta reconectar o cerrar el core.
fn reconnect_worker(sh: &Arc<Shared>) {
    let mut attempts: u64 = 0;
    let mut last_remind = Instant::now();
    while !sh.quit_wait(Duration::from_secs_f64(RECONNECT_S)) {
        attempts += 1;
        lock(&sh.perm_denied).clear(); // un "ocupado" puntual no es para siempre
        let devices = sh.scanner.scan_devices(true);
        if let Some(first) = devices.into_iter().next() {
            let (ok, mp) = {
                let mut dev = lock(&sh.device);
                let ok = dev.connect(first);
                (ok, dev.model_and_port())
            };
            if ok && let Some((model, port)) = mp {
                sh.log(&format!("Tira reconectada: {model} ({port}) tras {attempts} intento(s)"), "INFO");
                sh.log.send("device", json!([true, model, port]));
                return;
            }
        }
        if last_remind.elapsed().as_secs_f64() >= RECONNECT_REMIND_S {
            last_remind = Instant::now();
            sh.log(
                &format!(
                    "Tira sin conexión: {attempts} intentos, sigo reintentando cada {} s",
                    RECONNECT_S as i64
                ),
                "WARNING",
            );
        }
    }
}

// ------------------------------------------------------------------ Workers

pub fn counts_from_cfg(cfg: &Value) -> LedCounts {
    let side = |name: &str| -> usize {
        if get_bool(cfg, &format!("{name}_enabled"), false) {
            get_i64(cfg, &format!("{name}_leds"), 0).max(0) as usize
        } else {
            0
        }
    };
    LedCounts { top: side("top"), right: side("right"), bottom: side("bottom"), left: side("left") }
}

pub fn region_from_cfg(cfg: &Value) -> Option<Region> {
    let r = cfg.get("region")?;
    if !r.is_object() {
        return None;
    }
    let f = |k: &str| r.get(k).and_then(crate::config::as_f64).map(|v| v as i32);
    let (left, top, width, height) = (f("left")?, f("top")?, f("width")?, f("height")?);
    Some(Region { left, top, width, height })
}

/// `extract_led_colors(...)` con los parametros de `_tick_capture`.
pub fn extract_params(cfg: &Value, counts: LedCounts, cap_interval: f64) -> ExtractParams {
    // Suavizado ligero en captura; la fluidez fina la da la interpolacion de salida
    let sm = get_f64(cfg, "smoothing", 0.15) * 0.45;
    ExtractParams {
        counts,
        top_inv: get_bool(cfg, "top_inv", false),
        right_inv: get_bool(cfg, "right_inv", true),
        bottom_inv: get_bool(cfg, "bottom_inv", false),
        left_inv: get_bool(cfg, "left_inv", false),
        brightness: get_f64(cfg, "brightness", 1.0),
        saturation: get_f64(cfg, "saturation", 1.0),
        smoothing: sm,
        frame_dt: cap_interval,
        blur: get_f64(cfg, "blur", 0.0),
        gamma: get_f64(cfg, "gamma", 1.4),
        brightness_gain: get_f64(cfg, "brightness_gain", 1.0),
        saturation_gain: get_f64(cfg, "saturation_gain", get_f64(cfg, "saturation", 1.0)),
        color_temp: get_i64(cfg, "color_temp", 6500),
        red_gain: get_f64(cfg, "red_gain", 1.0),
        green_gain: get_f64(cfg, "green_gain", 1.0),
        blue_gain: get_f64(cfg, "blue_gain", 1.0),
    }
}

fn capture_worker(sh: Arc<Shared>, stop: Arc<AtomicBool>) {
    crate::winapi::set_thread_below_normal();
    lock(&sh.blackbars).reset_counter();
    let mut next_t = Instant::now();
    while !stop.load(Ordering::SeqCst) && sh.is_running() {
        if !sh.mode_is("ambilight") {
            thread::sleep(Duration::from_millis(50));
            continue;
        }
        let now = Instant::now();
        if now < next_t {
            wait_until(next_t, &stop);
            continue;
        }
        let t0 = Instant::now();
        match catch_unwind(AssertUnwindSafe(|| tick_capture(&sh))) {
            Ok(_) => {}
            Err(e) => sh.log(&format!("capture worker:\n{}", panic_text(e)), "ERROR"),
        }
        if let Some(ev) = slow_capture(t0.elapsed()) {
            log_watch(&sh, ev);
        }
        let interval = Duration::from_secs_f64(lock(&sh.intervals).0.max(0.01));
        next_t += interval;
        if next_t + interval < now {
            next_t = now + interval;
        }
    }
}

fn led_worker(sh: Arc<Shared>, stop: Arc<AtomicBool>) {
    crate::winapi::set_thread_below_normal();
    let mut converging = false;
    let mut watch = LedWatch::default();
    while !stop.load(Ordering::SeqCst) {
        if !sh.is_running() || !sh.mode_is("ambilight") {
            watch.reset();
            thread::sleep(Duration::from_millis(50));
            continue;
        }
        // Un envio por frame capturado: los LEDs van exactamente a los FPS
        // marcados (decision del usuario 2026-12-10). Python declaraba ~1,5x
        // pero en la practica tambien enviaba al ritmo de captura.
        // Sin frame nuevo en 2 intervalos (captura parada o fallando) se sigue
        // interpolando hacia el ultimo objetivo a ese ritmo hasta llegar, y
        // despues se reenvia cada KEEPALIVE para que la tira no se apague.
        let (cap_interval, led_dt) = *lock(&sh.intervals);
        let interval = Duration::from_secs_f64(cap_interval.max(0.001));
        let wait = watch.wait_for(
            Instant::now(),
            Duration::from_secs_f64((cap_interval * 2.0).clamp(0.02, 0.5)),
        );
        let t_wait = Instant::now();
        let colors = sh.queue.get_latest(wait);
        if stop.load(Ordering::SeqCst) {
            break;
        }
        if let (None, Some(ev)) = (&colors, late_wake(t_wait.elapsed(), wait)) {
            log_watch(&sh, ev);
        }
        if let Some(c) = &colors {
            let now = Instant::now();
            if let Some(ev) = watch.on_frame_gap(now, interval) {
                log_watch(&sh, ev);
            }
            if let Some(ev) = watch.on_frame(now, c) {
                log_watch(&sh, ev);
            }
            let mut st = lock(&sh.led);
            let st = &mut *st;
            let target = st.target.get_or_insert_with(Vec::new);
            target.clear();
            target.extend(c.iter().map(|&b| b as f32));
            if st.display.as_ref().map(|d| d.len()) != Some(target.len()) {
                st.display = Some(target.clone());
            }
            converging = true;
        } else if !converging && !watch.keepalive_due(Instant::now()) {
            continue;
        }
        let led_dt = led_dt.max(0.001);
        match catch_unwind(AssertUnwindSafe(|| tick_led_output(&sh, led_dt))) {
            Ok(done) => {
                if colors.is_none() && done {
                    converging = false;
                }
                if let Some(ev) = watch.on_send(Instant::now(), interval) {
                    log_watch(&sh, ev);
                }
            }
            Err(e) => sh.log(&format!("led worker:\n{}", panic_text(e)), "ERROR"),
        }
    }
}

fn log_watch(sh: &Shared, ev: WatchEvent) {
    match ev {
        WatchEvent::Gap(ms) => sh.log(
            &format!("[LED] Pausa de envío a la tira: {ms} ms sin actualizar (app o PC trabados)"),
            "WARNING",
        ),
        WatchEvent::BriefDark(ms) => {
            sh.log(&format!("[LED] Negro breve en la captura: {ms} ms"), "DEBUG")
        }
        WatchEvent::CaptureGap(ms) => sh.log(
            &format!("[LED] Captura sin imagen nueva durante {ms} ms (la tira mantiene el último color)"),
            "WARNING",
        ),
        WatchEvent::LateWake(ms) => sh.log(
            &format!("[LED] Hilo LED despertó {ms} ms tarde: Windows no le dio CPU"),
            "WARNING",
        ),
        WatchEvent::SlowCapture(ms) => sh.log(
            &format!("[Capture] Un ciclo de captura tardó {ms} ms (llamada de captura bloqueada)"),
            "WARNING",
        ),
    }
}

/// Interpola display -> target y envia al dispositivo. Devuelve true si la
/// salida ya coincide con el objetivo (no hace falta seguir interpolando).
fn tick_led_output(sh: &Arc<Shared>, led_dt: f64) -> bool {
    let (bytes, done) = {
        let mut st = lock(&sh.led);
        let st = &mut *st;
        let Some(target) = st.target.as_ref() else { return true };
        match st.display.as_mut() {
            Some(d) if d.len() == target.len() => {
                led::interpolate(d, target, led_dt);
                let out = led::to_u8(d);
                let done = out.iter().zip(target).all(|(&o, &t)| o == t as u8);
                (out, done)
            }
            _ => {
                st.display = Some(target.clone());
                (led::to_u8(target), true)
            }
        }
    };
    send_frame(sh, &bytes);
    done
}

fn push_frame(sh: &Shared, rgb: Vec<u8>) {
    sh.queue.push(rgb);
}

/// Captura pantalla y actualiza el color objetivo.
fn tick_capture(sh: &Arc<Shared>) -> bool {
    let cfg = lock(&sh.config).clone();
    let counts = counts_from_cfg(&cfg);

    // Patron de prueba: NO usa captura.
    if get_bool(&cfg, "test_pattern", false) {
        return tick_test_pattern(sh, counts, &cfg);
    }

    let mut cap = lock(&sh.capture);
    if !cap.implemented() {
        let mut cs = lock(&sh.cap_state);
        if !cs.null_warned {
            cs.null_warned = true;
            drop(cs);
            sh.log("captura no implementada en Rust: el modo ambilight no envía colores", "WARNING");
        }
        return false;
    }

    let mon_idx = get_i64_or(&cfg, "monitor_index", 1);
    let cfg_region = region_from_cfg(&cfg);
    let region = cap
        .resolve_region(cfg_region, mon_idx)
        .or(cfg_region.filter(|r| r.width > 0 && r.height > 0));
    let Some(mut region) = region else { return false };

    // Barras negras: no cada frame (GDI extra -> lag DWM); cada ~15 frames
    if get_bool(&cfg, "blackbars_enabled", false) {
        region = lock(&sh.blackbars).tick(&mut **cap, region, &cfg);
    }

    // Solo capturar lados con LEDs activos (menos BitBlt -> menos lag Windows)
    let sides = Sides {
        top: counts.top > 0,
        right: counts.right > 0,
        bottom: counts.bottom > 0,
        left: counts.left > 0,
    };
    let (cap_interval, _) = *lock(&sh.intervals);
    cap.set_capture_mode(get_str(&cfg, "capture_mode", "auto"));
    cap.set_expected_fps(1.0 / cap_interval.max(1e-3));
    if !cap.capture_region(region, mon_idx, sides) {
        return false;
    }

    let params = extract_params(&cfg, counts, cap_interval);
    // Un unico Vec por frame (el que se entrega a la cola); el buffer interno se reutiliza.
    // `prev_colors` de Python no se usa en la extraccion y aqui no se copia por frame.
    let mut buf = std::mem::take(&mut lock(&sh.cap_state).out_buf);
    let ok = cap.extract_led_colors(&params, &mut buf);
    let rgb = if ok && !buf.is_empty() { Some(buf.clone()) } else { None };
    lock(&sh.cap_state).out_buf = buf;
    let Some(rgb) = rgb else { return false };
    push_frame(sh, rgb);

    // Preview en orden ESPACIAL, cada 5 frames, salvo ventana oculta.
    let send_preview = {
        let mut cs = lock(&sh.cap_state);
        cs.preview_counter += 1;
        cs.preview_counter.is_multiple_of(5)
    };
    if send_preview && !get_bool(&cfg, "window_hidden", false) {
        let p = cap.generate_preview_colors(counts);
        sh.log.send("preview", p.to_json());
    }
    drop(cap);
    report_fps(sh);
    true
}

fn report_fps(sh: &Shared) {
    let t = sh.now_s();
    let mut cs = lock(&sh.cap_state);
    cs.fps_samples.push(t);
    if cs.fps_samples.len() > 120 {
        cs.fps_samples.remove(0);
    }
    if t - cs.last_fps_report >= 1.0 && cs.fps_samples.len() >= 2 {
        let span = cs.fps_samples[cs.fps_samples.len() - 1] - cs.fps_samples[0];
        let fps = if span > 0.0 { (cs.fps_samples.len() - 1) as f64 / span } else { 0.0 };
        cs.last_fps_report = t;
        drop(cs);
        sh.log.send("fps", json!((fps * 10.0).round() / 10.0));
    }
}

/// Patron de prueba: ROJO | VERDE | AZUL por lado, orden de cable r,t,l,b.
fn tick_test_pattern(sh: &Arc<Shared>, counts: LedCounts, cfg: &Value) -> bool {
    let Some(rgb) = led::test_pattern_rgb(counts, cfg) else { return false };
    lock(&sh.cap_state).prev_colors = Some(rgb.clone());
    push_frame(sh, rgb);

    let send_preview = {
        let mut cs = lock(&sh.cap_state);
        cs.preview_counter += 1;
        cs.preview_counter.is_multiple_of(5)
    };
    if send_preview && !get_bool(cfg, "window_hidden", false) {
        sh.log.send("preview", led::test_pattern_preview(counts).to_json());
    }
    true
}

// --------------------------------------------------------------------- Core

pub struct Core {
    sh: Arc<Shared>,
    rx: Receiver<Event>,
    fps_target: i64,
    last_colorfull_t: Option<Instant>,
    stop: Arc<AtomicBool>,
    cap_thread: Option<JoinHandle<()>>,
    led_thread: Option<JoinHandle<()>>,
}

impl Core {
    pub fn new(
        out: Out,
        rx: Receiver<Event>,
        make_capture: impl FnOnce(LogFn) -> Box<dyn CaptureSource>,
    ) -> Core {
        let log = Arc::new(Logger::new(out));
        let perm_denied: Arc<Mutex<HashSet<String>>> = Arc::new(Mutex::new(HashSet::new()));
        let logfn: LogFn = {
            let l = Arc::clone(&log);
            Arc::new(move |m: &str, lv: &str| l.log(m, lv))
        };
        let capture = make_capture(Arc::clone(&logfn));
        let sh = Arc::new(Shared {
            log,
            running: AtomicBool::new(false),
            mode: Mutex::new("ambilight".to_string()),
            config: Mutex::new(json!({})),
            intervals: Mutex::new((1.0 / 20.0, 1.0 / 40.0)),
            led: Mutex::new(LedState::default()),
            cap_state: Mutex::new(CapState::default()),
            blackbars: Mutex::new(BlackBars::default()),
            queue: FrameQueue::new(),
            device: Mutex::new(DeviceManager::new(Arc::clone(&logfn), Arc::clone(&perm_denied))),
            scanner: DeviceScanner::new(logfn, Arc::clone(&perm_denied)),
            perm_denied,
            reconnecting: AtomicBool::new(false),
            reconnect_lock: Mutex::new(()),
            quit: (Mutex::new(false), Condvar::new()),
            capture: Mutex::new(capture),
            clock: Instant::now(),
        });
        Core {
            sh,
            rx,
            fps_target: 20,
            last_colorfull_t: None,
            stop: Arc::new(AtomicBool::new(false)),
            cap_thread: None,
            led_thread: None,
        }
    }

    /// `scan_device = false` (`--no-device`, solo diagnostico): no busca ni abre
    /// puertos serie/HID; los frames se descartan al no haber tira conectada.
    pub fn run(&mut self, scan_device: bool) {
        self.sh.log(&format!("Core process iniciado (PID {})", std::process::id()), "INFO");
        if scan_device {
            self.init_device();
        } else {
            self.sh.log("Modo --no-device: sin búsqueda ni apertura de dispositivos", "WARNING");
        }
        let res = catch_unwind(AssertUnwindSafe(|| self.main_loop()));
        if let Err(e) = res {
            self.sh.log(&format!("Core fatal:\n{}", panic_text(e)), "ERROR");
        }
        self.cleanup();
    }

    fn init_device(&mut self) {
        let sh = Arc::clone(&self.sh);
        let devices = sh.scanner.scan_devices(false);
        match devices.into_iter().next() {
            Some(first) => {
                let (ok, mp) = {
                    let mut dev = lock(&sh.device);
                    let ok = dev.connect(first);
                    (ok, dev.model_and_port())
                };
                match (ok, mp) {
                    (true, Some((model, port))) => sh.log.send("device", json!([true, model, port])),
                    _ => on_device_lost(&sh, "No se pudo abrir la tira"),
                }
            }
            None => on_device_lost(&sh, "Sin dispositivo Skydimo detectado"),
        }
    }

    fn set_intervals(&mut self, fps_target: i64) -> i64 {
        self.fps_target = fps_target;
        let hz = led::led_hz(fps_target);
        *lock(&self.sh.intervals) = (1.0 / fps_target as f64, 1.0 / hz as f64);
        hz
    }

    fn main_loop(&mut self) {
        // fps_target = 20 por defecto; cap = 1/20, led = 1/min(40, max(int(20*1.5), 20)) = 1/30
        let hz = led::led_hz(20);
        *lock(&self.sh.intervals) = (1.0 / 20.0, 1.0 / hz as f64);

        loop {
            let colorfull_active = self.sh.is_running() && self.sh.mode_is("colorfull");
            let poll = Duration::from_millis(if colorfull_active { 200 } else { 1000 });
            let cmd = match self.rx.recv_timeout(poll) {
                Ok(Event::Cmd(c)) => c,
                Ok(Event::Bad(e)) => {
                    self.sh.log(&format!("Comando inválido ignorado: {e}"), "WARNING");
                    continue;
                }
                Ok(Event::Eof) | Err(RecvTimeoutError::Disconnected) => {
                    self.stop_workers();
                    return;
                }
                Err(RecvTimeoutError::Timeout) => {
                    // Keep-alive Color Full: reenviar frame cada 0.5 s para que el
                    // firmware no apague los LEDs por timeout de stream.
                    if colorfull_active {
                        let due = self
                            .last_colorfull_t
                            .map(|t| t.elapsed().as_secs_f64() >= 0.5)
                            .unwrap_or(true);
                        if due {
                            let sh = Arc::clone(&self.sh);
                            let _ = catch_unwind(AssertUnwindSafe(|| send_colorfull(&sh)));
                            self.last_colorfull_t = Some(Instant::now());
                        }
                    }
                    continue;
                }
            };
            if !self.handle_command(cmd) {
                return;
            }
        }
    }

    /// Devuelve false si hay que terminar (quit).
    fn handle_command(&mut self, c: Command) -> bool {
        let payload = c.payload;
        match c.cmd.as_str() {
            CMD_QUIT => {
                self.stop_workers();
                return false;
            }
            CMD_START => self.cmd_start(payload),
            CMD_STOP => {
                self.sh.running.store(false, Ordering::SeqCst);
                self.stop_workers();
                send_black(&self.sh);
                self.sh.log.send("status", json!(false));
                self.sh.log("Motor detenido — LEDs apagados", "INFO");
            }
            CMD_CONFIG => self.cmd_config(payload),
            CMD_COLORFULL => {
                *lock(&self.sh.config) = payload;
                *lock(&self.sh.mode) = "colorfull".to_string();
                self.stop_workers(); // no captura en colorfull
                if !self.sh.is_running() {
                    self.sh.running.store(true, Ordering::SeqCst);
                    self.sh.log.send("status", json!(true));
                }
                send_colorfull(&self.sh);
                self.last_colorfull_t = Some(Instant::now());
            }
            _ => {}
        }
        true
    }

    fn cmd_start(&mut self, payload: Value) {
        let sh = Arc::clone(&self.sh);
        let mode = get_str(&payload, "mode", "ambilight").to_string();
        *lock(&sh.config) = payload.clone();
        *lock(&sh.mode) = mode.clone();
        let fps_target = get_i64_or(&payload, "fps_target", 20).clamp(1, 60);
        self.set_intervals(fps_target);
        {
            let mut cs = lock(&sh.cap_state);
            cs.prev_colors = None;
            cs.null_warned = false;
        }
        {
            let mut st = lock(&sh.led);
            st.target = None;
            st.display = None;
        }
        lock(&sh.blackbars).reset();
        lock(&sh.capture).reset_fail_counters(); // arranque limpio
        sh.queue.drain();
        sh.running.store(true, Ordering::SeqCst);
        if mode == "ambilight" {
            self.start_workers();
            sh.log(
                &format!("Motor iniciado — captura {fps_target} FPS + LED {fps_target} Hz (hilos separados)"),
                "INFO",
            );
        } else {
            sh.log("Motor iniciado — Modo: color full", "INFO");
            send_colorfull(&sh);
            self.last_colorfull_t = Some(Instant::now());
        }
        sh.log.send("status", json!(true));
    }

    fn cmd_config(&mut self, payload: Value) {
        let sh = Arc::clone(&self.sh);
        let old_cfg = {
            let mut cfg = lock(&sh.config);
            let old = std::mem::replace(&mut *cfg, payload.clone());
            // Solo cambiar mode si el payload lo trae de forma explicita
            // ("ambilight" | "colorfull"); nunca degradar por un sync de otra pestana.
            if let Some(m) = payload.get("mode").and_then(Value::as_str)
                && (m == "ambilight" || m == "colorfull")
            {
                *lock(&sh.mode) = m.to_string();
            }
            old
        };
        let old_mon = get_i64_or(&old_cfg, "monitor_index", 1);
        let new_mon = get_i64_or(&payload, "monitor_index", 1);
        if old_mon != new_mon || old_cfg.get("region") != payload.get("region") {
            lock(&sh.cap_state).prev_colors = None;
            {
                let mut st = lock(&sh.led);
                st.target = None;
                st.display = None;
            }
            lock(&sh.capture).reset_zone_state();
        }
        let new_fps = get_i64_or(&payload, "fps_target", self.fps_target).clamp(1, 60);
        if new_fps != self.fps_target {
            self.set_intervals(new_fps);
        }
        // Si Color Full esta activo, reenviar frame con la nueva config
        if sh.is_running() && sh.mode_is("colorfull") {
            send_colorfull(&sh);
            self.last_colorfull_t = Some(Instant::now());
        }
    }

    fn start_workers(&mut self) {
        self.stop_workers();
        // Una bandera por generacion de hilos: un hilo viejo que tarde en parar
        // no revive.
        let stop = Arc::new(AtomicBool::new(false));
        self.stop = Arc::clone(&stop);
        self.sh.queue.drain();
        let (s1, st1) = (Arc::clone(&self.sh), Arc::clone(&stop));
        let (s2, st2) = (Arc::clone(&self.sh), stop);
        self.cap_thread = thread::Builder::new()
            .name("CaptureThread".into())
            .spawn(move || capture_worker(s1, st1))
            .ok();
        self.led_thread = thread::Builder::new()
            .name("LEDOutputThread".into())
            .spawn(move || led_worker(s2, st2))
            .ok();
    }

    fn stop_workers(&mut self) {
        self.stop.store(true, Ordering::SeqCst);
        self.sh.queue.wake();
        let mut stuck = false;
        for th in [self.cap_thread.take(), self.led_thread.take()].into_iter().flatten() {
            let deadline = Instant::now() + Duration::from_millis(1500);
            while !th.is_finished() && Instant::now() < deadline {
                thread::sleep(Duration::from_millis(2));
            }
            if th.is_finished() {
                let _ = th.join();
            } else {
                stuck = true; // se desprende; terminara solo (su bandera esta activada)
            }
        }
        self.sh.queue.drain();
        if stuck {
            self.sh.log("Un hilo del motor tardó en detenerse; se libera al terminar", "WARNING");
            return;
        }
        // Liberar GDI/D3D del hilo de captura anterior (afinidad de hilo).
        lock(&self.sh.capture).release();
    }

    fn cleanup(&mut self) {
        self.sh.set_quit(); // corta la espera del hilo de reconexion
        self.stop_workers();
        send_black(&self.sh);
        lock(&self.sh.capture).release();
        self.sh.log("Core process terminado", "INFO");
    }
}

