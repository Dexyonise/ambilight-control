# Protocolo UI ↔ motor (JSON Lines)

Una línea JSON UTF-8 terminada en `\n` por mensaje. El motor vacía stdout tras cada línea. stderr no se usa; el exe no abre consola.

## stdin (UI → motor): `{"cmd": str, "payload": valor}`

| cmd | payload |
|---|---|
| `start` | config; arranca según `mode` (`ambilight` / `colorfull`) |
| `stop` | `null`; para y manda negro |
| `config` | config; cambio en caliente |
| `colorfull` | config; fuerza Color Full |
| `quit` | `null`; manda negro y sale |

- Línea inválida: se ignora y se emite un `log` WARNING. Comando desconocido: se ignora.
- EOF en stdin: manda negro y sale con código 0.

## stdout (motor → UI): `{"msg": str, "payload": valor}`

| msg | payload |
|---|---|
| `log` | `["texto", "NIVEL"]`; WARNING/ERROR repetidos en 1 s se agrupan como `texto (×N)` |
| `status` | `true` / `false` |
| `fps` | FPS reales, 1 decimal |
| `preview` | `{"top","right","bottom","left"}`, cada uno `[[r,g,b],…]` |
| `device` | `[conectada, "modelo", "puerto"]` |

## Captura
- `capture_mode`: `gdi`, `dxgi` o `auto`.
- `auto`: juego → GDI (libera DXGI); escritorio → DXGI. Entrar 2 s, salir 5 s, permanencia mínima 8 s; la decisión inicial es inmediata; consulta cada 1 s.
- La sonda de barras negras usa siempre GDI, cada 15 frames.
- Reglas: `profiles\game_rules.json` (plantilla si falta; se relee al cambiar; JSON inválido avisa una vez por versión).
- Carpeta de perfiles: `AMBILIGHT_PROFILES_DIR`, `<exe>\profiles` o `codigo-fuente\profiles`.

## Diagnóstico (no tocan serie/HID ni IPC)
- `--no-device`: motor normal sin dispositivos.
- `--dump-bands <salida.bin> [--mode gdi|dxgi] [--monitor N] [--region l,t,w,h] [--sides trbl] [--frames N]`
- `--extract-bands <bandas.bin> <perfil.json> <salida.bin>`
- `--compare-gdi-dxgi [--monitor N] [--region l,t,w,h] [--pairs N]`
- `--bench <gdi|dxgi> <fps> <segundos> <perfil.json>`
- `--replay-detector <entrada.json>`: fixtures `tests/fixtures/detector_replay_*.json`, generador `tools/gen_detector_fixtures.py` (con `--check`).
- Fixtures de equivalencia: `tools/gen_fixtures.py`.
