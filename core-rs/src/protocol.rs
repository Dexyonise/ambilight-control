//! Port de `core/protocol.py`: protocolo Skydimo para Serial y HID.

// Port completo: el nucleo no usa todas las funciones aun (las cubren los tests).
#![allow(dead_code)]

pub const SERIAL_FRAME_HEADER: [u8; 4] = [0x41, 0x64, 0x61, 0x00]; // "Ada\0"

/// "Ada\0" + hi + lo + RGB (hi/lo = numero de LEDs).
pub fn serial_encode_frame(rgb: &[u8]) -> Vec<u8> {
    let count = rgb.len() / 3;
    let mut out = Vec::with_capacity(6 + count * 3);
    out.extend_from_slice(&SERIAL_FRAME_HEADER);
    out.push(((count >> 8) & 0xFF) as u8);
    out.push((count & 0xFF) as u8);
    out.extend_from_slice(&rgb[..count * 3]);
    out
}

pub fn serial_encode_black(count: i64) -> Vec<u8> {
    let count = count.max(0) as usize;
    serial_encode_frame(&vec![0u8; count * 3])
}

pub fn serial_query_info_cmd() -> &'static [u8] {
    b"Moni-A"
}

#[derive(Debug, PartialEq, Eq, Clone)]
pub struct SerialInfo {
    pub model: String,
    pub serial_id: String,
}

/// Respuesta al comando Moni-A: 'SK0204,<bytes>'.
pub fn serial_parse_info(response: &str) -> Option<SerialInfo> {
    let response = response.trim_matches(|c| c == '\r' || c == '\n');
    // Python opera sobre caracteres (latin-1: 1 char = 1 byte).
    let chars: Vec<char> = response.chars().collect();
    if chars.len() < 6 {
        return None;
    }
    let head: String = chars[..2].iter().collect();
    if head.to_uppercase() != "SK" {
        return None;
    }
    let model: String = chars[..6].iter().collect::<String>().to_uppercase();
    let mut serial_id = "000000".to_string();
    if let Some(comma) = chars.iter().position(|&c| c == ',') {
        if comma < 6 {
            return None;
        }
        let rest: String = chars[comma + 1..].iter().collect();
        // Python: str.encode() (UTF-8) -> hex mayusculas.
        serial_id = rest.as_bytes().iter().map(|b| format!("{b:02X}")).collect();
    }
    Some(SerialInfo { model, serial_id })
}

// ---- HID ----

pub const HID_VID: u16 = 0x1A86;
pub const HID_PID: u16 = 0xE316;
pub const HID_CMD_BYTE: u8 = 0x01;
pub const HID_MAX_RGB_BYTES: usize = 60;
pub const HID_BATCH_LEDS: usize = 20;
pub const HID_CRC8_POLY: u8 = 0x07;
pub const HID_CMD_OFFLINE_CFG: u8 = 0x16;

pub fn crc8(data: &[u8]) -> u8 {
    let mut crc: u8 = 0;
    for &b in data {
        crc ^= b;
        for _ in 0..8 {
            crc = if crc & 0x80 != 0 { (crc << 1) ^ HID_CRC8_POLY } else { crc << 1 };
        }
    }
    crc
}

pub fn hid_build_rgb_packet(grb: &[u8], offset: usize) -> Vec<u8> {
    let mut payload = vec![HID_CMD_BYTE, (offset & 0xFF) as u8, ((offset >> 8) & 0xFF) as u8];
    let n = grb.len().min(HID_MAX_RGB_BYTES);
    payload.extend_from_slice(&grb[..n]);
    payload.resize(3 + HID_MAX_RGB_BYTES, 0);
    let crc = crc8(&payload);
    payload.push(crc);
    payload
}

pub fn hid_build_end_packet(total_leds: usize) -> Vec<u8> {
    let mut payload = vec![
        HID_CMD_BYTE,
        0xFF,
        0xFF,
        (total_leds & 0xFF) as u8,
        ((total_leds >> 8) & 0xFF) as u8,
    ];
    payload.resize(63, 0);
    let crc = crc8(&payload);
    payload.push(crc);
    payload
}

pub fn hid_build_command_packet(cmd: u8, payload: &[u8]) -> Vec<u8> {
    let mut body = vec![cmd];
    body.extend_from_slice(payload);
    body.resize(62, 0); // rellena o trunca a 62
    let crc = crc8(&body);
    let mut out = vec![HID_CMD_BYTE];
    out.extend_from_slice(&body);
    out.push(crc);
    out
}

pub fn hid_build_offline_cfg(effect_id: u8, brightness: u8, enable: bool) -> Vec<u8> {
    hid_build_command_packet(HID_CMD_OFFLINE_CFG, &[effect_id, brightness, enable as u8])
}

/// RGB -> GRB (intercambia canales 0 y 1 de cada LED). Ignora bytes sobrantes
/// que no completen un LED (en Python reshape(-1,3) fallaria; no ocurre en la practica).
pub fn rgb_to_grb(rgb: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(rgb.len() / 3 * 3);
    for c in rgb.as_chunks::<3>().0 {
        out.extend_from_slice(&[c[1], c[0], c[2]]);
    }
    out
}

pub fn hid_send_frame_packets(rgb: &[u8]) -> Vec<Vec<u8>> {
    let grb = rgb_to_grb(rgb);
    let led_count = grb.len() / 3;
    let mut packets = Vec::new();
    let mut idx = 0;
    while idx < led_count {
        let batch = HID_BATCH_LEDS.min(led_count - idx);
        packets.push(hid_build_rgb_packet(&grb[idx * 3..(idx + batch) * 3], idx));
        idx += HID_BATCH_LEDS;
    }
    packets.push(hid_build_end_packet(led_count));
    packets
}

pub fn hid_send_black_packets(led_count: usize) -> Vec<Vec<u8>> {
    hid_send_frame_packets(&vec![0u8; led_count * 3])
}

#[cfg(test)]
mod tests {
    //! Vectores generados con el `core/protocol.py` real (script fuera del proyecto).
    use super::*;

    fn hex(b: &[u8]) -> String {
        b.iter().map(|x| format!("{x:02x}")).collect()
    }

    #[test]
    fn serie_frames() {
        let rgb = [255, 0, 0, 0, 255, 0, 0, 0, 255];
        assert_eq!(hex(&serial_encode_frame(&rgb)), "416461000003ff000000ff000000ff");
        let big: Vec<u8> = (0..256 * 3).map(|i| (i % 251) as u8).collect();
        let f = serial_encode_frame(&big);
        assert_eq!(f.len(), 774);
        assert_eq!(hex(&f[..12]), "416461000100000102030405");
        assert_eq!(hex(&f[f.len() - 6..]), "090a0b0c0d0e");
        assert_eq!(hex(&serial_encode_black(2)), "416461000002000000000000");
        assert_eq!(hex(&serial_encode_frame(&[1, 2, 3, 4, 5])), "416461000001010203");
        assert_eq!(serial_query_info_cmd(), b"Moni-A");
    }

    #[test]
    fn serie_parse_info() {
        let p = |s: &str| serial_parse_info(s);
        let si = |m: &str, s: &str| Some(SerialInfo { model: m.into(), serial_id: s.into() });
        assert_eq!(p("SK0204,abc\r\n"), si("SK0204", "616263"));
        assert_eq!(p("SK0204\n"), si("SK0204", "000000"));
        assert_eq!(p("sk0402"), si("SK0402", "000000"));
        assert_eq!(p("SK02"), None);
        assert_eq!(p("XX0204,aa"), None);
        assert_eq!(p("SK02,ab"), None);
        assert_eq!(p("SK0204,\u{e9}z"), si("SK0204", "C3A97A"));
        assert_eq!(p("SK0L21,"), si("SK0L21", ""));
    }

    #[test]
    fn hid_paquetes() {
        assert_eq!(crc8(&[1, 2, 3]), 72);
        assert_eq!(crc8(b"123456789"), 244);
        let grb: Vec<u8> = (0..60).collect();
        assert_eq!(hex(&hid_build_rgb_packet(&grb, 0)), "010000000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f202122232425262728292a2b2c2d2e2f303132333435363738393a3b1c");
        assert_eq!(hex(&hid_build_rgb_packet(&[9, 8, 7], 300)), "012c010908070000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000004f");
        assert_eq!(hex(&hid_build_end_packet(66)), "01ffff42000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000052");
        assert_eq!(hex(&hid_build_end_packet(300)), "01ffff2c01000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000006e");
        assert_eq!(hex(&hid_build_offline_cfg(0, 0, true)), "011600000100000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000af");
        assert_eq!(hex(&hid_build_offline_cfg(5, 200, false)), "011605c8000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000041");
        let long: Vec<u8> = (0..80).collect();
        assert_eq!(hex(&hid_build_command_packet(0x22, &long)), "0122000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f202122232425262728292a2b2c2d2e2f303132333435363738393a3b3c3f");
    }

    #[test]
    fn hid_frame_completo() {
        assert_eq!(hex(&rgb_to_grb(&[1, 2, 3, 4, 5, 6, 7, 8, 9])), "020103050406080709");
        let fr: Vec<u8> = (0..25 * 3).map(|i| ((i * 7) % 256) as u8).collect();
        let pk = hid_send_frame_packets(&fr);
        let exp = [
            "01000007000e1c1523312a38463f4d5b5462706977857e8c9a93a1afa8b6c4bdcbd9d2e0eee7f503fc0a18111f2d2634423b4957505e6c6573817a88968f9da3",
            "011400aba4b2c0b9c7d5cedceae3f1fff80600000000000000000000000000000000000000000000000000000000000000000000000000000000000000000088",
            "01ffff1900000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000003f",
        ];
        assert_eq!(pk.len(), exp.len());
        for (p, e) in pk.iter().zip(exp) {
            assert_eq!(hex(p), e);
            assert_eq!(p.len(), 64);
        }
        assert_eq!(hid_send_black_packets(66).len(), 5); // 4 batches + fin
    }
}
