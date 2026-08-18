"""Punto de entrada del ejecutable.

PyInstaller necesita un script suelto, no un `python -m dilo`. Este archivo
existe solo para eso y para una cosa más: recoger cualquier excepción que se
escape.

Sin la red de abajo, un fallo al arrancar mata el .exe sin dejar nada. No hay
consola donde mirar —Dilo vive en la bandeja— así que stderr va al vacío y el
usuario ve exactamente esto: un doble clic que no hace nada. Pasó en la primera
compilación y costó más encontrarlo que arreglarlo.
"""

import multiprocessing
import sys


def _registrar_desastre(exc: BaseException) -> None:
    """Deja el traceback donde se pueda leer, pase lo que pase.

    Se escribe a mano y no con el módulo de registro del proyecto porque el
    fallo puede ser justamente que ese módulo no cargue.
    """
    import datetime
    import os
    import traceback
    texto = "".join(traceback.format_exception(exc))
    try:
        base = os.environ.get("APPDATA")
        destino = os.path.join(base, "Dilo") if base else os.getcwd()
        os.makedirs(destino, exist_ok=True)
        with open(os.path.join(destino, "dilo-error.log"), "a",
                  encoding="utf-8") as fh:
            fh.write(f"\n===== {datetime.datetime.now():%Y-%m-%d %H:%M:%S} =====\n")
            fh.write(texto)
    except Exception:
        pass
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(
            None,
            f"Dilo no pudo arrancar.\n\n{texto[-900:]}\n\n"
            "El detalle está en %APPDATA%\\Dilo\\dilo-error.log",
            "Dilo", 0x10)
    except Exception:
        pass


if __name__ == "__main__":
    # Sin esto, cada hilo que arranque un proceso hijo vuelve a ejecutar el
    # .exe entero: la aplicación se abre en bucle hasta quedarse sin memoria.
    multiprocessing.freeze_support()
    try:
        from dilo.__main__ import main
        sys.exit(main())
    except SystemExit:
        raise
    except BaseException as exc:      # noqa: BLE001 - es la red de seguridad
        _registrar_desastre(exc)
        sys.exit(1)
