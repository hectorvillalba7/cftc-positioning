"""Pruebas del recolector del calendario, sin red.

Desde la raíz del repo:
    python -m fundamentals.prueba_calendario
"""

import datetime as dt
import html
import json

from fundamentals import calendario as C
from fundamentals import schemas as S

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 2, 14, 0, tzinfo=UTC)


def item(title, country, slug, when, impact, prev, cons, act, time_left):
    table = (f"<table><tr><td>Time left</td><td>Impact</td><td>Previous</td><td>Consensus</td><td>Actual</td></tr>"
             f"<tr><td>{time_left} seconds</td><td><span class='sprite-common sprite-{impact}-impact'></span></td>"
             f"<td>{prev}</td><td>{cons}</td><td>{act}</td></tr></table>")
    return (f"<item><title>{title}</title><link>https://www.myfxbook.com/forex-economic-calendar/{country}/{slug}</link>"
            f"<pubDate>{when}</pubDate><description>{html.escape(table)}</description></item>")


RSS = ("<rss><channel>"
       + item("Australia GDP Growth Rate YoY", "australia", "gdp-growth-rate-yoy", "Wed, 2 Dec 2026 00:30 GMT", "high", "2.0%", "2.1%", "1.9%", -48600)
       + item("United States Unemployment Rate", "united-states", "unemployment-rate", "Wed, 2 Dec 2026 13:30 GMT", "high", "4.1%", "4.1%", "4.3%", -1800)
       + item("Japan Consumer Confidence", "japan", "consumer-confidence", "Wed, 2 Dec 2026 05:00 GMT", "medium", "35.0", "34.7", "34.5", -32400)
       + item("Argentina Tax Revenue", "argentina", "tax-revenue", "Wed, 2 Dec 2026 06:00 GMT", "low", "ARS21608.0B", "", "ARS20498.0B", -28800)
       + item("Euro Area Retail Sales MoM", "euro-area", "retail-sales-mom", "Wed, 2 Dec 2026 10:00 GMT", "low", "0.1%", "0.2%", "0.3%", -14400)
       + item("ECB Lagarde Speech", "euro-area", "ecb-lagarde-speech", "Wed, 2 Dec 2026 12:00 GMT", "high", "", "", "", -7200)
       + item("Canada Ivey PMI s.a", "canada", "ivey-pmi-sa", "Wed, 2 Dec 2026 15:00 GMT", "medium", "52.1", "51.5", "", 3600)
       + item("Spain Unemployment Change", "spain", "unemployment-change", "Wed, 2 Dec 2026 08:00 GMT", "high", "-1.2K", "14.2K", "-4.234K", -21600)
       + item("Germany Inflation Rate YoY", "germany", "inflation-rate-yoy", "Wed, 2 Dec 2026 13:00 GMT", "medium", "2.3%", "2.2%", "2.2%", -3600)
       + item("United States EIA Crude Oil Stocks Change", "united-states", "eia-crude-oil-stocks-change", "Wed, 2 Dec 2026 15:30 GMT", "medium", "-1.1M", "-0.4M", "3.288M", -1800)
       + item("United States MBA 30-Year Mortgage Rate", "united-states", "mba-30-year-mortgage-rate", "Wed, 2 Dec 2026 12:00 GMT", "medium", "7.30%", "", "7.28%", -7200)
       + item("United States Non Farm Payrolls", "united-states", "non-farm-payrolls", "Wed, 2 Dec 2026 13:30 GMT", "high", "119K", "50K", "64K", -1800)
       + "</channel></rss>").encode()

items = C.parse_rss(RSS)
assert len(items) == 12, len(items)
assert items[0]["impact"] == "high" and items[0]["actual"] == "1.9%" and items[0]["time_left"] == -48600

assert C.parse_number("2.1%") == (2.1, "%")
assert C.parse_number("175K") == (175000.0, "K")
assert C.parse_number("ARS20498.0B")[0] == 20498.0e9
assert C.parse_number("-0.4%") == (-0.4, "%")
assert C.parse_number("") == (None, None)
assert C.classify("ECB Lagarde Speech") == "speech"
assert C.classify("RBA Interest Rate Decision") == "meeting"
assert C.classify("FOMC Minutes") == "minutes"

# Historial: seis publicaciones anteriores de las nóminas para que haya σ.
history = []
for i, raw in enumerate([30e3, -40e3, 55e3, -10e3, 20e3, -35e3]):
    t = NOW - dt.timedelta(days=30 * (i + 1))
    history.append(S.EventPost(
        record_id=S.make_record_id("event_post", f"{t:%Y-%m-%d}_USD_non-farm-payrolls", t), as_of=t,
        event_id=f"{t:%Y-%m-%d}_USD_non-farm-payrolls", currency="USD", kind="data", name="Non Farm Payrolls",
        released_at=t, consensus=100e3, actual=100e3 + raw, higher_is_good=True, surprise_raw=raw, sigma_n=0,
    ).model_dump(mode="json"))

records, stats = C.build_records(items, history, NOW, {"AUD": ["AUDUSD"], "USD": ["AUDUSD"]})
by_id = {r.event_id: r for r in records}
print(json.dumps(stats, ensure_ascii=False))

gdp = by_id["2026-12-02_AUD_gdp-growth-rate-yoy"]
assert gdp.record_type == "event_post" and gdp.name == "GDP Growth Rate YoY"
assert gdp.surprise_raw == -0.2 and gdp.surprise_sigma is None and gdp.sigma_n == 0  # redondeada, sin ruido

unemp = by_id["2026-12-02_USD_unemployment-rate"]
assert unemp.higher_is_good is False and abs(unemp.surprise_raw - 0.2) < 1e-9

nfp = by_id["2026-12-02_USD_non-farm-payrolls"]
assert nfp.sigma_n == 6 and nfp.surprise_sigma is not None and nfp.surprise_sigma > 0  # 64K frente a 50K: mejor de lo esperado

ivey = by_id["2026-12-02_CAD_ivey-pmi-sa"]
assert ivey.record_type == "event_pre" and ivey.consensus == 51.5 and ivey.pairs_with_max_out == []

assert "2026-12-02_EUR_ecb-lagarde-speech" not in by_id  # discurso sin cifras
assert "2026-12-02_EUR_retail-sales-mom" not in by_id    # impacto bajo
assert stats["paises_sin_divisa"] == ["argentina"]
es = by_id["2026-12-02_EUR_spain-unemployment-change"]
assert es.name == "Spain Unemployment Change" and es.higher_is_good is False and es.surprise_raw == -18434.0
assert "2026-12-02_EUR_germany-inflation-rate-yoy" in by_id
assert "2026-12-02_USD_eia-crude-oil-stocks-change" not in by_id and "2026-12-02_USD_mba-30-year-mortgage-rate" not in by_id
assert stats["post"] == 6 and stats["pre"] == 1 and stats["descartados"] == 2, stats  # EIA e hipotecas; el discurso pasa el filtro pero no tiene cifras

# Una segunda pasada con lo ya registrado no duplica nada.
again, stats2 = C.build_records(items, history + [r.model_dump(mode="json") for r in records], NOW, {})
assert again == [] and stats2["ya_registrados"] >= 7, stats2

# Agenda de Forex Factory.
ff = [
    {"title": "Cash Rate", "country": "AUD", "date": "2026-12-08T22:30:00-05:00", "impact": "High", "forecast": "3.35%", "previous": "3.60%"},
    {"title": "Bank Holiday", "country": "JPY", "date": "2026-12-03T00:00:00-05:00", "impact": "Holiday", "forecast": "", "previous": ""},
    {"title": "Spanish Parliamentary Election", "country": "EUR", "date": "2026-12-06T05:15:00-05:00", "impact": "Medium", "forecast": "", "previous": ""},
    {"title": "CPI m/m", "country": "CNY", "date": "2026-12-03T20:30:00-05:00", "impact": "High", "forecast": "0.1%", "previous": "0.0%"},
]
agenda = C.build_agenda(ff, NOW, {"AUD": ["AUDUSD"]})
assert [e["evento"] for e in agenda["eventos"]] == ["Spanish Parliamentary Election", "Cash Rate"]
assert agenda["eventos"][0]["tipo"] == "other"
agenda["eventos"] = agenda["eventos"][1:]
assert agenda["eventos"][0]["cuando"] == "2026-12-09T03:30Z" and agenda["eventos"][0]["tipo"] == "meeting"
assert agenda["eventos"][0]["pares_con_max_out"] == ["AUDUSD"]
print("OK recolector del calendario: lectura del RSS, registros, σ, sin duplicados y agenda")
