"""Eval runner v0: run golden-set tasks through ``claude -p``, grade the outcome.

This module is the one deliberate exception to "kokpit never calls a model": each trial
spawns one ``claude -p --output-format json`` subprocess (a documented CLI surface — the
binding rule holds even here). Everything else stays true to the house rules: sources
are read-only, tests never spawn the real binary (``KOKPIT_CLAUDE_BIN`` points them at a
recorded fake), parsing is defensive, and recorded cost (``total_cost_usd`` from the CLI
output) is never mixed with anything estimated.

Design (docs/eval-tasarim-taslagi.md): a *task* is one directory under ``evals/tasks/``
holding ``task.md`` (the prompt), ``meta.json`` (provenance, pinned model, limits) and
``expected/assertions.json`` (deterministic graders: ``exit_code``, ``contains``,
``not_contains``, ``regex`` — JSON instead of the draft's YAML because a YAML parser is
not stdlib). A *trial* is one subprocess run of that prompt in its own scratch cwd. A
trial is ``pass`` only when every assertion holds; ``fail`` means a grader said no, and
``error`` means the harness broke (timeout, no JSON, ``is_error``) — the three are never
folded together, or an outage would read as "the model got worse".

Outcome fields follow the ``EVAL_RESULT_FIELDS`` contract, exactly like the session
parser's ``EVENT_FIELDS``: the warehouse derives ``fact_eval_results`` from it, so the
two cannot drift apart silently.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import kokpit_version
from .runlog import as_cost, as_count

# One trial → one dict with exactly these keys, in this order. The warehouse DDL for
# ``fact_eval_results`` is derived from this tuple (see ``warehouse._EVAL_COLUMN_TYPES``).
EVAL_RESULT_FIELDS: tuple[str, ...] = (
    "eval_run_id", "ts", "task_id", "trial", "status", "model", "harness_version",
    "duration_ms", "tokens_in", "tokens_out", "cache_read", "cache_write",
    "cost_usd", "num_turns", "session_id",
    "assertions_total", "assertions_failed", "first_failure",
    "transcript_path", "task_hash",
)

STATUSES = ("pass", "fail", "error")

DEFAULT_TRIALS = 3
DEFAULT_TIMEOUT_S = 120.0

_ASSERTION_TYPES = frozenset({"contains", "not_contains", "regex"})
_REGEX_FLAGS = {"M": re.MULTILINE, "I": re.IGNORECASE, "S": re.DOTALL}


@dataclass
class EvalTask:
    """One validated golden-set case. Invalid directories never become one of these."""
    task_id: str
    directory: Path
    prompt: str
    model: str
    allowed_tools: tuple[str, ...]
    timeout_s: float
    trials_default: int
    exit_code: int | None            # None: not asserted
    assertions: list[dict[str, Any]] = field(default_factory=list)
    task_hash: str = ""

    def assertion_count(self) -> int:
        """How many graders one trial faces (the exit-code check counts as one)."""
        return len(self.assertions) + (1 if self.exit_code is not None else 0)


def discover_tasks(tasks_dir: Path) -> tuple[list[EvalTask], list[dict[str, str]]]:
    """Scan the golden set. Returns ``(valid_tasks, invalid)`` — a broken case is a
    counted, named entry in ``invalid``, never a crash and never a silently skipped dir.

    Validation is strict *on purpose*, unlike the session parser: a mistyped assertion
    would grade real money spent on ``claude -p`` against the wrong ruler, so a case
    that cannot be validated does not run at all.
    """
    tasks: list[EvalTask] = []
    invalid: list[dict[str, str]] = []
    try:
        entries = sorted(p for p in Path(tasks_dir).iterdir() if p.is_dir())
    except OSError:
        return [], []
    for directory in entries:
        try:
            tasks.append(_load_task(directory))
        except ValueError as e:
            invalid.append({"task_id": directory.name, "reason": str(e)})
    return tasks, invalid


def _load_task(directory: Path) -> EvalTask:
    prompt_file = directory / "task.md"
    assertions_file = directory / "expected" / "assertions.json"
    meta_file = directory / "meta.json"
    if not prompt_file.is_file():
        raise ValueError("task.md yok")
    if not assertions_file.is_file():
        raise ValueError("expected/assertions.json yok")
    prompt = prompt_file.read_text(encoding="utf-8")
    meta = _read_json(meta_file, "meta.json") if meta_file.is_file() else {}
    expected = _read_json(assertions_file, "expected/assertions.json")
    model = meta.get("model")
    if not isinstance(model, str) or not model.strip():
        raise ValueError("meta.json: model sabitlenmeli (alias sürüklenmesi skoru kaydırır)")
    limits = meta.get("limits") if isinstance(meta.get("limits"), dict) else {}
    return EvalTask(
        task_id=directory.name,
        directory=directory,
        prompt=prompt,
        model=model.strip(),
        allowed_tools=_allowed_tools(meta),
        timeout_s=_positive_number(limits.get("timeout_s"), DEFAULT_TIMEOUT_S, "timeout_s"),
        trials_default=int(_positive_number(
            limits.get("trials_default"), DEFAULT_TRIALS, "trials_default")),
        exit_code=_exit_code(expected),
        assertions=_validate_assertions(expected),
        task_hash=task_hash(prompt, assertions_file.read_text(encoding="utf-8")),
    )


def _read_json(path: Path, label: str) -> dict[str, Any]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError) as e:
        raise ValueError(f"{label}: okunamadı ({e})") from None
    if not isinstance(doc, dict):
        raise ValueError(f"{label}: JSON nesnesi değil")
    return doc


def _allowed_tools(meta: dict[str, Any]) -> tuple[str, ...]:
    tools = meta.get("allowed_tools", [])
    if not isinstance(tools, list) or not all(isinstance(t, str) and t.strip() for t in tools):
        raise ValueError("meta.json: allowed_tools bir metin listesi olmalı (varsayılan: boş)")
    return tuple(t.strip() for t in tools)


def _positive_number(value: Any, default: float, label: str) -> float:
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not value > 0:
        raise ValueError(f"meta.json: limits.{label} pozitif bir sayı olmalı")
    return float(value)


def _exit_code(expected: dict[str, Any]) -> int | None:
    code = expected.get("exit_code")
    if code is None:
        return None
    if isinstance(code, bool) or not isinstance(code, int):
        raise ValueError("assertions.json: exit_code tam sayı olmalı")
    return code


def _validate_assertions(expected: dict[str, Any]) -> list[dict[str, Any]]:
    raw = expected.get("assertions", [])
    if not isinstance(raw, list):
        raise ValueError("assertions.json: assertions bir liste olmalı")
    if not raw and expected.get("exit_code") is None:
        raise ValueError("assertions.json: hiç assertion yok — ölçmeyen görev koşulmaz")
    checks: list[dict[str, Any]] = []
    for i, item in enumerate(raw):
        where = f"assertions[{i}]"
        if not isinstance(item, dict):
            raise ValueError(f"assertions.json: {where} bir nesne olmalı")
        kind = item.get("type")
        if kind not in _ASSERTION_TYPES:
            raise ValueError(
                f"assertions.json: {where}.type bilinmiyor: {kind!r} "
                f"(v0 tipleri: {', '.join(sorted(_ASSERTION_TYPES))})")
        value = item.get("value")
        if not isinstance(value, str) or value == "":
            raise ValueError(f"assertions.json: {where}.value boş olmayan metin olmalı")
        flags = item.get("flags", [])
        if not isinstance(flags, list) or not set(flags) <= set(_REGEX_FLAGS):
            raise ValueError(
                f"assertions.json: {where}.flags yalnız {sorted(_REGEX_FLAGS)} içerebilir")
        if kind == "regex":
            try:
                re.compile(value)
            except re.error as e:
                raise ValueError(f"assertions.json: {where} regex derlenemedi ({e})") from None
        checks.append({"type": kind, "value": value, "flags": list(flags)})
    return checks


def task_hash(prompt: str, assertions_text: str) -> str:
    """Content hash of what defines the case: prompt + graders, newline-normalized.

    Stored on every result row, because comparing today's score against rows produced by
    a *different* task text is the silent-config-drift failure mode. CRLF is folded to LF
    first so the same case hashes the same on every checkout.
    """
    payload = _normalize(prompt) + "\x00" + _normalize(assertions_text)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def _normalize(text: str) -> str:
    """CRLF/CR → LF on both sides of every comparison: a Windows checkout must not turn
    a correct answer into a failed ``contains``."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def grade(result_text: str, returncode: int, task: EvalTask) -> dict[str, Any]:
    """Run every grader; ``pass`` only when all of them hold. Deterministic and cheap."""
    checks: list[dict[str, Any]] = []
    if task.exit_code is not None:
        checks.append({"desc": f"exit_code == {task.exit_code}",
                       "ok": returncode == task.exit_code})
    text = _normalize(result_text)
    for spec in task.assertions:
        checks.append({"desc": f"{spec['type']} {spec['value']!r}",
                       "ok": _check(text, spec)})
    failed = [c for c in checks if not c["ok"]]
    return {
        "status": "pass" if not failed else "fail",
        "assertions_total": len(checks),
        "assertions_failed": len(failed),
        "first_failure": failed[0]["desc"] if failed else "",
        "checks": checks,
    }


def _check(text: str, spec: dict[str, Any]) -> bool:
    value = _normalize(spec["value"])
    if spec["type"] == "contains":
        return value in text
    if spec["type"] == "not_contains":
        return value not in text
    flags = 0
    for name in spec["flags"]:
        flags |= _REGEX_FLAGS[name]
    return re.search(spec["value"], text, flags) is not None


def resolve_claude_bin() -> list[str] | None:
    """The command that runs one trial, as an argv list; None when nothing is found.

    ``KOKPIT_CLAUDE_BIN`` overrides the PATH lookup — either a plain executable path or
    a JSON array (``["C:\\\\py\\\\python.exe", "fake.py"]``). The array form exists so
    tests can point trials at a recorded fake without a shell in between; it is also the
    only way to keep AGENTS.md rule 1 ("no network, in tests either") true for this
    module. ``shell=False`` everywhere: the prompt goes over stdin, never a command line.
    """
    raw = os.environ.get("KOKPIT_CLAUDE_BIN", "").strip()
    if raw.startswith("["):
        try:
            cmd = json.loads(raw)
        except json.JSONDecodeError as e:
            raise ValueError(f"KOKPIT_CLAUDE_BIN JSON listesi çözülemedi: {e}") from None
        if not (isinstance(cmd, list) and cmd and all(isinstance(c, str) for c in cmd)):
            raise ValueError("KOKPIT_CLAUDE_BIN listesi boş olmayan metinlerden oluşmalı")
        return [_absolutize(item) for item in cmd]
    if raw:
        return [_absolutize(raw)]
    found = shutil.which("claude")
    return [found] if found else None


def _absolutize(item: str) -> str:
    """Pin a relative path in the command to *this* cwd, before any trial runs.

    Each trial executes in its own scratch cwd, where ``tests/fake_claude.py`` names
    nothing — a relative path that worked at resolve time would silently break in the
    trial. Only items that exist as files here are touched; flags and PATH-resolved
    names (``claude``) pass through unchanged.
    """
    path = Path(item)
    try:
        if not path.is_absolute() and path.is_file():
            return str(path.resolve())
    except OSError:  # pragma: no cover - unstatable name; treat as a plain argument
        pass
    return item


def harness_version(bin_cmd: list[str]) -> str:
    """First line of ``claude --version``, or ``'unknown'`` — best effort, never fatal."""
    try:
        proc = subprocess.run(bin_cmd + ["--version"], capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError, ValueError):
        return "unknown"
    line = proc.stdout.decode("utf-8", errors="replace").strip().splitlines()
    return line[0].strip() if line else "unknown"


def run_eval(
    tasks: list[EvalTask],
    runs_dir: Path,
    bin_cmd: list[str],
    trials: int | None = None,
    model: str | None = None,
    on_trial: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Run every task ``k`` times, grade each trial, write artifacts, return the rows.

    Sequential and slow on purpose (v0): one subprocess at a time, each in its own
    scratch cwd under the run directory — trials must not see each other's files, the
    repo, or the vault. A trial that breaks becomes an ``error`` row; the sweep goes on.
    ``trials``/``model`` override every task's defaults for this run (the row records
    what actually ran). ``on_trial`` hears each finished row, so the CLI can narrate.
    """
    run_id, run_dir = _new_run_dir(Path(runs_dir))
    version = harness_version(bin_cmd)
    rows: list[dict[str, Any]] = []
    for task in tasks:
        k = trials if trials is not None else task.trials_default
        for trial_no in range(1, k + 1):
            row = _run_trial(task, trial_no, run_id, run_dir, bin_cmd, version, model)
            rows.append(row)
            if on_trial is not None:
                on_trial(row)
    manifest = {
        "eval_run_id": run_id,
        "created": datetime.now(timezone.utc).isoformat(),
        "kokpit_version": kokpit_version(),
        "harness_version": version,
        "model_override": model,
        "trials_override": trials,
        "tasks": [{"task_id": t.task_id, "model": model or t.model, "task_hash": t.task_hash}
                  for t in tasks],
    }
    (run_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    return {"eval_run_id": run_id, "run_dir": str(run_dir), "rows": rows,
            **summarize_rows(rows)}


def summarize_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The two honest numbers (and their parts) over one run's rows.

    ``pass_rate`` = passed trials / all trials (exploration); ``pass_k`` = tasks whose
    *every* trial passed / tasks (reliability). Small k means a wide error bar: 3/3 green
    still only bounds the true rate at ≈0.37 with 95% confidence — the report says the k
    it used, so two runs are never compared across different k without noticing.
    """
    per_task: dict[str, list[str]] = {}
    for row in rows:
        per_task.setdefault(row["task_id"], []).append(row["status"])
    trials = len(rows)
    passed = sum(1 for row in rows if row["status"] == "pass")
    all_pass = sum(1 for statuses in per_task.values() if all(s == "pass" for s in statuses))
    return {
        "tasks": len(per_task),
        "trials": trials,
        "passed": passed,
        "failed": sum(1 for row in rows if row["status"] == "fail"),
        "errors": sum(1 for row in rows if row["status"] == "error"),
        "pass_rate": round(passed / trials, 3) if trials else None,
        "pass_k": round(all_pass / len(per_task), 3) if per_task else None,
    }


def _new_run_dir(runs_dir: Path) -> tuple[str, Path]:
    """Timestamped run id that is also the directory name; collisions get a suffix."""
    base = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
    for attempt in range(1, 1000):
        run_id = base if attempt == 1 else f"{base}-{attempt}"
        run_dir = runs_dir / run_id
        try:
            run_dir.mkdir(parents=True)
        except FileExistsError:
            continue
        return run_id, run_dir
    raise ValueError(f"koşu dizini açılamadı: {runs_dir} altında {base} hep dolu")


def _run_trial(
    task: EvalTask,
    trial_no: int,
    run_id: str,
    run_dir: Path,
    bin_cmd: list[str],
    version: str,
    model_override: str | None,
) -> dict[str, Any]:
    trial_dir = run_dir / task.task_id / f"trial-{trial_no}"
    cwd = trial_dir / "cwd"
    cwd.mkdir(parents=True, exist_ok=True)
    files_dir = task.directory / "files"
    if files_dir.is_dir():  # task inputs are copied in; the golden set itself stays read-only
        shutil.copytree(files_dir, cwd, dirs_exist_ok=True)
    model = model_override or task.model
    command = list(bin_cmd) + ["-p", "--output-format", "json", "--model", model]
    if task.allowed_tools:
        command += ["--allowedTools", ",".join(task.allowed_tools)]
    ts = datetime.now(timezone.utc).isoformat()
    started = time.perf_counter()
    outcome = _spawn(command, task.prompt, cwd, task.timeout_s)
    duration_ms = round((time.perf_counter() - started) * 1000)

    (trial_dir / "stdout.txt").write_text(outcome["stdout"], encoding="utf-8")
    if outcome["stderr"]:
        (trial_dir / "stderr.txt").write_text(outcome["stderr"], encoding="utf-8")
    result = _parse_result(outcome["stdout"])
    if result is not None:
        (trial_dir / "result.json").write_text(
            json.dumps(result, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")

    graded = _judge(outcome, result, task)
    (trial_dir / "grade.json").write_text(
        json.dumps(graded, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")

    usage = result.get("usage") if result and isinstance(result.get("usage"), dict) else {}
    return {
        "eval_run_id": run_id,
        "ts": ts,
        "task_id": task.task_id,
        "trial": trial_no,
        "status": graded["status"],
        "model": model,
        "harness_version": version,
        "duration_ms": duration_ms,
        "tokens_in": as_count(usage.get("input_tokens")),
        "tokens_out": as_count(usage.get("output_tokens")),
        "cache_read": as_count(usage.get("cache_read_input_tokens")),
        "cache_write": as_count(usage.get("cache_creation_input_tokens")),
        "cost_usd": as_cost(result.get("total_cost_usd")) if result else None,
        "num_turns": as_count(result.get("num_turns")) if result else 0,
        "session_id": _text(result.get("session_id")) if result else "",
        "assertions_total": graded["assertions_total"],
        "assertions_failed": graded["assertions_failed"],
        "first_failure": graded["first_failure"],
        "transcript_path": str(trial_dir),
        "task_hash": task.task_hash,
    }


def _spawn(command: list[str], prompt: str, cwd: Path, timeout_s: float) -> dict[str, Any]:
    """One subprocess, stdin-fed, UTF-8-decoded whatever the console page is.

    The prompt travels over stdin (Windows argv quoting/length is a minefield) and the
    output is decoded as UTF-8 explicitly, because a cp1252 decode would corrupt the
    text and grade a right answer wrong. Timeouts and spawn failures land in ``error``
    (see ``_judge``), never as exceptions out of the sweep.
    """
    try:
        proc = subprocess.run(
            command, input=prompt.encode("utf-8"), capture_output=True,
            cwd=str(cwd), timeout=timeout_s,
        )
    except subprocess.TimeoutExpired:
        return {"stdout": "", "stderr": "", "returncode": None, "error": "timeout"}
    except OSError as e:
        return {"stdout": "", "stderr": "", "returncode": None, "error": f"spawn: {e}"}
    return {
        "stdout": proc.stdout.decode("utf-8", errors="replace"),
        "stderr": proc.stderr.decode("utf-8", errors="replace"),
        "returncode": proc.returncode,
        "error": None,
    }


def _parse_result(stdout: str) -> dict[str, Any] | None:
    """``claude -p --output-format json`` stdout → dict, or None. Defensive, like every
    parser here: a drifted or truncated document is a counted condition, not a crash."""
    try:
        doc = json.loads(stdout)
    except (json.JSONDecodeError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def _judge(outcome: dict[str, Any], result: dict[str, Any] | None,
           task: EvalTask) -> dict[str, Any]:
    """Separate harness breakage from graded failure — the distinction is non-negotiable.

    ``error``: the trial never produced something gradeable (timeout, spawn failure, no
    JSON, or the CLI itself said ``is_error``). Everything else is graded and comes back
    ``pass`` or ``fail``. Folding these together would let an outage read as a model
    regression, which is exactly the false alarm an eval exists to prevent.
    """
    if outcome["error"] is not None:
        return _error_grade(outcome["error"])
    if result is None:
        return _error_grade("no-json: stdout is not a JSON document")
    if result.get("is_error"):
        return _error_grade("claude-error: is_error=true in the CLI output")
    text = result.get("result")
    return grade(text if isinstance(text, str) else "", outcome["returncode"], task)


def _error_grade(reason: str) -> dict[str, Any]:
    return {"status": "error", "assertions_total": 0, "assertions_failed": 0,
            "first_failure": reason, "checks": []}


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""
