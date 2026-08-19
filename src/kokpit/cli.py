"""Kokpit CLI. Subcommands: log, runs, summary (M1); ingest, report (M2-M4); export, vacuum (v0.3)."""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, TextIO

import duckdb

from . import dashboard as db_page
from . import evals as ev
from . import reports as rp
from . import runlog as rl
from . import warehouse as wh
from .paths import (
    claude_projects_dir,
    dashboard_path,
    db_path,
    demo_marker,
    eval_runs_dir,
    evals_tasks_dir,
    export_path,
    runlog_path,
)
from .pricing import PRICES_AS_OF


def _cmd_log(args: argparse.Namespace) -> int:
    rec = rl.RunRecord(
        task=args.task,
        status=args.status,
        agent=args.agent,
        model=args.model,
        duration_ms=args.duration_ms,
        tokens_in=args.tokens_in,
        tokens_out=args.tokens_out,
        cache_read=args.cache_read,
        cache_write=args.cache_write,
        cost_usd=args.cost,
        intervention=args.intervention,
        error=args.error,
        meta=_parse_meta(args.meta),
    )
    run_id = rl.append_run(runlog_path(), rec)
    print(run_id)
    return 0


def _cmd_runs(args: argparse.Namespace) -> int:
    since = rl.parse_since(args.since) if args.since else None
    rows, skipped = rl.read_runs(runlog_path(), since=since)
    self_runs = sum(1 for r in rows if rl.is_self_run(r))
    if not args.include_self:  # kokpit's own ingests would bury the owner's runs
        rows = [r for r in rows if not rl.is_self_run(r)]
    rows = rows[::-1]  # newest first
    if args.json:
        print(json.dumps({"runs": rows, "self_runs": self_runs, "skipped_malformed": skipped},
                         ensure_ascii=True, indent=2))
        return 0
    if not rows:
        print("(no runs)" + (f"  [skipped malformed: {skipped}]" if skipped else ""))
        _hidden_self_line(self_runs, args.include_self)
        return 0
    for r in rows:
        cost = rl.as_cost(r.get("cost_usd"))
        flag = " [I]" if r.get("intervention") else ""
        print(f"{_text(r.get('ts')) or '?':19.19}  {_text(r.get('status')) or '?':7.7}  "
              f"{f'${cost:.4f}' if cost is not None else '-':>9}  "
              f"{_text(r.get('agent')) or '-':12.12}  {_text(r.get('task'))[:60]}{flag}")
    if skipped:
        print(f"[skipped malformed lines: {skipped}]", file=sys.stderr)
    _hidden_self_line(self_runs, args.include_self)
    return 0


def _hidden_self_line(self_runs: int, include_self: bool) -> None:
    """Say how many of kokpit's own rows the listing left out: hidden, never invisible."""
    if self_runs and not include_self:
        print(f"[kokpit's own runs hidden: {self_runs} (--include-self shows them)]",
              file=sys.stderr)


def _cmd_summary(args: argparse.Namespace) -> int:
    since = rl.parse_since(args.since) if args.since else None
    rows, skipped = rl.read_runs(runlog_path(), since=since)
    s = rl.summarize(rows, include_self=args.include_self)
    s["skipped_malformed"] = skipped
    if args.json:
        print(json.dumps(s, ensure_ascii=True, indent=2))
    else:
        for k, v in s.items():
            print(f"{k:20} {_sanitize(str(v))}")  # sayilar aynen; 0 ile None ayirt edilir
    return 0


def _connect() -> "duckdb.DuckDBPyConnection":
    """Warehouse connection with the migration notice wired to stderr.

    Every command connects through here, because whichever command touches an old
    warehouse *first* performs the migration — and a silent one would leave the owner
    reading NULL-filled columns without knowing a re-ingest fills them.
    """
    return wh.connect(db_path(), on_migrate=_migration_line)


def _migration_line(migration: dict[str, Any]) -> None:
    line = "şema göçü: eklendi: " + ", ".join(migration["added"])
    if migration["watermarks_reset"]:
        line += " — watermark sıfırlandı, sonraki `kokpit ingest` tüm dosyaları yeniden okur"
    print(line, file=sys.stderr)


def _cmd_ingest(args: argparse.Namespace) -> int:
    root = Path(args.claude_dir) if args.claude_dir else claude_projects_dir()
    _warn_about_demo_data(root)
    db = db_path()
    started = time.perf_counter()
    con = _connect()
    try:
        runs = wh.ingest_runlog(con, runlog_path())
        claude = wh.ingest_claude(con, root, on_file=_loading_line)
    finally:
        con.close()
    elapsed_ms = round((time.perf_counter() - started) * 1000)
    for path in claude["failed_files"]:  # stderr: the summary says how many, this says which
        print(f"yüklenemedi: {_sanitize(path)}", file=sys.stderr)
    self_logged = False
    if not (args.no_self_log or _env_off("KOKPIT_SELF_LOG")):
        self_logged = _self_log(claude, runs, elapsed_ms)
    summary = {"db": str(db), "claude_dir": str(root), "runlog": runs, "claude": claude,
               "self_logged": self_logged}
    if args.json:
        print(json.dumps(summary, ensure_ascii=True, indent=2))
        return 0
    print(f"db        {db}")
    print(f"runlog    {runs['rows_loaded']} runs"
          f" ({runs['skipped_malformed']} malformed skipped)")
    print(f"claude    {root}")
    print(f"          {claude['files_seen']} files seen, {claude['files_loaded']} loaded, "
          f"{claude['files_skipped']} unchanged")
    print(f"          {claude['events_loaded']} events, {claude['parse_errors']} parse errors")
    if claude["files_failed"]:
        print(f"          {claude['files_failed']} files failed (listed on stderr)")
    if claude["files_removed"]:
        print(f"          {claude['files_removed']} deleted files pruned")
    return 0


def _self_log(claude: dict[str, Any], runs: dict[str, int], duration_ms: int) -> bool:
    """Kokpit logs its own ingest into its own runlog — the cockpit measures itself too.

    Written *after* the runlog was loaded into the warehouse, so this record reaches
    ``fact_runs`` on the *next* ingest instead of during this one: dogfooding, not
    recursion. Status follows the load: a file the database refused is ``partial``, since
    the ingest did happen and its numbers are already on stdout. Parse errors do *not*
    make it partial — a half-written last line is normal drift in the source, not a
    failure of this run — but they are in ``meta`` next to the runlog's own skipped lines,
    so a record never claims a cleaner run than it had. Returns whether it was written:
    a runlog that cannot be written is a warning and not a failure, since losing kokpit's
    note about the run must not turn a successful ingest into a red one.
    """
    record = rl.RunRecord(
        task="kokpit ingest",
        agent=rl.SELF_AGENT,
        status="partial" if claude["files_failed"] else "ok",
        duration_ms=duration_ms,
        meta={**{key: claude[key] for key in
                 ("files_loaded", "events_loaded", "files_failed", "parse_errors")},
              "runlog_skipped_malformed": runs["skipped_malformed"]},
    )
    try:
        rl.append_run(runlog_path(), record)
    except OSError as e:
        print(f"kendi koşu kaydı yazılamadı: {e}", file=sys.stderr)
        return False
    return True


def _warn_about_demo_data(root: Path) -> None:
    """Loud stderr warning when the tree about to be ingested is one ``demo_data.py`` wrote.

    Demo events in the real warehouse are hard to get rid of: pruning is scoped to the
    scan root, so once ``KOKPIT_CLAUDE_DIR`` points back at the real sessions the fake
    rows simply stay. The generator leaves a marker file at the tree root; finding one
    while ``KOKPIT_HOME`` was probably never moved is exactly the moment to say so.
    ``KOKPIT_ALLOW_DEMO=1`` silences it for a deliberately demo-only home.
    """
    marker = demo_marker(root)
    if marker is None or _env_on("KOKPIT_ALLOW_DEMO"):
        return
    print("UYARI: demo verisi gerçek ambara yükleniyor olabilir — KOKPIT_HOME ayrı mı? "
          f"(demo işareti: {_sanitize(str(marker))}; bilerek yapıyorsan KOKPIT_ALLOW_DEMO=1)",
          file=sys.stderr)


# Two environment switches, read here and not in ``paths``: they change what the CLI
# *does*, not where anything lives. Unset or empty always means "keep the default".
_OFF_VALUES = frozenset({"0", "false", "no", "off"})
_ON_VALUES = frozenset({"1", "true", "yes", "on"})


def _env_off(name: str) -> bool:
    """KOKPIT_SELF_LOG=0 — a persistent ``--no-self-log`` for scheduled ingests."""
    return os.environ.get(name, "").strip().lower() in _OFF_VALUES


def _env_on(name: str) -> bool:
    """KOKPIT_ALLOW_DEMO=1 — "yes, this home is for demo data", warning understood."""
    return os.environ.get(name, "").strip().lower() in _ON_VALUES


def _loading_line(source_file: str, events: int) -> None:
    """Per-file progress on stderr, so `kokpit ingest --json | ...` stays machine-readable."""
    print(f"yükleniyor: {_sanitize(Path(source_file).name)} ({events} events)", file=sys.stderr)


def _cmd_report(args: argparse.Namespace) -> int:
    days = args.days if args.days is not None else _REPORT_DEFAULT_DAYS[args.what]
    extra = {"include_self": args.include_self} if args.what in _SELF_AWARE_REPORTS else {}
    con = _connect()
    try:
        rows = _REPORTS[args.what](con, days, **extra)
    finally:
        con.close()
    if args.json:
        print(json.dumps({"report": args.what, "days": days, "rows": rows},
                         ensure_ascii=True, indent=2))
        return 0
    if not rows:
        print("(no data - run `kokpit ingest` first?)")
        return 0
    _print_table(rows, _TEXT_COLUMNS.get(args.what))
    if any(r.get("estimated_cost") or r.get("unknown_pricing") for r in rows):
        print(f"\n~ = includes estimated cost (pricing.py, {PRICES_AS_OF}); "
              "+? = model missing from the pricing table")
    if any(r.get("unpriced_trials") for r in rows):
        print("\n+? = trial carried no recorded total_cost_usd (eval cost is recorded-only)")
    return 0


# Columns shown in text mode; --json always carries every field.
_TOKEN_COLUMNS = (
    ("input_tokens", "in"), ("output_tokens", "out"),
    ("cache_read", "cache_r"), ("cache_write", "cache_w"), ("cache_share", "cache_share"),
)
_TEXT_COLUMNS: dict[str, tuple[tuple[str, str], ...]] = {
    "daily": (("day", "day"), ("events", "events")) + _TOKEN_COLUMNS
             + (("total_cost_display", "cost"),),
    "models": (("model", "model"), ("events", "events")) + _TOKEN_COLUMNS
              + (("total_cost_display", "cost"),),
    "projects": (("project", "project"), ("sessions", "sessions"), ("events", "events"))
                + _TOKEN_COLUMNS + (("total_cost_display", "cost"),),
}
_TEXT_COLUMNS["evals"] = (
    ("run", "run"), ("tasks", "tasks"), ("trials", "trials"), ("k", "k"),
    ("passed", "pass"), ("failed", "fail"), ("errors", "error"),
    ("pass_rate", "pass_rate"), ("pass_k", "pass_k"), ("total_cost_display", "cost"),
)
_REPORTS = {
    "daily": rp.daily,
    "models": rp.models,
    "projects": rp.projects,
    "runs": rp.runs_overview,
    "evals": rp.evals_overview,
}
_REPORT_DEFAULT_DAYS = {"daily": 14, "models": 30, "projects": 30, "runs": 30, "evals": 30}
# Only the runlog report knows about kokpit's own records; the others read Claude events.
_SELF_AWARE_REPORTS = frozenset({"runs"})


def _print_table(rows: list[dict], columns: tuple[tuple[str, str], ...] | None) -> None:
    """Aligned plain-text table: numbers right, text left. No dependencies, no colours."""
    columns = columns or tuple((key, key) for key in rows[0])
    cells = [[_cell(r.get(key)) for key, _ in columns] for r in rows]
    widths = [max(len(head), *(len(row[i]) for row in cells))
              for i, (_, head) in enumerate(columns)]
    right = [all(_numeric(r.get(key)) for r in rows) for key, _ in columns]
    print("  ".join(_pad(head, widths[i], right[i]) for i, (_, head) in enumerate(columns)))
    print("  ".join("-" * w for w in widths))
    for row in cells:
        print("  ".join(_pad(text, widths[i], right[i]) for i, text in enumerate(row)))


def _pad(text: str, width: int, right: bool) -> str:
    return text.rjust(width) if right else text.ljust(width)


def _numeric(value: Any) -> bool:
    """Numbers — and the money strings the reports pre-render — line up on the right."""
    return not isinstance(value, str) or value.startswith(("$", "~$"))


def _cell(value: Any) -> str:
    """One value → display text. Unknown is '-', never a fabricated zero."""
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:.6f}".rstrip("0").rstrip(".")
    if isinstance(value, int):
        return f"{value:,}"
    return _sanitize(str(value))


def _cmd_export(args: argparse.Namespace) -> int:
    """Every report in one JSON document — the feed a dashboard reads.

    Read-only on purpose: unlike ``ingest`` this appends **nothing** to the runlog. An
    export asks the warehouse a question, it is not a run of the owner's — and a panel
    refreshing every minute would otherwise write a runlog record every minute and bury
    the owner's real runs under them.
    """
    con = _connect()
    try:
        document = rp.export_document(con, args.days)
    finally:
        con.close()
    if args.out == "-":  # stdout is being piped into something: the document and nothing else
        _dump_json(document, sys.stdout, args.pretty)
        return 0
    path = Path(args.out) if args.out else export_path()
    _write_atomic(path, document, args.pretty)
    print(f"out       {path}")
    print(f"          {document['days']} days: "
          + ", ".join(f"{name} {len(rows)}" for name, rows in document["reports"].items())
          + " rows")
    print(f"          kokpit {document['kokpit_version']}, {path.stat().st_size:,} bytes")
    return 0


def _write_atomic(path: Path, document: dict[str, Any], pretty: bool) -> None:
    """Write through a temp file in the same directory, then rename it into place.

    A dashboard polling ``export.json`` must never read half a document, and a crash
    mid-write must not destroy the last good export: the bytes land in a neighbouring temp
    file, reach the disk, and only then take the name in one ``os.replace`` (atomic on
    POSIX and on Windows alike, existing destination included). Anything that goes wrong on
    the way takes the temp file with it and leaves the previous export exactly as it was.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f"{path.name}.", suffix=".tmp")
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            _dump_json(document, f, pretty)
            f.flush()
            os.fsync(f.fileno())  # the rename is atomic only over bytes that got to the disk
        os.replace(temp, path)
    except BaseException:  # including Ctrl-C: no half-written .tmp is left behind either
        temp.unlink(missing_ok=True)
        raise


def _dump_json(document: dict[str, Any], stream: TextIO, pretty: bool) -> None:
    """One document → one stream, in the single serialization the export has.

    ``ensure_ascii=True`` for the same reason every other JSON surface uses it: the file is
    read on machines whose code page is not UTF-8. Compact by default because a program
    parses this; ``--pretty`` trades the bytes for a file a human can read and diff.
    """
    if pretty:
        json.dump(document, stream, ensure_ascii=True, indent=2)
    else:
        json.dump(document, stream, ensure_ascii=True, separators=(",", ":"))
    stream.write("\n")  # text files end with a newline; JSON parsers ignore trailing space


def _discover_eval_tasks(args: argparse.Namespace) -> tuple[list, Path]:
    """Golden set discovery shared by ``eval run`` and ``eval list``.

    Invalid cases are named on stderr and *never run*: a mistyped assertion would grade
    real money against the wrong ruler. Filtering by ``--task`` checks its IDs exist,
    because silently running an empty selection would print a green nothing.
    """
    tasks_dir = Path(args.tasks_dir) if args.tasks_dir else evals_tasks_dir()
    tasks, invalid = ev.discover_tasks(tasks_dir)
    for bad in invalid:
        print(f"geçersiz vaka: {_sanitize(bad['task_id'])} — {_sanitize(bad['reason'])}",
              file=sys.stderr)
    if getattr(args, "task", None):
        wanted = set(args.task)
        known = {t.task_id for t in tasks}
        missing = sorted(wanted - known)
        if missing:
            raise ValueError(f"eval task not found: {', '.join(missing)}")
        tasks = [t for t in tasks if t.task_id in wanted]
    return tasks, tasks_dir


def _cmd_eval_list(args: argparse.Namespace) -> int:
    tasks, tasks_dir = _discover_eval_tasks(args)
    rows = [{"task": t.task_id, "model": t.model, "trials": t.trials_default,
             "timeout_s": t.timeout_s, "assertions": t.assertion_count(),
             "hash": t.task_hash} for t in tasks]
    if args.json:
        print(json.dumps({"tasks_dir": str(tasks_dir), "tasks": rows},
                         ensure_ascii=True, indent=2))
        return 0
    if not rows:
        print(f"(no tasks under {tasks_dir})")
        return 0
    _print_table(rows, None)
    return 0


def _cmd_eval_run(args: argparse.Namespace) -> int:
    """One sweep of the golden set. The single place kokpit spawns another process.

    Exit code 0 means the *sweep* completed — failed trials are its findings, not its
    failure; they land in the summary, the warehouse and the runlog. Sequential and
    slow on purpose (v0): no parallelism, prompt over stdin, per-trial scratch cwd.
    """
    if args.trials is not None and args.trials < 1:
        raise ValueError(f"--trials must be >= 1, got {args.trials}")
    tasks, tasks_dir = _discover_eval_tasks(args)
    if not tasks:
        print(f"kokpit: no runnable eval tasks under {tasks_dir}", file=sys.stderr)
        return 2
    if args.dry_run:
        rows = [{"task": t.task_id, "model": args.model or t.model,
                 "trials": args.trials or t.trials_default, "timeout_s": t.timeout_s}
                for t in tasks]
        total = sum(r["trials"] for r in rows)
        if args.json:
            print(json.dumps({"dry_run": True, "tasks": rows, "total_trials": total},
                             ensure_ascii=True, indent=2))
            return 0
        _print_table(rows, None)
        print(f"\n{len(rows)} tasks, {total} trials would run (nothing spawned)")
        return 0
    bin_cmd = ev.resolve_claude_bin()
    if bin_cmd is None:
        print("kokpit: `claude` not found on PATH (set KOKPIT_CLAUDE_BIN to override)",
              file=sys.stderr)
        return 2
    summary = ev.run_eval(tasks, eval_runs_dir(), bin_cmd,
                          trials=args.trials, model=args.model, on_trial=_trial_line)
    con = _connect()
    try:
        wh.load_eval_results(con, summary["eval_run_id"], summary["rows"])
    finally:
        con.close()
    self_logged = False
    if not (args.no_self_log or _env_off("KOKPIT_SELF_LOG")):
        self_logged = _log_trials(summary["rows"], summary["eval_run_id"])
    if args.json:
        print(json.dumps({**summary, "self_logged": self_logged},
                         ensure_ascii=True, indent=2))
        return 0
    print(f"run       {summary['eval_run_id']}")
    print(f"dir       {summary['run_dir']}")
    print(f"tasks     {summary['tasks']}, trials {summary['trials']}: "
          f"{summary['passed']} pass, {summary['failed']} fail, {summary['errors']} error")
    print(f"          pass_rate {summary['pass_rate']}  pass^k {summary['pass_k']}")
    cost = sum(row["cost_usd"] for row in summary["rows"] if row["cost_usd"] is not None)
    unpriced = sum(1 for row in summary["rows"] if row["cost_usd"] is None)
    print(f"          cost ${cost:.4f}" + ("+?" if unpriced else "")
          + " (recorded only; `kokpit report evals` for the trend)")
    return 0


def _trial_line(row: dict[str, Any]) -> None:
    """Per-trial progress on stderr; failures name their first broken assertion."""
    note = f" — {row['first_failure']}" if row["status"] != "pass" else ""
    print(f"{_sanitize(row['task_id'])}#{row['trial']}: {row['status']}{_sanitize(note)}",
          file=sys.stderr)


def _log_trials(rows: list[dict[str, Any]], eval_run_id: str) -> bool:
    """Every trial becomes one runlog record (``agent="kokpit-eval"``): the cockpit
    measures its own evals, and ``SELF_AGENTS`` keeps them out of the owner's rates.

    pass→ok, fail→fail, error→partial — ``partial`` because the trial did run and spend,
    it just produced nothing gradeable. A runlog that cannot be written is a warning:
    losing the note must not turn a finished sweep into a red one.
    """
    status_map = {"pass": "ok", "fail": "fail", "error": "partial"}
    try:
        for row in rows:
            rl.append_run(runlog_path(), rl.RunRecord(
                task=f"eval:{row['task_id']}#{row['trial']}",
                agent=rl.EVAL_AGENT,
                model=row["model"],
                status=status_map[row["status"]],
                duration_ms=row["duration_ms"],
                tokens_in=row["tokens_in"],
                tokens_out=row["tokens_out"],
                cache_read=row["cache_read"],
                cache_write=row["cache_write"],
                cost_usd=row["cost_usd"],
                error=row["first_failure"],
                meta={"eval_run_id": eval_run_id, "task_hash": row["task_hash"]},
            ))
    except OSError as e:
        print(f"eval koşu kayıtları yazılamadı: {e}", file=sys.stderr)
        return False
    return True


def _cmd_vacuum(args: argparse.Namespace) -> int:
    """Sweep the warehouse for rows whose session files are gone from disk.

    ``ingest`` prunes only under its *current* scan root; this reaches rows loaded from
    roots that are no longer scanned (a deleted demo tree, a moved ``KOKPIT_CLAUDE_DIR``).
    Not self-logged on purpose: maintenance of the warehouse is not a run of the owner's.
    """
    db = db_path()
    con = _connect()
    try:
        result = wh.vacuum(con, dry_run=args.dry_run)
    finally:
        con.close()
    if args.json:
        print(json.dumps({"db": str(db), **result}, ensure_ascii=True, indent=2))
        return 0
    for path in result["missing_files"]:  # stderr: the summary counts, these lines name
        print(f"{'silinecek' if args.dry_run else 'silindi'}: {_sanitize(path)}",
              file=sys.stderr)
    print(f"db        {db}")
    print(f"          {result['files_known']} files known, "
          f"{result['files_missing']} missing from disk")
    print(f"          {'would prune' if args.dry_run else 'pruned'}: "
          f"{result['events_pruned']} events, {result['watermarks_pruned']} watermarks")
    return 0


def _cmd_dashboard(args: argparse.Namespace) -> int:
    """Render the export document into one self-contained HTML page.

    Same read-only contract as ``export``: asks the warehouse, writes one file
    atomically, appends nothing to the runlog. The page needs no server and no
    network — data, styles and the tooltip script are baked in, so it opens as a
    plain file and keeps working offline.
    """
    con = _connect()
    try:
        document = rp.export_document(con, args.days)
    finally:
        con.close()
    page = db_page.render(document)
    path = Path(args.out) if args.out else dashboard_path()
    _write_atomic_text(path, page)
    rows = document["reports"]
    print(f"out       {path}")
    print(f"          {document['days']} days: "
          + ", ".join(f"{name} {len(r)}" for name, r in rows.items()) + " rows")
    print(f"          {path.stat().st_size:,} bytes, kokpit {document['kokpit_version']}")
    if args.open:
        import webbrowser
        webbrowser.open(path.resolve().as_uri())
    return 0


def _write_atomic_text(path: Path, text: str) -> None:
    """Same temp-file + ``os.replace`` dance as the export (see ``_write_atomic``):
    a half-written page must never replace the last good one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f"{path.name}.", suffix=".tmp")
    temp = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


# Control characters are stripped from every text cell: a project or task name is data, and
# data must not move the cursor, clear the screen or colour the output. Tab survives (it is
# whitespace, not an escape), DEL and everything below space become '?'.
_CONTROL_CHARS = {code: "?" for code in range(0x20) if code != 0x09}
_CONTROL_CHARS[0x7F] = "?"


def _sanitize(text: str) -> str:
    return text.translate(_CONTROL_CHARS)


def _text(value: Any) -> str:
    """Any drifted field → safe display text; None and missing become ''."""
    return _sanitize(str(value or ""))


def _parse_meta(items: list[str] | None) -> dict[str, str]:
    """``--meta KEY=VALUE`` pairs → RunRecord.meta. Values stay text; kokpit guesses no types.

    The same key twice is an error, not last-wins: silently keeping one of two values the
    caller asked to record is how a run gets logged with the wrong number in it.
    """
    meta: dict[str, str] = {}
    for item in items or []:
        key, sep, value = item.partition("=")
        key = key.strip()
        if not sep or not key:
            raise ValueError(f"--meta expects KEY=VALUE, got {item!r}")
        if key in meta:
            raise ValueError(f"--meta key given twice: {key!r} (one value per key)")
        meta[key] = value
    return meta


def _add_include_self(parser: argparse.ArgumentParser, help_text: str) -> None:
    """Every surface that reads the runlog hides kokpit's own rows behind the same flag."""
    parser.add_argument("--include-self", action="store_true", help=help_text)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="kokpit", description="Personal agentic engineering cockpit")
    sub = p.add_subparsers(dest="command", required=True)

    lg = sub.add_parser("log", help="append one run record")
    lg.add_argument("--task", required=True)
    lg.add_argument("--status", default="ok", choices=sorted(rl.VALID_STATUS))
    lg.add_argument("--agent", default="")
    lg.add_argument("--model", default="")
    lg.add_argument("--duration-ms", type=int, default=None)
    lg.add_argument("--tokens-in", type=int, default=0)
    lg.add_argument("--tokens-out", type=int, default=0)
    lg.add_argument("--cache-read", type=int, default=0)
    lg.add_argument("--cache-write", type=int, default=0)
    lg.add_argument("--cost", type=float, default=None)
    lg.add_argument("--intervention", action="store_true")
    lg.add_argument("--error", default="")
    lg.add_argument("--meta", action="append", metavar="KEY=VALUE", default=None,
                    help="extra field on this record, repeatable (values stay text)")
    lg.set_defaults(func=_cmd_log)

    rn = sub.add_parser("runs", help="list runs, newest first")
    rn.add_argument("--since", default=None, help="e.g. 7d, 24h, 90m")
    _add_include_self(rn, "also list kokpit's own ingest records (hidden by default)")
    rn.add_argument("--json", action="store_true")
    rn.set_defaults(func=_cmd_runs)

    sm = sub.add_parser("summary", help="aggregate stats over runs")
    sm.add_argument("--since", default=None)
    _add_include_self(sm, "count kokpit's own ingest records too (excluded by default)")
    sm.add_argument("--json", action="store_true")
    sm.set_defaults(func=_cmd_summary)

    ig = sub.add_parser("ingest", help="load runlog + Claude Code sessions into the warehouse")
    ig.add_argument("--claude-dir", default=None,
                    help="session root (default: KOKPIT_CLAUDE_DIR or ~/.claude/projects)")
    ig.add_argument("--no-self-log", action="store_true",
                    help="do not append this ingest to kokpit's own runlog "
                         "(KOKPIT_SELF_LOG=0 makes it permanent)")
    ig.add_argument("--json", action="store_true")
    ig.set_defaults(func=_cmd_ingest)

    rp_ = sub.add_parser("report", help="aggregates over the warehouse")
    rp_.add_argument("what", choices=sorted(_REPORTS))
    rp_.add_argument("--days", type=int, default=None,
                     help="window in whole UTC days, today included (daily: 14, others: 30)")
    _add_include_self(rp_, "count kokpit's own ingest records too (`report runs` only)")
    rp_.add_argument("--json", action="store_true")
    rp_.set_defaults(func=_cmd_report)

    ex = sub.add_parser("export", help="write every report into one JSON document")
    ex.add_argument("--out", default=None,
                    help="target file (default: $KOKPIT_HOME/export.json; '-' writes stdout)")
    ex.add_argument("--days", type=int, default=rp.EXPORT_DEFAULT_DAYS,
                    help="one window for every report, in whole UTC days, today included "
                         f"(default: {rp.EXPORT_DEFAULT_DAYS}; `report daily` on its own uses 14)")
    ex.add_argument("--pretty", action="store_true",
                    help="indent the JSON for reading (default: compact, single line)")
    ex.set_defaults(func=_cmd_export)

    dsh = sub.add_parser("dashboard",
                         help="render the reports into one self-contained HTML page")
    dsh.add_argument("--out", default=None,
                     help="target file (default: $KOKPIT_HOME/dashboard.html)")
    dsh.add_argument("--days", type=int, default=rp.EXPORT_DEFAULT_DAYS,
                     help="one window for every panel, in whole UTC days, today included "
                          f"(default: {rp.EXPORT_DEFAULT_DAYS})")
    dsh.add_argument("--open", action="store_true",
                     help="open the page in the default browser after writing")
    dsh.set_defaults(func=_cmd_dashboard)

    ev_ = sub.add_parser("eval", help="run the golden set through `claude -p` and grade it")
    evsub = ev_.add_subparsers(dest="eval_command", required=True)
    evr = evsub.add_parser("run", help="run tasks; every trial is graded and warehoused")
    evr.add_argument("--task", action="append", metavar="ID",
                     help="run only this task (repeatable)")
    evr.add_argument("--trials", type=int, default=None,
                     help="trials per task (default: per-task meta, else "
                          f"{ev.DEFAULT_TRIALS}; keep it fixed — runs with different "
                          "k are not comparable)")
    evr.add_argument("--model", default=None,
                     help="override every task's pinned model for this run")
    evr.add_argument("--tasks-dir", default=None,
                     help="golden set root (default: KOKPIT_EVALS_DIR or ./evals/tasks)")
    evr.add_argument("--dry-run", action="store_true",
                     help="list what would run; spawn nothing")
    evr.add_argument("--no-self-log", action="store_true",
                     help="do not append trial records to kokpit's runlog")
    evr.add_argument("--json", action="store_true")
    evr.set_defaults(func=_cmd_eval_run)
    evl = evsub.add_parser("list", help="list discovered golden-set tasks")
    evl.add_argument("--tasks-dir", default=None,
                     help="golden set root (default: KOKPIT_EVALS_DIR or ./evals/tasks)")
    evl.add_argument("--json", action="store_true")
    evl.set_defaults(func=_cmd_eval_list)

    va = sub.add_parser("vacuum", help="prune rows whose session files are gone from disk")
    va.add_argument("--dry-run", action="store_true", help="report only, delete nothing")
    va.add_argument("--json", action="store_true")
    va.set_defaults(func=_cmd_vacuum)

    return p


def _use_utf8_output() -> None:
    """Print UTF-8 whatever the console claims to be.

    Project names, models and task texts come from data, so the output is not ASCII —
    and on Windows a redirected/piped stdout is cp1252, where one Turkish letter is a
    UnicodeEncodeError mid-report. UTF-8 with ``backslashreplace`` keeps the process
    alive and the text legible even if the terminal cannot render every glyph. Streams
    that cannot be reconfigured (a plain object in a test, an already detached stream)
    are left as they are.
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError, OSError):
            pass


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    _use_utf8_output()
    try:
        return args.func(args)
    except BrokenPipeError:
        return 0  # `kokpit ... | head` kesintisi hata değildir
    except duckdb.Error as e:
        print(f"kokpit: database error: {' '.join(str(e).split())} -- is another kokpit or DB "
              "process holding the lock, or is the db file stale? close the other process, or "
              "delete the db file (~/.kokpit/kokpit.duckdb, or $KOKPIT_HOME) and re-ingest",
              file=sys.stderr)
        return 2
    except (ValueError, OSError) as e:
        print(f"kokpit: error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
