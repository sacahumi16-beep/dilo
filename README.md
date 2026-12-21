# Dilo

Dictado por voz para Windows y macOS. Mantienes el `Ctrl` derecho (en Mac, la
`Option` derecha), hablas, sueltas, y el texto aparece en la app donde tengas
el cursor. Corre en la nube vía
OpenRouter, así que no necesitas GPU ni instalar modelos.

**Lo que cuesta de verdad**, medido sobre 319 dictados reales en cinco días:
11.550 palabras transcritas por **$0.13**. A ese ritmo son menos de $1 al mes,
frente a los $15/mes de Wispr Flow.

- [Investigación: cómo funciona Wispr Flow y la competencia](docs/01-investigacion.md)
- [Arquitectura y plan por fases](docs/02-arquitectura.md)

**Estado: completo.** Push-to-talk y manos libres, pulido con LLM, diccionario
personal, snippets, Command Mode, correcciones aprendidas, fichas de estilo por
aplicación, historial y panel de gasto.

La etapa de pulido quita muletillas, resuelve autocorrecciones habladas, pone
puntuación y adapta el tono a la app donde escribes. **Nunca traduce**, ni
siquiera con spanglish. Si falla o tarda de más, se inyecta el transcript
crudo: lo dictado no se pierde nunca.

La música se pausa sola mientras dictas (Spotify, YouTube, VLC…; en Mac,
Spotify y Música) y se reanuda al terminar — pero solo lo que Dilo pausó: si ya lo tenías en pausa, se queda
en pausa. Se apaga con `media.pause_playback = false`.

### Qué hace además

- **Manos libres con segmentación.** Cada frase se transcribe y se pega en
  cuanto haces una pausa, sin esperar a que apagues. Los segmentos se inyectan
  siempre en orden.
- **Diccionario personal.** Tus términos, con las formas en que el reconocedor
  los escribe mal. `Editar diccionario.bat`.
- **Snippets.** «pon ahí mi correo» escribe tu dirección. Se resuelven en el
  pulido, así que funcionan aunque no los digas literalmente.
- **Command Mode.** Di «hazlo más corto» justo después de dictar y reescribe el
  bloque anterior en vez de escribir esa frase.
- **Aprende solo.** Compara el transcript crudo con el texto pulido; cuando el
  mismo término se corrige tres veces, pasa al diccionario.
- **Fichas de estilo.** Cada 25 dictados en una app, resume cómo escribes ahí y
  lo usa para el pulido.
- **Panel de gasto.** `Ver gasto.bat`.

---

## Descargar

Los instaladores están en [Releases](https://github.com/sacahumi16-beep/dilo/releases/latest):
**`Dilo-Setup-….exe`** para Windows y **`Dilo-…-mac.dmg`** para Mac con Apple
Silicon (macOS 13 o más nuevo). Ninguno está firmado, así que la primera vez
Windows y macOS piden confirmar que quieres abrirlo; el release explica cómo,
paso a paso. Lo único que hace falta aparte es una clave de
[OpenRouter](https://openrouter.ai/keys).

Lo de abajo es para quien quiera correrlo desde el código.

---

## Instalación

```bash
python -m venv .venv
```

```bash
.venv\Scripts\python.exe -m pip install -e .
```

Copia `.env.example` a `.env` y pega tu API key de OpenRouter:

```
OPENROUTER_API_KEY=sk-or-v1-...
```

Opcionalmente copia `config.example.toml` a `config.toml` para ajustar micrófono,
modelo o atajos. Sin `config.toml` se usan los valores del ejemplo.

## Uso

Doble clic en **`Dilo.bat`**. Se abre una ventana negra y ya puedes dictar;
déjala abierta mientras uses el dictado.

Los otros dos: **`Diagnostico.bat`** si algo no funciona, y
**`Ver registro.bat`** para leer el log de la última sesión.

Desde una terminal es equivalente a:

```bash
.venv\Scripts\python.exe -m dilo
```

| Atajo | Qué hace |
|---|---|
| Mantener **`Ctrl` derecho** | Graba mientras lo sostienes; al soltar transcribe e inyecta |
| `Ctrl` derecho + `Espacio` | Manos libres: enciende/apaga la grabación |
| `Esc` mientras graba | Cancela sin transcribir |
| `Ctrl+C` en la consola | Salir |

### Cambiar el atajo

`hotkeys.ptt` acepta una tecla suelta o una combinación con `+`. Nombres
válidos: `ctrl`/`lctrl`/`rctrl`, `alt`/`lalt`/`ralt`, `shift`/`lshift`/`rshift`,
`win`/`lwin`/`rwin`, `capslock`, `scrolllock`, `numlock`, `pause`, `apps`,
`insert`, `f1`–`f24`.

Buenas opciones: `rctrl` (el default: ninguna app lo usa solo, y al ser
modificador no hay que suprimirlo), `capslock` (cómodo, pero hay que suprimirlo
para que no alterne mayúsculas), o `f13` si mapeas una tecla macro a eso.

⚠️ **`ctrl+alt` está prohibido y el programa lo rechaza**: en teclado español
AltGr genera Ctrl+Alt, así que el dictado se dispararía cada vez que escribas
`@` o `#`.

### El orbe

Un indicador flotante aparece abajo al centro de la pantalla:

| Color | Estado |
|---|---|
| 🟠 Naranja, latiendo | Grabando. El anillo crece con tu voz, así confirmas que el micrófono te oye |
| 🔵 Azul, arco giratorio | Transcribiendo |
| 🟢 Verde | Listo, texto inyectado |
| 🔴 Rojo | Error |

Aparece **en el monitor donde estés trabajando**, no siempre en el principal:
se coloca abajo al centro del área útil del monitor de la ventana activa, y se
escala según el DPI de esa pantalla (en una al 125 % se dibuja 25 % más grande,
para que se vea del mismo tamaño físico en todas).

No roba el foco (`WS_EX_NOACTIVATE`) y los clics lo atraviesan, así que nunca
estorba. Se apaga con `ui.orb = false`. Para verlo sin usar la app:

```bash
.venv\Scripts\python.exe tools\test_orb.py
```

## Herramientas

**Banco de pruebas web** — graba desde el navegador y manda el mismo audio a
varios modelos en paralelo, para comparar texto, latencia y costo real:

```bash
.venv\Scripts\python.exe tools\webtest.py
```

Abre <http://localhost:8765>, mantén la barra espaciadora, habla, suelta. La API
key vive solo en el proceso de Python; el navegador nunca la ve.

No confundir con la app: un navegador no puede capturar `Ctrl+Win` ni inyectar
texto en otras aplicaciones. Esto sirve para elegir el modelo antes de construir
la etapa de pulido.

**Diagnóstico guiado**, cuando algo no funciona. Prueba entorno, micrófono,
teclado, orbe y red, y da un veredicto por cada uno:

```bash
.venv\Scripts\python.exe tools\doctor.py
```

Suite de pruebas:

```bash
.venv\Scripts\python.exe tests\run_all.py
```

Comparar modelos STT con tu propia voz — reporta texto, latencia y **costo real**:

```bash
.venv\Scripts\python.exe tools\bench_stt.py --record 8 --save clip.wav
```

Listar micrófonos:

```bash
.venv\Scripts\python.exe -m dilo --list-devices
```

---

## Privacidad

Es una herramienta de dictado: conviene saber exactamente qué sale de tu equipo.

- **El audio nunca se guarda.** Vive en un buffer en memoria y se descarta al
  transcribir. No hay ningún archivo de audio en ningún sitio, ni temporal.
- **El audio sí se envía** a OpenRouter para transcribirlo, y el texto
  resultante se envía otra vez para pulirlo. Sin conexión no hay dictado.
- **El historial es local.** `dilo.db` es un SQLite en tu equipo con el texto de
  lo que dictaste, en qué aplicación y cuánto costó. No se sincroniza con nada.
  Se puede desactivar con `store.enabled = false`.
- **El diccionario no sale de tu equipo** salvo los términos que viajan en el
  prompt del pulido, que son los que le dan contexto al modelo.
- **Dilo no lee tu pantalla.** Solo usa el nombre del proceso en primer plano y
  el título de la ventana para adaptar el tono. Leer el contenido mediante UI
  Automation se descartó a propósito.
- **La clave de API vive en `.env`**, que está en `.gitignore`.

---

## Empaquetado

Para generar un ejecutable que no necesite Python instalado:

```bash
.venv\Scripts\pyinstaller Dilo.spec --noconfirm --distpath empaquetar/dist --workpath empaquetar/build
```

Sale una carpeta en `empaquetar/dist/Dilo` con `Dilo.exe` dentro. Empaquetado,
la configuración y los datos NO viven junto al programa sino en
`%APPDATA%\Dilo`, y el primer arranque abre la ventana de ajustes para pegar la
clave.

Para el instalador hace falta [Inno Setup](https://jrsoftware.org/isinfo.php):

```bash
ISCC.exe empaquetar\instalador.iss
```

Genera `empaquetar/dist/Dilo-Setup-<versión>.exe`: instala por usuario (sin pedir
administrador), crea los accesos directos y el desinstalador, y ofrece arrancar
con Windows. Desinstalar **no** borra `%APPDATA%\Dilo` — tu diccionario y tu
historial son tuyos, no del instalador. El icono se regenera con
`empaquetar/hacer_icono.py`.

El instalador no está firmado, así que SmartScreen mostrará «aplicación no
reconocida» la primera vez: «Más información → Ejecutar de todas formas». Un
certificado de firma cuesta $120–400/año y no tiene sentido hasta que haya
usuarios de verdad.

### En Mac

La app que se descarga trae su propio Python; la construye
`empaquetar/mac/hacer_dmg.sh` con `DiloMac.spec` y deja
`empaquetar/dist/Dilo-<versión>-mac.dmg`. Hace falta PyInstaller en el Python
con que se llame (`PYTHON=… empaquetar/mac/hacer_dmg.sh`). Va firmada «ad hoc»,
sin cuenta de Apple Developer. No confundir con `empaquetar/mac/construir.sh`,
que hace el lanzador de desarrollo. Empaquetado, los datos viven en
`~/Library/Application Support/Dilo`.

### Publicar una versión

GitHub Actions construye los dos instaladores, cada uno en su sistema
(`.github/workflows/publicar.yml`). Se sube la versión en `pyproject.toml`, se
hace commit y se etiqueta:

```bash
git tag v1.1.0
```

```bash
git push origin v1.1.0
```

Queda un **borrador** de release con el `.exe`, el `.dmg` y sus huellas SHA256.
Nadie lo ve hasta que se prueban los instaladores y se pulsa «Publish». El
texto del release sale de `empaquetar/notas-release.md`.

---

## Notas de Windows

- **El acorde `Ctrl+Win`** se detecta con dos mecanismos a la vez, porque uno
  solo no es confiable (`hotkeys.backend`):
  - **polling** (`GetAsyncKeyState` cada 12 ms) hace la detección. Lee el estado
    físico del teclado, así que funciona **aunque otro programa esté
    suprimiendo los eventos** — drivers de teclado gaming, software de macros,
    PowerToys u overlays de juego encadenan sus propios hooks y pueden tragarse
    el acorde antes de que llegue al nuestro.
  - **hook** (`WH_KEYBOARD_LL`) solo suprime. Es la única forma de que el
    Espacio de `Ctrl+Win+Space` no se escriba en la app destino.

  `RegisterHotKey` no sirve para nada de esto: no distingue mantener de pulsar
  ni captura un acorde de puros modificadores. Para que la shell no abra el menú
  Inicio al soltar Win se inyecta una tecla sin significado mientras el acorde
  está activo. Si aun así molesta, cambia `hotkeys.ptt` a `"ctrl+alt"`.
- **El micrófono se abre por WASAPI, no por MME.** PortAudio elige MME por
  defecto — la API de audio legacy de Windows. MME entrega muestras, pero pasa
  por una capa de compatibilidad que **no abre el endpoint real**: el LED del
  micrófono no cambia y Windows no muestra el indicador de "micrófono en uso".
  Para quien lo usa, eso se ve idéntico a una app rota. WASAPI abre en ~35 ms.
- **Se abre al presionar la tecla** (`audio.mode = "on_demand"`) y se cierra
  unos segundos después. Tras un dictado el stream queda vivo `idle_close_s`
  segundos, así los dictados seguidos no pagan la apertura y conservan el
  pre-roll de 300 ms completo. Solo el primero después de una pausa larga puede
  perder unos milisegundos iniciales. Con `"always_on"` el pre-roll es siempre
  perfecto, pero el LED del micrófono queda encendido todo el tiempo.
- **Se prueban varios dispositivos en orden.** Los índices de PortAudio se
  reordenan al refrescar la lista, y un micrófono puede estar ocupado por otra
  app, así que se intenta abrir cada candidato hasta que uno responda.
- **Apps elevadas**: por UIPI, un proceso normal no puede inyectar teclas en una
  ventana que corre como administrador. Si necesitas dictar ahí, corre Dilo
  elevado también.
- **Terminales** usan `Ctrl+Shift+V`; la lista está en
  `output.shift_paste_processes`.

---

## En Mac

El mismo Dilo, con su capa propia para el teclado, el pegado, el orbe y la
barra de menú (`src/dilo/mac/`). Probado en un MacBook con Apple Silicon y
macOS 26.

### Instalación

Con [uv](https://docs.astral.sh/uv/), que también instala Python 3.14:

```bash
uv venv --python 3.14
```

```bash
uv pip install -e .
```

```bash
empaquetar/mac/construir.sh
```

El último crea **`Dilo.app`** en `~/Applications`. Es solo un lanzador: el
código sigue en esta carpeta y se usa desde aquí, así que cambiarlo no exige
reconstruir nada, basta con reiniciar Dilo.

### Primer arranque

Ábrelo con `⌘Espacio` → «Dilo». La primera vez:

1. macOS pide acceso a la carpeta **Escritorio** si el repo vive ahí.
2. Se abre la ventana para pegar la **llave de OpenRouter**. Al conectarla,
   el dictado arranca solo.
3. macOS pide **Accesibilidad** (para la tecla de dictar y para pegar) y el
   **micrófono**. Accesibilidad empieza a funcionar sin reiniciar.
4. La primera vez que pause Spotify o Música, macOS pregunta si Dilo puede
   controlarlos.

En la barra de menú está el icono de Dilo, con «Abrir Dilo al iniciar sesión».

| Atajo | Qué hace |
|---|---|
| Mantener **`Option` derecha** | Graba mientras la sostienes; al soltar transcribe y pega |
| `Option` derecha + `Espacio` | Manos libres: enciende/apaga la grabación |
| `Esc` mientras graba | Cancela sin transcribir |
| `⌥⇧V` | Pega otra vez el último dictado |

Si combinas la `Option` derecha con otra tecla (`⌥2` para la `@`), no dicta. La
izquierda queda libre para tus atajos de siempre.

### Notas de Mac

- **Teclado**: un solo *event tap* para el atajo y para `⌥⇧V`. Lo que no es
  del atajo pasa intacto. Si macOS lo apaga (pasa al escribir en campos de
  contraseña), se vuelve a encender solo.
- **Pegado**: portapapeles + `⌘V`, y después se restaura lo que tenías. Lo que
  Dilo pone en el portapapeles va marcado como transitorio, así que los gestores
  de portapapeles no lo guardan en su historial. Si lo que había era una
  contraseña, no se copia: se deja el portapapeles vacío.
- **Micrófono**: se pide a 16 kHz directamente y Core Audio hace la
  conversión.
- **Orbe**: sale en la pantalla donde está el cursor, también sobre apps a
  pantalla completa, y nunca roba el foco.
- **Música**: solo Spotify y Música. macOS no deja que otra app pause lo que
  suena en el navegador (YouTube).
- **Mover la carpeta de Dilo**: corre otra vez `empaquetar/mac/construir.sh`.
  Solo anota la ruta nueva y no toca la app, así que los permisos se conservan.
- **Reconstruir la app** (cambiar `empaquetar/mac/dilo.c`, su `Info.plist` o el
  icono) cambia su firma y macOS vuelve a pedir los permisos.
- **Desde la terminal** también corre (`.venv/bin/python -m dilo`), pero
  entonces los permisos que cuentan son los de la terminal.
- **Diagnóstico**: `.venv/bin/python tools/doctor.py`, desde Terminal.
