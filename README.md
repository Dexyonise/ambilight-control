# Ambilight Control

Hace que la tira LED de detrás de tu monitor tome los colores de lo que estás viendo. Es para tiras Skydimo en Windows y reemplaza al programa del fabricante.

![La ventana de Ambilight Control](docs/captura.png)

## Qué puedes hacer

- Seguir los colores de la pantalla, o dejar un color fijo en cada lado.
- Capturar todo el monitor o solo una zona, e ignorar las barras negras de las películas.
- Ajustar brillo, color y suavidad, y guardar tus ajustes en perfiles.
- Dejarlo en la bandeja y que arranque con Windows.

## Por dentro

La ventana está hecha en Python con PyQt6. El trabajo pesado lo hace un motor en Rust que se ejecuta aparte: captura la pantalla, calcula los colores y los manda a la tira. Cuando detecta un juego, cambia de método de captura.

El motor empezó en Python. Al reescribirlo en Rust pasó de usar un 7,9 % de un núcleo a un 2,1 %, con la misma tira y el mismo resultado.

En la practica el consumo es de 0,1% - 0,5% de CPU y 0,7% de GPU, (Intel Core I5-13600KF - RTX 3060 12gb)

## Probarlo

Necesitas Python 3.10 o posterior y Rust (con las herramientas de compilación de Microsoft).

```bat
pip install -r codigo-fuente/requirements.txt
cd core-rs
cargo build --release
cd ../codigo-fuente
python main.py
```

Las pruebas no necesitan la tira: `cargo test` en `core-rs` y `python -m unittest discover -s tests -t .` en `codigo-fuente`.

Para generar la versión portable, instala `pyinstaller` y ejecuta `build.bat` dentro de `codigo-fuente`.

## Compatibilidad

La he usado con una Skydimo SK0127 por USB (puerto serie). El modo HID está programado, pero no lo he podido probar.

Es un proyecto personal, sin relación con Skydimo. La letra de la interfaz es [Noto Sans](codigo-fuente/assets/fonts/OFL.txt).

## Licencia

© 2026 Dexyonise. Puedes usar y modificar el código bajo la [GPL-3.0](LICENSE): si lo compartes, hazlo con la misma licencia.
