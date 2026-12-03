"""Recolector del mercado de tipos: bono a 2 años frente al tipo oficial.

Para cada banco central guarda la brecha `gap_bp` = (bono a 2 años − tipo
oficial) × 100: por encima de cero, el mercado descuenta subidas; por
debajo, recortes. Es la aproximación gratuita a lo que descuenta el
mercado (ver fundamentals/FUENTES.md).

Tipo oficial, por orden de preferencia:
1. la API oficial del banco, si la tiene;
2. la última decisión de tipos del registro del calendario, si es más
   reciente que el punto de partida;
3. el punto de partida de fundamentals/tipos_oficiales.json.

Escribe:
- registro/mercado/AAAA-MM.jsonl: una línea por banco y día de dato
  (MarketGauge validado), que nunca se reescribe;
- docs/data/fundamentals/tipos.json: la última lectura de cada banco, para
  la web y los agentes, con el estado de cada fuente.

Desde la raíz del repo:
    python -m fundamentals.tipos
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import re
import sys
import urllib.request
import zipfile
from pathlib import Path

from fundamentals import schemas as S

UA = "Mozilla/5.0 (compatible; cftc-positioning/0.1; +https://github.com/hectorvillalba7/cftc-positioning)"
REGISTRY = Path("registro/mercado")
EVENTS = Path("registro/eventos")
OUT = Path("docs/data/fundamentals/tipos.json")
SEEDS = Path("fundamentals/tipos_oficiales.json")


def fetch(url: str, timeout: int = 40) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _num(text) -> float | None:
    try:
        v = float(str(text).strip().replace(",", ""))
    except (TypeError, ValueError):
        return None
    return v


# ---------------------------------------------------------------------------
# Lectores. Cada uno devuelve (fecha, valor en %).
# ---------------------------------------------------------------------------

def fred(series: str):
    rows = list(csv.reader(io.StringIO(fetch(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}").decode())))
    for date, value in reversed(rows[1:]):
        if _num(value) is not None:
            return dt.date.fromisoformat(date), _num(value)
    raise ValueError(f"FRED {series} sin datos")


def fred_mid(lower: str, upper: str):
    d1, lo = fred(lower)
    d2, hi = fred(upper)
    return max(d1, d2), round((lo + hi) / 2, 4)


def ecb(key: str):
    url = f"https://data-api.ecb.europa.eu/service/data/{key}?lastNObservations=5&format=csvdata"
    try:
        body = fetch(url).decode()
    except Exception:  # noqa: BLE001 — la API del BCE devuelve 503 a ratos
        import time
        time.sleep(20)
        body = fetch(url).decode()
    rows = [r for r in csv.DictReader(io.StringIO(body)) if _num(r.get("OBS_VALUE")) is not None]
    last = rows[-1]
    return dt.date.fromisoformat(last["TIME_PERIOD"][:10]), _num(last["OBS_VALUE"])


def boe_iadb(code: str):
    start = (dt.date.today() - dt.timedelta(days=60)).strftime("%d/%b/%Y")
    url = ("https://www.bankofengland.co.uk/boeapps/database/_iadb-fromshowcolumns.asp?csv.x=yes"
           f"&Datefrom={start}&Dateto=now&SeriesCodes={code}&CSVF=TN&UsingCodes=Y&VPD=Y&VFD=N")
    rows = list(csv.reader(io.StringIO(fetch(url).decode("utf-8", "replace"))))
    for row in reversed(rows):
        if len(row) >= 2 and _num(row[1]) is not None:
            return dt.datetime.strptime(row[0].strip(), "%d %b %Y").date(), _num(row[1])
    raise ValueError(f"BoE {code} sin datos: {rows[:2]}")


def boe_curve_2y():
    """Curva nominal diaria del BoE (zip con xlsx), vencimiento de 2 años."""
    import openpyxl

    z = zipfile.ZipFile(io.BytesIO(fetch("https://www.bankofengland.co.uk/-/media/boe/files/statistics/yield-curves/latest-yield-curve-data.zip")))
    names = [n for n in z.namelist() if re.search(r"nominal", n, re.I) and re.search(r"daily", n, re.I) and n.lower().endswith(".xlsx")]
    if not names:
        raise ValueError(f"sin xlsx nominal diario en el zip: {z.namelist()[:10]}")
    wb = openpyxl.load_workbook(io.BytesIO(z.read(sorted(names)[-1])), read_only=True, data_only=True)
    # La hoja de la curva completa ("4. spot curve"), no la del tramo corto.
    sheet = next((wb[s] for s in wb.sheetnames if "spot curve" in s.lower()),
                 next((wb[s] for s in wb.sheetnames if "spot" in s.lower()), wb[wb.sheetnames[0]]))
    rows = list(sheet.iter_rows(values_only=True))
    col = None
    for row in rows[:12]:
        label = str(row[0] or "").strip().lower()
        target = 2 if label.startswith("year") else 24 if label.startswith("month") else None
        if target is None:
            continue
        for j, v in enumerate(row):
            if j > 0 and isinstance(v, (int, float)) and abs(v - target) < 1e-3:
                col = j
                break
        if col is not None:
            break
    if col is None:
        raise ValueError(f"sin columna de 2 años; hojas {wb.sheetnames}")
    for row in reversed(rows):
        d = _as_date(row[0]) if row else None
        if d and len(row) > col and isinstance(row[col], (int, float)):
            return d, float(row[col])
    sample = [[repr(c)[:20] for c in r[:4]] for r in rows[:8]] + [[repr(c)[:20] for c in r[:4]] for r in rows[-3:]]
    raise ValueError(f"curva del BoE sin filas con fecha; hoja {sheet.title}, columna {col}, muestra {sample}")


def _as_date(v):
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    if isinstance(v, (int, float)) and 30000 < v < 80000:  # número de serie de Excel
        return dt.date(1899, 12, 30) + dt.timedelta(days=int(v))
    if isinstance(v, str):
        for fmt in ("%d %b %Y", "%d %b %y", "%Y-%m-%d", "%d/%m/%Y"):
            try:
                return dt.datetime.strptime(v.strip(), fmt).date()
            except ValueError:
                pass
    return None


def valet(series: str):
    data = json.loads(fetch(f"https://www.bankofcanada.ca/valet/observations/{series}/json?recent=5"))
    obs = [o for o in data["observations"] if _num(o.get(series, {}).get("v")) is not None]
    return dt.date.fromisoformat(obs[-1]["d"]), _num(obs[-1][series]["v"])


def rba(table: str, series_id: str):
    rows = list(csv.reader(io.StringIO(fetch(f"https://www.rba.gov.au/statistics/tables/csv/{table}-data.csv").decode("utf-8-sig", "replace"))))
    header = next((r for r in rows if r and r[0].strip().lower() == "series id"), None)
    if not header or series_id not in header:
        raise ValueError(f"RBA {table}: no está {series_id}; series {header[:8] if header else None}")
    j = header.index(series_id)
    for row in reversed(rows):
        if len(row) > j and _num(row[j]) is not None and re.match(r"\d{2}-[A-Za-z]{3}-\d{4}", row[0].strip()):
            return dt.datetime.strptime(row[0].strip(), "%d-%b-%Y").date(), _num(row[j])
    raise ValueError(f"RBA {table} sin datos de {series_id}")


def snb(cube: str, d0: str):
    body = fetch(f"https://data.snb.ch/api/cube/{cube}/data/csv/en").decode("utf-8-sig", "replace")
    rows = [[c.strip().strip('"') for c in line.split(";")] for line in body.splitlines() if ";" in line]
    header = next((i for i, r in enumerate(rows) if "Date" in r and "Value" in r), None)
    if header is None:
        raise ValueError(f"SNB {cube}: sin cabecera")
    names = rows[header]
    idate, ivalue = names.index("Date"), names.index("Value")
    idim = [i for i, n in enumerate(names) if re.fullmatch(r"D\d+", n, re.I)]
    data = [r for r in rows[header + 1:] if len(r) == len(names)]
    match = [r for r in data if any(r[i] == d0 for i in idim) and _num(r[ivalue]) is not None]
    if not match:
        dims = sorted({r[i] for r in data for i in idim})[:40]
        raise ValueError(f"SNB {cube}: no está {d0}; dimensiones {dims}")
    last = match[-1]
    d = last[idate]
    d = dt.date.fromisoformat(d if len(d) == 10 else d + "-01")
    return d, _num(last[ivalue])


def snb_issues_2y():
    """Rendimiento del bono de la Confederación con vencimiento residual más cercano a 2 años."""
    start = (dt.date.today() - dt.timedelta(days=20)).isoformat()
    body = fetch(f"https://data.snb.ch/api/cube/rendoeid/data/csv/en?fromDate={start}").decode("utf-8-sig", "replace")
    rows = [[c.strip().strip('"') for c in line.split(";")] for line in body.splitlines() if ";" in line]
    header = next((i for i, r in enumerate(rows) if "Date" in r and "Value" in r), None)
    if header is None:
        raise ValueError(f"SNB rendoeid: sin cabecera; inicio {rows[:3]}")
    names = rows[header]
    idate, ivalue = names.index("Date"), names.index("Value")
    dims = [i for i, n in enumerate(names) if re.fullmatch(r"D\d+", n, re.I)]
    data = [r for r in rows[header + 1:] if len(r) == len(names) and _num(r[ivalue]) is not None]
    if len(dims) < 2 or not data:
        raise ValueError(f"SNB rendoeid: formato inesperado {names}; filas {len(data)}")
    last_day = max(r[idate] for r in data)
    day = [r for r in data if r[idate] == last_day]
    # Una dimensión es la emisión y la otra la medida (rendimiento o vencimiento residual).
    measure_dim = min(dims, key=lambda i: len({r[i] for r in day}))
    issue_dim = next(i for i in dims if i != measure_dim)
    measures = sorted({r[measure_dim] for r in day})
    by_issue: dict = {}
    for r in day:
        by_issue.setdefault(r[issue_dim], {})[r[measure_dim]] = _num(r[ivalue])
    # La medida de vencimiento residual es la que toma valores de años (mayores y crecientes).
    def spread(m):
        vals = [v[m] for v in by_issue.values() if m in v]
        return max(vals) - min(vals) if vals else 0
    if len(measures) != 2:
        raise ValueError(f"SNB rendoeid: medidas {measures}")
    maturity, yld = sorted(measures, key=spread, reverse=True)
    best = min((v for v in by_issue.values() if maturity in v and yld in v), key=lambda v: abs(v[maturity] - 2))
    if abs(best[maturity] - 2) > 0.75:
        raise ValueError(f"SNB rendoeid: ninguna emisión cerca de 2 años (la más cercana, {best[maturity]})")
    return dt.date.fromisoformat(last_day[:10]), best[yld]


def mof_jgb_2y():
    body = fetch("https://www.mof.go.jp/english/policy/jgbs/reference/interest_rate/jgbcme.csv").decode("utf-8", "replace")
    rows = list(csv.reader(io.StringIO(body)))
    header = next((r for r in rows if any(c.strip() == "2Y" for c in r)), None)
    if not header:
        raise ValueError(f"MoF: sin columna 2Y; primeras filas {rows[:3]}")
    j = [c.strip() for c in header].index("2Y")
    for row in reversed(rows):
        if len(row) > j and _num(row[j]) is not None:
            raw = row[0].strip()
            for fmt in ("%Y/%m/%d", "%Y-%m-%d", "%Y.%m.%d"):
                try:
                    return dt.datetime.strptime(raw, fmt).date(), _num(row[j])
                except ValueError:
                    pass
            raise ValueError(f"MoF: fecha no reconocida {raw!r}")
    raise ValueError("MoF sin datos")


def rbnz_b2(kind: str):
    """Tabla B2 del RBNZ (xlsx): OCR o bono del Gobierno a 2 años."""
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(fetch("https://www.rbnz.govt.nz/-/media/project/sites/rbnz/files/statistics/series/b/b2/hb2-daily.xlsx")), read_only=True, data_only=True)
    ws = wb[wb.sheetnames[0]]
    rows = list(ws.iter_rows(values_only=True))
    pattern = r"official cash rate|\bocr\b" if kind == "ocr" else r"2[- ]?year"
    col = None
    for row in rows[:12]:
        for j, v in enumerate(row):
            if isinstance(v, str) and re.search(pattern, v, re.I) and (kind == "ocr" or re.search(r"govern", v, re.I)):
                col = j
                break
        if col is not None:
            break
    if col is None:
        heads = [v for row in rows[:6] for v in row if isinstance(v, str)][:30]
        raise ValueError(f"RBNZ B2: sin columna {kind}; cabeceras {heads}")
    for row in reversed(rows):
        if isinstance(row[0], (dt.datetime, dt.date)) and isinstance(row[col], (int, float)):
            d = row[0].date() if isinstance(row[0], dt.datetime) else row[0]
            return d, float(row[col])
    raise ValueError("RBNZ B2 sin filas con fecha")


READERS = {"fred": fred, "fred_mid": fred_mid, "ecb": ecb, "boe": boe_iadb, "boe_curve": boe_curve_2y, "snb_issues": snb_issues_2y,
           "valet": valet, "rba": rba, "snb": snb, "mof": mof_jgb_2y, "rbnz": rbnz_b2}

# banco: (divisa, fuentes del tipo oficial, fuentes del bono a 2 años)
BANKS = {
    "Fed": ("USD", [("fred_mid", ("DFEDTARL", "DFEDTARU"))], [("fred", ("DGS2",))]),
    "BCE": ("EUR", [("ecb", ("FM/D.U2.EUR.4F.KR.DFR.LEV",))], [("ecb", ("YC/B.U2.EUR.4F.G_N_A.SV_C_YM.SR_2Y",))]),
    "BoE": ("GBP", [("boe", ("IUDBEDR",))], [("boe_curve", ())]),
    "BoJ": ("JPY", [], [("mof", ())]),
    "SNB": ("CHF", [("snb", ("snbgwdzid", "LZ"))], [("snb_issues", ())]),
    "BoC": ("CAD", [("valet", ("V39079",))], [("valet", ("BD.CDN.2YR.DQ.YLD",))]),
    "RBA": ("AUD", [("rba", ("f1", "FIRMMCRTD"))], [("rba", ("f2", "FCMYGBAG2D"))]),
    "RBNZ": ("NZD", [("rbnz", ("ocr",))], [("rbnz", ("2y",))]),
    "Banxico": ("MXN", [], []),
}


MAX_AGE_DAYS = 10


def read_first(sources, log, max_age=None):
    for name, args in sources:
        label = f"{name}{args}"
        try:
            d, v = READERS[name](*args)
            if max_age is not None and (dt.date.today() - d).days > max_age:
                raise ValueError(f"dato viejo: {d.isoformat()}")
            log.append({"fuente": label, "ok": True, "fecha": d.isoformat(), "valor": v})
            return d, v, label
        except Exception as e:  # noqa: BLE001 — se anota y se prueba la siguiente
            log.append({"fuente": label, "ok": False, "error": f"{type(e).__name__}: {e}"[:300]})
    return None


def latest_decision(ccy: str):
    """Última decisión de tipos del registro del calendario para esa divisa."""
    best = None
    for f in sorted(EVENTS.glob("*.jsonl")):
        for line in f.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            e = json.loads(line)
            if e.get("record_type") == "event_post" and e.get("currency") == ccy and e.get("kind") == "meeting" and e.get("actual") is not None:
                d = dt.datetime.fromisoformat(e["released_at"].replace("Z", "+00:00")).date()
                if best is None or d > best[0]:
                    best = (d, e["actual"], f"calendario: {e['name']} ({e['event_id']})")
    return best


def policy_rate(bank, ccy, sources, seeds, log):
    got = read_first(sources, log)
    if got:
        return got
    seed = seeds.get(bank)
    decision = latest_decision(ccy)
    if decision and (not seed or decision[0] >= dt.date.fromisoformat(seed["since"])):
        log.append({"fuente": decision[2], "ok": True, "fecha": decision[0].isoformat(), "valor": decision[1]})
        return decision
    if seed:
        log.append({"fuente": "tipos_oficiales.json", "ok": True, "fecha": seed["since"], "valor": seed["rate"], "nota": seed["fuente"]})
        return dt.date.fromisoformat(seed["since"]), seed["rate"], f"punto de partida: {seed['fuente']}"
    return None


def main() -> int:
    now = dt.datetime.now(dt.timezone.utc)
    seeds = {k: v for k, v in json.loads(SEEDS.read_text()).items() if not k.startswith("_")}
    recorded = set()
    for f in REGISTRY.glob("*.jsonl"):
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.strip():
                g = json.loads(line)
                recorded.add((g["bank"], g["observed_on"]))

    view = {"generado": now.strftime("%Y-%m-%dT%H:%MZ"), "bancos": []}
    new = 0
    for bank, (ccy, policy_sources, yield_sources) in BANKS.items():
        log: list = []
        pol = policy_rate(bank, ccy, policy_sources, seeds, log)
        y2 = read_first(yield_sources, log, max_age=MAX_AGE_DAYS)
        entry = {"banco": bank, "divisa": ccy, "fuentes": log}
        if pol:
            entry.update(tipo_oficial=pol[1], tipo_fecha=pol[0].isoformat(), tipo_fuente=pol[2])
        if y2:
            entry.update(bono_2y=y2[1], bono_fecha=y2[0].isoformat(), bono_fuente=y2[2])
        if pol and y2:
            y2 = (y2[0], round(y2[1], 4), y2[2])
            entry["bono_2y"] = y2[1]
            gauge = S.MarketGauge(bank=bank, policy_rate=pol[1], yield_2y=y2[1], gap_bp=round((y2[1] - pol[1]) * 100, 1),
                                  observed_on=y2[0], source=f"{y2[2]} / {pol[2]}"[:300])
            entry["gap_bp"] = gauge.gap_bp
            entry["estado"] = "ok"
            if (bank, gauge.observed_on.isoformat()) not in recorded:
                REGISTRY.mkdir(parents=True, exist_ok=True)
                with (REGISTRY / f"{now:%Y-%m}.jsonl").open("a", encoding="utf-8") as f:
                    f.write(json.dumps({"as_of": now.strftime("%Y-%m-%dT%H:%M:%SZ"), **gauge.model_dump(mode="json")}, ensure_ascii=False) + "\n")
                new += 1
        else:
            entry["estado"] = "sin bono" if pol else ("sin tipo oficial" if y2 else "sin datos")
        view["bancos"].append(entry)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(view, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for b in view["bancos"]:
        print(f"{b['banco']:8} {b['estado']:16} tipo={b.get('tipo_oficial')} bono={b.get('bono_2y')} brecha={b.get('gap_bp')}")
        for s in b["fuentes"]:
            if not s["ok"]:
                print(f"    fallo {s['fuente']}: {s['error']}")
    print(f"registros nuevos: {new}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
