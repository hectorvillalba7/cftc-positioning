"""Max out activos de la web COT, por par, con su lado saturado.

Lee lo que ya publica la web (docs/data/index.json y docs/data/{tff,legacy}/<activo>.json).
No añade nada más del COT: solo qué columnas de traders o de posiciones han
superado su máximo histórico previo en los últimos reportes.

- Activo: el max out salió en alguno de los últimos ACTIVE_REPORTS reportes
  COT del activo (el último incluido).
- Lado saturado, respecto al par tal como se opera:
  - especuladores (Asset Managers y Leveraged Funds en TFF, Non-commercials en
    legacy): el lado de su max out (máximo de largos → saturado el largo);
  - Dealers (TFF) y Commercials (legacy): el contrario, porque los
    especuladores están del otro lado (máximo de largos de los dealers →
    saturado el corto);
  - traders totales (tt): no dice lado; cuenta como max out pero no vota.
- Las columnas de la web ya vienen giradas en USDJPY, USDCAD y USDCHF. El peso
  la web lo muestra como MXNUSD; aquí se pasa a USDMXN, que es como se opera.

    python -m fundamentals.maxouts      # imprime los pares con max out activo
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

from fundamentals import schemas as S

DATA = Path("docs/data")
ACTIVE_REPORTS = 4
REPORTS = ("tff", "legacy")
SPECS = {"asset_mgr", "lev_money", "noncomm"}
COMMERCIALS = {"dealer", "comm"}
QUOTE = {"MXNUSD": "USDMXN"}  # nombre en la web -> par como se opera
GROUP_LABEL = {"asset_mgr": "Asset Managers", "lev_money": "Leveraged Funds", "dealer": "Dealers",
               "noncomm": "Non-commercials", "comm": "Commercials", None: "todos los traders"}
COLUMN_LABEL = {"tt": "traders totales", "tl": "traders largos", "ts": "traders cortos",
                "pl": "posiciones largas", "ps": "posiciones cortas"}
FLIP = {"long": "short", "short": "long"}


def implied_side(group: str | None, column: str) -> str | None:
    """Lado saturado del par (en el sentido de la web) que marca un max out."""
    if group is None or column == "tt":
        return None
    side = "long" if column in ("tl", "pl") else "short"
    return FLIP[side] if group in COMMERCIALS else side


def _split(code: str) -> tuple[str | None, str]:
    return tuple(code.split(".", 1)) if "." in code else (None, code)  # type: ignore[return-value]


def active(data_dir: Path | None = None, reports: int = ACTIVE_REPORTS) -> dict[str, dict]:
    """Par -> {pair, web_name, max_outs, crowded_side, conflict, cot_latest}."""
    data_dir = data_dir or DATA
    index_path = data_dir / "index.json"
    if not index_path.exists():
        return {}
    index = json.loads(index_path.read_text())
    out: dict[str, dict] = {}
    for report in index.get("reports", []):
        if report["key"] not in REPORTS:
            continue
        for asset in report["assets"]:
            web_name = asset["name"].replace(" ", "")
            pair = QUOTE.get(web_name, web_name)
            if len(pair) != 6 or pair[:3] not in S.CURRENCIES or pair[3:] not in S.CURRENCIES:
                continue  # USD INDEX
            path = data_dir / report["key"] / f"{asset['id']}.json"
            if not path.exists():
                continue
            data = json.loads(path.read_text())
            recent = set(sorted(data["dates"], reverse=True)[:reports])
            flip = pair != web_name
            for e in data.get("events", []):
                if e["d"] not in recent:
                    continue
                group, column = _split(e["c"])
                side = implied_side(group, column)
                if side and flip:
                    side = FLIP[side]
                if flip and column in ("tl", "ts", "pl", "ps"):
                    column = {"tl": "ts", "ts": "tl", "pl": "ps", "ps": "pl"}[column]
                entry = out.setdefault(pair, {"pair": pair, "web_name": web_name, "max_outs": [], "sides": set(),
                                              "cot_latest": max(recent)})
                entry["max_outs"].append({"report": report["key"], "group": group, "column": column,
                                          "cot_date": e["d"], "value": e["v"], "prev_max": e["p"], "prev_max_date": e["pd"],
                                          "implied_side": side})
                if side:
                    entry["sides"].add(side)
    for entry in out.values():
        sides = entry.pop("sides")
        entry["conflict"] = len(sides) > 1
        entry["crowded_side"] = next(iter(sides)) if len(sides) == 1 else None
        entry["max_outs"].sort(key=lambda m: (m["cot_date"], m["report"], m["group"] or "", m["column"]), reverse=True)
    return dict(sorted(out.items()))


def schema_max_outs(entry: dict) -> list[dict]:
    """Los max out en el formato de schemas.MaxOut."""
    return [{k: m[k] for k in ("report", "group", "column", "cot_date", "value", "prev_max", "prev_max_date")}
            for m in entry["max_outs"]]


def describe(m: dict) -> str:
    """«TFF · Dealers · posiciones largas (COT 2026-12-01)», sin cifras."""
    return f"{m['report'].upper()} · {GROUP_LABEL[m['group']]} · {COLUMN_LABEL[m['column']]} (COT {m['cot_date']})"


def by_currency(entries: dict[str, dict]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for pair, e in entries.items():
        for ccy in (pair[:3], pair[3:]):
            out.setdefault(ccy, []).append(pair)
    return out


if __name__ == "__main__":
    entries = active()
    if not entries:
        print("Sin max out activos.")
    for pair, e in entries.items():
        side = e["crowded_side"] or ("señales contradictorias" if e["conflict"] else "sin lado (solo traders totales)")
        print(f"{pair}: saturado {side}")
        for m in e["max_outs"]:
            print("   ", describe(m), "→", m["implied_side"] or "—")
    sys.exit(0)
