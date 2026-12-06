"""Step budget, token budget and permission gate for agent loops and paid GPU work.

Research and paper only. ``eligible_for_live_trading`` stays false. Nothing here makes a network call.

* ``StepBudget``: a hard limit on loop iterations or tool calls.
* ``TokenBudget``: a hard limit on LLM tokens, counted from the ``usage`` fields an API returns
  (Gemini ``prompt_token_count`` / ``candidates_token_count``, OpenAI-style ``prompt_tokens`` /
  ``completion_tokens``, Anthropic-style ``input_tokens`` / ``output_tokens``), never from a guess.
* ``ApprovalRecord``: the owner's written approval of a spend, loaded from a JSON file. It names the
  approved cap in US$ and hours, the approver, the date and the estimate the approval was based on.
* ``PermissionGate``: refuses an action unless an approval record covers it.

Typical agent loop::

    budget = LoopBudget(max_steps=20, max_tokens=200_000)
    while not done:
        budget.begin_step()                 # raises BudgetExceeded when out of steps or tokens
        reply = call_model(...)
        budget.record_usage(reply.usage)    # raises BudgetExceeded once the token limit is passed
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Mapping


class BudgetExceeded(RuntimeError):
    """A step or token budget is spent."""


class PermissionDenied(PermissionError):
    """The action has no valid approval, or exceeds what the approval allows."""


class StepBudget:
    def __init__(self, max_steps: int) -> None:
        if max_steps < 1:
            raise ValueError("max_steps must be at least 1")
        self.max_steps = int(max_steps)
        self.used = 0

    @property
    def remaining(self) -> int:
        return self.max_steps - self.used

    def spend(self, n: int = 1, label: str = "") -> None:
        if self.used + n > self.max_steps:
            raise BudgetExceeded(f"step budget of {self.max_steps} spent{(' at ' + label) if label else ''}")
        self.used += n


_INPUT_KEYS = ("prompt_token_count", "input_tokens", "prompt_tokens", "promptTokenCount")
_OUTPUT_KEYS = ("candidates_token_count", "output_tokens", "completion_tokens", "candidatesTokenCount")
_TOTAL_KEYS = ("total_token_count", "total_tokens", "totalTokenCount")


def _first_int(usage: Mapping[str, Any], keys: tuple[str, ...]) -> int | None:
    for k in keys:
        v = usage.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0:
            return int(v)
    return None


def tokens_from_usage(usage: Mapping[str, Any] | Any) -> tuple[int, int]:
    """(input, output) tokens from an API usage mapping or object. A usage with no token fields raises."""
    if not isinstance(usage, Mapping):
        usage = {k: getattr(usage, k) for k in _INPUT_KEYS + _OUTPUT_KEYS + _TOTAL_KEYS if hasattr(usage, k)}
    inp, out, total = _first_int(usage, _INPUT_KEYS), _first_int(usage, _OUTPUT_KEYS), _first_int(usage, _TOTAL_KEYS)
    if inp is None and out is None:
        if total is None:
            raise ValueError("usage has no token count fields; refusing to count it as zero")
        return total, 0
    inp, out = inp or 0, out or 0
    # a total above input + output means thinking or tool tokens were billed too; count them as output
    if total is not None and total > inp + out:
        out += total - inp - out
    return inp, out


class TokenBudget:
    def __init__(self, max_tokens: int) -> None:
        if max_tokens < 1:
            raise ValueError("max_tokens must be at least 1")
        self.max_tokens = int(max_tokens)
        self.input_tokens = 0
        self.output_tokens = 0

    @property
    def used(self) -> int:
        return self.input_tokens + self.output_tokens

    @property
    def remaining(self) -> int:
        return max(self.max_tokens - self.used, 0)

    def check(self, planned_tokens: int = 0) -> None:
        """Raise before a call when the budget is spent, or when the planned size would not fit."""
        if self.used >= self.max_tokens or self.used + max(planned_tokens, 0) > self.max_tokens:
            raise BudgetExceeded(f"token budget of {self.max_tokens} cannot cover the next call ({self.used} used)")

    def record_usage(self, usage: Mapping[str, Any] | Any) -> int:
        inp, out = tokens_from_usage(usage)
        self.input_tokens += inp
        self.output_tokens += out
        if self.used > self.max_tokens:
            raise BudgetExceeded(f"token budget of {self.max_tokens} passed ({self.used} used)")
        return inp + out


class LoopBudget:
    """Steps and tokens together, for one agent loop."""

    def __init__(self, max_steps: int, max_tokens: int) -> None:
        self.steps = StepBudget(max_steps)
        self.tokens = TokenBudget(max_tokens)

    def begin_step(self, label: str = "", planned_tokens: int = 0) -> None:
        self.tokens.check(planned_tokens)
        self.steps.spend(1, label)

    def record_usage(self, usage: Mapping[str, Any] | Any) -> int:
        return self.tokens.record_usage(usage)


# ---------------------------------------------------------------- approvals and the permission gate

REQUIRED_FIELDS = ("approver", "approved_on", "approved_cap_usd", "approved_hours", "estimate_usd", "estimate_hours")


@dataclass(frozen=True)
class ApprovalRecord:
    approval_id: str
    approver: str
    approved_on: date
    approved_cap_usd: float
    approved_hours: float
    estimate_usd: float
    estimate_hours: float
    price_per_hour_usd: float | None
    pod_name: str | None
    max_pods: int
    digest: str

    @classmethod
    def load(cls, path: str | os.PathLike) -> "ApprovalRecord":
        p = Path(path)
        if not p.is_file():
            raise PermissionDenied(f"no approval record at {p}")
        raw = p.read_bytes()
        try:
            d = json.loads(raw)
        except ValueError as exc:
            raise PermissionDenied(f"approval record {p} is not valid JSON") from exc
        missing = [k for k in REQUIRED_FIELDS if d.get(k) in (None, "")]
        if missing:
            raise PermissionDenied(f"approval record lacks {', '.join(missing)}")
        try:
            on = datetime.strptime(str(d["approved_on"]), "%Y-%m-%d").date()
            nums = {k: float(d[k]) for k in ("approved_cap_usd", "approved_hours", "estimate_usd", "estimate_hours")}
            price = float(d["price_per_hour_usd"]) if d.get("price_per_hour_usd") is not None else None
        except (TypeError, ValueError) as exc:
            raise PermissionDenied(f"approval record {p} has an unreadable date or number") from exc
        if not all(math.isfinite(v) and v > 0 for v in nums.values()) or (price is not None and not (math.isfinite(price) and price > 0)):
            raise PermissionDenied("approval record numbers must be positive and finite")
        digest = hashlib.sha256(raw).hexdigest()[:16]
        return cls(str(d.get("approval_id") or digest), str(d["approver"]).strip(), on, nums["approved_cap_usd"],
                   nums["approved_hours"], nums["estimate_usd"], nums["estimate_hours"], price,
                   d.get("pod_name") or None, int(d.get("max_pods", 1)), digest)

    def effective_cap_hours(self, hard_cap_hours: float | None = None) -> float:
        """Hours a pod may run: the approved hours, shortened so that hours x price never passes the US$ cap."""
        h = self.approved_hours
        if self.price_per_hour_usd:
            h = min(h, self.approved_cap_usd / self.price_per_hour_usd)
        return min(h, hard_cap_hours) if hard_cap_hours else h


class PermissionGate:
    """Refuses a spend unless a current approval record covers it."""

    def __init__(self, hard_cap_hours: float | None = None, max_age_days: int = 7, today: date | None = None) -> None:
        self.hard_cap_hours = hard_cap_hours
        self.max_age_days = max_age_days
        self._today = today

    def today(self) -> date:
        return self._today or date.today()

    def require_spend(self, approval: "ApprovalRecord | str | os.PathLike | None", name: str | None = None) -> ApprovalRecord:
        if approval is None:
            raise PermissionDenied("no approval record: a spend needs the owner's approval of a confirmed estimate")
        rec = approval if isinstance(approval, ApprovalRecord) else ApprovalRecord.load(approval)
        age = (self.today() - rec.approved_on).days
        if age < 0:
            raise PermissionDenied("approval is dated in the future")
        if age > self.max_age_days:
            raise PermissionDenied(f"approval is {age} days old (limit {self.max_age_days}); ask again")
        if rec.estimate_usd > rec.approved_cap_usd:
            raise PermissionDenied(f"estimate US$ {rec.estimate_usd:.2f} is above the approved cap US$ {rec.approved_cap_usd:.2f}")
        if rec.estimate_hours > rec.approved_hours:
            raise PermissionDenied(f"estimate {rec.estimate_hours:.2f} h is above the approved {rec.approved_hours:.2f} h")
        if self.hard_cap_hours and rec.approved_hours > self.hard_cap_hours:
            raise PermissionDenied(f"approved hours are above the {self.hard_cap_hours} h hard limit")
        if rec.pod_name and name is not None and rec.pod_name != name:
            raise PermissionDenied(f"approval is for {rec.pod_name!r}, not {name!r}")
        return rec
