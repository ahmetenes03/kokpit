"""Runlog: one JSONL line per automation/agent run. Append-only, crash-tolerant reads."""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

VALID_STATUS = {"ok", "fail", "partial"}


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
        f.write(json.dumps(asdict(record), ensure_ascii=False) + "\n")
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
    """'7d' | '24h' | '90m' → aware UTC datetime."""
    now = now or datetime.now(timezone.utc)
    expr = expr.strip().lower()
    units = {"d": "days", "h": "hours", "m": "minutes"}
    if expr and expr[-1] in units and expr[:-1].isdigit():
        return now - timedelta(**{units[expr[-1]]: int(expr[:-1])})
    raise ValueError(f"unparseable --since value: {expr!r} (use e.g. 7d, 24h, 90m)")


def summarize(rows: list[dict]) -> dict[str, Any]:
    n = len(rows)
    ok = sum(1 for r in rows if r.get("status") == "ok")
    interventions = sum(1 for r in rows if r.get("intervention"))
    costs = [r["cost_usd"] for r in rows if isinstance(r.get("cost_usd"), (int, float))]
    total_cost = round(sum(costs), 4)
    return {
        "runs": n,
        "ok": ok,
        "success_rate": round(ok / n, 3) if n else None,
        "intervention_rate": round(interventions / n, 3) if n else None,
        "total_cost_usd": total_cost,
        "cost_per_ok_run": round(total_cost / ok, 4) if ok and costs else None,
        "runs_with_cost": len(costs),
        "tokens_in": sum(int(r.get("tokens_in") or 0) for r in rows),
        "tokens_out": sum(int(r.get("tokens_out") or 0) for r in rows),
        "cache_read": sum(int(r.get("cache_read") or 0) for r in rows),
        "cache_write": sum(int(r.get("cache_write") or 0) for r in rows),
    }
