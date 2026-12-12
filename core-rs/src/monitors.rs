//! Lista de monitores equivalente a `mss.monitors` (`core/monitors.py` la usa):
//! indice 0 = escritorio virtual completo, 1.. = cada monitor en el orden de
//! `EnumDisplayMonitors`, con la geometria de `rcMonitor`.

use std::ffi::c_void;
use windows_sys::Win32::Foundation::{LPARAM, RECT};
use windows_sys::Win32::Graphics::Gdi::{EnumDisplayMonitors, HDC, HMONITOR};
use windows_sys::Win32::UI::HiDpi::{PROCESS_PER_MONITOR_DPI_AWARE, SetProcessDpiAwareness};
use windows_sys::Win32::UI::WindowsAndMessaging::{
    GetSystemMetrics, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN, SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN,
};

use crate::capture::Region;

/// mss fija DPI per-monitor al crear su contexto; sin esto GDI virtualiza
/// coordenadas en pantallas escaladas. Idempotente (ignora E_ACCESSDENIED).
pub fn set_dpi_awareness() {
    unsafe {
        let _ = SetProcessDpiAwareness(PROCESS_PER_MONITOR_DPI_AWARE);
    }
}

unsafe extern "system" fn enum_cb(_h: HMONITOR, _dc: HDC, rect: *mut RECT, data: LPARAM) -> i32 {
    if rect.is_null() || data == 0 {
        return 1;
    }
    // SAFETY: `data` es el `*mut Vec<Region>` que pasa `enumerate` y `rect` lo da Windows.
    unsafe {
        let v = &mut *(data as *mut Vec<Region>);
        let r = *rect;
        v.push(Region { left: r.left, top: r.top, width: r.right - r.left, height: r.bottom - r.top });
    }
    1
}

/// `[0]` = escritorio virtual, `[1..]` = monitores.
pub fn enumerate() -> Vec<Region> {
    let mut v: Vec<Region> = Vec::with_capacity(4);
    unsafe {
        v.push(Region {
            left: GetSystemMetrics(SM_XVIRTUALSCREEN),
            top: GetSystemMetrics(SM_YVIRTUALSCREEN),
            width: GetSystemMetrics(SM_CXVIRTUALSCREEN),
            height: GetSystemMetrics(SM_CYVIRTUALSCREEN),
        });
        EnumDisplayMonitors(std::ptr::null_mut::<c_void>(), std::ptr::null(), Some(enum_cb), &mut v as *mut Vec<Region> as LPARAM);
    }
    v
}

/// `resolve_region` sin region explicita: monitor `idx` (1..) o el primero.
pub fn pick(mons: &[Region], monitor_index: i64) -> Option<Region> {
    if monitor_index >= 1 && (monitor_index as usize) < mons.len() {
        Some(mons[monitor_index as usize])
    } else if mons.len() > 1 {
        Some(mons[1])
    } else {
        None
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pick_como_python() {
        let r = |l| Region { left: l, top: 0, width: 10, height: 10 };
        let m = [r(-5), r(0), r(10)];
        assert_eq!(pick(&m, 1), Some(r(0)));
        assert_eq!(pick(&m, 2), Some(r(10)));
        assert_eq!(pick(&m, 3), Some(r(0))); // fuera de rango -> primero
        assert_eq!(pick(&m, 0), Some(r(0)));
        assert_eq!(pick(&m, -4), Some(r(0)));
        assert_eq!(pick(&m[..1], 1), None);
    }

    #[test]
    fn enumera_al_menos_el_virtual() {
        let m = enumerate();
        assert!(!m.is_empty());
    }
}
