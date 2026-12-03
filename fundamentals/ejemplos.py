"""Genera un ejemplo de cada registro y comprueba las reglas del validador.

Los max outs salen de la web (docs/data/index.json); el resto son valores
de ejemplo de la maqueta, no un análisis real.

Desde la raíz del repo:
    python -m fundamentals.ejemplos
Termina con error si alguna regla deja pasar un registro incoherente.
"""

import argparse
import datetime as dt
import json
import tempfile
from pathlib import Path

from fundamentals import schemas as S

ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
ap.add_argument("--index", type=Path, default=Path("docs/data/index.json"))
ap.add_argument("--out", type=Path, default=Path("fundamentals/ejemplos.json"))
args = ap.parse_args()

UTC = dt.timezone.utc
AS_OF = dt.datetime(2026, 12, 2, 7, 0, tzinfo=UTC)
MODEL, PROMPT = "claude-sonnet-5-5", "0.1"

index = json.loads(args.index.read_text())
tff = {a["id"]: a for r in index["reports"] if r["key"] == "tff" for a in r["assets"]}
leg = {a["id"]: a for r in index["reports"] if r["key"] == "legacy" for a in r["assets"]}


def maxouts(asset):
    out = []
    for report, table in (("tff", tff), ("legacy", leg)):
        for e in table[asset]["latest_events"]:
            group, column = e["c"].split(".")
            out.append(dict(report=report, group=group, column=column, cot_date=e["d"],
                            value=e["v"], prev_max=e["p"], prev_max_date=e["pd"]))
    return out


# Valores de ejemplo: bono a 2 años 25 pb por debajo del tipo oficial = el mercado descuenta un recorte.
RBA_GAUGE = dict(bank="RBA", policy_rate=3.60, yield_2y=3.35, gap_bp=-25.0, observed_on="2026-12-01", source="RBA, tabla F2 (ejemplo)")

aud_sheet_id = S.make_record_id("currency_sheet", "AUD", AS_OF)
aud = S.CurrencySheet(
    record_id=aud_sheet_id, as_of=AS_OF, model=MODEL, prompt_version=PROMPT,
    sources=[
        dict(id="s1", kind="calendar", title="Calendario económico (ejemplo)"),
        dict(id="s2", kind="speech", title="Discurso de un miembro del RBA (ejemplo)"),
        dict(id="s3", kind="minutes", title="Actas del RBA (ejemplo)"),
    ],
    currency="AUD", previous_record_id=S.make_record_id("currency_sheet", "AUD", AS_OF - dt.timedelta(days=1)),
    changes=("El consumo vuelve a sorprender a la baja. El RBA no aporta nada nuevo en dos discursos: "
             "el recorte del 8 de diciembre sigue siendo el escenario base."),
    scores=dict(economy=0, surprises=-1, central_bank=-1, narrative=-1),
    economy=[
        dict(area="employment", score=1, trend="stable", note="Paro bajo; empleo en línea con lo esperado"),
        dict(area="inflation", score=0, trend="worsening", note="Subyacente dentro del objetivo"),
        dict(area="growth", score=0, trend="stable", note="Cerca del potencial"),
        dict(area="consumption", score=-1, trend="worsening", note="Ventas minoristas bajo el consenso dos meses"),
        dict(area="industry", score=-1, trend="stable", note="PMI manufacturero en contracción"),
        dict(area="housing", score=0, trend="improving", note="Precios estabilizándose"),
        dict(area="external", score=-1, trend="worsening", note="Menos exportaciones a China"),
    ],
    inflation_target=dict(position="within", measure="trimmed_mean", note="El RBA mira la media recortada"),
    surprises=[
        dict(area="employment", direction="neutral", count=3, surprise_index=-0.05),
        dict(area="consumption", direction="negative", count=2, surprise_index=-1.35),
        dict(area="inflation", direction="neutral", count=1, surprise_index=0.0),
    ],
    central_bank=dict(
        bank="RBA", stance=-1, stance_change="unchanged",
        guidance="Prepara un recorte si la subyacente sigue en objetivo; no compromete más bajadas.",
        next_meeting=dict(date="2026-12-08", options=[
            dict(option="cut_25", p_agent=0.70),
            dict(option="hold", p_agent=0.30),
        ]),
        market_gauge=RBA_GAUGE,
        members=[
            dict(member="Miembro A", bias="dove", last_comment="Ve margen para relajar si la inflación sigue en objetivo",
                 comment_date="2026-11-28", is_new=False, source_id="s2"),
            dict(member="Miembro C", bias="hawk", last_comment="Advierte de presión salarial persistente",
                 comment_date="2026-11-19", is_new=True, source_id="s3"),
        ],
    ),
    narrative=dict(theme="La debilidad de China lastra las materias primas y al AUD", effect="hurts", wear="mature",
                   risks=["Apetito por el riesgo global", "Precio del mineral de hierro"]),
    outlook=[
        dict(date="2026-12-08", kind="meeting", name="Decisión del RBA", event_id="2026-12-08_AUD_rba-decision",
             expectation="Recorte de 25 pb, 80 % descontado"),
        dict(date="2026-12-15", kind="minutes", name="Actas del RBA", expectation="Pistas sobre la siguiente bajada"),
    ],
)

verdict = S.PairVerdict(
    record_id=S.make_record_id("pair_verdict", "AUDUSD", AS_OF), as_of=AS_OF, model=MODEL, prompt_version=PROMPT,
    sources=[dict(id="s1", kind="calendar", title="Calendario económico (ejemplo)"),
             dict(id="s2", kind="speech", title="Discurso de un miembro del RBA (ejemplo)"),
             dict(id="s4", kind="news", title="Noticia sobre China (ejemplo)")],
    pair="AUDUSD", max_outs=maxouts("audusd"), crowded_side="short",
    motive="Recorte del RBA esperado y China débil", motive_state="stalling",
    evidence=[
        dict(block="data", text="Sorpresas de empleo neutras tres meses seguidos", source_ids=["s1"]),
        dict(block="central_bank", text="El RBA repite la guidance del mes pasado", source_ids=["s2"]),
        dict(block="narrative", text="«China débil» lleva meses; desgaste maduro", source_ids=["s4"]),
    ],
    priced_in=dict(level="fully", rates=[dict(bank="RBA", meeting_date="2026-12-08", option="cut_25", p_agent=0.70)],
                   gauges=[RBA_GAUGE],
                   price_already_moved=True, price_note="Lleva semanas cayendo y ya no reacciona a datos flojos de Australia"),
    catalyst=dict(event_id="2026-12-08_AUD_rba-decision", date="2026-12-08", currency="AUD", name="Decisión del RBA",
                  outcomes=[
                      dict(case="Recorta 25 pb, como se espera", reading="Compra el rumor, vende el hecho", action="enter_after_event"),
                      dict(case="Mantiene tipos", reading="Sorpresa contra los cortos", action="join_reversal"),
                      dict(case="Recorta 50 pb o anuncia más", reading="El motivo se refuerza", action="wait"),
                  ]),
    scenario=2, scenario_reason="Motivo estancado, el bono a 2 años ya descuenta el recorte y el precio no reacciona a malas noticias",
    sheet_ids=[aud_sheet_id, S.make_record_id("currency_sheet", "USD", AS_OF)],
)

pre = S.EventPre(
    record_id=S.make_record_id("event_pre", "2026-12-08_AUD_rba-decision", AS_OF), as_of=AS_OF,
    event_id="2026-12-08_AUD_rba-decision", currency="AUD", kind="meeting", name="Decisión del RBA",
    scheduled_at=dt.datetime(2026, 12, 8, 3, 30, tzinfo=UTC), unit="pb", consensus=-25, previous=0,
    higher_is_good=True, surprise_std=10, pairs_with_max_out=["AUDUSD"],
)

sigma = -1.2  # malo para el NZD
side = S.surprise_side(sigma, "short", "NZD", "NZDUSD")
post_time = dt.datetime(2026, 11, 26, 14, 0, tzinfo=UTC)
post = S.EventPost(
    record_id=S.make_record_id("event_post", "2026-11-25_NZD_retail-sales", post_time), as_of=post_time,
    event_id="2026-11-25_NZD_retail-sales", currency="NZD", kind="data", name="Ventas minoristas t/t",
    released_at=dt.datetime(2026, 11, 25, 21, 45, tzinfo=UTC), impact="high", unit="%",
    consensus=0.5, previous=0.2, actual=-0.4, higher_is_good=True, surprise_raw=-0.4 - 0.5,
    surprise_sigma=sigma, sigma_n=12,
    reactions=[dict(pair="NZDUSD", crowded_side="short", newspivot=0.5725, surprise_vs_crowded=side,
                    h4_closes=[0.5729, 0.5736, 0.5744], moved_with_surprise=False, recrossed_pivot=False,
                    signal=S.classify_reaction(side, False, False))],
)

trade = S.Trade(
    record_id=S.make_record_id("trade", "T0001", dt.datetime(2026, 12, 1, 16, 0, tzinfo=UTC)),
    as_of=dt.datetime(2026, 12, 1, 16, 0, tzinfo=UTC), trade_id="T0001", pair="NZDUSD", direction="long",
    opened_at=dt.datetime(2026, 11, 26, 12, 0, tzinfo=UTC), closed_at=dt.datetime(2026, 12, 1, 16, 0, tzinfo=UTC),
    entry=0.5740, stop=0.5710, exit=0.5800, r_multiple=2.0,
    verdict_id=S.make_record_id("pair_verdict", "NZDUSD", dt.datetime(2026, 11, 26, 7, 0, tzinfo=UTC)),
    scenario_at_entry=3, event_id="2026-11-25_NZD_retail-sales", post_event_signal="reversal_signal",
    notes="Ejemplo inventado",
)

examples = {r.record_type: r.model_dump(mode="json") for r in (aud, verdict, pre, post, trade)}
out = args.out
out.write_text(json.dumps(examples, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print("ejemplos escritos:", out, "| señal NZDUSD:", post.reactions[0].signal, "| lado:", side)

# --- Pruebas de las reglas: cada caso debe ser rechazado -------------------
def must_fail(label, fn):
    try:
        fn()
    except Exception as e:  # noqa: BLE001
        msg = [l.strip() for l in str(e).splitlines() if l.strip() and "errors.pydantic" not in l][-1]; print(f"OK rechaza {label}: {msg[:120]}")
        return
    raise SystemExit(f"FALLO: aceptó {label}")


v = examples["pair_verdict"]
must_fail("escenario 2 sin estar totalmente descontado",
          lambda: S.parse_record({**v, "priced_in": {**v["priced_in"], "level": "partly"}}))
must_fail("motivo que se gira con escenario 1",
          lambda: S.parse_record({**v, "motive_state": "reversing", "scenario": 1}))
must_fail("escenario 3 sin catalizador",
          lambda: S.parse_record({**v, "motive_state": "reversing", "scenario": 3, "catalyst": None}))
must_fail("fuente citada que no existe",
          lambda: S.parse_record({**v, "evidence": [{"block": "data", "text": "x", "source_ids": ["s9"]}]}))
must_fail("par inventado", lambda: S.parse_record({**v, "pair": "AUDXXX"}))
c = examples["currency_sheet"]
must_fail("ficha sin todas las áreas", lambda: S.parse_record({**c, "economy": c["economy"][:-1]}))
must_fail("puntuación BC distinta de la postura",
          lambda: S.parse_record({**c, "scores": {**c["scores"], "central_bank": 1}}))
must_fail("probabilidades que no suman 1", lambda: S.parse_record({**c, "central_bank": {**c["central_bank"], "next_meeting": {
    "date": "2026-12-08", "options": [{"option": "cut_25", "p_agent": 0.7}, {"option": "hold", "p_agent": 0.5}]}}}))
p = examples["event_post"]
must_fail("brecha del bono que no cuadra con sus tipos",
          lambda: S.parse_record({**c, "central_bank": {**c["central_bank"], "market_gauge": {**c["central_bank"]["market_gauge"], "gap_bp": 40.0}}}))
must_fail("sorpresa que no es real − consenso", lambda: S.parse_record({**p, "surprise_raw": 0.3}))
must_fail("signo de la sorpresa al revés", lambda: S.parse_record({**p, "surprise_sigma": 1.2}))
must_fail("señal que no sigue la regla del NewsPivot", lambda: S.parse_record({**p, "reactions": [{**p["reactions"][0], "signal": "wait"}]}))
must_fail("campo que no existe", lambda: S.parse_record({**v, "opinion": "x"}))
must_fail("fecha sin zona horaria", lambda: S.parse_record({**v, "as_of": "2026-12-02T07:00:00"}))

# Regla completa del esquema «Tras el evento»
assert S.classify_reaction("favours", False, False) == "reversal_signal"
assert S.classify_reaction("favours", True, True) == "reversal_signal"
assert S.classify_reaction("favours", True, False) == "wait"
assert S.classify_reaction("against", True, False) == "join_reversal"
assert S.classify_reaction("against", False, False) == "wait"
assert S.classify_reaction("in_line", True, False) == "watch_profit_taking"
assert S.surprise_side(0.5, "short", "AUD", "AUDUSD") == "in_line"
assert S.surprise_side(1.5, "short", "USD", "AUDUSD") == "favours"   # bueno para USD -> AUDUSD baja -> a favor de cortos
assert S.surprise_side(1.5, "long", "JPY", "USDJPY") == "against"    # bueno para JPY -> USDJPY baja -> contra largos
print("OK regla del NewsPivot y lado de la sorpresa")

# Registro solo de añadir
with tempfile.TemporaryDirectory() as d:
    f = Path(d) / "veredictos" / "2026-12.jsonl"
    S.append_record(f, verdict)
    must_fail("reescribir un registro existente", lambda: S.append_record(f, verdict))

# Esquema para agentes: sin los campos que rellena el código
with tempfile.TemporaryDirectory() as d:
    S.export_schemas(Path(d))
    agent = (Path(d) / "pair_verdict.agent.schema.json").read_text()
    for k in ('"record_id"', '"as_of"', '"max_outs"', '"p_market"', '"sheet_ids"', '"snapshot"', '"gauges"'):
        assert k not in agent, k
    assert '"motive_state"' in agent and '"p_agent"' in agent
    sheet_agent = (Path(d) / "currency_sheet.agent.schema.json").read_text()
    assert '"market_gauge"' not in sheet_agent and '"stance"' in sheet_agent
    print("OK esquema de agente sin campos de código:", sorted(p.name for p in Path(d).iterdir()))
