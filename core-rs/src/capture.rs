//! Interfaz de captura y tipos compartidos (paralelo a `core/capture.py`).
//!   1. `resolve_region`  -> region virtual a capturar (UI explicita o monitor).
//!   2. `capture_region`  -> deja las bandas BGRA de los lados activos dentro
//!      de la fuente (buffers reutilizados, sin asignaciones por frame).
//!   3. `extract_led_colors` -> bytes RGB en orden de cable (right, top, left,
//!      bottom) a partir de las ultimas bandas capturadas; el estado de
//!      suavizado y el atajo de pantalla estatica viven dentro de la fuente.
//!   4. `generate_preview_colors` -> preview espacial (sin inversiones).
//!
//! Implementaciones: `screen::ScreenCapture` (GDI/DXGI, fase 2) y `NullCapture`.

use serde_json::{Value, json};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Region {
    pub left: i32,
    pub top: i32,
    pub width: i32,
    pub height: i32,
}

/// Lados con LEDs activos que hay que capturar.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Sides {
    pub top: bool,
    pub right: bool,
    pub bottom: bool,
    pub left: bool,
}

/// Franja de pixeles BGRA (4 bytes/pixel, filas contiguas, sin relleno).
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Band {
    pub width: usize,
    pub height: usize,
    pub bgra: Vec<u8>,
}

impl Band {
    /// Ajusta el tamano reutilizando la capacidad (el contenido queda sin definir).
    pub fn resize(&mut self, width: usize, height: usize) {
        self.width = width;
        self.height = height;
        self.bgra.resize(width * height * 4, 0);
    }

    /// Copia el contenido de otra banda reutilizando el buffer.
    pub fn copy_from(&mut self, o: &Band) {
        self.width = o.width;
        self.height = o.height;
        self.bgra.clear();
        self.bgra.extend_from_slice(&o.bgra);
    }

    pub fn is_empty(&self) -> bool {
        self.width == 0 || self.height == 0 || self.bgra.is_empty()
    }
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Bands {
    pub top: Option<Band>,
    pub right: Option<Band>,
    pub bottom: Option<Band>,
    pub left: Option<Band>,
}

/// Indice de lado: 0 top, 1 right, 2 bottom, 3 left.
pub const SIDE_NAMES: [&str; 4] = ["top", "right", "bottom", "left"];

impl Bands {
    pub fn get(&self, i: usize) -> Option<&Band> {
        match i {
            0 => self.top.as_ref(),
            1 => self.right.as_ref(),
            2 => self.bottom.as_ref(),
            _ => self.left.as_ref(),
        }
    }

    pub fn slot(&mut self, i: usize) -> &mut Option<Band> {
        match i {
            0 => &mut self.top,
            1 => &mut self.right,
            2 => &mut self.bottom,
            _ => &mut self.left,
        }
    }
}

/// Numero de LEDs por lado (ya a 0 si el lado esta desactivado).
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct LedCounts {
    pub top: usize,
    pub right: usize,
    pub bottom: usize,
    pub left: usize,
}

impl LedCounts {
    pub fn total(&self) -> usize {
        self.top + self.right + self.bottom + self.left
    }
}

/// Parametros de `extract_led_colors` (mismos nombres que en Python).
#[derive(Debug, Clone, PartialEq)]
pub struct ExtractParams {
    pub counts: LedCounts,
    pub top_inv: bool,
    pub right_inv: bool,
    pub bottom_inv: bool,
    pub left_inv: bool,
    pub brightness: f64,
    pub saturation: f64,
    pub smoothing: f64,
    pub frame_dt: f64,
    pub blur: f64,
    pub gamma: f64,
    pub brightness_gain: f64,
    pub saturation_gain: f64,
    pub color_temp: i64,
    pub red_gain: f64,
    pub green_gain: f64,
    pub blue_gain: f64,
}

/// Peticion de una banda en coordenadas de escritorio: origen y tamano fuente,
/// y tamano de destino tras el reescalado.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Req {
    pub sx: i32,
    pub sy: i32,
    pub sw: i32,
    pub sh: i32,
    pub dw: i32,
    pub dh: i32,
}

/// Colores de preview por lado, en orden espacial.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Preview {
    pub top: Vec<[u8; 3]>,
    pub right: Vec<[u8; 3]>,
    pub bottom: Vec<[u8; 3]>,
    pub left: Vec<[u8; 3]>,
}

impl Preview {
    pub fn to_json(&self) -> Value {
        json!({
            "top": self.top, "right": self.right,
            "bottom": self.bottom, "left": self.left,
        })
    }
}

pub trait CaptureSource: Send {
    /// `false` en la fuente nula (el nucleo avisa una vez por arranque).
    fn implemented(&self) -> bool {
        true
    }
    fn set_capture_mode(&mut self, mode: &str);
    fn set_expected_fps(&mut self, fps: f64);
    /// `region` = la de la config (si trae `left/top/width/height`).
    fn resolve_region(&mut self, region: Option<Region>, monitor_index: i64) -> Option<Region>;
    /// Captura las bandas de los lados pedidos y las deja dentro de la fuente.
    /// `false` = fallo de captura (ya registrado con tasa limitada).
    fn capture_region(&mut self, region: Region, monitor_index: i64, sides: Sides) -> bool;
    /// Equivalente a `_grab_scaled` (GDI siempre): sonda de barras negras.
    fn grab_scaled(&mut self, q: Req, out: &mut Band) -> bool;
    /// Colores LED (orden de cable) de las ultimas bandas capturadas. `false` si no hay nada.
    fn extract_led_colors(&mut self, params: &ExtractParams, out: &mut Vec<u8>) -> bool;
    fn generate_preview_colors(&mut self, counts: LedCounts) -> Preview;
    /// Arranque limpio (contadores de fallos de captura).
    fn reset_fail_counters(&mut self);
    /// Cambio de monitor/region: olvidar color/luma previos de zonas y buffers de suavizado.
    fn reset_zone_state(&mut self);
    /// Libera recursos con afinidad de hilo (GDI/D3D) al parar los workers.
    fn release(&mut self);
}

/// Fuente nula: no captura nada (`resolve_region` devuelve `None`).
#[allow(dead_code)]
pub struct NullCapture;

impl CaptureSource for NullCapture {
    fn implemented(&self) -> bool {
        false
    }
    fn set_capture_mode(&mut self, _mode: &str) {}
    fn set_expected_fps(&mut self, _fps: f64) {}
    fn resolve_region(&mut self, _region: Option<Region>, _monitor_index: i64) -> Option<Region> {
        None
    }
    fn capture_region(&mut self, _r: Region, _m: i64, _s: Sides) -> bool {
        false
    }
    fn grab_scaled(&mut self, _: Req, _: &mut Band) -> bool {
        false
    }
    fn extract_led_colors(&mut self, _p: &ExtractParams, _out: &mut Vec<u8>) -> bool {
        false
    }
    fn generate_preview_colors(&mut self, _c: LedCounts) -> Preview {
        Preview::default()
    }
    fn reset_fail_counters(&mut self) {}
    fn reset_zone_state(&mut self) {}
    fn release(&mut self) {}
}
