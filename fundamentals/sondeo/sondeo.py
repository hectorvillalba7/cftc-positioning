"""Sondeo de las fuentes candidatas para los agentes de fundamentales.

Pide una vez cada fuente y anota si responde, en qué formato y qué trae
(campos, número de elementos, fecha del último). No guarda contenido de
terceros: solo metadatos y, como mucho, el título del primer elemento.

Se ejecuta en GitHub Actions (workflow "Sondeo de fuentes de fundamentales")
y deja el resultado en fundamentals/sondeo/resultado.md y resultado.json.
"""

import datetime as dt
import json
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

UA = "Mozilla/5.0 (compatible; cftc-positioning-sondeo/0.1; +https://github.com/hectorvillalba7/cftc-positioning)"
OUT = Path(__file__).parent

# (bloque, nombre, url, tipo)
SOURCES = [
    ("calendario", "Forex Factory, feed semanal JSON", "https://nfs.faireconomy.media/ff_calendar_thisweek.json", "json"),
    ("calendario", "Forex Factory, página del calendario", "https://www.forexfactory.com/calendar?week=this", "html"),
    ("calendario", "Trading Economics, acceso guest", "https://api.tradingeconomics.com/calendar?c=guest:guest&f=json", "json"),
    ("calendario", "Fed, calendario JSON", "https://www.federalreserve.gov/json/calendar.json", "json"),
    ("tipos", "RateProbability", "https://rateprobability.com/", "html"),
    ("tipos", "Atlanta Fed, Market Probability Tracker", "https://www.atlantafed.org/cenfis/market-probability-tracker", "html"),
    ("tipos", "FRED, bono EE. UU. a 2 años (CSV)", "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS2", "csv"),
    ("bancos", "BIS, discursos de banqueros centrales", "https://www.bis.org/doclist/cbspeeches.rss", "rss"),
    ("bancos", "Fed, política monetaria", "https://www.federalreserve.gov/feeds/press_monetary.xml", "rss"),
    ("bancos", "Fed, discursos", "https://www.federalreserve.gov/feeds/speeches.xml", "rss"),
    ("bancos", "BCE, prensa", "https://www.ecb.europa.eu/rss/press.html", "rss"),
    ("bancos", "BoE, noticias", "https://www.bankofengland.co.uk/rss/news", "rss"),
    ("bancos", "BoJ, novedades", "https://www.boj.or.jp/en/rss/whatsnew.xml", "rss"),
    ("bancos", "SNB, noticias", "https://www.snb.ch/public/en/rss/news", "rss"),
    ("bancos", "BoC, comunicados", "https://www.bankofcanada.ca/content_type/press-releases/feed/", "rss"),
    ("bancos", "RBA, comunicados", "https://www.rba.gov.au/rss/rss-cb-media-releases.xml", "rss"),
    ("bancos", "RBA, discursos", "https://www.rba.gov.au/rss/rss-cb-speeches.xml", "rss"),
    ("bancos", "RBNZ, noticias", "https://www.rbnz.govt.nz/feeds/news", "rss"),
    ("bancos", "Banxico, comunicados", "https://www.banxico.org.mx/rss/press-releases.xml", "rss"),
    ("noticias", "investingLive, bancos centrales", "https://investinglive.com/feed/centralbank", "rss"),
    ("noticias", "investingLive, noticias", "https://investinglive.com/feed/news", "rss"),
    ("noticias", "FXStreet, noticias", "https://www.fxstreet.com/rss/news", "rss"),
    # Segunda ronda: alternativas para lo que falló en la primera.
    ("calendario", "Forex Factory, feed semanal XML", "https://nfs.faireconomy.media/ff_calendar_thisweek.xml", "rss"),
    ("calendario", "Myfxbook, calendario RSS", "https://www.myfxbook.com/rss/forex-economic-calendar-events", "rss"),
    ("calendario", "Hugging Face, histórico de Forex Factory", "https://huggingface.co/api/datasets/oprizzle/Forex_Factory_Calendar", "json"),
    ("tipos", "Atlanta Fed, avisos del tracker (RSS)", "https://www.atlantafed.org/rss/MarketProbabilityTracker", "rss"),
    ("bancos", "Banxico, anuncios de política monetaria", "https://www.banxico.org.mx/publicaciones-y-prensa/anuncios-de-las-decisiones-de-politica-monetaria/anuncios-politica-monetaria-t.html", "html"),
    ("noticias", "Investing.com, noticias forex", "https://www.investing.com/rss/news_1.rss", "rss"),
    # Tercera ronda: rentabilidad a 2 años en fuentes oficiales, como
    # aproximación a lo que descuenta el mercado fuera de la Fed.
    ("tipos", "BoC Valet, bono canadiense a 2 años", "https://www.bankofcanada.ca/valet/observations/BD.CDN.2YR.DQ.YLD/json?recent=5", "json"),
    ("tipos", "BCE, curva euro a 2 años", "https://data-api.ecb.europa.eu/service/data/YC/B.U2.EUR.4F.G_N_A.SV_C_YM.SR_2Y?lastNObservations=5&format=csvdata", "csv"),
    ("tipos", "RBA, tabla F2 de rentabilidades", "https://www.rba.gov.au/statistics/tables/csv/f2-data.csv", "csv"),
    ("tipos", "Ministerio de Finanzas de Japón, JGB", "https://www.mof.go.jp/english/policy/jgbs/reference/interest_rate/jgbcme.csv", "csv"),
    ("tipos", "SNB, rentabilidades de bonos", "https://data.snb.ch/api/cube/rendoblid/data/csv/en", "csv"),
]


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.status, r.headers.get("Content-Type", ""), r.read()


def inspect_json(body):
    data = json.loads(body)
    if isinstance(data, dict):
        for k in ("events", "items", "data", "observations"):
            if isinstance(data.get(k), list):
                data = data[k]
                break
    if isinstance(data, list) and data:
        first = data[0] if isinstance(data[0], dict) else {}
        keys = sorted(first.keys())[:25]
        filled = {k: sum(1 for d in data if isinstance(d, dict) and d.get(k) not in (None, "")) for k in ("actual", "Actual", "forecast", "Forecast", "previous", "Previous")}
        return {"elementos": len(data), "campos": keys, "rellenos": {k: v for k, v in filled.items() if any(k in d for d in data[:50] if isinstance(d, dict))}}
    return {"tipo": type(data).__name__, "claves": sorted(data.keys())[:25] if isinstance(data, dict) else None}


def inspect_rss(body):
    root = ET.fromstring(body)
    items = root.findall(".//item") or root.findall(".//{http://www.w3.org/2005/Atom}entry") or root.findall(".//{http://purl.org/rss/1.0/}item")
    if not items:
        return {"elementos": 0}
    first = items[0]
    def text(tag_names):
        for t in tag_names:
            for el in first.iter():
                if el.tag.split("}")[-1] == t and (el.text or "").strip():
                    return el.text.strip()[:120]
        return None
    tags = sorted({el.tag.split("}")[-1] for el in first.iter() if el is not first})[:20]
    # En cuántos elementos la descripción trae cada campo de un calendario.
    descs = []
    for it in items:
        for el in it.iter():
            if el.tag.split("}")[-1] in ("description", "summary") and el.text:
                descs.append(re.sub(r"<[^>]+>", " ", el.text))
    fields = {w: sum(1 for d in descs if re.search(rf"\b{w}\b", d, re.I)) for w in ("actual", "consensus", "forecast", "previous")}
    return {"elementos": len(items), "primer_titulo": text(["title"]), "primera_fecha": text(["pubDate", "updated", "date", "published"]),
            "etiquetas": tags, "descripciones_con": {k: v for k, v in fields.items() if v}}


def inspect_html(body):
    html = body.decode("utf-8", "replace")
    title = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    return {
        "titulo": (title.group(1).strip()[:100] if title else None),
        "bytes": len(body),
        "cloudflare": bool(re.search(r"Just a moment|cf-challenge|challenge-platform", html)),
        "celdas_actual_ff": html.count("calendar__actual"),
    }


def inspect_csv(body):
    lines = [l for l in body.decode("utf-8", "replace").strip().splitlines() if l.strip()]
    return {"filas": len(lines), "cabecera": lines[0][:80] if lines else None, "ultima": lines[-1][:80] if lines else None}


def probe_prices():
    """Velas horarias de un par y futuros de fed funds vía yfinance."""
    out = {}
    try:
        import yfinance as yf
    except ImportError:
        return {"error": "yfinance no instalado"}
    for name, ticker, interval, period in (
        ("AUDUSD 1h, 5 días", "AUDUSD=X", "1h", "5d"),
        ("AUDUSD 1h, 730 días", "AUDUSD=X", "1h", "730d"),
        ("Fed funds futuro continuo, 1d", "ZQ=F", "1d", "1mo"),
        ("Fed funds enero 2027, 1d", "ZQF27.CBT", "1d", "1mo"),
        ("Fed funds marzo 2027, 1d", "ZQH27.CBT", "1d", "1mo"),
        ("SOFR 3 meses marzo 2027, 1d", "SR3H27.CME", "1d", "1mo"),
    ):
        try:
            df = yf.download(ticker, interval=interval, period=period, progress=False, auto_adjust=False)
            out[name] = {"filas": int(len(df)), "desde": str(df.index.min()) if len(df) else None, "hasta": str(df.index.max()) if len(df) else None}
        except Exception as e:  # noqa: BLE001
            out[name] = {"error": f"{type(e).__name__}: {e}"[:200]}
    return out


def main():
    results = []
    for block, name, url, kind in SOURCES:
        row = {"bloque": block, "fuente": name, "url": url, "tipo": kind}
        try:
            status, ctype, body = fetch(url)
            row.update(estado=status, content_type=ctype.split(";")[0])
            row["detalle"] = {"json": inspect_json, "rss": inspect_rss, "html": inspect_html, "csv": inspect_csv}[kind](body)
            row["ok"] = True
        except urllib.error.HTTPError as e:
            row.update(ok=False, estado=e.code, error=str(e.reason)[:120])
        except Exception as e:  # noqa: BLE001
            row.update(ok=False, error=f"{type(e).__name__}: {e}"[:200])
        results.append(row)
        print(json.dumps(row, ensure_ascii=False))
    prices = probe_prices()
    print(json.dumps(prices, ensure_ascii=False))

    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    (OUT / "resultado.json").write_text(json.dumps({"fecha": now, "fuentes": results, "precios": prices}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = [f"# Sondeo de fuentes · {now}", "", "| Bloque | Fuente | Responde | Detalle |", "| --- | --- | --- | --- |"]
    for r in results:
        detail = r.get("detalle") or {"error": r.get("error"), "estado": r.get("estado")}
        lines.append(f"| {r['bloque']} | [{r['fuente']}]({r['url']}) | {'sí' if r['ok'] else 'no'} ({r.get('estado', '—')}) | `{json.dumps(detail, ensure_ascii=False)[:300]}` |")
    lines += ["", "## Precios (yfinance)", ""] + [f"- {k}: `{json.dumps(v, ensure_ascii=False)}`" for k, v in prices.items()]
    (OUT / "resultado.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
