"""Reacción del precio tras cada dato (regla del NewsPivot).

Para cada dato publicado de los últimos días (registro/eventos) cuya divisa
está en un par con max out activo (fundamentals/maxouts.py):

- NewsPivot: el cierre de la vela de 5 minutos justo antes de la publicación.
- Cierres H4 desde la publicación, con las velas H4 alineadas al cierre de
  Nueva York (17:00 NY), como en MT5 con hora de servidor GMT+2/+3.
- Sorpresa frente al lado saturado: con la sorpresa en σ si ya hay historia
  (schemas.surprise_side); mientras no la hay, en línea solo si el dato
  coincide con el consenso, y si no, por el signo de la sorpresa.
- moved_with_surprise: algún cierre H4 más allá del NewsPivot en la
  dirección de la sorpresa. recrossed_pivot: después volvió a cerrar al otro lado.
- La señal la da schemas.classify_reaction.

Se escribe dos veces por dato, como un event_post nuevo (vale el último):
con 2 cierres H4 (la señal temprana) y con 6 (la definitiva, 24 horas).

    python -m fundamentals.reacciones            # cada hora, tras el calendario
    python -m fundamentals.reacciones --dry-run  # calcula e imprime, sin escribir
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

from fundamentals import maxouts as M
from fundamentals import schemas as S

REGISTRY = Path("registro/eventos")
OUT_DATA = Path("docs/data/fundamentals/datos.json")
VIEW_DAYS = 30
NY = ZoneInfo("America/New_York")
LOOKBACK_DAYS = 7
STAGES = (2, 6)
PIVOT_MAX_GAP = dt.timedelta(minutes=30)


def latest_posts(registry: Path | None = None) -> dict[str, dict]:
    """event_id -> último event_post registrado."""
    out: dict[str, dict] = {}
    for f in sorted((registry or REGISTRY).glob("*.jsonl")):
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                if r["record_type"] == "event_post":
                    out[r["event_id"]] = r
    return out


def yahoo_bars(pair: str) -> list[tuple[dt.datetime, float]]:
    """Velas de 5 minutos de los últimos 10 días: (inicio en UTC, cierre)."""
    import yfinance as yf  # solo hace falta en GitHub Actions

    df = yf.download(f"{pair}=X", period="10d", interval="5m", progress=False, auto_adjust=False)
    if df is None or df.empty:
        raise RuntimeError(f"Yahoo no devuelve velas de {pair}=X")
    close = df["Close"]
    if hasattr(close, "columns"):
        close = close.iloc[:, 0]
    return [(t.to_pydatetime().astimezone(dt.timezone.utc), float(v)) for t, v in close.dropna().items()]


bar_source = yahoo_bars  # las pruebas lo cambian por uno sin red


def h4_start(t: dt.datetime) -> dt.datetime:
    """Inicio de la vela H4 que contiene t (límites a las 17, 21, 1, 5, 9 y 13 h de Nueva York)."""
    ny = t.astimezone(NY).replace(minute=0, second=0, microsecond=0)
    return (ny - dt.timedelta(hours=(ny.hour - 1) % 4)).astimezone(dt.timezone.utc)


def h4_closes_after(bars: list[tuple[dt.datetime, float]], released: dt.datetime, now: dt.datetime) -> list[float]:
    """Cierres de las velas H4 ya terminadas desde la que contiene la publicación."""
    first = h4_start(released)
    closes: dict[dt.datetime, float] = {}
    for start, close in bars:
        if start >= first:
            closes[h4_start(start)] = close  # la última vela de 5 min de cada H4 es su cierre
    return [c for s, c in sorted(closes.items()) if s + dt.timedelta(hours=4) <= now][:max(STAGES)]


def newspivot(bars: list[tuple[dt.datetime, float]], released: dt.datetime) -> float | None:
    before = [(s, c) for s, c in bars if s < released]
    if not before or released - before[-1][0] > PIVOT_MAX_GAP:
        return None
    return before[-1][1]


def surprise_for_currency(post: dict) -> float | None:
    """Sorpresa con signo para la divisa: en σ si la hay; si no, ±inf por el signo (0 si coincide)."""
    if post.get("surprise_sigma") is not None:
        return post["surprise_sigma"]
    raw, good = post.get("surprise_raw"), post.get("higher_is_good")
    if raw is None or good is None:
        return None
    if raw == 0:
        return 0.0
    return float("inf") if (raw > 0) == good else float("-inf")


def reaction(post: dict, pair: str, crowded: str, bars: list, now: dt.datetime, limit: int | None = None) -> dict | None:
    released = dt.datetime.fromisoformat(post["released_at"].replace("Z", "+00:00"))
    s = surprise_for_currency(post)
    pivot = newspivot(bars, released)
    closes = h4_closes_after(bars, released, now)[:limit]
    if s is None or pivot is None or not closes:
        return None
    vs = S.surprise_side(s, crowded, post["currency"], pair)
    moved = recrossed = False
    if vs != "in_line":
        up = s > 0 if post["currency"] == pair[:3] else s < 0  # dirección del par según la sorpresa
        beyond = [(c > pivot) if up else (c < pivot) for c in closes]
        if any(beyond):
            moved = True
            first = beyond.index(True)
            recrossed = any((c < pivot) if up else (c > pivot) for c in closes[first + 1:])
    return {"pair": pair, "crowded_side": crowded, "newspivot": round(pivot, 5), "surprise_vs_crowded": vs,
            "h4_closes": [round(c, 5) for c in closes], "moved_with_surprise": moved, "recrossed_pivot": recrossed,
            "signal": S.classify_reaction(vs, moved, recrossed)}


def pending(posts: dict[str, dict], active: dict[str, dict], now: dt.datetime) -> list[tuple[dict, list[tuple[str, str]]]]:
    """Datos recientes con sorpresa y pares con max out que aún no tienen la reacción de su etapa."""
    pairs_by_ccy: dict[str, list[tuple[str, str]]] = {}
    for pair, e in active.items():
        if e["crowded_side"]:
            for ccy in (pair[:3], pair[3:]):
                pairs_by_ccy.setdefault(ccy, []).append((pair, e["crowded_side"]))
    out = []
    for post in posts.values():
        released = dt.datetime.fromisoformat(post["released_at"].replace("Z", "+00:00"))
        if now - released > dt.timedelta(days=LOOKBACK_DAYS) or surprise_for_currency(post) is None:
            continue
        pairs = pairs_by_ccy.get(post["currency"])
        done = min((len(r["h4_closes"]) for r in post.get("reactions", [])), default=0)
        if pairs and done < max(STAGES):
            out.append((post, pairs))
    return out


def write_view(now: dt.datetime) -> None:
    """docs/data/fundamentals/datos.json: los datos de los últimos 30 días, con su reacción, para la web."""
    rows = []
    for post in latest_posts().values():
        released = dt.datetime.fromisoformat(post["released_at"].replace("Z", "+00:00"))
        if now - released <= dt.timedelta(days=VIEW_DAYS):
            rows.append({"event_id": post["event_id"], "divisa": post["currency"], "tipo": post["kind"], "dato": post["name"],
                         "publicado": released.strftime("%Y-%m-%dT%H:%MZ"), "impacto": post.get("impact"),
                         "unidad": post.get("unit"), "real": post.get("actual"), "consenso": post.get("consensus"),
                         "anterior": post.get("previous"), "mas_alto_es_bueno": post.get("higher_is_good"),
                         "sorpresa_bruta": post.get("surprise_raw"), "sorpresa_sigma": post.get("surprise_sigma"),
                         "sigma_n": post.get("sigma_n"), "reacciones": post.get("reactions", [])})
    rows.sort(key=lambda r: r["publicado"], reverse=True)
    OUT_DATA.parent.mkdir(parents=True, exist_ok=True)
    OUT_DATA.write_text(json.dumps({"generado": now.strftime("%Y-%m-%dT%H:%MZ"), "datos": rows}, ensure_ascii=False, indent=1) + "\n",
                        encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true", help="calcula e imprime, sin escribir")
    ap.add_argument("--now", help="momento de la ejecución en ISO 8601 (para pruebas)")
    args = ap.parse_args()

    now = (dt.datetime.fromisoformat(args.now.replace("Z", "+00:00")) if args.now
           else dt.datetime.now(dt.timezone.utc)).replace(second=0, microsecond=0)
    todo = pending(latest_posts(), M.active(), now)
    bars_cache: dict[str, list] = {}
    written, errors = 0, []
    for post, pairs in todo:
        for pair, _ in pairs:
            if pair not in bars_cache:
                try:
                    bars_cache[pair] = bar_source(pair)
                except Exception as e:  # noqa: BLE001
                    bars_cache[pair] = []
                    errors.append(f"{pair}: {type(e).__name__}: {e}"[:200])
        reactions = [r for r in (reaction(post, p, c, bars_cache[p], now) for p, c in pairs) if r]
        if not reactions:
            continue
        have = min((len(r["h4_closes"]) for r in post.get("reactions", [])), default=0)
        got = min(len(r["h4_closes"]) for r in reactions)
        stage = max((s for s in STAGES if got >= s), default=0)
        if stage <= have:
            continue  # todavía no hay velas para la siguiente etapa
        reactions = [r for r in (reaction(post, p, c, bars_cache[p], now, limit=stage) for p, c in pairs) if r]
        record = S.EventPost.model_validate({**post, "record_id": S.make_record_id("event_post", post["event_id"], now),
                                             "as_of": now.isoformat(), "reactions": reactions})
        print(json.dumps({"dato": post["event_id"], "etapa": f"{stage} cierres H4",
                          "reacciones": {r["pair"]: f"{r['surprise_vs_crowded']} → {r['signal']}" for r in reactions}},
                         ensure_ascii=False))
        if not args.dry_run:
            S.append_record(REGISTRY / f"{now:%Y-%m}.jsonl", record)
        written += 1
    if not args.dry_run:
        write_view(now)
    print(json.dumps({"ejecucion": now.strftime("%Y-%m-%dT%H:%MZ"), "pendientes": len(todo), "escritos": written,
                      "errores": errors}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
