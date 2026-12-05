"""Agente de veredictos: dice en qué escenario está cada par con max out activo.

Para cada par con max out activo en la web COT (fundamentals/maxouts.py) reúne:
- el lado saturado y qué columnas están en max out (sin cifras);
- la última ficha de las dos divisas (registro/fichas);
- la brecha del bono a 2 años frente al tipo oficial de los dos bancos;
- un resumen del precio del par (Yahoo Finance), solo para juzgar si el
  motivo ya está descontado;
- la agenda de esta semana de las dos divisas, con un event_id por evento;
- las señales tras los datos de los últimos días (regla del NewsPivot,
  fundamentals/reacciones.py);
- su veredicto anterior, si lo hay.

Con eso llama a Claude Code como el agente de fichas, completa los campos del
código (par, lado saturado, max out, fichas usadas, brechas y los datos del
catalizador, que salen de la agenda), valida el veredicto con
fundamentals/schemas.py y lo añade a registro/veredictos/AAAA-MM.jsonl.
El consumo queda en registro/consumo con agente = "veredictos".

Desde la raíz del repo:
    python -m fundamentals.veredictos                 # todos los pares con max out activo
    python -m fundamentals.veredictos --pares AUDUSD  # solo uno
    python -m fundamentals.veredictos --simular       # reúne todo y mide el tamaño, sin llamar a Claude
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

from fundamentals import fichas as F
from fundamentals import maxouts as M
from fundamentals import reacciones as R
from fundamentals import schemas as S

PROMPT_VERSION = "0.2"  # 0.2: señales tras los datos (NewsPivot)
SYSTEM_PROMPT = Path("fundamentals/prompts/veredicto_sistema.md")
VERDICTS = Path("registro/veredictos")
OUT_VERDICTS = Path("docs/data/fundamentals/veredictos.json")
WEB_COT = "https://hectorvillalba7.github.io/cftc-positioning/"
SIDE_ES = {"long": "largo", "short": "corto"}


# ---------------------------------------------------------------------------
# Entrada del agente
# ---------------------------------------------------------------------------

def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or "evento"


def agenda_for(pair: str) -> list[dict]:
    """Eventos que faltan esta semana de las dos divisas del par, con event_id."""
    if not F.AGENDA.exists():
        return []
    out = []
    for e in json.loads(F.AGENDA.read_text())["eventos"]:
        if e["divisa"] in (pair[:3], pair[3:]) and not e["pasado"]:
            out.append({"event_id": f"{e['cuando'][:10]}_{e['divisa']}_{slug(e['evento'])}", "cuando": e["cuando"],
                        "divisa": e["divisa"], "evento": e["evento"], "tipo": e["tipo"], "impacto": e["impacto"],
                        "consenso": e["consenso"], "anterior": e["anterior"]})
    return out


def gauge_record(bank: str) -> dict | None:
    """Brecha del bono de un banco, en el formato de schemas.MarketGauge."""
    if not F.RATES.exists():
        return None
    g = next((b for b in json.loads(F.RATES.read_text())["bancos"] if b["banco"] == bank), None)
    if not g or g.get("gap_bp") is None:
        return None
    return {"bank": bank, "policy_rate": g["tipo_oficial"], "yield_2y": g["bono_2y"], "gap_bp": g["gap_bp"],
            "observed_on": g["bono_fecha"], "source": "docs/data/fundamentals/tipos.json"}


def yahoo_closes(pair: str) -> list[tuple[str, float]]:
    """Cierres diarios del último año, de más antiguo a más reciente."""
    import yfinance as yf  # solo hace falta en GitHub Actions

    df = yf.download(f"{pair}=X", period="1y", interval="1d", progress=False, auto_adjust=False)
    if df is None or df.empty:
        raise RuntimeError(f"Yahoo no devuelve precios de {pair}=X")
    close = df["Close"]
    if hasattr(close, "columns"):  # columnas MultiIndex en versiones recientes
        close = close.iloc[:, 0]
    return [(d.strftime("%Y-%m-%d"), float(v)) for d, v in close.dropna().items()]


price_source = yahoo_closes  # las pruebas lo cambian por uno sin red


def price_summary(pair: str, since: str) -> dict:
    closes = price_source(pair)
    if len(closes) < 70:
        raise RuntimeError(f"solo {len(closes)} cierres de {pair}")
    last_date, last = closes[-1]

    def change(n):
        return round((last / closes[-1 - n][1] - 1) * 100, 2)

    year = [c for _, c in closes[-260:]]
    hi, lo = max(year), min(year)
    first = next(((d, c) for d, c in closes if d >= since), closes[-1])
    return {
        "ultimo_cierre": {"fecha": last_date, "cierre": round(last, 5)},
        "variacion_pct": {"1_semana": change(5), "4_semanas": change(20), "13_semanas": change(65)},
        "rango_52_semanas": {"maximo": round(hi, 5), "minimo": round(lo, 5),
                             "posicion_pct": round((last - lo) / (hi - lo) * 100, 1) if hi > lo else None},
        "desde_el_primer_max_out_activo": {"fecha": first[0], "cierre": round(first[1], 5),
                                           "variacion_pct": round((last / first[1] - 1) * 100, 2)},
    }


def compact_sheet(sheet: dict) -> tuple[dict, list[dict]]:
    """La ficha sin metadatos y con sus fuentes renombradas (AUD-s1…)."""
    ccy = sheet["currency"]
    rename = {s["id"]: f"{ccy}-{s['id']}" for s in sheet.get("sources", [])}
    sources = [{**{k: v for k, v in s.items() if k != "snapshot" and v is not None}, "id": rename[s["id"]]}
               for s in sheet.get("sources", [])]
    cb = json.loads(json.dumps(sheet["central_bank"]))
    for m in cb.get("members", []):
        m["source_id"] = rename.get(m.get("source_id"))
    keep = {k: sheet[k] for k in ("as_of", "changes", "scores", "economy", "inflation_target", "surprises", "narrative", "outlook") if k in sheet}
    keep["central_bank"] = cb
    keep["fuentes_de_la_ficha"] = [s["id"] for s in sources]
    return keep, sources


def signals_for(pair: str, now: dt.datetime, days: int = 7) -> list[dict]:
    """Señales del NewsPivot de este par en los datos de los últimos días.

    Los datos de una divisa que salen a la vez (nóminas, paro, salarios…) van
    juntos en un paquete: el precio reacciona al conjunto, no a cada uno.
    """
    packages: dict[tuple[str, str], dict] = {}
    for post in R.latest_posts().values():
        released = dt.datetime.fromisoformat(post["released_at"].replace("Z", "+00:00"))
        if now - released > dt.timedelta(days=days):
            continue
        for r in post.get("reactions", []):
            if r["pair"] != pair:
                continue
            when = released.strftime("%Y-%m-%d %H:%MZ")
            pkg = packages.setdefault((when, post["currency"]), {"fecha": when, "divisa": post["currency"],
                                                                 "cierres_h4_mirados": len(r["h4_closes"]), "datos": []})
            pkg["datos"].append({"dato": post["name"], "impacto": post.get("impact"), "real": post.get("actual"),
                                 "consenso": post.get("consensus"),
                                 "sorpresa_frente_al_lado_saturado": r["surprise_vs_crowded"], "senal": r["signal"]})
    return [packages[k] for k in sorted(packages)]


def last_verdict(pair: str) -> dict | None:
    best = None
    for f in sorted(VERDICTS.glob("*.jsonl")):
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                if r["pair"] == pair and (best is None or r["as_of"] > best["as_of"]):
                    best = r
    return best


def gather(pair: str, entry: dict, notes: list, now: dt.datetime | None = None) -> dict:
    now = now or dt.datetime.now(dt.timezone.utc)
    sources = [{"id": "cot", "kind": "cot", "title": f"Web COT: max out activos de {pair}", "url": WEB_COT}]
    fichas, sheet_ids = {}, []
    for ccy in (pair[:3], pair[3:]):
        sheet = F.last_sheet(ccy)
        if sheet:
            fichas[ccy], srcs = compact_sheet(sheet)
            sources += srcs
            sheet_ids.append(sheet["record_id"])
        else:
            fichas[ccy] = None
            notes.append(f"sin ficha de {ccy}")

    gauges = [g for g in (gauge_record(S.CENTRAL_BANKS[c]) for c in (pair[:3], pair[3:])) if g]
    if gauges:
        sources.append({"id": "tipos", "kind": "market_data", "title": "Bono a 2 años frente al tipo oficial",
                        "url": None})
    agenda = agenda_for(pair)
    if agenda:
        sources.append({"id": "agenda", "kind": "calendar", "title": f"Agenda Forex Factory de {pair[:3]} y {pair[3:]}",
                        "url": "https://www.forexfactory.com/calendar"})
    since = min(m["cot_date"] for m in entry["max_outs"])
    try:
        price = price_summary(pair, since)
        sources.append({"id": "precio", "kind": "market_data", "title": f"Cierres diarios de {pair} (Yahoo Finance)",
                        "url": f"https://finance.yahoo.com/quote/{pair}=X"})
    except Exception as e:  # noqa: BLE001 — sin precio, el agente lo dice en price_note
        price = None
        notes.append(f"precio de {pair}: {type(e).__name__}: {e}"[:200])

    signals = signals_for(pair, now)
    if signals:
        sources.append({"id": "reacciones", "kind": "market_data", "url": None,
                        "title": f"Reacción de {pair} tras los datos (regla del NewsPivot)"})
    previous = last_verdict(pair)
    side = entry["crowded_side"]
    return {
        "par": pair,
        "lado_saturado": side,
        "lado_saturado_explicado": (f"{SIDE_ES[side]} en {pair}: el posicionamiento especulativo está cargado en "
                                    f"{'compras' if side == 'long' else 'ventas'} de {pair}, y el giro iría en contra."),
        "max_out_activos": [M.describe(m) for m in entry["max_outs"]],
        "fichas": fichas,
        "mercado_de_tipos": [{k: g[k] for k in ("bank", "policy_rate", "yield_2y", "gap_bp", "observed_on")} for g in gauges],
        "precio": price,
        "agenda": agenda,
        "senales_tras_datos": signals,
        "veredicto_anterior": ({k: previous[k] for k in ("as_of", "motive", "motive_state", "priced_in", "catalyst", "scenario", "scenario_reason")}
                               if previous else None),
        "fuentes": sources,
        "_sheet_ids": sheet_ids,
        "_gauges": gauges,
    }


def prompt_for(inputs: dict) -> str:
    view = {k: v for k, v in inputs.items() if not k.startswith("_")}
    return ("Da el veredicto de este par con la información siguiente (JSON). Usa los ids de «fuentes» en sources y en evidence.\n\n"
            + json.dumps(view, ensure_ascii=False, indent=1))


def agent_schema() -> dict:
    return S._drop_code_fields(S.PairVerdict.model_json_schema())


# ---------------------------------------------------------------------------
# Campos del código y validación
# ---------------------------------------------------------------------------

def complete(verdict: dict, pair: str, entry: dict, inputs: dict, now: dt.datetime, model: str = F.MODEL) -> S.PairVerdict:
    canonical = {s["id"]: s for s in inputs["fuentes"]}
    for ev in verdict.get("evidence", []):
        ev["source_ids"] = [i for i in ev.get("source_ids", []) if i in canonical]
    used = ["cot"] + [s.get("id") for s in verdict.get("sources", [])] + [i for ev in verdict.get("evidence", []) for i in ev["source_ids"]]
    verdict["sources"] = [{k: v for k, v in canonical[i].items() if v is not None} for i in dict.fromkeys(used) if i in canonical]

    cat = verdict.get("catalyst")
    if cat:
        agenda = {e["event_id"]: e for e in inputs["agenda"]}
        ev = agenda.get(cat.get("event_id"))
        if not ev:
            raise ValueError(f"catalyst.event_id «{cat.get('event_id')}» no está en la agenda que se te dio; "
                             "elige uno de la agenda o deja catalyst = null con escenario 1")
        cat.update(date=ev["cuando"][:10], currency=ev["divisa"], name=ev["evento"])
        if "agenda" not in [s["id"] for s in verdict["sources"]]:
            verdict["sources"].append({k: v for k, v in canonical["agenda"].items() if v is not None})

    verdict.setdefault("priced_in", {})["gauges"] = inputs["_gauges"]
    for r in verdict["priced_in"].get("rates", []):
        r["p_market"] = None  # la Fed con futuros de fed funds está pendiente
    verdict.update(pair=pair, crowded_side=entry["crowded_side"], max_outs=M.schema_max_outs(entry),
                   sheet_ids=inputs["_sheet_ids"], record_id=S.make_record_id("pair_verdict", pair, now),
                   as_of=now.isoformat(), model=model, prompt_version=PROMPT_VERSION)
    return S.PairVerdict.model_validate(verdict)


# ---------------------------------------------------------------------------
# Vista para la web
# ---------------------------------------------------------------------------

def write_views(now: dt.datetime, entries: dict[str, dict], skipped: dict[str, str]) -> None:
    latest = {}
    for pair in entries:
        v = last_verdict(pair)
        if v:
            latest[pair] = v
    OUT_VERDICTS.parent.mkdir(parents=True, exist_ok=True)
    OUT_VERDICTS.write_text(json.dumps({
        "generado": now.strftime("%Y-%m-%dT%H:%MZ"),
        "pares_con_max_out": sorted(entries),
        "sin_veredicto": skipped,
        "veredictos": latest,
    }, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    F.write_usage_view(now)


# ---------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--pares", default="", help="lista separada por comas; por defecto, todos los pares con max out activo")
    ap.add_argument("--simular", action="store_true", help="reúne la entrada y mide su tamaño, sin llamar a Claude ni escribir el registro")
    args = ap.parse_args()

    now = dt.datetime.now(dt.timezone.utc).replace(second=0, microsecond=0)
    run_id = now.strftime("%Y%m%dT%H%MZ")
    entries = M.active()
    wanted = {p.strip().upper() for p in args.pares.split(",") if p.strip()}
    if wanted:
        entries = {p: e for p, e in entries.items() if p in wanted}
    skipped: dict[str, str] = {}
    schema = agent_schema()
    system_chars = len(SYSTEM_PROMPT.read_text(encoding="utf-8")) + len(json.dumps(schema, ensure_ascii=False))
    done, failures = 0, 0

    for pair, entry in entries.items():
        if not entry["crowded_side"]:
            skipped[pair] = ("max out con lados contradictorios" if entry["conflict"]
                             else "solo max out de traders totales, que no dicen lado")
            print(f"{pair}: sin veredicto ({skipped[pair]})")
            continue
        notes: list = []
        inputs = gather(pair, entry, notes, now)
        prompt = prompt_for(inputs)
        print(json.dumps({"par": pair, "lado_saturado": entry["crowded_side"], "max_out": len(entry["max_outs"]),
                          "tokens_entrada_estimados": round((len(prompt) + system_chars) / 3.5),
                          "agenda": len(inputs["agenda"]), "precio": inputs["precio"] is not None, "avisos": notes},
                         ensure_ascii=False))
        if args.simular:
            continue

        attempt, out, error = 1, {}, None
        while attempt <= 2:
            try:
                out = F.call_claude(prompt, schema, SYSTEM_PROMPT)
                if out.get("is_error"):
                    raise RuntimeError(f"{out.get('subtype')}: {str(out.get('result'))[:300]}")
                record = complete(F.extract_sheet(out), pair, entry, inputs, now, F.model_id(out))
                S.append_record(VERDICTS / f"{now:%Y-%m}.jsonl", record)
                F._log(F.usage_line(out, pair, run_id, attempt, True, None, now, agente="veredictos"), now)
                error = None
                done += 1
                break
            except Exception as e:  # noqa: BLE001 — se anota y, si es de validación, se reintenta una vez
                error = f"{type(e).__name__}: {e}"[:600]
                F._log(F.usage_line(out, pair, run_id, attempt, False, error, now, agente="veredictos"), now)
                if "rate_limit" in error or "usage limit" in error.lower() or attempt == 2:
                    break
                prompt += f"\n\nTu respuesta anterior no pasó la validación: {error}\nCorrígela y responde de nuevo con el JSON completo."
                attempt += 1
        if error:
            failures += 1
            skipped[pair] = f"error: {error[:200]}"
            print(f"{pair}: sin veredicto ({error})", file=sys.stderr)
            if "rate_limit" in error or "usage limit" in error.lower():
                print("Límite del plan alcanzado: se paran los demás pares.", file=sys.stderr)
                break

    if not args.simular:
        write_views(now, entries, skipped)
    if not entries:
        print("Sin pares con max out activo.")
    return 1 if failures and not done else 0


if __name__ == "__main__":
    sys.exit(main())
