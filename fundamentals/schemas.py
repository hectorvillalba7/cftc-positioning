"""Esquemas del registro de fundamentales FX.

Todo lo que dicen los agentes, y todo lo que pasa en cada evento, se guarda
como un registro JSON que nunca se reescribe: si algo cambia, entra un
registro nuevo. Así se puede comprobar después qué decía el sistema en cada
momento y medir si acertaba.

Tipos de registro (campo `record_type`):

- `currency_sheet` (ficha): una por divisa y lectura.
- `pair_verdict` (veredicto): uno por par con max out activo y lectura.
- `event_pre`: antes de cada dato, reunión o discurso (consenso tal como
  estaba).
- `event_post`: después del evento (dato real, sorpresa y reacción del
  precio frente al NewsPivot).
- `trade`: tus operaciones cerradas, para medir el resultado por escenario.

Los campos marcados con `filled_by: code` no los escribe un agente: salen
del calendario, del mercado de tipos, de los precios o de tu web COT. El
resto los escribe un agente y se validan aquí antes de guardarse.

Uso:
    python -m fundamentals.schemas --export schemas/
        JSON Schema de cada registro, completo y en versión "agente"
        (sin los campos que rellena el código), para las salidas
        estructuradas de los agentes.
    python -m fundamentals.schemas --check registro/veredictos/2026-12.jsonl
        Valida un fichero de registros (JSON o JSONL).
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Annotated, Literal, Union

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, TypeAdapter, model_validator

SCHEMA_VERSION = "0.1"

CURRENCIES = ("USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD", "MXN")
CENTRAL_BANKS = {
    "USD": "Fed", "EUR": "BCE", "GBP": "BoE", "JPY": "BoJ", "CHF": "SNB",
    "CAD": "BoC", "AUD": "RBA", "NZD": "RBNZ", "MXN": "Banxico",
}
AREAS = ("employment", "inflation", "growth", "consumption", "industry", "housing", "external")

# Sorpresa por debajo de este valor absoluto (en σ) = dato en línea con lo
# esperado. Es un parámetro a calibrar con el backtest.
IN_LINE_SIGMA = 1.0

# Etiquetas para la web.
LABELS = {
    "strengthening": "Se refuerza", "stalling": "Se estanca", "reversing": "Se gira",
    "improving": "Mejora", "stable": "Estable", "worsening": "Empeora",
    "fresh": "Fresco", "mature": "Maduro", "stale": "Gastado",
    "not_priced": "No descontado", "partly": "Parcialmente descontado", "fully": "Totalmente descontado",
    "wait": "Esperar", "enter_after_event": "Entrada tras el evento", "join_reversal": "Sumarse al giro",
    "reversal_signal": "Señal de giro", "watch_profit_taking": "Vigilar toma de beneficios",
    1: "1 · Esperar", 2: "2 · Rumor y hecho", 3: "3 · Sumarse al giro",
}

Currency = Literal["USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD", "MXN"]
Area = Literal["employment", "inflation", "growth", "consumption", "industry", "housing", "external"]
Score = Annotated[int, Field(ge=-2, le=2, description="De −2 (debilita mucho la divisa) a +2 (la refuerza mucho)")]
Probability = Annotated[float, Field(ge=0, le=1)]
Pair = Annotated[str, Field(pattern=r"^[A-Z]{6}$", description="Par tal como se cotiza, p. ej. AUDUSD o USDJPY")]
Side = Literal["long", "short"]
MeetingOptionCode = Annotated[str, Field(pattern=r"^(hold|cut_\d+|hike_\d+)$", description="hold, cut_25, hike_50…")]


def by_code(**kwargs):
    """Campo que rellena el código, no un agente."""
    return Field(json_schema_extra={"filled_by": "code"}, **kwargs)


def check_pair(pair: str) -> None:
    if pair[:3] not in CURRENCIES or pair[3:] not in CURRENCIES or pair[:3] == pair[3:]:
        raise ValueError(f"par desconocido: {pair}")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------------------
# Base común
# ---------------------------------------------------------------------------

class Source(Strict):
    id: str = Field(description="Identificador corto dentro del registro, p. ej. s1")
    kind: Literal["calendar", "statement", "minutes", "press_conference", "speech", "news", "market_data", "cot"]
    title: str
    url: str | None = None
    published_at: AwareDatetime | None = None
    snapshot: str | None = by_code(default=None, description="Ruta del texto completo guardado (privado)")


class Record(Strict):
    schema_version: Literal["0.1"] = SCHEMA_VERSION
    record_id: str = by_code(description="Único: <tipo>:<clave>:<AAAAMMDDTHHMMZ>")
    as_of: AwareDatetime = by_code(description="Momento de la lectura, en UTC")
    model: str | None = by_code(default=None, description="Modelo que escribió el registro (None si es código)")
    prompt_version: str | None = by_code(default=None)
    sources: list[Source] = Field(default_factory=list)

    @model_validator(mode="after")
    def _source_ids_unique(self):
        ids = [s.id for s in self.sources]
        if len(ids) != len(set(ids)):
            raise ValueError("ids de fuente repetidos")
        return self

    def _known_sources(self, ids: list[str]) -> None:
        missing = set(ids) - {s.id for s in self.sources}
        if missing:
            raise ValueError(f"fuentes citadas que no están en sources: {sorted(missing)}")


def make_record_id(record_type: str, key: str, as_of: dt.datetime) -> str:
    return f"{record_type}:{key}:{as_of.astimezone(dt.timezone.utc):%Y%m%dT%H%MZ}"


# ---------------------------------------------------------------------------
# Ficha de divisa
# ---------------------------------------------------------------------------

class BlockScores(Strict):
    economy: Score
    surprises: Score
    central_bank: Score
    narrative: Score


class AreaReading(Strict):
    area: Area
    score: Score
    trend: Literal["improving", "stable", "worsening"]
    note: str = Field(max_length=240)


class InflationTarget(Strict):
    position: Literal["above", "within", "below", "no_data"] = Field(description="no_data si no hay dato de inflación en las fuentes")
    measure: Literal["headline", "core", "trimmed_mean", "other"] = Field(description="Qué inflación mira el banco central")
    note: str = Field(max_length=240)


class SurpriseStreak(Strict):
    area: Area
    direction: Literal["positive", "negative", "neutral"] = Field(description="Signo de las sorpresas para la divisa")
    count: int = Field(ge=0, description="Publicaciones seguidas con ese signo")
    surprise_index: float | None = by_code(default=None, description="Media de las últimas sorpresas, en σ")


class MeetingOption(Strict):
    option: MeetingOptionCode
    p_agent: Probability
    p_market: Probability | None = by_code(default=None, description="Solo la Fed, con futuros de fed funds; el resto, vacío")


class NextMeeting(Strict):
    date: dt.date
    options: list[MeetingOption] = Field(min_length=2)

    @model_validator(mode="after")
    def _probabilities_sum_to_one(self):
        if abs(sum(o.p_agent for o in self.options) - 1) > 0.02:
            raise ValueError("las probabilidades del agente no suman 1")
        market = [o.p_market for o in self.options]
        if all(p is not None for p in market) and abs(sum(market) - 1) > 0.02:
            raise ValueError("las probabilidades del mercado no suman 1")
        return self


class MemberView(Strict):
    member: str = Field(description="Nombre o cargo tal como aparece en la fuente")
    bias: Literal["hawk", "centre", "dove"]
    last_comment: str = Field(max_length=280, description="Resumen propio, no cita literal")
    comment_date: dt.date
    is_new: bool = Field(description="False si repite lo que ya había dicho")
    source_id: str | None = None


class MarketGauge(Strict):
    """Aproximación gratuita a lo que descuenta el mercado de tipos.

    Bono a 2 años menos tipo oficial: por encima de cero, el mercado
    descuenta subidas; por debajo, recortes. Se usa para los bancos sin
    probabilidades por reunión (todos menos la Fed).
    """
    bank: str
    policy_rate: float = Field(description="Tipo oficial vigente, en %")
    yield_2y: float = Field(description="Rentabilidad del bono a 2 años, en %")
    gap_bp: float = Field(description="(yield_2y − policy_rate) × 100")
    observed_on: dt.date
    source: str

    @model_validator(mode="after")
    def _gap_matches(self):
        if abs(self.gap_bp - (self.yield_2y - self.policy_rate) * 100) > 1:
            raise ValueError("gap_bp no coincide con yield_2y − policy_rate")
        return self


class CentralBankView(Strict):
    bank: str
    stance: Score = Field(description="−2 muy paloma … +2 muy halcón")
    stance_change: Literal["more_hawkish", "unchanged", "more_dovish"]
    guidance: str = Field(max_length=400)
    next_meeting: NextMeeting | None = None
    members: list[MemberView] = Field(default_factory=list)
    market_gauge: MarketGauge | None = by_code(default=None)


class Narrative(Strict):
    theme: str = Field(max_length=240)
    effect: Literal["supports", "hurts", "neutral"]
    wear: Literal["fresh", "mature", "stale"]
    risks: list[str] = Field(default_factory=list)


class UpcomingItem(Strict):
    date: dt.date
    kind: Literal["data", "meeting", "speech", "minutes"]
    name: str
    event_id: str | None = None
    expectation: str = Field(max_length=240)


class CurrencySheet(Record):
    record_type: Literal["currency_sheet"] = "currency_sheet"
    currency: Currency
    previous_record_id: str | None = by_code(default=None)
    changes: str = Field(max_length=600, description="Qué ha cambiado desde la lectura anterior, en 2 o 3 frases")
    scores: BlockScores
    economy: list[AreaReading]
    inflation_target: InflationTarget
    surprises: list[SurpriseStreak]
    central_bank: CentralBankView
    narrative: Narrative
    outlook: list[UpcomingItem] = Field(description="Próximos datos, reuniones y discursos")

    @model_validator(mode="after")
    def _coherent(self):
        areas = [a.area for a in self.economy]
        if sorted(areas) != sorted(AREAS):
            raise ValueError(f"economy debe tener cada área una vez: {AREAS}")
        if self.central_bank.bank != CENTRAL_BANKS[self.currency]:
            raise ValueError(f"el banco central de {self.currency} es {CENTRAL_BANKS[self.currency]}")
        if self.scores.central_bank != self.central_bank.stance:
            raise ValueError("scores.central_bank debe coincidir con central_bank.stance")
        sign = {"supports": 1, "hurts": -1, "neutral": 0}[self.narrative.effect]
        if sign * self.scores.narrative < 0 or (sign == 0 and self.scores.narrative != 0):
            raise ValueError("scores.narrative contradice narrative.effect")
        self._known_sources([m.source_id for m in self.central_bank.members if m.source_id])
        return self


# ---------------------------------------------------------------------------
# Veredicto de par
# ---------------------------------------------------------------------------

class MaxOut(Strict):
    """Copiado de docs/data/index.json (latest_events) de tu web COT."""
    report: Literal["tff", "legacy"]
    group: Literal["asset_mgr", "dealer", "lev_money", "other_rept", "noncomm", "comm"] | None = Field(
        description="None en la columna de traders totales (tt), que no es de ningún grupo")
    column: Literal["tt", "tl", "ts", "pl", "ps"]
    cot_date: dt.date
    value: int
    prev_max: int
    prev_max_date: dt.date


class Evidence(Strict):
    block: Literal["data", "central_bank", "narrative"]
    text: str = Field(max_length=300)
    source_ids: list[str] = Field(default_factory=list)


class RatesPricing(Strict):
    bank: str
    meeting_date: dt.date
    option: MeetingOptionCode
    p_agent: Probability
    p_market: Probability | None = by_code(default=None)


class PricedIn(Strict):
    level: Literal["not_priced", "partly", "fully"]
    rates: list[RatesPricing] = Field(default_factory=list)
    gauges: list[MarketGauge] = by_code(default_factory=list, description="Bono a 2 años frente al tipo oficial de los dos bancos")
    price_already_moved: bool = Field(description="El par ya se ha movido a favor del motivo")
    price_note: str = Field(max_length=300)


class Outcome(Strict):
    case: str = Field(description="Resultado posible del catalizador")
    reading: str
    action: Literal["wait", "enter_after_event", "join_reversal"]


class Catalyst(Strict):
    event_id: str
    date: dt.date
    currency: Currency
    name: str
    outcomes: list[Outcome] = Field(min_length=2)


class PairVerdict(Record):
    record_type: Literal["pair_verdict"] = "pair_verdict"
    pair: Pair
    max_outs: list[MaxOut] = by_code(min_length=1)
    crowded_side: Side = by_code(description="Lado saturado, respecto al par tal como se cotiza (fundamentals/maxouts.py)")
    motive: str = Field(max_length=240, description="Qué construyó la posición")
    motive_state: Literal["strengthening", "stalling", "reversing"]
    evidence: list[Evidence] = Field(min_length=1)
    priced_in: PricedIn
    catalyst: Catalyst | None = None
    scenario: Literal[1, 2, 3]
    scenario_reason: str = Field(max_length=300)
    sheet_ids: list[str] = by_code(default_factory=list, description="Fichas de las dos divisas usadas")

    @model_validator(mode="after")
    def _coherent(self):
        check_pair(self.pair)
        if self.motive_state == "reversing" and self.scenario != 3:
            raise ValueError("si el motivo se gira, el escenario es 3")
        if self.scenario == 3 and self.motive_state != "reversing":
            raise ValueError("el escenario 3 exige que el motivo se gire")
        if self.scenario == 2 and self.priced_in.level != "fully":
            raise ValueError("el escenario 2 exige que el motivo esté totalmente descontado")
        if self.scenario in (2, 3) and self.catalyst is None:
            raise ValueError("los escenarios 2 y 3 necesitan un catalizador")
        if self.catalyst and self.catalyst.currency not in (self.pair[:3], self.pair[3:]):
            raise ValueError("el catalizador no es de ninguna de las dos divisas del par")
        self._known_sources([i for e in self.evidence for i in e.source_ids])
        return self


# ---------------------------------------------------------------------------
# Eventos (los rellena el código)
# ---------------------------------------------------------------------------

EVENT_ID = r"^\d{4}-\d{2}-\d{2}_[A-Z]{3}_[a-z0-9-]+$"
EventKind = Literal["data", "meeting", "speech", "minutes"]
Impact = Literal["high", "medium", "low"]


class EventPre(Record):
    record_type: Literal["event_pre"] = "event_pre"
    event_id: str = Field(pattern=EVENT_ID, description="AAAA-MM-DD_DIV_nombre")
    currency: Currency
    kind: EventKind
    name: str
    scheduled_at: AwareDatetime
    impact: Impact | None = None
    unit: str | None = None
    consensus: float | None = None
    previous: float | None = None
    higher_is_good: bool | None = Field(default=None, description="Un valor más alto favorece a la divisa (empleo sí, paro no)")
    surprise_std: float | None = Field(default=None, gt=0, description="Desviación típica histórica de las sorpresas de este dato")
    pairs_with_max_out: list[Pair] = Field(default_factory=list)


class Reaction(Strict):
    pair: Pair
    crowded_side: Side
    newspivot: float = Field(description="Precio justo antes de la publicación")
    surprise_vs_crowded: Literal["favours", "against", "in_line"]
    h4_closes: list[float] = Field(min_length=1, max_length=6)
    moved_with_surprise: bool = Field(description="Algún cierre H4 más allá del NewsPivot en la dirección de la sorpresa")
    recrossed_pivot: bool = Field(description="Después volvió a cerrar al otro lado del NewsPivot")
    signal: Literal["reversal_signal", "join_reversal", "wait", "watch_profit_taking"]

    @model_validator(mode="after")
    def _signal_follows_rule(self):
        expected = classify_reaction(self.surprise_vs_crowded, self.moved_with_surprise, self.recrossed_pivot)
        if self.signal != expected:
            raise ValueError(f"signal debería ser {expected}")
        return self


def classify_reaction(surprise_vs_crowded: str, moved_with_surprise: bool, recrossed_pivot: bool) -> str:
    """La regla del esquema «Tras el evento» del manual.

    - Sorpresa a favor del lado saturado que el precio no extiende, o que
      vuelve a cruzar el NewsPivot: señal de giro (buena noticia, mal precio).
    - Sorpresa en contra del lado saturado que el precio sigue: sumarse al giro.
    - Dato en línea: vigilar la toma de beneficios (rumor y hecho).
    - En los demás casos, esperar.
    """
    if surprise_vs_crowded == "in_line":
        return "watch_profit_taking"
    held = moved_with_surprise and not recrossed_pivot
    if surprise_vs_crowded == "favours":
        return "wait" if held else "reversal_signal"
    return "join_reversal" if held else "wait"


def surprise_side(surprise_sigma: float, crowded_side: str, currency: str, pair: str) -> str:
    """¿La sorpresa favorece al lado saturado del par?

    `surprise_sigma` va con signo para la divisa: positivo = bueno para ella.
    """
    if abs(surprise_sigma) < IN_LINE_SIGMA:
        return "in_line"
    check_pair(pair)
    if currency not in (pair[:3], pair[3:]):
        raise ValueError(f"{currency} no forma parte de {pair}")
    # Buena para la divisa base = el par sube; buena para la cotizada = baja.
    pair_up = surprise_sigma > 0 if currency == pair[:3] else surprise_sigma < 0
    return "favours" if pair_up == (crowded_side == "long") else "against"


class EventPost(Record):
    """Un dato ya publicado. Es autosuficiente: lleva el consenso de la misma
    fuente que el dato real, así que no depende de un `event_pre`.

    Puede haber varios `event_post` del mismo evento (por ejemplo, uno al
    publicarse y otro cuando ya hay velas para la reacción): vale el último.
    """
    record_type: Literal["event_post"] = "event_post"
    event_id: str = Field(pattern=EVENT_ID)
    currency: Currency
    kind: EventKind
    name: str
    released_at: AwareDatetime
    impact: Impact | None = None
    unit: str | None = None
    consensus: float | None = None
    previous: float | None = None
    actual: float | None = None
    revised_previous: float | None = None
    higher_is_good: bool | None = None
    surprise_raw: float | None = Field(default=None, description="real − consenso")
    surprise_sigma: float | None = Field(default=None, description="Sorpresa en σ, con signo para la divisa")
    sigma_n: int | None = Field(default=None, ge=0, description="Publicaciones anteriores usadas para la σ")
    reactions: list[Reaction] = Field(default_factory=list)

    @model_validator(mode="after")
    def _surprise_coherent(self):
        if self.actual is not None and self.consensus is not None:
            expected = self.actual - self.consensus
            if self.surprise_raw is None or abs(self.surprise_raw - expected) > 1e-6 * max(1.0, abs(expected)):
                raise ValueError("surprise_raw debe ser actual − consensus")
        elif self.surprise_raw is not None:
            raise ValueError("surprise_raw sin dato real o sin consenso")
        if self.surprise_sigma is not None:
            if self.surprise_raw is None or self.higher_is_good is None:
                raise ValueError("surprise_sigma necesita surprise_raw y higher_is_good")
            direction = 1 if self.higher_is_good else -1
            if self.surprise_raw != 0 and (self.surprise_sigma > 0) != (self.surprise_raw * direction > 0):
                raise ValueError("el signo de surprise_sigma no cuadra con el dato y con higher_is_good")
        return self


# ---------------------------------------------------------------------------
# Operaciones (las rellenas tú)
# ---------------------------------------------------------------------------

class Trade(Record):
    record_type: Literal["trade"] = "trade"
    trade_id: str
    pair: Pair
    direction: Side
    opened_at: AwareDatetime
    closed_at: AwareDatetime
    entry: float
    stop: float
    exit: float
    r_multiple: float
    verdict_id: str | None = Field(default=None, description="Veredicto vigente al entrar")
    scenario_at_entry: Literal[1, 2, 3] | None = None
    event_id: str | None = None
    post_event_signal: Literal["reversal_signal", "join_reversal", "wait", "watch_profit_taking"] | None = None
    notes: str = ""

    @model_validator(mode="after")
    def _coherent(self):
        check_pair(self.pair)
        if self.closed_at < self.opened_at:
            raise ValueError("closed_at es anterior a opened_at")
        return self


# ---------------------------------------------------------------------------
# Lectura, escritura y exportación
# ---------------------------------------------------------------------------

AnyRecord = Annotated[
    Union[CurrencySheet, PairVerdict, EventPre, EventPost, Trade],
    Field(discriminator="record_type"),
]
RECORD_ADAPTER = TypeAdapter(AnyRecord)
MODELS = {m.model_fields["record_type"].default: m for m in (CurrencySheet, PairVerdict, EventPre, EventPost, Trade)}


def parse_record(obj: dict) -> BaseModel:
    return RECORD_ADAPTER.validate_python(obj)


def append_record(path: Path, record: BaseModel) -> None:
    """Añade un registro validado a un JSONL. Nunca reescribe: rechaza ids repetidos."""
    record = parse_record(record.model_dump(mode="json"))
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        with path.open(encoding="utf-8") as f:
            for line in f:
                if line.strip() and json.loads(line)["record_id"] == record.record_id:
                    raise ValueError(f"ya existe {record.record_id}: el registro no se reescribe")
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record.model_dump(mode="json"), ensure_ascii=False) + "\n")


def _drop_code_fields(schema: dict) -> dict:
    """Quita del JSON Schema los campos que rellena el código."""
    schema = copy.deepcopy(schema)

    def walk(node):
        if isinstance(node, dict):
            props = node.get("properties")
            if isinstance(props, dict):
                drop = [k for k, v in props.items() if isinstance(v, dict) and v.get("filled_by") == "code"]
                for k in drop:
                    del props[k]
                if "required" in node:
                    node["required"] = [r for r in node["required"] if r not in drop]
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(schema)
    return schema


def export_schemas(out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name, model in MODELS.items():
        full = model.model_json_schema()
        targets = {f"{name}.schema.json": full}
        if name in ("currency_sheet", "pair_verdict"):
            targets[f"{name}.agent.schema.json"] = _drop_code_fields(full)
        for fname, schema in targets.items():
            p = out_dir / fname
            p.write_text(json.dumps(schema, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            written.append(p)
    return written


def check_file(path: Path) -> int:
    text = path.read_text(encoding="utf-8")
    items = [json.loads(line) for line in text.splitlines() if line.strip()] if path.suffix == ".jsonl" else json.loads(text)
    if isinstance(items, dict):
        items = list(items.values()) if "record_type" not in items else [items]
    errors, ids = 0, set()
    for i, obj in enumerate(items, 1):
        try:
            rec = parse_record(obj)
            if rec.record_id in ids:
                raise ValueError(f"record_id repetido: {rec.record_id}")
            ids.add(rec.record_id)
        except Exception as e:  # noqa: BLE001 — se informa y se sigue
            errors += 1
            print(f"{path}:{i}: {e}", file=sys.stderr)
    print(f"{path}: {len(items)} registros, {errors} con errores")
    return errors


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--export", type=Path, help="carpeta donde escribir los JSON Schema")
    ap.add_argument("--check", type=Path, nargs="+", help="ficheros JSON o JSONL a validar")
    args = ap.parse_args()
    if args.export:
        for p in export_schemas(args.export):
            print(p)
    if args.check:
        return 1 if sum(check_file(p) for p in args.check) else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
