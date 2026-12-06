"""Evidence ledger: one record per number that a producer script printed.

Research and paper only. ``eligible_for_live_trading`` stays false everywhere.

A ledger is a JSONL file. Each line is one entry::

    {"key": "table.all.h5.small.ic.mean_ic", "value": 0.1355, "kind": "ic",
     "source": "RESULTS.md", "line": 14, "printed": "0.136"}

``kind`` is the metric family that ``check_report`` compares against (ic, t, hit, crps,
coverage, sharpe, dsr, var, cvar, usd). Values are stored at full precision; the checker applies a
rounding tolerance from the number of digits a report printed. Non-finite values (NaN, inf) are never
written: a metric that could not be computed has no entry, so a report can only say "não encontrado".
"""

from __future__ import annotations

import json
import math
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable

KINDS = ("ic", "t", "hit", "crps", "coverage", "sharpe", "dsr", "var", "cvar", "usd")


@dataclass(frozen=True)
class Entry:
    key: str
    value: float
    kind: str | None
    source: str
    line: int | None = None
    printed: str | None = None

    def as_json(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None}


def infer_kind(key: str) -> str | None:
    """Metric family of a JSON key path, or None when the key is not one of the checked families."""
    p = key.lower()
    segs = [s for s in re.split(r"[.\[\]]+", p) if s]
    if not segs:
        return None
    last = segs[-1]
    if last in ("n", "n_obs", "n_origins_used"):
        return None
    if "cvar" in p:
        return "cvar"
    if any(s == "var" or s.startswith("var_") or s == "value_at_risk" for s in segs):
        return "var"
    if "dsr" in last:
        return "dsr"
    if "sharpe" in last or last in ("sr", "sr_gross", "sr_net"):
        return "sharpe"
    if "t_stat" in last or last in ("tstat", "t"):
        return "t"
    if "crps" in p:
        return "crps"
    if "coverage" in p:
        return "coverage"
    if last == "hit" or last == "base_rate_up":
        return "hit"
    if last in ("mean_ic", "std_ic") or "ics" in segs or last == "ic":
        return "ic"
    if last.endswith("usd"):
        return "usd"
    return None


def _finite_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


class Ledger:
    def __init__(self) -> None:
        self.entries: list[Entry] = []

    def add(self, key: str, value: Any, kind: str | None = None, source: str = "", line: int | None = None,
            printed: str | None = None) -> None:
        if not _finite_number(value):
            return
        self.entries.append(Entry(key, float(value), kind if kind is not None else infer_kind(key), source, line, printed))

    def extend(self, entries: Iterable[Entry]) -> None:
        self.entries.extend(entries)

    def flatten(self, obj: Any, source: str, prefix: str = "") -> None:
        """Add every finite number in a JSON-like object, with its dotted key path."""
        if isinstance(obj, dict):
            for k, v in obj.items():
                self.flatten(v, source, f"{prefix}.{k}" if prefix else str(k))
        elif isinstance(obj, (list, tuple)):
            for i, v in enumerate(obj):
                self.flatten(v, source, f"{prefix}[{i}]")
        else:
            self.add(prefix, obj, None, source)

    def write(self, path: str | os.PathLike) -> None:
        path = Path(path)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text("".join(json.dumps(e.as_json(), sort_keys=True) + "\n" for e in self.entries), encoding="utf-8")
        os.replace(tmp, path)

    @classmethod
    def read(cls, path: str | os.PathLike) -> "Ledger":
        path = Path(path)
        led = cls()
        if path.suffix == ".jsonl":
            for n, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if not raw.strip():
                    continue
                d = json.loads(raw)
                led.add(d["key"], d["value"], d.get("kind"), d.get("source", path.name), d.get("line"), d.get("printed"))
        else:
            led.flatten(json.loads(path.read_text(encoding="utf-8")), path.name)
        return led
