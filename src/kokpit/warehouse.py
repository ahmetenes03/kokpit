"""DuckDB warehouse: the one file Kokpit writes besides its runlog.

Three tables. ``raw_claude_events`` holds one row per parsed Claude Code session entry
that carried token usage (the parser's 13-field contract plus *where* the row came
from), ``fact_runs`` mirrors the runlog, and ``ingest_files`` is the watermark table
that keeps the Claude load incremental: a session file is re-read only when its
``(mtime_ns, size)`` differs from the last load, and every reload is a single
delete+insert transaction, so ingesting twice can neither duplicate rows nor leave a
half-written file behind. A file that disappeared from the scan root loses its rows at
the end of the run (``files_removed``), so the warehouse follows the source instead of
accumulating ghosts; a file the database rejects only loses *itself* (``files_failed``).

Timestamps land as TIMESTAMPTZ through ``TRY_CAST``. The parser hands over ISO strings
already normalized to UTC but keeps unreadable stamps verbatim, so anything DuckDB
cannot parse (including ``""``) becomes NULL instead of failing the load. Readers
beware: duckdb's Python client needs ``pytz`` to materialize a TIMESTAMPTZ *value*, so
queries here (and in reports) should select ``ts::VARCHAR``, ``epoch(ts)`` or
``strftime(ts, ...)`` to stay dependency-free.
"""
from __future__ import annotations

import math
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import duckdb

from .claude_sessions import (
    EVENT_FIELDS,
    iter_session_events,
    project_name_from_path,
    scan_projects_dir,
)
from .runlog import read_runs

# raw_claude_events = the parser's stable field contract + provenance columns.
_EVENT_COLUMN_TYPES: dict[str, str] = {
    "event_id": "VARCHAR",
    "session_id": "VARCHAR",
    "ts": "TIMESTAMPTZ",
    "model": "VARCHAR",
    "role": "VARCHAR",
    "entry_type": "VARCHAR",
    "input_tokens": "BIGINT",
    "output_tokens": "BIGINT",
    "cache_read_tokens": "BIGINT",
    "cache_write_tokens": "BIGINT",
    "cost_usd": "DOUBLE",
    "is_sidechain": "BOOLEAN",
    "cwd": "VARCHAR",
    "project": "VARCHAR",      # encoded project dir the session file lives in
    "source_file": "VARCHAR",  # absolute path, also the ingest_files key
}

# fact_runs = RunRecord minus `meta` (free-form dict; stays in the JSONL for now).
_RUN_COLUMN_TYPES: dict[str, str] = {
    "run_id": "VARCHAR",
    "ts": "TIMESTAMPTZ",
    "task": "VARCHAR",
    "status": "VARCHAR",
    "agent": "VARCHAR",
    "model": "VARCHAR",
    "duration_ms": "BIGINT",
    "tokens_in": "BIGINT",
    "tokens_out": "BIGINT",
    "cache_read": "BIGINT",
    "cache_write": "BIGINT",
    "cost_usd": "DOUBLE",
    "intervention": "BOOLEAN",
    "error": "VARCHAR",
}

RAW_EVENT_COLUMNS: tuple[str, ...] = EVENT_FIELDS + ("project", "source_file")
FACT_RUN_COLUMNS: tuple[str, ...] = tuple(_RUN_COLUMN_TYPES)


def _columns_sql(columns: tuple[str, ...], types: dict[str, str]) -> str:
    """Column list for DDL. A parser field with no declared type fails loudly here."""
    return ", ".join(f"{name} {types[name]}" for name in columns)


def _values_sql(columns: tuple[str, ...], types: dict[str, str]) -> str:
    """One row's placeholder tuple, TRY_CAST on every timestamp so bad stamps land as NULL."""
    return "(" + ", ".join(
        "TRY_CAST(? AS TIMESTAMPTZ)" if types[name] == "TIMESTAMPTZ" else "?" for name in columns
    ) + ")"


def _insert_sql(table: str, columns: tuple[str, ...], types: dict[str, str]) -> str:
    """Single-row INSERT; the event loader stacks the same tuple into multi-row statements."""
    return f"{_insert_head(table, columns)}{_values_sql(columns, types)}"


def _insert_head(table: str, columns: tuple[str, ...]) -> str:
    return f"INSERT INTO {table} ({', '.join(columns)}) VALUES "


# Events go in as multi-row VALUES statements: measured ~4x faster than executemany
# (20k events: 1.3k rows/s → 5.0k rows/s), same parameter binding, no new dependency.
_RAW_EVENT_INSERT_HEAD = _insert_head("raw_claude_events", RAW_EVENT_COLUMNS)
_RAW_EVENT_VALUES = _values_sql(RAW_EVENT_COLUMNS, _EVENT_COLUMN_TYPES)
_INSERT_CHUNK_ROWS = 500  # ~7.5k parameters per statement at 15 columns; flat past this
_FACT_RUN_INSERT = _insert_sql("fact_runs", FACT_RUN_COLUMNS, _RUN_COLUMN_TYPES)
_INGEST_FILE_UPSERT = (
    "INSERT INTO ingest_files (path, mtime_ns, size, entries, errors, loaded_at) "
    "VALUES (?, ?, ?, ?, ?, ?) "
    "ON CONFLICT (path) DO UPDATE SET mtime_ns = excluded.mtime_ns, size = excluded.size, "
    "entries = excluded.entries, errors = excluded.errors, loaded_at = excluded.loaded_at"
)


def connect(db_file: Path) -> duckdb.DuckDBPyConnection:
    """Open (creating on demand) the warehouse and ensure its schema. Idempotent."""
    db_file = Path(db_file)
    db_file.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(db_file))
    try:
        con.execute("SET TimeZone='UTC'")  # parser normalizes to UTC; keep rendering honest
    except duckdb.Error:  # pragma: no cover - build without the ICU extension
        pass
    _ensure_schema(con)
    return con


def _ensure_schema(con: duckdb.DuckDBPyConnection) -> None:
    """CREATE TABLE IF NOT EXISTS x3 — safe to run on every connect."""
    con.execute(
        "CREATE TABLE IF NOT EXISTS raw_claude_events "
        f"({_columns_sql(RAW_EVENT_COLUMNS, _EVENT_COLUMN_TYPES)})"
    )
    con.execute(
        f"CREATE TABLE IF NOT EXISTS fact_runs ({_columns_sql(FACT_RUN_COLUMNS, _RUN_COLUMN_TYPES)})"
    )
    con.execute(
        "CREATE TABLE IF NOT EXISTS ingest_files ("
        "path VARCHAR PRIMARY KEY, mtime_ns BIGINT, size BIGINT, "
        "entries BIGINT, errors BIGINT, loaded_at TIMESTAMPTZ)"
    )


def ingest_claude(
    con: duckdb.DuckDBPyConnection,
    root: Path,
    on_file: Callable[[str, int], None] | None = None,
) -> dict[str, Any]:
    """Incrementally load every ``*.jsonl`` session file under root.

    Files whose ``(mtime_ns, size)`` still match the watermark are not even opened;
    the rest are parsed and rewritten wholesale (delete by ``source_file`` + insert)
    inside one transaction each. ``on_file(source_file, events)`` is called after each
    file that actually loaded, so a caller can show progress without this module
    printing anything.

    Returns counters for this run: ``files_seen``, ``files_loaded``, ``files_skipped``,
    ``files_failed`` (+ their paths in ``failed_files``), ``files_removed``,
    ``events_loaded``, ``parse_errors`` — the error count covers only files touched now,
    the per-file total lives in ``ingest_files.errors``.

    **One bad file is one bad file.** A row the database refuses (a token count past
    BIGINT, say) rolls that file's transaction back, is counted in ``files_failed`` and
    the loop moves on: the rest of the tree still loads and the watermark of the broken
    file stays where it was, so the next run retries it.

    Caveat: a file rewritten to the same size within the same mtime tick still looks
    unchanged.
    """
    root = Path(root)
    files = scan_projects_dir(root)
    summary: dict[str, Any] = {
        "files_seen": len(files),
        "files_loaded": 0,
        "files_skipped": 0,
        "files_failed": 0,
        "files_removed": 0,
        "events_loaded": 0,
        "parse_errors": 0,
        "failed_files": [],
    }
    seen: set[str] = set()
    for path in files:
        source_file = _source_key(path)
        seen.add(source_file)  # scanned = still on disk, even if it turns out unreadable
        stamp = _file_stamp(path)
        if stamp is None:  # vanished between scan and stat → nothing to load
            summary["files_skipped"] += 1
            continue
        if _watermark(con, source_file) == stamp:
            summary["files_skipped"] += 1
            continue
        events, errors = iter_session_events(path)
        try:
            _load_session_file(
                con, source_file, stamp, events, errors, project_name_from_path(path, root)
            )
        except (duckdb.Error, OverflowError):
            summary["files_failed"] += 1
            summary["failed_files"].append(source_file)
            continue
        summary["files_loaded"] += 1
        summary["events_loaded"] += len(events)
        summary["parse_errors"] += errors
        if on_file is not None:
            on_file(source_file, len(events))
    summary["files_removed"] = _prune_missing(con, root, seen)
    return summary


def ingest_runlog(con: duckdb.DuckDBPyConnection, runlog_file: Path) -> dict[str, int]:
    """Full reload of ``fact_runs`` from the JSONL runlog (small file, append-only).

    Truncate+insert in one transaction: cheaper than watermarking and idempotent by
    construction. A missing runlog empties the table, which is the truthful answer.
    Returns ``rows_loaded`` and ``skipped_malformed`` (lines the reader could not use).
    """
    rows, skipped = read_runs(Path(runlog_file))
    values = [_run_tuple(row) for row in rows]
    con.begin()
    try:
        con.execute("DELETE FROM fact_runs")
        if values:
            con.executemany(_FACT_RUN_INSERT, values)
    except (duckdb.Error, OverflowError):
        _rollback(con)  # the whole runlog is one unit here: no half-loaded table, and the
        raise           # caller (CLI) turns the error into one friendly line
    con.commit()
    return {"rows_loaded": len(values), "skipped_malformed": skipped}


def _load_session_file(
    con: duckdb.DuckDBPyConnection,
    source_file: str,
    stamp: tuple[int, int],
    events: list[dict],
    errors: int,
    project: str,
) -> None:
    """Replace one file's events and its watermark atomically.

    Raises whatever the load raised (``duckdb.Error``, ``OverflowError``) *after* rolling
    back, so the caller decides between skipping this file and giving up.
    """
    values = [tuple(event[name] for name in EVENT_FIELDS) + (project, source_file)
              for event in events]
    mtime_ns, size = stamp
    con.begin()
    try:
        con.execute("DELETE FROM raw_claude_events WHERE source_file = ?", [source_file])
        _insert_events(con, values)
        con.execute(
            _INGEST_FILE_UPSERT,
            [source_file, mtime_ns, size, len(events), errors, datetime.now(timezone.utc)],
        )
    except (duckdb.Error, OverflowError):
        _rollback(con)
        raise
    con.commit()


def _insert_events(con: duckdb.DuckDBPyConnection, values: list[tuple[Any, ...]]) -> None:
    """Insert event rows in multi-row VALUES chunks (see ``_INSERT_CHUNK_ROWS``)."""
    for start in range(0, len(values), _INSERT_CHUNK_ROWS):
        chunk = values[start:start + _INSERT_CHUNK_ROWS]
        con.execute(
            _RAW_EVENT_INSERT_HEAD + ", ".join([_RAW_EVENT_VALUES] * len(chunk)),
            [field for row in chunk for field in row],
        )


def _prune_missing(con: duckdb.DuckDBPyConnection, root: Path, seen: set[str]) -> int:
    """Drop rows of session files that are gone from ``root``; returns how many files.

    Scoped by path prefix on purpose: rows loaded from *another* scan root are not this
    run's business, and a root that cannot even be listed prunes nothing — a mistyped
    ``KOKPIT_CLAUDE_DIR`` must not empty the warehouse.
    """
    try:
        if not root.is_dir():
            return 0
    except OSError:
        return 0
    prefix = _source_key(root).rstrip(os.sep) + os.sep
    known = {row[0] for row in con.execute(
        "SELECT path FROM ingest_files WHERE starts_with(path, ?) "
        "UNION SELECT DISTINCT source_file FROM raw_claude_events WHERE starts_with(source_file, ?)",
        [prefix, prefix],
    ).fetchall()}
    stale = sorted(known - seen)
    if not stale:
        return 0
    con.begin()
    try:
        keys = [(path,) for path in stale]
        con.executemany("DELETE FROM raw_claude_events WHERE source_file = ?", keys)
        con.executemany("DELETE FROM ingest_files WHERE path = ?", keys)
    except duckdb.Error:
        _rollback(con)
        raise
    con.commit()
    return len(stale)


def _rollback(con: duckdb.DuckDBPyConnection) -> None:
    """Undo the open transaction; a failure that already aborted it is not a second error."""
    try:
        con.rollback()
    except duckdb.Error:  # pragma: no cover - duckdb closed the transaction for us
        pass


def _watermark(con: duckdb.DuckDBPyConnection, source_file: str) -> tuple[int, int] | None:
    """Last loaded ``(mtime_ns, size)`` for a file, or None when never loaded."""
    row = con.execute(
        "SELECT mtime_ns, size FROM ingest_files WHERE path = ?", [source_file]
    ).fetchone()
    return (row[0], row[1]) if row is not None else None


def _file_stamp(path: Path) -> tuple[int, int] | None:
    """Current ``(mtime_ns, size)``; None when the file cannot be stat'ed."""
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_mtime_ns, stat.st_size


def _source_key(path: Path) -> str:
    """Absolute path string: watermarks must not depend on the caller's cwd."""
    try:
        return str(path.resolve())
    except OSError:
        return str(path)


def _run_tuple(row: dict[str, Any]) -> tuple[Any, ...]:
    """One runlog dict → FACT_RUN_COLUMNS-ordered tuple, coerced so drift cannot crash a load."""
    return (
        _as_text(row.get("run_id")),
        _as_text(row.get("ts")),
        _as_text(row.get("task")),
        _as_text(row.get("status")),
        _as_text(row.get("agent")),
        _as_text(row.get("model")),
        _as_opt_int(row.get("duration_ms")),
        _as_int(row.get("tokens_in")),
        _as_int(row.get("tokens_out")),
        _as_int(row.get("cache_read")),
        _as_int(row.get("cache_write")),
        _as_opt_float(row.get("cost_usd")),
        bool(row.get("intervention", False)),
        _as_text(row.get("error")),
    )


def _as_opt_int(value: Any) -> int | None:
    """Nullable counter: only real, finite numbers count, everything else is unknown.

    ``int(nan)`` raises and ``int(inf)`` overflows; both would turn one drifted runlog
    line into a failed load, which this module promises not to do.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if math.isfinite(value) else None
    return None


def _as_int(value: Any) -> int:
    """Non-null counter: unknown collapses to 0 (a missing count is not a missing row)."""
    parsed = _as_opt_int(value)
    return 0 if parsed is None else parsed


def _as_opt_float(value: Any) -> float | None:
    """Nullable cost: NaN/infinity are not money, they are an unknown (see ``runlog.as_cost``)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _as_text(value: Any) -> str:
    return value if isinstance(value, str) else ""
