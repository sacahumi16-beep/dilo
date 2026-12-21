"""Corre toda la suite.

Deja una pausa entre pruebas a propósito, por dos motivos reales:
  * varias abren el micrófono, y Windows tarda un momento en liberar el
    dispositivo cuando el proceso termina;
  * varias inyectan teclas, y un modificador puede quedar "abajo" en el estado
    del teclado justo cuando arranca la siguiente.

Sin la pausa, la prueba siguiente falla por algo que no le corresponde y parece
un bug del producto cuando es un artefacto del orden de ejecución.
"""

import os
import subprocess
import sys
import time
from pathlib import Path

# (archivo, descripción, necesita pausa después)
TESTS = [
    ("test_hotkeys.py", "máquina de estados del atajo", False),
    ("test_vad.py", "VAD y segmentación por silencios", False),
    ("test_trozos.py", "transcribir por trozos mientras se habla", False),
    ("test_hook_live.py", "hook y polling con teclas reales", True),
    ("test_rctrl_live.py", "atajo Ctrl derecho", True),
    ("test_capture_wasapi.py", "micrófono por WASAPI", True),
    ("test_capture_stress.py", "carrera abrir/cerrar el micrófono", True),
    ("test_asr_fallback.py", "reintento y fallback del ASR", False),
    ("test_asr_hedge.py", "el respaldo no espera al principal", False),
    ("test_cjk.py", "muletillas en chino fuera del texto", False),
    ("test_diccionario_ui.py", "guardar desde la ventana no borra notas ni abreviaturas", False),
    ("test_centro_control.py", "fallidos en disco, historial, corrección y cuenta", False),
    ("test_ajustes_en_caliente.py", "la ventana cambia ajustes sin reiniciar Dilo", False),
    ("test_gate.py", "filtro de pulido innecesario", False),
    ("test_literales.py", "abreviaturas locales sin red", False),
    ("test_fechas.py", "fechas en palabras a cifras", False),
    ("test_formatter.py", "etapa de pulido con LLM", False),
    ("test_guardarrail.py", "el pulido no puede borrar palabras", False),
    ("test_dictionary.py", "diccionario personal y snippets", False),
    ("test_learning.py", "correcciones aprendidas", False),
    ("test_ediciones.py", "aprender de lo que corriges a mano (campo simulado)", False),
    ("test_commands.py", "Command Mode", False),
    ("test_ui.py", "ventana de ajustes y puente con Python", True),
    ("test_media.py", "pausar y reanudar la reproducción", True),
    ("test_overlay_monitors.py", "el orbe sigue al cursor", False),
    ("test_app_e2e.py", "app completa extremo a extremo", True),
]

# Las que prueban piezas de Windows (hook, WASAPI, SMTC, el orbe Win32). En Mac
# se cambian por su equivalente; el resto de la suite es la misma.
SOLO_WINDOWS = {
    "test_hotkeys.py", "test_hook_live.py", "test_rctrl_live.py",
    "test_capture_wasapi.py", "test_media.py", "test_overlay_monitors.py",
    "test_app_e2e.py",
}
SOLO_MAC = [
    ("test_teclado_mac.py", "atajo de macOS (event tap, simulado)", False),
    ("test_avisos_mac.py", "avisos del sistema al frente (pegado simulado)", False),
    ("test_medios_mac.py", "pausar la música sin dejarla parada (Spotify falso)", False),
]
if sys.platform == "darwin":
    TESTS = SOLO_MAC + [t for t in TESTS if t[0] not in SOLO_WINDOWS]


def main() -> int:
    here = Path(__file__).parent
    failed = []
    for name, desc, uses_audio in TESTS:
        print(f"\n{'=' * 64}\n  {name} — {desc}\n{'=' * 64}")
        # PYTHONIOENCODING: sin esto, al correr por una tuberia Python usa
        # cp1252 y cualquier caracter fuera de latin-1 (─, ●, →, ✓) revienta
        # la prueba con UnicodeEncodeError. Pasaban en consola y fallaban aqui.
        entorno = dict(os.environ, PYTHONIOENCODING="utf-8")
        proc = subprocess.run([sys.executable, str(here / name)], env=entorno)
        if proc.returncode != 0:
            failed.append(name)
        if uses_audio:
            time.sleep(2.0)  # que el sistema suelte el micrófono

    print(f"\n{'=' * 64}")
    if failed:
        print(f"  {len(failed)} de {len(TESTS)} con fallas: {', '.join(failed)}")
    else:
        print(f"  {len(TESTS)}/{len(TESTS)} en orden.")
    print("=" * 64 + "\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())


