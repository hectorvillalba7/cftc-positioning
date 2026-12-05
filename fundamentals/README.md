# Especificación del registro de fundamentales FX · v0.1

2 dic 2026 · Código: `fundamentals/schemas.py` (Pydantic 2). Ejemplos validados: `fundamentals/ejemplos.json`.

Desde la raíz del repo:

    pip install -r requirements.txt
    python -m fundamentals.ejemplos          # regenera los ejemplos y prueba las reglas
    python -m fundamentals.schemas --check fundamentals/ejemplos.json
    python -m fundamentals.schemas --export schemas/   # JSON Schema para los agentes

## Principios

- Se evalúan los campos con escala, no el texto. El texto explica el porqué; los campos se comparan con lo que hizo el precio.
- Solo se añade, nunca se corrige. Una corrección entra como registro nuevo; el historial de Git prueba que nada se editó después.
- Esquema y prompt van versionados (`schema_version`, `prompt_version`). Solo se comparan lecturas de la misma versión.
- Los campos marcados `filled_by: code` los rellena el código (calendario, mercado de tipos, precios, web COT). El resto lo escribe un agente y se valida antes de guardarse.

## Registros

| Tipo (`record_type`) | Uno por | Lo escribe | Campos que luego se miden |
| --- | --- | --- | --- |
| `currency_sheet` (ficha) | divisa y lectura | agente + código | Puntuaciones por bloque, áreas de la economía, rachas de sorpresas, postura del banco central, probabilidades de la próxima reunión, narrativa |
| `pair_verdict` (veredicto) | par con max out y lectura | agente + código | Lado saturado, estado del motivo, nivel de descuento, mercado frente a agente, catalizador, escenario |
| `event_pre` | dato, reunión o discurso, antes (si la fuente lo da antes) | código | Consenso tal como estaba, anterior, pares con max out |
| `event_post` | dato publicado; puede repetirse con la reacción ya calculada (vale el último) | código | Consenso y dato real de la misma fuente, sorpresa bruta y en σ, reacción en H4 frente al NewsPivot, señal |
| `trade` | operación cerrada | tú | Escenario al entrar, señal tras el evento, resultado en R |

Todos llevan `record_id` (`<tipo>:<clave>:<AAAAMMDDTHHMMZ>`), `as_of` en UTC, `model`, `prompt_version` y `sources`.

## Escalas

| Campo | Valores |
| --- | --- |
| Puntuaciones (bloques, áreas, postura del banco central) | −2 a +2: negativo debilita la divisa, positivo la refuerza. Postura: −2 muy paloma, +2 muy halcón |
| Tendencia de un área | improving · stable · worsening |
| Estado del motivo | strengthening (se refuerza) · stalling (se estanca) · reversing (se gira) |
| Desgaste de la narrativa | fresh · mature · stale |
| Nivel de descuento | not_priced · partly · fully |
| Escenario | 1 esperar · 2 rumor y hecho · 3 sumarse al giro |
| Brecha del bono (`gap_bp`) | Bono a 2 años menos tipo oficial, en puntos básicos: positiva = subidas descontadas, negativa = recortes |
| Señal tras el evento | reversal_signal · join_reversal · wait · watch_profit_taking |
| Sorpresa | (real − consenso) / σ de las sorpresas anteriores del mismo dato, con signo para la divisa. La σ se calcula con lo registrado (mínimo 6 publicaciones); hasta entonces solo hay sorpresa bruta. En línea si es menor de 1σ en valor absoluto (`IN_LINE_SIGMA`, a calibrar) |

## Reglas que el validador rechaza

- Ficha: falta o se repite un área; la brecha del bono no cuadra con sus dos tipos; el banco central no es el de la divisa; la puntuación del bloque banco central no coincide con la postura; la puntuación de narrativa contradice su efecto; las probabilidades de la reunión no suman 1.
- Veredicto: motivo que se gira sin escenario 3, o escenario 3 sin motivo que se gira; escenario 2 sin estar totalmente descontado; escenarios 2 y 3 sin catalizador; catalizador de una divisa ajena al par.
- Evento publicado: la sorpresa bruta no es real − consenso; el signo de la sorpresa en σ no cuadra con el dato.
- Todos: campos que no existen, fechas sin zona horaria, fuentes citadas que no están en `sources`, un `record_id` que ya existe.

## Regla del NewsPivot (la aplica el código)

| Sorpresa frente al lado saturado | ¿El precio cierra en H4 más allá del NewsPivot en la dirección de la sorpresa y se queda? | Señal |
| --- | --- | --- |
| A favor | No, o vuelve a cruzarlo | reversal_signal (buena noticia, mal precio) |
| A favor | Sí | wait (el motivo sigue mandando) |
| En contra | Sí | join_reversal |
| En contra | No, o vuelve a cruzarlo | wait (el lado saturado aguanta) |
| En línea | — | watch_profit_taking (rumor y hecho) |

## Dónde se guarda

- `registro/<tipo>/<AAAA-MM>.jsonl`, una línea por registro, escrita con `append_record`.
- Tu repo `cftc-positioning` es público. Fichas, veredictos y eventos pueden ir ahí; tus operaciones y el texto completo de las fuentes, en un repo privado (en el registro público, solo título y URL de cada fuente).
- La web lee `docs/data/fundamentals/latest.json`, generado con las últimas líneas de cada tipo.

## Evaluación mensual

1. ¿Separan los escenarios? Retorno a 5 y 10 días contra el lado saturado tras el catalizador, y MFE/MAE en H4, por escenario.
2. ¿Está calibrado el agente de bancos centrales? Brier score de `p_agent` (y, en la Fed, frente a `p_market`).
3. ¿Funciona la señal tras el evento? Qué hizo el precio después de cada `reversal_signal` y `join_reversal`.
4. ¿Ganas más por escenario? R medio de tus operaciones por `scenario_at_entry`.

Todo se valida hacia delante: el registro empieza el primer día que corren los agentes y la evaluación usa solo lo que se guardó en su momento. No hay backtest histórico, porque un modelo ya conoce lo que pasó en los años anteriores a su entrenamiento.

## Mercado de tipos

- **Fed:** `p_market` sale de los futuros de fed funds por contrato (probabilidad por reunión, como FedWatch).
- **Resto de bancos:** `p_market` queda vacío. En su lugar, `market_gauge` (en la ficha) y `gauges` (en el veredicto) guardan el bono a 2 años frente al tipo oficial: `gap_bp` por encima de cero = el mercado descuenta subidas; por debajo, recortes. Es la opción gratuita; se revisa con la evaluación mensual.

## Recolector del calendario

`fundamentals/calendario.py`, cada hora en días laborables (workflow «Calendario de fundamentales»):

- Lee el calendario de Myfxbook y añade a `registro/eventos/AAAA-MM.jsonl` cada dato publicado de las nueve divisas con impacto alto o medio: consenso, anterior, dato real y sorpresa bruta. La sorpresa en σ aparece cuando el mismo dato tiene 6 publicaciones anteriores en el registro.
- Los datos nacionales del euro llevan el país en el identificador (`2026-12-02_EUR_spain-unemployment-change`); los de la eurozona, no.
- Descarta inventarios de la EIA, hipotecas, subastas y datos sin consenso.
- Escribe la agenda de la semana de Forex Factory en `docs/data/fundamentals/agenda.json`, para la web. Esa vista se reescribe; el registro no.

Pruebas sin red: `python -m fundamentals.prueba_calendario`.

## Recolector del mercado de tipos

`fundamentals/tipos.py`, cada día laborable a las 07:05 UTC (workflow «Mercado de tipos de fundamentales»). Calcula la brecha `gap_bp` = (bono a 2 años − tipo oficial) × 100 de cada banco y la añade a `registro/mercado/AAAA-MM.jsonl` (una línea por banco y día de dato). La última lectura, con el estado de cada fuente, va a `docs/data/fundamentals/tipos.json`.

| Banco | Tipo oficial | Bono a 2 años | Estado |
| --- | --- | --- | --- |
| Fed | FRED, rango objetivo (punto medio) | FRED `DGS2` | Funciona |
| BCE | API del BCE, facilidad de depósito | API del BCE, curva euro AAA a 2 años | Funciona (la API da 503 a ratos: un reintento) |
| BoE | Base de datos del BoE, `IUDBEDR` | Curva nominal diaria del BoE (spot a 2 años) | Funciona |
| BoJ | Punto de partida + decisiones del calendario | Ministerio de Finanzas, JGB a 2 años | Funciona |
| SNB | Portal de datos del SNB, `snbgwdzid` | Emisión de la Confederación más cercana a 2 años (`rendoeid`) | Funciona |
| BoC | Valet, `V39079` | Valet, `BD.CDN.2YR.DQ.YLD` | Funciona |
| RBA | Tabla F1, `FIRMMCRTD` | Tabla F2, `FCMYGBAG2D` | Funciona |
| RBNZ | Punto de partida + decisiones del calendario | — | Pendiente: la web del RBNZ bloquea la descarga desde GitHub (403) |
| Banxico | Punto de partida + decisiones del calendario | — | Pendiente: la API SIE de Banxico necesita un token gratuito |

El tipo oficial sale, por orden, de la API del banco, de la última decisión registrada por el calendario o del punto de partida de `fundamentals/tipos_oficiales.json` (cada entrada dice su fuente). Un bono con más de 10 días no se usa.

## Agente de fichas

`fundamentals/fichas.py`, cada día laborable a las 07:35 UTC (workflow «Fichas de fundamentales»), después del calendario y del mercado de tipos.

- Para cada divisa reúne los datos publicados de los últimos 21 días, la agenda que viene, la brecha del bono, lo último de su banco central (RSS oficiales y discursos del BIS, con el texto de las dos piezas más recientes), los titulares de los últimos 3 días y su ficha anterior.
- Llama a Claude Code con la suscripción (`claude -p`, modelo `sonnet`, sin herramientas, con el esquema de la ficha como salida obligatoria y un tope de seguridad de 1 $ equivalente por llamada). Instrucciones del agente: `fundamentals/prompts/ficha_sistema.md`.
- Completa los campos del código, reconstruye las fuentes desde la lista que se le dio (nunca guarda una URL escrita por el agente), valida y añade la ficha a `registro/fichas/AAAA-MM.jsonl`. Si la ficha no valida, reintenta una vez con el error.
- Si se alcanza el límite del plan, para y no sigue con las demás divisas.

A mano: Actions → «Fichas de fundamentales» → Run workflow. Se puede limitar a unas divisas (`AUD`) o marcar «simular» para medir la entrada sin llamar a Claude. Necesita el secreto `CLAUDE_CODE_OAUTH_TOKEN` (se genera con `claude setup-token`). Antes de leer, el workflow limpia el token (saltos de línea, espacios o comillas que se cuelan al copiarlo de la terminal) y lo prueba con una llamada mínima; si no vale, para con un error que lo dice.

Pruebas sin red ni Claude: `python -m fundamentals.prueba_fichas`.

## Consumo

Cada llamada deja una línea en `registro/consumo/AAAA-MM.jsonl` con los tokens (entrada, salida, caché), el coste equivalente a precio de API que estima Claude Code, la duración y si hubo error. `docs/data/fundamentals/consumo.json` resume cada lectura y la media de las lecturas completas.

Con la suscripción no se paga por llamada, y el token de `setup-token` no permite leer el porcentaje del plan desde GitHub. Para saber cuántas lecturas caben:

1. Mira el porcentaje del límite semanal antes de la primera lectura (Claude Code: `/usage`; o el uso del plan en la configuración de Claude).
2. Lanza una lectura a mano y vuelve a mirarlo.
3. Lecturas por semana que caben ≈ margen semanal que quieras dedicarle ÷ porcentaje que consumió una lectura. Las lecturas diarias son 5 por semana.

Medida en simulación (5 dic 2026, fuentes reales): unos 67.500 tokens de entrada por lectura completa de las nueve divisas, entre 3.400 (MXN) y 13.900 (USD) por divisa.

## Pendiente

- Bono a 2 años del RBNZ y de Banxico (ver la tabla del mercado de tipos).
- Probabilidad por reunión de la Fed con futuros de fed funds (`p_market`).
- Reacción del precio tras cada dato (NewsPivot): necesita el lado saturado de cada par, que da el veredicto del agente.
- Agente de veredictos para los pares con max out.
- MXN: sin RSS de Banxico ni datos recientes en el calendario, su ficha tiene poca información.
