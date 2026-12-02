# Sondeo de fuentes · 2026-12-02 20:09 UTC

| Bloque | Fuente | Responde | Detalle |
| --- | --- | --- | --- |
| calendario | [Forex Factory, feed semanal JSON](https://nfs.faireconomy.media/ff_calendar_thisweek.json) | sí (200) | `{"elementos": 107, "campos": ["country", "date", "forecast", "impact", "previous", "title"], "rellenos": {"forecast": 80, "previous": 91}}` |
| calendario | [Forex Factory, página del calendario](https://www.forexfactory.com/calendar?week=this) | no (403) | `{"error": "Forbidden", "estado": 403}` |
| calendario | [Trading Economics, acceso guest](https://api.tradingeconomics.com/calendar?c=guest:guest&f=json) | no (410) | `{"error": "Gone", "estado": 410}` |
| calendario | [Fed, calendario JSON](https://www.federalreserve.gov/json/calendar.json) | sí (200) | `{"elementos": 2620, "campos": ["days", "description", "live", "location", "month", "time", "title", "type"], "rellenos": {}}` |
| tipos | [RateProbability](https://rateprobability.com/) | no (403) | `{"error": "Forbidden", "estado": 403}` |
| tipos | [Atlanta Fed, Market Probability Tracker](https://www.atlantafed.org/cenfis/market-probability-tracker) | sí (200) | `{"titulo": "Market Probability Tracker - Federal Reserve Bank of Atlanta", "bytes": 3102172, "cloudflare": false, "celdas_actual_ff": 0}` |
| tipos | [FRED, bono EE. UU. a 2 años (CSV)](https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS2) | sí (200) | `{"filas": 13176, "cabecera": "observation_date,DGS2", "ultima": "2026-11-30,4.74"}` |
| bancos | [BIS, discursos de banqueros centrales](https://www.bis.org/doclist/cbspeeches.rss) | sí (200) | `{"elementos": 50, "primer_titulo": "Advancing the future of finance - from foundation to scale", "primera_fecha": "2026-11-26T00:00:00Z"}` |
| bancos | [Fed, política monetaria](https://www.federalreserve.gov/feeds/press_monetary.xml) | sí (200) | `{"elementos": 15, "primer_titulo": "Minutes of the Board's discount rate meetings on October 19 and October 28, 2026", "primera_fecha": "Tue, 24 Nov 2026 19:00:00 GMT"}` |
| bancos | [Fed, discursos](https://www.federalreserve.gov/feeds/speeches.xml) | sí (200) | `{"elementos": 15, "primer_titulo": "Bowman, Modernizing Banking Supervision: A Shared Agenda for the Americas", "primera_fecha": "Wed, 25 Nov 2026 12:25:00 GMT"}` |
| bancos | [BCE, prensa](https://www.ecb.europa.eu/rss/press.html) | sí (200) | `{"elementos": 15, "primer_titulo": "Boris Vujčić: Effective macroprudential policy in an uncertain world", "primera_fecha": "Wed, 02 Dec 2026 18:30:00 +0100"}` |
| bancos | [BoE, noticias](https://www.bankofengland.co.uk/rss/news) | sí (200) | `{"elementos": 50, "primer_titulo": "Statistical Notice 2026/10 - Confidentiality Permission Review 2027", "primera_fecha": "Tue, 01 Dec 2026 13:17:16 Z"}` |
| bancos | [BoJ, novedades](https://www.boj.or.jp/en/rss/whatsnew.xml) | sí (200) | `{"elementos": 47, "primer_titulo": "Japanese Government Bonds Held by the Bank of Japan", "primera_fecha": "Wed, 02 Dec 2026 17:00:00 +0900"}` |
| bancos | [SNB, noticias](https://www.snb.ch/public/en/rss/news) | sí (200) | `{"elementos": 20, "primer_titulo": "2026-12-01 - Data portal - Interest rates and exchange rates, December 2026", "primera_fecha": "2026-12-01T13:30:00Z"}` |
| bancos | [BoC, comunicados](https://www.bankofcanada.ca/content_type/press-releases/feed/) | sí (200) | `{"elementos": 10, "primer_titulo": "Bank of Canada announces finalists for the twelfth annual Governor’s Challenge", "primera_fecha": "2026-12-01T10:00:54+00:00"}` |
| bancos | [RBA, comunicados](https://www.rba.gov.au/rss/rss-cb-media-releases.xml) | sí (200) | `{"elementos": 1, "primer_titulo": "Designation of Prosegur Australia Pty Ltd under the Cash Distribution Framework Act 2026", "primera_fecha": "2026-11-06T10:45+11:00"}` |
| bancos | [RBA, discursos](https://www.rba.gov.au/rss/rss-cb-speeches.xml) | sí (200) | `{"elementos": 1, "primer_titulo": "Speech: Operational Risk and Financial Stability", "primera_fecha": "2026-11-30T13:20:00+11:00"}` |
| bancos | [RBNZ, noticias](https://www.rbnz.govt.nz/feeds/news) | sí (200) | `{"elementos": 200, "primer_titulo": "Payments system modernisation crucial for global connection", "primera_fecha": "Wed, 25 Nov 2026 00:00:00 +1300"}` |
| bancos | [Banxico, comunicados](https://www.banxico.org.mx/rss/press-releases.xml) | no (404) | `{"error": "Not Found", "estado": 404}` |
| noticias | [investingLive, bancos centrales](https://investinglive.com/feed/centralbank) | sí (200) | `{"elementos": 25, "primer_titulo": "ECB’s incoming president de Cos sees no need for a forceful response at this stage", "primera_fecha": "Wed, 02 Dec 2026 17:50:28 GMT"}` |
| noticias | [investingLive, noticias](https://investinglive.com/feed/news) | sí (200) | `{"elementos": 25, "primer_titulo": "US November ADP employment +76K vs +80K expected", "primera_fecha": "Wed, 02 Dec 2026 13:15:06 GMT"}` |
| noticias | [FXStreet, noticias](https://www.fxstreet.com/rss/news) | no (403) | `{"error": "Forbidden", "estado": 403}` |

## Precios (yfinance)

- AUDUSD 1h, 5 días: `{"filas": 117, "desde": "2026-11-26 00:00:00+00:00", "hasta": "2026-12-02 20:00:00+00:00"}`
- AUDUSD 1h, 730 días: `{"filas": 17266, "desde": "2024-02-15 00:00:00+00:00", "hasta": "2026-12-02 20:00:00+00:00"}`
- Fed funds futuro continuo, 1d: `{"filas": 22, "desde": "2026-11-02 00:00:00", "hasta": "2026-12-02 00:00:00"}`
