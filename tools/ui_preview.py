"""Vista previa de la ventana de ajustes en un navegador, con los datos reales.

Sirve `src/dilo/ui/app.html` en http://127.0.0.1:8765 y reemplaza el puente de
pywebview por llamadas HTTP a la misma clase `Api` de settings.py. Sirve para
revisar la interfaz con herramientas de navegador (anchos, foco, desbordes) sin
abrir la ventana real.

Solo para desarrollo. La app NUNCA abre un puerto (ver settings.py): esto es
una herramienta aparte, escucha solo en 127.0.0.1 y usa el puerto reservado de
Dilo en la bóveda (8765), el mismo de tools/webtest.py.

Cuidado: las acciones son reales. «Copiar» usa tu portapapeles, «Guardar»
escribe en diccionario.toml y «Reintentar» gasta saldo de OpenRouter.

Uso:
    .venv\\Scripts\\python.exe tools\\ui_preview.py [--port 8765]
"""

from __future__ import annotations

import argparse
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from dilo.ui.settings import HTML, Api  # noqa: E402

PUENTE = """<script>
// Puente falso: lo que en la ventana real hace pywebview, aquí va por HTTP.
window.pywebview = { api: new Proxy({}, { get: (_o, nombre) =>
  async (...args) => {
    const r = await fetch("/api/" + nombre, {method: "POST", body: JSON.stringify(args)});
    return r.json();
  } }) };
window.pywebview.api.estado = window.pywebview.api.estado;  // que exista ya
</script>"""

api = Api()


class Manejador(BaseHTTPRequestHandler):
    def log_message(self, *a):  # silencio
        pass

    def _enviar(self, codigo: int, cuerpo: bytes, tipo: str) -> None:
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(cuerpo)

    def do_GET(self):
        if self.path not in ("/", "/index.html"):
            return self._enviar(404, b"", "text/plain")
        html = HTML.read_text(encoding="utf-8").replace("<head>", "<head>" + PUENTE, 1)
        self._enviar(200, html.encode("utf-8"), "text/html; charset=utf-8")

    def do_POST(self):
        nombre = self.path.removeprefix("/api/")
        metodo = getattr(api, nombre, None)
        if nombre.startswith("_") or not callable(metodo):
            return self._enviar(404, b'{"error":"no existe"}', "application/json")
        largo = int(self.headers.get("Content-Length") or 0)
        args = json.loads(self.rfile.read(largo) or b"[]")
        try:
            r = metodo(*args)
        except Exception as exc:
            r = {"error": f"{type(exc).__name__}: {exc}"}
        self._enviar(200, json.dumps(r, ensure_ascii=False, default=str).encode("utf-8"),
                     "application/json; charset=utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args()
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Manejador)
    print(f"Vista previa en http://127.0.0.1:{a.port}")
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
