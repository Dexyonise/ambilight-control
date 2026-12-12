//! Vigilancia de cortes en la salida LED (diagnostico de parpadeos).
//!
//! - Pausa de envio: dos envios a la tira separados mas de lo normal. El hilo
//!   LED envia un frame por captura aunque la imagen sea negra, asi que una
//!   pausa no depende del contenido de la pantalla.
//! - Negro breve: la captura pasa de color a negro y vuelve en poco tiempo.
//!   Las pantallas de carga suelen durar mas y no se registran.

use std::time::{Duration, Instant};

/// Pausa minima que se avisa (se usa el mayor entre esto y 3 intervalos).
pub const GAP_MIN: Duration = Duration::from_millis(300);
/// Un negro de la captura mas largo que esto se considera contenido.
pub const DARK_MAX: Duration = Duration::from_millis(1500);
/// Byte maximo que cuenta como "negro" (todas las componentes).
pub const DARK_LEVEL: u8 = 8;

#[derive(Debug, PartialEq)]
pub enum Event {
    /// Pausa entre envios, en ms.
    Gap(u64),
    /// Negro breve de la captura, en ms.
    BriefDark(u64),
}

#[derive(Default)]
pub struct LedWatch {
    last_send: Option<Instant>,
    dark_since: Option<Instant>,
    seen_color: bool,
}

pub fn is_dark(rgb: &[u8]) -> bool {
    !rgb.is_empty() && rgb.iter().all(|&b| b <= DARK_LEVEL)
}

impl LedWatch {
    /// Olvida el estado (arranque, parada o cambio de modo): la espera no cuenta.
    pub fn reset(&mut self) {
        *self = LedWatch::default();
    }

    /// Llamar justo despues de cada envio a la tira.
    pub fn on_send(&mut self, now: Instant, interval: Duration) -> Option<Event> {
        let limit = GAP_MIN.max(interval * 3);
        let ev = match self.last_send {
            Some(t) if now.saturating_duration_since(t) > limit => {
                Some(Event::Gap(now.saturating_duration_since(t).as_millis() as u64))
            }
            _ => None,
        };
        self.last_send = Some(now);
        ev
    }

    /// Llamar con cada frame nuevo de la captura (antes de interpolar).
    pub fn on_frame(&mut self, now: Instant, rgb: &[u8]) -> Option<Event> {
        if is_dark(rgb) {
            if self.seen_color && self.dark_since.is_none() {
                self.dark_since = Some(now);
            }
            return None;
        }
        self.seen_color = true;
        let start = self.dark_since.take()?;
        let dur = now.saturating_duration_since(start);
        (dur <= DARK_MAX).then_some(Event::BriefDark(dur.as_millis() as u64))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const IV: Duration = Duration::from_millis(50);

    #[test]
    fn envios_regulares_no_avisan() {
        let mut w = LedWatch::default();
        let t0 = Instant::now();
        for i in 0..100 {
            assert_eq!(w.on_send(t0 + IV * i, IV), None);
        }
    }

    #[test]
    fn pausa_larga_avisa_una_vez() {
        let mut w = LedWatch::default();
        let t0 = Instant::now();
        w.on_send(t0, IV);
        assert_eq!(w.on_send(t0 + Duration::from_millis(700), IV), Some(Event::Gap(700)));
        assert_eq!(w.on_send(t0 + Duration::from_millis(750), IV), None);
    }

    #[test]
    fn umbral_escala_con_fps_bajos() {
        let mut w = LedWatch::default();
        let t0 = Instant::now();
        let iv = Duration::from_millis(200); // 5 FPS
        w.on_send(t0, iv);
        assert_eq!(w.on_send(t0 + Duration::from_millis(550), iv), None);
    }

    #[test]
    fn reset_no_cuenta_la_espera() {
        let mut w = LedWatch::default();
        let t0 = Instant::now();
        w.on_send(t0, IV);
        w.reset();
        assert_eq!(w.on_send(t0 + Duration::from_secs(10), IV), None);
    }

    #[test]
    fn negro_breve_se_detecta() {
        let mut w = LedWatch::default();
        let t0 = Instant::now();
        let color = [200u8, 10, 30];
        let black = [0u8, 3, 8];
        assert_eq!(w.on_frame(t0, &color), None);
        assert_eq!(w.on_frame(t0 + IV, &black), None);
        assert_eq!(w.on_frame(t0 + IV * 5, &black), None);
        assert_eq!(w.on_frame(t0 + IV * 9, &color), Some(Event::BriefDark(400)));
    }

    #[test]
    fn pantalla_de_carga_larga_no_avisa() {
        let mut w = LedWatch::default();
        let t0 = Instant::now();
        w.on_frame(t0, &[100, 100, 100]);
        w.on_frame(t0 + IV, &[0, 0, 0]);
        assert_eq!(w.on_frame(t0 + Duration::from_secs(4), &[100, 100, 100]), None);
    }

    #[test]
    fn negro_inicial_no_avisa() {
        let mut w = LedWatch::default();
        let t0 = Instant::now();
        w.on_frame(t0, &[0, 0, 0]);
        assert_eq!(w.on_frame(t0 + IV * 4, &[90, 0, 0]), None);
    }

    #[test]
    fn umbral_de_negro() {
        assert!(is_dark(&[0, 8, 8]));
        assert!(!is_dark(&[0, 9, 0]));
        assert!(!is_dark(&[]));
    }
}
