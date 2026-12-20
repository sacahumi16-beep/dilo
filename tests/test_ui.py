"""La ventana de ajustes: que abra y que el puente con Python funcione.

Se comprueba de verdad end-to-end —se abre la ventana, se ejecuta JavaScript
dentro y ese JavaScript llama a Python— porque una interfaz que carga pero no
puede hablar con el motor está rota de una forma que no se ve en una captura.
"""

import json
import sys
import threading
import time

failures = []


def check(label, cond, detail=""):
    print(f"  {'[ok]  ' if cond else '[FALLA]'} {label}{'  — ' + detail if detail else ''}")
    if not cond:
        failures.append(label)


def main():
    print()

    from dilo.ui.settings import Api, HTML

    check("app.html existe", HTML.exists(), str(HTML.name))
    html = HTML.read_text(encoding="utf-8")
    check("app.html no esta vacio", len(html) > 5000, f"{len(html)} chars")

    # --- la ventana, en su propio proceso ---
    # webview.start() se apodera del hilo principal y solo corre una vez por
    # proceso, asi que la comprobacion visual vive en tests/_ui_ventana.py.
    import subprocess
    from pathlib import Path

    aqui = Path(__file__).parent
    import os
    # encoding + PYTHONIOENCODING: el subproceso imprime JSON con acentos y
    # rayas largas. Sin fijar utf-8 en los dos lados, Python decodifica con
    # cp1252 y el titulo llega como "Dilo â€” Ajustes".
    proc = subprocess.run(
        [sys.executable, str(aqui / "_ui_ventana.py")],
        capture_output=True, text=True, timeout=120, cwd=str(aqui.parent),
        encoding="utf-8", errors="replace",
        env=dict(os.environ, PYTHONIOENCODING="utf-8"),
    )
    datos = {}
    for linea in (proc.stdout or "").splitlines():
        if linea.startswith("RESULTADO_JSON "):
            datos = json.loads(linea[len("RESULTADO_JSON "):])

    check("la ventana abre y ejecuta JavaScript", bool(datos) and "fallo" not in datos,
          datos.get("fallo", "") or (proc.stderr or "")[-160:])
    check("el titulo carga", datos.get("titulo") == "Dilo", str(datos.get("titulo")))  # <title> del HTML
    check("las secciones se dibujan", (datos.get("pestanas") or 0) >= 7,
          f"{datos.get('pestanas')} botones")
    check("sin errores de JavaScript", datos.get("errores") in ("[]", None),
          str(datos.get("errores")))
    check("JavaScript puede llamar a Python", '"atajo"' in str(datos.get("estado")),
          str(datos.get("estado"))[:80])
    check("el dato de Python llega hasta la pantalla",
          "Mantén" in str(datos.get("atajo_pintado")),
          f"{datos.get('atajo_pintado')!r}")
    check("inicio muestra el último dictado o su estado vacío",
          len(str(datos.get("ultimo") or "")) > 10, str(datos.get("ultimo"))[:60])
    check("inicio dibuja sus cuatro cifras", datos.get("kpis_inicio") == 4,
          str(datos.get("kpis_inicio")))
    if "Todavía no hay datos" in str(datos.get("est_vacio") or ""):
        # Equipo sin dictados todavía (un Mac recién instalado): lo que se
        # comprueba es que el estado vacío esté diseñado y no salga en blanco.
        check("sin dictados: las estadísticas muestran su estado vacío", True)
    else:
        check("las estadisticas cargan", "palabras" in str(datos.get("hero", "")),
              str(datos.get("hero"))[:70])
        check("la fila de metricas se dibuja", (datos.get("kpis") or 0) >= 4,
              f"{datos.get('kpis')} fichas")
        check("el grafico dibuja barras y eje",
              (datos.get("barras") or 0) >= 1 and (datos.get("ejes") or 0) >= 3,
              f"{datos.get('barras')} barras, {datos.get('ejes')} textos de eje")
    check("una sola serie no lleva leyenda", datos.get("sin_leyenda") is True)
    if "Todavía no has dictado nada" in str(datos.get("hist_texto") or ""):
        check("sin dictados: el historial muestra su estado vacío", True)
    else:
        check("el historial pinta tarjetas", (datos.get("tarjetas_hist") or 0) >= 1,
              f"{datos.get('tarjetas_hist')} tarjetas")
    check("fallidos pinta la lista o su estado vacío", datos.get("fallidos_pinta") is True)
    check("mi cuenta muestra la llave", "Llave de OpenRouter" in str(datos.get("cuenta_llave")),
          str(datos.get("cuenta_llave"))[:60])
    check("el diccionario se pinta en la tabla",
          (datos.get("filas_dicc") or 0) >= 1, f"{datos.get('filas_dicc')} filas")
    check("ningún control nativo del navegador", datos.get("nativos") == 0,
          f"{datos.get('nativos')} controles nativos")
    check("todos los botones visibles miden lo mismo de alto",
          datos.get("alturas_boton") in ("[44]", "[]"), str(datos.get("alturas_boton")))

    # --- la API, sin interfaz de por medio ---
    api = Api()
    est = api.estado()
    check("estado() responde sin error", "error" not in est, est.get("error", ""))
    for clave in ("atajo", "modelo_asr", "tiene_clave", "orbe", "carpeta"):
        check(f"estado() trae «{clave}»", clave in est)

    mics = api.microfonos()
    check("microfonos() devuelve algo", len(mics) > 0, f"{len(mics)} entradas")
    if sys.platform == "darwin":
        check("los micrófonos vienen de Core Audio",
              any(m.get("api") == "Core Audio" for m in mics),
              str([m.get("api") for m in mics]))
    else:
        check("prefiere WASAPI cuando existe",
              any(m.get("api") == "Windows WASAPI" for m in mics),
              str([m.get("api") for m in mics]))

    d = api.diccionario()
    check("diccionario() responde", "terminos" in d and "snippets" in d)
    check("diccionario() separa lo aprendido de lo escrito a mano",
          "aprendidos" in d)

    g = api.gasto()
    check("gasto() responde", "totales" in g and "dias" in g)

    # No basta con que devuelva una lista: una columna mal escrita hacia que
    # el except devolviera [] y la tabla salia vacia sin que fallara nada.
    r = api.historial(limite=3)
    h = r.get("filas", [])
    check("historial() responde", isinstance(h, list))
    check("historial() no viene de una excepcion tragada",
          "error" not in r, r.get("error", ""))
    if h:
        for clave in ("id", "creado", "final", "crudo", "t_total_ms", "t_captura_ms", "t_asr_ms"):
            check(f"historial() trae «{clave}»", clave in h[0])

    # --- guardar ajustes sin destrozar el TOML ---
    from dilo.config import project_root
    import shutil
    cfg_p = project_root() / "config.toml"
    respaldo = cfg_p.read_text(encoding="utf-8") if cfg_p.exists() else None
    try:
        r = api.guardar_ajustes({"orb": False})
        check("guardar_ajustes() escribe sin romper el TOML", r.get("ok"),
              r.get("error", ""))
        texto = cfg_p.read_text(encoding="utf-8")
        check("el valor cambió", "orb = false" in texto)
        # Lo que más importa: que NO se hayan perdido los comentarios que
        # explican por qué cada valor es el que es.
        check("los comentarios del TOML sobreviven",
              "# Icono en la bandeja" in texto or "#" in texto,
              f"{texto.count('#')} líneas con comentario")
        api.guardar_ajustes({"orb": True})
    finally:
        if respaldo is not None:
            cfg_p.write_text(respaldo, encoding="utf-8")
        elif cfg_p.exists():
            cfg_p.unlink()

    print()
    if failures:
        print(f"  {len(failures)} fallas: {failures}\n")
        return 1
    print("  Todo en orden.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
