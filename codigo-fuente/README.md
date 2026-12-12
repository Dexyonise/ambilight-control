# Ambilight Control

Control de tiras LED Skydimo por serie o HID, sin software de terceros.

## Instalar
1. Compilar: ver `BUILD.md`.
2. Ejecutar `Setup Application.bat` una vez.

## Desarrollo
1. `pip install -r requirements.txt`
2. `cargo build --release --manifest-path ..\core-rs\Cargo.toml`
3. `python main.py`

## Dependencias
- PyQt6: interfaz.
- mss: monitores.
- pyserial, hidapi: búsqueda de la tira desde la UI.
- Motor (`../core-rs`): captura, colores, detector de juegos y envío.

## Estructura
- `main.py`: entrada.
- `core/`: `engine.py` (controla el motor), `rust_core.py` (tuberías), `device.py`, `protocol.py`, `monitors.py`, `profiles.py`.
- `ui/`: ventana, pestañas, vista previa, estilos.
- `assets/`: iconos.

## Protocolos de la tira
- Serie: 115200 baud; trama `Ada\x00 <hi> <lo> <RGB…>`; consulta `Moni-A`.
- HID: VID `0x1A86`, PID `0xE316`; lotes de 20 LEDs en GRB; CRC8 (0x07); fin de frame con offset `0xFF 0xFF`.

## Modos
- Ambilight: captura los bordes; ajusta monitor, región, FPS, brillo, saturación y suavizado.
- Color Full: un color fijo por lado.

## Datos
- Ajustes: `%APPDATA%\AmbilightControl\settings.json`; perfiles en `profiles.json` o `profiles\`.
- Bandeja: `X` minimiza; doble clic abre; clic derecho → Salir cierra.

## Problemas
- Tira no detectada: revisar cable, driver CH340 y puerto COM en el Administrador de dispositivos.
- Vista previa negra: comprobar `mss`.
- Sin hidapi: la serie sigue funcionando.
- No arranca con Windows: ejecutar `Setup Application.bat` de nuevo.
