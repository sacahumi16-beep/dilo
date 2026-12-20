"""La capa de macOS de Dilo.

Lo mismo que en Windows hacen `winapi.py`, `hotkeys.py`, `output/` y
`media.py`, pero con las piezas de Apple, vía PyObjC:

  * `sistema.py`  — app activa, portapapeles, teclas sintéticas, permisos,
                    una sola instancia, abrir archivos.
  * `teclado.py`  — el atajo: un event tap de Core Graphics, por eventos.
  * `orbe.py`     — el orbe: un NSPanel que no roba el foco.
  * `barra.py`    — el icono de la barra de menú y los avisos.
  * `medios.py`   — pausar Spotify y Música mientras dictas.
  * `sonidos.py`  — los pitidos.
  * `app.py`      — el bucle de AppKit en el hilo principal.

Nada de aquí se importa en Windows: `__main__` elige una capa u otra según
`plataforma.ES_MAC`.
"""
