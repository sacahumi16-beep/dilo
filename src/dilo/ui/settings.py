"""Ventana de ajustes de Dilo.

**Corre en su propio proceso, no dentro de Dilo.** Dos razones:

  * En Windows, el bucle de la webview tiene que vivir en el hilo principal, y
    ese sitio ya lo ocupa el bucle de eventos del dictado.
  * Si la interfaz revienta, el dictado sigue funcionando. Al revés también:
    puedes cerrar la ventana sin tocar Dilo.

La comunicación con el Dilo que está corriendo es por ARCHIVOS, no por sockets:
abrir un puerto —aunque sea en 127.0.0.1— dispara el aviso del cortafuegos de
Windows en el primer arranque, y eso en un producto es una primera impresión
horrible. Dilo vigila la fecha de modificación de config.toml y
diccionario.toml y los recarga solo.

Python y JavaScript hablan por el puente `js_api` de pywebview: llamadas
directas, sin HTTP de por medio.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import tomllib
from datetime import date, datetime, timedelta
from pathlib import Path

from ..config import carpeta_programa, empaquetado, load_config, project_root
from ..learn import dictionary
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
                "clave_pista": (cfg.openrouter.api_key[:12] + "…")
                               if cfg.openrouter.api_key else "",
                "microfono": cfg.audio.device or "(el de Windows)",
                "orbe": cfg.ui.orb,
                "bandeja": cfg.ui.tray,
                "pausar_musica": cfg.media.pause_playback,
                "command_mode": cfg.format.command_mode,
                "carpeta": str(project_root()),
            }
        except Exception as exc:
            return {"error": f"{type(exc).__name__}: {exc}"}

    @staticmethod
    def _dilo_corriendo() -> tuple[bool, int]:
        """¿Hay un Dilo vivo? Se pregunta por el mutex, no por la lista de
        procesos: es la misma señal que usa el propio programa."""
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
        """Escribe en config.toml. Dilo lo recarga solo al detectar el cambio.

        Se edita el TOML preservando comentarios en vez de regenerarlo: el
        archivo está lleno de explicaciones de por qué cada valor es el que es,
        y perderlas al guardar desde la interfaz sería una pena.
        """
        try:
            destino = project_root() / "config.toml"
            if not destino.exists():
                shutil.copy(project_root() / "config.example.toml", destino)

            texto = destino.read_text(encoding="utf-8")
            for clave, valor in cambios.items():
                texto = _sustituir_clave(texto, clave, valor)
            tomllib.loads(texto)          # no guardar algo que no parsea
            destino.write_text(texto, encoding="utf-8")
            return {"ok": True}
        except Exception as exc:
            return {"error": f"{type(exc).__name__}: {exc}"}

    def guardar_clave(self, clave: str) -> dict:
        try:
            clave = clave.strip()
            if clave and not clave.startswith("sk-"):
                return {"error": "Una clave de OpenRouter empieza por «sk-or-»."}
            env = project_root() / ".env"
            lineas = []
            if env.exists():
                lineas = [l for l in env.read_text(encoding="utf-8").splitlines()
                          if not l.startswith("OPENROUTER_API_KEY=")]
            lineas.append(f"OPENROUTER_API_KEY={clave}")
            env.write_text("\n".join(lineas) + "\n", encoding="utf-8")
            return {"ok": True, "reinicio": True}
        except Exception as exc:
            return {"error": str(exc)}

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
            conn.close()
            return [{"escribe": f["termino"],
                     "suena": [a for a in f["alias"].split("\n") if a],
                     "usos": f["usos"]} for f in filas]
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
            conn.close()
            return {"ok": True}
        except Exception as exc:
            return {"error": f"{type(exc).__name__}: {exc}"}

    # --- historial y gasto --------------------------------------------------

    def historial(self, limite: int = 60) -> list:
        if not ruta_db().exists():
            return []
        try:
            conn = sqlite3.connect(ruta_db())
            conn.row_factory = sqlite3.Row
            filas = conn.execute(
                """SELECT creado, app, crudo, final, palabras, audio_s,
                          costo_asr, costo_pulido,
                          latencia_s * 1000 AS t_total_ms, t_captura_ms,
                          t_asr_ms, t_pulido_ms
                   FROM dictados ORDER BY id DESC LIMIT ?""", (limite,)
            ).fetchall()
            conn.close()
            return [dict(f) for f in filas]
        except Exception as exc:
            # Devolver [] a secas escondio durante horas una columna mal
            # escrita: la tabla salia vacia y parecia que no habia dictados.
            return [{"error": f"{type(exc).__name__}: {exc}"}]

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
            os.startfile(str(project_root()))
            return {"ok": True}
        except Exception as exc:
            return {"error": str(exc)}

    def abrir_registro(self) -> dict:
        import os
        try:
            os.startfile(str(project_root() / "dilo.log"))
            return {"ok": True}
        except Exception as exc:
            return {"error": str(exc)}


_ASIGNACION = None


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


def main() -> int:
    import webview

    api = Api()
    # El HTML va como TEXTO, no como ruta. Pasando una ruta, pywebview levanta
    # un servidor Bottle en 127.0.0.1 para servir el archivo — un socket en
    # escucha que dispara el aviso del cortafuegos de Windows en el primer
    # arranque. Con el contenido en línea no abre ningún puerto.
    ventana = webview.create_window(
        "Dilo — Ajustes",
        html=HTML.read_text(encoding="utf-8"),
        js_api=api,
        width=1040,
        height=720,
        min_size=(880, 600),
        background_color="#171613",
    )
    api._ventana = ventana
    # gui='edgechromium' fuerza WebView2, que ya viene en Windows 11. Sin
    # fijarlo, pywebview podría caer al motor viejo de Internet Explorer.
    webview.start(gui="edgechromium")
    return 0


if __name__ == "__main__":
    sys.exit(main())
