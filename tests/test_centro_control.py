"""El centro de control: fallidos en disco, historial, corrección y cuenta.

Sin red, sin micrófono, sin teclas y sin tocar los datos reales: la carpeta de
fallidos, la base y el diccionario se apuntan a copias temporales.
"""

import json
import sys
import tempfile
import time
from datetime import date
from pathlib import Path

import numpy as np

sys.path.insert(0, "src")

from dilo import cuenta
from dilo.plataforma import ES_MAC

if ES_MAC:
    from dilo.mac import teclado as hotkeys
else:
    from dilo import hotkeys
from dilo.learn import dictionary
from dilo.store import fallidos
from dilo.store.db import Dictado, Store
from dilo.ui import settings

failures = []


def check(label, cond, detail=""):
    print(f"  {'[ok]  ' if cond else '[FALLA]'} {label}{'  — ' + detail if detail else ''}")
    if not cond:
        failures.append(label)


def main():
    tmp = Path(tempfile.mkdtemp())
    fallidos.project_root = lambda: tmp          # la carpeta fallidos/ va aquí

    # --- fallidos en disco ---
    print("\n  Fallidos")
    sr = 16000
    voz = (np.sin(np.linspace(0, 2000, sr * 2)) * 8000).astype(np.int16)
    i = fallidos.guardar(voz, sr, app="claude.exe", titulo="t",
                         error="HTTPStatusError: HTTP 402 — in_flight_budget_exhausted")
    check("se guarda el audio y su ficha", (tmp / "fallidos" / f"{i}.wav").exists()
          and (tmp / "fallidos" / f"{i}.json").exists())
    m = fallidos.meta(i)
    check("el motivo se cuenta en humano", m["motivo"] == "Sin saldo suficiente en OpenRouter (402)",
          m["motivo"])
    check("la duración es la del audio", m["audio_s"] == 2.0, str(m["audio_s"]))
    a = fallidos.cargar(i)
    check("el audio vuelve idéntico", a is not None and a[1] == sr and np.array_equal(a[0], voz))
    check("aparece como pendiente", [x["id"] for x in fallidos.pendientes()] == [i])

    fallidos.actualizar(i, estado="recuperado", texto="hola")
    check("recuperado ya no está pendiente", fallidos.pendientes() == []
          and fallidos.listar()[0]["texto"] == "hola")

    check("un id con ruta no se sale de la carpeta",
          fallidos.cargar("../dilo") is None and not fallidos.borrar("..\\x")
          and fallidos.meta("a/b") is None)

    for e, esperado in [("ConnectError: getaddrinfo failed", "Se cortó la conexión a internet"),
                        ("ReadTimeout: timed out", "OpenRouter tardó demasiado en responder"),
                        ("HTTP 401 — no auth", "La llave de OpenRouter no es válida"),
                        ("HTTP 503", "OpenRouter tuvo un error de su lado"),
                        ("RuntimeError: x", "No se pudo transcribir")]:
        check(f"motivo de «{e[:24]}»", fallidos.motivo_legible(e) == esperado)

    # Caducidad: uno de hace 8 días se va, el de hoy se queda.
    j = fallidos.guardar(voz, sr, app="opera.exe", error="x")
    viejo = time.time() - 8 * 86400
    import os
    os.utime(tmp / "fallidos" / f"{j}.json", (viejo, viejo))
    fallidos.purgar()
    check("a los 7 días se borra solo", fallidos.meta(j) is None and fallidos.meta(i) is not None)

    # Tope: los más viejos se van primero.
    ids = [fallidos.guardar(voz[:1600], sr, error="x") for _ in range(4)]
    fallidos.purgar(maximo=3)
    quedan = {x["id"] for x in fallidos.listar()}
    check("con demasiados, se van los más viejos", quedan == set(ids[-3:]), str(len(quedan)))

    # Restos de un guardado a medias.
    (tmp / "fallidos" / "huerfano.wav").write_bytes(b"x")
    os.utime(tmp / "fallidos" / "huerfano.wav", (viejo, viejo))
    fallidos.purgar()
    check("un .wav sin ficha se limpia", not (tmp / "fallidos" / "huerfano.wav").exists())

    check("borrar quita los dos archivos", fallidos.borrar(ids[-1])
          and not list((tmp / "fallidos").glob(f"{ids[-1]}*")))

    # La ventana: lista y audio.
    api = settings.Api()
    r = api.fallidos()
    check("la ventana lista los fallidos", len(r["items"]) == 2 and r["dias"] == 7)
    url = api.audio_fallido(ids[-2]).get("url", "")
    check("el audio sale como data URL reproducible", url.startswith("data:audio/wav;base64,UklGR"))
    check("un audio que no existe avisa", "error" in api.audio_fallido("no-existe"))

    # --- Dilo guarda en disco lo que falla y avisa ---
    print("\n  Dilo ante un fallo")
    from types import SimpleNamespace
    from dilo.__main__ import Dilo
    avisos = []
    falso = SimpleNamespace(
        cfg=SimpleNamespace(audio=SimpleNamespace(sample_rate=sr)),
        tray=SimpleNamespace(notificar=lambda t, x, aviso=False: avisos.append((t, x, aviso))))
    ctx = SimpleNamespace(process="code.exe", title="main.py")
    antes = {x["id"] for x in fallidos.listar()}
    Dilo._guardar_en_trastero(falso, voz, ctx, "HTTPStatusError: HTTP 402 — sin saldo")
    nuevos = [x for x in fallidos.listar() if x["id"] not in antes]
    check("un fallo de transcripción queda en disco", len(nuevos) == 1
          and nuevos[0]["app"] == "code.exe")
    check("y avisa en la bandeja con el motivo", avisos and "402" in avisos[0][1] and avisos[0][2])
    Dilo._guardar_en_trastero(falso, voz, ctx, "ConnectError: x", nuevos[0]["id"])
    m = fallidos.meta(nuevos[0]["id"])
    check("un reintento fallido no duplica: suma un intento",
          len(fallidos.listar()) == len(antes) + 1 and m["intentos"] == 1
          and m["motivo"] == "Se cortó la conexión a internet")
    fallidos.borrar(nuevos[0]["id"])

    # --- el acceso directo arranca el dictado si no está ---
    print("\n  Abrir la ventana arranca Dilo")
    import subprocess
    lanzados = []
    popen_real, vivo_real = subprocess.Popen, settings.Api._dilo_corriendo
    subprocess.Popen = lambda cmd, **kw: lanzados.append((cmd, kw))
    try:
        settings.Api._dilo_corriendo = staticmethod(lambda: (True, 0))
        check("si Dilo ya corre, no lanza otro", not settings.arrancar_dilo_si_falta()
              and lanzados == [])
        settings.Api._dilo_corriendo = staticmethod(lambda: (False, 0))
        if ES_MAC:
            # En Mac, sin llave el dictado solo volvería a abrir la ventana.
            sin_llave = settings.load_config
            settings.load_config = lambda: SimpleNamespace(
                openrouter=SimpleNamespace(api_key=""))
            try:
                check("sin llave no lo lanza", not settings.arrancar_dilo_si_falta()
                      and lanzados == [])
            finally:
                settings.load_config = sin_llave
            check("si no corre, lo lanza",
                  settings.arrancar_dilo_si_falta(exigir_llave=False) and len(lanzados) == 1)
            cmd, kw = lanzados[0]
            check("con -m dilo o por open -n", cmd[-2:] == ["-m", "dilo"]
                  or cmd[:2] == ["open", "-n"], str(cmd))
            check("desacoplado de la ventana", kw.get("start_new_session") is True)
        else:
            check("si no corre, lo lanza", settings.arrancar_dilo_si_falta() and len(lanzados) == 1)
            cmd, kw = lanzados[0]
            check("con pythonw y -m dilo, sin consola", cmd[-2:] == ["-m", "dilo"]
                  and Path(cmd[0]).name.lower() == "pythonw.exe", str(cmd))
            check("desacoplado de la ventana", kw["creationflags"] & 0x8 and kw["creationflags"] & 0x200)
    finally:
        subprocess.Popen, settings.Api._dilo_corriendo = popen_real, vivo_real

    # --- atajo de pegar de nuevo ---
    print("\n  Atajo para pegar de nuevo")
    if ES_MAC:
        # Máscaras de Quartz (Option 0x80000, Shift 0x20000) y la V del
        # teclado ANSI (9). En Mac Ctrl+Option no es AltGr: sí se acepta.
        check("alt+shift+v se entiende",
              hotkeys.parse_atajo("alt+shift+v") == (0x80000 | 0x20000, 9))
        malos = ("v", "alt", "alt+shift+ñ")
    else:
        check("alt+shift+v se entiende", hotkeys.parse_atajo("alt+shift+v") == (0x1 | 0x4, ord("V")))
        malos = ("v", "alt", "ctrl+alt+v", "alt+shift+ñ")
    for malo in malos:
        try:
            hotkeys.parse_atajo(malo)
            check(f"«{malo}» se rechaza", False)
        except ValueError:
            check(f"«{malo}» se rechaza", True)

    # --- cuenta ---
    print("\n  Mi cuenta")
    check("la llave nunca sale entera",
          cuenta.pista("sk-or-v1-38412345678901234567890abcdef8dd") == "sk-or-v1-384…8dd")
    check("sin llave, pista vacía", cuenta.pista("") == "")
    check("17/08 → 04/12 son 4 meses empezados",
          cuenta.meses_empezados(date(2026, 8, 17), date(2026, 12, 4)) == 4)
    check("el mismo día es 1 mes", cuenta.meses_empezados(date(2026, 8, 17), date(2026, 8, 17)) == 1)
    check("17/08 → 17/09 ya son 2", cuenta.meses_empezados(date(2026, 8, 17), date(2026, 9, 17)) == 2)
    a = cuenta.ahorro(2.5, date(2026, 8, 17), date(2026, 12, 4))
    check("el ahorro sale de las cuentas reales",
          a["suscripcion"] == 60 and abs(a["ahorro"] - 57.5) < 1e-9 and a["veces"] == 24, str(a))
    check("sin dictados no hay ahorro", cuenta.ahorro(0, None)["ahorro"] == 0)
    check("una llave sin «sk-or-» se rechaza sin llamar a nadie",
          "error" in cuenta.comprobar_llave("hola"))
    check("sin llave, el saldo lo dice", "error" in cuenta.saldo(""))

    # --- historial ---
    print("\n  Historial")
    db = tmp / "dilo.db"
    store = Store(ruta=db)
    store.start()
    textos = [("Hola bro, ¿cómo vas?", "claude.exe"), ("Revisa el 50% del pago", "opera.exe"),
              ("Subir a Netlify", "claude.exe"), ("guion_bajo literal", "claude.exe")]
    for t, app in textos:
        store._guardar_dictado(Dictado(crudo=t.lower(), final=t, app=app, audio_s=3.0,
                                       latencia_s=2.0, modelo_asr="qwen"))
    store.stop()
    settings.ruta_db = lambda: db
    h = api.historial()
    check("trae todo, del más nuevo al más viejo",
          [f["final"] for f in h["filas"]] == [t for t, _ in reversed(textos)])
    check("buscar encuentra", [f["final"] for f in api.historial(buscar="netlify")["filas"]]
          == ["Subir a Netlify"])
    check("buscar «%» es literal, no comodín",
          [f["final"] for f in api.historial(buscar="50%")["filas"]] == ["Revisa el 50% del pago"])
    # Como comodín, «a_o» encontraría «pago» y «bajo»; literal no está en ninguno.
    check("buscar «_» es literal, no comodín",
          api.historial(buscar="a_o")["filas"] == []
          and len(api.historial(buscar="n_b")["filas"]) == 1)
    check("filtrar por app", len(api.historial(app="opera.exe")["filas"]) == 1)
    p1 = api.historial(limite=2)
    p2 = api.historial(limite=2, antes_de=p1["filas"][-1]["id"])
    check("mostrar más pagina sin repetir",
          p1["hay_mas"] and not p2["hay_mas"]
          and {f["id"] for f in p1["filas"]}.isdisjoint({f["id"] for f in p2["filas"]}))
    check("las apps salen para el filtro", set(api.apps_historial()) == {"claude.exe", "opera.exe"})
    ini = api.inicio()
    check("inicio trae el último dictado", ini["ultimo"]["final"] == "guion_bajo literal")

    # --- «esta palabra salió mal» ---
    print("\n  Corregir una palabra")
    dic = tmp / "diccionario.toml"
    dic.write_text('# comentario\n[[termino]]\nescribe = "bro"\nsuena = ["Bruno"]\n'
                   'nota = "muletilla"\n\n[[abreviatura]]\ndigo = "etcétera"\nescribe = "etc."\n',
                   encoding="utf-8")
    dictionary.ruta = lambda: dic
    r = api.corregir_palabra("Bruna", "bro")
    t = dictionary.entradas_editables(dic)["terminos"]
    check("se añade a un término que ya existe", r.get("ok") and not r["nuevo"]
          and t[0]["suena"] == ["Bruno", "Bruna"], json.dumps(r, ensure_ascii=False))
    check("sin perder la nota ni la abreviatura",
          t[0]["nota"] == "muletilla" and "etcétera" in dic.read_text("utf-8")
          and "# comentario" in dic.read_text("utf-8"))
    r = api.corregir_palabra("Claudio", "Claude")
    check("si no existe, se crea", r.get("nuevo")
          and dictionary.entradas_editables(dic)["terminos"][-1]["suena"] == ["Claudio"])
    check("repetirla no la duplica", api.corregir_palabra("bruna", "BRO").get("ya_estaba"))
    check("dos palabras iguales se rechazan", "error" in api.corregir_palabra("bro", "Bro"))
    check("vacío se rechaza", "error" in api.corregir_palabra("", "bro"))
    check("una frase larga se rechaza", "error" in api.corregir_palabra("x" * 80, "bro"))

    print()
    if failures:
        print(f"  {len(failures)} fallas: {failures}\n")
        return 1
    print("  Todo en orden.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
