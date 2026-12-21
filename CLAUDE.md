# Dilo

Dictado por voz para Windows y macOS (Python 3.14, ASR y pulido vía OpenRouter).

- Nota canónica en la bóveda: `Trabajo/Dilo/Dilo_Index.md`.
  En Mac: `~/Desktop/sistema_central_v2/Trabajo/Dilo/Dilo_Index.md`.
  En Windows: `C:\Users\usaah\Documents\Sistema_Central\Sistema_Central\Trabajo\Dilo\Dilo_Index.md`.
- Estado y decisiones técnicas: `docs/03-estado.md`. Arquitectura: `docs/02-arquitectura.md`.
- **Antes de tocar la interfaz** (`src/dilo/ui/`), lee `docs/04-reglas-diseno.md`: una sola escala de botones, contenedores que no se desbordan, nada de controles nativos y no nombrar competidores.
- Dilo suele estar corriendo mientras se trabaja aquí (`pythonw -m dilo`): los cambios de código no se aplican hasta reiniciarlo. `diccionario.toml` y los ajustes de la ventana en `config.toml` (tecla, micrófono, pausa, orbe, música, modo comando, aprender de tus correcciones) sí se recargan en caliente; el resto de `config.toml`, al reiniciar.
- No correr `tests/run_all.py` completo con el equipo en uso: varias pruebas pulsan teclas y abren el micrófono.
- **En Mac**: Dilo corre como `~/Applications/Dilo.app`, un lanzador
  (`empaquetar/mac/`) que carga el código del repo con `.venv`. **Se reinicia
  solo** cuando cambia un `.py` de `src/dilo` (`recarga.py`): espera 4 s sin
  cambios, comprueba en otro proceso que el código carga y espera a que no haya
  un dictado en curso. Si no carga, sigue con el de antes y lo anota en
  `dilo.log` («recarga: …»). Así que guardar a medias un cambio de varios
  archivos puede reiniciarlo con la mitad: termina el cambio de un tirón.
  No reconstruyas la app salvo que cambie `dilo.c`, `Info.plist` o el icono:
  cambia su firma y macOS vuelve a pedir los permisos.
- **En Mac, nunca abras el micrófono ni publiques teclas desde la shell del
  agente**: los permisos se le atribuyen a la terminal o a Claude, no a Dilo. Las
  pruebas en vivo las hace el usuario con Dilo.app y se leen en `dilo.log`.
  `tests/run_all.py` elige solo las pruebas de cada sistema.
- Para revisar la ventana en el navegador con los datos reales: `.venv\Scripts\python.exe tools\ui_preview.py` (puerto 8765; en `.claude/launch.json` es «ventana»). Sus botones hacen cosas reales: portapapeles, diccionario y saldo.
