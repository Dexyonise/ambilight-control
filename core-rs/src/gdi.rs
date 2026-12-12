//! Captura GDI por banda (`_gdi_ensure` + `_grab_scaled` de `core/capture.py`).
//!
//! RUTA ESTABLE: mismo comportamiento que Python. DIBSection 260x260 BGRA
//! reutilizable, StretchBlt COLORONCOLOR (BitBlt si no hay escalado), sin
//! CAPTUREBLT (sin cursor), recreacion del contexto si el blit falla.
//! Detalle heredado de Python: el DIB mide 260 px de ancho, de modo que una
//! sonda de ancho > 260 (barras negras, `min(W, 320)`) solo devuelve las
//! primeras 260 columnas del reescalado a `dw`.

use crate::capture::{Band, Req};
use std::ffi::c_void;
use windows_sys::Win32::Graphics::Gdi::{
    BITMAPINFO, BITMAPINFOHEADER, BI_RGB, BitBlt, CreateCompatibleDC, CreateDIBSection, DIB_RGB_COLORS,
    DeleteDC, DeleteObject, GetDC, HBITMAP, HDC, ReleaseDC, SRCCOPY, SelectObject, SetStretchBltMode, StretchBlt,
};

/// `max(_CAPTURE_MAX_LONG, _CAPTURE_DEPTH) + 4`
const DIB_DIM: usize = 260;
const COLORONCOLOR: i32 = 3;

struct Ctx {
    hdc_src: HDC,
    hdc_dst: HDC,
    hbmp: HBITMAP,
    old: *mut c_void,
    bits: *const u8,
}

#[derive(Default)]
pub struct GdiGrabber {
    ctx: Option<Ctx>,
}

// SAFETY: los HDC/HBITMAP se usan siempre desde un unico hilo a la vez (el
// hilo de captura, bajo el Mutex de la fuente) y se liberan al parar los
// workers, exactamente como en Python.
unsafe impl Send for GdiGrabber {}

impl GdiGrabber {
    pub fn release(&mut self) {
        let Some(c) = self.ctx.take() else { return };
        unsafe {
            if !c.old.is_null() {
                SelectObject(c.hdc_dst, c.old);
            }
            if !c.hbmp.is_null() {
                DeleteObject(c.hbmp);
            }
            if !c.hdc_dst.is_null() {
                DeleteDC(c.hdc_dst);
            }
            if !c.hdc_src.is_null() {
                ReleaseDC(std::ptr::null_mut(), c.hdc_src);
            }
        }
    }

    fn ensure(&mut self) -> bool {
        if self.ctx.is_some() {
            return true;
        }
        unsafe {
            let hdc_src = GetDC(std::ptr::null_mut());
            if hdc_src.is_null() {
                return false;
            }
            let hdc_dst = CreateCompatibleDC(hdc_src);
            let mut bmi: BITMAPINFO = std::mem::zeroed();
            bmi.bmiHeader = BITMAPINFOHEADER {
                biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                biWidth: DIB_DIM as i32,
                biHeight: -(DIB_DIM as i32), // top-down
                biPlanes: 1,
                biBitCount: 32,
                biCompression: BI_RGB,
                biSizeImage: (DIB_DIM * DIB_DIM * 4) as u32,
                biXPelsPerMeter: 0,
                biYPelsPerMeter: 0,
                biClrUsed: 0,
                biClrImportant: 0,
            };
            let mut bits: *mut c_void = std::ptr::null_mut();
            let hbmp = CreateDIBSection(hdc_src, &bmi, DIB_RGB_COLORS, &mut bits, std::ptr::null_mut(), 0);
            if hbmp.is_null() || bits.is_null() || hdc_dst.is_null() {
                if !hbmp.is_null() {
                    DeleteObject(hbmp);
                }
                if !hdc_dst.is_null() {
                    DeleteDC(hdc_dst);
                }
                ReleaseDC(std::ptr::null_mut(), hdc_src);
                return false;
            }
            let old = SelectObject(hdc_dst, hbmp);
            SetStretchBltMode(hdc_dst, COLORONCOLOR);
            self.ctx = Some(Ctx { hdc_src, hdc_dst, hbmp, old, bits: bits as *const u8 });
        }
        true
    }

    fn blit(&self, sx: i32, sy: i32, sw: i32, sh: i32, dw: i32, dh: i32) -> bool {
        let Some(c) = self.ctx.as_ref() else { return false };
        unsafe {
            if dw == sw && dh == sh {
                BitBlt(c.hdc_dst, 0, 0, dw, dh, c.hdc_src, sx, sy, SRCCOPY) != 0
            } else {
                StretchBlt(c.hdc_dst, 0, 0, dw, dh, c.hdc_src, sx, sy, sw, sh, SRCCOPY) != 0
            }
        }
    }

    /// Region de pantalla (sx,sy,sw,sh) -> `out` (BGRA, dh filas x min(dw,260) columnas), sin cursor.
    pub fn grab_scaled(&mut self, q: Req, out: &mut Band) -> bool {
        let Req { sx, sy, sw, sh, dw, dh } = q;
        if dw <= 0 || dh <= 0 || sw <= 0 || sh <= 0 {
            return false;
        }
        if dh as usize > DIB_DIM {
            // Python: lectura fuera del DIB -> excepcion -> liberar y fallar
            self.release();
            return false;
        }
        if !self.ensure() {
            return false;
        }
        if !self.blit(sx, sy, sw, sh, dw, dh) {
            // DC o bitmap invalido (p. ej. tras cambio de hilo): recrear GDI
            self.release();
            if !self.ensure() || !self.blit(sx, sy, sw, sh, dw, dh) {
                return false;
            }
        }
        let Some(c) = self.ctx.as_ref() else { return false };
        let w = (dw as usize).min(DIB_DIM);
        let h = dh as usize;
        out.resize(w, h);
        // SAFETY: `bits` apunta a DIB_DIM*DIB_DIM*4 bytes vivos mientras `ctx` exista; h,w <= DIB_DIM.
        unsafe {
            for y in 0..h {
                let src = std::slice::from_raw_parts(c.bits.add(y * DIB_DIM * 4), w * 4);
                out.bgra[y * w * 4..(y + 1) * w * 4].copy_from_slice(src);
            }
        }
        true
    }
}

impl Drop for GdiGrabber {
    fn drop(&mut self) {
        self.release();
    }
}
