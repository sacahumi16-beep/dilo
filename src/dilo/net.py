"""Un tope de tiempo que de verdad sea un tope.

El plazo de httpx NO es un límite total: es un límite *por operación de
lectura*. Cada trozo de respuesta que llega reinicia el reloj. OpenRouter
manda relleno periódico para que la conexión no se caiga mientras el modelo
genera, así que ese reloj se reinicia una y otra vez y el total no lo acota
nadie.

Medido, con la conexión ya caliente y `timeout=0.8`:

    1. cortada en  0.81 s — ReadTimeout
    2. COMPLETADA en 33.58 s          <-- con un plazo de 0,8 segundos
    3. cortada en  0.80 s — ReadTimeout

Esa segunda línea es el motivo de que el registro tenga un `pulir: ok en
43823 ms` con un presupuesto de 2,5 s, y transcripciones de 31 s con un plazo
de 12. El código llevaba meses calculando plazos proporcionales que nunca se
aplicaron.

La solución es leer la respuesta en trozos y mirar el reloj entre trozo y
trozo. Sigue haciendo falta pasarle el plazo a httpx —así se corta también
cuando el servidor no manda absolutamente nada—, pero ya no es lo único.
"""

from __future__ import annotations

import time

import httpx


class PlazoAgotado(httpx.TimeoutException):
    """Se acabó el tiempo total, no el de un trozo suelto.

    Hereda de la excepción de httpx a propósito: quien ya distinguía un
    timeout de un error del servidor para decidir si reintenta lo sigue
    haciendo bien sin cambiar nada.
    """


def post(cliente: httpx.Client, url: str, *, plazo_s: float,
         **kwargs) -> httpx.Response:
    """POST con un tope de reloj de pared real.

    `plazo_s` cuenta desde antes de conectar hasta el último byte del cuerpo.
    Si se agota, se corta la respuesta y se lanza `PlazoAgotado`.
    """
    fin = time.perf_counter() + plazo_s
    # El plazo por operación se mantiene: corta el caso de un servidor mudo
    # sin tener que esperar a que expire el total.
    kwargs.setdefault("timeout", plazo_s)

    with cliente.stream("POST", url, **kwargs) as resp:
        trozos: list[bytes] = []
        for trozo in resp.iter_bytes():
            trozos.append(trozo)
            if time.perf_counter() > fin:
                resp.close()
                raise PlazoAgotado(
                    f"el servidor tardó más de {plazo_s:.1f} s en terminar "
                    f"de responder")
        cuerpo = b"".join(trozos)

    # `stream()` no rellena `.content`, y quien llama espera poder hacer
    # resp.json() y resp.raise_for_status() como con un post normal.
    #
    # Las cabeceras de codificación se quitan porque `iter_bytes()` YA
    # descomprimió: dejarlas hace que httpx intente descomprimir otra vez y
    # reviente con "incorrect header check". Y `content-length` ya no cuadra
    # con el cuerpo descomprimido.
    cabeceras = [(k, v) for k, v in resp.headers.multi_items()
                 if k.lower() not in ("content-encoding", "content-length")]
    return httpx.Response(
        status_code=resp.status_code,
        headers=cabeceras,
        content=cuerpo,
        request=resp.request,
    )
