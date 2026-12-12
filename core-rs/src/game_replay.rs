//! Repeticion de observaciones para el detector de juegos (`--replay-detector`).
//! Alimenta una secuencia de "mundos" (ventanas, procesos, modulos, reglas,
//! tiempo) a `HybridPolicy` con un `Os` simulado y vuelca las decisiones. El
//! mismo fichero lo consume `tools/gen_detector_fixtures.py` con el
//! `GameDetector`/`HybridSwitch`/`ScreenCapture._update_backend` de Python y
//! las salidas deben coincidir al 100 %. Sin Win32: solo logica.
//!
//! Entrada: `{"steps": [ {t, region, fg, center, fg_pid, windows:[[hwnd,pid]],
//! procs:{pid:{path,ctime,h_ok,mods,age}}, iconic:[], covers:[], nqs, store?,
//! rules?:{mtime,text}, reset?} ]}` (store/rules persisten hasta que cambian).
//! Salida: un objeto por paso `{backend, game_active, verdict:[n, excluidos],
//! logs:[[nivel, texto]]}`; los WARNING se normalizan a "WARN:rules" (el
//! texto del error de JSON difiere entre lenguajes) y se omiten los
//! "[Capture] Modo de captura".

use crate::capture::Region;
use crate::game_detector::{Hwnd, HybridPolicy, Os, ProcDetails};
use crate::screen::{Backend, BackendPolicy};
use serde::Deserialize;
use serde_json::{Value, json};
use std::collections::{HashMap, HashSet};
use std::sync::{Arc, Mutex};

#[derive(Deserialize, Default, Clone)]
struct ProcW {
    #[serde(default)]
    path: String,
    #[serde(default)]
    ctime: u64,
    #[serde(default)]
    h_ok: bool,
    #[serde(default)]
    mods: Option<Vec<String>>,
    #[serde(default)]
    age: f64,
}

#[derive(Deserialize)]
struct RulesW {
    mtime: u128,
    text: String,
}

#[derive(Deserialize)]
struct RegionW {
    left: i32,
    top: i32,
    width: i32,
    height: i32,
}

#[derive(Deserialize)]
struct Step {
    t: f64,
    region: RegionW,
    #[serde(default)]
    fg: isize,
    #[serde(default)]
    center: isize,
    #[serde(default)]
    fg_pid: u32,
    #[serde(default)]
    windows: Vec<(isize, u32)>,
    #[serde(default)]
    procs: HashMap<String, ProcW>,
    #[serde(default)]
    iconic: Vec<isize>,
    #[serde(default)]
    covers: Vec<isize>,
    #[serde(default)]
    nqs: i32,
    #[serde(default)]
    store: Option<Vec<String>>,
    #[serde(default)]
    rules: Option<RulesW>,
    #[serde(default)]
    reset: bool,
}

#[derive(Default)]
struct World {
    fg: isize,
    center: isize,
    fg_pid: u32,
    windows: Vec<(isize, u32)>,
    procs: HashMap<u32, ProcW>,
    iconic: Vec<isize>,
    covers: Vec<isize>,
    nqs: i32,
    store: HashSet<String>,
    rules_mtime: u128,
    rules_text: String,
}

struct FakeOs(Arc<Mutex<World>>);

impl FakeOs {
    fn w<R>(&self, f: impl FnOnce(&World) -> R, default: R) -> R {
        match self.0.lock() {
            Ok(g) => f(&g),
            Err(_) => default,
        }
    }
    fn proc<R>(&self, pid: u32, f: impl FnOnce(&ProcW) -> R) -> R {
        let p = self.w(|w| w.procs.get(&pid).cloned().unwrap_or_default(), ProcW::default());
        f(&p)
    }
}

impl Os for FakeOs {
    fn enum_windows(&mut self, out: &mut Vec<(Hwnd, u32)>) {
        self.w(|w| out.extend_from_slice(&w.windows), ());
    }
    fn foreground(&mut self) -> Hwnd {
        self.w(|w| w.fg, 0)
    }
    fn root_window_at_center(&mut self, _: Region) -> Hwnd {
        self.w(|w| w.center, 0)
    }
    fn pid_of(&mut self, _: Hwnd) -> u32 {
        self.w(|w| w.fg_pid, 0)
    }
    fn process_ctime(&mut self, pid: u32) -> u64 {
        self.proc(pid, |p| p.ctime)
    }
    fn process_details(&mut self, pid: u32) -> ProcDetails {
        self.proc(pid, |p| ProcDetails { path: p.path.clone(), h_ok: p.h_ok })
    }
    fn enum_modules(&mut self, pid: u32) -> Option<HashSet<String>> {
        self.proc(pid, |p| p.mods.as_ref().map(|m| m.iter().cloned().collect()))
    }
    fn process_age_s(&mut self, ctime: u64) -> f64 {
        if ctime == 0 {
            return 0.0;
        }
        // la edad la fija el paso (de cualquier proceso con ese ctime)
        self.w(|w| w.procs.values().find(|p| p.ctime == ctime).map(|p| p.age).unwrap_or(0.0), 0.0)
    }
    fn is_iconic(&mut self, hwnd: Hwnd) -> bool {
        self.w(|w| w.iconic.contains(&hwnd), false)
    }
    fn covers_monitor(&mut self, hwnd: Hwnd) -> bool {
        self.w(|w| w.covers.contains(&hwnd), false)
    }
    fn notification_state(&mut self) -> i32 {
        self.w(|w| w.nqs, 0)
    }
    fn read_game_config_store(&mut self) -> HashSet<String> {
        self.w(|w| w.store.clone(), HashSet::new())
    }
    fn rules_stat(&mut self) -> Result<u128, String> {
        self.w(|w| Ok(w.rules_mtime), Err("mundo no disponible".into()))
    }
    fn rules_text(&mut self) -> Result<String, String> {
        self.w(|w| Ok(w.rules_text.clone()), Err("mundo no disponible".into()))
    }
}

/// Ejecuta la secuencia y devuelve la lista de resultados por paso.
pub fn replay(input: &str) -> Result<Value, String> {
    let v: Value = serde_json::from_str(input).map_err(|e| e.to_string())?;
    let steps: Vec<Step> =
        serde_json::from_value(v.get("steps").cloned().ok_or("falta \"steps\"")?).map_err(|e| e.to_string())?;
    let logs: Arc<Mutex<Vec<(String, String)>>> = Arc::new(Mutex::new(Vec::new()));
    let lg = {
        let logs = logs.clone();
        Arc::new(move |m: &str, l: &str| {
            if let Ok(mut g) = logs.lock() {
                g.push((l.to_string(), m.to_string()));
            }
        })
    };
    let world = Arc::new(Mutex::new(World::default()));
    let w2 = world.clone();
    let mut pol = HybridPolicy::new(lg.clone(), Box::new(move || FakeOs(w2.clone())));
    let mut current: Option<Backend> = None;
    let mut out = Vec::new();
    for s in steps {
        {
            let mut w = world.lock().map_err(|e| e.to_string())?;
            w.fg = s.fg;
            w.center = s.center;
            w.fg_pid = s.fg_pid;
            w.windows = s.windows;
            w.procs = s.procs.into_iter().filter_map(|(k, p)| k.parse().ok().map(|k| (k, p))).collect();
            w.iconic = s.iconic;
            w.covers = s.covers;
            w.nqs = s.nqs;
            if let Some(st) = s.store {
                w.store = st.into_iter().collect();
            }
            if let Some(r) = s.rules {
                w.rules_mtime = r.mtime;
                w.rules_text = r.text;
            }
        }
        if s.reset {
            pol.reset();
        }
        logs.lock().map_err(|e| e.to_string())?.clear();
        let region = Region { left: s.region.left, top: s.region.top, width: s.region.width, height: s.region.height };
        if let Some((b, why)) = pol.decide_at(region, s.t, current.is_some())
            && Some(b) != current
        {
            let src = current.map(|c| c.name()).unwrap_or("inicio");
            (lg)(&format!("[Capture] Motor: {src} -> {} (motivo: {why})", b.name()), "INFO");
            current = Some(b);
        }
        let (n, excl) = pol.verdict();
        let lines: Vec<Value> = logs
            .lock()
            .map_err(|e| e.to_string())?
            .iter()
            .filter(|(_, m)| !m.starts_with("[Capture] Modo de captura"))
            .map(|(l, m)| if l == "WARNING" { json!(["WARNING", "WARN:rules"]) } else { json!([l, m]) })
            .collect();
        out.push(json!({
            "backend": current.map(|c| c.name()),
            "game_active": pol.game_active(),
            "verdict": [n, excl],
            "logs": lines,
        }));
    }
    Ok(Value::Array(out))
}

/// `--replay-detector <entrada.json>`: imprime el resultado (JSON) por stdout.
pub fn run(args: &[String]) -> Result<(), String> {
    let path = args.first().ok_or("falta <entrada.json>")?;
    let text = std::fs::read_to_string(path).map_err(|e| format!("{path}: {e}"))?;
    println!("{}", replay(&text)?);
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fixture(name: &str) -> String {
        let p = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("tests").join("fixtures").join(name);
        std::fs::read_to_string(&p).unwrap_or_else(|e| panic!("{}: {e}", p.display()))
    }

    /// Las decisiones de Rust coinciden con las de Python (fixture generada con
    /// `tools/gen_detector_fixtures.py` a partir del codigo Python real).
    #[test]
    fn decisiones_identicas_a_python() {
        let got = replay(&fixture("detector_replay_input.json")).expect("replay");
        let want: Value = serde_json::from_str(&fixture("detector_replay_expected.json")).expect("expected");
        let (g, w) = (got.as_array().expect("array"), want.as_array().expect("array"));
        assert_eq!(g.len(), w.len(), "numero de pasos");
        for (i, (a, b)) in g.iter().zip(w).enumerate() {
            assert_eq!(a, b, "paso {i}");
        }
    }
}
