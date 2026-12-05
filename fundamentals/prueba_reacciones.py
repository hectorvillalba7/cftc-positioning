"""Pruebas de la reacción tras el dato (NewsPivot), sin red.

Desde la raíz del repo:
    python -m fundamentals.prueba_reacciones
"""

import datetime as dt
import json
import sys
import tempfile
from pathlib import Path

from fundamentals import calendario as C
from fundamentals import reacciones as R
from fundamentals import schemas as S

UTC = dt.timezone.utc
T = lambda s: dt.datetime.fromisoformat(s.replace("Z", "+00:00"))  # noqa: E731

# Velas H4 alineadas al cierre de Nueva York, en invierno y en verano.
assert R.h4_start(T("2026-12-02T14:30Z")) == T("2026-12-02T14:00Z")   # 09:30 NY (EST) → vela de 09:00 NY
assert R.h4_start(T("2026-12-01T00:30Z")) == T("2026-11-30T22:00Z")   # 19:30 NY → vela de 17:00 NY
assert R.h4_start(T("2026-07-01T13:30Z")) == T("2026-07-01T13:00Z")   # 09:30 NY (EDT) → vela de 09:00 NY


def velas(inicio, fin, precio):
    t, out = T(inicio), []
    while t < T(fin):
        out.append((t, precio(t)))
        t += dt.timedelta(minutes=5)
    return out


def post(event_id, ccy, released, consensus, actual, higher_is_good=True):
    return S.EventPost.model_validate({
        "record_id": f"event_post:{event_id}:x", "as_of": released, "model": None, "prompt_version": None, "sources": [],
        "event_id": event_id, "currency": ccy, "kind": "data", "name": event_id.split("_", 2)[2],
        "released_at": released, "impact": "high", "consensus": consensus, "actual": actual,
        "surprise_raw": None if actual is None else round(actual - consensus, 9), "higher_is_good": higher_is_good,
    }).model_dump(mode="json")


REL = "2026-12-01T00:30Z"
pivote = 0.6500
sube = lambda t: pivote if t < T(REL) else 0.6520            # noqa: E731 — no cae tras un dato malo para el AUD
cae = lambda t: pivote if t < T(REL) else 0.6470             # noqa: E731
cae_y_vuelve = lambda t: pivote if t < T(REL) else (0.6480 if t < T("2026-12-01T06:00Z") else 0.6510)  # noqa: E731
barras = {"AUDUSD": velas("2026-11-30T20:00Z", "2026-12-02T08:00Z", sube)}
crowded = "short"
malo_aud = post("2026-12-01_AUD_gdp-q-q", "AUD", REL, 0.5, 0.3)
bueno_aud = post("2026-12-01_AUD_retail-sales", "AUD", REL, 0.2, 0.6)
en_linea = post("2026-12-01_AUD_cpi", "AUD", REL, 0.3, 0.3)
ahora = T("2026-12-01T23:00Z")  # ya hay 6 cierres H4: 02, 06, 10, 14, 18 y 22 h UTC

r = R.reaction(malo_aud, "AUDUSD", crowded, barras["AUDUSD"], ahora)
assert r["newspivot"] == pivote and len(r["h4_closes"]) == 6
assert r["surprise_vs_crowded"] == "favours" and not r["moved_with_surprise"] and r["signal"] == "reversal_signal"
r = R.reaction(malo_aud, "AUDUSD", crowded, velas("2026-11-30T20:00Z", "2026-12-02T08:00Z", cae), ahora)
assert r["moved_with_surprise"] and not r["recrossed_pivot"] and r["signal"] == "wait"
r = R.reaction(malo_aud, "AUDUSD", crowded, velas("2026-11-30T20:00Z", "2026-12-02T08:00Z", cae_y_vuelve), ahora)
assert r["moved_with_surprise"] and r["recrossed_pivot"] and r["signal"] == "reversal_signal"
r = R.reaction(bueno_aud, "AUDUSD", crowded, barras["AUDUSD"], ahora)
assert r["surprise_vs_crowded"] == "against" and r["signal"] == "join_reversal"
r = R.reaction(en_linea, "AUDUSD", crowded, barras["AUDUSD"], ahora)
assert r["surprise_vs_crowded"] == "in_line" and r["signal"] == "watch_profit_taking"
# Paro: más alto es malo. Un dato de paro de EE. UU. peor de lo esperado es malo para el USD → AUDUSD sube.
paro = post("2026-12-01_USD_unemployment-rate", "USD", REL, 4.2, 4.4, higher_is_good=False)
r = R.reaction(paro, "AUDUSD", crowded, barras["AUDUSD"], ahora)
assert r["surprise_vs_crowded"] == "against" and r["signal"] == "join_reversal"
# Sin velas antes del dato no hay NewsPivot.
assert R.reaction(malo_aud, "AUDUSD", crowded, [b for b in barras["AUDUSD"] if b[0] >= T(REL)], ahora) is None

# Etapas: con 2 cierres se escribe la señal temprana; con 6, la definitiva; nada más.
with tempfile.TemporaryDirectory() as d:
    R.REGISTRY = Path(d)
    R.OUT_DATA = Path(d) / "datos.json"
    S.append_record(R.REGISTRY / "2026-12.jsonl", S.EventPost.model_validate(malo_aud))
    R.M.active = lambda: {"AUDUSD": {"crowded_side": "short"}, "EURUSD": {"crowded_side": None}}
    R.bar_source = lambda pair: barras[pair]

    def corre(cuando):
        sys.argv = ["reacciones", "--now", cuando]
        assert R.main() == 0
        return [json.loads(l) for l in (R.REGISTRY / "2026-12.jsonl").read_text().splitlines()]

    assert len(corre("2026-12-01T04:00Z")) == 1           # 1 cierre: todavía nada
    lineas = corre("2026-12-01T07:00Z")                   # 2 cierres: señal temprana
    assert len(lineas) == 2 and len(lineas[-1]["reactions"][0]["h4_closes"]) == 2
    assert lineas[-1]["reactions"][0]["signal"] == "reversal_signal"
    assert len(corre("2026-12-01T12:00Z")) == 2           # 3 cierres: sigue en la etapa de 2
    lineas = corre("2026-12-01T23:00Z")                   # 6 cierres: definitiva
    assert len(lineas) == 3 and len(lineas[-1]["reactions"][0]["h4_closes"]) == 6
    assert len(corre("2026-12-02T07:00Z")) == 3           # no se repite
    assert list(R.latest_posts()) == ["2026-12-01_AUD_gdp-q-q"]
    vista = json.loads(R.OUT_DATA.read_text())["datos"]
    assert len(vista) == 1 and len(vista[0]["reacciones"][0]["h4_closes"]) == 6 and vista[0]["divisa"] == "AUD"

    # La σ del calendario cuenta cada dato una vez aunque tenga líneas de reacción.
    hist = lineas * 3
    sd, n = C.sigma_for(hist, "AUD", "gdp-q-q")
    assert n == 1, n

print("OK reacciones: velas H4 alineadas a Nueva York, NewsPivot, las cuatro señales, etapas de 2 y 6 cierres y σ sin duplicados")
