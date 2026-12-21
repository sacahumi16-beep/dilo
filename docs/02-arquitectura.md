# Arquitectura propuesta

Nombre de trabajo: **Dilo** (local). Objetivo: paridad de features con Wispr Flow en
Windows 11, español + inglés, a ~$1–3/mes de uso real vía OpenRouter.

---

## 1. Pipeline

```
 [Ctrl+Win abajo]
        │
        ├─► captura de contexto (app activa, título, campo enfocado, selección)   ─┐
        │                                                                          │
        ▼                                                                          │
   captura de audio  ──►  VAD (Silero)  ──►  buffer + pre-roll 300 ms              │
        │                                                                          │
 [Ctrl+Win arriba]                                                                 │
        │                                                                          │
        ▼                                                                          │
   encode (FLAC/WAV 16 kHz mono)                                                   │
        │                                                                          │
        ▼                                                                          │
   ETAPA 1 — ASR  (OpenRouter /audio/transcriptions)                               │
        │  transcript crudo                                                        │
        ▼                                                                          │
   ETAPA 2 — FORMATTER LLM  ◄────────────────────────────────────────────────────┘
        │   inputs: transcript + contexto de pantalla + diccionario
        │           + style card de esa app + snippets + últimos N dictados
        │  (streaming, se muestra en el overlay conforme llega)
        ▼
   INYECCIÓN  (clipboard + Ctrl+V, con restore; fallback SendInput Unicode)
        │
        ▼
   LOG  → SQLite: audio hash, transcript crudo, salida final, app, costo real
                  (usage.cost de OpenRouter)  →  alimenta el aprendizaje
```

**Por qué dos etapas y no una:** la ruta de un solo hop (`/chat/completions` con
`input_audio` sobre Gemini Flash) es más rápida y permite hotwords a nivel ASR, pero tiene
peor WER en audio difícil. Diseño: **las dos rutas detrás de la misma interfaz
`Transcriber`**, seleccionables por config, y las medimos con el set golden (§6).

---

## 2. Stack

**Python 3.12 + Win32 nativo por `ctypes`/`pywin32`.**

Razón: la latencia aquí es 95% de red, no de lenguaje. Python nos deja iterar rápido en la
parte que sí importa (prompts, aprendizaje, contexto). Los módulos quedan con fronteras
limpias por si algún día se reescribe el core en Rust/Tauri (como Handy).

| Área | Librería |
|---|---|
| Audio | `sounddevice` (PortAudio), 16 kHz mono int16 |
| VAD | `silero-vad` vía `onnxruntime` (~2 MB, <5 ms/frame) |
| Hotkeys | `SetWindowsHookEx(WH_KEYBOARD_LL)` por `ctypes` |
| Contexto | `uiautomation` / `comtypes` (UI Automation) + `GetForegroundWindow` |
| Inyección | `win32clipboard` + `SendInput` |
| HTTP | `httpx` async (HTTP/2, conexión persistente a OpenRouter) |
| Overlay | ventana `WS_EX_LAYERED\|WS_EX_TRANSPARENT\|WS_EX_TOPMOST\|WS_EX_NOACTIVATE` |
| Tray/UI settings | `pystray` v1, `PySide6` si crece |
| Storage | SQLite (`sqlite3` stdlib) |

---

## 3. Los tres puntos frágiles de Windows (leer antes de codear)

### 3.1 El hotkey `Ctrl+Win`

`RegisterHotKey` **no sirve**: no distingue hold/release y no captura el chord Win-only.
Hay que usar un hook de bajo nivel (`WH_KEYBOARD_LL`).

Problemas conocidos y mitigación:

- **Al soltar Win, Windows puede abrir el menú Inicio.** Windows abre Inicio si el `keyup`
  de Win llega sin que ninguna otra tecla se haya presionado en el intervalo. Con Ctrl
  abajo normalmente no dispara, pero no es garantía. Mitigación estándar: mientras nuestro
  chord esté activo, inyectar un `keydown/keyup` de un scancode inocuo para "ensuciar" el
  estado, y/o consumir el evento devolviendo `1` del hook.
- **`Win+Space` es cambio de layout de teclado.** `Ctrl+Win+Space` no colisiona, pero hay
  que **consumir** el evento para que no se filtre a la shell.
- **`Ctrl+Win+←/→/D/F4` son escritorios virtuales.** No usarlos como bindings.
- **UIPI**: un proceso no elevado no puede inyectar teclas en una ventana elevada. Si
  queremos dictar en apps admin, la nuestra debe correr elevada (y entonces el hook sigue
  funcionando para todo lo demás).
- El hook corre en el hilo de mensajes → **jamás bloquear ahí**. Solo poner eventos en una
  cola; todo lo demás en otro hilo.

**Máquina de estados:**

| Evento | Acción |
|---|---|
| `Ctrl+Win` down, sostenido >120 ms | inicia grabación (push-to-talk) |
| `Ctrl+Win` up | corta, transcribe, inyecta |
| `Ctrl+Win` tap <120 ms | ignorar (evita disparos accidentales) |
| `Ctrl+Win+Space` | toggle manos libres on/off |
| `Esc` durante grabación | abortar sin transcribir |
| Manos libres + silencio VAD >900 ms | corta el segmento, transcribe e inyecta, sigue escuchando |

### 3.2 Inyección de texto

- **Método primario: portapapeles + `Ctrl+V`.** Es instantáneo sin importar el largo del texto.
  - Guardar el clipboard anterior (`CF_UNICODETEXT` y formatos comunes), pegar, **restaurar
    con ~300 ms de retraso** — algunas apps leen el clipboard de forma asíncrona y
    restaurar de inmediato rompe el pegado.
- **Fallback: `SendInput` con `KEYEVENTF_UNICODE`** para campos que bloquean pegado
  (algunos formularios de banca, ciertos controles nativos).
- **Terminales**: Windows Terminal usa `Ctrl+Shift+V`. Necesita una tabla de excepciones por
  proceso.

### 3.3 El overlay no puede robar el foco

Si el HUD toma el foco, se pierde el cursor de destino y el pegado va al lugar equivocado.
`WS_EX_NOACTIVATE` es **obligatorio**, y nunca llamar `SetForegroundWindow`.

---

### 3.4 Los mismos tres puntos en macOS

Implementados en `src/dilo/mac/` (port del 2026-12-20; estado en
`docs/03-estado.md`, sección macOS):

- **Atajo**: un `CGEventTap` activo en su propio hilo, con su CFRunLoop. Ve
  `flagsChanged` para los modificadores (bits de lado para distinguir la
  `Option` derecha de la izquierda), se traga el Espacio del manos libres y el
  Esc que cancela, y deja pasar todo lo demás. Requiere Accesibilidad.
- **Inyección**: portapapeles marcado como transitorio + `⌘V` publicado con
  `CGEventPost`, y restauración del portapapeles si nadie lo tocó.
- **Overlay**: un `NSPanel` no activable, que ignora el ratón y se une a todos
  los espacios (incluidas las apps a pantalla completa). Lo dibuja el mismo
  `output/orbe_dibujo.py` que en Windows, al doble de resolución en Retina.

`__main__.py` elige una vez entre la capa de Windows y la de Mac con
`plataforma.ES_MAC`. Las dos exponen las mismas clases (`HotkeyListener`,
`AtajoGlobal`, `TextInjector`, `Overlay`, `Tray`, `MediaController`) con la
misma interfaz, y los eventos del atajo están en `eventos.py`.

## 4. Latencia: dónde se gana

El techo es la red. Lo que sí controlamos:

1. **Pre-roll de 300 ms.** Mantener un ring buffer con el micrófono abierto siempre. Abrir
   el device en Windows cuesta 100–300 ms → sin pre-roll se come la primera sílaba. *Este
   es el bug #1 de todos los clones caseros.*
2. **Encode rápido.** FLAC nivel 0 o WAV crudo. 30 s de 16 kHz mono = 960 KB WAV → sube en
   ~100 ms con buena conexión. No usar MP3 (encoding lento).
3. **Conexión HTTP/2 caliente.** `httpx.AsyncClient` persistente + un ping cada 60 s. Evita
   el handshake TLS (~200 ms) en cada dictado.
4. **Contexto en paralelo.** Capturar app/ventana/campo *mientras* se graba, no después.
5. **Etapa 2 en streaming** al overlay (feedback visual inmediato), pero **inyectar solo al
   final** — si se inyecta token a token y el LLM se auto-corrige, queda texto basura.
6. **Prompt caching.** El system prompt + diccionario son estáticos → cachearlos en OpenRouter
   baja costo y TTFT.
7. **Manos libres: segmentar por VAD.** Enviar cada frase al detectar silencio, no esperar
   al final. El texto va apareciendo mientras se sigue hablando.

Objetivo realista: **~1.2–1.8 s** desde soltar la tecla hasta ver el texto. Comparable a
Wispr Flow real (~1.8 s).

---

## 5. Aprendizaje y diccionario (donde le ganamos)

Tres capas, de más simple a más lista:

### Capa 1 — Diccionario explícito
Tabla `terms(term, aliases[], scope, weight, enabled)`.
- `aliases` = "cómo suena mal" (ej. `Etxeberria` ← `echeberria`, `echeverria`).
- `scope` = global o por app.
- Se inyecta en el prompt del formatter **siempre**, y en el system prompt del ASR **si**
  usamos la ruta `/chat/completions` (Qwen3-ASR y Gemini soportan context biasing).
- Límite: el biasing "inclina probabilidades, no obliga". Con >100 términos empieza a
  diluirse → seleccionar los top-K relevantes por app/contexto, no mandar todo.

### Capa 2 — Correcciones aprendidas
Tabla `corrections(heard, correct, app, count, last_seen)`.
- **Fuente A (lo que corriges a mano, `learn/ediciones.py`, solo Mac por ahora):** al
  pegar, se toma una foto del campo con foco (Accesibilidad, `mac/campo.py`) y se ubica
  lo pegado. Durante 2 min se relee (cada 0,25 s los primeros 20 s; al enviar un chat se cierra en el acto). Se compara con la última
  versión vista quieta (dos lecturas iguales), para que al enviar un chat no cuente una
  palabra a medio escribir. Solo valen cambios dentro de lo dictado, 1 a 1 (o 2–3 → 1,
  «open rauter» → «OpenRouter»), con parecido ≥ 0,5. Se descartan tildes, flexiones,
  muletillas, palabras comunes (`_COMUNES`) y reescrituras (> 40 % tocado o > 5 pares).
  Mayúsculas solo si son de término (GitHub, JSON, o un nombre a mitad de frase). Pasan
  al diccionario con **2** correcciones a mano, sumando entre apps (columna `manuales`).
  En apps de Electron (Claude, Slack, VS Code) se enciende `AXManualAccessibility` en la
  app donde se pegó, y se apaga al salir. Nunca lee campos de contraseña ni terminales;
  el texto del campo no se guarda, solo los pares. En Windows falta el lector (UI Automation).
  También existe `corrections.diff_manual`, para una corrección explícita desde la ventana.
- **Fuente B (automática):** diff entre transcript crudo (etapa 1) y salida final (etapa 2).
  Cuando el formatter arregla el mismo término 3+ veces, se promueve a la Capa 1 sola.
- Los pares con `count >= 3` se inyectan como reglas duras en el prompt.

### Capa 3 — Style cards
Tabla `style_cards(app, card_text, n_samples, updated_at)`.
- Cada 25 dictados en una app, un LLM barato (`gpt-oss-20b`) resume: *"En Slack este usuario
  escribe corto, sin saludo, usa 'oye' para abrir, mezcla términos técnicos en inglés, no usa
  emoji, tutea."*
- Esa tarjeta (~120 tokens) va en el prompt del formatter para esa app.
- Esto es la versión personal —y más precisa— del fine-tune global de Wispr Flow.
  Ellos promedian millones de usuarios; nosotros modelamos uno solo.

### Snippets y Command Mode
- `snippets(trigger, expansion)` → resueltos en el formatter, no por regex (así "mi correo"
  funciona aunque se diga "pon mi correo ahí").
- Command Mode: si el transcript empieza con un verbo imperativo de edición
  ("hazlo más corto", "ponlo en viñetas", "tradúcelo al inglés"), el formatter recibe el
  **último bloque dictado** como material y lo reescribe en vez de transcribir.

---

## 6. Evaluación: cómo elegimos el modelo (no a ojo)

Antes de fijar el ASR, un harness pequeño en `tests/golden/`:

- **30 clips propios**, grabados con tu voz y tu micrófono:
  10 español puro · 10 inglés puro · 10 spanglish técnico (el caso duro).
  Incluir 3 con ruido de fondo y 3 con auto-corrección hablada.
- Transcript de referencia escrito a mano.
- Métricas: **WER**, latencia p50/p95, **costo real leído de `usage.cost`**, y un score
  cualitativo de la salida final (¿quedó listo para enviar sin editar?).
- Candidatos a medir: `qwen/qwen3-asr-1.7b`, `openai/whisper-large-v3-turbo`,
  `openai/gpt-transcribe`, `mistralai/voxtral-mini-transcribe`, `deepgram/nova-3`,
  y la ruta de un hop `google/gemini-3.7-flash`.

**Esto además resuelve la ambigüedad de unidades de precio de OpenRouter** (ver
investigación §4.2): la primera llamada real nos dice el costo exacto.

---

## 7. Costo estimado

Costo del ASR **medido con llamadas reales** (2026-08-14). El del formatter es
estimado: utterance promedio 25 s, prompt ~785 tok in / ~90 tok out.

| Perfil | ASR | $/h ASR (medido) | Formatter | **5 h audio/mes** | **15 h audio/mes** |
|---|---|---|---|---|---|
| Económico | `qwen3-asr-0.6b` | $0.012 | `gpt-oss-20b` (Groq) | **$0.12** | **$0.37** |
| **Elegido** ⭐ | `qwen3-asr-1.7b` | $0.027 | `gpt-oss-120b` (Groq) | **$0.26** | **$0.78** |
| Premium | `openai/gpt-transcribe` | $0.278 | `gpt-oss-120b` (Cerebras) | **$1.64** | **$4.91** |

`whisper-large-v3-turbo` era el candidato del perfil económico hasta que las pruebas
con voz real lo descalificaron por traducir en vez de transcribir
(ver investigación §4.2.3). Se reemplazó por `qwen3-asr-0.6b`, que cuesta lo mismo.

**Decisión: `qwen/qwen3-asr-1.7b` como principal, `openai/gpt-transcribe` como
fallback.** El 1.7b es el punto seguro; el 0.6b igualó su calidad en los clips
probados a menos de la mitad del precio, y vale la pena medirlo contra audio
difícil (ruido, spanglish dentro de una misma frase) antes de bajarse a él.

Referencia: 5 h de audio/mes ≈ **45.000 palabras/mes** ≈ 5× el tope gratis de Wispr Flow.
15 h/mes ≈ 135.000 palabras.

**Incluso el perfil premium cuesta 3× menos que los $15/mes.** El balanceado, ~50× menos.

---

## 8. Estructura del repo

```
voice-to-text-model/
├─ docs/
│  ├─ 01-investigacion.md
│  └─ 02-arquitectura.md
├─ src/dilo/
│  ├─ __main__.py
│  ├─ config.py             # TOML + validación
│  ├─ hotkeys.py            # WH_KEYBOARD_LL + máquina de estados
│  ├─ audio/
│  │  ├─ capture.py         # ring buffer + pre-roll
│  │  ├─ vad.py             # Silero
│  │  └─ encode.py
│  ├─ asr/
│  │  ├─ base.py            # interfaz Transcriber
│  │  ├─ openrouter_stt.py  # /audio/transcriptions  (2 hops)
│  │  └─ openrouter_chat.py # /chat/completions + input_audio  (1 hop)
│  ├─ format/
│  │  ├─ pipeline.py
│  │  ├─ prompts.py
│  │  └─ commands.py        # Command Mode
│  ├─ context/
│  │  ├─ window.py          # proceso + título de la ventana activa
│  │  └─ uia.py             # campo enfocado / selección
│  ├─ learn/
│  │  ├─ dictionary.py
│  │  ├─ corrections.py
│  │  └─ style.py
│  ├─ output/
│  │  ├─ inject.py          # clipboard+Ctrl+V, fallback SendInput
│  │  └─ overlay.py         # HUD sin foco
│  ├─ store/db.py           # SQLite + migraciones
│  ├─ telemetry/cost.py     # acumulado de usage.cost
│  ├─ plataforma.py         # ES_MAC / ES_WINDOWS
│  ├─ eventos.py            # eventos del atajo, comunes a los dos sistemas
│  └─ mac/                  # capa de macOS: teclado, inyectar, orbe, barra,
│                           #   medios, sonidos, sistema, app (bucle AppKit)
├─ tests/
│  ├─ golden/               # clips + referencias + harness de eval
│  └─ unit/
├─ config.example.toml
└─ pyproject.toml
```

---

## 9. Plan por fases

| Fase | Entrega | Criterio de "listo" |
|---|---|---|
| **0** | Harness de evaluación + 30 clips golden | Tabla WER/latencia/costo real de 6 modelos |
| **1** | Núcleo funcional: hotkey → grabar → ASR → inyectar | `Ctrl+Win` funciona en Chrome, VS Code, Slack, Word |
| **2** | Etapa formatter + overlay + streaming | Salida lista para enviar sin editar; ES/EN sin traducir |
| **3** | Manos libres + segmentación VAD | `Ctrl+Win+Space`, texto aparece mientras hablas |
| **4** | Diccionario + snippets + Command Mode | Términos propios correctos; "hazlo más corto" funciona |
| **5** | Contexto de pantalla + style cards | El tono cambia solo entre Slack y Gmail |
| **6** | Correcciones aprendidas + panel de costo | WER percibido baja con el uso; ves el gasto del mes |
| **7** (opcional) | Empaquetado, autostart, settings UI, open source | Instalable por alguien que no seas tú |

---

## 10. Riesgos abiertos

| Riesgo | Impacto | Mitigación |
|---|---|---|
| El chord `Ctrl+Win` abre el menú Inicio | Alto, molesto | Consumir el evento en el hook + inyectar scancode inocuo. Binding alterno configurable desde el día 1 |
| ~~Unidades de precio de OpenRouter ambiguas~~ | ~~Medio~~ | ✅ **Resuelto** (2026-08-14) leyendo `usage.cost` con llamadas reales. Ver investigación §4.2.1 |
| Los modelos que cobran por minuto redondean hacia arriba | Bajo | En dictado las utterances son cortas (5–30 s), así que redondear encarece proporcionalmente más. Preferir modelos que cobran por segundo |
| Sin streaming en `/audio/transcriptions` | Medio (latencia) | Segmentación por VAD en manos libres; streaming en la etapa 2 |
| ~~Rate limits / caída de OpenRouter~~ | ~~Medio~~ | ✅ **Implementado**: `openrouter.fallback_model`. Se activó en producción durante las pruebas (3 stalls observados en una sola sesión) |
| ~~Alucinación / traducción de Whisper~~ | ~~Medio~~ | ✅ **Resuelto descartando Whisper.** Ver investigación §4.2.3 |
| Alucinación en silencio (cualquier modelo) | Medio | Filtro RMS a −55 dBFS antes de enviar; VAD en fase 3 |
| Inyección falla en apps elevadas | Bajo | Correr elevado si hace falta |
| Fugas de latencia por antivirus en el hook | Bajo | Nunca bloquear en el hook; solo encolar |
