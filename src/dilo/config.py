"""Carga de configuración: config.toml + .env."""

from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


def empaquetado() -> bool:
    """¿Estamos dentro de un .exe de PyInstaller?"""
    return getattr(sys, "frozen", False)


def carpeta_programa() -> Path:
    """Donde viven los archivos que SOLO se leen (app.html, plantillas).

    Empaquetado, PyInstaller los descomprime en una carpeta temporal que
    borra al salir. Escribir ahí es perder los datos en cada arranque.
    """
    if empaquetado():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parents[2]


def carpeta_datos() -> Path:
    """Donde viven config.toml, diccionario.toml, dilo.db y el registro.

    En desarrollo es la raíz del repo, que es lo que ha sido siempre y lo que
    esperan los .bat (y Dilo.app en Mac, que carga el código del repo).
    Empaquetado es la carpeta Dilo dentro de APPDATA, porque Archivos de
    programa es de solo lectura para quien ejecuta el programa; en macOS, la
    equivalente es Application Support.
    """
    if empaquetado():
        if sys.platform == "darwin":
            base = Path.home() / "Library" / "Application Support"
        else:
            base = Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming")
        carpeta = base / "Dilo"
        carpeta.mkdir(parents=True, exist_ok=True)
        return carpeta
    return Path(__file__).resolve().parents[2]


def project_root() -> Path:
    """Alias histórico de carpeta_datos().

    Se mantiene porque lo llaman doce sitios y renombrarlos de golpe es
    justo el tipo de cambio que rompe algo en silencio.
    """
    return carpeta_datos()


def load_dotenv(path: Path | None = None) -> None:
    """Parser mínimo de .env. Las variables ya presentes en el entorno ganan."""
    path = path or project_root() / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


@dataclass
class OpenRouterConfig:
    api_key: str = ""
    stt_model: str = "qwen/qwen3-asr-1.7b"
    fallback_model: str = "openai/gpt-transcribe"
    # Segundos sin respuesta del principal antes de lanzar el respaldo EN
    # PARALELO, quedandose con el que conteste primero. 0 lo desactiva.
    #
    # 4,0 s sale de la distribucion real de 232 transcripciones en las que qwen
    # SI contesto: p50 1.791 ms, p90 3.237, p99 4.814. Con 4 s el adelanto
    # dispara en el 3,9 % de esos casos; con 2,5 s disparaba en el 25 %.
    # Importa porque el respaldo no es solo mas caro: escribe peor espanol
    # —se le va al portugues, "necessito", "te passei"— asi que cada disparo
    # de mas es una ruleta de calidad. Y se pierde poco esperando: el ahorro
    # gordo esta en no aguantar los 8-12 s del plazo completo.
    hedge_s: float = 4.0
    # Proveedores del modelo principal, en orden de preferencia. Si el
    # primero falla, OpenRouter pasa a los demás solo. Vacío = que elija él.
    # Medido el 21/12/2026 con un clip de 3 s, 12 llamadas a cada uno:
    # PrimeIntellect p50 985 ms, máximo 1.322, ningún fallo; DeepInfra p50
    # 3.929 ms y 3 de 12 colgados hasta los 20 s. Con el reparto automático
    # 4 de 12 pasaron de 1,8 s: eran los dictados cortos que se colgaban.
    stt_proveedores: list[str] = field(default_factory=lambda: ["PrimeIntellect"])
    # Dictados de hasta `reintento_hasta_s` segundos: si el principal no
    # contesta en `reintento_s`, se le pide OTRA VEZ el mismo audio por otra
    # conexión y gana el primero. Lo normal en un clip corto es ~1 s, así que
    # a los 1,8 s es casi seguro que esa petición se quedó colgada. Mismo
    # modelo: no hay ruleta de idioma como con el respaldo. 0 lo apaga.
    reintento_s: float = 1.8
    reintento_hasta_s: float = 8.0
    language: str = ""
    timeout_s: float = 30.0
    upload_mode: str = "multipart"


@dataclass
class AudioConfig:
    device: str = ""
    sample_rate: int = 16000
    preroll_ms: int = 300
    max_seconds: int = 120
    ring_seconds: int = 150
    codec: str = "flac"
    mode: str = "on_demand"
    idle_close_s: float = 8.0
    # Transcribir mientras hablas (asr/trozos.py): con la tecla pulsada, en
    # cada pausa de `trozos_pausa_ms` tras al menos `trozos_min_s` se manda
    # ese trozo a transcribir. Al soltar solo falta el último. 0 lo apaga.
    trozos_min_s: float = 6.0
    trozos_pausa_ms: int = 400


# El atajo por defecto. En Windows, Ctrl derecho: ninguna app lo usa solo. Los
# MacBook no tienen Ctrl derecho; la Option derecha cumple el mismo papel.
PTT_POR_DEFECTO = "ralt" if sys.platform == "darwin" else "rctrl"


@dataclass
class HotkeyConfig:
    ptt: str = PTT_POR_DEFECTO
    handsfree_key: str = "space"
    min_hold_ms: int = 120
    backend: str = "auto"
    poll_ms: int = 12
    # Pega otra vez el último dictado, donde esté el cursor. "" lo desactiva.
    repegar: str = "alt+shift+v"


@dataclass
class OutputConfig:
    method: str = "clipboard"
    restore_clipboard_ms: int = 300
    trailing_space: bool = True
    shift_paste_processes: list[str] = field(
        default_factory=lambda: [
            "WindowsTerminal.exe",
            "wt.exe",
            "conhost.exe",
            "powershell.exe",
            "cmd.exe",
            "mintty.exe",
            "alacritty.exe",
        ]
    )


@dataclass
class FormatConfig:
    enabled: bool = True
    model: str = "openai/gpt-oss-120b"
    provider: str = "Groq"
    timeout_s: float = 12.0
    max_tokens: int = 1200
    temperature: float = 0.1
    # Command Mode: decir «hazlo más corto» justo después de dictar reescribe
    # el bloque anterior en vez de escribir esa frase. Desactívalo si dictas a
    # menudo frases que empiezan por un imperativo de edición.
    command_mode: bool = True
    # Esfuerzo de razonamiento del modelo de pulido. Medido: por defecto gasta
    # 101 de 120 tokens de salida "pensando" una tarea que es limpiar texto.
    # Con "low" tarda 0.41 s en vez de 1.06 s y cuesta un 41 % menos.
    # "" deja el que traiga el modelo por defecto.
    reasoning_effort: str = "low"
    # Saltarse el pulido cuando el transcript ya viene limpio. Medido sobre
    # dictados reales: en el 55 % de los casos el pulido devolvia exactamente
    # el mismo texto, gastando ~860 ms y una llamada de red en no cambiar nada.
    # El filtro es cobarde: ante cualquier senal (muletillas, terminos del
    # diccionario, falta de apertura de interrogacion, texto largo) pule igual.
    saltar_si_limpio: bool = True
    # Abreviaturas literales: sustitución local, sin red, justo antes de
    # inyectar. Ver format/literales.py.
    abreviaturas: bool = True
    # Fechas dictadas en palabras -> cifras. Se hace en local porque el pulido
    # convierte el espanol pero NUNCA el ingles (probadas tres redacciones).
    fechas: bool = True
    formato_fecha: str = "dd/mm/aaaa"


@dataclass
class MediaConfig:
    pause_playback: bool = True


@dataclass
class VadConfig:
    frame_ms: int = 20
    # Silencio que cierra una frase. 900 ms y no menos porque las pausas entre
    # palabras en habla fluida llegan a 300 ms: cortar antes parte la frase.
    silence_ms: int = 900
    # Relleno alrededor del segmento. lead recupera el ataque que se come la
    # histéresis; tail deja dentro la -s final. lead+tail debe ser MENOR que
    # silence_ms, o dos segmentos consecutivos se solaparían y se duplicarían
    # palabras. Se valida al construir el Segmenter.
    lead_ms: int = 250
    tail_ms: int = 300
    # Corte de seguridad si alguien lee en voz alta y no calla nunca.
    max_segment_s: float = 25.0
    # Cortes por tiempo seguidos que se toleran antes de dar el sonido por
    # música o video. Nadie dicta 50 s sin una pausa de 0,9 s; una canción,
    # sí. Al llegar al tope se apaga manos libres sin pegar nada (el audio va
    # a Fallidos). Mientras tanto, un corte por tiempo se retiene hasta ver
    # en qué acaba. 0 lo desactiva y vuelve a pegar cada corte al momento.
    max_forzados_seguidos: int = 2


@dataclass
class StoreConfig:
    enabled: bool = True
    # Cuántos términos del diccionario caben en el prompt del pulido. Meter
    # cientos diluye el sesgo y cuesta tokens sin mejorar nada.
    max_terminos_prompt: int = 40
    # Aprender de lo que corriges a mano después de dictar
    # (learn/ediciones.py). Por ahora solo en Mac.
    aprender_correcciones: bool = True


@dataclass
class UIConfig:
    beep: bool = True
    verbose: bool = True
    orb: bool = True
    # Icono en la bandeja del sistema. Es lo que permite correr Dilo sin dejar
    # una ventana de consola abierta: sin él no habría forma de verlo ni de
    # cerrarlo.
    tray: bool = True


@dataclass
class Config:
    openrouter: OpenRouterConfig = field(default_factory=OpenRouterConfig)
    audio: AudioConfig = field(default_factory=AudioConfig)
    hotkeys: HotkeyConfig = field(default_factory=HotkeyConfig)
    output: OutputConfig = field(default_factory=OutputConfig)
    format: FormatConfig = field(default_factory=FormatConfig)
    media: MediaConfig = field(default_factory=MediaConfig)
    store: StoreConfig = field(default_factory=StoreConfig)
    vad: VadConfig = field(default_factory=VadConfig)
    ui: UIConfig = field(default_factory=UIConfig)


def diferencias(viejo: Config, nuevo: Config) -> list[tuple[str, str]]:
    """Las claves (sección, nombre) que tienen otro valor en `nuevo`.

    La usa el vigilante de config.toml para saber qué cambió en disco.
    """
    cambios = []
    for seccion in viejo.__dataclass_fields__:
        a, b = getattr(viejo, seccion), getattr(nuevo, seccion)
        for campo in a.__dataclass_fields__:
            if getattr(a, campo) != getattr(b, campo):
                cambios.append((seccion, campo))
    return cambios


def _fill(target, data: dict) -> None:
    """Copia solo las claves conocidas; ignora las de más sin romper."""
    known = {f for f in target.__dataclass_fields__}
    for key, value in data.items():
        if key in known:
            setattr(target, key, value)


def load_config(path: Path | None = None) -> Config:
    load_dotenv()
    cfg = Config()

    path = path or project_root() / "config.toml"
    de_plantilla = False
    if not path.exists():
        path = project_root() / "config.example.toml"
        de_plantilla = True
    if path.exists():
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
        if de_plantilla and sys.platform == "darwin":
            # La plantilla trae el atajo de Windows (Ctrl derecho), que en un
            # MacBook no existe. Mientras no haya config.toml propio, manda el
            # de Mac; al guardar desde la ventana, se escribe el elegido.
            raw.get("hotkeys", {}).pop("ptt", None)
        _fill(cfg.openrouter, raw.get("openrouter", {}))
        _fill(cfg.audio, raw.get("audio", {}))
        _fill(cfg.hotkeys, raw.get("hotkeys", {}))
        _fill(cfg.output, raw.get("output", {}))
        _fill(cfg.format, raw.get("format", {}))
        _fill(cfg.media, raw.get("media", {}))
        _fill(cfg.store, raw.get("store", {}))
        _fill(cfg.vad, raw.get("vad", {}))
        _fill(cfg.ui, raw.get("ui", {}))

    cfg.openrouter.api_key = os.environ.get("OPENROUTER_API_KEY", "")
    if cfg.audio.ring_seconds <= cfg.audio.max_seconds:
        cfg.audio.ring_seconds = cfg.audio.max_seconds + 30
    return cfg
