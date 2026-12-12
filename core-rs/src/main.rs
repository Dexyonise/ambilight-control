// Sin consola en release; stdin/stdout por pipes siguen funcionando.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod blackbars;
mod capture;
mod config;
mod core;
mod device;
mod diag;
mod dxgi;
mod extract;
mod game_detector;
mod game_os;
mod game_replay;
mod gdi;
mod ipc;
mod led;
mod ledwatch;
mod monitors;
mod npcompat;
mod protocol;
mod screen;
mod winapi;

use std::io::{BufRead, BufReader};
use std::sync::mpsc;

fn spawn_stdin_reader(tx: mpsc::Sender<core::Event>) {
    std::thread::Builder::new()
        .name("StdinReader".into())
        .spawn(move || {
            let mut r = BufReader::new(std::io::stdin());
            let mut buf = Vec::new();
            loop {
                buf.clear();
                match r.read_until(b'\n', &mut buf) {
                    Ok(0) | Err(_) => break,
                    Ok(_) => {
                        let line = String::from_utf8_lossy(&buf);
                        if line.trim().is_empty() {
                            continue;
                        }
                        let ev = match ipc::parse_command(&line) {
                            Ok(c) => core::Event::Cmd(c),
                            Err(e) => core::Event::Bad(e),
                        };
                        if tx.send(ev).is_err() {
                            return;
                        }
                    }
                }
            }
            // EOF: la UI murio o cerro stdin -> negro y salir.
            let _ = tx.send(core::Event::Eof);
        })
        .expect("no se pudo crear el hilo de stdin");
}

fn main() {
    // Modos de diagnostico (sin IPC ni dispositivo): ver `diag.rs`.
    let args: Vec<String> = std::env::args().collect();
    if diag::run(&args) {
        return;
    }

    // Mismo AppUserModelID que la UI; luego timer 3 ms + prioridad NORMAL.
    winapi::set_app_user_model_id();
    winapi::tune_windows_timing();

    let (tx, rx) = mpsc::channel();
    spawn_stdin_reader(tx);
    let mut core = core::Core::new(ipc::Out::stdout(), rx, |log| Box::new(screen::ScreenCapture::new(log)));
    // `--no-device`: diagnostico sin tocar puertos serie/HID (ver diag.rs).
    core.run(!args.iter().any(|a| a == "--no-device"));

    winapi::end_windows_timing();
}
