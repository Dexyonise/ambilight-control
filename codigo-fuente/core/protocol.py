"""
core/protocol.py
Implementación del protocolo Skydimo para comunicación Serial y HID.
Basado en los plugins oficiales (controller.skydimo_serial / controller.skydimo_hid).
"""

from typing import Optional


# ─── Serial Protocol ──────────────────────────────────────────────────────────

# Formato que usa el firmware Skydimo en la práctica (probado en hardware):
#   "Ada\x00" + hi + lo + RGB...
# hi/lo = número de LEDs (NO count-1, NO checksum Adalight clásico).
SERIAL_FRAME_HEADER = bytes([0x41, 0x64, 0x61, 0x00])  # "Ada\x00"


def serial_encode_frame(rgb_bytes: bytes) -> bytes:
    """
    Codifica un frame RGB para el protocolo serial Skydimo.
    Formato: Ada\\x00 <hi> <lo> <RGB bytes>
    """
    count = len(rgb_bytes) // 3
    hi = (count >> 8) & 0xFF
    lo = count & 0xFF
    return SERIAL_FRAME_HEADER + bytes([hi, lo]) + rgb_bytes[: count * 3]


def serial_encode_black(count: int) -> bytes:
    """Codifica un frame negro (todos los LEDs apagados)."""
    count = max(0, int(count))
    return serial_encode_frame(bytes(count * 3))


def serial_query_info_cmd() -> bytes:
    """Comando para consultar información del dispositivo serial."""
    return b"Moni-A"


def serial_parse_info(response: str) -> Optional[dict]:
    """
    Parsea la respuesta del dispositivo al comando Moni-A.
    Respuesta esperada: 'SK0204,<serial_bytes>' o similar.
    Retorna dict {model, serial_id} o None si inválido.
    """
    response = response.strip("\r\n")
    if len(response) < 6:
        return None
    if response[:2].upper() != "SK":
        return None

    model = response[:6].upper()
    serial_id = "000000"

    comma = response.find(",")
    if comma != -1:
        if comma < 6:
            return None
        serial_bytes = response[comma + 1:]
        serial_id = serial_bytes.encode().hex().upper()

    return {"model": model, "serial_id": serial_id}


# ─── HID Protocol ─────────────────────────────────────────────────────────────

HID_VID = 0x1A86
HID_PID = 0xE316
HID_CMD_BYTE = 0x01
HID_MAX_RGB_BYTES = 60   # 20 LEDs × 3 bytes
HID_BATCH_LEDS = 20
HID_CRC8_POLY = 0x07
HID_CMD_OFFLINE_CFG = 0x16


def _crc8(data: bytes) -> int:
    """CRC8-MAXIM (polinomio 0x07)."""
    crc = 0x00
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 0x80:
                crc = ((crc << 1) & 0xFF) ^ HID_CRC8_POLY
            else:
                crc = (crc << 1) & 0xFF
    return crc & 0xFF


def hid_build_rgb_packet(grb_data: bytes, offset: int) -> bytes:
    """
    Construye un paquete HID con datos GRB para un batch de hasta 20 LEDs.
    Formato: [CMD=0x01][OFFSET_LO][OFFSET_HI][GRB_DATA (60 bytes)][CRC8]
    """
    header = bytes([HID_CMD_BYTE, offset & 0xFF, (offset >> 8) & 0xFF])

    # Pad/truncar a exactamente 60 bytes
    padded = grb_data[:HID_MAX_RGB_BYTES]
    if len(padded) < HID_MAX_RGB_BYTES:
        padded = padded + bytes(HID_MAX_RGB_BYTES - len(padded))

    payload = header + padded
    crc = _crc8(payload)
    return payload + bytes([crc])


def hid_build_end_packet(total_leds: int) -> bytes:
    """Construye el paquete de fin de frame HID (64 bytes totales)."""
    header = bytes([
        HID_CMD_BYTE, 0xFF, 0xFF,
        total_leds & 0xFF, (total_leds >> 8) & 0xFF
    ])
    # Pad hasta 63 bytes (CMD=1 + datos=62) antes del CRC para que total = 64
    PACKET_SIZE = 64
    payload = header + bytes(PACKET_SIZE - 1 - len(header))  # -1 por el CRC
    crc = _crc8(payload)
    return payload + bytes([crc])


def hid_build_command_packet(cmd: int, payload: bytes = b"") -> bytes:
    """Construye un paquete de comando HID."""
    body = bytes([cmd]) + payload
    if len(body) < 62:
        body = body + bytes(62 - len(body))
    elif len(body) > 62:
        body = body[:62]
    crc = _crc8(body)
    return bytes([HID_CMD_BYTE]) + body + bytes([crc])


def hid_build_offline_cfg(effect_id: int, brightness: int, enable: bool) -> bytes:
    """Configura el comportamiento offline del dispositivo HID."""
    return hid_build_command_packet(
        HID_CMD_OFFLINE_CFG,
        bytes([effect_id & 0xFF, brightness & 0xFF, 1 if enable else 0])
    )


def rgb_to_grb(rgb_bytes: bytes) -> bytes:
    """Convierte bytes RGB a orden GRB para el protocolo HID (sin numpy)."""
    n = len(rgb_bytes) // 3 * 3
    src = memoryview(rgb_bytes)[:n]
    out = bytearray(n)
    out[0::3] = src[1::3]
    out[1::3] = src[0::3]
    out[2::3] = src[2::3]
    return bytes(out)


def hid_send_frame_packets(rgb_bytes: bytes) -> list[bytes]:
    """
    Genera la lista de paquetes HID para un frame completo.
    Retorna lista de bytes (cada elemento = un write HID).
    """
    grb = rgb_to_grb(rgb_bytes)
    led_count = len(grb) // 3
    packets = []

    for idx in range(0, led_count, HID_BATCH_LEDS):
        batch_leds = min(HID_BATCH_LEDS, led_count - idx)
        batch_data = grb[idx * 3: (idx + batch_leds) * 3]
        packets.append(hid_build_rgb_packet(batch_data, idx))

    packets.append(hid_build_end_packet(led_count))
    return packets


def hid_send_black_packets(led_count: int) -> list[bytes]:
    """Genera paquetes para apagar todos los LEDs (HID)."""
    return hid_send_frame_packets(bytes(led_count * 3))
