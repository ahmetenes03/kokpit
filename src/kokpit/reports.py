"""Reports over the warehouse: aggregate in SQL, price in Python, return plain dicts.

Every function returns ``list[dict]`` holding only strings and numbers — dates arrive as
``'YYYY-MM-DD'`` text, never as datetime objects, because materializing a TIMESTAMPTZ in
duckdb's Python client would drag in ``pytz`` (see ``warehouse`` module docstring). The
same rule makes the rows JSON-serializable for free.

Three conventions hold across all reports:

* **Nothing is dropped silently.** Rows whose ``ts`` failed to parse have no day, so they
  land in an ``unknown-date`` bucket instead of vanishing from every window; an empty
  model or project becomes ``unknown-model`` / ``unknown-project``.
* **Recorded and estimated cost never mix.** ``recorded_cost`` sums the ``costUSD`` the
  source itself wrote; ``estimated_cost`` prices only the rows that lack it, using
  ``pricing`` (approximate!). When some of those rows use a model the pricing table does
  not know, they are simply not priced and ``unknown_pricing`` says the total is short.
* **Windows are whole UTC days**, ``days`` counting today: ``days=1`` is today only.
  Days without events are absent, not zero-filled.
* **An event is counted once.** The same session file can sit under the scan root twice
  (a backup copy, a synced folder), which would double every total; reports read through
  ``_EVENTS``, which keeps one row per ``event_id``.

``export_document`` bundles all four into a single JSON-safe document over one shared
window — the feed a dashboard reads instead of shelling out four times.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import duckdb

from . import kokpit_version
from .pricing import estimate_cost
from .runlog import SELF_AGENTS

UNKNOWN_DATE = "unknown-date"
UNKNOWN_MODEL = "unknown-model"
UNKNOWN_PROJECT = "unknown-project"

# Costs are reported to the micro-dollar; below that the pricing table's own error dominates.
COST_DECIMALS = 6

# One window for the whole export document (see ``export_document``), not per report.
EXPORT_DEFAULT_DAYS = 30

# Bucket expressions. Module constants only — never caller input, so inlining them is safe.
_DAY_BUCKET = f"COALESCE(strftime(ts, '%Y-%m-%d'), '{UNKNOWN_DATE}')"
_MODEL_BUCKET = f"COALESCE(NULLIF(model, ''), '{UNKNOWN_MODEL}')"
_PROJECT_BUCKET = f"COALESCE(NULLIF(project, ''), '{UNKNOWN_PROJECT}')"

# ts IS NULL survives every window: an unreadable stamp is a fact, not a filter.
_WINDOW = "(ts IS NULL OR ts >= date_trunc('day', now()) - to_days(CAST(? AS INTEGER) - 1))"

# Kokpit's own records (ingest self-logs *and* eval trials) sit in the same runlog as the
# owner's automations; folding them into the headline rates flatters them (see
# ``runlog.is_self_run``). Module constant built from a module constant — never caller
# input, so inlining it is safe. COALESCE because a runlog row with no agent at all must
# stay on the owner's side of the fence.
_SELF_RUN = ("COALESCE(agent IN ("
             + ", ".join(f"'{name}'" for name in sorted(SELF_AGENTS)) + "), false)")

# Read events through here, never from the raw table: a duplicated file (backup copy under
# the scan root) must not double a bill. Lowest source_file wins so the pick is stable.
_EVENTS = (
    "(SELECT * FROM raw_claude_events "
    "QUALIFY row_number() OVER (PARTITION BY event_id ORDER BY source_file) = 1)"
)

_GROUP_FIELDS = (
    "bucket", "model", "events",
    "input_tokens", "output_tokens", "cache_read", "cache_write",
    "recorded_cost",
    "est_input", "est_output", "est_cache_read", "est_cache_write",
    "unpriced_events",
)


def daily(con: duckdb.DuckDBPyConnection, days: int = 14) -> list[dict]:
    """Per-day totals over the last ``days`` UTC days, oldest first, unknown-date last."""
    rows = [
        _finish("day", bucket, acc)
        for bucket, acc in _by_bucket(con, _DAY_BUCKET, days).items()
    ]
    return sorted(rows, key=lambda r: (r["day"] == UNKNOWN_DATE, r["day"]))


def models(con: duckdb.DuckDBPyConnection, since_days: int = 30) -> list[dict]:
    """Per-model totals, most expensive first."""
    rows = [
        _finish("model", bucket, acc)
        for bucket, acc in _by_bucket(con, _MODEL_BUCKET, since_days).items()
    ]
    return sorted(rows, key=lambda r: (-r["total_cost"], r["model"]))


def projects(con: duckdb.DuckDBPyConnection, since_days: int = 30) -> list[dict]:
    """Per-project totals plus that project's distinct session count, most expensive first."""
    sessions = dict(con.execute(
        f"SELECT {_PROJECT_BUCKET} AS bucket, count(DISTINCT session_id) "
        f"FROM {_EVENTS} WHERE {_WINDOW} GROUP BY 1",
        [_window_days(since_days)],
    ).fetchall())
    rows = [
        _finish("project", bucket, acc, {"sessions": int(sessions.get(bucket, 0))})
        for bucket, acc in _by_bucket(con, _PROJECT_BUCKET, since_days).items()
    ]
    return sorted(rows, key=lambda r: (-r["total_cost"], r["project"]))


def runs_overview(
    con: duckdb.DuckDBPyConnection, since_days: int = 30, include_self: bool = False
) -> list[dict]:
    """Single-row summary of ``fact_runs`` (the owner's own runlog), always one row.

    ``total_cost`` is recorded cost only: the runlog is Kokpit's own write surface, so a
    missing cost there is a gap to fix at logging time, not something to guess at. Compare
    with ``runs_with_cost`` before trusting it.

    Kokpit's own ingest records are excluded from every number here unless
    ``include_self=True``, because a scheduled ingest that always succeeds would otherwise
    decide the success rate of the owner's real runs. ``self_runs`` counts them either
    way, so the row says what it left out instead of hiding it.
    """
    counted = "true" if include_self else f"NOT {_SELF_RUN}"
    runs, ok, interventions, total_cost, with_cost, self_runs = con.execute(
        f"SELECT count(*) FILTER (WHERE {counted}), "
        f"count(*) FILTER (WHERE {counted} AND status = 'ok'), "
        f"count(*) FILTER (WHERE {counted} AND intervention), "
        f"COALESCE(sum(cost_usd) FILTER (WHERE {counted}), 0.0), "
        f"count(*) FILTER (WHERE {counted} AND cost_usd IS NOT NULL), "
        f"count(*) FILTER (WHERE {_SELF_RUN}) "
        f"FROM fact_runs WHERE {_WINDOW}",
        [_window_days(since_days)],
    ).fetchone()
    return [{
        "runs": int(runs),
        "ok": int(ok),
        "success_rate": round(ok / runs, 3) if runs else None,
        "intervention_rate": round(interventions / runs, 3) if runs else None,
        "total_cost": round(float(total_cost), COST_DECIMALS),
        "runs_with_cost": int(with_cost),
        "self_runs": int(self_runs),
    }]


def evals_overview(con: duckdb.DuckDBPyConnection, since_days: int = 30) -> list[dict]:
    """One row per eval run over ``fact_eval_results``, oldest first: the trend surface.

    Two honest ratios, never folded together: ``pass_rate`` = passed trials / all trials
    (exploration), ``pass_k`` = tasks whose every trial passed / tasks (reliability). ``k``
    travels in the row because two runs with different k are not comparable. ``error``
    counts harness breakage (timeout, no JSON) separately from graded failure — an outage
    must not read as a model regression. Cost is **recorded only** (``total_cost_usd``
    from the CLI output); a trial without one is counted in ``unpriced_trials`` and the
    display gets ``+?`` — nothing here is estimated, and on a subscription the number is
    a comparison unit between runs, not money out the door.
    """
    rows = con.execute(
        "WITH per_task AS ("
        "  SELECT eval_run_id, task_id, count(*) AS trials, "
        "         count(*) FILTER (WHERE status = 'pass') AS passed "
        f" FROM fact_eval_results WHERE {_WINDOW} GROUP BY 1, 2) "
        "SELECT eval_run_id, count(*), sum(trials), max(trials), "
        "       count(*) FILTER (WHERE passed = trials) "
        "FROM per_task GROUP BY 1 ORDER BY 1",
        [_window_days(since_days)],
    ).fetchall()
    totals = {run_id: row for run_id, *row in con.execute(
        "SELECT eval_run_id, "
        "count(*) FILTER (WHERE status = 'pass'), "
        "count(*) FILTER (WHERE status = 'fail'), "
        "count(*) FILTER (WHERE status = 'error'), "
        "COALESCE(sum(cost_usd), 0.0), "
        "count(*) FILTER (WHERE cost_usd IS NULL) "
        f"FROM fact_eval_results WHERE {_WINDOW} GROUP BY 1",
        [_window_days(since_days)],
    ).fetchall()}
    report = []
    for run_id, tasks, trials, k, tasks_all_pass in rows:
        passed, failed, errors, cost, unpriced = totals[run_id]
        cost = round(float(cost), COST_DECIMALS)
        report.append({
            "run": run_id,
            "tasks": int(tasks),
            "trials": int(trials),
            "k": int(k),
            "passed": int(passed),
            "failed": int(failed),
            "errors": int(errors),
            "pass_rate": round(passed / trials, 3) if trials else None,
            "pass_k": round(tasks_all_pass / tasks, 3) if tasks else None,
            "recorded_cost": cost,
            "unpriced_trials": int(unpriced),
            "total_cost_display": f"${cost:.4f}" + ("+?" if unpriced else ""),
        })
    return report


def export_document(
    con: duckdb.DuckDBPyConnection, days: int = EXPORT_DEFAULT_DAYS
) -> dict[str, Any]:
    """Every report in one JSON-safe document: the dashboard's single feed.

    All four reports share **one** window, unlike the CLI where ``report daily`` defaults
    to 14 days and the others to 30. A panel drawing the daily chart next to the model
    table must not have to explain why the two disagree on the total, so the window is
    validated once here and passed on unchanged — and it travels with the document, in
    ``days``, because a number without its window is not a fact.

    ``generated_at`` is an ISO-8601 UTC *string*, in the same shape as ``RunRecord.ts``:
    the reader gets a stamp it can parse, and no TIMESTAMPTZ is ever materialized (see
    the ``warehouse`` module docstring). ``kokpit_version`` says which code produced the
    numbers; ``unknown`` when kokpit runs from a source tree with no installed metadata.
    """
    window = _window_days(days)  # once, before any query: a bad window fails as one error
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "kokpit_version": kokpit_version(),
        "days": window,
        "reports": {
            "daily": daily(con, window),
            "models": models(con, window),
            "projects": projects(con, window),
            "runs": runs_overview(con, window),
        },
    }


def _by_bucket(
    con: duckdb.DuckDBPyConnection, bucket_expr: str, days: int
) -> dict[str, dict[str, Any]]:
    """Group events by (bucket, model) in SQL, then fold the models into one accumulator.

    The per-model split exists only so unrecorded rows can be priced with that model's
    prices; callers see the rolled-up bucket.
    """
    accumulators: dict[str, dict[str, Any]] = {}
    for group in _event_groups(con, bucket_expr, days):
        acc = accumulators.setdefault(group["bucket"], _empty_bucket())
        for field in ("events", "input_tokens", "output_tokens", "cache_read", "cache_write"):
            acc[field] += group[field]
        acc["recorded_cost"] += group["recorded_cost"]
        estimated = estimate_cost(
            {
                "input_tokens": group["est_input"],
                "output_tokens": group["est_output"],
                "cache_read_tokens": group["est_cache_read"],
                "cache_write_tokens": group["est_cache_write"],
            },
            group["model"],
        )
        if estimated is None:  # no price for this model → that part of the bill is unknown
            acc["unpriced_events"] += group["unpriced_events"]
        else:
            acc["estimated_cost"] += estimated
    return accumulators


def _event_groups(
    con: duckdb.DuckDBPyConnection, bucket_expr: str, days: int
) -> list[dict[str, Any]]:
    """One row per (bucket, model): totals, recorded cost, and the tokens still to price."""
    sql = (
        f"SELECT {bucket_expr} AS bucket, {_MODEL_BUCKET} AS model, count(*), "
        "COALESCE(sum(input_tokens), 0), COALESCE(sum(output_tokens), 0), "
        "COALESCE(sum(cache_read_tokens), 0), COALESCE(sum(cache_write_tokens), 0), "
        "COALESCE(sum(cost_usd), 0.0), "
        "COALESCE(sum(CASE WHEN cost_usd IS NULL THEN input_tokens END), 0), "
        "COALESCE(sum(CASE WHEN cost_usd IS NULL THEN output_tokens END), 0), "
        "COALESCE(sum(CASE WHEN cost_usd IS NULL THEN cache_read_tokens END), 0), "
        "COALESCE(sum(CASE WHEN cost_usd IS NULL THEN cache_write_tokens END), 0), "
        "count(*) FILTER (WHERE cost_usd IS NULL) "
        f"FROM {_EVENTS} WHERE {_WINDOW} GROUP BY 1, 2"
    )
    rows = con.execute(sql, [_window_days(days)]).fetchall()
    return [dict(zip(_GROUP_FIELDS, row)) for row in rows]


def _empty_bucket() -> dict[str, Any]:
    return {
        "events": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read": 0,
        "cache_write": 0,
        "recorded_cost": 0.0,
        "estimated_cost": 0.0,
        "unpriced_events": 0,
    }


def _finish(
    label: str, bucket: str, acc: dict[str, Any], extra: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Accumulator → report row: derived ratios, rounding, and the honesty markers.

    ``extra`` lands right after the label column, for per-report additions like ``sessions``.
    """
    recorded = round(acc["recorded_cost"], COST_DECIMALS)
    estimated = round(acc["estimated_cost"], COST_DECIMALS)
    total = round(recorded + estimated, COST_DECIMALS)
    unknown_pricing = acc["unpriced_events"] > 0
    return {
        label: bucket,
        **(extra or {}),
        "events": acc["events"],
        "input_tokens": acc["input_tokens"],
        "output_tokens": acc["output_tokens"],
        "cache_read": acc["cache_read"],
        "cache_write": acc["cache_write"],
        "cache_share": _cache_share(acc["input_tokens"], acc["cache_read"]),
        "recorded_cost": recorded,
        "estimated_cost": estimated,
        "total_cost": total,
        "total_cost_display": _cost_display(total, estimated, unknown_pricing),
        "unknown_pricing": unknown_pricing,
        "unpriced_events": acc["unpriced_events"],
    }


def _cache_share(input_tokens: int, cache_read: int) -> float | None:
    """Share of prompt-side tokens read from cache: ``cache_read / (input + cache_read)``.

    ``cache_write`` is **not** included, on either side of the fraction: writing the cache
    is a separate, more expensive class, and folding it in would hide exactly the number
    this column exists to show. None when the bucket had no prompt-side tokens at all.
    Other tools count cache differently — see ``docs/kurulum-windows.md`` §5.
    """
    prompt = input_tokens + cache_read
    return round(cache_read / prompt, 3) if prompt else None


def _cost_display(total: float, estimated: float, unknown_pricing: bool) -> str:
    """``$x`` recorded, ``~$x`` partly estimated, trailing ``+?`` when part could not be priced."""
    text = f"~${total:.4f}" if estimated > 0 else f"${total:.4f}"
    return text + "+?" if unknown_pricing else text


def _window_days(days: Any) -> int:
    """Window length in days, validated: a nonsense window must fail loudly, not silently."""
    try:
        count = int(days)
    except (TypeError, ValueError):
        raise ValueError(f"days must be a whole number, got {days!r}") from None
    if count < 1:
        raise ValueError(f"days must be >= 1, got {count}")
    return count
