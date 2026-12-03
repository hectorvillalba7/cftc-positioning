# Fuentes de los agentes de fundamentales

Comprobadas el 2 dic 2026 desde GitHub Actions, el mismo entorno donde
correrán los agentes, con `fundamentals/sondeo/sondeo.py`. El detalle de
cada petición está en `fundamentals/sondeo/resultado.md`. Para volver a
comprobarlas: Actions → "Sondeo de fuentes de fundamentales" → Run workflow.

## Resumen

| Bloque | Fuente | Estado |
| --- | --- | --- |
| Calendario: agenda y consenso | Forex Factory, feed semanal JSON | Funciona |
| Calendario: dato real | Myfxbook, calendario RSS | Funciona |
| Calendario: eventos de la Fed | Fed, `calendar.json` | Funciona |
| Mercado de tipos: Fed | Futuros de fed funds por contrato (yfinance) y FRED | Funciona |
| Mercado de tipos: resto | Rentabilidad oficial a 2 años frente al tipo oficial | 6 de 8 bancos; aproximación gratuita (decidido) |
| Bancos centrales | RSS oficiales de 8 bancos y del BIS; página de anuncios de Banxico | Funciona |
| Noticias y narrativa | investingLive y Investing.com | Funciona |
| Precios para el NewsPivot | yfinance, velas de 1 hora | Funciona |

## Calendario

- **Agenda y consenso:** `https://nfs.faireconomy.media/ff_calendar_thisweek.json`.
  Semana en curso, 107 eventos en la prueba, con `title`, `country`,
  `date`, `impact`, `forecast` y `previous`. No trae el dato real. Se
  guarda como `event_pre` antes de cada publicación, para tener el
  consenso tal como estaba.
- **Dato real:** `https://www.myfxbook.com/rss/forex-economic-calendar-events`.
  83 eventos en la prueba; la descripción de todos incluye los campos de
  dato real, consenso y anterior. Cubre una ventana corta, así que hay que leerlo cada hora
  en días laborables para no perder publicaciones. Alimenta `event_post`.
- **Eventos de la Fed:** `https://www.federalreserve.gov/json/calendar.json`
  (2.620 entradas: reuniones, actas, discursos).
- **Histórico:** no se usa para backtest (la verificación es solo hacia
  delante). El conjunto
  [oprizzle/Forex_Factory_Calendar](https://huggingface.co/datasets/oprizzle/Forex_Factory_Calendar)
  de Hugging Face responde y podría servir para calibrar la σ de las
  sorpresas de cada dato; si no, la σ se calcula con lo que se vaya
  registrando.

## Mercado de tipos

- **Fed:** futuros de fed funds por mes de contrato en yfinance
  (`ZQF27.CBT`, `ZQH27.CBT`… con cotización diaria en la prueba). Con ellos
  el código calcula la probabilidad de cada opción por reunión, como hace
  FedWatch, y rellena `p_market`. Bono a 2 años de EE. UU. en FRED
  (`fredgraph.csv?id=DGS2`, histórico completo).
- **Resto de bancos:** no hay una fuente gratuita y accesible por código
  con probabilidades por reunión. Como aproximación, la rentabilidad a 2
  años frente al tipo oficial indica qué descuenta el mercado: por encima,
  subidas; por debajo, recortes.

| Banco | Fuente a 2 años | Estado |
| --- | --- | --- |
| BCE | API de datos del BCE, curva euro `SR_2Y` | Funciona |
| BoC | Valet, `BD.CDN.2YR.DQ.YLD` | Funciona |
| RBA | Tabla F2 en CSV | Funciona |
| BoJ | Ministerio de Finanzas de Japón, CSV de JGB | Funciona |
| SNB | Portal de datos, emisión de la Confederación más cercana a 2 años (`rendoeid`); `rendoblid` terminó en julio de 2025 | Funciona |
| BoE | Curva nominal diaria del BoE (spot a 2 años) | Funciona |
| RBNZ | Tabla B2 | Bloqueada desde GitHub (403) |
| Banxico | SIE (necesita un token gratuito) | Pendiente del token |

## Bancos centrales

| Banco | Fuente | Elementos en la prueba |
| --- | --- | --- |
| Todos (discursos seleccionados) | BIS, `cbspeeches.rss` | 50 |
| Fed | `feeds/press_monetary.xml` y `feeds/speeches.xml` | 15 y 15 |
| BCE | `rss/press.html` | 15 |
| BoE | `rss/news` | 50 |
| BoJ | `en/rss/whatsnew.xml` | 47 |
| SNB | `public/en/rss/news` | 20 |
| BoC | `content_type/press-releases/feed/` | 10 |
| RBA | `rss-cb-media-releases.xml` y `rss-cb-speeches.xml` | Responden; usan el espacio de nombres `cb:`, hay que leerlos con su propio parser |
| RBNZ | `feeds/news` | 200 |
| Banxico | Página de anuncios de política monetaria (no tiene RSS) | Responde (HTML) |

El BIS ofrece además el texto completo de los discursos desde 1996 en
descarga masiva. Sirve para construir el perfil de cada banquero, no para
backtestear al agente (el modelo ya conoce ese periodo).

## Noticias y narrativa

- investingLive, bancos centrales: `https://investinglive.com/feed/centralbank` (25 elementos).
- investingLive, noticias: `https://investinglive.com/feed/news` (25 elementos). Algunos
  titulares vienen en forma «dato frente a lo esperado», útil para
  contrastar el calendario.
- Investing.com, forex: `https://www.investing.com/rss/news_1.rss` (10 elementos).

En el registro público solo se guarda el título y la URL de cada noticia;
el texto completo solo lo lee el agente.

## Precios para el NewsPivot

yfinance da velas de 1 hora de los pares (`AUDUSD=X`…) de los últimos dos
años (desde el 15 feb 2024 en la prueba, unas 17.300 velas). Las de 4
horas se construyen a partir de ellas. Para la verificación hacia delante
basta con esto: el NewsPivot y la reacción se calculan en el momento y se
guardan en el registro.

## Descartadas

| Fuente | Motivo |
| --- | --- |
| Página del calendario de Forex Factory | 403 desde GitHub Actions |
| Trading Economics, acceso guest | 410: ya no existe |
| RateProbability | 403 desde GitHub Actions |
| FXStreet RSS | 403 desde GitHub Actions |
| RSS de Banxico | 404: no existe |
| Forex Factory, feed XML | Mismo contenido que el JSON, en otro formato |

## Decisiones tomadas

1. **Mercado de tipos fuera de la Fed: la opción gratuita.** Bono a 2 años
   frente al tipo oficial (`market_gauge` en la ficha, `gauges` en el
   veredicto), más el descuento que citen las noticias, con su fuente.
   `p_market` queda solo para la Fed. Se revisa con la evaluación mensual.
2. **Sin backtest histórico.** Se verifica hacia delante con el registro:
   lo que decía la web en cada momento frente a lo que hizo el precio
   después.

## Pendiente

- Bono a 2 años del RBNZ (su web bloquea la descarga desde GitHub) y de
  Banxico (su API necesita un token gratuito). Mientras tanto, su tipo
  oficial sale del punto de partida y de las decisiones del calendario.
- El detalle de cada banco, ya en marcha, está en `fundamentals/README.md`
  (recolector del mercado de tipos).

## Siguiente paso

El recolector del calendario: cada hora en días laborables, el feed de
Forex Factory genera los `event_pre` y el RSS de Myfxbook los `event_post`,
validados con `fundamentals/schemas.py` y añadidos al registro.
