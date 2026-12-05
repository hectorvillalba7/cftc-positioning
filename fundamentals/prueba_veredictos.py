"""Pruebas del agente de veredictos y de los max out activos, sin red y sin llamar a Claude.

Desde la raíz del repo:
    python -m fundamentals.prueba_veredictos
"""

import datetime as dt
import json
import sys
import tempfile
from pathlib import Path

from fundamentals import fichas as F
from fundamentals import maxouts as M
from fundamentals import veredictos as V

NOW = dt.datetime.now(dt.timezone.utc)
HOY = NOW.strftime("%Y-%m-%d")
MANANA = (NOW + dt.timedelta(days=1)).strftime("%Y-%m-%d")
ejemplos = json.loads(Path("fundamentals/ejemplos.json").read_text())


def semanas(n):
    return [(NOW.date() - dt.timedelta(weeks=i)).isoformat() for i in range(n)]


def escribe(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False))


# --- 1) Lado saturado a partir de los max out de la web -------------------------
assert M.implied_side("lev_money", "pl") == "long" and M.implied_side("asset_mgr", "ts") == "short"
assert M.implied_side("dealer", "pl") == "short" and M.implied_side("comm", "ps") == "long"
assert M.implied_side(None, "tt") is None

with tempfile.TemporaryDirectory() as d:
    d = Path(d)
    fechas = semanas(8)
    reciente, vieja = fechas[1], fechas[6]
    index = {"latest": fechas[0], "reports": [
        {"key": "tff", "assets": [{"id": "audusd", "name": "AUDUSD"}, {"id": "mxnusd", "name": "MXNUSD"},
                                  {"id": "eurusd", "name": "EURUSD"}, {"id": "gbpusd", "name": "GBPUSD"},
                                  {"id": "usdindex", "name": "USD INDEX"}]},
        {"key": "legacy", "assets": [{"id": "audusd", "name": "AUDUSD"}]},
        {"key": "disaggregated", "assets": [{"id": "gold", "name": "Gold"}]},
    ]}
    escribe(d / "index.json", index)
    ev = lambda f, c: {"d": f, "c": c, "v": 200, "p": 150, "pd": vieja}  # noqa: E731
    escribe(d / "tff/audusd.json", {"dates": fechas, "events": [ev(fechas[0], "dealer.pl"), ev(fechas[0], "tt"), ev(vieja, "lev_money.pl")]})
    escribe(d / "legacy/audusd.json", {"dates": fechas, "events": [ev(reciente, "noncomm.ps")]})
    escribe(d / "tff/mxnusd.json", {"dates": fechas, "events": [ev(reciente, "dealer.pl")]})
    escribe(d / "tff/eurusd.json", {"dates": fechas, "events": [ev(fechas[0], "lev_money.pl"), ev(fechas[0], "dealer.pl")]})
    escribe(d / "tff/gbpusd.json", {"dates": fechas, "events": [ev(fechas[0], "tt")]})
    escribe(d / "tff/usdindex.json", {"dates": fechas, "events": [ev(fechas[0], "lev_money.pl")]})
    act = M.active(d)
    assert sorted(act) == ["AUDUSD", "EURUSD", "GBPUSD", "USDMXN"], sorted(act)
    aud = act["AUDUSD"]
    assert aud["crowded_side"] == "short" and len(aud["max_outs"]) == 3  # el de hace 6 semanas ya no cuenta
    assert {m["group"] for m in aud["max_outs"]} == {"dealer", None, "noncomm"}
    mxn = act["USDMXN"]  # dealers largos de MXNUSD = dealers cortos de USDMXN → saturado el largo de USDMXN
    assert mxn["crowded_side"] == "long" and mxn["max_outs"][0]["column"] == "ps"
    assert act["EURUSD"]["conflict"] and act["EURUSD"]["crowded_side"] is None
    assert act["GBPUSD"]["crowded_side"] is None and not act["GBPUSD"]["conflict"]
    assert M.by_currency(act)["USD"] == ["AUDUSD", "EURUSD", "GBPUSD", "USDMXN"]

    # --- 2) Agente de veredictos con un Claude falso ---------------------------
    M.DATA = d
    V.VERDICTS, V.OUT_VERDICTS = d / "veredictos", d / "veredictos.json"
    F.SHEETS, F.USAGE, F.OUT_USAGE = d / "fichas", d / "consumo", d / "consumo.json"
    F.AGENDA = d / "agenda.json"
    escribe(F.AGENDA, {"eventos": [
        {"cuando": f"{MANANA}T03:30Z", "divisa": "AUD", "evento": "Cash Rate", "tipo": "meeting", "impacto": "high",
         "consenso": "3.35%", "anterior": "3.60%", "pares_con_max_out": ["AUDUSD"], "pasado": False},
        {"cuando": f"{HOY}T00:00Z", "divisa": "USD", "evento": "Ya pasado", "tipo": "data", "impacto": "high",
         "consenso": None, "anterior": None, "pares_con_max_out": [], "pasado": True},
        {"cuando": f"{MANANA}T13:30Z", "divisa": "EUR", "evento": "Otra divisa", "tipo": "data", "impacto": "high",
         "consenso": None, "anterior": None, "pares_con_max_out": [], "pasado": False},
    ]})
    ficha = ejemplos["currency_sheet"]
    F.SHEETS.mkdir(parents=True)
    with (F.SHEETS / "2026-12.jsonl").open("w") as f:
        f.write(json.dumps(ficha) + "\n")
        f.write(json.dumps({**ficha, "currency": "USD", "record_id": "currency_sheet:USD:x",
                            "central_bank": {**ficha["central_bank"], "bank": "Fed"}}) + "\n")

    cierres = [((NOW - dt.timedelta(days=299 - i)).strftime("%Y-%m-%d"), 0.70 - i * 0.0002) for i in range(300)]
    V.price_source = lambda pair: cierres

    cat_id = f"{MANANA}_AUD_cash-rate"
    plantilla = {k: v for k, v in ejemplos["pair_verdict"].items()
                 if k not in ("record_id", "as_of", "model", "prompt_version", "schema_version", "record_type",
                              "max_outs", "sheet_ids", "crowded_side")}
    plantilla["priced_in"] = {k: v for k, v in plantilla["priced_in"].items() if k != "gauges"}
    bueno = json.loads(json.dumps(plantilla))
    bueno.update(pair="EURUSD",  # lo corrige el código
                 sources=[{"id": "AUD-s1", "kind": "news", "title": "inventada", "url": "https://ejemplo.invalid"}],
                 evidence=[{"block": "data", "text": "PIB flojo", "source_ids": ["AUD-s1", "s99"]},
                           {"block": "central_bank", "text": "El RBA repite", "source_ids": ["tipos"]}])
    bueno["catalyst"] = {**bueno["catalyst"], "event_id": cat_id, "date": "2030-01-01", "name": "inventado"}
    malo = json.loads(json.dumps(bueno))
    malo["catalyst"]["event_id"] = "2026-12-24_AUD_inventado"

    respuestas, prompts = [], []

    def falso_claude(prompt, schema, system_prompt):
        assert system_prompt == V.SYSTEM_PROMPT
        s = json.dumps(schema)
        assert "crowded_side" not in s and "sheet_ids" not in s and "max_outs" not in s  # los pone el código
        prompts.append(prompt)
        return {"type": "result", "subtype": "success", "is_error": False, "structured_output": respuestas.pop(0),
                "num_turns": 1, "duration_ms": 900, "total_cost_usd": 0.02, "modelUsage": {"claude-sonnet-5-5": {}},
                "usage": {"input_tokens": 7000, "output_tokens": 1200, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}}

    F.call_claude = falso_claude
    respuestas[:] = [malo, bueno]
    sys.argv = ["veredictos", "--pares", "AUDUSD,EURUSD"]
    assert V.main() == 0
    regs = [json.loads(l) for l in next(V.VERDICTS.glob("*.jsonl")).read_text().splitlines()]
    assert len(regs) == 1
    v = regs[0]
    assert v["pair"] == "AUDUSD" and v["crowded_side"] == "short" and len(v["max_outs"]) == 3
    assert v["sheet_ids"] == [ficha["record_id"], "currency_sheet:USD:x"]
    assert v["catalyst"]["date"] == MANANA and v["catalyst"]["name"] == "Cash Rate" and v["catalyst"]["currency"] == "AUD"
    ids = [s["id"] for s in v["sources"]]
    assert ids[0] == "cot" and "AUD-s1" in ids and "tipos" in ids and "agenda" in ids and "s99" not in ids
    assert next(s for s in v["sources"] if s["id"] == "AUD-s1")["title"] != "inventada"
    assert v["evidence"][0]["source_ids"] == ["AUD-s1"]
    assert {g["bank"] for g in v["priced_in"]["gauges"]} <= {"RBA", "Fed"} and v["priced_in"]["gauges"]

    # La entrada: sin cifras del COT, agenda de las dos divisas solo con lo que falta, y precio.
    entrada = json.loads(prompts[0].split("\n\n", 1)[1])
    assert entrada["lado_saturado"] == "short" and all("200" not in m for m in entrada["max_out_activos"])
    assert [e["event_id"] for e in entrada["agenda"]] == [cat_id]
    assert entrada["precio"]["variacion_pct"]["4_semanas"] < 0 and entrada["fichas"]["USD"] is not None
    assert "no está en la agenda" in prompts[1]

    vista = json.loads(V.OUT_VERDICTS.read_text())
    assert list(vista["veredictos"]) == ["AUDUSD"] and "EURUSD" in vista["sin_veredicto"]
    consumo = [json.loads(l) for l in next(F.USAGE.glob("*.jsonl")).read_text().splitlines()]
    assert [(c["agente"], c["divisa"], c["ok"]) for c in consumo] == [("veredictos", "AUDUSD", False), ("veredictos", "AUDUSD", True)]
    resumen = json.loads(F.OUT_USAGE.read_text())
    assert resumen["ultimas"][0]["agente"] == "veredictos" and resumen["media_por_lectura_de_veredictos"]["ok"] == 1

    # 3) Sin catalizador en la agenda no puede haber escenario 2: se valida.
    respuestas[:] = [{**bueno, "catalyst": None}, {**bueno, "catalyst": None, "scenario": 1}]
    real_now = V.dt.datetime

    class Later(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return real_now.now(tz) + dt.timedelta(minutes=5)

    V.dt.datetime = Later
    try:
        sys.argv = ["veredictos", "--pares", "AUDUSD"]
        assert V.main() == 0
    finally:
        V.dt.datetime = real_now
    regs = [json.loads(l) for l in next(V.VERDICTS.glob("*.jsonl")).read_text().splitlines()]
    assert len(regs) == 2 and regs[1]["scenario"] == 1 and regs[1]["catalyst"] is None
    assert json.loads(prompts[-2].split("\n\n", 1)[1])["veredicto_anterior"]["scenario"] == 2

print("OK veredictos: max out activos y lado saturado, campos del código, catalizador de la agenda, reintento, consumo y veredicto anterior")
