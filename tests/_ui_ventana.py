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
            "document.querySelectorAll('nav .nl').length")
        RESULTADO["estado"] = ventana.evaluate_js(
            "JSON.stringify(typeof estadoActual!=='undefined'"
            " ? estadoActual : 'NO DEFINIDO')")
        # Lo pintado en pantalla es la prueba definitiva: el dato salió de
        # Python, cruzó a JavaScript y llegó al DOM.
        RESULTADO["atajo_pintado"] = ventana.evaluate_js(
            "(document.getElementById('inicioSub')||{}).textContent||''")
        RESULTADO["ultimo"] = ventana.evaluate_js(
            "(document.getElementById('ultimoCard')||{}).textContent||''")
        RESULTADO["kpis_inicio"] = ventana.evaluate_js(
            "document.querySelectorAll('#inicioKpi .card').length")

        ventana.evaluate_js("ir('diccionario')")
        time.sleep(2.0)
        RESULTADO["filas_dicc"] = ventana.evaluate_js(
            "document.querySelectorAll('#tbTerm tr').length")

        # La pestaña de estadísticas dibuja un SVG a mano: hay que comprobar
        # que las barras y el eje existan de verdad, no solo que no reviente.
        ventana.evaluate_js("ir('estadisticas')")
        time.sleep(3.5)
        RESULTADO["hero"] = ventana.evaluate_js(
            "(document.getElementById('heroSub')||{}).textContent||''")
        RESULTADO["kpis"] = ventana.evaluate_js(
            "document.querySelectorAll('#estKpi .card').length")
        RESULTADO["barras"] = ventana.evaluate_js(
            "document.querySelectorAll('#svgDias path.barra').length")
        RESULTADO["ejes"] = ventana.evaluate_js(
            "document.querySelectorAll('#svgDias text').length")
        RESULTADO["sin_leyenda"] = ventana.evaluate_js(
            "document.querySelectorAll('#estadisticas .leyenda').length === 0")
        # Un equipo sin dictados (recién instalado) muestra el estado vacío.
        RESULTADO["est_vacio"] = ventana.evaluate_js(
            "(e => e && !e.hidden ? e.textContent : '')(document.getElementById('estVacio'))")

        ventana.evaluate_js("ir('historial')")
        time.sleep(2.5)
        RESULTADO["tarjetas_hist"] = ventana.evaluate_js(
            "document.querySelectorAll('#hLista .card[data-id]').length")
        RESULTADO["hist_texto"] = ventana.evaluate_js(
            "(document.getElementById('hLista')||{}).textContent||''")

        ventana.evaluate_js("ir('fallidos')")
        time.sleep(1.5)
        RESULTADO["fallidos_pinta"] = ventana.evaluate_js(
            "document.getElementById('fLista').children.length > 0")

        ventana.evaluate_js("ir('cuenta')")
        time.sleep(4.0)
        RESULTADO["cuenta_llave"] = ventana.evaluate_js(
            "(document.getElementById('cLlave')||{}).textContent||''")

        # Reglas de diseño: nada nativo y una sola altura de botón.
        RESULTADO["nativos"] = ventana.evaluate_js(
            "document.querySelectorAll('select, input[type=checkbox], input[type=radio]').length")
        RESULTADO["alturas_boton"] = ventana.evaluate_js(
            "JSON.stringify([...new Set([...document.querySelectorAll('.btn')]"
            ".filter(b=>b.offsetParent).map(b=>b.offsetHeight))])")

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
        "Dilo", html=html, js_api=Api(), width=1120, height=760,
    )
    threading.Thread(target=inspeccionar, args=(ventana,), daemon=True).start()
    # En Mac pywebview usa WebKit; en Windows se fuerza WebView2.
    webview.start(**({} if sys.platform == "darwin" else {"gui": "edgechromium"}))
    print("RESULTADO_JSON " + json.dumps(RESULTADO, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
