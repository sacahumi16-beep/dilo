"""Comprobación de la ventana de ajustes, en su propio proceso.

Va aparte porque webview.start() se apodera del hilo principal y solo puede
correr una vez por proceso. Además, tocar la API de audio antes de arrancar
WinForms deja el puente con JavaScript sin responder. Aislarlo elimina las dos
interferencias de golpe.

Imprime una línea JSON con lo observado. Lo consume tests/test_ui.py.
"""

import json
import sys
import threading
import time

import webview

from dilo.ui.settings import HTML, Api

RESULTADO = {}


def inspeccionar(ventana):
    try:
        time.sleep(6.0)   # la página consulta a Python al cargar; hay que dejarla
        RESULTADO["titulo"] = ventana.evaluate_js("document.title")
        RESULTADO["pestanas"] = ventana.evaluate_js(
            "document.querySelectorAll('nav button').length")
        RESULTADO["estado"] = ventana.evaluate_js(
            "JSON.stringify(typeof estadoActual!=='undefined'"
            " ? estadoActual : 'NO DEFINIDO')")
        # Lo pintado en pantalla es la prueba definitiva: el dato salió de
        # Python, cruzó a JavaScript y llegó al DOM.
        RESULTADO["atajo_pintado"] = ventana.evaluate_js(
            "(document.getElementById('vAtajo')||{}).textContent||''")
        RESULTADO["filas_dicc"] = ventana.evaluate_js(
            "document.querySelectorAll('#tbTerm tr').length")
        # La pestana de estadisticas dibuja un SVG a mano: hay que comprobar
        # que las barras y el eje existan de verdad, no solo que no reviente.
        ventana.evaluate_js(
            "document.querySelector('nav button[data-t=estadisticas]').click()")
        time.sleep(3.5)
        RESULTADO["hero"] = ventana.evaluate_js(
            "(document.getElementById('heroPal')||{}).textContent||''")
        RESULTADO["kpis"] = ventana.evaluate_js(
            "document.querySelectorAll('#estKpi .metrica').length")
        RESULTADO["barras"] = ventana.evaluate_js(
            "document.querySelectorAll('#svgDias path.barra').length")
        RESULTADO["ejes"] = ventana.evaluate_js(
            "document.querySelectorAll('#svgDias text').length")
        # Una sola serie NO lleva leyenda: el titulo ya dice que se grafica.
        RESULTADO["sin_leyenda"] = ventana.evaluate_js(
            "document.querySelectorAll('#estadisticas .leyenda').length === 0")

        RESULTADO["cols_hist"] = ventana.evaluate_js(
            "document.querySelectorAll('#historial thead th').length")

        RESULTADO["errores"] = ventana.evaluate_js(
            "JSON.stringify(window.__errs||[])")
    except Exception as exc:
        RESULTADO["fallo"] = f"{type(exc).__name__}: {exc}"
    finally:
        ventana.destroy()


def main() -> int:
    html = HTML.read_text(encoding="utf-8").replace(
        "</head>",
        "<script>window.__errs=[];"
        "window.onerror=(m,s,l)=>{window.__errs.push(m+' @'+l)};"
        "window.addEventListener('unhandledrejection',"
        "e=>{window.__errs.push('promesa: '+e.reason)});</script></head>",
    )
    ventana = webview.create_window(
        "Dilo — Ajustes", html=html, js_api=Api(), width=1040, height=720,
    )
    threading.Thread(target=inspeccionar, args=(ventana,), daemon=True).start()
    webview.start(gui="edgechromium")
    print("RESULTADO_JSON " + json.dumps(RESULTADO, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
