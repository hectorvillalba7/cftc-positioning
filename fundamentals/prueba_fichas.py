"""Pruebas del agente de fichas, sin red y sin llamar a Claude.

Desde la raíz del repo:
    python -m fundamentals.prueba_fichas
"""

import json
import sys
import tempfile
from pathlib import Path

from fundamentals import fichas as F

ejemplo = json.loads(Path("fundamentals/ejemplos.json").read_text())["currency_sheet"]
CODE = ("record_id", "as_of", "model", "prompt_version", "previous_record_id", "schema_version", "record_type")
bueno = {k: v for k, v in ejemplo.items() if k not in CODE}
bueno["central_bank"] = {k: v for k, v in bueno["central_bank"].items() if k != "market_gauge"}
bueno["sources"] = [{"id": "s1", "kind": "calendar", "title": "inventada por el agente", "url": "https://ejemplo.invalid"},
                    {"id": "s99", "kind": "news", "title": "id que no existe"}]
malo = {**bueno, "economy": bueno["economy"][:-1]}  # le falta un área

respuestas = []


def falso_claude(prompt, schema):
    assert "currency_sheet" not in json.dumps(schema) or "record_id" not in json.dumps(schema)
    sheet = respuestas.pop(0)
    return {"type": "result", "subtype": "success", "is_error": False, "structured_output": sheet, "num_turns": 1,
            "duration_ms": 1200, "total_cost_usd": 0.031, "modelUsage": {"claude-sonnet-5-5": {}},
            "usage": {"input_tokens": 9000, "output_tokens": 1500, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}}


def sin_red(url, timeout=30):
    raise OSError("sin red en la prueba")


with tempfile.TemporaryDirectory() as d:
    d = Path(d)
    F.SHEETS, F.USAGE = d / "fichas", d / "consumo"
    F.OUT_SHEETS, F.OUT_USAGE = d / "fichas.json", d / "consumo.json"
    F.fetch = sin_red
    F.call_claude = falso_claude

    # 1) La primera respuesta no valida (falta un área): reintenta y la segunda vale.
    respuestas[:] = [malo, bueno]
    sys.argv = ["fichas", "--divisas", "AUD"]
    assert F.main() == 0
    fichas = [json.loads(l) for l in (F.SHEETS).glob("*.jsonl").__next__().read_text().splitlines()]
    assert len(fichas) == 1 and fichas[0]["currency"] == "AUD" and fichas[0]["model"] == "claude-sonnet-5-5"
    f = fichas[0]
    assert [s["id"] for s in f["sources"]] == ["s1", "s2"] and f["sources"][0]["title"] != "inventada por el agente"
    assert f["central_bank"]["market_gauge"]["bank"] == "RBA"  # la brecha la pone el código, desde tipos.json
    consumo = [json.loads(l) for l in next(F.USAGE.glob("*.jsonl")).read_text().splitlines()]
    assert [c["ok"] for c in consumo] == [False, True] and consumo[0]["intento"] == 1 and consumo[1]["intento"] == 2
    resumen = json.loads(F.OUT_USAGE.read_text())
    assert resumen["lecturas"] == 1 and resumen["ultimas"][0]["llamadas"] == 2
    assert abs(resumen["ultimas"][0]["coste_equivalente_usd"] - 0.062) < 1e-9
    assert "AUD" in json.loads(F.OUT_SHEETS.read_text())["fichas"]

    # 2) Una segunda lectura enlaza con la ficha anterior.
    import datetime as dt, time
    respuestas[:] = [bueno]
    real_now = F.dt.datetime
    class Later(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return real_now.now(tz) + dt.timedelta(minutes=5)
    F.dt.datetime = Later
    try:
        assert F.main() == 0
    finally:
        F.dt.datetime = real_now
    fichas = [json.loads(l) for l in next(F.SHEETS.glob("*.jsonl")).read_text().splitlines()]
    assert len(fichas) == 2 and fichas[1]["previous_record_id"] == fichas[0]["record_id"]

print("OK agente de fichas: reintento tras validación, fuentes canónicas, brecha del código, consumo y ficha anterior")
