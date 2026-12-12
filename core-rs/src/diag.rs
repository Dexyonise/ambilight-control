//! Modos de diagnostico del exe (sin puerto serie/HID, sin IPC). Se activan
//! solo por linea de comandos; el funcionamiento normal (stdin/stdout JSON) no
//! cambia. Sirven para validar la fase 2 contra Python y medir CPU.
//!
//!   core-ambilight --dump-bands <salida.bin> [--mode gdi|dxgi] [--monitor N]
//!                  [--region l,t,w,h] [--sides trbl] [--frames N]
//!       Captura bandas reales y las vuelca (formato en `write_bands`). Un
//!       fichero `<salida>.log` recoge el log de la captura.
//!   core-ambilight --extract-bands <bandas.bin> <perfil.json> <salida.bin>
//!       Pasa las bandas de un volcado por `extract_led_colors` (secuencia de
//!       frames con estado de suavizado) y vuelca los bytes RGB por frame.
//!   core-ambilight --compare-gdi-dxgi [--monitor N] [--region l,t,w,h] [--pairs N]
//!       Captura GDI y DXGI casi a la vez (misma instancia de proceso) y cuenta
//!       los bytes distintos de las bandas por pareja (imprime un resumen).
//!   core-ambilight --bench <gdi|dxgi> <fps> <segundos> <perfil.json>
//!       Mide CPU por tick (ciclos del hilo de captura, `QueryThreadCycleTime`)
//!       con captura real + extraccion; imprime un JSON.
//!   core-ambilight --replay-detector <entrada.json>
//!       Fase 3: repite observaciones simuladas (ventanas/procesos/tiempo) por la
//!       politica `auto` y vuelca las decisiones (ver `game_replay.rs`).

use crate::capture::{Bands, CaptureSource, Region, SIDE_NAMES, Sides};
use crate::core::{counts_from_cfg, extract_params, region_from_cfg};
use crate::device::LogFn;
use crate::screen::ScreenCapture;
use serde_json::Value;
use std::io::Write;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use windows_sys::Win32::System::Threading::{GetCurrentProcess, GetCurrentThread};
use windows_sys::Win32::System::WindowsProgramming::{QueryProcessCycleTime, QueryThreadCycleTime};

/// Devuelve `true` si los argumentos eran un modo de diagnostico (ya ejecutado).
pub fn run(args: &[String]) -> bool {
    let Some(first) = args.get(1) else { return false };
    let res = match first.as_str() {
        "--dump-bands" => dump_bands(&args[2..]),
        "--extract-bands" => extract_bands(&args[2..]),
        "--bench" => bench(&args[2..]),
        "--compare-gdi-dxgi" => compare(&args[2..]),
        "--replay-detector" => crate::game_replay::run(&args[2..]),
        _ => return false,
    };
    if let Err(e) = res {
        eprintln!("error: {e}");
        std::process::exit(2);
    }
    true
}

fn flag<'a>(args: &'a [String], name: &str) -> Option<&'a str> {
    args.iter().position(|a| a == name).and_then(|i| args.get(i + 1)).map(String::as_str)
}

/// Log a un fichero (los diagnosticos no usan el protocolo IPC).
fn file_logger(path: &str) -> LogFn {
    let f = std::fs::File::create(path).ok().map(|f| Arc::new(Mutex::new(f)));
    Arc::new(move |m: &str, l: &str| {
        if let Some(f) = &f
            && let Ok(mut f) = f.lock()
        {
            let _ = writeln!(f, "[{l}] {m}");
        }
    })
}

fn load_profile(path: &str) -> Result<Value, String> {
    let v: Value = serde_json::from_slice(&std::fs::read(path).map_err(|e| format!("{path}: {e}"))?)
        .map_err(|e| format!("{path}: {e}"))?;
    Ok(v.get("config").cloned().unwrap_or(v))
}

/// Formato: "BNDS", u32 frames; por frame y lado (top,right,bottom,left): u32 w, u32 h,
/// w*h*3 bytes BGR (w=h=0 si no hay banda).
fn write_bands(out: &mut Vec<u8>, bands: &Bands) {
    for i in 0..4 {
        match bands.get(i) {
            Some(b) if !b.is_empty() => {
                out.extend_from_slice(&(b.width as u32).to_le_bytes());
                out.extend_from_slice(&(b.height as u32).to_le_bytes());
                for px in b.bgra.as_chunks::<4>().0 {
                    out.extend_from_slice(&px[..3]);
                }
            }
            _ => out.extend_from_slice(&[0u8; 8]),
        }
    }
}

fn rd_u32(d: &[u8], p: &mut usize) -> Result<u32, String> {
    let s = d.get(*p..*p + 4).ok_or("fichero truncado")?;
    *p += 4;
    Ok(u32::from_le_bytes([s[0], s[1], s[2], s[3]]))
}

fn read_bands(data: &[u8]) -> Result<Vec<Bands>, String> {
    if data.get(..4) != Some(b"BNDS") {
        return Err("no es un volcado de bandas".into());
    }
    let mut p = 4;
    let n = rd_u32(data, &mut p)?;
    let mut frames = Vec::new();
    for _ in 0..n {
        let mut bands = Bands::default();
        for i in 0..4 {
            let (w, h) = (rd_u32(data, &mut p)? as usize, rd_u32(data, &mut p)? as usize);
            if w == 0 || h == 0 {
                continue;
            }
            let raw = data.get(p..p + w * h * 3).ok_or("fichero truncado")?;
            p += w * h * 3;
            let mut b = crate::capture::Band::default();
            b.resize(w, h);
            for (d, s) in b.bgra.as_chunks_mut::<4>().0.iter_mut().zip(raw.as_chunks::<3>().0) {
                d[..3].copy_from_slice(s);
                d[3] = 255;
            }
            *bands.slot(i) = Some(b);
        }
        frames.push(bands);
    }
    Ok(frames)
}

fn dump_bands(args: &[String]) -> Result<(), String> {
    let out_path = args.first().ok_or("falta <salida.bin>")?;
    let mode = flag(args, "--mode").unwrap_or("gdi");
    let frames: usize = flag(args, "--frames").and_then(|s| s.parse().ok()).unwrap_or(1);
    let monitor: i64 = flag(args, "--monitor").and_then(|s| s.parse().ok()).unwrap_or(1);
    let sides_s = flag(args, "--sides").unwrap_or("trbl");
    let sides = Sides {
        top: sides_s.contains('t'),
        right: sides_s.contains('r'),
        bottom: sides_s.contains('b'),
        left: sides_s.contains('l'),
    };
    let region = flag(args, "--region").and_then(|s| {
        let v: Vec<i32> = s.split(',').filter_map(|x| x.trim().parse().ok()).collect();
        (v.len() == 4).then(|| Region { left: v[0], top: v[1], width: v[2], height: v[3] })
    });
    let mut cap = ScreenCapture::new(file_logger(&format!("{out_path}.log")));
    cap.set_capture_mode(mode);
    let reg = cap.resolve_region(region, monitor).ok_or("sin region/monitor")?;
    let want_dxgi = mode == "dxgi";
    let mut data = b"BNDS".to_vec();
    data.extend_from_slice(&(frames as u32).to_le_bytes());
    let (mut got, mut tries) = (0usize, 0usize);
    while got < frames {
        tries += 1;
        if tries > 600 {
            return Err(format!("sin frames validos tras {tries} intentos (modo {mode})"));
        }
        std::thread::sleep(Duration::from_millis(30));
        if !cap.capture_region(reg, monitor, sides) {
            continue;
        }
        // En DXGI el primer tick de cada sesion va por GDI: exigir frames DXGI reales
        if want_dxgi && cap.last_frame_backend != Some(crate::screen::Backend::Dxgi) {
            continue;
        }
        write_bands(&mut data, cap.bands());
        got += 1;
    }
    std::fs::write(out_path, &data).map_err(|e| e.to_string())?;
    println!("region={reg:?} frames={got} intentos={tries} bytes={}", data.len());
    cap.release();
    Ok(())
}

fn extract_bands(args: &[String]) -> Result<(), String> {
    let (inp, prof, outp) = (
        args.first().ok_or("falta <bandas.bin>")?,
        args.get(1).ok_or("falta <perfil.json>")?,
        args.get(2).ok_or("falta <salida.bin>")?,
    );
    let cfg = load_profile(prof)?;
    let frames = read_bands(&std::fs::read(inp).map_err(|e| format!("{inp}: {e}"))?)?;
    let counts = counts_from_cfg(&cfg);
    let params = extract_params(&cfg, counts, 1.0 / 20.0);
    let mut ex = crate::extract::Extractor::new();
    let mut out = Vec::new();
    let mut data = Vec::new();
    for b in &frames {
        let ok = ex.extract(b, &params, &mut out);
        let n = if ok { out.len() } else { 0 };
        data.extend_from_slice(&(n as u32).to_le_bytes());
        data.extend_from_slice(&out[..n]);
    }
    std::fs::write(outp, &data).map_err(|e| e.to_string())?;
    println!("frames={} salida={} bytes", frames.len(), data.len());
    Ok(())
}

fn compare(args: &[String]) -> Result<(), String> {
    let monitor: i64 = flag(args, "--monitor").and_then(|s| s.parse().ok()).unwrap_or(1);
    let pairs: usize = flag(args, "--pairs").and_then(|s| s.parse().ok()).unwrap_or(40);
    let region = flag(args, "--region").and_then(|s| {
        let v: Vec<i32> = s.split(',').filter_map(|x| x.trim().parse().ok()).collect();
        (v.len() == 4).then(|| Region { left: v[0], top: v[1], width: v[2], height: v[3] })
    });
    let sides = Sides { top: true, right: true, bottom: true, left: true };
    let quiet: LogFn = Arc::new(|_: &str, _: &str| {});
    let mut g = ScreenCapture::new(quiet.clone());
    let mut d = ScreenCapture::new(quiet);
    g.set_capture_mode("gdi");
    d.set_capture_mode("dxgi");
    let reg = g.resolve_region(region, monitor).ok_or("sin region/monitor")?;
    let (mut ok_pairs, mut zero_pairs, mut min_diff, mut max_diff) = (0usize, 0usize, usize::MAX, 0usize);
    let (mut sides_n, mut tries) = (0usize, 0usize);
    while ok_pairs < pairs && tries < pairs * 40 {
        tries += 1;
        std::thread::sleep(Duration::from_millis(30));
        if !d.capture_region(reg, monitor, sides) || d.last_frame_backend != Some(crate::screen::Backend::Dxgi) {
            continue;
        }
        if !g.capture_region(reg, monitor, sides) {
            continue;
        }
        let (bg, bd) = (g.bands(), d.bands());
        let mut diff = 0usize;
        for i in 0..4 {
            match (bg.get(i), bd.get(i)) {
                (Some(a), Some(b)) if a.width == b.width && a.height == b.height => {
                    sides_n += 1;
                    diff += a
                        .bgra
                        .as_chunks::<4>()
                        .0
                        .iter()
                        .zip(b.bgra.as_chunks::<4>().0)
                        .map(|(x, y)| (0..3).filter(|&c| x[c] != y[c]).count())
                        .sum::<usize>();
                }
                _ => diff += usize::MAX / 16,
            }
        }
        ok_pairs += 1;
        zero_pairs += usize::from(diff == 0);
        min_diff = min_diff.min(diff);
        max_diff = max_diff.max(diff);
    }
    println!(
        "region={reg:?} parejas={ok_pairs} parejas_identicas={zero_pairs} bytes_distintos_min={min_diff} max={max_diff} bandas_comparadas={sides_n}"
    );
    g.release();
    d.release();
    Ok(())
}

fn thread_cycles() -> u64 {
    let mut c = 0u64;
    // SAFETY: GetCurrentThread devuelve un pseudo-handle valido.
    unsafe { QueryThreadCycleTime(GetCurrentThread(), &mut c) };
    c
}

fn process_cycles() -> u64 {
    let mut c = 0u64;
    // SAFETY: GetCurrentProcess devuelve un pseudo-handle valido.
    unsafe { QueryProcessCycleTime(GetCurrentProcess(), &mut c) };
    c
}

/// `~MHz` del registro (igual que `auditoria_2026-11/cyc.py`).
fn cpu_hz() -> f64 {
    use windows_sys::Win32::System::Registry::{HKEY_LOCAL_MACHINE, KEY_READ, RegOpenKeyExW, RegQueryValueExW};
    let key: Vec<u16> = "HARDWARE\\DESCRIPTION\\System\\CentralProcessor\\0\0".encode_utf16().collect();
    let val: Vec<u16> = "~MHz\0".encode_utf16().collect();
    let mut h = std::ptr::null_mut();
    let mut mhz = 0u32;
    let mut sz = 4u32;
    // SAFETY: llamadas FFI con buffers locales validos.
    unsafe {
        if RegOpenKeyExW(HKEY_LOCAL_MACHINE, key.as_ptr(), 0, KEY_READ, &mut h) == 0 {
            RegQueryValueExW(
                h,
                val.as_ptr(),
                std::ptr::null(),
                std::ptr::null_mut(),
                &mut mhz as *mut u32 as *mut u8,
                &mut sz,
            );
            windows_sys::Win32::System::Registry::RegCloseKey(h);
        }
    }
    f64::from(mhz) * 1e6
}

fn bench(args: &[String]) -> Result<(), String> {
    let mode = args.first().ok_or("falta modo")?;
    let fps: f64 = args.get(1).and_then(|s| s.parse().ok()).ok_or("falta fps")?;
    let secs: f64 = args.get(2).and_then(|s| s.parse().ok()).ok_or("falta segundos")?;
    let cfg = load_profile(args.get(3).ok_or("falta perfil")?)?;
    let counts = counts_from_cfg(&cfg);
    let interval = 1.0 / fps;
    let params = extract_params(&cfg, counts, interval);
    let sides = Sides { top: counts.top > 0, right: counts.right > 0, bottom: counts.bottom > 0, left: counts.left > 0 };
    let region = region_from_cfg(&cfg);
    let mon = 1i64;
    let mut cap = ScreenCapture::new(Arc::new(|_: &str, _: &str| {}));
    cap.set_capture_mode(mode);
    cap.set_expected_fps(fps);
    let reg = cap.resolve_region(region, mon).ok_or("sin region")?;
    let mut out = Vec::new();
    let tick = |cap: &mut ScreenCapture, out: &mut Vec<u8>| {
        if cap.capture_region(reg, mon, sides) {
            cap.extract_led_colors(&params, out);
        }
    };
    // calentamiento (40 ticks como prof_capture.py)
    for _ in 0..40 {
        tick(&mut cap, &mut out);
        std::thread::sleep(Duration::from_secs_f64(interval));
    }
    let n = (secs * fps) as usize;
    let (mut tcyc, mut maxcyc) = (0u64, 0u64);
    let (p0, w0) = (process_cycles(), Instant::now());
    let mut next = Instant::now();
    for _ in 0..n {
        let c0 = thread_cycles();
        tick(&mut cap, &mut out);
        let d = thread_cycles() - c0;
        tcyc += d;
        maxcyc = maxcyc.max(d);
        next += Duration::from_secs_f64(interval);
        let now = Instant::now();
        if next > now {
            std::thread::sleep(next - now);
        } else {
            next = now;
        }
    }
    let wall = w0.elapsed().as_secs_f64();
    let pc = process_cycles() - p0;
    let hz = cpu_hz();
    let ms = |c: f64| c / hz * 1000.0;
    println!(
        "{{\"mode\":\"{mode}\",\"backend\":\"{:?}\",\"ticks\":{n},\"hz\":{hz},\"thread_ms_per_tick\":{:.4},\"thread_max_ms\":{:.3},\"process_cpu_pct_of_core\":{:.3},\"process_ms_per_tick\":{:.4}}}",
        cap.last_frame_backend,
        ms(tcyc as f64 / n.max(1) as f64),
        ms(maxcyc as f64),
        100.0 * (pc as f64 / hz) / wall,
        ms(pc as f64 / n.max(1) as f64)
    );
    cap.release();
    let _ = SIDE_NAMES;
    Ok(())
}
