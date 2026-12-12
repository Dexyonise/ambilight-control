//! Llamadas Win32 minimas del nucleo (equivalentes a las de `core_process.py`
//! y `win_process_group.py`). Sin procesos externos ni shell.

use windows_sys::Win32::Foundation::HANDLE;
use windows_sys::Win32::Media::{timeBeginPeriod, timeEndPeriod};
use windows_sys::Win32::System::Threading::{
    GetCurrentProcess, GetCurrentThread, NORMAL_PRIORITY_CLASS, SetPriorityClass, SetThreadPriority,
    THREAD_PRIORITY_BELOW_NORMAL,
};
use windows_sys::Win32::UI::Shell::SetCurrentProcessExplicitAppUserModelID;

pub const APP_USER_MODEL_ID: &str = "Ambilight.Control";
/// Resolucion de timer (ms). NO cambiar: 3 ms mantiene LEDs estables con poco
/// impacto global (ver `_tune_windows_timing` en Python).
pub const TIMER_PERIOD_MS: u32 = 3;

pub fn set_app_user_model_id() {
    let w: Vec<u16> = APP_USER_MODEL_ID.encode_utf16().chain(std::iter::once(0)).collect();
    unsafe {
        let _ = SetCurrentProcessExplicitAppUserModelID(w.as_ptr());
    }
}

/// timeBeginPeriod(3) + prioridad de proceso NORMAL.
pub fn tune_windows_timing() {
    unsafe {
        timeBeginPeriod(TIMER_PERIOD_MS);
        let h: HANDLE = GetCurrentProcess();
        SetPriorityClass(h, NORMAL_PRIORITY_CLASS);
    }
}

pub fn end_windows_timing() {
    unsafe {
        timeEndPeriod(TIMER_PERIOD_MS);
    }
}

/// Prioridad BELOW_NORMAL (-1) para el hilo actual (hilos de captura y LED).
pub fn set_thread_below_normal() {
    unsafe {
        SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_BELOW_NORMAL);
    }
}
