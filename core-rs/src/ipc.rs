//! IPC JSON Lines: comandos de stdin y mensajes a stdout (ver PROTOCOLO.md),
//! mas la agrupacion de logs repetidos.

use serde::Deserialize;
use serde_json::{Value, json};
use std::collections::HashMap;
use std::io::Write;
use std::sync::Mutex;

pub const CMD_START: &str = "start";
pub const CMD_STOP: &str = "stop";
pub const CMD_CONFIG: &str = "config";
pub const CMD_COLORFULL: &str = "colorfull";
pub const CMD_QUIT: &str = "quit";

#[derive(Debug, Deserialize, PartialEq)]
pub struct Command {
    pub cmd: String,
    #[serde(default)]
    pub payload: Value,
}

pub fn parse_command(line: &str) -> Result<Command, String> {
    serde_json::from_str::<Command>(line.trim()).map_err(|e| e.to_string())
}

/// Formatea un mensaje nucleo->UI como una linea JSON (sin salto de linea).
pub fn format_message(msg: &str, payload: Value) -> String {
    json!({ "msg": msg, "payload": payload }).to_string()
}

/// Escritor de stdout compartido; cada mensaje es una linea y se vacia al instante.
pub struct Out {
    w: Mutex<Box<dyn Write + Send>>,
}

impl Out {
    pub fn stdout() -> Self {
        Out { w: Mutex::new(Box::new(std::io::stdout())) }
    }

    /// Errores de escritura ignorados (la UI puede haber muerto; el EOF de stdin
    /// ya provoca la salida).
    pub fn send(&self, msg: &str, payload: Value) {
        let line = format_message(msg, payload);
        if let Ok(mut w) = self.w.lock() {
            let _ = w.write_all(line.as_bytes());
            let _ = w.write_all(b"\n");
            let _ = w.flush();
        }
    }
}

/// Deduplicacion de logs ERROR/CRITICAL/WARNING en ventanas de 1 s
/// ("mensaje (xN)"), igual que `CoreProcess._log`.
#[derive(Default)]
pub struct LogAgg {
    map: HashMap<String, (u32, f64)>,
}

impl LogAgg {
    /// `now` en segundos (reloj monotono). Devuelve el texto a emitir, si hay.
    pub fn process(&mut self, msg: &str, level: &str, now: f64) -> Option<String> {
        if !matches!(level, "ERROR" | "CRITICAL" | "WARNING") {
            return Some(msg.to_string());
        }
        let key = format!("{level}|{msg}");
        match self.map.get_mut(&key) {
            None => {
                self.map.insert(key, (1, now));
                Some(msg.to_string())
            }
            Some(entry) => {
                let (count, t0) = *entry;
                if now - t0 < 1.0 {
                    entry.0 = count + 1;
                    return None;
                }
                let out = if count > 1 {
                    format!("{msg} (\u{d7}{count})")
                } else {
                    msg.to_string()
                };
                *entry = (1, now);
                self.map.retain(|_, v| now - v.1 <= 5.0);
                Some(out)
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parsea_comandos() {
        let c = parse_command(r#"{"cmd":"start","payload":{"mode":"colorfull","fps_target":15}}"#).unwrap();
        assert_eq!(c.cmd, "start");
        assert_eq!(c.payload["fps_target"], 15);
        let s = parse_command("{\"cmd\":\"stop\",\"payload\":null}\r\n").unwrap();
        assert_eq!(s.cmd, "stop");
        assert!(s.payload.is_null());
        let q = parse_command(r#"{"cmd":"quit"}"#).unwrap();
        assert_eq!(q.cmd, "quit");
        assert!(q.payload.is_null());
        assert!(parse_command("no es json").is_err());
        assert!(parse_command(r#"{"payload":1}"#).is_err());
    }

    #[test]
    fn formatea_mensajes() {
        assert_eq!(
            format_message("log", json!(["hola", "INFO"])),
            r#"{"msg":"log","payload":["hola","INFO"]}"#
        );
        assert_eq!(format_message("status", json!(true)), r#"{"msg":"status","payload":true}"#);
        assert_eq!(
            format_message("device", json!([false, "", ""])),
            r#"{"msg":"device","payload":[false,"",""]}"#
        );
    }

    #[test]
    fn dedup_log() {
        let mut a = LogAgg::default();
        // INFO/DEBUG nunca se agrupan
        assert_eq!(a.process("x", "INFO", 0.0).as_deref(), Some("x"));
        assert_eq!(a.process("x", "INFO", 0.1).as_deref(), Some("x"));
        // primer ERROR pasa; repeticiones dentro de 1 s se suprimen
        assert_eq!(a.process("e", "ERROR", 10.0).as_deref(), Some("e"));
        assert_eq!(a.process("e", "ERROR", 10.2), None);
        assert_eq!(a.process("e", "ERROR", 10.9), None);
        // pasada la ventana: se emite con contador (3 apariciones sin contar la primera = count 3)
        assert_eq!(a.process("e", "ERROR", 11.5).as_deref(), Some("e (\u{d7}3)"));
        // nueva ventana desde 11.5: una sola repeticion tras la ventana -> sin contador
        assert_eq!(a.process("e", "ERROR", 13.0).as_deref(), Some("e"));
        // mismo texto con otro nivel es otra clave
        assert_eq!(a.process("e", "WARNING", 13.1).as_deref(), Some("e"));
        // claves viejas (>5 s) se limpian al emitir
        assert_eq!(a.process("z", "ERROR", 20.0).as_deref(), Some("z"));
        assert_eq!(a.process("e", "ERROR", 30.0).as_deref(), Some("e"));
    }
}
