//! `Os` real del detector de juegos: Win32 directo (user32, kernel32, psapi,
//! dwmapi, shell32, advapi32). Sin procesos externos, sin shell, sin enumerar
//! procesos (solo `EnumWindows` y consultas por pid de las ventanas vistas).
//! Un fallo (proceso elevado, ventana desaparecida, registro ausente) devuelve
//! el mismo valor "vacio" que Python en ese caso.

use crate::capture::Region;
use crate::game_detector::{Hwnd, Os, ProcDetails, RULES_TEMPLATE};
use std::collections::HashSet;
use std::ffi::c_void;
use std::path::PathBuf;
use windows_sys::Wdk::System::Threading::{NtQueryInformationProcess, ProcessBasicInformation};
use windows_sys::Win32::Foundation::{CloseHandle, FILETIME, HANDLE, HMODULE, LPARAM, POINT, RECT};
use windows_sys::Win32::Graphics::Dwm::{DWMWA_CLOAKED, DwmGetWindowAttribute};
use windows_sys::Win32::Graphics::Gdi::{GetMonitorInfoW, MONITOR_DEFAULTTONEAREST, MONITORINFO, MonitorFromWindow};
use windows_sys::Win32::System::ProcessStatus::{EnumProcessModulesEx, GetModuleBaseNameW, LIST_MODULES_ALL};
use windows_sys::Win32::System::Registry::{
    HKEY, HKEY_CURRENT_USER, KEY_READ, REG_EXPAND_SZ, REG_SZ, RegCloseKey, RegEnumKeyExW, RegOpenKeyExW,
    RegQueryInfoKeyW, RegQueryValueExW,
};
use windows_sys::Win32::System::SystemInformation::GetSystemTimeAsFileTime;
use windows_sys::Win32::System::Threading::{
    GetCurrentProcess, GetCurrentProcessId, GetProcessTimes, OpenProcess, PROCESS_BASIC_INFORMATION,
    PROCESS_QUERY_INFORMATION, PROCESS_QUERY_LIMITED_INFORMATION, PROCESS_VM_READ, QueryFullProcessImageNameW,
};
use windows_sys::Win32::UI::Shell::SHQueryUserNotificationState;
use windows_sys::Win32::UI::WindowsAndMessaging::{
    EnumWindows, GA_ROOT, GW_OWNER, GetAncestor, GetClassNameW, GetForegroundWindow, GetWindow, GetWindowRect,
    GetWindowThreadProcessId, IsIconic, IsWindowVisible, WindowFromPoint,
};

/// Clases del shell que nunca cuentan (`_SHELL_CLASSES`).
const SHELL_CLASSES: [&str; 4] = ["Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"];
/// Maximo de modulos que Python lee (`wintypes.HMODULE * 1024`).
const MAX_MODULES: usize = 1024;

pub struct WinOs {
    own_pid: u32,
    own_ppid: u32,
    rules_path: Option<PathBuf>,
}

/// Carpeta de perfiles (donde vive `game_rules.json`), como `app_paths.profiles_dir()`:
/// 1. `AMBILIGHT_PROFILES_DIR` (sobrescritura explicita, para pruebas)
/// 2. `<carpeta del exe>\profiles` si existe (instalacion: exe junto a la UI)
/// 3. `<proyecto>\codigo-fuente\profiles` si el exe esta en `core-rs\target\release`
/// 4. `<carpeta del exe>\profiles` (se crea)
pub fn profiles_dir() -> Option<PathBuf> {
    if let Some(p) = std::env::var_os("AMBILIGHT_PROFILES_DIR").filter(|p| !p.is_empty()) {
        return Some(PathBuf::from(p));
    }
    let exe_dir = std::env::current_exe().ok()?.parent()?.to_path_buf();
    let beside = exe_dir.join("profiles");
    if beside.is_dir() {
        return Some(beside);
    }
    let dev = exe_dir.join("..").join("..").join("..").join("codigo-fuente").join("profiles");
    if dev.is_dir() {
        return Some(dev);
    }
    Some(beside)
}

impl WinOs {
    pub fn new() -> Self {
        WinOs { own_pid: unsafe { GetCurrentProcessId() }, own_ppid: parent_pid(), rules_path: profiles_dir().map(|d| d.join("game_rules.json")) }
    }
}

/// Pid del proceso padre (la UI): `NtQueryInformationProcess`, sin enumerar procesos.
fn parent_pid() -> u32 {
    let mut pbi: PROCESS_BASIC_INFORMATION = unsafe { std::mem::zeroed() };
    let mut ret = 0u32;
    let st = unsafe {
        NtQueryInformationProcess(
            GetCurrentProcess(),
            ProcessBasicInformation,
            &mut pbi as *mut _ as *mut c_void,
            std::mem::size_of::<PROCESS_BASIC_INFORMATION>() as u32,
            &mut ret,
        )
    };
    if st >= 0 { pbi.InheritedFromUniqueProcessId as u32 } else { 0 }
}

fn h(hwnd: Hwnd) -> *mut c_void {
    hwnd as *mut c_void
}

fn eq_ascii(w: &[u16], s: &str) -> bool {
    w.len() == s.len() && w.iter().zip(s.bytes()).all(|(&a, b)| a == b as u16)
}

struct EnumCtx<'a> {
    out: &'a mut Vec<(Hwnd, u32)>,
    skip: [u32; 3],
}

unsafe extern "system" fn enum_cb(hwnd: HANDLE, lparam: LPARAM) -> i32 {
    // SAFETY: `lparam` es el `*mut EnumCtx` que `enum_windows` mantiene vivo durante EnumWindows.
    let ctx = unsafe { &mut *(lparam as *mut EnumCtx) };
    unsafe {
        if IsWindowVisible(hwnd) == 0 || !GetWindow(hwnd, GW_OWNER).is_null() {
            return 1;
        }
        let mut cloaked = 0u32;
        DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED as u32, &mut cloaked as *mut _ as *mut c_void, 4);
        if cloaked != 0 {
            return 1;
        }
        let mut cls = [0u16; 64];
        let n = GetClassNameW(hwnd, cls.as_mut_ptr(), 64).clamp(0, 64) as usize;
        if SHELL_CLASSES.iter().any(|c| eq_ascii(&cls[..n], c)) {
            return 1;
        }
        let mut pid = 0u32;
        GetWindowThreadProcessId(hwnd, &mut pid);
        if !ctx.skip.contains(&pid) {
            ctx.out.push((hwnd as isize, pid));
        }
    }
    1
}

fn ft_u64(ft: &FILETIME) -> u64 {
    ((ft.dwHighDateTime as u64) << 32) | ft.dwLowDateTime as u64
}

fn wide_to_string(w: &[u16]) -> String {
    String::from_utf16_lossy(w)
}

impl Os for WinOs {
    fn enum_windows(&mut self, out: &mut Vec<(Hwnd, u32)>) {
        let mut ctx = EnumCtx { out, skip: [self.own_pid, self.own_ppid, 0] };
        unsafe {
            EnumWindows(Some(enum_cb), &mut ctx as *mut EnumCtx as LPARAM);
        }
    }

    fn foreground(&mut self) -> Hwnd {
        unsafe { GetForegroundWindow() as isize }
    }

    fn root_window_at_center(&mut self, r: Region) -> Hwnd {
        let pt = POINT { x: r.left + r.width.div_euclid(2), y: r.top + r.height.div_euclid(2) };
        unsafe {
            let w = WindowFromPoint(pt);
            if w.is_null() { 0 } else { GetAncestor(w, GA_ROOT) as isize }
        }
    }

    fn pid_of(&mut self, hwnd: Hwnd) -> u32 {
        let mut pid = 0u32;
        unsafe {
            GetWindowThreadProcessId(h(hwnd), &mut pid);
        }
        pid
    }

    fn process_ctime(&mut self, pid: u32) -> u64 {
        unsafe {
            let ph = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
            if ph.is_null() {
                return 0;
            }
            let z = FILETIME { dwLowDateTime: 0, dwHighDateTime: 0 };
            let (mut c, mut e, mut k, mut u) = (z, z, z, z);
            let ct = if GetProcessTimes(ph, &mut c, &mut e, &mut k, &mut u) != 0 { ft_u64(&c) } else { 0 };
            CloseHandle(ph);
            ct
        }
    }

    fn process_details(&mut self, pid: u32) -> ProcDetails {
        unsafe {
            let mut path = String::new();
            let ph = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
            if !ph.is_null() {
                let mut buf = [0u16; 1024];
                let mut n = 1024u32;
                if QueryFullProcessImageNameW(ph, 0, buf.as_mut_ptr(), &mut n) != 0 {
                    path = wide_to_string(&buf[..(n as usize).min(1024)]);
                }
                CloseHandle(ph);
            }
            let h2 = OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_INFORMATION, 0, pid);
            let h_ok = !h2.is_null();
            if h_ok {
                CloseHandle(h2);
            }
            ProcDetails { path, h_ok }
        }
    }

    fn enum_modules(&mut self, pid: u32) -> Option<HashSet<String>> {
        unsafe {
            let ph = OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_INFORMATION, 0, pid);
            if ph.is_null() {
                return None;
            }
            let mut arr: [HMODULE; MAX_MODULES] = [std::ptr::null_mut(); MAX_MODULES];
            let mut need = 0u32;
            let ok = EnumProcessModulesEx(
                ph,
                arr.as_mut_ptr(),
                std::mem::size_of_val(&arr) as u32,
                &mut need,
                LIST_MODULES_ALL,
            ) != 0;
            let out = if ok {
                let count = (need as usize / std::mem::size_of::<HMODULE>()).min(MAX_MODULES);
                let mut name = [0u16; 260];
                let mut set = HashSet::with_capacity(count);
                for &m in &arr[..count] {
                    let n = GetModuleBaseNameW(ph, m, name.as_mut_ptr(), 260) as usize;
                    if n > 0 {
                        set.insert(wide_to_string(&name[..n.min(260)]).to_lowercase());
                    }
                }
                Some(set)
            } else {
                None
            };
            CloseHandle(ph);
            out
        }
    }

    fn process_age_s(&mut self, ctime: u64) -> f64 {
        if ctime == 0 {
            return 0.0;
        }
        let mut ft = FILETIME { dwLowDateTime: 0, dwHighDateTime: 0 };
        unsafe {
            GetSystemTimeAsFileTime(&mut ft);
        }
        (ft_u64(&ft).saturating_sub(ctime)) as f64 / 1e7
    }

    fn is_iconic(&mut self, hwnd: Hwnd) -> bool {
        unsafe { IsIconic(h(hwnd)) != 0 }
    }

    fn covers_monitor(&mut self, hwnd: Hwnd) -> bool {
        unsafe {
            let mut r: RECT = std::mem::zeroed();
            if GetWindowRect(h(hwnd), &mut r) == 0 {
                return false;
            }
            let hmon = MonitorFromWindow(h(hwnd), MONITOR_DEFAULTTONEAREST);
            let mut mi: MONITORINFO = std::mem::zeroed();
            mi.cbSize = std::mem::size_of::<MONITORINFO>() as u32;
            if hmon.is_null() || GetMonitorInfoW(hmon, &mut mi) == 0 {
                return false;
            }
            let m = mi.rcMonitor;
            r.left <= m.left && r.top <= m.top && r.right >= m.right && r.bottom >= m.bottom
        }
    }

    fn notification_state(&mut self) -> i32 {
        let mut st = 0i32;
        let hr = unsafe { SHQueryUserNotificationState(&mut st) };
        if hr == 0 { st } else { 0 }
    }

    fn read_game_config_store(&mut self) -> HashSet<String> {
        read_game_config_store()
    }

    fn rules_stat(&mut self) -> Result<u128, String> {
        let p = self.rules_path.as_ref().ok_or("sin carpeta de perfiles")?;
        if !p.exists() {
            if let Some(dir) = p.parent() {
                std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
            }
            std::fs::write(p, RULES_TEMPLATE).map_err(|e| e.to_string())?;
        }
        let m = std::fs::metadata(p).map_err(|e| e.to_string())?.modified().map_err(|e| e.to_string())?;
        Ok(m.duration_since(std::time::UNIX_EPOCH).map(|d| d.as_nanos()).unwrap_or(0))
    }

    fn rules_text(&mut self) -> Result<String, String> {
        let p = self.rules_path.as_ref().ok_or("sin carpeta de perfiles")?;
        // UTF-8 estricto como `read_text(encoding="utf-8")`: bytes invalidos = error.
        let b = std::fs::read(p).map_err(|e| e.to_string())?;
        String::from_utf8(b).map_err(|e| format!("utf-8 no válido: {e}"))
    }
}

fn wide_nul(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}

/// Ejecutables que Windows (Game Bar / Game Mode) reconoce como juegos.
fn read_game_config_store() -> HashSet<String> {
    let mut out = HashSet::new();
    unsafe {
        let mut root: HKEY = std::ptr::null_mut();
        let sub = wide_nul("System\\GameConfigStore\\Children");
        if RegOpenKeyExW(HKEY_CURRENT_USER, sub.as_ptr(), 0, KEY_READ, &mut root) != 0 {
            return out;
        }
        let mut n = 0u32;
        let ok = RegQueryInfoKeyW(
            root,
            std::ptr::null_mut(),
            std::ptr::null_mut(),
            std::ptr::null(),
            &mut n,
            std::ptr::null_mut(),
            std::ptr::null_mut(),
            std::ptr::null_mut(),
            std::ptr::null_mut(),
            std::ptr::null_mut(),
            std::ptr::null_mut(),
            std::ptr::null_mut(),
        ) == 0;
        if ok {
            let value = wide_nul("MatchedExeFullPath");
            for i in 0..n {
                let mut name = [0u16; 256];
                let mut len = 256u32;
                if RegEnumKeyExW(
                    root,
                    i,
                    name.as_mut_ptr(),
                    &mut len,
                    std::ptr::null(),
                    std::ptr::null_mut(),
                    std::ptr::null_mut(),
                    std::ptr::null_mut(),
                ) != 0
                {
                    continue;
                }
                name[(len as usize).min(255)] = 0;
                let mut sk: HKEY = std::ptr::null_mut();
                if RegOpenKeyExW(root, name.as_ptr(), 0, KEY_READ, &mut sk) != 0 {
                    continue;
                }
                let mut ty = 0u32;
                let mut size = 0u32;
                if RegQueryValueExW(sk, value.as_ptr(), std::ptr::null(), &mut ty, std::ptr::null_mut(), &mut size) == 0
                    && (ty == REG_SZ || ty == REG_EXPAND_SZ)
                    && size >= 2
                {
                    let mut buf = vec![0u16; (size as usize).div_ceil(2) + 1];
                    let mut sz2 = size;
                    if RegQueryValueExW(sk, value.as_ptr(), std::ptr::null(), &mut ty, buf.as_mut_ptr() as *mut u8, &mut sz2) == 0 {
                        let end = buf.iter().position(|&c| c == 0).unwrap_or(buf.len());
                        if end > 0 {
                            out.insert(wide_to_string(&buf[..end]).to_lowercase());
                        }
                    }
                }
                RegCloseKey(sk);
            }
        }
        RegCloseKey(root);
    }
    out
}
