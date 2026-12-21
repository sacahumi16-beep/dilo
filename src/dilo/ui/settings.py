"""Ventana de ajustes de Dilo.

**Corre en su propio proceso, no dentro de Dilo.** Dos razones:

  * El bucle de la webview tiene que vivir en el hilo principal, y ese sitio
    ya lo ocupa el dictado (en Windows su bucle de eventos; en macOS, AppKit
    con la barra de menú y el orbe).
  * Si la interfaz revienta, el dictado sigue funcionando. Al revés también:
    puedes cerrar la ventana sin tocar Dilo.

La comunicación con el Dilo que está corriendo es por ARCHIVOS, no por sockets:
abrir un puerto —aunque sea en 127.0.0.1— dispara el aviso del cortafuegos de
Windows en el primer arranque, y eso en un producto es una primera impresión
horrible. Dilo vigila la fecha de modificación de config.toml y
diccionario.toml cada dos segundos: el diccionario lo recarga entero, y de
config.toml aplica sin reiniciarse los ajustes de esta ventana (tecla,
micrófono, pausa, orbe, música y modo comando). El resto de config.toml, y la
llave en .env, se aplican al reiniciar Dilo.

Python y JavaScript hablan por el puente `js_api` de pywebview: llamadas
directas, sin HTTP de por medio.
"""

from __future__ import annotations

import json
import sqlite3
import sys
import time
import tomllib
from datetime import date, datetime, timedelta
from pathlib import Path

from .. import cuenta, plataforma
from ..config import (PTT_POR_DEFECTO, carpeta_programa, empaquetado,
                      load_config, project_root)
from ..learn import dictionary
from ..store import fallidos as fallidos_mod
from ..store.db import ruta_db

# Empaquetado, app.html viaja dentro del .exe y se descomprime en la carpeta
# temporal de PyInstaller; en desarrollo esta al lado de este archivo.
if empaquetado():
    HTML = carpeta_programa() / "dilo" / "ui" / "app.html"
else:
    HTML = Path(__file__).parent / "app.html"


def _leer_toml_crudo() -> str:
    p = project_root() / "config.toml"
    if not p.exists():
        p = project_root() / "config.example.toml"
    return p.read_text(encoding="utf-8") if p.exists() else ""


class Api:
    """Todo lo que la interfaz puede pedirle a Python.

    Cada método devuelve algo serializable a JSON. Los errores se devuelven
    como {"error": "..."} en vez de lanzarse: una excepción cruzando el puente
    deja la interfaz colgada sin decir nada.
    """

    def __init__(self) -> None:
        self._ventana = None

    # --- estado -------------------------------------------------------------

    def estado(self) -> dict:
        try:
            cfg = load_config()
            corriendo, pid = self._dilo_corriendo()
            return {
                "corriendo": corriendo,
                "pid": pid,
                "atajo": cfg.hotkeys.ptt,
                "manos_libres": cfg.hotkeys.handsfree_key,
                "modelo_asr": cfg.openrouter.stt_model,
                "modelo_pulido": cfg.format.model if cfg.format.enabled else "",
                "tiene_clave": bool(cfg.openrouter.api_key),
                # Nunca la llave entera: principio y final (reglas de diseño §8).
                "clave_pista": cuenta.pista(cfg.openrouter.api_key),
                "repegar": cfg.hotkeys.repegar,
                "silencio_ms": cfg.vad.silence_ms,
                "microfono": cfg.audio.device or (
                    "(el del sistema)" if plataforma.ES_MAC else "(el de Windows)"),
                "orbe": cfg.ui.orb,
                "bandeja": cfg.ui.tray,
                "pausar_musica": cfg.media.pause_playback,
                "command_mode": cfg.format.command_mode,
                "aprender_correcciones": cfg.store.aprender_correcciones,
                "carpeta": str(project_root()),
                # La interfaz cambia algunos textos según el sistema: nombres
                # de teclas, «bandeja» o «barra de menú».
                "plataforma": plataforma.nombre(),
            }
        except Exception as exc:
            return {"error": f"{type(exc).__name__}: {exc}"}

    @staticmethod
    def _dilo_corriendo() -> tuple[bool, int]:
        """¿Hay un Dilo vivo? Se pregunta por el mutex, no por la lista de
        procesos: es la misma señal que usa el propio programa."""
        if plataforma.ES_MAC:
            from ..mac.sistema import instancia_viva
            pid = instancia_viva("dilo")
            return pid != 0, max(pid, 0)
        import ctypes
        from ctypes import wintypes

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenMutexW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
        k.OpenMutexW.restype = wintypes.HANDLE
        h = k.OpenMutexW(0x00100000, False,
                         "Global\\DiloDictationSingleInstance")
        if h:
            k.CloseHandle(h)
            return True, 0
        return False, 0

    # --- micrófonos ---------------------------------------------------------

    def microfonos(self) -> list:
        try:
            import sounddevice as sd
            from ..audio.capture import _host_api_name

            vistos = {}
            for i, d in enumerate(sd.query_devices()):
                if d["max_input_channels"] <= 0:
                    continue
                nombre = d["name"]
                api = _host_api_name(d["hostapi"])
                # Un mismo micrófono sale una vez por cada host API. Al usuario
                # le interesa el aparato, no la API: se queda el mejor.
                clave = nombre.split("(")[0].strip().lower()
                if clave not in vistos or api == "Windows WASAPI":
                    vistos[clave] = {"nombre": nombre, "api": api,
                                     "hz": int(d["default_samplerate"])}
            return list(vistos.values())
        except Exception as exc:
            return [{"nombre": f"error: {exc}", "api": "", "hz": 0}]

    # --- ajustes ------------------------------------------------------------

    def guardar_ajustes(self, cambios: dict) -> dict:
        """Escribe en config.toml. El Dilo que está corriendo vigila el
        archivo y aplica estos ajustes sin reiniciarse, en un par de segundos
        (`Dilo._aplicar_ajustes`); la tecla y el micrófono, en cuanto no haya
        un dictado en curso. Devuelve `corriendo` para que la ventana diga
        cuál de las dos cosas pasa: se aplican ya, o al arrancar Dilo.

        Se edita el TOML preservando comentarios en vez de regenerarlo: el
        archivo está lleno de explicaciones de por qué cada valor es el que es,
        y perderlas al guardar desde la interfaz sería una pena.
        """
        try:
            destino = project_root() / "config.toml"
            if destino.exists():
                texto = destino.read_text(encoding="utf-8")
            else:
                texto = (project_root() / "config.example.toml").read_text(
                    encoding="utf-8")
                if plataforma.ES_MAC:
                    # La plantilla trae el atajo de Windows (Ctrl derecho), que
                    # un MacBook no tiene: el config.toml nuevo nace con el de Mac.
                    texto = _sustituir_clave(texto, "ptt", PTT_POR_DEFECTO)

            for clave, valor in cambios.items():
                nuevo = _sustituir_clave(texto, clave, valor)
                if nuevo == texto and clave in _SECCION_NUEVA:
                    # Un config.toml anterior a esta clave no la tiene: sin
                    # esto, el interruptor parecería guardarse y no haría nada.
                    nuevo = _agregar_clave(texto, _SECCION_NUEVA[clave], clave, valor)
                texto = nuevo
            tomllib.loads(texto)          # no guardar algo que no parsea
            _escribir_de_golpe(destino, texto)
            return {"ok": True, "corriendo": self._dilo_corriendo()[0]}
        except Exception as exc:
            return {"error": f"{type(exc).__name__}: {exc}"}

    def guardar_clave(self, clave: str) -> dict:
        """Comprueba la llave con OpenRouter y, si sirve, la guarda en .env.

        Antes se guardaba cualquier cosa que empezara por «sk-»: una llave mal
        copiada no se descubría hasta el primer dictado fallido.
        """
        try:
            clave = (clave or "").strip()
            r = cuenta.comprobar_llave(clave)
            if "error" in r:
                return r
            self._escribir_env(clave)
            arrancado = False
            if plataforma.ES_MAC:
                # Primer arranque: sin llave el dictado no llegó a arrancar.
                # Con ella ya guardada, se arranca aquí mismo.
                arrancado = arrancar_dilo_si_falta(exigir_llave=False)
            return {"ok": True, "reinicio": not arrancado, "arrancado": arrancado,
                    "pista": cuenta.pista(clave)}
        except Exception as exc:
            return {"error": str(exc)}

    def desconectar_clave(self) -> dict:
        try:
            self._escribir_env("")
            return {"ok": True, "reinicio": True}
        except Exception as exc:
            return {"error": str(exc)}

    @staticmethod
    def _escribir_env(clave: str) -> None:
        env = project_root() / ".env"
        lineas = []
        if env.exists():
            lineas = [l for l in env.read_text(encoding="utf-8").splitlines()
                      if not l.startswith("OPENROUTER_API_KEY=")]
        if clave:
            lineas.append(f"OPENROUTER_API_KEY={clave}")
        tmp = env.with_name(".env.tmp")
        tmp.write_text("\n".join(lineas) + ("\n" if lineas else ""), encoding="utf-8")
        tmp.replace(env)

    # --- diccionario --------------------------------------------------------

    def diccionario(self) -> dict:
        try:
            _t, _s, _a, err = dictionary.cargar()
            if err:
                return {"error": err, "terminos": [], "snippets": [],
                        "aprendidos": self._aprendidos()}
            # Con `id` y con TODOS los campos editables: lo que la ventana
            # recibe es lo que devuelve, así guardar no pierde nada.
            return {**dictionary.entradas_editables(), "error": "",
                    "aprendidos": self._aprendidos()}
        except Exception as exc:
            return {"error": str(exc), "terminos": [], "snippets": [],
                    "aprendidos": []}

    @staticmethod
    def _aprendidos() -> list:
        """Términos que el sistema dedujo solo, separados de los escritos a
        mano: al usuario le interesa ver qué ha aprendido de él."""
        if not ruta_db().exists():
            return []
        try:
            conn = sqlite3.connect(ruta_db())
            conn.row_factory = sqlite3.Row
            filas = conn.execute(
                """SELECT termino, alias, usos FROM terminos
                   WHERE origen = 'aprendido' ORDER BY usos DESC, termino"""
            ).fetchall()
            salida = []
            for f in filas:
                suena = [a for a in f["alias"].split("\n") if a]
                salida.append({"escribe": f["termino"], "suena": suena,
                               "usos": f["usos"],
                               "a_mano": _corregido_a_mano(conn, f["termino"], suena)})
            conn.close()
            return salida
        except Exception:
            return []

    def guardar_diccionario(self, terminos: list, snippets: list) -> dict:
        """Aplica lo editado sin tocar lo que la ventana no muestra.

        Antes reescribía el archivo entero y se perdían las notas, el campo
        `app`, las abreviaturas y los comentarios. Ver
        `dictionary.guardar_desde_ui`.
        """
        try:
            dictionary.guardar_desde_ui(terminos, snippets)
            return {"ok": True}
        except Exception as exc:
            return {"error": f"{type(exc).__name__}: {exc}"}

    def olvidar_aprendido(self, termino: str, bloquear: bool = False) -> dict:
        """Quita un término que Dilo aprendió solo.

        `bloquear=False` («Borrar»): se olvida, y podría volver a aprenderse si
        el pulido repite la corrección otras tres veces.
        `bloquear=True` («No aprender esto»): además se marca la corrección
        como rechazada (`promovida = 2`) para TODAS las apps, así no vuelve
        aunque aparezca en una app nueva. Pasó con «ahorita» → «ahora»: una
        corrección del pulido, no del reconocedor, que no se quería.
        """
        termino = str(termino or "").strip()
        if not termino or not ruta_db().exists():
            return {"error": "no hay nada que borrar"}
        try:
            conn = sqlite3.connect(ruta_db(), timeout=10)
            with conn:
                fila = conn.execute(
                    "SELECT alias FROM terminos WHERE termino = ? AND origen = 'aprendido'",
                    (termino,)).fetchone()
                if fila is None:
                    return {"error": f"«{termino}» no es un término aprendido"}
                oidos = [a for a in fila[0].split("\n") if a and not a.startswith("NOTA:")]
                conn.execute("DELETE FROM terminos WHERE termino = ? AND origen = 'aprendido'",
                             (termino,))
                marcas = ",".join("?" * len(oidos)) or "''"
                if bloquear:
                    conn.execute(
                        f"UPDATE correcciones SET promovida = 2 "
                        f"WHERE correcto = ? AND oido IN ({marcas})",
                        (termino, *oidos))
                else:
                    # Olvidar de verdad: la cuenta vuelve a cero, si no la
                    # siguiente corrección lo reaprendería al instante.
                    conn.execute(
                        f"UPDATE correcciones SET promovida = 0, veces = 0 "
                        f"WHERE correcto = ? AND oido IN ({marcas})",
                        (termino, *oidos))
                    if _tiene_manuales(conn):
                        conn.execute(
                            f"UPDATE correcciones SET manuales = 0 "
                            f"WHERE correcto = ? AND oido IN ({marcas})",
                            (termino, *oidos))
            conn.close()
            return {"ok": True}
        except Exception as exc:
            return {"error": f"{type(exc).__name__}: {exc}"}

    # --- historial y gasto --------------------------------------------------

    def historial(self, buscar: str = "", app: str = "", rango: str = "todo",
                  limite: int = 50, antes_de: int = 0) -> dict:
        """Dictados del más nuevo al más viejo, con búsqueda y filtros.

        `antes_de` pagina por id (mostrar más), no por OFFSET: con dictados
        entrando mientras la ventana está abierta, un OFFSET repetiría filas.
        """
        if not ruta_db().exists():
            return {"filas": [], "hay_mas": False}
        try:
            where, args = [], []
            buscar = (buscar or "").strip()
            if buscar:
                where.append("(final LIKE ? ESCAPE '\\' OR crudo LIKE ? ESCAPE '\\')")
                patron = "%" + buscar.replace("\\", "\\\\").replace("%", "\\%") \
                                     .replace("_", "\\_") + "%"
                args += [patron, patron]
            if app:
                where.append("app = ?"); args.append(app)
            dias = {"hoy": 0, "7": 6, "30": 29}.get(rango)
            if dias is not None:
                where.append("creado >= ?")
                args.append((date.today() - timedelta(days=dias)).isoformat())
            if antes_de:
                where.append("id < ?"); args.append(int(antes_de))
            sql = ("SELECT id, creado, app, crudo, final, palabras, audio_s, "
                   "modelo_asr, latencia_s * 1000 AS t_total_ms, t_captura_ms, "
                   "t_asr_ms, t_pulido_ms FROM dictados"
                   + (" WHERE " + " AND ".join(where) if where else "")
                   + " ORDER BY id DESC LIMIT ?")
            limite = max(1, min(int(limite), 200))
            conn = sqlite3.connect(ruta_db())
            conn.row_factory = sqlite3.Row
            filas = [dict(f) for f in conn.execute(sql, (*args, limite + 1)).fetchall()]
            conn.close()
            return {"filas": filas[:limite], "hay_mas": len(filas) > limite}
        except Exception as exc:
            # Devolver vacío a secas escondió durante horas una columna mal
            # escrita: la tabla salía vacía y parecía que no había dictados.
            return {"filas": [], "hay_mas": False,
                    "error": f"{type(exc).__name__}: {exc}"}

    def apps_historial(self) -> list:
        if not ruta_db().exists():
            return []
        try:
            conn = sqlite3.connect(ruta_db())
            apps = [f[0] for f in conn.execute(
                "SELECT app FROM dictados WHERE app <> '' GROUP BY app "
                "ORDER BY COUNT(*) DESC LIMIT 30").fetchall()]
            conn.close()
            return apps
        except Exception:
            return []

    def copiar(self, texto: str) -> dict:
        """Al portapapeles del sistema. Desde Python y no desde JavaScript: la
        API del navegador pide permisos y en WebView2 falla sin avisar."""
        try:
            if plataforma.ES_MAC:
                from ..mac.sistema import copiar_texto
                if copiar_texto(str(texto or "")):
                    return {"ok": True}
                return {"error": "macOS no dejó usar el portapapeles. Prueba otra vez."}
            from .. import winapi
            if winapi.set_clipboard_text(str(texto or "")):
                return {"ok": True}
            return {"error": "Windows no dejó usar el portapapeles. Prueba otra vez."}
        except Exception as exc:
            return {"error": str(exc)}

    def corregir_palabra(self, mal: str, bien: str) -> dict:
        """«Esta palabra salió mal»: `mal` pasa a ser una forma mal oída de `bien`.

        Si `bien` ya es un término, se le añade el alias; si no, se crea. Pasa
        por `guardar_desde_ui`, así que no toca nada más del archivo.
        """
        mal, bien = str(mal or "").strip(), str(bien or "").strip()
        if not mal or not bien:
            return {"error": "Escribe la palabra que salió y la correcta."}
        if mal.casefold() == bien.casefold():
            return {"error": "Las dos palabras son iguales."}
        if len(mal) > 60 or len(bien) > 60:
            return {"error": "Eso es una frase; aquí va una palabra o un nombre."}
        try:
            e = dictionary.entradas_editables()
            for t in e["terminos"]:
                if t["escribe"].casefold() == bien.casefold():
                    if any(a.casefold() == mal.casefold() for a in t["suena"]):
                        return {"ok": True, "nuevo": False, "ya_estaba": True,
                                "termino": t["escribe"]}
                    t["suena"].append(mal)
                    dictionary.guardar_desde_ui(e["terminos"], e["snippets"])
                    return {"ok": True, "nuevo": False, "termino": t["escribe"]}
            e["terminos"].append({"escribe": bien, "suena": [mal], "nota": ""})
            dictionary.guardar_desde_ui(e["terminos"], e["snippets"])
            return {"ok": True, "nuevo": True, "termino": bien}
        except Exception as exc:
            return {"error": f"{type(exc).__name__}: {exc}"}

    # --- fallidos -----------------------------------------------------------

    def fallidos(self) -> dict:
        try:
            fallidos_mod.purgar()
            return {"items": fallidos_mod.listar(),
                    "dias": fallidos_mod.DIAS_MAXIMO}
        except Exception as exc:
            return {"items": [], "error": f"{type(exc).__name__}: {exc}"}

    def audio_fallido(self, ident: str) -> dict:
        """El WAV como data URL, para el reproductor de la ventana."""
        import base64
        datos = fallidos_mod.wav_bytes(ident)
        if datos is None:
            return {"error": "Ese audio ya no está."}
        return {"url": "data:audio/wav;base64," + base64.b64encode(datos).decode()}

    def reintentar_fallido(self, ident: str) -> dict:
        try:
            from ..recuperar import recuperar
            return recuperar(ident)
        except Exception as exc:
            return {"error": f"{type(exc).__name__}: {exc}"}

    def borrar_fallido(self, ident: str) -> dict:
        try:
            fallidos_mod.borrar(ident)
            return {"ok": True}
        except Exception as exc:
            return {"error": str(exc)}

    # --- inicio y cuenta ----------------------------------------------------

    def inicio(self) -> dict:
        """Lo que se ve al abrir: el último dictado y cómo va la transcripción."""
        out = {"ultimo": None, "semana": {}, "fallidos": 0}
        try:
            out["fallidos"] = len(fallidos_mod.pendientes())
        except Exception:
            pass
        if not ruta_db().exists():
            return out
        try:
            cfg = load_config()
            conn = sqlite3.connect(ruta_db())
            conn.row_factory = sqlite3.Row
            u = conn.execute(
                "SELECT id, creado, app, final FROM dictados ORDER BY id DESC LIMIT 1"
            ).fetchone()
            out["ultimo"] = dict(u) if u else None
            desde = (date.today() - timedelta(days=6)).isoformat()
            filas = conn.execute(
                "SELECT latencia_s, modelo_asr FROM dictados "
                "WHERE creado >= ? AND latencia_s > 0", (desde,)).fetchall()
            n = conn.execute("SELECT COUNT(*) FROM dictados WHERE creado >= ?",
                             (desde,)).fetchone()[0]
            conn.close()
            lat = sorted(f["latencia_s"] for f in filas)
            pct = lambda q: lat[min(len(lat) - 1, int(q * len(lat)))] if lat else 0.0
            respaldo = sum(1 for f in filas
                           if cfg.openrouter.fallback_model
                           and f["modelo_asr"] == cfg.openrouter.fallback_model)
            out["semana"] = {
                "dictados": n,
                "p50_s": pct(0.5), "p90_s": pct(0.9),
                "respaldo": respaldo, "medidos": len(filas),
                "respaldo_pct": round(respaldo / len(filas) * 100) if filas else 0,
                "modelo_respaldo": cfg.openrouter.fallback_model,
            }
            return out
        except Exception as exc:
            out["error"] = f"{type(exc).__name__}: {exc}"
            return out

    def cuenta(self) -> dict:
        """Llave, saldo de OpenRouter, lo gastado en Dilo y lo ahorrado."""
        cfg = load_config()
        llave = cfg.openrouter.api_key
        out = {
            "llave": {"conectada": bool(llave), "pista": cuenta.pista(llave)},
            "saldo": cuenta.saldo(llave) if llave else
                     {"error": "Conecta tu llave para ver el saldo."},
            "umbral": cuenta.UMBRAL_AVISO_USD,
            "suscripcion_mes": cuenta.SUSCRIPCION_USD_MES,
            "gasto": {}, "ahorro": {},
        }
        if not ruta_db().exists():
            return out
        try:
            conn = sqlite3.connect(ruta_db())
            conn.row_factory = sqlite3.Row

            def rango(desde: str | None) -> dict:
                f = conn.execute(
                    "SELECT COUNT(*) n, COALESCE(SUM(palabras),0) pal, "
                    "COALESCE(SUM(audio_s),0) aud, "
                    "COALESCE(SUM(costo_asr)+SUM(costo_pulido),0) coste, "
                    "MIN(creado) primero FROM dictados"
                    + (" WHERE creado >= ?" if desde else ""),
                    (desde,) if desde else ()).fetchone()
                return {"dictados": f["n"], "palabras": f["pal"],
                        "audio_s": f["aud"], "coste": f["coste"],
                        "primero": f["primero"]}

            hoy = date.today()
            g = {
                "mes": rango(hoy.replace(day=1).isoformat()),
                "d30": rango((hoy - timedelta(days=29)).isoformat()),
                "todo": rango(None),
            }
            conn.close()
            t = g["todo"]
            g["por_mil"] = (t["coste"] / t["palabras"] * 1000) if t["palabras"] else 0.0
            desde = date.fromisoformat(t["primero"][:10]) if t["primero"] else None
            out["gasto"] = g
            out["ahorro"] = {**cuenta.ahorro(t["coste"], desde),
                             "desde": desde.isoformat() if desde else ""}
            return out
        except Exception as exc:
            out["error"] = f"{type(exc).__name__}: {exc}"
            return out

    def abrir_web(self, destino: str) -> dict:
        """Solo a destinos conocidos: la URL no la decide la página."""
        import webbrowser
        urls = {"llaves": "https://openrouter.ai/settings/keys",
                "recargar": "https://openrouter.ai/settings/credits"}
        if destino not in urls:
            return {"error": "destino desconocido"}
        webbrowser.open(urls[destino])
        return {"ok": True}

    def gasto(self) -> dict:
        if not ruta_db().exists():
            return {"dias": [], "totales": {}}
        try:
            conn = sqlite3.connect(ruta_db())
            conn.row_factory = sqlite3.Row
            filas = conn.execute(
                """SELECT substr(creado,1,10) AS dia, COUNT(*) AS dictados,
                          SUM(palabras) AS palabras, SUM(audio_s) AS audio_s,
                          SUM(costo_asr) AS asr, SUM(costo_pulido) AS pulido
                   FROM dictados GROUP BY dia ORDER BY dia DESC LIMIT 60"""
            ).fetchall()
            conn.close()
        except Exception:
            return {"dias": [], "totales": {}}

        dias = [dict(f) for f in filas]
        hoy = date.today()

        def suma(desde):
            t = {"dictados": 0, "palabras": 0, "audio_s": 0.0, "coste": 0.0}
            for d in dias:
                if date.fromisoformat(d["dia"]) >= desde:
                    t["dictados"] += d["dictados"] or 0
                    t["palabras"] += d["palabras"] or 0
                    t["audio_s"] += d["audio_s"] or 0.0
                    t["coste"] += (d["asr"] or 0) + (d["pulido"] or 0)
            return t

        return {
            "dias": dias,
            "totales": {
                "hoy": suma(hoy),
                "semana": suma(hoy - timedelta(days=7)),
                "mes": suma(hoy - timedelta(days=30)),
                "todo": suma(date(1970, 1, 1)),
            },
        }

    # --- estadísticas -------------------------------------------------------

    # Velocidad de tecleo con la que se compara. 40 palabras por minuto es la
    # media de una persona que escribe con soltura pero sin ser mecanógrafa.
    # Se declara en la interfaz para que el "tiempo ahorrado" no parezca magia.
    PPM_TECLEANDO = 40

    def estadisticas(self, dias: int = 14) -> dict:
        if not ruta_db().exists():
            return {"vacio": True}
        try:
            conn = sqlite3.connect(ruta_db())
            conn.row_factory = sqlite3.Row

            hoy = date.today()
            desde = (hoy - timedelta(days=dias - 1)).isoformat()
            por_dia = {
                f["dia"]: dict(f)
                for f in conn.execute(
                    """SELECT substr(creado,1,10) AS dia, COUNT(*) AS dictados,
                              SUM(palabras) AS palabras, SUM(audio_s) AS audio_s
                       FROM dictados WHERE creado >= ? GROUP BY dia""",
                    (desde,),
                ).fetchall()
            }
            # Los días sin dictados también son dato: un hueco en la barra
            # cuenta una historia que una lista de solo-días-activos esconde.
            serie = []
            for i in range(dias):
                d = (hoy - timedelta(days=dias - 1 - i)).isoformat()
                f = por_dia.get(d)
                serie.append({
                    "dia": d,
                    "palabras": (f["palabras"] or 0) if f else 0,
                    "dictados": (f["dictados"] or 0) if f else 0,
                    "audio_s": (f["audio_s"] or 0.0) if f else 0.0,
                })

            def rango(desde_fecha):
                f = conn.execute(
                    """SELECT COUNT(*) n, COALESCE(SUM(palabras),0) pal,
                              COALESCE(SUM(audio_s),0) aud,
                              COALESCE(SUM(costo_asr)+SUM(costo_pulido),0) coste
                       FROM dictados WHERE creado >= ?""",
                    (desde_fecha.isoformat(),),
                ).fetchone()
                pal, aud = f["pal"], f["aud"]
                # Hablando tardas `aud`; tecleando tardarías pal/PPM minutos.
                ahorro = max(0.0, pal / self.PPM_TECLEANDO * 60 - aud)
                return {
                    "dictados": f["n"], "palabras": pal, "audio_s": aud,
                    "coste": f["coste"], "ahorro_s": ahorro,
                    "ppm_hablando": (pal / (aud / 60)) if aud > 20 else 0,
                }

            apps = [dict(f) for f in conn.execute(
                """SELECT app, COUNT(*) dictados, SUM(palabras) palabras
                   FROM dictados WHERE app <> '' GROUP BY app
                   ORDER BY palabras DESC LIMIT 6""").fetchall()]

            # Efectividad: cuánto trabajo hace de verdad cada pieza.
            tot = conn.execute("SELECT COUNT(*) n FROM dictados WHERE crudo<>''").fetchone()["n"]
            cambiados = conn.execute(
                "SELECT COUNT(*) n FROM dictados WHERE crudo<>'' AND crudo<>final"
            ).fetchone()["n"]
            aprendidos = conn.execute(
                "SELECT COUNT(*) n FROM terminos WHERE origen='aprendido'"
            ).fetchone()["n"]
            etapas = conn.execute(
                """SELECT AVG(t_captura_ms) cap, AVG(t_asr_ms) asr,
                          AVG(t_pulido_ms) pul, AVG(t_encode_ms) cod,
                          AVG(t_inyectar_ms) iny
                   FROM dictados WHERE t_asr_ms > 0"""
            ).fetchone()
            # Los rangos se calculan ANTES de cerrar: `rango` usa `conn`, y
            # evaluarlos dentro del dict de retorno los dejaba para despues.
            rangos = {
                "hoy": rango(hoy),
                "semana": rango(hoy - timedelta(days=6)),
                "mes": rango(hoy - timedelta(days=29)),
                "todo": rango(date(1970, 1, 1)),
            }
            conn.close()

            return {
                "vacio": False,
                "serie": serie,
                **rangos,
                "apps": apps,
                "ppm_tecleando": self.PPM_TECLEANDO,
                "efectividad": {
                    "total": tot,
                    "pulidos_con_cambio": cambiados,
                    "terminos_aprendidos": aprendidos,
                },
                "etapas": {k: (etapas[k] or 0)
                           for k in ("cap", "asr", "pul", "cod", "iny")},
            }
        except Exception as exc:
            return {"vacio": True, "error": f"{type(exc).__name__}: {exc}"}

    # --- acciones -----------------------------------------------------------

    def abrir_carpeta(self) -> dict:
        import os
        try:
            if plataforma.ES_MAC:
                from ..mac.sistema import abrir
                abrir(project_root())
                return {"ok": True}
            os.startfile(str(project_root()))
            return {"ok": True}
        except Exception as exc:
            return {"error": str(exc)}

    def abrir_registro(self) -> dict:
        import os
        try:
            if plataforma.ES_MAC:
                from ..mac.sistema import abrir
                abrir(project_root() / "dilo.log")
                return {"ok": True}
            os.startfile(str(project_root() / "dilo.log"))
            return {"ok": True}
        except Exception as exc:
            return {"error": str(exc)}


_ASIGNACION = None


def _escribir_de_golpe(destino: Path, texto: str) -> None:
    """Escribe el archivo entero de una vez: primero al lado y después se
    cambia por el bueno. Dilo, que lo vigila, lee el viejo o el nuevo, nunca
    uno a medio escribir (que leería como «todo por defecto»)."""
    tmp = destino.with_name(destino.name + ".tmp")
    tmp.write_text(texto, encoding="utf-8")
    for intento in range(5):
        try:
            tmp.replace(destino)
            return
        except PermissionError:
            # Windows no deja reemplazar un archivo que otro proceso tiene
            # abierto, y Dilo lo abre un instante cada vez que lo relee.
            if intento == 4:
                raise
            time.sleep(0.05)


def _tiene_manuales(conn) -> bool:
    """La columna llega con la migración 4, que hace el núcleo al arrancar.
    La ventana puede abrirse sobre una base que todavía no la tiene."""
    return any(c[1] == "manuales"
               for c in conn.execute("PRAGMA table_info(correcciones)"))


def _corregido_a_mano(conn, termino: str, suena: list[str]) -> bool:
    """¿Lo aprendió de algo que corregiste tú (y no solo del pulido)?"""
    oidos = [a for a in suena if not a.startswith("NOTA:")]
    if not oidos or not _tiene_manuales(conn):
        return False
    marcas = ",".join("?" * len(oidos))
    fila = conn.execute(
        f"SELECT COALESCE(SUM(manuales), 0) FROM correcciones "
        f"WHERE correcto = ? AND oido IN ({marcas})", (termino, *oidos)).fetchone()
    return bool(fila and fila[0])


# Claves que un config.toml viejo puede no tener, y en qué sección van.
_SECCION_NUEVA = {"aprender_correcciones": "store"}


def _agregar_clave(texto: str, seccion: str, clave: str, valor) -> str:
    """Añade `clave = valor` al principio de su sección (o crea la sección)."""
    import re

    linea = _sustituir_clave(f"{clave} = 0", clave, valor)
    cabecera = re.compile(rf"^\[{re.escape(seccion)}\][ \t]*$", re.MULTILINE)
    m = cabecera.search(texto)
    if m is None:
        return texto.rstrip("\n") + f"\n\n[{seccion}]\n{linea}\n"
    return texto[:m.end()] + "\n" + linea + texto[m.end():]


def _sustituir_clave(texto: str, clave: str, valor) -> str:
    """Cambia `clave = valor` dentro del TOML sin tocar los comentarios.

    Se hace con una sustitución de línea y no regenerando el archivo porque el
    TOML está lleno de explicaciones de por qué cada valor es el que es.
    """
    import re

    global _ASIGNACION
    if _ASIGNACION is None:
        _ASIGNACION = {}

    if isinstance(valor, bool):
        nuevo = "true" if valor else "false"
    elif isinstance(valor, (int, float)):
        nuevo = str(valor)
    else:
        nuevo = json.dumps(str(valor), ensure_ascii=False)

    patron = re.compile(rf"^(\s*{re.escape(clave)}\s*=\s*).*$", re.MULTILINE)
    if patron.search(texto):
        return patron.sub(lambda m: m.group(1) + nuevo, texto, count=1)
    return texto


_TITULO = "Dilo · centro de control"


def _traer_ventana_abierta() -> bool:
    """Si la ventana ya está abierta, la trae al frente en vez de abrir otra.

    Un mutex por sesión dice si hay una; el título la encuentra. Sin esto, cada
    doble clic en el acceso directo abría una ventana nueva.
    """
    if plataforma.ES_MAC:
        return _traer_ventana_abierta_mac()
    import ctypes
    from .. import winapi as w

    if w.claim_single_instance(r"Local\DiloCentroDeControl"):
        return False
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.FindWindowW.restype = ctypes.c_void_p
    u.FindWindowW.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p)
    h = u.FindWindowW(None, _TITULO)
    if h:
        u.ShowWindow(ctypes.c_void_p(h), 9)          # SW_RESTORE
        u.SetForegroundWindow(ctypes.c_void_p(h))
    return True


def _traer_ventana_abierta_mac() -> bool:
    """Lo mismo en macOS: un candado dice si ya hay una ventana, y su PID
    dice qué proceso traer al frente."""
    from ..mac import sistema

    if sistema.reclamar_instancia("ajustes"):
        return False
    pid = sistema.instancia_viva("ajustes")
    if pid > 0:
        try:
            import AppKit
            otra = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
            if otra is not None:
                otra.activateWithOptions_(AppKit.NSApplicationActivateAllWindows)
        except Exception:
            pass
    return True


def arrancar_dilo_si_falta(exigir_llave: bool = True) -> bool:
    """Arranca el dictado en segundo plano si no está corriendo.

    El acceso directo del escritorio abre esta ventana, pero lo que de verdad
    importa es el dictado: si no estaba vivo (se cerró, o falló el arranque
    con Windows), se lanza aquí, en su propio proceso y desacoplado. Cerrar la
    ventana después no lo detiene.
    """
    import subprocess

    if Api._dilo_corriendo()[0]:
        return False
    if plataforma.ES_MAC:
        # Sin llave, el dictado solo volvería a abrir esta misma ventana.
        if exigir_llave and not load_config().openrouter.api_key:
            return False
        from ..mac.sistema import lanzar_nucleo
        try:
            lanzar_nucleo()
        except Exception:
            return False
        return True
    if empaquetado():
        cmd = [sys.executable]
    else:
        exe = Path(sys.executable)
        pyw = exe.with_name("pythonw.exe")
        cmd = [str(pyw if pyw.exists() else exe), "-m", "dilo"]
    # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_BREAKAWAY_FROM_JOB:
    # que no herede nada de esta ventana ni muera con ella.
    flags = 0x00000008 | 0x00000200 | 0x01000000
    try:
        subprocess.Popen(cmd, cwd=str(project_root()), creationflags=flags,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True)
    except OSError:
        # Sin permiso para salir del job: se lanza sin esa bandera.
        subprocess.Popen(cmd, cwd=str(project_root()), creationflags=flags & ~0x01000000,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True)
    return True


def main() -> int:
    import webview

    if _traer_ventana_abierta():
        return 0
    arrancar_dilo_si_falta()
    api = Api()
    # El HTML va como TEXTO, no como ruta. Pasando una ruta, pywebview levanta
    # un servidor Bottle en 127.0.0.1 para servir el archivo — un socket en
    # escucha que dispara el aviso del cortafuegos de Windows en el primer
    # arranque. Con el contenido en línea no abre ningún puerto.
    ventana = webview.create_window(
        _TITULO,
        html=HTML.read_text(encoding="utf-8"),
        js_api=api,
        width=1120,
        height=760,
        # 760 px de ancho mínimo: docs/04-reglas-diseno.md, sección 3.
        min_size=(760, 560),
        background_color="#171613",
    )
    api._ventana = ventana
    if plataforma.ES_MAC:
        # En macOS pywebview usa WebKit, el motor de Safari: no hay que elegir.
        webview.start()
        return 0
    # gui='edgechromium' fuerza WebView2, que ya viene en Windows 11. Sin
    # fijarlo, pywebview podría caer al motor viejo de Internet Explorer.
    webview.start(gui="edgechromium")
    return 0


if __name__ == "__main__":
    sys.exit(main())
