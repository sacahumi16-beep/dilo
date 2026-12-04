# Reglas de diseño de la interfaz de Dilo

> Para cualquier agente o persona que toque la ventana de Dilo (`src/dilo/ui/app.html`)
> o diseñe pantallas nuevas. Se aplican **siempre**, salvo una instrucción directa de
> Samuel para un caso concreto; si te saltas una, deja escrito cuál y por qué.
>
> Derivan del SOP global de la bóveda (`Sistema/SOP_Anti_Vibe_Coded.md`), adaptado a una
> app de escritorio oscura. Maqueta de referencia: «Maqueta centro de control Dilo»
> (artifact privado de Samuel).

## 0. Dónde corre

La ventana es HTML dentro de **pywebview**, que en Windows usa **Edge WebView2**
(Chromium actual). Se puede usar CSS moderno: grid, subgrid, `clamp()`, `text-wrap`,
`:focus-visible`, `scrollbar-color`. No hay que soportar otros navegadores.

La ventana corre en **su propio proceso** y habla con Python por el puente `js_api`
(`src/dilo/ui/settings.py`). Nunca abras un puerto para comunicarla con el dictado:
dispara el aviso del cortafuegos de Windows.

## 1. Tokens: un solo sitio para cada valor

Todo color, medida y duración sale de estas variables. Si necesitas un valor que no
está, añádelo aquí primero; no escribas hexadecimales ni píxeles sueltos en un módulo.

```css
:root{
  /* Color: matiz cálido del orbe. Nunca #000 ni #fff. */
  --bg:#171613; --panel:#201e1a; --panel2:#26241f; --border:#35322c;
  --text:#eceae6; --muted:#a8a399;            /* muted pasa 4.5:1 sobre --panel */
  --accent:#e0834f; --accent-text:#1a0f07; --accent-soft:#2c2219;
  --ok:#6cc39a; --bad:#f0a090; --bad-soft:#3a201b;

  /* Controles: UNA sola altura para botones y campos. */
  --ctl-h:44px;
  --btn-w:200px;        /* acciones principales de una pantalla o tarjeta */
  --btn-w-sm:120px;     /* acciones de fila: Copiar, Editar, Borrar, Escuchar */
  --radius:10px; --radius-ctl:7px;

  /* Espaciado: base 4 y escala 4·8·12·16·24·40·64. */
  --s1:4px; --s2:8px; --s3:12px; --s4:16px; --s5:24px; --s6:40px; --s7:64px;

  /* Movimiento */
  --ease:cubic-bezier(0.32,0.72,0,1);
}
```

## 2. Botones: una sola escala

Esta es la regla que más se rompe, y la que más se nota.

- **Alto fijo** `height: var(--ctl-h)`, nunca `min-height` ni padding vertical. Un botón
  mide lo mismo tenga una palabra o cuatro.
- **Ancho fijo por token**: `--btn-w` para acciones principales y `--btn-w-sm` para
  acciones de fila. **Todos los botones de un mismo grupo usan el mismo token**: nunca un
  «Copiar» estrecho al lado de un «Pegar de nuevo» ancho.
- El texto va centrado, en una línea (`white-space: nowrap`), con
  `overflow: hidden; text-overflow: ellipsis` de seguro. Si una etiqueta no cabe, **se
  acorta la etiqueta**, no se ensancha el botón. Etiquetas de 1 a 3 palabras, verbo
  primero: «Copiar», «Reintentar», «Agregar al diccionario».
- Tres variantes y ninguna más: **principal** (fondo `--accent`), **secundario**
  (`--panel2` con borde) y **peligro** (para Borrar; borde `--bad`). Máximo un botón
  principal por tarjeta.
- Un grupo de botones es `display:flex; flex-wrap:wrap; gap:var(--s2)`. Al estrecharse
  la ventana, los botones bajan de línea; nunca se encogen ni se deforman.
- Campo y botón en la misma fila miden igual de alto (los dos usan `--ctl-h`).

## 3. Contenedores que no se desbordan

- Todo hijo de flex o grid que lleve texto tiene `min-width: 0`. Sin eso, una palabra
  larga empuja la tarjeta fuera de la ventana.
- El texto que viene del usuario (dictados, términos, errores) lleva
  `overflow-wrap: anywhere`. En listas, los dictados se cortan a 2 líneas
  (`-webkit-line-clamp: 2`) y se ven enteros al abrir el elemento.
- Las tablas van dentro de una caja con `overflow-x: auto`; la página nunca tiene
  desplazamiento horizontal.
- Rejillas fluidas con `repeat(auto-fit, minmax(<mínimo>, 1fr))`; nada de columnas fijas
  que no caben a 900 px.
- **Ancho mínimo de la ventana: 760 px.** A partir de ahí todo debe caber sin cortes. Por
  debajo, la barra lateral pasa arriba (`flex-wrap`).
- Los párrafos se limitan a `max-width: 68ch`; los títulos usan `text-wrap: balance`.
- Las cifras van con `font-variant-numeric: tabular-nums` para que no bailen al cambiar.

## 4. Controles: nada nativo del navegador

- Prohibido el `<select>` nativo, los `<input type="date|range|color">`, las casillas y
  radios nativos, y `alert()` / `confirm()` / `prompt()`. Se dibujan con los tokens:
  lista desplegable propia (patrón WAI-ARIA *listbox*), el interruptor `.sw` que ya
  existe, y un diálogo propio para confirmar borrados.
- Los campos de texto miden `--ctl-h` de alto y tienen foco visible en `--accent`.
- Barras de desplazamiento finas y del color de la marca:
  `scrollbar-width: thin; scrollbar-color: var(--border) transparent`.

## 5. Estados y movimiento

- Todo lo que se pulsa tiene `:hover`, `:active`, `:focus-visible` y `:disabled`. El foco:
  `outline: 2px solid var(--accent); outline-offset: 2px`.
- Transiciones por propiedad (`background-color`, `transform`), 120–160 ms, con
  `var(--ease)`. Nunca `transition: all`. Al presionar: `transform: translateY(.5px) scale(.99)`.
- Respetar `@media (prefers-reduced-motion: reduce)`.
- Cada lista tiene diseñado su **estado vacío** («No hay dictados fallidos. Todo va
  bien.»), su estado de **carga** y su estado de **error**. Nunca una tabla vacía sin texto.

## 6. Tipografía

- Una sola familia: `"Segoe UI", system-ui, sans-serif`. Monoespaciada solo para atajos y
  formas mal oídas (`Consolas`).
- Escala: título de pantalla 22 px / 600 / `-0.012em`; cifra destacada 26 px / 600;
  cuerpo 14.5 px / 1.5; secundario 12.5–13.5 px; etiqueta en mayúsculas 12 px con
  `letter-spacing: .08em`.

## 7. Texto de la interfaz

- Español de Colombia, tuteo, frases cortas. El usuario es quien dicta; Dilo habla en
  primera persona solo en avisos («Te aviso cuando…»).
- **No se nombra a ningún competidor.** Para comparar precios se dice «una herramienta de
  dictado por suscripción de US$15 al mes». (El README sí lo nombra: es documentación, no
  interfaz.)
- Cifras reales, nunca de relleno. Si un dato no existe aún, se muestra el estado vacío,
  no un número inventado.
- Errores en lenguaje humano y con causa: «Sin saldo suficiente en OpenRouter (402)», no
  «HTTPStatusError».

## 8. Seguridad de los datos en la interfaz

- La llave de OpenRouter **nunca se muestra entera**: solo el principio y el final
  (`sk-or-v1-384…8dd`). Se guarda en `.env`; la interfaz no la escribe en ningún otro sitio.
- Guardar el diccionario desde la interfaz **no puede borrar** campos que la interfaz no
  muestra (`nota`, abreviaturas, comentarios). Si no sabe editarlos, los conserva.

## 9. Antes de dar por terminada una pantalla

1. ¿Todos los botones de la vista miden el mismo alto, y los de cada grupo el mismo ancho?
2. ¿A 760 px de ancho cabe todo, sin desplazamiento horizontal?
3. ¿Un dictado de 300 palabras sin espacios rompe alguna tarjeta?
4. ¿Hay algún `<select>`, casilla nativa o `confirm()`?
5. ¿Están diseñados el estado vacío y el de error?
6. ¿Se puede usar con teclado, con el foco siempre visible?
