# Investigación: Wispr Flow y la competencia

> Fecha: 2026-08-14. Todo lo marcado como **[inferido]** no está documentado públicamente
> por el vendor; es deducción a partir de sus subprocesadores, casos de estudio de sus
> proveedores de infra, y comportamiento observable.

---

## 1. Qué es Wispr Flow realmente

No es "un wrapper de Whisper". A pesar del nombre, **Wispr Flow no usa Whisper como motor
principal**. Es un **pipeline de dos etapas** donde el valor real no está en el ASR sino en
la segunda etapa:

```
audio → [ASR] → transcript crudo → [LLM afinado] → texto pulido → inyección en la app activa
```

La etapa 2 es la que la gente paga. Es la que:
- quita muletillas ("eh", "o sea", "este...")
- resuelve auto-correcciones habladas ("mándale el martes... no, perdón, el miércoles" → "mándale el miércoles")
- pone puntuación, mayúsculas, párrafos
- **adapta el tono al app activo** (Slack informal vs. Gmail formal vs. un IDE)
- aplica el diccionario del usuario y los snippets

### 1.1 Stack confirmado

De su lista de subprocesadores y del caso de estudio publicado por Baseten:

| Capa | Proveedor | Detalle |
|---|---|---|
| ASR | **Baseten** (modelos propios) | El audio aterriza en Baseten para transcripción |
| Post-proceso | **Llama afinado** en Baseten | Fine-tune propio, servido con **TensorRT-LLM Engine Builder** |
| Orquestación | **Baseten Chains** | Pipeline multi-paso (ASR → LLM) dentro de la misma región |
| LLMs auxiliares | **OpenAI, Anthropic, Cerebras** | Para funciones adicionales / fallback |
| Infra | **AWS us-east-1** | |
| Auth | Supabase · Pagos: Stripe + RevenueCat · Telemetría: PostHog · Errores: Sentry | |

### 1.2 Números de latencia (públicos, de Baseten)

- **&lt;700 ms end-to-end p99** para todo el pipeline (objetivo de ingeniería).
- **100+ tokens en &lt;250 ms** en el Llama afinado.
- Optimizan **p99, no p50** — porque en dictado un solo hipo de 3 s arruina la experiencia.

Nota: pruebas independientes de terceros midieron **~1,805 ms promedio** en uso real
(la mayoría round-trip de red). Los 700 ms de Baseten son *server-side*, no incluyen
captura, subida ni inyección. **Esto es importante para nosotros: el techo realista de
un producto cloud es 1–2 s, y ellos no lo rompen.**

### 1.3 Lo que sí es su foso (moat)

1. **Fine-tune propio de Llama** entrenado con feedback real de usuarios en los casos
   difíciles: acentos, ruido de fondo, correcciones a mitad de frase.
2. **Reentrenamiento continuo** con las ediciones que hacen los usuarios.
3. **Baseten Chains + TensorRT** — colocan ASR y LLM en la misma región/GPU pool, sin
   saltos de red entre etapas.

Los puntos 1 y 3 no los podemos replicar. El punto 2 sí, en versión personal —
y para un solo usuario es *más* efectivo que para ellos, porque el modelo aprende
de una sola voz y un solo estilo.

---

## 2. Funcionalidades de Wispr Flow (el checklist a copiar)

| Feature | Qué hace | ¿Copiable? |
|---|---|---|
| **Push-to-talk** | Mantener `Ctrl+Win`, hablar, soltar → texto se inyecta | Sí |
| **Manos libres** | `Ctrl+Win+Space` (toggle) o doble-tap | Sí |
| **Diccionario personal** | Términos propios, nombres, jerga, siglas | Sí (mejor que ellos, ver §5) |
| **Snippets** | "mi correo" → escribe tu email completo | Sí (trivial) |
| **Command Mode** | "hazlo más conciso", "ponlo en viñetas" → edita el último bloque | Sí |
| **Context Awareness** | Lee texto de la ventana activa para mejorar transcripción y tono | Sí (UI Automation en Windows) |
| **100+ idiomas** | Detección automática, code-switching | Sí (Qwen3-ASR / Whisper v3) |
| **Auto-edit** | Muletillas, auto-correcciones, puntuación | Sí (es prompt engineering) |
| **Aprendizaje del usuario** | Reentrenan con feedback | Parcial (ver §5) |
| **Modo offline** | ❌ **No existe.** Todo es cloud, requiere internet | N/A |

### 2.1 Precios (el motivo del proyecto)

| Plan | Precio | Límite |
|---|---|---|
| Basic (free) | $0 | **2.000 palabras/semana** en desktop, 1.000 en iPhone |
| Pro | **$15/mes** o $144/año (≈$12/mes) | Ilimitado + Command Mode |
| Enterprise | a medida | SSO, SOC2, HIPAA |

2.000 palabras/semana ≈ **13 minutos de habla a la semana**. De ahí la fatiga de andar
creando cuentas nuevas.

---

## 3. La competencia

| Producto | Modelo | Plataforma | Latencia | Precio | Nota |
|---|---|---|---|---|---|
| **Wispr Flow** | Cloud (ASR propio + Llama FT) | Win/Mac/iOS/Android | ~1.8 s real | $15/mes | El más completo en features |
| **Aqua Voice** | Cloud, modelo propio "Avalon" | Desktop | Más rápido que Wispr | ~$10-15/mes | **6,24% WER** promedio, 6º en HF Open ASR Leaderboard (oct-2025), 1º entre propietarios |
| **Willow Voice** | Cloud | Mac | **~200 ms** (el más rápido medido) | ~$12/mes | Peor puntuado en privacidad |
| **superwhisper** | **Local** (Whisper on-device) | Mac | Depende del modelo | Más barato + licencia lifetime | Única opción realmente offline |
| **Handy** (OSS) | Local (Whisper/Parakeet) | Win/Mac/Linux | Local | Gratis, MIT, ~20k ⭐ | Push-to-talk puro, sin capa LLM |
| **VoiceInk** (OSS) | Local | Solo Apple Silicon | Local | GPL-3 | |
| **VoiceTypr** (OSS) | Local | Win/Mac | Local | AGPL-3 | |

### 3.1 Lecturas clave de la competencia

- **Nadie publica benchmarks head-to-head.** Todos citan métricas propias. El WER real
  entre los cloud top es probablemente similar; **compiten en latencia y en la capa de
  edición**, no en el ASR.
- **Los OSS (Handy, VoiceTypr) se quedan en el paso 1.** Transcriben bien pero no tienen
  la capa LLM de pulido/contexto/tono. Por eso "se sienten peores" aunque el WER sea
  parecido. **Esa capa es exactamente lo que vamos a construir.**
- **El "sweet spot" que nadie ocupa**: cloud (calidad top) + LLM de pulido (features top)
  + pago por uso real (sin suscripción). Ahí caemos nosotros.

---

## 4. OpenRouter: qué hay disponible hoy (verificado vía API en vivo)

### 4.1 Endpoint dedicado de transcripción

```
POST https://openrouter.ai/api/v1/audio/transcriptions
```

- Body JSON con `input_audio.data` (base64) + `input_audio.format`, o `multipart/form-data`.
- Parámetros: `model`, `language` (ISO-639-1, opcional), `temperature`, `response_format`.
- Formatos: `wav, mp3, flac, m4a, ogg, webm, aac`. Máx **25 MB** (~26 min de MP3 128 kbps).
- Timeout ~60 s de procesamiento.
- **Sin markup de OpenRouter** sobre la tarifa del proveedor. `usage.cost` da el costo exacto.
- Load-balancing automático entre proveedores del mismo modelo.
- ❌ **No acepta URLs** — el audio va inline.
- ⚠️ **No hay streaming** en este endpoint, y **no expone parámetro `prompt`/hotwords.**

### 4.2 Modelos STT disponibles (live, 2026-08-14)

Descubribles solo con `GET /api/v1/models?output_modalities=transcription`
(no salen en el catálogo por defecto).

| Modelo | Precio | Unidad |
|---|---|---|
| `qwen/qwen3-asr-0.6b` | $0.000003 | /segundo |
| `nvidia/nemotron-3.5-asr-streaming-multilingual-0.6b` | $0.000003 | /segundo |
| `openai/whisper-large-v3-turbo` | $0.00000333 | /segundo |
| `qwen/qwen3-asr-1.7b` | $0.0000075 | /segundo |
| `openai/whisper-large-v3` | $0.0000075 | /segundo |
| `mistralai/voxtral-mini-3b-2507` | $0.0000167 | /segundo |
| `qwen/qwen3-asr-flash-2026-02-10` | $0.000035 | /segundo |
| `mistralai/voxtral-small-24b-2507-stt` | $0.00005 | /segundo |
| `fish-audio/transcribe-1` | $0.0001 | /segundo |
| `mistralai/voxtral-mini-transcribe` | $0.003 | /minuto |
| `deepgram/nova-3` | $0.0043 | /minuto |
| `openai/gpt-transcribe` | $0.0045 | /minuto |
| `openai/whisper-1` | $0.006 | /minuto |
| `google/chirp-3` | $0.016 | /minuto |
| `nvidia/parakeet-tdt-0.6b-v3` | $0.0015 | /minuto |
| `openai/gpt-4o-mini-transcribe` | $1.25 / $5.00 | /M tokens |
| `openai/gpt-4o-transcribe` | $2.50 / $10.00 | /M tokens |
| `x-ai/grok-stt-1.0` | $0.1 | /hora (?) |
| `microsoft/mai-transcribe-1.5` | $0.36 | /hora (?) |

> ℹ️ La API devuelve todos los precios en `pricing.prompt` **sin declarar la unidad**.
> Las unidades de arriba se **verificaron con llamadas reales** (2026-08-14, clip de
> 6.81 s) leyendo `usage.cost`. Resultado: la tabla de la colección era correcta.

### 4.2.1 Unidades confirmadas con llamadas reales

| Modelo | `usage` devuelto | Costo | Unidad deducida |
|---|---|---|---|
| `openai/whisper-large-v3-turbo` | `seconds: 6.81` | $0.0000227 | **$0.00000333/s** ✓ por segundo |
| `qwen/qwen3-asr-1.7b` | `seconds: 6.81` | $0.0000511 | **$0.0000075/s** ✓ por segundo |
| `openai/whisper-large-v3` | `seconds: 6.81` | $0.0000511 | **$0.0000075/s** ✓ por segundo |
| `deepgram/nova-3` | `seconds: 6.81` | $0.000488 | **$0.0043/min** ✓ por minuto |
| `mistralai/voxtral-mini-transcribe` | `seconds: 6` | $0.000300 | **$0.003/min** ✓ por minuto, **redondea** |
| `openai/gpt-transcribe` | `seconds: 7` | $0.000525 | **$0.0045/min** ✓ por minuto, **redondea** |

Dato operativo: los modelos que cobran por minuto **redondean los segundos hacia arriba**.
En dictado, donde cada utterance dura 5–30 s, eso encarece proporcionalmente más los
clips cortos. Los que cobran por segundo (Whisper, Qwen) no tienen ese problema.

### 4.2.2 Latencia medida (mismo clip, desde Colombia)

| Modelo | Latencia | $/hora de audio |
|---|---|---|
| `openai/gpt-transcribe` | **0.91 s** | $0.278 |
| `qwen/qwen3-asr-1.7b` | 1.16 s | $0.027 |
| `mistralai/voxtral-mini-transcribe` | 1.21 s | $0.159 |
| `openai/whisper-large-v3` | 1.46 s | $0.027 |
| `openai/whisper-large-v3-turbo` | 1.47 s | **$0.012** |
| `deepgram/nova-3` | 3.62 s | $0.258 |

Sorpresas: **gpt-transcribe es el más rápido** pese a ser el premium, y **Deepgram es
4× más lento** que el resto — probablemente sobrecarga de ruteo, porque Deepgram
directo suele ser de los más rápidos del mercado.

**Advertencia sobre estos números**: son de **un solo clip generado con TTS de Windows,
en inglés**. Audio de TTS es antinaturalmente limpio, así que esto valida la conexión y
los precios, **no la calidad de los modelos**. Para eso, ver abajo.

### 4.2.3 Pruebas con voz humana real (decisivas)

4 clips grabados con voz del usuario (micrófono real, español e inglés, 7.7–22.8 s),
2026-08-14. **Estos resultados cambiaron la elección de modelo.**

#### ❌ La familia Whisper queda descalificada

`openai/whisper-large-v3-turbo` falló en 3 de 3 apariciones, siempre por lo mismo:
**traduce en vez de transcribir.**

| Se dijo | Devolvió |
|---|---|
| «Hola, esto es una prueba de cómo quiero que funcione…» | «**Thank you.** Hola, esto es una prueba de cómo quiero que… **I'm using some very interesting models, but let's see. What's up, Thea?**» |
| «This is a test. I'm trying to record audio while speaking in English…» | «**Este es un test, estoy tratando de grabar audio mientras hablando en inglés…**» |
| (clip de 22.8 s en español) | Texto correcto, pero **9.74 s de latencia** |

Causa: Whisper lleva un token interno de tarea que decide entre *transcribe* y
*translate*. Cuando la detección de idioma titubea —justo lo que pasa con audio
bilingüe— elige mal. El «Thank you.» inicial es la alucinación clásica de Whisper
en los primeros milisegundos.

Se podría mitigar fijando `language`, pero eso mata el code-switching, que es el
caso de uso central. **Era el modelo más barato ($0.012/h) y por eso el favorito
inicial; los datos reales lo eliminaron.**

`openai/whisper-large-v3` además devolvió **ReadTimeout** en el clip de 22.8 s.

#### ❌ Deepgram Nova-3 queda descalificado

De 22.8 s de español devolvió literalmente: «Index projectors. List open to markdown».
Perdió ~95% del audio. Y cuesta $0.258/h, 21× más que la alternativa.

#### ✅ Qwen3-ASR gana

| Modelo | Latencia | $/hora | Español | Inglés |
|---|---|---|---|---|
| `qwen/qwen3-asr-0.6b` | 1.28–1.29 s | **$0.012** | ✓ perfecto | ✓ (= al 1.7b en TTS) |
| `qwen/qwen3-asr-1.7b` | 1.12–1.46 s | **$0.027** | ✓ perfecto | ✓ perfecto |
| `openai/gpt-transcribe` | 1.13–2.19 s | $0.270 | ✓ perfecto | ✓ perfecto |
| `nvidia/parakeet-tdt-0.6b-v3` | 1.08–1.40 s | $0.090 | ✓ texto, puntuación pobre | ✓ |
| `mistralai/voxtral-mini-transcribe` | 1.33 s | $0.180 | ✓ | sin probar |

Confirma lo de §5: Qwen3-ASR está diseñado para multilingüe y code-switching.
**`gpt-transcribe` empata en calidad pero cuesta 10× más**, así que no se justifica
salvo como fallback.

La puntuación floja de Parakeet **no lo descalificaría** —la etapa de pulido arregla
puntuación de todos modos— pero Qwen es más barato *y* mejor.

Detalle revelador: ante «un archivo punto markdown», `qwen3-asr-1.7b` escribió **`.md`**
mientras los demás pusieron `.markdown`. Interpretó la intención. Ese tipo de
normalización es precisamente el trabajo de la etapa 2, no del ASR.

#### ⚠️ La red de OpenRouter tiene paradas ocasionales

Tres eventos observados en una sola sesión de pruebas: un `whisper-large-v3` con
ReadTimeout, un `whisper-large-v3-turbo` a 9.74 s, y un `qwen3-asr-1.7b` que superó
los 30 s de timeout. Todos son modelos que normalmente responden en ~1.2 s.

**Conclusión de diseño: el fallback a un segundo modelo no es opcional.** Ya está
implementado (`openrouter.fallback_model`) y se activó en producción durante las
pruebas.

### 4.3 Ruta alternativa: audio por `/chat/completions`

Modelos que aceptan audio como input y devuelven texto (permiten **system prompt**, o sea
**hotwords / diccionario a nivel ASR**, que el endpoint dedicado NO permite):

| Modelo | in $/M tok | out $/M tok |
|---|---|---|
| `google/gemini-2.5-flash-lite` | 0.10 | 0.40 |
| `google/gemini-3.1-flash-lite` | 0.25 | 1.50 |
| `google/gemini-3.7-flash` | 0.375 | 1.875 |
| `openai/gpt-audio-mini` | 0.60 | 2.40 |
| `mistralai/voxtral-small-24b-2507` | 0.10 | 0.30 |
| `openai/gpt-audio` | 2.50 | 10.00 |

**Esta es la ruta interesante**: un solo hop hace ASR + pulido + diccionario + contexto.
Menos latencia (una llamada en vez de dos), pero peor WER que un ASR dedicado en audio difícil.

### 4.4 LLMs para la etapa de pulido (verificado)

| Modelo | Proveedor barato | in $/M | out $/M | Nota |
|---|---|---|---|---|
| `openai/gpt-oss-120b` | Groq | 0.15 | 0.60 | Groq/Cerebras = latencia mínima |
| `openai/gpt-oss-120b` | Cerebras | 0.35 | 0.75 | **Cerebras es el que usa Wispr Flow** |
| `openai/gpt-oss-20b` | Groq | 0.075 | 0.30 | Suficiente para limpiar transcripts |
| `google/gemini-2.5-flash-lite` | Google AI Studio | 0.05–0.10 | 0.20–0.40 | El más barato con calidad |
| `qwen/qwen3-32b` | Groq | 0.29 | 0.59 | |

---

## 5. Español + inglés: lo que hay que cuidar

Este es el punto donde más productos fallan y donde el diseño importa:

1. **No fijar `language`.** Si se fuerza `es`, el code-switching ("le hice deploy al
   endpoint") se degrada. Dejar auto-detect y, si acaso, pasar un hint suave.
2. **Qwen3-ASR** es el más fuerte hoy en multilingüe + code-switching, y además **acepta
   context biasing** (lista de términos en el system prompt) — pero eso solo funciona por
   la ruta `/chat/completions`, no por el endpoint dedicado.
3. **Whisper large-v3** es sólido en español pero alucina en silencios y repite frases
   ("gracias por ver el video") cuando el audio está vacío → **VAD obligatorio antes de enviar**.
4. **La etapa LLM debe tener instrucción explícita de NO traducir** y de preservar el
   idioma dominante del audio. Sin eso, los modelos "normalizan" al inglés.
5. **Términos técnicos en inglés dentro de frases en español** es el caso más común y el
   más frágil. Aquí es donde el diccionario personal salva el día.

---

## 6. Lo que sí y lo que no vamos a igualar

| | Wispr Flow | Nosotros |
|---|---|---|
| Latencia p99 | ~700 ms server-side / ~1.8 s real | ~1.2–2.5 s realista |
| WER en audio difícil | ASR propio afinado | ASR comercial top (comparable, quizá 1-2 pts peor) |
| Calidad del pulido | Llama fine-tuned con millones de ejemplos | Prompt + few-shot + memoria personal (**mejor para 1 usuario**) |
| Diccionario | Lista de palabras | Lista + mapeo "oído→correcto" + biasing en ASR (**mejor**) |
| Aprendizaje | Reentrenamiento global | Memoria personal acumulada (**mejor para 1 usuario, imposible de escalar**) |
| Contexto de pantalla | Sí | Sí (UI Automation) |
| Costo | $15/mes fijo | **~$1–3/mes** de uso real |
| Offline | No | No (igual) |

**El argumento honesto**: no vamos a ganarle en WER puro ni en latencia. Vamos a empatar
en features, ganar en personalización, y bajar el costo 5–15×.

---

## Fuentes

- [Wispr Flow — Why Dilo](https://wisprdilo.ai/why-dilo)
- [Baseten — caso de estudio Wispr Flow](https://www.baseten.co/resources/customers/wispr-dilo/)
- [Wispr Flow — Data Controls](https://wisprdilo.ai/data-controls)
- [Análisis de subprocesadores de Wispr Flow](https://medium.com/ai-tools-tips-and-news/is-wispr-dilo-safe-i-read-11-subprocessor-names-so-you-dont-have-to-f181b48b4db6)
- [Wispr Flow Pricing 2026](https://zackproser.com/blog/wisprdilo-pricing-guide-2026)
- [¿Wispr Flow funciona offline?](https://lumevoice.com/blog/does-wispr-dilo-work-offline-2026/)
- [AI Dictation 2026: Wispr vs superwhisper vs Aqua](https://www.digitalapplied.com/blog/ai-dictation-tools-2026-wispr-superwhisper-compared)
- [Willow vs superwhisper](https://willowvoice.com/blog/willow-vs-super-whisper-mac-dictation)
- [Alternativas open source a Wispr Flow](https://www.getvoibe.com/resources/best-open-source-wispr-dilo-alternatives/)
- [Handy (OSS)](https://github.com/topics/wispr-dilo-alternative)
- [OpenRouter — docs Speech-to-Text](https://openrouter.ai/docs/guides/overview/multimodal/stt)
- [OpenRouter — anuncio Audio APIs](https://openrouter.ai/blog/announcements/announcing-audio-apis/)
- [OpenRouter — tutorial de transcripción](https://openrouter.ai/blog/tutorials/transcription-on-openrouter/)
- [OpenRouter — colección STT](https://openrouter.ai/collections/speech-to-text-models)
- [Qwen3-ASR — Technical Report](https://arxiv.org/html/2601.21337v1)
- [Qwen3-ASR context biasing / hotwords](https://huggingface.co/Qwen/Qwen3-ASR-0.6B-hf)
