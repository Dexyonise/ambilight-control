//! Port de la parte de `core/device.py` que usa el nucleo: busqueda y conexion
//! de la tira (serie con Moni-A, HID VID/PID), envio de frames y negro.

use crate::protocol::{
    HID_PID, HID_VID, hid_build_offline_cfg, hid_send_frame_packets, serial_encode_frame,
    serial_parse_info, serial_query_info_cmd,
};
use serialport::{ClearBuffer, SerialPort};
use std::collections::HashSet;
use std::io::{ErrorKind, Read, Write};
use std::sync::{Arc, Mutex};
use std::time::Duration;

pub type LogFn = Arc<dyn Fn(&str, &str) + Send + Sync>;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DeviceType {
    Serial,
    Hid,
}

/// Dispositivo encontrado en un escaneo (aun sin abrir).
#[derive(Debug, Clone)]
pub struct DeviceInfo {
    pub port: String,
    pub model: String,
    #[allow(dead_code)] // se conserva por paridad con SkydimoDevice.serial_id
    pub serial_id: String,
    pub device_type: DeviceType,
    pub led_count: usize,
}

enum Conn {
    Serial(Box<dyn SerialPort>),
    Hid(hidapi::HidDevice),
}

pub struct ConnectedDevice {
    pub info: DeviceInfo,
    conn: Conn,
}

pub const SKY_VID: u16 = 0x1A86;
pub const SKY_PIDS: [u16; 5] = [0x7523, 0x55D4, 0x7522, 0x7520, 0xE316];

pub fn led_count_for_model(model_id: &str) -> usize {
    match model_id.to_uppercase().as_str() {
        "SK0121" => 51,
        "SK0124" => 54,
        "SK0127" => 65,
        "SK0132" => 77,
        "SK0134" => 71,
        "SK0149" => 107,
        "SK0201" => 40,
        "SK0202" => 60,
        "SK0204" => 50,
        "SK0402" => 72,
        "SK0403" => 96,
        "SK0404" => 144,
        "SK0L21" => 76,
        "SK0L24" => 80,
        "SK0L27" => 96,
        "SK0L32" => 114,
        "SKB124" => 104,
        "SKB127" => 122,
        "SKB132" => 138,
        _ => 66,
    }
}

/// Error de envio: el hilo LED distingue timeout (purgar buffer) de perdida.
#[derive(Debug)]
pub enum SendError {
    Timeout,
    Other(String),
}

// ---------------------------------------------------------------- Escaneo

#[derive(Debug, Clone)]
struct Candidate {
    port: String,
    vid: Option<u16>,
    pid: Option<u16>,
}

/// Escaneo de dispositivos. Va aparte del `DeviceManager` para no tener que
/// bloquear el envio de frames durante un escaneo largo (sondeo de puertos).
pub struct DeviceScanner {
    log: LogFn,
    perm_denied: Arc<Mutex<HashSet<String>>>,
}

impl DeviceScanner {
    pub fn new(log: LogFn, perm_denied: Arc<Mutex<HashSet<String>>>) -> Self {
        DeviceScanner { log, perm_denied }
    }

    pub fn scan_devices(&self, quiet: bool) -> Vec<DeviceInfo> {
        let mut found = self.scan_serial(quiet);
        found.extend(self.scan_hid(quiet));
        found
    }

    fn scan_serial(&self, quiet: bool) -> Vec<DeviceInfo> {
        let mut devices = Vec::new();
        let mut candidates = setupapi_skydimo_com_ports(&self.log, quiet);
        if candidates.is_empty() {
            candidates = self.serialport_candidates(quiet);
        }
        if !quiet {
            (self.log)(&format!("Candidatos Skydimo (COM): {}", candidates.len()), "DEBUG");
        }
        let mut seen: HashSet<String> = HashSet::new();
        for cand in candidates {
            if cand.port.is_empty() || !seen.insert(cand.port.clone()) {
                continue;
            }
            if self.perm_denied.lock().map(|s| s.contains(&cand.port)).unwrap_or(false) {
                continue;
            }
            if !quiet {
                let fmt = |v: Option<u16>| v.map(|x| x.to_string()).unwrap_or_else(|| "None".into());
                (self.log)(
                    &format!("  Probando {} (VID={} PID={})", cand.port, fmt(cand.vid), fmt(cand.pid)),
                    "DEBUG",
                );
            }
            if let Some(dev) = self.probe_serial_port(&cand.port, quiet) {
                (self.log)(
                    &format!("Dispositivo Skydimo encontrado: {} en {}", dev.model, dev.port),
                    "INFO",
                );
                devices.push(dev);
            }
        }
        devices
    }

    /// Fallback si SetupAPI no enumera (equivalente al de pyserial.list_ports).
    fn serialport_candidates(&self, quiet: bool) -> Vec<Candidate> {
        let mut out = Vec::new();
        match serialport::available_ports() {
            Ok(ports) => {
                for p in ports {
                    let (vid, pid, text) = match &p.port_type {
                        serialport::SerialPortType::UsbPort(u) => (
                            Some(u.vid),
                            Some(u.pid),
                            format!(
                                "{} {}",
                                u.manufacturer.clone().unwrap_or_default(),
                                u.product.clone().unwrap_or_default()
                            ),
                        ),
                        _ => (None, None, String::new()),
                    };
                    if is_skydimo_serial_candidate(vid, pid, &text) {
                        out.push(Candidate { port: p.port_name, vid, pid });
                    }
                }
            }
            Err(e) => {
                if !quiet {
                    (self.log)(&format!("Error listando puertos: {e}"), "ERROR");
                }
            }
        }
        out
    }

    /// Probe breve: abre, envia Moni-A, lee y cierra siempre.
    fn probe_serial_port(&self, port: &str, quiet: bool) -> Option<DeviceInfo> {
        let result = (|| -> Result<Option<DeviceInfo>, String> {
            let mut ser = serialport::new(port, 115_200)
                .timeout(Duration::from_millis(250))
                .open()
                .map_err(|e| e.to_string())?;
            let _ = ser.write_data_terminal_ready(true); // pyserial las activa al abrir
            let _ = ser.write_request_to_send(true);
            let _ = ser.clear(ClearBuffer::All);
            ser.write_all(serial_query_info_cmd()).map_err(|e| e.to_string())?;
            let _ = ser.flush();

            let mut response = String::new();
            for _ in 0..6 {
                let mut buf = [0u8; 64];
                let n = match ser.read(&mut buf) {
                    Ok(n) => n,
                    Err(e) if e.kind() == ErrorKind::TimedOut => 0,
                    Err(e) => return Err(e.to_string()),
                };
                if n == 0 {
                    break;
                }
                // latin-1: un byte = un caracter
                response.extend(buf[..n].iter().map(|&b| b as char));
                if response.contains('\n') || response.contains('\r') || response.chars().count() >= 63 {
                    break;
                }
            }
            if !quiet {
                (self.log)(&format!("  Respuesta de {port}: {:?}", truncate_chars(&response, 40)), "DEBUG");
            }
            match serial_parse_info(&response) {
                Some(info) => {
                    if let Ok(mut s) = self.perm_denied.lock() {
                        s.remove(port);
                    }
                    let led_count = led_count_for_model(&info.model);
                    Ok(Some(DeviceInfo {
                        port: port.to_string(),
                        model: info.model,
                        serial_id: info.serial_id,
                        device_type: DeviceType::Serial,
                        led_count,
                    }))
                }
                None => {
                    if !quiet {
                        (self.log)(&format!("  {port} no es Skydimo (sin protocolo válido)"), "DEBUG");
                    }
                    Ok(None)
                }
            }
        })();
        match result {
            Ok(v) => v,
            Err(err_str) => {
                let low = err_str.to_lowercase();
                let is_perm = low.contains("permissionerror")
                    || low.contains("acceso denegado")
                    || low.contains("access is denied")
                    || low.contains("denied")
                    || low.contains("busy")
                    || low.contains("could not open port");
                if is_perm {
                    let mut set = self.perm_denied.lock().unwrap_or_else(|e| e.into_inner());
                    if !set.contains(port) {
                        if !quiet {
                            (self.log)(&format!("  {port}: acceso denegado / ocupado — se omite"), "DEBUG");
                        }
                        set.insert(port.to_string());
                    }
                } else if !quiet {
                    (self.log)(&format!("  {port}: {err_str}"), "DEBUG");
                }
                None
            }
        }
    }

    fn scan_hid(&self, quiet: bool) -> Vec<DeviceInfo> {
        let mut devices = Vec::new();
        match hidapi::HidApi::new() {
            Ok(api) => {
                for d in api.device_list() {
                    if d.vendor_id() == HID_VID && d.product_id() == HID_PID {
                        let serial = d.serial_number().unwrap_or("").to_string();
                        let product = d.product_string().unwrap_or("").to_string();
                        devices.push(DeviceInfo {
                            port: format!("HID:{HID_VID:04X}:{HID_PID:04X}:{serial}"),
                            model: if product.is_empty() { "LED HID".to_string() } else { product },
                            serial_id: serial,
                            device_type: DeviceType::Hid,
                            led_count: 66,
                        });
                    }
                }
            }
            Err(e) => {
                if !quiet {
                    (self.log)(&format!("Error escaneando HID: {e}"), "ERROR");
                }
            }
        }
        devices
    }
}

fn truncate_chars(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}

/// `_is_skydimo_serial_candidate` (texto = descripcion/fabricante/producto/hwid).
pub fn is_skydimo_serial_candidate(vid: Option<u16>, pid: Option<u16>, text: &str) -> bool {
    let text = text.to_lowercase();
    if text.contains("skydimo") {
        return true;
    }
    if vid == Some(SKY_VID) {
        if pid.map(|p| SKY_PIDS.contains(&p)).unwrap_or(false) {
            return true;
        }
        if text.contains("ch340") || text.contains("ch341") {
            return true;
        }
    }
    if text.contains("vid_1a86") {
        for p in ["pid_7523", "pid_55d4", "pid_7522", "pid_7520", "pid_e316"] {
            if text.contains(p) {
                return true;
            }
        }
    }
    false
}

/// Extrae (vid, pid) de un Instance ID tipo `USB\VID_1A86&PID_7523\...`
/// (equivale a `VID_([0-9A-Fa-f]{4}).*PID_([0-9A-Fa-f]{4})`, insensible a mayusculas).
pub fn parse_vid_pid(instance_id: &str) -> Option<(u16, u16)> {
    let up = instance_id.to_uppercase();
    let hex4 = |s: &str| -> Option<u16> {
        let h = s.get(..4)?;
        if h.chars().all(|c| c.is_ascii_hexdigit()) { u16::from_str_radix(h, 16).ok() } else { None }
    };
    let vpos = up.find("VID_")?;
    let vid = hex4(&up[vpos + 4..])?;
    // `.*` voraz: el ultimo "PID_" posterior que tenga 4 hex
    let after = vpos + 4;
    let mut search_end = up.len();
    while let Some(p) = up[after..search_end].rfind("PID_") {
        let abs = after + p;
        if let Some(pid) = hex4(&up[abs + 4..]) {
            return Some((vid, pid));
        }
        search_end = abs;
    }
    None
}

// SetupAPI + CfgMgr32 + registro (pasos 1-4 de `_setupapi_skydimo_com_ports`).
fn setupapi_skydimo_com_ports(log: &LogFn, quiet: bool) -> Vec<Candidate> {
    use windows_sys::Win32::Devices::DeviceAndDriverInstallation::*;
    use windows_sys::Win32::System::Registry::{KEY_READ, RegCloseKey, RegQueryValueExW};
    use windows_sys::core::GUID;

    const DN_STARTED: u32 = 0x0000_0008;
    let mut out = Vec::new();
    unsafe {
        let mut guid: GUID = std::mem::zeroed();
        let mut req: u32 = 0;
        let class: Vec<u16> = "Ports\0".encode_utf16().collect();
        if SetupDiClassGuidsFromNameW(class.as_ptr(), &mut guid, 1, &mut req) == 0 {
            return out;
        }
        let hdev = SetupDiGetClassDevsW(&guid, std::ptr::null(), std::ptr::null_mut(), DIGCF_PRESENT);
        if hdev == 0 || hdev == -1 {
            return out;
        }
        let mut index = 0u32;
        loop {
            let mut data: SP_DEVINFO_DATA = std::mem::zeroed();
            data.cbSize = std::mem::size_of::<SP_DEVINFO_DATA>() as u32;
            if SetupDiEnumDeviceInfo(hdev, index, &mut data) == 0 {
                break;
            }
            index += 1;

            // Paso 2: Instance ID -> VID/PID
            let mut buf = [0u16; 512];
            if SetupDiGetDeviceInstanceIdW(hdev, &data, buf.as_mut_ptr(), 512, std::ptr::null_mut()) == 0 {
                continue;
            }
            let len = buf.iter().position(|&c| c == 0).unwrap_or(buf.len());
            let instance_id = String::from_utf16_lossy(&buf[..len]);
            let Some((vid, pid)) = parse_vid_pid(&instance_id) else { continue };
            if vid != SKY_VID || !SKY_PIDS.contains(&pid) {
                if !quiet {
                    let short: String = instance_id.chars().take(60).collect();
                    log(&format!("  SetupAPI: {short}… VID={vid:#06x} PID={pid:#06x} — no Skydimo"), "DEBUG");
                }
                continue;
            }

            // Paso 3: estado PnP
            let mut status: u32 = 0;
            let mut problem: u32 = 0;
            let cr = CM_Get_DevNode_Status(&mut status, &mut problem, data.DevInst, 0);
            if cr != 0 || (status & DN_STARTED) == 0 || problem != 0 {
                if !quiet {
                    log(&format!("  SetupAPI: dispositivo no listo (status={status:#x} problem={problem})"), "DEBUG");
                }
                continue;
            }

            // Paso 4: PortName desde el registro del dispositivo
            let hkey = SetupDiOpenDevRegKey(hdev, &data, DICS_FLAG_GLOBAL, 0, DIREG_DEV, KEY_READ);
            if hkey.is_null() || hkey as isize == -1 {
                continue;
            }
            let mut port_buf = [0u16; 64];
            let mut size: u32 = std::mem::size_of_val(&port_buf) as u32;
            let mut reg_type: u32 = 0;
            let name: Vec<u16> = "PortName\0".encode_utf16().collect();
            let err = RegQueryValueExW(
                hkey,
                name.as_ptr(),
                std::ptr::null(),
                &mut reg_type,
                port_buf.as_mut_ptr() as *mut u8,
                &mut size,
            );
            RegCloseKey(hkey);
            if err != 0 {
                continue;
            }
            let plen = port_buf.iter().position(|&c| c == 0).unwrap_or(port_buf.len());
            let port_name = String::from_utf16_lossy(&port_buf[..plen]).trim().to_string();
            if !port_name.to_uppercase().starts_with("COM") {
                continue;
            }
            if !quiet {
                log(&format!("  SetupAPI OK: {port_name} VID={vid:#06x} PID={pid:#06x}"), "DEBUG");
            }
            out.push(Candidate { port: port_name, vid: Some(vid), pid: Some(pid) });
        }
        SetupDiDestroyDeviceInfoList(hdev);
    }
    out
}

// ---------------------------------------------------------------- Conexion

/// Conexion y envio. El hilo LED es el unico escritor; el `Mutex` externo solo
/// serializa con connect/disconnect.
pub struct DeviceManager {
    log: LogFn,
    pub current: Option<ConnectedDevice>,
    perm_denied: Arc<Mutex<HashSet<String>>>,
}

impl DeviceManager {
    pub fn new(log: LogFn, perm_denied: Arc<Mutex<HashSet<String>>>) -> Self {
        DeviceManager { log, current: None, perm_denied }
    }

    pub fn is_connected(&self) -> bool {
        self.current.is_some()
    }

    pub fn connect(&mut self, info: DeviceInfo) -> bool {
        self.disconnect();
        let res = match info.device_type {
            DeviceType::Serial => connect_serial(&info.port),
            DeviceType::Hid => connect_hid(),
        };
        match res {
            Ok(conn) => {
                (self.log)(&format!("Conectado: {} ({})", info.model, info.port), "INFO");
                self.current = Some(ConnectedDevice { info, conn });
                true
            }
            Err(e) => {
                (self.log)(&format!("Error al conectar {}: {e}", info.port), "ERROR");
                false
            }
        }
    }

    pub fn disconnect(&mut self) {
        let Some(mut dev) = self.current.take() else { return };
        if let Conn::Serial(s) = &mut dev.conn {
            let _ = s.clear(ClearBuffer::Output);
            let _ = s.clear(ClearBuffer::Input);
        }
        drop(dev); // cierra puerto / HID
        if let Ok(mut s) = self.perm_denied.lock() {
            s.clear();
        }
        (self.log)("Dispositivo desconectado", "INFO");
    }

    pub fn send_frame(&mut self, rgb: &[u8]) -> Result<bool, SendError> {
        let Some(dev) = self.current.as_mut() else { return Ok(false) };
        match &mut dev.conn {
            Conn::Serial(port) => {
                // Menos LEDs configurados que el hardware: rellenar en negro (no truncar).
                let need = dev.info.led_count.max(1) * 3;
                let packet = if rgb.len() < need {
                    let mut v = rgb.to_vec();
                    v.resize(need, 0);
                    serial_encode_frame(&v)
                } else {
                    serial_encode_frame(rgb)
                };
                port.write_all(&packet).map_err(|e| {
                    if e.kind() == ErrorKind::TimedOut {
                        SendError::Timeout
                    } else {
                        SendError::Other(e.to_string())
                    }
                })?;
                Ok(true)
            }
            Conn::Hid(h) => {
                for pkt in hid_send_frame_packets(rgb) {
                    let mut buf = Vec::with_capacity(pkt.len() + 1);
                    buf.push(0x00);
                    buf.extend_from_slice(&pkt);
                    h.write(&buf).map_err(|e| SendError::Other(e.to_string()))?;
                }
                Ok(true)
            }
        }
    }

    pub fn send_black(&mut self) -> Result<bool, SendError> {
        let Some(dev) = self.current.as_ref() else { return Ok(false) };
        let black = vec![0u8; dev.info.led_count * 3];
        self.send_frame(&black)
    }

    /// PurgeComm de salida tras un timeout de escritura.
    pub fn reset_output_buffer(&mut self) {
        if let Some(ConnectedDevice { conn: Conn::Serial(s), .. }) = self.current.as_mut() {
            let _ = s.clear(ClearBuffer::Output);
        }
    }

    pub fn model_and_port(&self) -> Option<(String, String)> {
        self.current.as_ref().map(|d| (d.info.model.clone(), d.info.port.clone()))
    }
}

fn connect_serial(port: &str) -> Result<Conn, String> {
    // Timeout de escritura corto (100 ms): si el buffer del driver se llena no
    // bloqueamos el hilo LED; se purga como hacia SerialWorker/pyserial.
    let mut p = serialport::new(port, 115_200)
        .timeout(Duration::from_millis(100))
        .open()
        .map_err(|e| e.to_string())?;
    let _ = p.write_data_terminal_ready(true); // pyserial las activa al abrir
    let _ = p.write_request_to_send(true);
    Ok(Conn::Serial(p))
}

fn connect_hid() -> Result<Conn, String> {
    let api = hidapi::HidApi::new().map_err(|e| e.to_string())?;
    let h = api.open(HID_VID, HID_PID).map_err(|e| e.to_string())?;
    let pkt = hid_build_offline_cfg(0, 0, true);
    let mut buf = vec![0u8];
    buf.extend_from_slice(&pkt);
    h.write(&buf).map_err(|e| e.to_string())?;
    Ok(Conn::Hid(h))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn vid_pid() {
        assert_eq!(parse_vid_pid(r"USB\VID_1A86&PID_7523\5&2A3&0&4"), Some((0x1A86, 0x7523)));
        assert_eq!(parse_vid_pid(r"usb\vid_1a86&pid_e316\x"), Some((0x1A86, 0xE316)));
        assert_eq!(parse_vid_pid(r"ACPI\PNP0501\0"), None);
    }

    #[test]
    fn candidatos() {
        assert!(is_skydimo_serial_candidate(Some(0x1A86), Some(0x7523), ""));
        assert!(is_skydimo_serial_candidate(Some(0x1A86), Some(0x9999), "usb-serial ch340"));
        assert!(is_skydimo_serial_candidate(None, None, "Skydimo strip"));
        assert!(!is_skydimo_serial_candidate(Some(0x0403), Some(0x6001), "FTDI"));
        assert!(!is_skydimo_serial_candidate(Some(0x1A86), Some(0x9999), "otro"));
    }

    #[test]
    fn leds_por_modelo() {
        assert_eq!(led_count_for_model("sk0204"), 50);
        assert_eq!(led_count_for_model("SKB132"), 138);
        assert_eq!(led_count_for_model("XXXX"), 66);
    }
}
