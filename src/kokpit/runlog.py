"""Runlog: one JSONL line per automation/agent run. Append-only, crash-tolerant reads."""
from __future__ import annotations

import json
import math
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

VALID_STATUS = {"ok", "fail", "partial"}

# The agent name kokpit writes on its own ingest records (see ``cli._self_log``).
SELF_AGENT = "kokpit"

# The agent name eval trial records carry (see ``cli._cmd_eval_run``).
EVAL_AGENT = "kokpit-eval"

# Every agent name whose records are kokpit's own doing, not the owner's: one eval sweep
# writes dozens of rows, which would decide the owner's success rate exactly the way a
# scheduled ingest used to. Membership here is what ``is_self_run`` checks.
SELF_AGENTS = frozenset({SELF_AGENT, EVAL_AGENT})


@dataclass
class RunRecord:
    task: str
    status: str = "ok"
    agent: str = ""
    model: str = ""
    duration_ms: int | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    cache_read: int = 0
    cache_write: int = 0
    cost_usd: float | None = None
    intervention: bool = False
    error: str = ""
    meta: dict[str, Any] = field(default_factory=dict)
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    ts: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def __post_init__(self) -> None:
        if self.status not in VALID_STATUS:
            raise ValueError(f"status must be one of {sorted(VALID_STATUS)}, got {self.status!r}")
        if not self.task:
            raise ValueError("task is required")


def append_run(path: Path, record: RunRecord) -> str:
    """Append a record; returns run_id. Creates parent dirs on demand."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(asdict(record), ensure_ascii=True) + "\n")
    return record.run_id


def read_runs(path: Path, since: datetime | None = None) -> tuple[list[dict], int]:
    """Read runs (oldest→newest). Returns (rows, skipped_malformed_count)."""
    if not path.exists():
        return [], 0
    rows: list[dict] = []
    skipped = 0
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
                ts = datetime.fromisoformat(row["ts"])
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
            except (json.JSONDecodeError, KeyError, ValueError, TypeError):
                skipped += 1
                continue
            if since is not None and ts < since:
                continue
            rows.append(row)
    return rows, skipped


def parse_since(expr: str, now: datetime | None = None) -> datetime:
    """'7d' | '24h' | '90m' → aware UTC datetime.

    Only a positive count of one unit is accepted: ``0d`` and ``-1d`` name no window, and
    a count so large that the resulting instant leaves the calendar is an error with the
    same friendly text rather than an ``OverflowError`` traceback.
    """
    now = now or datetime.now(timezone.utc)
    expr = expr.strip().lower()
    units = {"d": "days", "h": "hours", "m": "minutes"}
    count = expr[:-1]
    if expr and expr[-1] in units and count.isascii() and count.isdigit():
        try:
            amount = int(count)  # a digit string can still be too long to convert
            if amount > 0:
                return now - timedelta(**{units[expr[-1]]: amount})
        except (OverflowError, ValueError):
            raise ValueError(f"--since window is out of range: {_quoted(expr)}") from None
    raise ValueError(
        f"unusable --since value: {_quoted(expr)} (use a positive count: 7d, 24h, 90m)")


def _quoted(expr: str) -> str:
    """Echo the user's value back, capped: an error line is not a place for a page of digits."""
    return repr(expr if len(expr) <= 40 else expr[:37] + "...")


def is_self_run(row: dict) -> bool:
    """Is this one of kokpit's own records (agent in ``SELF_AGENTS``)?

    Kokpit logs every ingest — and every eval trial — into the same runlog it reports
    on, so without this distinction its own rows drown the owner's: a nightly scheduled
    ingest that always succeeds pulls the success rate of two real runs from 0.5 to
    0.96, and one eval sweep writes 60 rows in a minute. The rows are never dropped —
    they are counted separately as ``self_runs``. A drifted ``agent`` field (a list, a
    number) is not kokpit's — and must not crash the check by being unhashable.
    """
    agent = row.get("agent")
    return isinstance(agent, str) and agent in SELF_AGENTS


def summarize(rows: list[dict], include_self: bool = False) -> dict[str, Any]:
    """Aggregate whatever the runlog holds. Values that drifted off-type never crash the sum.

    Kokpit's own ingest records are left out by default (see :func:`is_self_run`);
    ``include_self=True`` folds them back in. Either way ``self_runs`` reports how many
    of them the rows held, so what was skipped stays visible.
    """
    self_runs = sum(1 for r in rows if is_self_run(r))
    if not include_self:
        rows = [r for r in rows if not is_self_run(r)]
    n = len(rows)
    ok = sum(1 for r in rows if r.get("status") == "ok")
    interventions = sum(1 for r in rows if r.get("intervention"))
    costs = [c for c in (as_cost(r.get("cost_usd")) for r in rows) if c is not None]
    total_cost = round(sum(costs), 4)
    return {
        "runs": n,
        "ok": ok,
        "success_rate": round(ok / n, 3) if n else None,
        "intervention_rate": round(interventions / n, 3) if n else None,
        "total_cost_usd": total_cost,
        "cost_per_ok_run": round(total_cost / ok, 4) if ok and costs else None,
        "runs_with_cost": len(costs),
        "tokens_in": sum(as_count(r.get("tokens_in")) for r in rows),
        "tokens_out": sum(as_count(r.get("tokens_out")) for r in rows),
        "cache_read": sum(as_count(r.get("cache_read")) for r in rows),
        "cache_write": sum(as_count(r.get("cache_write")) for r in rows),
        "self_runs": self_runs,
    }


def as_count(value: Any) -> int:
    """Any drifted token count → int: numbers and numeric text count, everything else is 0.

    ``True`` is not 1 here: a boolean in a token field is corruption, not a count of one.
    NaN/infinity are unusable as counts, so they collapse to 0 like any other junk.
    """
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if math.isfinite(value) else 0
    if isinstance(value, str):
        try:
            parsed = float(value.strip())
        except ValueError:
            return 0
        return int(parsed) if math.isfinite(parsed) else 0
    return 0


def as_cost(value: Any) -> float | None:
    """Recorded cost only when it is a real, finite number; anything else stays unknown.

    Same rule as the warehouse and the session parser: ``True`` is not $1.00, ``"0.50"``
    is text (unknown, never mixed into a recorded total), and NaN/infinity are not money.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        cost = float(value)
    except OverflowError:  # an int too large for a float is not a price either
        return None
    return cost if math.isfinite(cost) else None
