# Build

## Requisitos
- Windows 10/11 64-bit.
- Python 3.10+ con `pip install -r requirements.txt "pyinstaller>=6.0"`.
- Rust con toolchain MSVC.

## Pasos
1. Ejecutar `build.bat` en `codigo-fuente`.
2. Resultado en `dist\ambilight-control\`:
   ```
   ambilight-control.exe       UI
   motor\ambilight-control.exe motor Rust
   Setup Application.bat
   _setup_helpers.ps1
   README.txt
   _internal\
   ```

## Distribuir
1. Copiar la carpeta completa.
2. Ejecutar `Setup Application.bat` una vez.
3. Abrir con el acceso directo.

## Desarrollo
1. `pip install -r requirements.txt`
2. `cargo build --release --manifest-path ..\core-rs\Cargo.toml`
3. `python main.py`

La UI busca el motor en `..\core-rs\target\release\core-ambilight.exe` o en `AMBILIGHT_CORE_EXE`.
