# Estado del proyecto

> Última sesión: 2026-12-20 (versión para Mac, rama `mac`). Antes: 2026-12-04 (centro de control). **Proyecto completo en Windows; en Mac, funcionando y probado en vivo, con huecos.** Ver [macOS](#macos).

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
| Los ajustes de la ventana se aplican **sin reiniciar** | La ventana decía «Dilo los aplica solo» y no era verdad: `config.toml` se leía una sola vez, al arrancar. Ahora el vigilante del diccionario también mira `config.toml` cada 2 s (`_vigilar_archivos`, `_aplicar_ajustes`). Pausa, modo comando, orbe y música cambian en el acto; la tecla y el micrófono, solo sin dictado en curso y desde el bucle de eventos, para no cruzarse con una grabación. Si algo no sirve, sigue lo anterior y avisa en la bandeja. El resto de `config.toml` se aplica al reiniciar y queda en el registro |
| Manos libres **no pega sonido sin pausas** | El 20/12/2026 una canción sonó con manos libres encendido: 40 cortes por tiempo seguidos, la letra entera pegada en Claude y una ficha de estilo aprendida de ella. Nadie dicta 50 s sin una pausa de 0,9 s; una canción, sí. Un corte por tiempo se **retiene** hasta ver en qué acaba: si llega una pausa natural, sale todo en orden; si se juntan `vad.max_forzados_seguidos` (2) seguidos, no se pega nada, se apaga manos libres, se avisa y el audio queda en Fallidos por si era alguien leyendo (`FiltroSinPausas` en `audio/vad.py`). Coste: hasta 25 s de retraso si dictas 25 s sin respirar. Detectar música por el sonido se descartó: no hay audio real para calibrarlo y un umbral mal puesto se comería dictados |
| **Transcribir mientras hablas** (dictado con tecla) | Medido en 45 dictados de Mac: de 3,3 s entre soltar y ver el texto, 2,6 s eran la transcripción, y crecía con el largo (2,8 s en los de más de 12 s). Con la tecla pulsada, en cada pausa de 400 ms tras al menos 6 s se corta en el medio de la pausa y ese trozo se transcribe en segundo plano; al soltar solo falta el último. El pulido sigue viendo el texto entero. 400 ms y no 500: con un dictado real de 31 s, 500 ms dejaba 21 s para el final y 400 ms, unos 5 s. Si un trozo falla se transcribe el audio entero: solo cuesta tiempo (`asr/trozos.py`, `audio.trozos_min_s`; 0 lo apaga) |
| **Dictados cortos: proveedor fijo y reintento rápido** | En 66 transcripciones de ≤ 8 s la mitad tardaba ~1,0 s, pero el 14 % se colgaba y esperaba los 4 s del respaldo (~5,9 s). Medido el 21/12/2026 con 12 llamadas a cada proveedor de qwen: PrimeIntellect p50 985 ms, máx 1.322, sin fallos; DeepInfra p50 3.929 ms y 3 de 12 colgados hasta los 20 s. El reparto automático caía a veces en DeepInfra. Ahora qwen va a PrimeIntellect primero (`openrouter.stt_proveedores`, con allow_fallbacks) y, en dictados de hasta 8 s, si no contesta en 1,8 s se le pide otra vez el mismo audio (`openrouter.reintento_s`). Mismo modelo: sin ruleta de idioma. El respaldo de 4 s sigue detrás |

### Invariantes que no se pueden romper

1. **Nunca perder texto dictado.** Si algo falla, se inyecta el crudo.
2. **Nunca traducir.** El usuario mezcla español e inglés en la misma frase.
3. **Nada bloquea** el bucle de eventos ni el callback del hook (~300 ms antes de que Windows lo desinstale; en Mac, macOS apaga el event tap si su callback tarda, y Dilo lo reactiva).
4. `lead_ms + tail_ms < silence_ms`, o los segmentos se solapan y se duplican palabras. Se valida al construir.
5. **Un corte retenido nunca cambia de sesión.** Al apagar manos libres va una marca `FinSesion` a la cola: lo retenido se pega (apagado normal) o se tira (Esc). Sin ella, acabaría pegado minutos después en otra ventana.

---

## macOS

Port del 2026-12-20, para un MacBook Pro M5 con macOS 26 (Tahoe). Un solo
código: la máquina de estados, el ASR, el pulido, el diccionario y la ventana
son los mismos. Lo que cambia vive en `src/dilo/mac/` y se elige una vez, en
`__main__.py`, con `plataforma.ES_MAC`. En Windows no cambia nada.

```
Option-der (mantener)  → dictar
Option-der + Espacio   → manos libres
Esc mientras graba     → cancelar
⌥⇧V                    → pegar otra vez el último dictado
```

| Pieza | Windows | Mac |
|---|---|---|
| Atajo | hook + polling (`hotkeys.py`) | un event tap compartido (`mac/teclado.py`) |
| Pegar | portapapeles + Ctrl+V (`output/inject.py`) | portapapeles transitorio + ⌘V (`mac/inyectar.py`) |
| Orbe | ventana Win32 (`output/overlay.py`) | NSPanel + CALayer, mismo dibujo (`mac/orbe.py`, `output/orbe_dibujo.py`) |
| Icono | bandeja (`output/tray.py`) | barra de menú + Centro de notificaciones (`mac/barra.py`) |
| Música | SMTC (`media.py`) | AppleScript a Spotify y Música (`mac/medios.py`) |
| Pitidos | winsound | NSSound, mismos tonos (`mac/sonidos.py`) |
| App activa | Win32 | NSWorkspace + título por AX (`mac/sistema.py`) |
| Una instancia | mutex | `flock` en `~/Library/Application Support/Dilo` |
| Arranque | `Dilo.lnk` / .exe | `~/Applications/Dilo.app` (`empaquetar/mac/`) |

### Decisiones de Mac y por qué

| Decisión | Motivo |
|---|---|
| Atajo **Option derecha** (`ralt`) | Los MacBook no tienen Ctrl derecho. Si se combina con otra tecla (⌥2 para la @) se emite `PTT_CANCEL` y no dicta. La izquierda queda libre |
| Un **solo event tap** para todo | El atajo y ⌥⇧V lo comparten: cada tecla pasa una vez por Python. Lo que publica Dilo lleva una marca (`MARCA_DILO`) y el tap lo deja pasar sin mirarlo |
| El estado de los modificadores sale **de los flags del evento** | `CGEventSourceKeyState` y similares pueden quedarse esperando un permiso. Además, cada evento corrige un «soltar» perdido |
| AppKit en el **hilo principal**, el dictado al lado | La barra de menú y el orbe lo exigen. En Windows era al revés (`mac/app.py`) |
| Portapapeles **transitorio** | Lo que pone Dilo lleva `org.nspasteboard.TransientType`: los gestores de portapapeles no lo guardan. Se restaura solo si nadie lo tocó entre medias |
| Micrófono a **16 kHz directos** | Core Audio convierte; si un aparato no acepta 16 kHz, se reintenta a su frecuencia nativa |
| **Dilo.app es un lanzador** en C que embebe Python | macOS da los permisos a la app y la reconoce por su firma. El código vive en el repo: cambiarlo no cambia la firma. La ruta del repo se lee de `~/Library/Application Support/Dilo/python`, así que moverlo tampoco |
| Firma **ad hoc, sin hardened runtime** | Sin cuenta de desarrollador. Con hardened runtime, macOS no dejaría cargar libpython ni los módulos de Python |
| Enlazada a la libpython de la **versión menor** (`cpython-3.14-…`) | uv la mantiene al actualizar 3.14.x; la versión exacta rompería la app en la siguiente actualización |
| Música: **solo Spotify y Música** | macOS no deja pausar lo que suena en el navegador desde otra app. Solo se reanuda lo que Dilo pausó |
| Música: **pausa con margen** | Un dictado cancelado al instante (⌥2, un toque) no toca la música. Y entre pausar y reanudar pasan al menos 0,8 s: Spotify ignora un «sigue» mientras aplica la pausa, y en la primera prueba en vivo se quedó parada |
| Un **aviso del sistema** al frente no se queda con el dictado | «Dilo quiere controlar Spotify» sale justo al empezar el primer dictado con música y se pone al frente. Como app activa cuenta la de detrás (`app_detras`), y el pegado espera hasta 20 s a que lo contestes; si sigue ahí, el texto queda en el portapapeles |
| **Aprende de lo que corriges a mano** (`learn/ediciones.py`) | El 97 % de los dictados van a la app de Claude, y ahí se corrige a mano lo mal oído. Se relee el campo por Accesibilidad durante 2 min; a la 2.ª corrección igual pasa al diccionario. Claude es Electron: Dilo le enciende `AXManualAccessibility` (lo documentado por Electron) y lo apaga al salir. Interruptor en Ajustes → «Aprender de tus correcciones» |
| **Se reinicia solo al cambiar el código** (`recarga.py`, solo desde el repo) | Cada arreglo exigía salir y abrir Dilo a mano. Espera 4 s sin cambios, comprueba en otro proceso que el código importa, y se reinicia cuando no hay dictado en curso. Un `sh` aparte espera a que muera el proceso (el candado de instancia se suelta al morir) y lo abre con `open`, para que macOS lo siga reconociendo como Dilo |
| Sin llave, Dilo.app **abre la ventana** | No hay consola donde pedirla. Al conectarla, la ventana arranca el dictado |

### Estado

Verificado en el Mac: las pruebas sin micrófono ni teclas (`test_teclado_mac`
con 30 casos del atajo, `test_avisos_mac`, `test_medios_mac`,
`test_ajustes_en_caliente`, `test_ui` con la ventana en WebKit,
`test_centro_control`, `test_vad` y las de texto), las que usan la llave
(`test_asr_fallback`, `test_formatter`, `test_dictionary`, `test_commands`), la
barra de menú, el orbe en Retina, el bucle de AppKit y Dilo.app arrancando el
Python del repo.

**Prueba en vivo del 2026-12-20**, con Dilo.app: los permisos, la llave, el
dictado con Option derecha, el manos libres, Esc y la pausa de Spotify
funcionan. Destapó dos fallos, ya arreglados: el aviso «Dilo quiere controlar
Spotify» se quedaba como app activa, y Spotify se quedaba en pausa tras un
dictado cancelado al instante (⌥2). El usuario dio la prueba por buena sin
probar en vivo ⌥⇧V, ⌥2 después del arreglo, los ajustes en caliente ni el
dictado en otras apps.

**Aprender de lo que corriges: probado en vivo el 2026-12-21** en la app de
Claude. Encenderle `AXManualAccessibility` funciona: «Jason» → «JSON» se anotó
a la primera corrección y pasó al diccionario a la segunda. Dos fallos
destapados y arreglados: Claude sin accesibilidad no dice qué tiene el foco
(ahora se pregunta a la app del frente), y tras reiniciar tarda ~2 s en
publicar su campo (ahora se le pide al empezar a grabar). Sin medir: si Claude
va más lenta con la accesibilidad encendida. Sin probar en otras apps.

**Retractaciones:** «digo» y el «mejor» que remata una corrección ya se
resuelven (prompt, compuerta y guardarraíl). Probado con el modelo real; en
vivo solo con «perdón».

**Recarga sola del código (`recarga.py`):** probado el relanzador con un
proceso falso; el ciclo completo de Dilo cerrándose y abriéndose solo aún no
se ha visto en vivo. Se ve en `dilo.log` («recarga: …»).

**Sin probar en Windows:** los ajustes en caliente (rama
`claude/sweet-matsumoto-6e6d81`, ya unida a `mac`) tocan también `hotkeys.py`,
`media.py`, `output/overlay.py` y `audio/capture.py`. Compilan, pero nadie los
ha corrido en un Windows: hay que probarlos allí antes de unir `mac` a master.

### Trampas de Mac

- **Desde la shell del agente no se abre el micrófono ni se escuchan o publican
  teclas**: el permiso se le pediría a la terminal o a Claude, no a Dilo.
  `CGEventSourceKeyState` y `sd.check_input_settings` se quedaron colgados
  esperando un permiso. La prueba en vivo va por Dilo.app.
- **Reconstruir Dilo.app cambia su firma**: macOS la ve como app nueva y los
  permisos viejos dejan de valer (en Accesibilidad hay que quitarla con «−»).
  `construir.sh` no reconstruye si no cambió el lanzador.
- **`config.example.toml` trae `ptt = "rctrl"`**, que un MacBook no tiene. Sin
  `config.toml` propio, en Mac manda `ralt`; la ventana lo escribe al guardar.
- **`test_ui` escribe el `config.toml` de verdad** (apaga y enciende el orbe, y
  luego lo deja como estaba). Con Dilo corriendo, Dilo aplica esos cambios en
  caliente: mejor correrla con Dilo cerrado.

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
- **Un método ligado es un objeto nuevo en cada acceso**: `obj._handle is
  obj._handle` da falso. El tap de Mac quitaba oyentes por identidad y nunca
  quitaba ninguno; al cambiar de tecla, el detector viejo habría seguido
  tragándose teclas. Se compara por igualdad (`mac/teclado.py`, `desuscribir`).
- **Un diccionario que contamina el texto es peor que no tener diccionario.**
  Por eso el minado de correcciones descarta muletillas, tildes, mayúsculas y
  reescrituras de ideas: solo aprende lo que parece un término mal oído.
