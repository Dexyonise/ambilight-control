> Histórico: describe el motor Python v4, ya retirado. Ver `../PROJECT_CONTEXT.md`.

# Optimizaciones del motor Python v4

1. Separar el motor en hilos independientes: captura, envío serie y monitor de CPU.
2. Cambiar los FPS en caliente, sin reiniciar hilos.
3. Serie no bloqueante: `write_timeout=0`; ante `SerialTimeoutException`, `reset_output_buffer()` y seguir.
4. Escaneo de dispositivos con timeout de 0,5 s; sin lock en el envío (un solo escritor).
5. Reducir FPS si la CPU supera el 75 % (mínimo 15) y restaurar por debajo del 60 %, con histéresis de 4 s.

Resultado: latencia máxima por frame de ~1012 ms a ~7–8 ms.
