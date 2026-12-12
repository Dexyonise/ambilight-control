//! Vigilancia de cortes en la salida LED (diagnostico de parpadeos).
//!
//! - Pausa de envio: dos envios a la tira separados mas de lo normal. El hilo
//!   LED envia un frame por captura aunque la imagen sea negra, asi que una
//!   pausa no depende del contenido de la pantalla.
//! - Negro breve: la captura pasa de color a negro y vuelve en poco tiempo.
//!   Las pantallas de carga suelen durar mas y no se registran.
//! - Hueco de captura: dos frames de la captura separados mas de lo normal.
//! - Hilo despierto tarde / ciclo de captura lento: distinguen un PC sin CPU
//!   libre de una llamada de captura bloqueada.
//!
//! Keep-alive: el firmware Adalight apaga la tira si deja de recibir datos, asi
//! que sin frames nuevos (p. ej. Windows niega la captura) se reenvia el ultimo
//! color cada `KEEPALIVE`.

use std::time::{Duration, Instant};

/// Pausa minima que se avisa (se usa el mayor entre esto y 3 intervalos).
pub const GAP_MIN: Duration = Duration::from_millis(300);
/// Un negro de la captura mas largo que esto se considera contenido.
pub const DARK_MAX: Duration = Duration::from_millis(1500);
/// Byte maximo que cuenta como "negro" (todas las componentes).
pub const DARK_LEVEL: u8 = 8;
/// Reenvio del ultimo color sin frames nuevos (menor que `GAP_MIN`).
pub const KEEPALIVE: Duration = Duration::from_millis(200);
/// Retraso al despertar o duracion de un ciclo de captura que se avisa.
pub const STALL_MIN: Duration = Duration::from_millis(250);

#[derive(Debug, PartialEq)]
pub enum Event {
    /// Pausa entre envios, en ms.
    Gap(u64),
    /// Negro breve de la captura, en ms.
    BriefDark(u64),
    /// Pausa entre frames de la captura, en ms.
    CaptureGap(u64),
    /// El hilo LED desperto tarde, en ms de retraso.
    LateWake(u64),
    /// Un ciclo de captura tardo esto, en ms.
    SlowCapture(u64),
}

#[derive(Default)]
pub struct LedWatch {
    last_send: Option<Instant>,
    last_frame: Option<Instant>,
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

    /// Toca reenviar el ultimo color (keep-alive).
    pub fn keepalive_due(&self, now: Instant) -> bool {
        self.last_send.is_some_and(|t| now.saturating_duration_since(t) >= KEEPALIVE)
    }

    /// Espera maxima por un frame sin pasarse del siguiente keep-alive.
    pub fn wait_for(&self, now: Instant, wait: Duration) -> Duration {
        match self.last_send {
            Some(t) => {
                let left = KEEPALIVE.saturating_sub(now.saturating_duration_since(t));
                wait.min(left.max(Duration::from_millis(1)))
            }
            None => wait,
        }
    }

    /// Llamar con cada frame nuevo de la captura: avisa si llego tarde.
    pub fn on_frame_gap(&mut self, now: Instant, interval: Duration) -> Option<Event> {
        let limit = GAP_MIN.max(interval * 3);
        let ev = match self.last_frame {
            Some(t) if now.saturating_duration_since(t) > limit => {
                Some(Event::CaptureGap(now.saturating_duration_since(t).as_millis() as u64))
            }
            _ => None,
        };
        self.last_frame = Some(now);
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

/// `waited` = lo que tardo en volver una espera de `wait` sin frame.
pub fn late_wake(waited: Duration, wait: Duration) -> Option<Event> {
    let late = waited.saturating_sub(wait);
    (late > STALL_MIN).then_some(Event::LateWake(late.as_millis() as u64))
}

pub fn slow_capture(took: Duration) -> Option<Event> {
    (took > STALL_MIN).then_some(Event::SlowCapture(took.as_millis() as u64))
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
    fn keepalive_tras_200_ms_sin_envio() {
        let mut w = LedWatch::default();
        let t0 = Instant::now();
        assert!(!w.keepalive_due(t0), "sin envios previos no hay nada que reenviar");
        w.on_send(t0, IV);
        assert!(!w.keepalive_due(t0 + Duration::from_millis(150)));
        assert!(w.keepalive_due(t0 + KEEPALIVE));
    }

    #[test]
    fn espera_no_pasa_del_keepalive() {
        let mut w = LedWatch::default();
        let t0 = Instant::now();
        let wait = Duration::from_millis(500);
        assert_eq!(w.wait_for(t0, wait), wait);
        w.on_send(t0, IV);
        assert_eq!(w.wait_for(t0 + Duration::from_millis(50), wait), Duration::from_millis(150));
        assert_eq!(w.wait_for(t0 + Duration::from_secs(1), wait), Duration::from_millis(1));
    }

    #[test]
    fn keepalive_evita_aviso_de_pausa() {
        let mut w = LedWatch::default();
        let t0 = Instant::now();
        for i in 0..20 {
            assert_eq!(w.on_send(t0 + KEEPALIVE * i, IV), None);
        }
    }

    #[test]
    fn hueco_de_captura_avisa() {
        let mut w = LedWatch::default();
        let t0 = Instant::now();
        assert_eq!(w.on_frame_gap(t0, IV), None);
        assert_eq!(w.on_frame_gap(t0 + IV, IV), None);
        assert_eq!(
            w.on_frame_gap(t0 + IV + Duration::from_millis(900), IV),
            Some(Event::CaptureGap(900))
        );
        w.reset();
        assert_eq!(w.on_frame_gap(t0 + Duration::from_secs(9), IV), None);
    }

    #[test]
    fn hilo_despierta_tarde() {
        let w = Duration::from_millis(100);
        assert_eq!(late_wake(Duration::from_millis(300), w), None);
        assert_eq!(late_wake(Duration::from_millis(900), w), Some(Event::LateWake(800)));
    }

    #[test]
    fn ciclo_de_captura_lento() {
        assert_eq!(slow_capture(Duration::from_millis(120)), None);
        assert_eq!(slow_capture(Duration::from_millis(1400)), Some(Event::SlowCapture(1400)));
    }

    #[test]
    fn umbral_de_negro() {
        assert!(is_dark(&[0, 8, 8]));
        assert!(!is_dark(&[0, 9, 0]));
        assert!(!is_dark(&[]));
    }
}
