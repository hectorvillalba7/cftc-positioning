"""Recolector del calendario económico.

Cada ejecución (cada hora en días laborables, desde GitHub Actions):

1. Lee el RSS del calendario de Myfxbook, que trae para cada dato de hoy el
   anterior, el consenso y el dato real. Por cada dato de las nueve divisas
   con impacto alto o medio:
   - si aún no ha salido y no estaba registrado, añade un `event_pre`;
   - si ya ha salido y no estaba registrado, añade un `event_post` con la
     sorpresa bruta (real − consenso) y, si hay al menos 6 publicaciones
     anteriores del mismo dato en el registro, la sorpresa en σ.
2. Lee el feed semanal de Forex Factory y escribe la agenda de la semana en
   docs/data/fundamentals/agenda.json (una vista para la web, que se
   reescribe; no es parte del registro).

Los registros se validan con fundamentals/schemas.py y se añaden a
registro/eventos/AAAA-MM.jsonl, que nunca se reescribe.

Desde la raíz del repo:
    python -m fundamentals.calendario
    python -m fundamentals.calendario --rss prueba.xml --ff prueba.json --now 2026-12-02T14:00:00Z
"""

from __future__ import annotations

import argparse
import datetime as dt
import email.utils
import html
import json
import re
import statistics
import sys
import urllib.request
from pathlib import Path

from fundamentals import schemas as S

RSS_URL = "https://www.myfxbook.com/rss/forex-economic-calendar-events"
FF_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
UA = "Mozilla/5.0 (compatible; cftc-positioning/0.1; +https://github.com/hectorvillalba7/cftc-positioning)"
REGISTRY = Path("registro/eventos")
AGENDA = Path("docs/data/fundamentals/agenda.json")
INDEX = Path("docs/data/index.json")
MIN_SIGMA_N = 6
KEEP_IMPACT = {"high", "medium"}

# País en el enlace de Myfxbook -> divisa.
COUNTRY_CCY = {
    "united-states": "USD", "euro-area": "EUR", "eurozone": "EUR", "european-union": "EUR", "emu": "EUR",
    "germany": "EUR", "france": "EUR", "italy": "EUR", "spain": "EUR",
    "united-kingdom": "GBP", "japan": "JPY", "switzerland": "CHF", "canada": "CAD",
    "australia": "AUD", "new-zealand": "NZD", "mexico": "MXN",
}
LOWER_IS_GOOD = re.compile(r"unemployment|jobless|claimant|continuing claims|initial claims", re.I)
# Eventos que no informan sobre la divisa (inventarios, subastas, hipotecas…).
SKIP = re.compile(r"\beia\b|\bapi\b|baker hughes|crude|gasoline|distillate|natural gas|mortgage|auction|bill|bond yield", re.I)
EURO_AREA = {"euro-area", "eurozone", "european-union", "emu"}


# ---------------------------------------------------------------------------
# Lectura de fuentes
# ---------------------------------------------------------------------------

def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def parse_number(text: str | None) -> tuple[float | None, str | None]:
    """'2.1%' -> (2.1, '%'); '175K' -> (175000, 'K'); 'ARS20498.0B' -> (2.0498e13, 'ARS B')."""
    if not text:
        return None, None
    t = text.strip().replace(",", "").replace("−", "-")
    m = re.match(r"^([^\d\-+.]*)([-+]?\d*\.?\d+)\s*([%KMBT]?)", t)
    if not m:
        return None, None
    prefix, num, suffix = m.group(1).strip(), float(m.group(2)), m.group(3)
    scale = {"K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12}.get(suffix, 1)
    unit = " ".join(u for u in (prefix, suffix) if u) or None
    return num * scale, unit


def classify(name: str) -> str:
    n = name.lower()
    if re.search(r"speech|speaks|testimony|testifies|press conference|hearing", n):
        return "speech"
    if "minutes" in n:
        return "minutes"
    if re.search(r"rate decision|policy decision|monetary policy statement|cash rate|policy rate", n):
        return "meeting"
    return "data"


def _cells(row_html: str) -> list[str]:
    return re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row_html, re.S | re.I)


def _text(cell_html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", cell_html)).strip()


def parse_description(desc: str) -> dict:
    """Tabla con cabecera (Time left, Impact, Previous, Consensus, Actual) y una fila de datos."""
    raw = html.unescape(desc or "")
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", raw, re.S | re.I)
    out: dict = {}
    for i, row in enumerate(rows[:-1]):
        header = [_text(c).lower() for c in _cells(row)]
        if "actual" in header or "consensus" in header:
            values = _cells(rows[i + 1])
            for label, cell in zip(header, values):
                if "impact" in label:
                    m = re.search(r"(high|medium|low)-impact", cell, re.I)
                    out["impact"] = m.group(1).lower() if m else None
                elif "time" in label:
                    m = re.search(r"-?\d+", _text(cell))
                    out["time_left"] = int(m.group()) if m else None
                elif label in ("previous", "consensus", "actual"):
                    out[label] = _text(cell) or None
            break
    return out


def parse_rss(body: bytes) -> list[dict]:
    import xml.etree.ElementTree as ET

    items = []
    for it in ET.fromstring(body).iter("item"):
        get = lambda tag: (it.findtext(tag) or "").strip()  # noqa: E731
        link = get("link")
        m = re.search(r"/forex-economic-calendar/([a-z0-9-]+)/([a-z0-9-]+)", link)
        if not m:
            continue
        country, slug = m.group(1), m.group(2)
        when = email.utils.parsedate_to_datetime(get("pubDate"))
        if when.tzinfo is None:
            when = when.replace(tzinfo=dt.timezone.utc)
        items.append({"title": get("title"), "link": link, "country": country, "slug": slug,
                      "when": when.astimezone(dt.timezone.utc), **parse_description(get("description"))})
    return items


# ---------------------------------------------------------------------------
# Registro
# ---------------------------------------------------------------------------

def load_events() -> list[dict]:
    rows = []
    for f in sorted(REGISTRY.glob("*.jsonl")):
        rows += [json.loads(line) for line in f.read_text(encoding="utf-8").splitlines() if line.strip()]
    return rows


def pairs_with_max_out() -> dict[str, list[str]]:
    """Divisa -> pares con algún max out en el último reporte de la web."""
    if not INDEX.exists():
        return {}
    index = json.loads(INDEX.read_text())
    pairs = set()
    for report in index.get("reports", []):
        if report["key"] not in ("tff", "legacy"):
            continue
        for a in report["assets"]:
            name = a["name"].replace(" ", "")
            if a.get("latest_events") and len(name) == 6 and name[:3] in S.CURRENCIES and name[3:] in S.CURRENCIES:
                pairs.add(name)
    out: dict[str, list[str]] = {}
    for p in sorted(pairs):
        for ccy in (p[:3], p[3:]):
            out.setdefault(ccy, []).append(p)
    return out


def sigma_for(history: list[dict], currency: str, slug: str) -> tuple[float | None, int]:
    raws = [e["surprise_raw"] for e in history
            if e["record_type"] == "event_post" and e["currency"] == currency
            and e["event_id"].split("_", 2)[2] == slug and e.get("surprise_raw") is not None]
    if len(raws) < MIN_SIGMA_N:
        return None, len(raws)
    sd = statistics.pstdev(raws)
    return (sd if sd > 0 else None), len(raws)


def build_records(items: list[dict], history: list[dict], now: dt.datetime, max_out: dict[str, list[str]]) -> tuple[list, dict]:
    seen_pre = {e["event_id"] for e in history if e["record_type"] == "event_pre"}
    seen_post = {e["event_id"] for e in history if e["record_type"] == "event_post"}
    stats = {"elementos": len(items), "sin_divisa": 0, "impacto_bajo": 0, "descartados": 0, "pre": 0, "post": 0, "ya_registrados": 0}
    unknown = set()
    records = []
    for it in items:
        ccy = COUNTRY_CCY.get(it["country"])
        if not ccy:
            stats["sin_divisa"] += 1
            unknown.add(it["country"])
            continue
        if it.get("impact") not in KEEP_IMPACT:
            stats["impacto_bajo"] += 1
            continue
        kind = classify(it["title"])
        if SKIP.search(it["title"]) or (kind == "data" and not it.get("consensus")):
            stats["descartados"] += 1
            continue
        # En el euro, el país va delante: el IPC alemán y el de la eurozona son datos distintos.
        national = ccy == "EUR" and it["country"] not in EURO_AREA
        key = f"{it['country']}-{it['slug']}" if national else it["slug"]
        event_id = f"{it['when']:%Y-%m-%d}_{ccy}_{key}"
        name = it["title"] if national else re.sub(rf"^{re.escape(it['country'].replace('-', ' '))}\s+", "", it["title"], flags=re.I)
        consensus, unit_c = parse_number(it.get("consensus"))
        previous, unit_p = parse_number(it.get("previous"))
        actual, unit_a = parse_number(it.get("actual"))
        unit = unit_a or unit_c or unit_p
        higher_is_good = None if kind == "speech" else not bool(LOWER_IS_GOOD.search(it["title"]))
        src = S.Source(id="s1", kind="calendar", title=f"Myfxbook: {it['title']}", url=it["link"])
        released = actual is not None or (it.get("time_left") is not None and it["time_left"] < 0 and kind != "data")

        if actual is not None:
            if event_id in seen_post:
                stats["ya_registrados"] += 1
                continue
            raw = round(actual - consensus, 9) if consensus is not None else None
            sd, n = sigma_for(history, ccy, key)
            sigma = None
            if raw is not None and sd and higher_is_good is not None:
                sigma = round(raw / sd * (1 if higher_is_good else -1), 3)
            records.append(S.EventPost(
                record_id=S.make_record_id("event_post", event_id, now), as_of=now, sources=[src],
                event_id=event_id, currency=ccy, kind=kind, name=name, released_at=it["when"], impact=it["impact"],
                unit=unit, consensus=consensus, previous=previous, actual=actual, higher_is_good=higher_is_good,
                surprise_raw=raw, surprise_sigma=sigma, sigma_n=n,
            ))
            seen_post.add(event_id)
            stats["post"] += 1
        elif not released and it["when"] > now and event_id not in seen_pre:
            records.append(S.EventPre(
                record_id=S.make_record_id("event_pre", event_id, now), as_of=now, sources=[src],
                event_id=event_id, currency=ccy, kind=kind, name=name, scheduled_at=it["when"], impact=it["impact"],
                unit=unit, consensus=consensus, previous=previous, higher_is_good=higher_is_good,
                pairs_with_max_out=max_out.get(ccy, []),
            ))
            seen_pre.add(event_id)
            stats["pre"] += 1
        else:
            stats["ya_registrados"] += 1
    stats["paises_sin_divisa"] = sorted(unknown)
    return records, stats


# ---------------------------------------------------------------------------
# Agenda de la semana (vista para la web)
# ---------------------------------------------------------------------------

def build_agenda(ff: list[dict], now: dt.datetime, max_out: dict[str, list[str]]) -> dict:
    events = []
    for e in ff:
        ccy = e.get("country")
        impact = (e.get("impact") or "").lower()
        if ccy not in S.CURRENCIES or impact not in KEEP_IMPACT:
            continue
        try:
            when = dt.datetime.fromisoformat(e["date"]).astimezone(dt.timezone.utc)
        except (KeyError, ValueError):
            continue
        kind = classify(e.get("title", ""))
        if kind == "data" and not (e.get("forecast") or e.get("previous")):
            kind = "other"  # elecciones, cumbres, festivos…
        events.append({"cuando": when.strftime("%Y-%m-%dT%H:%MZ"), "divisa": ccy, "evento": e.get("title"),
                       "tipo": kind, "impacto": impact,
                       "consenso": e.get("forecast") or None, "anterior": e.get("previous") or None,
                       "pares_con_max_out": max_out.get(ccy, []), "pasado": when < now})
    events.sort(key=lambda x: x["cuando"])
    return {"generado": now.strftime("%Y-%m-%dT%H:%MZ"), "fuente": "Forex Factory, feed semanal", "eventos": events}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--rss", type=Path, help="RSS de Myfxbook guardado (para pruebas)")
    ap.add_argument("--ff", type=Path, help="JSON de Forex Factory guardado (para pruebas)")
    ap.add_argument("--now", help="momento de la ejecución en ISO 8601 (para pruebas)")
    ap.add_argument("--dry-run", action="store_true", help="no escribe nada")
    args = ap.parse_args()

    now = dt.datetime.fromisoformat(args.now.replace("Z", "+00:00")) if args.now else dt.datetime.now(dt.timezone.utc)
    max_out = pairs_with_max_out()
    summary: dict = {"ejecucion": now.strftime("%Y-%m-%dT%H:%MZ")}

    try:
        items = parse_rss(args.rss.read_bytes() if args.rss else fetch(RSS_URL))
        records, stats = build_records(items, load_events(), now, max_out)
        summary["myfxbook"] = stats
        if not args.dry_run:
            for r in records:
                S.append_record(REGISTRY / f"{now:%Y-%m}.jsonl", r)
    except Exception as e:  # noqa: BLE001 — una fuente caída no tumba la otra
        summary["myfxbook"] = {"error": f"{type(e).__name__}: {e}"[:300]}

    try:
        ff = json.loads(args.ff.read_bytes() if args.ff else fetch(FF_URL))
        agenda = build_agenda(ff, now, max_out)
        summary["agenda"] = {"eventos": len(agenda["eventos"])}
        if not args.dry_run:
            AGENDA.parent.mkdir(parents=True, exist_ok=True)
            AGENDA.write_text(json.dumps(agenda, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        summary["agenda"] = {"error": f"{type(e).__name__}: {e}"[:300]}

    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 1 if all("error" in v for k, v in summary.items() if k != "ejecucion") else 0


if __name__ == "__main__":
    sys.exit(main())
