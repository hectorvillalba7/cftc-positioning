"""Agente de fichas: rellena cada mañana la ficha fundamental de cada divisa.

Para cada divisa reúne lo que hay en el repo y en sus fuentes:
- los datos publicados de los últimos 21 días (registro/eventos) y la agenda
  que viene (docs/data/fundamentals/agenda.json);
- la brecha del bono a 2 años frente al tipo oficial (tipos.json);
- lo último de su banco central (RSS oficiales y discursos del BIS), con el
  texto de las dos piezas más recientes;
- titulares de noticias de los últimos 3 días que la mencionan;
- su ficha anterior, si la hay.

Con eso llama a Claude Code (`claude -p`, sin herramientas, con el esquema
de la ficha como salida obligatoria), completa los campos que rellena el
código, valida la ficha con fundamentals/schemas.py y la añade a
registro/fichas/AAAA-MM.jsonl.

Cada llamada deja una línea en registro/consumo/AAAA-MM.jsonl con los
tokens y el coste equivalente a precio de API que devuelve Claude Code, y
docs/data/fundamentals/consumo.json resume el consumo por lectura.

Desde la raíz del repo:
    python -m fundamentals.fichas                    # las nueve divisas
    python -m fundamentals.fichas --divisas AUD      # solo una (prueba barata)
    python -m fundamentals.fichas --simular          # reúne todo y mide el tamaño, sin llamar a Claude
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import re
import subprocess
import sys
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from fundamentals import schemas as S

MODEL = os.environ.get("FICHAS_MODELO", "sonnet")
PROMPT_VERSION = "0.2"  # 0.2: inflación sin dato = no_data
MAX_BUDGET_USD = os.environ.get("FICHAS_TOPE_USD", "1.00")  # tope de seguridad por llamada
SYSTEM_PROMPT = Path("fundamentals/prompts/ficha_sistema.md")
UA = "Mozilla/5.0 (compatible; cftc-positioning/0.1; +https://github.com/hectorvillalba7/cftc-positioning)"

EVENTS = Path("registro/eventos")
SHEETS = Path("registro/fichas")
USAGE = Path("registro/consumo")
AGENDA = Path("docs/data/fundamentals/agenda.json")
RATES = Path("docs/data/fundamentals/tipos.json")
OUT_SHEETS = Path("docs/data/fundamentals/fichas.json")
OUT_USAGE = Path("docs/data/fundamentals/consumo.json")

CB_FEEDS = {
    "USD": [("statement", "Fed, política monetaria", "https://www.federalreserve.gov/feeds/press_monetary.xml"),
            ("speech", "Fed, discursos", "https://www.federalreserve.gov/feeds/speeches.xml")],
    "EUR": [("statement", "BCE, prensa", "https://www.ecb.europa.eu/rss/press.html")],
    "GBP": [("statement", "BoE, noticias", "https://www.bankofengland.co.uk/rss/news")],
    "JPY": [("statement", "BoJ, novedades", "https://www.boj.or.jp/en/rss/whatsnew.xml")],
    "CHF": [("statement", "SNB, noticias", "https://www.snb.ch/public/en/rss/news")],
    "CAD": [("statement", "BoC, comunicados", "https://www.bankofcanada.ca/content_type/press-releases/feed/")],
    "AUD": [("statement", "RBA, comunicados", "https://www.rba.gov.au/rss/rss-cb-media-releases.xml"),
            ("speech", "RBA, discursos", "https://www.rba.gov.au/rss/rss-cb-speeches.xml")],
    "NZD": [("statement", "RBNZ, noticias", "https://www.rbnz.govt.nz/feeds/news")],
    "MXN": [],
}
BIS_FEED = "https://www.bis.org/doclist/cbspeeches.rss"
NEWS_FEEDS = [
    ("investingLive, bancos centrales", "https://investinglive.com/feed/centralbank"),
    ("investingLive, noticias", "https://investinglive.com/feed/news"),
    ("Investing.com, forex", "https://www.investing.com/rss/news_1.rss"),
]
# Palabras para reconocer cada divisa en discursos del BIS y en titulares.
KEYWORDS = {
    "USD": r"\bFed\b|FOMC|Federal Reserve|\bU\.?S\.?\b|\bdollar\b|Treasur",
    "EUR": r"\bECB\b|European Central Bank|\beuro\b|eurozone|euro area|German",
    "GBP": r"\bBoE\b|Bank of England|\bUK\b|\bsterling\b|\bpound\b|\bgilt",
    "JPY": r"\bBoJ\b|\bBOJ\b|Bank of Japan|Japan|\byen\b|\bJGB",
    "CHF": r"\bSNB\b|Swiss National Bank|Swiss|\bfranc\b",
    "CAD": r"\bBoC\b|Bank of Canada|Canad|\bloonie\b",
    "AUD": r"\bRBA\b|Reserve Bank of Australia|Australia|\bAussie\b|\bAUD\b",
    "NZD": r"\bRBNZ\b|Reserve Bank of New Zealand|New Zealand|\bkiwi\b|\bNZD\b",
    "MXN": r"Banxico|Bank of Mexico|Banco de México|Mexic|\bpeso\b|\bMXN\b",
}
BIS_BANK = {
    "USD": r"Federal Reserve", "EUR": r"European Central Bank|Deutsche Bundesbank|Banque de France|Banca d'Italia|Banco de España",
    "GBP": r"Bank of England", "JPY": r"Bank of Japan", "CHF": r"Swiss National Bank", "CAD": r"Bank of Canada",
    "AUD": r"Reserve Bank of Australia", "NZD": r"Reserve Bank of New Zealand", "MXN": r"Bank of Mexico|Banco de México",
}
CB_DAYS, NEWS_DAYS, EVENT_DAYS = 14, 3, 21
FULL_TEXTS, FULL_TEXT_CHARS, MAX_NEWS, MAX_CB_ITEMS = 2, 5000, 25, 12


# ---------------------------------------------------------------------------
# Fuentes
# ---------------------------------------------------------------------------

def fetch(url: str, timeout: int = 30) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _local(tag: str) -> str:
    return tag.split("}")[-1]


def _clean(text: str | None, limit: int | None = None) -> str:
    t = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    t = re.sub(r"\s+", " ", t).strip()
    return t[:limit] if limit else t


def _date(text: str | None) -> dt.datetime | None:
    if not text:
        return None
    text = text.strip()
    try:
        import email.utils
        d = email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError):
        try:
            d = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


def read_feed(url: str) -> list[dict]:
    """RSS 2.0, Atom o RDF, con o sin espacios de nombres."""
    root = ET.fromstring(fetch(url))
    items = []
    for el in root.iter():
        if _local(el.tag) not in ("item", "entry"):
            continue
        fields = {}
        for child in el:
            name = _local(child.tag)
            if name == "link" and not (child.text or "").strip():
                fields.setdefault("link", child.attrib.get("href"))
            elif (child.text or "").strip():
                fields.setdefault(name, child.text.strip())
        when = _date(fields.get("pubDate") or fields.get("updated") or fields.get("published") or fields.get("date"))
        items.append({"title": _clean(fields.get("title"), 300), "link": fields.get("link") or fields.get("about"),
                      "when": when, "summary": _clean(fields.get("description") or fields.get("summary"), 600)})
    return items


def page_text(url: str) -> str:
    raw = fetch(url, timeout=40).decode("utf-8", "replace")
    raw = re.sub(r"(?is)<(script|style|nav|header|footer)[^>]*>.*?</\1>", " ", raw)
    return _clean(raw, FULL_TEXT_CHARS)


def gather(ccy: str, now: dt.datetime, feeds_cache: dict, notes: list) -> dict:
    """Reúne la entrada del agente para una divisa y su lista de fuentes con id."""
    sources: list[dict] = []

    def add_source(kind, title, url, when):
        sid = f"s{len(sources) + 1}"
        sources.append({"id": sid, "kind": kind, "title": title[:300], "url": url,
                        "published_at": when.isoformat() if when else None})
        return sid

    def cached(url):
        if url not in feeds_cache:
            try:
                feeds_cache[url] = read_feed(url)
            except Exception as e:  # noqa: BLE001
                feeds_cache[url] = []
                notes.append(f"{url}: {type(e).__name__}: {e}"[:200])
        return feeds_cache[url]

    # Datos publicados y agenda
    latest: dict = {}  # vale la última línea de cada dato (la de la reacción repite el event_post)
    for f in sorted(EVENTS.glob("*.jsonl")):
        for line in f.read_text(encoding="utf-8").splitlines():
            e = json.loads(line) if line.strip() else None
            if e and e["record_type"] == "event_post" and e["currency"] == ccy:
                latest[e["event_id"]] = e
    published = []
    for e in latest.values():
        when = dt.datetime.fromisoformat(e["released_at"].replace("Z", "+00:00"))
        if (now - when).days <= EVENT_DAYS:
            published.append({"fecha": when.strftime("%Y-%m-%d %H:%MZ"), "dato": e["name"], "real": e.get("actual"),
                              "consenso": e.get("consensus"), "anterior": e.get("previous"), "unidad": e.get("unit"),
                              "sorpresa_bruta": e.get("surprise_raw"), "sorpresa_sigma": e.get("surprise_sigma"),
                              "mas_alto_es_bueno": e.get("higher_is_good"), "impacto": e.get("impact")})
    published.sort(key=lambda x: x["fecha"])
    if published:
        add_source("calendar", f"Calendario Myfxbook: datos publicados de {ccy}", "https://www.myfxbook.com/forex-economic-calendar", None)
    agenda = []
    if AGENDA.exists():
        for e in json.loads(AGENDA.read_text())["eventos"]:
            if e["divisa"] == ccy and not e["pasado"]:
                agenda.append({k: e[k] for k in ("cuando", "evento", "tipo", "impacto", "consenso", "anterior")})
    if agenda:
        add_source("calendar", f"Agenda Forex Factory de {ccy}", "https://www.forexfactory.com/calendar", None)

    # Mercado de tipos
    bank = S.CENTRAL_BANKS[ccy]
    gauge = None
    if RATES.exists():
        gauge = next((b for b in json.loads(RATES.read_text())["bancos"] if b["banco"] == bank), None)
        if gauge:
            gauge = {k: gauge.get(k) for k in ("tipo_oficial", "tipo_fecha", "bono_2y", "bono_fecha", "gap_bp", "estado")}
            add_source("market_data", f"Bono a 2 años frente al tipo oficial ({bank})", None, None)

    # Banco central: RSS oficiales y discursos del BIS de ese banco
    cb_items = []
    for kind, label, url in CB_FEEDS[ccy]:
        for it in cached(url):
            if it["when"] and (now - it["when"]).days <= CB_DAYS:
                cb_items.append((kind, label, it))
    for it in cached(BIS_FEED):
        if it["when"] and (now - it["when"]).days <= CB_DAYS and re.search(BIS_BANK[ccy], it["title"] + " " + it["summary"]):
            cb_items.append(("speech", "BIS, discursos", it))
    cb_items.sort(key=lambda x: x[2]["when"], reverse=True)
    cb = []
    for i, (kind, label, it) in enumerate(cb_items[:MAX_CB_ITEMS]):
        sid = add_source(kind, f"{label}: {it['title']}", it["link"], it["when"])
        entry = {"id": sid, "tipo": kind, "fecha": it["when"].strftime("%Y-%m-%d"), "titulo": it["title"], "resumen": it["summary"]}
        if i < FULL_TEXTS and it["link"]:
            try:
                entry["texto"] = page_text(it["link"])
            except Exception as e:  # noqa: BLE001
                notes.append(f"texto de {it['link']}: {type(e).__name__}"[:200])
        cb.append(entry)

    # Noticias que mencionan la divisa
    news = []
    for label, url in NEWS_FEEDS:
        for it in cached(url):
            if it["when"] and (now - it["when"]).days <= NEWS_DAYS and re.search(KEYWORDS[ccy], it["title"] + " " + it["summary"]):
                news.append((label, it))
    news.sort(key=lambda x: x[1]["when"], reverse=True)
    titulares = []
    for label, it in news[:MAX_NEWS]:
        sid = add_source("news", f"{label}: {it['title']}", it["link"], it["when"])
        titulares.append({"id": sid, "fecha": it["when"].strftime("%Y-%m-%d %H:%MZ"), "titular": it["title"], "resumen": it["summary"][:300]})

    previous = last_sheet(ccy)
    return {
        "divisa": ccy, "banco_central": bank, "fecha_lectura": now.strftime("%Y-%m-%d %H:%MZ"),
        "datos_publicados": published, "agenda": agenda, "mercado_de_tipos": gauge,
        "banco_central_textos": cb, "noticias": titulares,
        "ficha_anterior": {k: previous[k] for k in ("as_of", "changes", "scores", "central_bank", "narrative")} if previous else None,
        "fuentes": sources,
    }


def last_sheet(ccy: str) -> dict | None:
    best = None
    for f in sorted(SHEETS.glob("*.jsonl")):
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                if r["currency"] == ccy and (best is None or r["as_of"] > best["as_of"]):
                    best = r
    return best


# ---------------------------------------------------------------------------
# Llamada a Claude Code
# ---------------------------------------------------------------------------

def agent_schema() -> dict:
    return S._drop_code_fields(S.CurrencySheet.model_json_schema())


def call_claude(user_prompt: str, schema: dict, system_prompt: Path = SYSTEM_PROMPT) -> dict:
    cmd = ["claude", "-p", "--output-format", "json", "--model", MODEL, "--tools", "",
           "--system-prompt-file", str(system_prompt), "--json-schema", json.dumps(schema, ensure_ascii=False),
           "--max-budget-usd", MAX_BUDGET_USD, "--no-session-persistence"]
    proc = subprocess.run(cmd, input=user_prompt, capture_output=True, text=True, timeout=600)
    try:
        out = json.loads(proc.stdout)
    except json.JSONDecodeError:
        raise RuntimeError(f"claude salió con {proc.returncode}: {(proc.stderr or proc.stdout)[:500]}")
    return out


def extract_sheet(out: dict) -> dict:
    if isinstance(out.get("structured_output"), dict):
        return out["structured_output"]
    text = out.get("result") or ""
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError(f"sin JSON en la respuesta: {text[:300]}")
    return json.loads(m.group())


def usage_line(out: dict, ccy: str, run_id: str, attempt: int, ok: bool, error: str | None, now: dt.datetime,
               agente: str = "fichas") -> dict:
    """Una línea de consumo. En el agente de veredictos, «divisa» lleva el par."""
    u = out.get("usage") or {}
    return {
        "as_of": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "agente": agente, "run_id": run_id, "divisa": ccy, "intento": attempt, "ok": ok,
        "modelo": MODEL, "model_usage": list((out.get("modelUsage") or out.get("model_usage") or {}).keys()),
        "input_tokens": u.get("input_tokens"), "output_tokens": u.get("output_tokens"),
        "cache_read_input_tokens": u.get("cache_read_input_tokens"), "cache_creation_input_tokens": u.get("cache_creation_input_tokens"),
        "coste_equivalente_usd": out.get("total_cost_usd"), "duracion_ms": out.get("duration_ms"), "turnos": out.get("num_turns"),
        "error": error, "tipo_error": out.get("subtype") if out.get("is_error") else None,
    }


def model_id(out: dict) -> str:
    """Nombre completo del modelo usado, si Claude Code lo devuelve; si no, el alias."""
    names = list((out.get("modelUsage") or out.get("model_usage") or {}).keys())
    return names[0] if len(names) == 1 else MODEL


def complete(sheet: dict, ccy: str, inputs: dict, now: dt.datetime, model: str = MODEL) -> S.CurrencySheet:
    """Añade los campos que rellena el código y valida."""
    # Las fuentes se reconstruyen desde la lista que se dio al agente: nunca se
    # guarda un título o una URL que haya escrito él.
    canonical = {s["id"]: s for s in inputs["fuentes"]}
    members = sheet.get("central_bank", {}).get("members", [])
    for m in members:
        if m.get("source_id") not in canonical:
            m["source_id"] = None
    used = [s.get("id") for s in sheet.get("sources", [])] + [m["source_id"] for m in members if m.get("source_id")]
    sheet["sources"] = [{k: v for k, v in canonical[i].items() if v is not None} for i in dict.fromkeys(used) if i in canonical]
    previous = last_sheet(ccy)
    sheet.update(record_id=S.make_record_id("currency_sheet", ccy, now), as_of=now.isoformat(),
                 model=model, prompt_version=PROMPT_VERSION, currency=ccy,
                 previous_record_id=previous["record_id"] if previous else None)
    gauge = inputs.get("mercado_de_tipos")
    if gauge and gauge.get("gap_bp") is not None:
        sheet["central_bank"]["market_gauge"] = {
            "bank": S.CENTRAL_BANKS[ccy], "policy_rate": gauge["tipo_oficial"], "yield_2y": gauge["bono_2y"],
            "gap_bp": gauge["gap_bp"], "observed_on": gauge["bono_fecha"], "source": "docs/data/fundamentals/tipos.json"}
    return S.CurrencySheet.model_validate(sheet)


# ---------------------------------------------------------------------------
# Resúmenes para la web
# ---------------------------------------------------------------------------

def write_views(now: dt.datetime) -> None:
    latest = {}
    for ccy in S.CURRENCIES:
        r = last_sheet(ccy)
        if r:
            latest[ccy] = r
    OUT_SHEETS.parent.mkdir(parents=True, exist_ok=True)
    OUT_SHEETS.write_text(json.dumps({"generado": now.strftime("%Y-%m-%dT%H:%MZ"), "fichas": latest}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    write_usage_view(now)


def write_usage_view(now: dt.datetime) -> None:
    """docs/data/fundamentals/consumo.json: consumo por lectura y agente."""
    rows = []
    for f in sorted(USAGE.glob("*.jsonl")):
        rows += [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]
    runs: dict = {}
    for r in rows:
        agente = r.get("agente", "fichas")
        k = runs.setdefault((agente, r["run_id"]), {"agente": agente, "run_id": r["run_id"], "fecha": r["as_of"][:10], "llamadas": 0, "ok": 0,
                                          "input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0,
                                          "cache_creation_input_tokens": 0, "coste_equivalente_usd": 0.0, "errores": 0})
        k["llamadas"] += 1
        k["ok"] += 1 if r["ok"] else 0
        k["errores"] += 0 if r["ok"] else 1
        for f in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
            k[f] += r.get(f) or 0
        k["coste_equivalente_usd"] = round(k["coste_equivalente_usd"] + (r.get("coste_equivalente_usd") or 0), 4)
    run_list = sorted(runs.values(), key=lambda x: (x["run_id"], x["agente"]))
    full = [r for r in run_list if r["agente"] == "fichas" and r["ok"] >= 9]
    verdicts = [r for r in run_list if r["agente"] == "veredictos" and r["ok"]]
    avg = (lambda xs, f: round(sum(x[f] for x in xs) / len(xs), 4) if xs else None)
    summary = {
        "generado": now.strftime("%Y-%m-%dT%H:%MZ"),
        "nota": ("Coste equivalente = estimación de Claude Code a precio de API. Con la suscripción no se paga: "
                 "sirve para comparar lecturas y calibrar qué parte del límite semanal consume cada una."),
        "lecturas": len(run_list), "lecturas_completas": len(full),
        "media_por_lectura_completa": {f: avg(full, f) for f in ("input_tokens", "output_tokens", "cache_read_input_tokens", "coste_equivalente_usd")},
        "media_por_lectura_de_veredictos": {f: avg(verdicts, f) for f in ("ok", "input_tokens", "output_tokens", "coste_equivalente_usd")},
        "ultimas": run_list[-30:],
    }
    OUT_USAGE.write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--divisas", default="", help="lista separada por comas; por defecto, las nueve")
    ap.add_argument("--simular", action="store_true", help="reúne la entrada y mide su tamaño, sin llamar a Claude ni escribir el registro")
    ap.add_argument("--informe", type=Path, help="con --simular, guarda aquí el tamaño de cada entrada (JSON)")
    args = ap.parse_args()

    now = dt.datetime.now(dt.timezone.utc).replace(second=0, microsecond=0)
    run_id = now.strftime("%Y%m%dT%H%MZ")
    currencies = [c.strip().upper() for c in args.divisas.split(",") if c.strip()] or list(S.CURRENCIES)
    schema = agent_schema()
    system_chars = len(SYSTEM_PROMPT.read_text(encoding="utf-8")) + len(json.dumps(schema, ensure_ascii=False))
    feeds_cache: dict = {}
    failures = 0
    sizes = []

    for ccy in currencies:
        notes: list = []
        inputs = gather(ccy, now, feeds_cache, notes)
        prompt = ("Rellena la ficha de esta divisa con la información siguiente (JSON). Usa los ids de «fuentes» en sources.\n\n"
                  + json.dumps(inputs, ensure_ascii=False, indent=1))
        size = {"divisa": ccy, "caracteres_entrada": len(prompt) + system_chars,
                "tokens_entrada_estimados": round((len(prompt) + system_chars) / 3.5),
                "datos": len(inputs["datos_publicados"]), "agenda": len(inputs["agenda"]),
                "banco_central": len(inputs["banco_central_textos"]),
                "textos_completos": sum(1 for x in inputs["banco_central_textos"] if "texto" in x),
                "noticias": len(inputs["noticias"]), "avisos": notes}
        print(json.dumps(size, ensure_ascii=False))
        sizes.append(size)
        if args.simular:
            continue

        attempt, out, error = 1, {}, None
        while attempt <= 2:
            try:
                out = call_claude(prompt, schema)
                if out.get("is_error"):
                    raise RuntimeError(f"{out.get('subtype')}: {str(out.get('result'))[:300]}")
                record = complete(extract_sheet(out), ccy, inputs, now, model_id(out))
                S.append_record(SHEETS / f"{now:%Y-%m}.jsonl", record)
                _log(usage_line(out, ccy, run_id, attempt, True, None, now), now)
                error = None
                break
            except Exception as e:  # noqa: BLE001 — se anota y, si es de validación, se reintenta una vez
                error = f"{type(e).__name__}: {e}"[:600]
                _log(usage_line(out, ccy, run_id, attempt, False, error, now), now)
                if "rate_limit" in error or "usage limit" in error.lower() or attempt == 2:
                    break
                prompt += f"\n\nTu respuesta anterior no pasó la validación: {error}\nCorrígela y responde de nuevo con el JSON completo."
                attempt += 1
        if error:
            failures += 1
            print(f"{ccy}: sin ficha ({error})", file=sys.stderr)
            if "rate_limit" in error or "usage limit" in error.lower():
                print("Límite del plan alcanzado: se paran las demás divisas.", file=sys.stderr)
                break

    if args.simular and args.informe:
        total = sum(x["tokens_entrada_estimados"] for x in sizes)
        args.informe.parent.mkdir(parents=True, exist_ok=True)
        args.informe.write_text(json.dumps({"fecha": now.strftime("%Y-%m-%dT%H:%MZ"), "tokens_entrada_estimados_total": total,
                                            "divisas": sizes}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    if not args.simular:
        write_views(now)
    return 1 if failures and failures == len(currencies) else 0


def _log(line: dict, now: dt.datetime) -> None:
    USAGE.mkdir(parents=True, exist_ok=True)
    with (USAGE / f"{now:%Y-%m}.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(line, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    sys.exit(main())
