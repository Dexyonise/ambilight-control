"""Núcleo falso para probar el envoltorio de core/rust_core.py (JSON Lines por stdin/stdout)."""
import json
import sys


def emit(msg, payload):
    sys.stdout.write(json.dumps({"msg": msg, "payload": payload}) + "\n")
    sys.stdout.flush()


emit("log", ["fake listo", "INFO"])
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        c = json.loads(line)
    except ValueError:
        continue
    cmd, payload = c["cmd"], c.get("payload")
    if cmd == "start":
        emit("status", True)
        emit("log", [f"start modo={payload.get('mode')}", "INFO"])
        emit("device", [True, "SK0204", "COM9"])
        emit("preview", {"top": [[1, 2, 3]], "right": [], "bottom": [], "left": []})
        emit("fps", 20.0)
    elif cmd == "stop":
        emit("status", False)
    elif cmd == "quit":
        emit("log", ["adios", "INFO"])
        sys.exit(0)
# EOF en stdin: salir (como el núcleo real, tras apagar la tira)
emit("log", ["eof", "INFO"])
