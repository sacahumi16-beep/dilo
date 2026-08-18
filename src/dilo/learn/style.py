"""Style cards: cómo escribe el usuario en cada aplicación.

Es la versión personal del fine-tune de Wispr Flow. Ellos reentrenan sobre
millones de usuarios y obtienen un promedio; aquí se modela a una sola persona,
que para el caso es más preciso.

Cada N dictados en una app, un LLM barato resume el estilo observado en unas
100 palabras. Esa tarjeta viaja en el prompt del pulido para esa app.

Salvaguardas contra que una racha rara envenene la tarjeta:
  * se generan a partir de al menos MIN_MUESTRAS dictados, no de dos;
  * se toman los últimos N, así una etapa vieja se diluye sola;
  * si la tarjeta sale sospechosamente larga o corta, se descarta y se conserva
    la anterior.
"""

from __future__ import annotations

from datetime import datetime

from .. import log

MIN_MUESTRAS = 12          # por debajo de esto no hay patrón, hay ruido
CADA = 25                  # se regenera cada tantos dictados nuevos en esa app
MUESTRAS = 30              # cuántos dictados recientes se le enseñan al modelo

SYSTEM = """\
Analizas cómo escribe una persona concreta y produces una ficha de estilo breve
para guiar a un corrector de transcripciones.

Recibes ejemplos reales de texto que esta persona dictó en una aplicación.
Describe SOLO lo observable: longitud de frase, registro (formal o informal),
si tutea o no, si saluda o va directo, uso de signos, si mezcla idiomas, si usa
jerga técnica, si escribe en párrafos o en líneas sueltas.

Reglas:
- Máximo 60 palabras. Es una pista para otro modelo, no un ensayo.
- Describe, no recomiendes. Nada de "debería".
- No inventes lo que no veas en los ejemplos.
- Si los ejemplos son muy variados, dilo en vez de forzar un patrón.
- Responde solo con la ficha, sin preámbulo.\
"""


def toca_regenerar(store, app: str) -> bool:
    if store is None or store.error or not app:
        return False
    try:
        conn = store._conn()
        total = conn.execute(
            "SELECT COUNT(*) AS n FROM dictados WHERE app = ?", (app,)
        ).fetchone()["n"]
        if total < MIN_MUESTRAS:
            return False
        fila = conn.execute(
            "SELECT muestras FROM style_cards WHERE app = ?", (app,)
        ).fetchone()
        if fila is None:
            return True
        return total - fila["muestras"] >= CADA
    except Exception:
        return False


def generar(store, formatter, app: str) -> str:
    """Genera y guarda la ficha de estilo. Devuelve la ficha, o "" si no salió.

    Se llama en un hilo aparte y nunca en el camino del dictado: tarda lo que
    tarde y no puede añadir latencia.
    """
    if store is None or formatter is None or not app:
        return ""
    try:
        filas = store._conn().execute(
            "SELECT final FROM dictados WHERE app = ? ORDER BY id DESC LIMIT ?",
            (app, MUESTRAS),
        ).fetchall()
    except Exception:
        return ""
    if len(filas) < MIN_MUESTRAS:
        return ""

    ejemplos = "\n---\n".join(f["final"] for f in filas if f["final"].strip())
    if not ejemplos.strip():
        return ""

    try:
        resp = formatter._client.post("/chat/completions", json={
            "model": formatter.model,
            "messages": [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content":
                    f"Aplicación: {app}\n\nEjemplos de lo que dictó "
                    f"aquí:\n\n{ejemplos[:6000]}"},
            ],
            "temperature": 0.2,
            "max_tokens": 200,
        })
        resp.raise_for_status()
        tarjeta = (resp.json()["choices"][0]["message"]["content"] or "").strip()
    except Exception as exc:
        log.write(f"style: no pude generar la ficha de {app} — {exc}")
        return ""

    # Una ficha absurda es peor que ninguna: contaminaría todos los dictados
    # siguientes en esa aplicación.
    if not 20 <= len(tarjeta) <= 700:
        log.write(f"style: ficha descartada para {app} ({len(tarjeta)} chars)")
        return ""

    try:
        conn = store._conn()
        total = conn.execute(
            "SELECT COUNT(*) AS n FROM dictados WHERE app = ?", (app,)
        ).fetchone()["n"]
        conn.execute(
            """INSERT INTO style_cards (app, tarjeta, muestras, generada)
               VALUES (?,?,?,?)
               ON CONFLICT(app) DO UPDATE SET
                 tarjeta = excluded.tarjeta,
                 muestras = excluded.muestras,
                 generada = excluded.generada""",
            (app, tarjeta, total, datetime.now().isoformat(timespec="seconds")),
        )
        conn.commit()
    except Exception as exc:
        log.write(f"style: no pude guardar la ficha de {app} — {exc}")
        return ""

    log.write(f"style: ficha nueva para {app} ({total} dictados): {tarjeta[:70]}")
    return tarjeta
