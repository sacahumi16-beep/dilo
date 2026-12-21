"""Almacenamiento en SQLite.

Guarda el historial de dictados, el diccionario personal, los snippets, las
correcciones aprendidas y las style cards por aplicación.

Dos decisiones de diseño:

  * **Aquí nunca se guarda audio.** Solo texto. La única excepción es el audio
    de un dictado que FALLÓ, y vive aparte, en `fallidos/`, con caducidad de
    7 días (ver store/fallidos.py).
  * **Todas las escrituras van por una cola en un hilo aparte.** SQLite admite
    escrituras concurrentes, pero un dictado no puede esperar a un fsync. Si
    la base falla, se registra y el dictado continúa: perder una fila de
    historial es irrelevante; perder el texto dictado es grave.
"""

from __future__ import annotations

import queue
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from .. import log
from ..config import project_root

ESQUEMA_VERSION = 4

_MIGRACIONES = {
    1: """
    CREATE TABLE dictados (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        creado        TEXT    NOT NULL,
        app           TEXT    NOT NULL DEFAULT '',
        titulo        TEXT    NOT NULL DEFAULT '',
        crudo         TEXT    NOT NULL,
        final         TEXT    NOT NULL,
        palabras      INTEGER NOT NULL DEFAULT 0,
        audio_s       REAL    NOT NULL DEFAULT 0,
        modelo_asr    TEXT    NOT NULL DEFAULT '',
        modelo_pulido TEXT    NOT NULL DEFAULT '',
        costo_asr     REAL    NOT NULL DEFAULT 0,
        costo_pulido  REAL    NOT NULL DEFAULT 0,
        latencia_s    REAL    NOT NULL DEFAULT 0
    );
    CREATE INDEX idx_dictados_creado ON dictados(creado);
    CREATE INDEX idx_dictados_app    ON dictados(app);

    -- Términos propios del usuario. `alias` guarda, separadas por saltos de
    -- línea, las formas en que el reconocedor los escribe mal.
    CREATE TABLE terminos (
        termino   TEXT PRIMARY KEY,
        alias     TEXT NOT NULL DEFAULT '',
        ambito    TEXT NOT NULL DEFAULT '',   -- '' = global, si no un proceso
        usos      INTEGER NOT NULL DEFAULT 0,
        activo    INTEGER NOT NULL DEFAULT 1,
        origen    TEXT NOT NULL DEFAULT 'manual',  -- manual | aprendido
        creado    TEXT NOT NULL
    );

    CREATE TABLE snippets (
        disparador TEXT PRIMARY KEY,
        expansion  TEXT NOT NULL,
        usos       INTEGER NOT NULL DEFAULT 0,
        creado     TEXT NOT NULL
    );

    -- Pares (lo que se oyó, lo que era). A partir de cierto recuento se
    -- promueven a regla dura del diccionario.
    CREATE TABLE correcciones (
        oido      TEXT NOT NULL,
        correcto  TEXT NOT NULL,
        app       TEXT NOT NULL DEFAULT '',
        veces     INTEGER NOT NULL DEFAULT 1,
        promovida INTEGER NOT NULL DEFAULT 0,
        visto     TEXT NOT NULL,
        PRIMARY KEY (oido, correcto, app)
    );

    -- Cómo escribe el usuario en cada aplicación, resumido por un LLM.
    CREATE TABLE style_cards (
        app       TEXT PRIMARY KEY,
        tarjeta   TEXT NOT NULL,
        muestras  INTEGER NOT NULL DEFAULT 0,
        generada  TEXT NOT NULL
    );
    """,
    2: """
    -- Desglose por etapa. Sin esto solo se guardaba la latencia total, y no
    -- habia forma de saber si el tiempo se iba en el ASR, en el pulido, en
    -- codificar el audio o en pegar el texto: cada ajuste era una conjetura.
    ALTER TABLE dictados ADD COLUMN t_encode_ms   REAL NOT NULL DEFAULT 0;
    ALTER TABLE dictados ADD COLUMN t_asr_ms      REAL NOT NULL DEFAULT 0;
    ALTER TABLE dictados ADD COLUMN t_pulido_ms   REAL NOT NULL DEFAULT 0;
    ALTER TABLE dictados ADD COLUMN t_inyectar_ms REAL NOT NULL DEFAULT 0;
    ALTER TABLE dictados ADD COLUMN t_otros_ms    REAL NOT NULL DEFAULT 0;
    """,
    3: """
    -- El tramo que faltaba: desde que sueltas la tecla hasta que arranca la
    -- peticion del ASR. Antes el cronometro empezaba YA dentro del ASR, asi
    -- que leer el buffer, cerrar el microfono y comprobar que hay voz no los
    -- medía nadie. Es tiempo que el usuario espera igual.
    ALTER TABLE dictados ADD COLUMN t_captura_ms REAL NOT NULL DEFAULT 0;
    """,
    4: """
    -- Cuántas veces de `veces` fueron correcciones hechas a mano en la app
    -- donde se pegó el dictado (learn/ediciones.py). Valen más que las del
    -- pulido: alguien se tomó la molestia de arreglarlo, así que maduran antes.
    ALTER TABLE correcciones ADD COLUMN manuales INTEGER NOT NULL DEFAULT 0;
    """,
}


@dataclass
class Dictado:
    crudo: str
    final: str
    app: str = ""
    titulo: str = ""
    audio_s: float = 0.0
    modelo_asr: str = ""
    modelo_pulido: str = ""
    costo_asr: float = 0.0
    costo_pulido: float = 0.0
    latencia_s: float = 0.0
    t_captura_ms: float = 0.0
    t_encode_ms: float = 0.0
    t_asr_ms: float = 0.0
    t_pulido_ms: float = 0.0
    t_inyectar_ms: float = 0.0
    t_otros_ms: float = 0.0


def ruta_db() -> Path:
    return project_root() / "dilo.db"


class Store:
    def __init__(self, ruta: Path | None = None) -> None:
        self.ruta = ruta or ruta_db()
        self._cola: queue.Queue = queue.Queue()
        self._hilo: threading.Thread | None = None
        self._parar = threading.Event()
        self._local = threading.local()
        self.error: str | None = None

    # --- conexión -----------------------------------------------------------

    def _conn(self) -> sqlite3.Connection:
        """Una conexión por hilo: los objetos de SQLite no son compartibles."""
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.ruta, timeout=5.0)
            conn.row_factory = sqlite3.Row
            # WAL permite leer mientras se escribe, que es justo lo que pasa
            # cuando el panel de costo consulta durante un dictado.
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            self._local.conn = conn
        return conn

    def migrar(self) -> None:
        conn = self._conn()
        actual = conn.execute("PRAGMA user_version").fetchone()[0]
        for version in sorted(_MIGRACIONES):
            if version > actual:
                conn.executescript(_MIGRACIONES[version])
                conn.execute(f"PRAGMA user_version = {version}")
                conn.commit()
                log.write(f"store: migrado a la versión {version}")

    # --- ciclo de vida ------------------------------------------------------

    def start(self) -> None:
        try:
            self.migrar()
        except Exception as exc:
            self.error = str(exc)
            log.write(f"store: no se pudo abrir la base — {exc}")
            return
        self._hilo = threading.Thread(target=self._bucle, name="dilo-store",
                                      daemon=True)
        self._hilo.start()

    def stop(self) -> None:
        self._parar.set()
        self._cola.put(None)
        if self._hilo is not None:
            self._hilo.join(timeout=3.0)

    def _bucle(self) -> None:
        while True:
            tarea = self._cola.get()
            if tarea is None:
                return
            fn, args = tarea
            try:
                fn(*args)
            except Exception as exc:
                # Una fila de historial perdida no vale interrumpir nada.
                log.write(f"store: fallo escribiendo — {type(exc).__name__}: {exc}")

    def _encolar(self, fn, *args) -> None:
        if self.error is None and self._hilo is not None:
            self._cola.put((fn, args))

    # --- escrituras (no bloquean) -------------------------------------------

    def guardar_dictado(self, d: Dictado) -> None:
        self._encolar(self._guardar_dictado, d)

    def _guardar_dictado(self, d: Dictado) -> None:
        conn = self._conn()
        conn.execute(
            """INSERT INTO dictados
               (creado, app, titulo, crudo, final, palabras, audio_s,
                modelo_asr, modelo_pulido, costo_asr, costo_pulido, latencia_s,
                t_captura_ms, t_encode_ms, t_asr_ms, t_pulido_ms,
                t_inyectar_ms, t_otros_ms)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (datetime.now().isoformat(timespec="seconds"), d.app, d.titulo,
             d.crudo, d.final, len(d.final.split()), d.audio_s,
             d.modelo_asr, d.modelo_pulido, d.costo_asr, d.costo_pulido,
             d.latencia_s, d.t_captura_ms, d.t_encode_ms, d.t_asr_ms,
             d.t_pulido_ms,
             d.t_inyectar_ms, d.t_otros_ms),
        )
        conn.commit()

    def anotar_correccion(self, oido: str, correcto: str, app: str = "") -> None:
        self._encolar(self._anotar_correccion, oido, correcto, app)

    def anotar_correccion_manual(self, oido: str, correcto: str, app: str = "") -> None:
        """Una corrección que hiciste a mano. Se escribe YA, en el hilo de
        quien llama: el vigilante de ediciones promueve justo después y
        necesita el par escrito (por la cola llegaría tarde)."""
        if self.error is None:
            self._anotar_correccion(oido, correcto, app, manual=True)

    def _anotar_correccion(self, oido: str, correcto: str, app: str,
                           manual: bool = False) -> None:
        conn = self._conn()
        conn.execute(
            """INSERT INTO correcciones (oido, correcto, app, veces, manuales, visto)
               VALUES (?,?,?,1,?,?)
               ON CONFLICT(oido, correcto, app) DO UPDATE SET
                 veces = veces + 1, manuales = manuales + excluded.manuales,
                 visto = excluded.visto""",
            (oido, correcto, app, 1 if manual else 0,
             datetime.now().isoformat(timespec="seconds")),
        )
        conn.commit()

    def marcar_uso_terminos(self, terminos: list[str]) -> None:
        if terminos:
            self._encolar(self._marcar_uso_terminos, terminos)

    def _marcar_uso_terminos(self, terminos: list[str]) -> None:
        conn = self._conn()
        conn.executemany(
            "UPDATE terminos SET usos = usos + 1 WHERE termino = ?",
            [(t,) for t in terminos],
        )
        conn.commit()

    # --- lecturas (síncronas, son rápidas) ----------------------------------

    def terminos(self, app: str = "") -> list[tuple[str, list[str]]]:
        """Términos activos aplicables a esa app, los más usados primero."""
        if self.error:
            return []
        try:
            filas = self._conn().execute(
                """SELECT termino, alias FROM terminos
                   WHERE activo = 1 AND (ambito = '' OR ambito = ?)
                   ORDER BY usos DESC, termino""",
                (app,),
            ).fetchall()
        except Exception:
            return []
        return [(f["termino"], [a for a in f["alias"].split("\n") if a])
                for f in filas]

    def snippets(self) -> list[tuple[str, str]]:
        if self.error:
            return []
        try:
            filas = self._conn().execute(
                "SELECT disparador, expansion FROM snippets ORDER BY usos DESC"
            ).fetchall()
        except Exception:
            return []
        return [(f["disparador"], f["expansion"]) for f in filas]

    def style_card(self, app: str) -> str:
        if self.error or not app:
            return ""
        try:
            fila = self._conn().execute(
                "SELECT tarjeta FROM style_cards WHERE app = ?", (app,)
            ).fetchone()
        except Exception:
            return ""
        return fila["tarjeta"] if fila else ""

    def ultimo_dictado(self) -> sqlite3.Row | None:
        if self.error:
            return None
        try:
            return self._conn().execute(
                "SELECT * FROM dictados ORDER BY id DESC LIMIT 1"
            ).fetchone()
        except Exception:
            return None

    def resumen_costo(self, dias: int = 30) -> list[sqlite3.Row]:
        if self.error:
            return []
        desde = (datetime.now() - timedelta(days=dias)).isoformat(timespec="seconds")
        try:
            return self._conn().execute(
                """SELECT substr(creado, 1, 10) AS dia,
                          COUNT(*)            AS dictados,
                          SUM(palabras)       AS palabras,
                          SUM(audio_s)        AS audio_s,
                          SUM(costo_asr)      AS costo_asr,
                          SUM(costo_pulido)   AS costo_pulido
                   FROM dictados WHERE creado >= ?
                   GROUP BY dia ORDER BY dia DESC""",
                (desde,),
            ).fetchall()
        except Exception:
            return []

    def correcciones_maduras(self, minimo: int = 3,
                             minimo_manual: int = 2) -> list[sqlite3.Row]:
        """Pares vistos suficientes veces como para volverse regla dura.

        Del pulido hacen falta `minimo` en una misma app. Las que corregiste a
        mano se suman entre apps y bastan `minimo_manual`: «jason» → «JSON»
        corregido en Notas y luego en Claude ya es el mismo patrón.

        `promovida`: 0 pendiente, 1 ya es término, 2 rechazada desde la ventana
        («No aprender esto»). Las correcciones van por app, así que un rechazo
        en una app tiene que bloquear el mismo par en TODAS: si no, la primera
        app nueva donde se repita lo volvería a aprender.
        """
        if self.error:
            return []
        try:
            return self._conn().execute(
                """SELECT oido, correcto, MAX(veces) AS veces FROM correcciones c
                   WHERE promovida = 0
                     AND (veces >= ?
                          OR (SELECT SUM(m.manuales) FROM correcciones m
                              WHERE m.oido = c.oido
                                AND m.correcto = c.correcto) >= ?)
                     AND NOT EXISTS (
                       SELECT 1 FROM correcciones r
                       WHERE r.oido = c.oido AND r.correcto = c.correcto
                         AND r.promovida = 2)
                   GROUP BY oido, correcto
                   ORDER BY veces DESC""",
                (minimo, minimo_manual),
            ).fetchall()
        except Exception:
            return []
