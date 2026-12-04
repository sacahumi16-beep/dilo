# Estado del proyecto

> Última sesión: 2026-12-04 (centro de control). Antes: 2026-08-17. **Proyecto completo.** 14/14 pruebas en orden.

## Qué hace

```
Ctrl-der (mantener)   → dictar
Ctrl-der + Espacio    → manos libres (cada frase se pega al hacer pausa)
Esc mientras graba    → cancelar
Alt + Shift + V       → pegar otra vez el último dictado
```

```
micrófono WASAPI (35 ms) → qwen3-asr-1.7b → pulido gpt-oss-120b → inyección
```

~2 s de punta a punta. **Menos de $1/mes** frente a los $15 de Wispr Flow.

| Función | Dónde |
|---|---|
| Push-to-talk y manos libres con VAD | `audio/vad.py`, `__main__.py` |
| Pulido con LLM (muletillas, puntuación, tono por app) | `format/` |
| Diccionario personal y snippets | `learn/dictionary.py`, `diccionario.toml` |
| Command Mode («hazlo más corto») | `format/commands.py` |
| Correcciones aprendidas | `learn/corrections.py` |
| Fichas de estilo por aplicación | `learn/style.py` |
| Historial, gasto | `store/db.py`, `tools/costo.py` |
| Dictados fallidos en disco, reintento | `store/fallidos.py`, `recuperar.py` |
| Centro de control (ventana) | `ui/app.html`, `ui/settings.py` · vista previa: `tools/ui_preview.py` |
| Saldo, llave y ahorro | `cuenta.py` |
| Orbe multi-monitor, pausa de música | `output/overlay.py`, `media.py` |

El acceso directo `Dilo.lnk` del escritorio abre el centro de control y arranca el dictado si no estaba corriendo (`ui/settings.py`, `arrancar_dilo_si_falta`). Cerrar la ventana no lo detiene.

Lanzadores por doble clic: `Dilo.bat`, `Editar diccionario.bat`,
`Ver gasto.bat`, `Ver registro.bat`, `Diagnostico.bat`,
`Diagnostico teclas por app.bat`, `Probar inyeccion.bat`,
`Probar orbe monitores.bat`.

---

## Decisiones y por qué

Para no volver a discutirlas.

| Decisión | Motivo |
|---|---|
| `qwen3-asr-1.7b`, **no Whisper** | Whisper traduce en vez de transcribir cuando el idioma no es obvio. Falló 3 de 3 con voz real |
| **WASAPI**, no MME | MME entrega audio pero no abre el dispositivo: el LED del micrófono no cambia. Se ve idéntico a una app rota |
| Atajo `rctrl` | Ninguna app lo usa solo, y al ser modificador no hay que suprimirlo. **`ctrl+alt` está prohibido**: en teclado español AltGr lo genera |
| Micrófono **bajo demanda** | Es lo que se espera ver (LED, indicador). Sigue abierto 8 s tras dictar para conservar el pre-roll |
| El orbe sigue al **cursor** | La ventana activa engaña: dictando hacia una terminal en otra pantalla, el orbe salía donde no estabas mirando |
| VAD por **energía**, no Silero | onnxruntime son 45 MB y una DLL nativa en proceso, en un programa cuyo modo de fallo ha sido «funcionó un rato y después nada». Silero compraría costuras más bonitas, no corrección |
| Diccionario en **TOML**, no interfaz | El proyecto se usa a base de doble clic; el Bloc de notas es más rápido que cualquier ventana, y permite comentarios |
| El pulido **falla hacia el crudo** | Un texto sin pulir es un inconveniente; uno perdido es grave, porque ya hablaste |
| Command Mode reescribe **antes** de borrar | Borrar primero y descubrir después que no hay reemplazo deja a la persona sin su párrafo |
| **Solo se guarda el audio de lo que falla**, 7 días | Antes no se guardaba nada y un fallo en memoria se perdía con un reinicio: el 2/12 se perdieron 16 dictados. Lo que se transcribe bien sigue sin tocar el disco (`store/fallidos.py`) |
| La ventana es el **centro de control** | Inicio, Historial, Fallidos, Diccionario, Estadísticas, Ajustes y Mi cuenta. Sigue en su propio proceso y sin abrir puertos. Reglas en `docs/04-reglas-diseno.md` |
| Pegar de nuevo con **Alt+Shift+V** | `RegisterHotKey` en su propio hilo, aparte del hook del dictado. Espera a que sueltes Alt y Shift antes de pegar: si no, la app recibiría Ctrl+Alt+Shift+V |
| Aviso de **saldo bajo** en la bandeja | Quedarse sin saldo causó 12 fallos del 2/12 y solo se notaba al fallar. Se revisa cada 30 min y avisa por debajo de US$3 |

### Invariantes que no se pueden romper

1. **Nunca perder texto dictado.** Si algo falla, se inyecta el crudo.
2. **Nunca traducir.** El usuario mezcla español e inglés en la misma frase.
3. **Nada bloquea** el bucle de eventos ni el callback del hook (~300 ms antes de que Windows lo desinstale).
4. `lead_ms + tail_ms < silence_ms`, o los segmentos se solapan y se duplican palabras. Se valida al construir.

---

## Lo que queda fuera, a propósito

**Contexto de pantalla** (leer el campo enfocado por UI Automation). Mandaría
el contenido de lo que tienes en pantalla a un tercero. Encenderlo por defecto
sin decidirlo explícitamente no parece bien, y UI Automation puede tardar
cientos de ms, que chocan con el invariante 3. Las fichas de estilo cubren buena
parte del beneficio sin ese coste.

**El síntoma «solo funciona con la ventana al frente»** nunca se reprodujo con
evidencia. Se descartaron con datos la detección de teclas (el diagnóstico por
aplicación mostró la tecla llegando en claude.exe, WhatsApp y Antigravity) y la
inyección (el log muestra `inyectado en Antigravity`, `inyectado en claude`).
Ahora el registro late cada minuto, así que si vuelve a pasar el log dirá si el
proceso estaba vivo y si el polling iba a ritmo:

```
latido · vivo · 242 sondeos (97% de lo esperado) · 0 acordes · 0 dictados
```

---

## Trampas ya pisadas (no repetir)

- **Un test que verifica dónde se *crea* una ventana no prueba que se *mueva*.**
  Pasó en verde dos veces mientras el orbe estaba clavado en un monitor. Y
  moverla a mano tampoco vale: hay que mover el cursor, que es el gesto real.
- **`try_pause_async()` confirma que el comando salió, no que se aplicó.**
  Spotify tarda 100–300 ms; fiarse del estado dejaba la música muda para siempre.
- **Los índices de dispositivo de PortAudio se reordenan.** Hay que probar
  candidatos hasta que uno abra, no guardar un índice.
- **Llamar `build_user_message()` por posición** es una bomba: tiene seis
  parámetros y meter uno en medio rompe el pulido en silencio. Va por nombre.
- **Las pruebas que inyectan teclas se contaminan entre sí.** `run_all.py` deja
  pausas y limpia modificadores atascados.
- **No lanzar pruebas contra el Bloc de notas del usuario**: puede tener
  documentos sin guardar.
- **Un diccionario que contamina el texto es peor que no tener diccionario.**
  Por eso el minado de correcciones descarta muletillas, tildes, mayúsculas y
  reescrituras de ideas: solo aprende lo que parece un término mal oído.
