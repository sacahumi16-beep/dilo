# Dilo

Dictado por voz para Windows (Python 3.14, ASR y pulido vía OpenRouter).

- Nota canónica en la bóveda: `C:\Users\usaah\Documents\Sistema_Central\Sistema_Central\Trabajo\Dilo\Dilo_Index.md`
- Estado y decisiones técnicas: `docs/03-estado.md`. Arquitectura: `docs/02-arquitectura.md`.
- **Antes de tocar la interfaz** (`src/dilo/ui/`), lee `docs/04-reglas-diseno.md`: una sola escala de botones, contenedores que no se desbordan, nada de controles nativos y no nombrar competidores.
- Dilo suele estar corriendo mientras se trabaja aquí (`pythonw -m dilo`): los cambios de código no se aplican hasta reiniciarlo. `diccionario.toml` sí se recarga en caliente.
- No correr `tests/run_all.py` completo con el equipo en uso: varias pruebas pulsan teclas y abren el micrófono.
- Para revisar la ventana en el navegador con los datos reales: `.venv\Scripts\python.exe tools\ui_preview.py` (puerto 8765; en `.claude/launch.json` es «ventana»). Sus botones hacen cosas reales: portapapeles, diccionario y saldo.
