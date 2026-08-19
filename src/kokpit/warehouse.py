"""DuckDB warehouse: the one file Kokpit writes besides its runlog.

Three tables. ``raw_claude_events`` holds one row per parsed Claude Code session entry
that carried token usage (the parser's 13-field contract plus *where* the row came
from), ``fact_runs`` mirrors the runlog, and ``ingest_files`` is the watermark table
that keeps the Claude load incremental: a session file is re-read only when its
``(mtime_ns, size)`` differs from the last load, and every reload is a single
delete+insert transaction, so ingesting twice can neither duplicate rows nor leave a
half-written file behind.

Timestamps land as TIMESTAMPTZ through ``TRY_CAST``. The parser hands over ISO strings
already normalized to UTC but keeps unreadable stamps verbatim, so anything DuckDB
cannot parse (including ``""``) becomes NULL instead of failing the load. Readers
beware: duckdb's Python client needs ``pytz`` to materialize a TIMESTAMPTZ *value*, so
queries here (and in reports) should select ``ts::VARCHAR``, ``epoch(ts)`` or
``strftime(ts, ...)`` to stay dependency-free.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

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


def _insert_sql(table: str, columns: tuple[str, ...], types: dict[str, str]) -> str:
    """INSERT with TRY_CAST on every timestamp column, so bad stamps land as NULL."""
    values = ", ".join(
        "TRY_CAST(? AS TIMESTAMPTZ)" if types[name] == "TIMESTAMPTZ" else "?" for name in columns
    )
    return f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({values})"


_RAW_EVENT_INSERT = _insert_sql("raw_claude_events", RAW_EVENT_COLUMNS, _EVENT_COLUMN_TYPES)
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


def ingest_claude(con: duckdb.DuckDBPyConnection, root: Path) -> dict[str, int]:
    """Incrementally load every ``*.jsonl`` session file under root.

    Files whose ``(mtime_ns, size)`` still match the watermark are not even opened;
    the rest are parsed and rewritten wholesale (delete by ``source_file`` + insert)
    inside one transaction each. Returns counters for this run: ``files_seen``,
    ``files_loaded``, ``files_skipped``, ``events_loaded``, ``parse_errors`` — the
    error count covers only files touched now, the per-file total lives in
    ``ingest_files.errors``.

    Caveats: a file rewritten to the same size within the same mtime tick looks
    unchanged, and rows of files deleted from disk are left in place (no vacuum yet).
    """
    root = Path(root)
    files = scan_projects_dir(root)
    summary = {
        "files_seen": len(files),
        "files_loaded": 0,
        "files_skipped": 0,
        "events_loaded": 0,
        "parse_errors": 0,
    }
    for path in files:
        stamp = _file_stamp(path)
        if stamp is None:  # vanished between scan and stat → nothing to load
            summary["files_skipped"] += 1
            continue
        source_file = _source_key(path)
        if _watermark(con, source_file) == stamp:
            summary["files_skipped"] += 1
            continue
        events, errors = iter_session_events(path)
        _load_session_file(
            con, source_file, stamp, events, errors, project_name_from_path(path, root)
        )
        summary["files_loaded"] += 1
        summary["events_loaded"] += len(events)
        summary["parse_errors"] += errors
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
    except duckdb.Error:
        con.rollback()
        raise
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
    """Replace one file's events and its watermark atomically."""
    values = [tuple(event[name] for name in EVENT_FIELDS) + (project, source_file)
              for event in events]
    mtime_ns, size = stamp
    con.begin()
    try:
        con.execute("DELETE FROM raw_claude_events WHERE source_file = ?", [source_file])
        if values:
            con.executemany(_RAW_EVENT_INSERT, values)
        con.execute(
            _INGEST_FILE_UPSERT,
            [source_file, mtime_ns, size, len(events), errors, datetime.now(timezone.utc)],
        )
    except duckdb.Error:
        con.rollback()
        raise
    con.commit()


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
    """Nullable counter: only real numbers count, everything else is unknown."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)


def _as_int(value: Any) -> int:
    """Non-null counter: unknown collapses to 0 (a missing count is not a missing row)."""
    parsed = _as_opt_int(value)
    return 0 if parsed is None else parsed


def _as_opt_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _as_text(value: Any) -> str:
    return value if isinstance(value, str) else ""
