"""Reintentar un dictado fallido desde la ventana de ajustes.

Dilo reintenta y PEGA desde la bandeja (`_reintentar_ultimo`). Esto es lo
mismo pero sin pegar: corre en el proceso de la ventana, donde el cursor no está
en ningún documento, así que el texto se guarda y se muestra para copiarlo.

Recorre las mismas etapas que un dictado normal, en el mismo orden: limpiar lo
que no es español ni inglés, pulir con el diccionario, abreviaturas y fechas. Se
quedan fuera el Command Mode (no hay nada anterior que reescribir) y el filtro
de alucinaciones, porque aquí lo que sale lo lee una persona antes de usarlo.
"""

from __future__ import annotations

import time

from .asr.openrouter_stt import OpenRouterSTT
from .audio.encode import has_speech, limpiar_cjk
from .config import load_config
from .format import fechas as fmt_fechas, literales
from .format.pipeline import Formatter
from .learn import dictionary
from .store import fallidos
from .store.db import Dictado, Store


def recuperar(ident: str) -> dict:
    """{"ok", "texto"} o {"error", "motivo"}. Nunca lanza."""
    m = fallidos.meta(ident)
    audio = fallidos.cargar(ident)
    if m is None or audio is None:
        return {"error": "Ese dictado ya no está: se recuperó o se borró."}
    samples, sr = audio
    cfg = load_config()
    if not cfg.openrouter.api_key:
        return {"error": "Falta la llave de OpenRouter: conéctala en Mi cuenta."}

    habla, _ = has_speech(samples)
    if not habla:
        return {"error": "En este audio no se oye a nadie hablar."}

    asr = OpenRouterSTT(
        api_key=cfg.openrouter.api_key,
        model=cfg.openrouter.stt_model,
        language=cfg.openrouter.language,
        timeout_s=cfg.openrouter.timeout_s,
        upload_mode=cfg.openrouter.upload_mode,
        codec=cfg.audio.codec,
        fallback_model=cfg.openrouter.fallback_model,
        hedge_s=cfg.openrouter.hedge_s,
        proveedores=cfg.openrouter.stt_proveedores,
        reintento_s=cfg.openrouter.reintento_s,
        reintento_hasta_s=cfg.openrouter.reintento_hasta_s,
    )
    t0 = time.perf_counter()
    try:
        r = asr.transcribe(samples, sr)
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        fallidos.actualizar(ident, error=error[:400],
                            motivo=fallidos.motivo_legible(error),
                            intentos=int(m.get("intentos", 0)) + 1)
        return {"error": fallidos.motivo_legible(error), "motivo": error[:200]}
    finally:
        asr.close()

    crudo, _ = limpiar_cjk(r.text)
    if not crudo:
        return {"error": "El reconocedor no devolvió texto para este audio."}

    app, titulo = m.get("app", ""), m.get("titulo", "")
    texto, pulido = crudo, None
    store = Store()
    store.start()
    if store.error:
        store = None
    try:
        if cfg.format.enabled:
            fmt = Formatter(
                api_key=cfg.openrouter.api_key, model=cfg.format.model,
                provider=cfg.format.provider, timeout_s=cfg.format.timeout_s,
                max_tokens=cfg.format.max_tokens,
                temperature=cfg.format.temperature,
                reasoning_effort=cfg.format.reasoning_effort,
            )
            fmt.timeout_s = min(15.0, max(3.0, 2.0 + 0.07 * len(crudo.split())))
            try:
                pulido = fmt.format(
                    crudo, process=app, title=titulo,
                    dictionary=dictionary.para_prompt(
                        store, app, crudo, cfg.store.max_terminos_prompt),
                    snippets=dictionary.snippets_para_prompt(store),
                    style_card=store.style_card(app) if store else "",
                )
                texto = pulido.text or crudo
            finally:
                fmt.close()

        _t, _s, abrevs, err = dictionary.cargar()
        if cfg.format.abreviaturas and not err:
            texto = literales.aplicar(texto, literales.compilar(abrevs))
        if cfg.format.fechas:
            texto = fmt_fechas.aplicar(texto, cfg.format.formato_fecha)
        if store is not None:
            texto = literales.mayuscula_inicial(
                texto, [t for t, _a in store.terminos(app)])

        if store is not None:
            store.guardar_dictado(Dictado(
                crudo=crudo, final=texto, app=app, titulo=titulo,
                audio_s=len(samples) / sr if sr else 0.0,
                modelo_asr=r.model,
                modelo_pulido=pulido.model if pulido else "",
                costo_asr=r.cost_usd or 0.0,
                costo_pulido=(pulido.cost_usd or 0.0) if pulido else 0.0,
                latencia_s=time.perf_counter() - t0,
            ))
    finally:
        if store is not None:
            store.stop()

    fallidos.actualizar(ident, estado="recuperado", texto=texto)
    return {"ok": True, "texto": texto}
