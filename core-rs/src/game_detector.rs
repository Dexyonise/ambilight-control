//! Port de `core/game_detector.py` (`GameDetector`, `HybridSwitch`) y de la
//! parte de `core/capture.py` que los consulta (`_update_backend`): captura
//! hibrida `auto` (juego -> GDI, escritorio -> DXGI).
//!
//! La logica es pura: todo lo que toca Windows (ventanas, procesos, modulos,
//! registro, archivo de reglas) pasa por el trait `Os` (`game_os.rs` lo
//! implementa con Win32 directo; `game_replay.rs` con un mundo simulado para
//! las pruebas de equivalencia con Python). El detector se consulta cada
//! `CHECK_INTERVAL_S` desde `decide`, nunca por frame.
//!
//! Tiempo: segundos (`f64`) desde un origen monotono, como `time.monotonic()`
//! de Python; asi el reloj es inyectable en las pruebas.

use crate::capture::Region;
use crate::device::LogFn;
use crate::screen::{Backend, BackendPolicy};
use serde_json::Value;
use std::collections::{HashMap, HashSet};
use std::time::Instant;

pub type Hwnd = isize;

// ---------------------------------------------------------------- Reglas por defecto

/// Nunca son "juego" aunque usen GPU, pantalla completa o vivan en steamapps.
const DEFAULT_EXCLUDE_EXES: &[&str] = &[
    "losslessscaling.exe",
    "mfg super motion.exe", // version alternativa de Lossless Scaling (pedido del usuario 2026-12-10)
    "explorer.exe",
    "applicationframehost.exe",
    "shellexperiencehost.exe",
    "searchhost.exe",
    "startmenuexperiencehost.exe",
    "lockapp.exe",
    "textinputhost.exe",
    "dwm.exe",
    "steam.exe",
    "steamwebhelper.exe",
    "epicgameslauncher.exe",
    "galaxyclient.exe",
    "battle.net.exe",
    "eadesktop.exe",
    "origin.exe",
    "ubisoftconnect.exe",
    "upc.exe",
    "riotclientux.exe",
    "riotclientservices.exe",
    "riot client.exe",
    "leagueclient.exe",
    "leagueclientux.exe",
    "leagueclientuxrender.exe",
    "playnite.desktopapp.exe",
    "playnite.fullscreenapp.exe",
    "hoyoplay.exe",
    "wallpaper32.exe",
    "wallpaper64.exe",
    "ui32.exe",
    "obs64.exe",
    "discord.exe",
    "nvidia app.exe",
    "nvidia overlay.exe",
    "gamebar.exe",
    "xboxpcapp.exe",
];
/// Exclusiones del propio Windows: no se listan en el diagnostico (ruido).
const SILENT_EXCLUDES: &[&str] = &[
    "explorer.exe",
    "applicationframehost.exe",
    "shellexperiencehost.exe",
    "searchhost.exe",
    "startmenuexperiencehost.exe",
    "lockapp.exe",
    "textinputhost.exe",
    "dwm.exe",
];
const DEFAULT_EXCLUDE_PATHS: &[&str] = &[
    "\\lossless scaling\\",
    "\\epic games\\launcher\\",
    "\\rockstar games\\launcher\\",
    "\\steamapps\\common\\wallpaper_engine\\",
    "\\steamapps\\common\\steamvr\\",
];
/// Bibliotecas de juegos: un .exe aqui dentro es casi seguro un juego.
const GAME_LIBRARY_PATHS: &[&str] = &[
    "\\steamapps\\common\\",
    "\\epic games\\",
    "\\gog galaxy\\games\\",
    "\\gog games\\",
    "\\xboxgames\\",
    "\\riot games\\",
    "\\ea games\\",
    "\\ubisoft game launcher\\games\\",
    "\\rockstar games\\",
    "\\amazon games\\library\\",
    "\\itch\\apps\\",
    "\\heroic\\games\\",
];
/// DLLs que solo carga un juego (SDKs de tiendas, motores, upscalers).
const GAME_MODULES: &[&str] = &[
    "steam_api64.dll",
    "steam_api.dll",
    "gameoverlayrenderer64.dll",
    "gameoverlayrenderer.dll",
    "eossdk-win64-shipping.dll",
    "eossdk-win32-shipping.dll",
    "galaxy64.dll",
    "galaxy.dll",
    "unityplayer.dll",
    "gameassembly.dll",
    "nvngx_dlss.dll",
    "nvngx_dlssg.dll",
    "libxess.dll",
    "amd_fidelityfx_dx12.dll",
    "amd_fidelityfx_vk.dll",
    "xgameruntime.dll",
];
/// APIs 3D: por si solas NO bastan; solo cuentan con ventana a pantalla completa.
const GFX_MODULES: &[&str] = &[
    "d3d9.dll",
    "d3d10.dll",
    "d3d10_1.dll",
    "d3d11.dll",
    "d3d12.dll",
    "vulkan-1.dll",
    "opengl32.dll",
];
/// Apps que suelen ir a pantalla completa con GPU pero no son juegos.
const NON_GAME_FULLSCREEN: &[&str] = &[
    "chrome.exe",
    "msedge.exe",
    "firefox.exe",
    "brave.exe",
    "opera.exe",
    "opera_gx.exe",
    "vivaldi.exe",
    "arc.exe",
    "zen.exe",
    "librewolf.exe",
    "vlc.exe",
    "mpv.exe",
    "mpc-hc64.exe",
    "mpc-hc.exe",
    "mpc-be64.exe",
    "mpc-be.exe",
    "potplayermini64.exe",
    "potplayermini.exe",
    "wmplayer.exe",
    "microsoft.media.player.exe",
    "video.ui.exe",
    "photos.exe",
    "microsoft.photos.exe",
    "mspaint.exe",
    "powerpnt.exe",
    "winword.exe",
    "excel.exe",
    "acrord32.exe",
    "acrobat.exe",
    "sumatrapdf.exe",
    "code.exe",
    "devenv.exe",
    "windowsterminal.exe",
    "kodi.exe",
    "plex.exe",
    "stremio.exe",
    "spotify.exe",
    "netflix.exe",
    "teams.exe",
    "ms-teams.exe",
    "zoom.exe",
    "parsecd.exe",
    "moonlight.exe",
    "mstsc.exe",
    "vmware.exe",
    "virtualboxvm.exe",
    "ambilightcontrol.exe",
    "python.exe",
    "pythonw.exe",
];

/// Cada cuanto se evalua (desde el hilo de captura).
pub const CHECK_INTERVAL_S: f64 = 1.0;
const MODULE_RESCAN_S: f64 = 5.0;
const YOUNG_PROCESS_S: f64 = 120.0;
const STORE_REFRESH_S: f64 = 120.0;
const RULES_CHECK_S: f64 = 5.0;

/// Plantilla de `game_rules.json` (`json.dumps(_RULES_TEMPLATE, indent=2)`).
pub const RULES_TEMPLATE: &str = "{\n  \"_info\": \"Reglas de deteccion de juegos para la captura hibrida. exclude: nunca es juego (mantiene DXGI). include: siempre es juego (fuerza GDI). Nombre de .exe o fragmento de ruta con \\\\\\\\. Se recarga automaticamente al guardar.\",\n  \"exclude\": [\n    \"LosslessScaling.exe\"\n  ],\n  \"include\": []\n}";

// ---------------------------------------------------------------- Os

/// Detalles estaticos de un proceso (se piden solo al verlo por primera vez).
pub struct ProcDetails {
    pub path: String,
    /// Se puede leer su lista de modulos (VM_READ | QUERY_INFORMATION).
    pub h_ok: bool,
}

/// Observaciones del sistema. Todas infalibles: un fallo se traduce en el
/// valor "vacio" que Python obtiene en el mismo caso.
pub trait Os {
    /// `[(hwnd, pid)]` de ventanas raiz visibles, sin dueno, no "cloaked", fuera
    /// de las clases del shell y de los procesos propios (`_enum_windows`).
    fn enum_windows(&mut self, out: &mut Vec<(Hwnd, u32)>);
    fn foreground(&mut self) -> Hwnd;
    /// Ventana raiz en el centro de la region (`WindowFromPoint` + `GA_ROOT`); 0 si no hay.
    fn root_window_at_center(&mut self, region: Region) -> Hwnd;
    fn pid_of(&mut self, hwnd: Hwnd) -> u32;
    /// Hora de creacion (FILETIME) o 0 si no se puede consultar.
    fn process_ctime(&mut self, pid: u32) -> u64;
    fn process_details(&mut self, pid: u32) -> ProcDetails;
    /// Nombres de modulo en minusculas; `None` si no se pudo enumerar.
    fn enum_modules(&mut self, pid: u32) -> Option<HashSet<String>>;
    /// Edad del proceso en segundos desde su `ctime` (0 si `ctime == 0`).
    fn process_age_s(&mut self, ctime: u64) -> f64;
    fn is_iconic(&mut self, hwnd: Hwnd) -> bool;
    fn covers_monitor(&mut self, hwnd: Hwnd) -> bool;
    fn notification_state(&mut self) -> i32;
    /// `MatchedExeFullPath` (minusculas) de HKCU\System\GameConfigStore\Children.
    fn read_game_config_store(&mut self) -> HashSet<String>;
    /// mtime del archivo de reglas (creandolo con la plantilla si no existe).
    fn rules_stat(&mut self) -> Result<u128, String>;
    fn rules_text(&mut self) -> Result<String, String>;
}

// ---------------------------------------------------------------- Reglas

#[derive(Debug, Default, PartialEq, Eq)]
pub struct Rules {
    pub ex_exes: HashSet<String>,
    pub ex_paths: Vec<String>,
    pub in_exes: HashSet<String>,
    pub in_paths: Vec<String>,
}

/// Equivalente a `str(it)` de Python para un valor JSON (los escalares habituales).
fn py_str(v: &Value) -> String {
    match v {
        Value::String(s) => s.clone(),
        Value::Null => "None".to_string(),
        Value::Bool(true) => "True".to_string(),
        Value::Bool(false) => "False".to_string(),
        other => other.to_string(),
    }
}

/// `for it in items or []`: lista, o cadena/objeto iterados como en Python.
fn items_of(v: Option<&Value>) -> Result<Vec<String>, String> {
    match v {
        None | Some(Value::Null) => Ok(Vec::new()),
        Some(Value::Array(a)) => Ok(a.iter().map(py_str).collect()),
        Some(Value::String(s)) => Ok(s.chars().map(String::from).collect()),
        Some(Value::Object(o)) => Ok(o.keys().cloned().collect()),
        Some(Value::Bool(false)) => Ok(Vec::new()),
        Some(Value::Number(n)) if n.as_f64() == Some(0.0) => Ok(Vec::new()),
        Some(_) => Err("la lista de reglas no es iterable".to_string()),
    }
}

fn split_rules(items: Vec<String>) -> (HashSet<String>, Vec<String>) {
    let (mut exes, mut paths) = (HashSet::new(), Vec::new());
    for it in items {
        let s = it.trim().to_lowercase();
        if s.is_empty() {
            continue;
        }
        if s.contains('\\') || s.contains('/') {
            paths.push(s.replace('/', "\\"));
        } else {
            exes.insert(s);
        }
    }
    (exes, paths)
}

impl Rules {
    /// Interpreta el texto de `game_rules.json`. `Err` = no valido (se avisa).
    /// Devuelve tambien (n exclusiones de usuario, n inclusiones de usuario).
    pub fn parse(text: &str) -> Result<(Rules, usize, usize), String> {
        let data: Value = serde_json::from_str(text).map_err(|e| e.to_string())?;
        let obj = data.as_object().ok_or("se esperaba un objeto JSON {...}")?;
        let (ex_e, ex_p) = split_rules(items_of(obj.get("exclude"))?);
        let (in_e, in_p) = split_rules(items_of(obj.get("include"))?);
        let (nex, nin) = (ex_e.len() + ex_p.len(), in_e.len() + in_p.len());
        let mut ex_exes: HashSet<String> = DEFAULT_EXCLUDE_EXES.iter().map(|s| s.to_string()).collect();
        ex_exes.extend(ex_e);
        let mut ex_paths: Vec<String> = DEFAULT_EXCLUDE_PATHS.iter().map(|s| s.to_string()).collect();
        ex_paths.extend(ex_p);
        Ok((Rules { ex_exes, ex_paths, in_exes: in_e, in_paths: in_p }, nex, nin))
    }

    pub fn defaults() -> Rules {
        Rules {
            ex_exes: DEFAULT_EXCLUDE_EXES.iter().map(|s| s.to_string()).collect(),
            ex_paths: DEFAULT_EXCLUDE_PATHS.iter().map(|s| s.to_string()).collect(),
            in_exes: HashSet::new(),
            in_paths: Vec::new(),
        }
    }
}

// ---------------------------------------------------------------- Veredicto

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Verdict {
    pub is_game: bool,
    pub exe: String,
    pub reason: String,
    /// `(exe, motivo)` de TODOS los procesos de juego vistos.
    pub games: Vec<(String, String)>,
    /// Exes excluidos presentes (solo diagnostico), ordenados.
    pub excluded: Vec<String>,
}

impl Verdict {
    pub fn game_count(&self) -> usize {
        self.games.len()
    }

    /// `Verdict.key()`: cambia solo cuando cambia lo observado.
    fn key(&self) -> (bool, Vec<String>, Vec<String>) {
        let mut g: Vec<String> = self.games.iter().map(|(e, _)| e.to_lowercase()).collect();
        g.sort();
        (self.is_game, g, self.excluded.iter().map(|e| e.to_lowercase()).collect())
    }
}

// ---------------------------------------------------------------- GameDetector

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Kind {
    None,
    Excluded,
    Game,
}

struct ProcStat {
    ctime: u64,
    name: String,
    lname: String,
    h_ok: bool,
    kind: Kind,
    reason: String,
    mods: Option<HashSet<String>>,
    mods_t: f64,
}

pub struct GameDetector<O: Os> {
    os: O,
    log: LogFn,
    store: HashSet<String>,
    store_t: Option<f64>,
    stat: HashMap<u32, ProcStat>,
    rules: Rules,
    rules_mtime: Option<u128>,
    rules_err: Option<(Option<u128>, String)>,
    rules_t: Option<f64>,
    // Reutilizados entre evaluaciones.
    wins: Vec<(Hwnd, u32)>,
    by_pid: Vec<(u32, Vec<Hwnd>)>,
}

impl<O: Os> GameDetector<O> {
    pub fn new(os: O, log: LogFn) -> Self {
        GameDetector {
            os,
            log,
            store: HashSet::new(),
            store_t: None,
            stat: HashMap::new(),
            rules: Rules::defaults(),
            rules_mtime: None,
            rules_err: None,
            rules_t: None,
            wins: Vec::new(),
            by_pid: Vec::new(),
        }
    }

    #[allow(dead_code)]
    pub fn os_mut(&mut self) -> &mut O {
        &mut self.os
    }

    fn lg(&self, m: &str, level: &str) {
        (self.log)(m, level);
    }

    pub fn evaluate(&mut self, region: Option<Region>, now: f64) -> Verdict {
        if self.rules_t.is_none_or(|t| now - t >= RULES_CHECK_S) {
            self.rules_t = Some(now);
            self.load_rules();
        }
        if self.store_t.is_none_or(|t| now - t >= STORE_REFRESH_S) {
            self.store_t = Some(now);
            self.store = self.os.read_game_config_store();
        }

        let fg = self.os.foreground();
        let center = match region {
            Some(r) => self.os.root_window_at_center(r),
            None => 0,
        };

        let mut wins = std::mem::take(&mut self.wins);
        let mut by_pid = std::mem::take(&mut self.by_pid);
        wins.clear();
        for (_, v) in by_pid.iter_mut() {
            v.clear();
        }
        by_pid.clear();
        self.os.enum_windows(&mut wins);
        for &(hwnd, pid) in &wins {
            match by_pid.iter_mut().find(|(p, _)| *p == pid) {
                Some((_, v)) => v.push(hwnd),
                None => by_pid.push((pid, vec![hwnd])),
            }
        }

        let mut games: Vec<(u32, String, String)> = Vec::new();
        let mut excluded: Vec<String> = Vec::new();
        for (pid, hwnds) in &by_pid {
            let pid = *pid;
            self.static_for(pid, now);
            let (kind, name, reason) = match self.stat.get(&pid) {
                Some(s) => (s.kind, s.name.clone(), s.reason.clone()),
                None => continue,
            };
            match kind {
                Kind::Excluded => {
                    if !SILENT_EXCLUDES.contains(&name.to_lowercase().as_str()) && !excluded.contains(&name) {
                        excluded.push(name);
                    }
                    continue;
                }
                Kind::Game => {
                    games.push((pid, name, reason));
                    continue;
                }
                Kind::None => {}
            }
            for &hwnd in hwnds {
                if hwnd != fg && hwnd != center {
                    continue;
                }
                if let Some(r) = self.heuristic(hwnd, hwnd == fg, pid) {
                    if let Some(s) = self.stat.get_mut(&pid) {
                        s.kind = Kind::Game;
                        s.reason = r.to_string();
                    }
                    let n = if name.is_empty() { format!("PID {pid}") } else { name.clone() };
                    games.push((pid, n, r.to_string()));
                    break;
                }
            }
        }

        // Procesos sin ventana visible salen de la cache.
        self.stat.retain(|pid, _| by_pid.iter().any(|(p, _)| p == pid));
        self.wins = wins;
        self.by_pid = by_pid;

        excluded.sort();
        if games.is_empty() {
            return Verdict { excluded, ..Default::default() };
        }
        let fg_pid = if fg != 0 { self.os.pid_of(fg) } else { 0 };
        // Estable: primero el del primer plano, luego por nombre.
        games.sort_by_key(|g| (g.0 != fg_pid, g.1.to_lowercase()));
        let lst: Vec<(String, String)> = games.into_iter().map(|(_, n, r)| (n, r)).collect();
        Verdict { is_game: true, exe: lst[0].0.clone(), reason: lst[0].1.clone(), games: lst, excluded }
    }

    /// Crea/actualiza el veredicto estatico del proceso (`_static_for`).
    fn static_for(&mut self, pid: u32, now: f64) {
        let ctime = self.os.process_ctime(pid);
        if let Some(st) = self.stat.get(&pid)
            && st.ctime == ctime
        {
            if st.kind == Kind::None && st.h_ok {
                self.refresh_modules(pid, now, false);
            }
            return;
        }
        let d = self.os.process_details(pid);
        let name = d.path.rsplit(['\\', '/']).next().unwrap_or("").to_string();
        let (lname, lpath) = (name.to_lowercase(), d.path.to_lowercase());
        let mut st = ProcStat {
            ctime,
            lname: lname.clone(),
            name,
            h_ok: d.h_ok,
            kind: Kind::None,
            reason: String::new(),
            mods: None,
            mods_t: 0.0,
        };
        if !lname.is_empty() && self.is_excluded(&lname, &lpath) {
            st.kind = Kind::Excluded;
            self.stat.insert(pid, st);
            return;
        }
        let r = &self.rules;
        if !lname.is_empty() && (r.in_exes.contains(&lname) || r.in_paths.iter().any(|p| lpath.contains(p.as_str()))) {
            st.kind = Kind::Game;
            st.reason = "regla include (game_rules.json)".to_string();
        } else if !lpath.is_empty() && self.store.contains(&lpath) {
            st.kind = Kind::Game;
            st.reason = "Windows GameConfigStore".to_string();
        } else if !lpath.is_empty() && GAME_LIBRARY_PATHS.iter().any(|p| lpath.contains(p)) {
            st.kind = Kind::Game;
            st.reason = "biblioteca de juegos".to_string();
        }
        let scan = st.kind == Kind::None && st.h_ok;
        self.stat.insert(pid, st);
        if scan {
            self.refresh_modules(pid, now, true);
        }
    }

    /// Unico punto de exclusion (Lossless Scaling y companhia).
    fn is_excluded(&self, lname: &str, lpath: &str) -> bool {
        self.rules.ex_exes.contains(lname) || self.rules.ex_paths.iter().any(|p| lpath.contains(p.as_str()))
    }

    /// Un juego carga sus SDKs al arrancar: un proceso sin decidir solo se
    /// re-escanea mientras es reciente.
    fn refresh_modules(&mut self, pid: u32, now: f64, force: bool) {
        match self.stat.get(&pid) {
            Some(s) => {
                if !force {
                    if now - s.mods_t < MODULE_RESCAN_S {
                        return;
                    }
                    if self.os.process_age_s(s.ctime) > YOUNG_PROCESS_S {
                        return;
                    }
                }
            }
            None => return,
        }
        let mods = self.os.enum_modules(pid);
        let Some(st) = self.stat.get_mut(&pid) else { return };
        st.mods_t = now;
        if let Some(m) = &mods
            && !m.is_empty()
            && let Some(hit) = GAME_MODULES.iter().filter(|g| m.contains(**g)).min()
        {
            st.kind = Kind::Game;
            st.reason = format!("módulo {hit}");
        }
        st.mods = mods;
    }

    /// Motivo si la ventana parece un juego sin senal estatica (`_heuristic`).
    fn heuristic(&mut self, hwnd: Hwnd, is_fg: bool, pid: u32) -> Option<&'static str> {
        if self.os.is_iconic(hwnd) {
            return None;
        }
        let st = self.stat.get(&pid)?;
        if NON_GAME_FULLSCREEN.contains(&st.lname.as_str()) {
            return None;
        }
        if !self.os.covers_monitor(hwnd) {
            return None;
        }
        if is_fg && self.os.notification_state() == 3 {
            return Some("D3D pantalla completa exclusiva");
        }
        match &self.stat.get(&pid)?.mods {
            None if is_fg => Some("pantalla completa, proceso protegido"),
            Some(m) if !m.is_empty() && GFX_MODULES.iter().any(|g| m.contains(*g)) => Some("pantalla completa + API 3D"),
            _ => None,
        }
    }

    // ---------------------------------------------------------- game_rules.json

    fn warn_rules_once(&mut self, mt: Option<u128>, msg: String) {
        let key = (mt, msg);
        if self.rules_err.as_ref() != Some(&key) {
            self.lg(&format!("[GameDetector] game_rules.json no válido: {}", key.1), "WARNING");
            self.rules_err = Some(key);
        }
    }

    /// Relee el archivo si cambio su mtime; un JSON invalido avisa una sola
    /// vez por version del archivo (o error distinto).
    pub fn load_rules(&mut self) {
        let mt = match self.os.rules_stat() {
            Ok(mt) => mt,
            Err(e) => return self.warn_rules_once(None, e),
        };
        if Some(mt) == self.rules_mtime {
            return;
        }
        self.rules_mtime = Some(mt);
        let parsed = self.os.rules_text().and_then(|t| Rules::parse(&t));
        match parsed {
            Err(e) => self.warn_rules_once(Some(mt), e),
            Ok((rules, nex, nin)) => {
                self.rules_err = None;
                self.rules = rules;
                self.stat.clear(); // las reglas nuevas se aplican a todo
                self.lg(
                    &format!("[GameDetector] Reglas cargadas: {nex} exclusiones, {nin} inclusiones de usuario"),
                    "INFO",
                );
            }
        }
    }
}

// ---------------------------------------------------------------- HybridSwitch

/// Debounce + histeresis + permanencia minima para el modo automatico.
#[derive(Debug)]
pub struct HybridSwitch {
    pub game_active: Option<bool>,
    pending_since: Option<f64>,
    last_switch: f64,
}

impl HybridSwitch {
    pub const ENTER_S: f64 = 2.0;
    pub const EXIT_S: f64 = 5.0;
    pub const MIN_DWELL_S: f64 = 8.0;

    pub fn new() -> Self {
        HybridSwitch { game_active: None, pending_since: None, last_switch: -1e9 }
    }

    pub fn reset(&mut self) {
        *self = Self::new();
    }

    /// `true` si el estado confirmado cambia en esta llamada.
    pub fn update(&mut self, game_now: bool, now: f64) -> bool {
        let Some(active) = self.game_active else {
            // Decision inicial: sin permanencia minima
            self.game_active = Some(game_now);
            return true;
        };
        if game_now == active {
            self.pending_since = None;
            return false;
        }
        let since = *self.pending_since.get_or_insert(now);
        let need = if game_now { Self::ENTER_S } else { Self::EXIT_S };
        if now - since >= need && now - self.last_switch >= Self::MIN_DWELL_S {
            self.game_active = Some(game_now);
            self.pending_since = None;
            self.last_switch = now;
            return true;
        }
        false
    }
}

// ---------------------------------------------------------------- Politica `auto`

/// `BackendPolicy` de la captura hibrida (`_update_backend` en modo auto).
pub struct HybridPolicy<O: Os> {
    log: LogFn,
    make_os: Box<dyn FnMut() -> O + Send>,
    det: Option<GameDetector<O>>,
    switch: HybridSwitch,
    base: Instant,
    next_detect: f64,
    last_key: Option<(bool, Vec<String>, Vec<String>)>,
    last_verdict: Option<(usize, Vec<String>)>,
}

impl<O: Os> HybridPolicy<O> {
    pub fn new(log: LogFn, make_os: Box<dyn FnMut() -> O + Send>) -> Self {
        HybridPolicy {
            log,
            make_os,
            det: None,
            switch: HybridSwitch::new(),
            base: Instant::now(),
            next_detect: 0.0,
            last_key: None,
            last_verdict: None,
        }
    }

    /// `decide` con reloj inyectado (segundos).
    pub fn decide_at(&mut self, region: Region, t: f64, has_backend: bool) -> Option<(Backend, String)> {
        if t < self.next_detect && has_backend {
            return None;
        }
        self.next_detect = t + CHECK_INTERVAL_S;
        if self.det.is_none() {
            self.det = Some(GameDetector::new((self.make_os)(), self.log.clone()));
        }
        let det = self.det.as_mut()?;
        let v = det.evaluate(Some(region), t);
        // Log solo cuando cambia lo observado (no por segundo)
        let k = v.key();
        if self.last_key.as_ref() != Some(&k) {
            if !v.excluded.is_empty() {
                (self.log)(
                    &format!("[GameDetector] Ignorados (no cuentan como juego): {}", v.excluded.join(", ")),
                    "INFO",
                );
            }
            if v.is_game {
                let lst: Vec<String> = v.games.iter().map(|(e, r)| format!("{e} ({r})")).collect();
                (self.log)(&format!("[GameDetector] Juegos activos: {} — {}", v.game_count(), lst.join("; ")), "INFO");
            } else {
                (self.log)("[GameDetector] Sin juegos activos", "INFO");
            }
            self.last_key = Some(k);
        }
        self.last_verdict = Some((v.game_count(), v.excluded.clone()));
        if self.switch.update(v.is_game, t) || !has_backend {
            let active = self.switch.game_active.unwrap_or(false);
            let why = if active {
                if v.is_game { format!("juego {} ({})", v.exe, v.reason) } else { "juego".to_string() }
            } else {
                "sin juegos".to_string()
            };
            return Some((if active { Backend::Gdi } else { Backend::Dxgi }, why));
        }
        None
    }

    /// Estado confirmado del `HybridSwitch` (`None` antes de la primera decision).
    pub fn game_active(&self) -> Option<bool> {
        self.switch.game_active
    }

    #[allow(dead_code)]
    pub fn detector_mut(&mut self) -> Option<&mut GameDetector<O>> {
        self.det.as_mut()
    }
}

impl<O: Os + Send> BackendPolicy for HybridPolicy<O> {
    fn decide(&mut self, region: Region, now: Instant, current: Option<Backend>) -> Option<(Backend, String)> {
        let t = now.saturating_duration_since(self.base).as_secs_f64();
        self.decide_at(region, t, current.is_some())
    }

    fn reset(&mut self) {
        self.next_detect = 0.0;
        self.last_key = None;
        self.switch.reset();
    }

    fn verdict(&self) -> (usize, Vec<String>) {
        self.last_verdict.clone().unwrap_or((0, Vec::new()))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sw(seq: &[(bool, f64)]) -> Vec<bool> {
        let mut s = HybridSwitch::new();
        seq.iter().map(|&(g, t)| s.update(g, t)).collect()
    }

    #[test]
    fn decision_inicial_inmediata_sin_permanencia() {
        let mut s = HybridSwitch::new();
        assert!(s.update(true, 100.0));
        assert_eq!(s.game_active, Some(true));
        // la permanencia minima no cuenta desde la decision inicial:
        // salir solo exige EXIT_S (5 s)
        assert!(!s.update(false, 101.0));
        assert!(!s.update(false, 105.9));
        assert!(s.update(false, 106.0));
        assert_eq!(s.game_active, Some(false));
    }

    #[test]
    fn entrar_en_juego_exige_2s_continuos() {
        let mut s = HybridSwitch::new();
        s.update(false, 100.0);
        assert!(!s.update(true, 110.0));
        assert!(!s.update(true, 111.9));
        assert!(s.update(true, 112.0));
        assert_eq!(s.game_active, Some(true));
    }

    #[test]
    fn un_parpadeo_reinicia_la_espera() {
        let mut s = HybridSwitch::new();
        s.update(false, 100.0);
        assert!(!s.update(true, 110.0));
        assert!(!s.update(false, 111.0)); // vuelve al estado confirmado: pendiente anulado
        assert!(!s.update(true, 112.0));
        assert!(!s.update(true, 113.9));
        assert!(s.update(true, 114.0));
    }

    #[test]
    fn permanencia_minima_8s_tras_un_cambio() {
        // juego confirmado a t=102; sin juego desde 103: EXIT_S (108) se cumple
        // pero MIN_DWELL (102+8=110) no
        let r = sw(&[(false, 100.0), (true, 100.0), (true, 102.0), (false, 103.0), (false, 108.0), (false, 109.9), (false, 110.0)]);
        assert_eq!(r, vec![true, false, true, false, false, false, true]);
    }

    #[test]
    fn reset_vuelve_a_la_decision_inicial() {
        let mut s = HybridSwitch::new();
        s.update(true, 1.0);
        s.reset();
        assert_eq!(s.game_active, None);
        assert!(s.update(false, 2.0));
    }

    #[test]
    fn reglas_validas() {
        let (r, nex, nin) =
            Rules::parse(r#"{"exclude": ["Foo.exe", "  \\Mi Carpeta\\ ", "a/b/"], "include": ["Bar.exe", "", 5]}"#).unwrap();
        assert!(r.ex_exes.contains("foo.exe") && r.ex_exes.contains("losslessscaling.exe"));
        assert!(r.ex_paths.contains(&"\\mi carpeta\\".to_string()) && r.ex_paths.contains(&"a\\b\\".to_string()));
        assert!(r.in_exes.contains("bar.exe") && r.in_exes.contains("5"));
        assert_eq!((nex, nin), (3, 2));
    }

    #[test]
    fn reglas_plantilla_se_parsea() {
        let (r, nex, nin) = Rules::parse(RULES_TEMPLATE).unwrap();
        assert_eq!((nex, nin), (1, 0));
        assert!(r.ex_exes.contains("losslessscaling.exe"));
        assert!(r.ex_exes.contains("mfg super motion.exe"));
    }

    #[test]
    fn reglas_invalidas() {
        assert!(Rules::parse("{ esto no es json").is_err());
        assert!(Rules::parse("").is_err());
        assert!(Rules::parse(r#"["LosslessScaling.exe"]"#).is_err());
        assert!(Rules::parse(r#"{"exclude": 5}"#).is_err());
        assert!(Rules::parse(r#"{"exclude": null, "include": []}"#).is_ok());
    }

    /// Os que solo sirve el archivo de reglas (el resto, vacio).
    struct RulesOs {
        mtime: Result<u128, String>,
        text: Result<String, String>,
    }
    impl Os for RulesOs {
        fn enum_windows(&mut self, _: &mut Vec<(Hwnd, u32)>) {}
        fn foreground(&mut self) -> Hwnd {
            0
        }
        fn root_window_at_center(&mut self, _: Region) -> Hwnd {
            0
        }
        fn pid_of(&mut self, _: Hwnd) -> u32 {
            0
        }
        fn process_ctime(&mut self, _: u32) -> u64 {
            0
        }
        fn process_details(&mut self, _: u32) -> ProcDetails {
            ProcDetails { path: String::new(), h_ok: false }
        }
        fn enum_modules(&mut self, _: u32) -> Option<HashSet<String>> {
            None
        }
        fn process_age_s(&mut self, _: u64) -> f64 {
            0.0
        }
        fn is_iconic(&mut self, _: Hwnd) -> bool {
            false
        }
        fn covers_monitor(&mut self, _: Hwnd) -> bool {
            false
        }
        fn notification_state(&mut self) -> i32 {
            0
        }
        fn read_game_config_store(&mut self) -> HashSet<String> {
            HashSet::new()
        }
        fn rules_stat(&mut self) -> Result<u128, String> {
            self.mtime.clone()
        }
        fn rules_text(&mut self) -> Result<String, String> {
            self.text.clone()
        }
    }

    type LogBuf = std::sync::Arc<std::sync::Mutex<Vec<(String, String)>>>;

    fn logs() -> (LogFn, LogBuf) {
        let v = std::sync::Arc::new(std::sync::Mutex::new(Vec::new()));
        let v2 = v.clone();
        let f: LogFn = std::sync::Arc::new(move |m: &str, l: &str| {
            if let Ok(mut g) = v2.lock() {
                g.push((l.to_string(), m.to_string()));
            }
        });
        (f, v)
    }

    fn warns(v: &LogBuf) -> usize {
        v.lock().map(|g| g.iter().filter(|(l, _)| l == "WARNING").count()).unwrap_or(0)
    }

    #[test]
    fn json_invalido_avisa_una_sola_vez_por_version() {
        let (f, l) = logs();
        let os = RulesOs { mtime: Ok(1), text: Ok("{ esto no es json".into()) };
        let mut d = GameDetector::new(os, f);
        for _ in 0..10 {
            d.load_rules();
        }
        assert_eq!(warns(&l), 1);
        // no es objeto: tampoco repite
        d.os_mut().mtime = Ok(2);
        d.os_mut().text = Ok(r#"["LosslessScaling.exe"]"#.into());
        for _ in 0..5 {
            d.load_rules();
        }
        assert_eq!(warns(&l), 2);
        // al corregirlo se cargan las reglas y no hay mas avisos
        d.os_mut().mtime = Ok(3);
        d.os_mut().text = Ok(r#"{"exclude": ["Foo.exe"], "include": ["Bar.exe"]}"#.into());
        d.load_rules();
        assert!(d.rules.ex_exes.contains("foo.exe") && d.rules.in_exes.contains("bar.exe"));
        assert_eq!(warns(&l), 2);
        assert!(l.lock().unwrap().iter().any(|(_, m)| m.contains("Reglas cargadas: 1 exclusiones, 1 inclusiones")));
    }

    #[test]
    fn archivo_ausente_o_ilegible_avisa_una_vez() {
        let (f, l) = logs();
        let os = RulesOs { mtime: Err("no existe".into()), text: Ok(String::new()) };
        let mut d = GameDetector::new(os, f);
        for _ in 0..4 {
            d.load_rules();
        }
        assert_eq!(warns(&l), 1);
        // sigue funcionando con las reglas por defecto
        assert!(d.rules.ex_exes.contains("losslessscaling.exe"));
    }
}
