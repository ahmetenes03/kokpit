#!/usr/bin/env python3
"""Synthetic ``~/.claude/projects`` tree, so kokpit can be tried before real data exists.

Writes fake Claude Code session files — obviously fake project dirs
(``-c-projeler-ornek-*``), uuid-named session files, entries spread over the last N whole
UTC days — so ``kokpit ingest`` and every report have something realistic to chew on:

* assistant entries carry a usage dict (input 3-80, output 50-2000, cache_read 1k-80k,
  cache_write 0-3k): cache-heavy, the way real Claude Code traffic is;
* the model mix is opus/sonnet/haiku plus one model missing from ``pricing.py``, planted
  in every tree, so the reports show their ``+?`` marker instead of a fabricated zero;
* one legacy entry keeps its usage at the top level and records ``costUSD``, so recorded
  and estimated cost both appear (and must not be mixed);
* user turns carry no usage, some assistant entries are sidechains, and ~2% of the lines
  are malformed (at least one per tree) — the parser has to count those, never raise;
* a ``KOKPIT-DEMO.txt`` marker sits at the tree root, so ``kokpit ingest`` can warn when
  fake sessions are about to land in the warehouse that holds the real ones.

Deterministic: the same ``--seed`` writes byte-identical files within the same UTC hour
(timestamps are anchored to the top of the current hour). Pass ``now=`` to :func:`generate`
to pin the anchor exactly. The printed event count is exact, not a guess: it is what
``kokpit ingest`` reports back as ``events_loaded``.

Stdlib only and standalone on purpose — it imports nothing from ``kokpit``, so it runs
from a fresh checkout, before ``pip install -e .``:

    python scripts/demo_data.py --out /tmp/kokpit-demo/projects --days 14 --seed 42
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

DEFAULT_OUT = Path("kokpit-demo") / "projects"
DEFAULT_DAYS = 14
DEFAULT_SEED = 42

# Marker file at the tree root; ``kokpit.paths.DEMO_MARKER_NAME`` is the reader's copy of
# this name (a test pins the two together — this script imports nothing from kokpit).
DEMO_MARKER_NAME = "KOKPIT-DEMO.txt"
DEMO_MARKER_TEXT = (
    "Bu klasördeki oturum dosyaları scripts/demo_data.py tarafından üretilmiş SAHTE\n"
    "Claude Code kayıtlarıdır; gerçek veri değildir.\n"
    "\n"
    "Yutmadan önce KOKPIT_HOME'u ayrı bir klasöre ayarla: demo olayları gerçek ambara\n"
    "girerse orada kalır (budama yalnızca tarama köküne göre çalışır, kök değişince\n"
    "eski satırlar silinmez). kokpit ingest bu dosyayı görürse uyarır; bilerek\n"
    "yapıyorsan KOKPIT_ALLOW_DEMO=1 ile susturabilirsin.\n"
)

# Encoded project dir → the cwd it stands for. Fake on purpose ("ornek" = sample), and
# Windows-first with one POSIX tree so both path shapes end up in the warehouse.
PROJECTS: tuple[tuple[str, str], ...] = (
    ("-c-projeler-ornek-web-app", "C:\\projeler\\ornek-web-app"),
    ("-c-projeler-ornek-veri-boru", "C:\\projeler\\ornek-veri-boru"),
    ("-c-projeler-ornek-gece-rutini", "C:\\projeler\\ornek-gece-rutini"),
    ("-home-ornek-projeler-deneme", "/home/ornek/projeler/deneme"),
)

# Model mix. The last name is absent from pricing.py on purpose: a report must say "+?"
# (part of this bill could not be priced) instead of pretending the traffic was free.
UNPRICED_MODEL = "ornek-model-9"
MODEL_WEIGHTS: tuple[tuple[str, int], ...] = (
    ("claude-opus-5", 30),
    ("claude-sonnet-4-5", 45),
    ("claude-haiku-4-5", 22),
    (UNPRICED_MODEL, 3),
)

PROJECT_COUNT = (3, len(PROJECTS))
SESSIONS_PER_PROJECT = (2, 5)
ENTRIES_PER_SESSION = (6, 40)
GAP_SECONDS = (5, 240)          # wall-clock distance between two entries of one session

# The first session of a tree carries two planted entries, so that no seed can draw a
# tree without them: the legacy shape (top-level usage + recorded costUSD) and one entry
# on the unpriced model (so every models report really does show its "+?" marker).
LEGACY_ENTRY_INDEX = 1
UNPRICED_ENTRY_INDEX = 2

# Token counts per assistant turn (inclusive bounds), cache-heavy the way real traffic is.
INPUT_TOKENS = (3, 80)
OUTPUT_TOKENS = (50, 2_000)
CACHE_READ_TOKENS = (1_000, 80_000)
CACHE_WRITE_TOKENS = (1, 3_000)  # or zero, see NO_CACHE_WRITE_SHARE

RECENT_TAIL_SECONDS = 3000      # how close to "now" the one guaranteed-fresh session ends
USER_TURN_SHARE = 0.25          # entries with no usage dict at all
SIDECHAIN_SHARE = 0.08
MALFORMED_SHARE = 0.02
BLANK_LINE_SHARE = 0.03         # neither event nor error, per the parser's contract
NO_CACHE_WRITE_SHARE = 0.4      # most turns read the cache without writing it
CLIENT_VERSION = "2.0.14"       # a field kokpit ignores; drift tolerance is the point

PROMPTS = (
    "örnek istek: gece raporunu derle",
    "örnek istek: şu klasördeki testleri çalıştır",
    "örnek istek: bu fonksiyonu sadeleştir ve testini yaz",
    "örnek istek: değişiklikleri özetle",
    "örnek istek: hatayı bul, düzeltme önerme",
)


def generate(
    out_dir: Path | str,
    days: int = DEFAULT_DAYS,
    seed: int = DEFAULT_SEED,
    now: datetime | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Write the demo tree under ``out_dir``; returns exact counts for what was written.

    The window matches what the reports ask for — whole UTC days, today included — so
    ``demo_data.py --days N`` followed by ``kokpit report daily --days N`` shows every
    generated event, and one session always ends within today so today has a row.
    The marker file goes down before the sessions do: an interrupted tree is still a demo
    tree and must still be recognizable as one. A target that already holds session files
    is refused unless ``force`` — see :func:`_checked_out_dir`; with ``force`` the files of
    an earlier run with the same seed are overwritten, not appended to.
    """
    days = _window_days(days)
    out_dir = _checked_out_dir(Path(out_dir), force)
    rng = random.Random(seed)
    anchor = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).replace(
        minute=0, second=0, microsecond=0)
    window_start = _window_start(anchor, days)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / DEMO_MARKER_NAME).write_text(DEMO_MARKER_TEXT, encoding="utf-8", newline="\n")
    summary: dict[str, Any] = {
        "out": str(out_dir),
        "projects": 0,
        "files": 0,
        "events": 0,
        "malformed_lines": 0,
        "days": days,
        "seed": seed,
        "window_start": window_start.strftime("%Y-%m-%d"),
        "window_end": anchor.strftime("%Y-%m-%d"),
    }
    plan = _session_plan(rng)
    summary["projects"] = len({project for project, _ in plan})
    for slot, (project, cwd) in enumerate(plan):
        project_dir = out_dir / project
        project_dir.mkdir(parents=True, exist_ok=True)
        session_id = _uuid(rng)
        lines, events, malformed = _session_lines(
            rng, session_id, cwd, window_start, anchor, slot, len(plan))
        (project_dir / f"{session_id}.jsonl").write_text(
            "".join(line + "\n" for line in lines), encoding="utf-8", newline="\n")
        summary["files"] += 1
        summary["events"] += events
        summary["malformed_lines"] += malformed
    return summary


def _session_plan(rng: random.Random) -> list[tuple[str, str]]:
    """Which project each session belongs to, shuffled so projects interleave in time.

    The plan is drawn before any file is written because a session's place in the window
    depends on how many sessions there are in total (see ``_session_start``).
    """
    plan: list[tuple[str, str]] = []
    for project, cwd in PROJECTS[:rng.randint(*PROJECT_COUNT)]:
        plan.extend([(project, cwd)] * rng.randint(*SESSIONS_PER_PROJECT))
    rng.shuffle(plan)
    return plan


def _session_lines(
    rng: random.Random,
    session_id: str,
    cwd: str,
    window_start: datetime,
    anchor: datetime,
    slot: int,
    slots: int,
) -> tuple[list[str], int, int]:
    """One session file's lines, plus how many are events and how many are malformed.

    Offsets are drawn first and squeezed to fit the window, then the session is placed:
    no entry lands in the future, and none falls out of the reporting window. The first
    session of the tree (``slot == 0``) is the deliberately awkward one — it carries the
    legacy top-level-usage entry, an entry on the unpriced model and a malformed line, so
    every tree exercises recorded cost, the ``+?`` marker and the parser's error counter
    no matter which seed drew it (the shortest session still has six entries, so both
    planted indexes always exist).
    """
    special = slot == 0
    count = rng.randint(*ENTRIES_PER_SESSION)
    offsets = _offsets(rng, count, (anchor - window_start).total_seconds())
    start = _session_start(rng, window_start, anchor, offsets[-1], slot, slots,
                           recent=slot == slots - 1)
    lines: list[str] = []
    events = malformed = 0
    parent: str | None = None
    for index, offset in enumerate(offsets):
        moment = start + timedelta(seconds=offset)
        unlucky = rng.random() < MALFORMED_SHARE
        if unlucky or (special and index == LEGACY_ENTRY_INDEX):
            lines.append(_malformed_line(rng, _stamp(moment)))
            malformed += 1
        if rng.random() < BLANK_LINE_SHARE:
            lines.append("")
        user_turn = rng.random() < USER_TURN_SHARE
        planted = special and index in (LEGACY_ENTRY_INDEX, UNPRICED_ENTRY_INDEX)
        # A session opens with a user turn; a planted index is always an assistant turn,
        # so no seed can produce a tree without a recorded cost or an unpriced model.
        if index == 0 or (user_turn and not planted):
            entry = _user_entry(rng, session_id, cwd, moment, parent)
        else:
            entry = _assistant_entry(
                rng, session_id, cwd, moment, parent,
                legacy=special and index == LEGACY_ENTRY_INDEX,
                model=UNPRICED_MODEL if special and index == UNPRICED_ENTRY_INDEX else None)
            events += 1
        parent = entry["uuid"]
        lines.append(json.dumps(entry, ensure_ascii=False))
    lines.append(json.dumps(_summary_entry(session_id, parent), ensure_ascii=False))
    return lines, events, malformed


def _offsets(rng: random.Random, count: int, span_seconds: float) -> list[float]:
    """Cumulative second offsets of one session, compressed if they outgrow the window."""
    if span_seconds <= 0:  # degenerate window (--days 1 within the first hour of a day)
        return [0.0] * count
    offsets: list[float] = []
    running = 0.0
    for _ in range(count):
        offsets.append(running)
        running += rng.randint(*GAP_SECONDS)
    if offsets[-1] > span_seconds:
        scale = span_seconds / offsets[-1]
        offsets = [offset * scale for offset in offsets]
    return offsets


def _session_start(
    rng: random.Random,
    window_start: datetime,
    anchor: datetime,
    duration: float,
    slot: int,
    slots: int,
    recent: bool,
) -> datetime:
    """Where a session begins: one stratum of the window each, newest one pinned to now.

    Placing every session uniformly clumps them — a dozen sessions over two weeks leave
    half the days empty and the daily report stops looking like a history. Each session
    gets its own slice of the window instead, and the last one ends within the final hour
    so ``report daily`` always has a row for today.

    The tail is clamped to the part of today that has actually elapsed: between 00:00 and
    01:00 UTC the anchor *is* midnight, and stepping back from it would land the newest
    event on yesterday — a tree with no row for today, and a test that fails once a day.
    In that first hour the tail is zero and the newest event sits exactly on 00:00.
    """
    room = max((anchor - window_start).total_seconds() - duration, 0.0)
    tail = min(RECENT_TAIL_SECONDS, (anchor - anchor.replace(hour=0)).total_seconds())
    offset = max(room - rng.uniform(0, tail), 0.0) if recent \
        else room * (slot + rng.random()) / slots
    return window_start + timedelta(seconds=offset)


def _user_entry(
    rng: random.Random, session_id: str, cwd: str, moment: datetime, parent: str | None
) -> dict[str, Any]:
    """A user turn: no usage dict, so the parser skips it silently (not an event, not an error)."""
    return {
        "type": "user",
        "uuid": _uuid(rng),
        "parentUuid": parent,
        "sessionId": session_id,
        "timestamp": _stamp(moment),
        "cwd": cwd,
        "version": CLIENT_VERSION,
        "message": {"role": "user", "content": rng.choice(PROMPTS)},
    }


def _assistant_entry(
    rng: random.Random,
    session_id: str,
    cwd: str,
    moment: datetime,
    parent: str | None,
    legacy: bool,
    model: str | None = None,
) -> dict[str, Any]:
    """An assistant turn with token usage; ``legacy`` writes the older top-level shape.

    ``model`` overrides the random draw for a planted entry. The draw still happens, so
    planting one entry does not shift the rest of the tree for a given seed.
    """
    drawn = rng.choices([name for name, _ in MODEL_WEIGHTS],
                        [weight for _, weight in MODEL_WEIGHTS])[0]
    model = model or drawn
    usage = _usage(rng)
    entry: dict[str, Any] = {
        "type": "assistant",
        "uuid": _uuid(rng),
        "parentUuid": parent,
        "sessionId": session_id,
        "timestamp": _stamp(moment),
        "cwd": cwd,
        "version": CLIENT_VERSION,
        "isSidechain": rng.random() < SIDECHAIN_SHARE,
    }
    if legacy:  # usage at the top level and a cost the source itself recorded
        entry["model"] = model
        entry["usage"] = usage
        entry["costUSD"] = round(rng.uniform(0.002, 0.05), 4)
    else:
        entry["message"] = {"role": "assistant", "model": model, "usage": usage}
    return entry


def _summary_entry(session_id: str, leaf: str | None) -> dict[str, Any]:
    return {"type": "summary", "summary": "örnek oturum özeti",
            "sessionId": session_id, "leafUuid": leaf}


def _usage(rng: random.Random) -> dict[str, int]:
    """Realistic mix: a tiny prompt delta, a long answer, a very large cache read."""
    return {
        "input_tokens": rng.randint(*INPUT_TOKENS),
        "output_tokens": rng.randint(*OUTPUT_TOKENS),
        "cache_read_input_tokens": rng.randint(*CACHE_READ_TOKENS),
        "cache_creation_input_tokens":
            0 if rng.random() < NO_CACHE_WRITE_SHARE else rng.randint(*CACHE_WRITE_TOKENS),
    }


def _malformed_line(rng: random.Random, stamp: str) -> str:
    """A line the parser must count as an error: cut short, not an object, not JSON."""
    kind = rng.randrange(3)
    if kind == 0:  # the writer was interrupted mid-line
        return f'{{"type":"assistant","uuid":"{_uuid(rng)}","timestamp":"{stamp}'
    if kind == 1:  # valid JSON, but not an entry object
        return "[1, 2, 3]"
    return "<<< ornek bozuk satir >>>"


def _uuid(rng: random.Random) -> str:
    """uuid4-shaped id drawn from the seeded rng — ``uuid.uuid4()`` would break determinism."""
    return str(uuid.UUID(int=rng.getrandbits(128), version=4))


def _stamp(moment: datetime) -> str:
    """Claude Code's shape: UTC ISO-8601 with milliseconds and a trailing 'Z'."""
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def _checked_out_dir(out_dir: Path, force: bool) -> Path:
    """Absolute output dir, refusing the three ways demo data can pollute real data.

    Kokpit is read-only toward its sources; a demo generator aimed at ``~/.claude`` — or
    at whatever ``KOKPIT_CLAUDE_DIR`` currently points to — would quietly mix fake
    sessions into real ones, and every later report would be a lie. A directory that
    already holds session files is refused too: merging two trees doubles counts that
    nothing downstream can separate again, so it takes ``--force``.
    """
    resolved = _absolute(out_dir)
    if any(part.lower() == ".claude" for part in resolved.parts):
        raise ValueError(f"refusing to write demo data into a real Claude Code tree: {resolved}")
    source_root = os.environ.get("KOKPIT_CLAUDE_DIR") or ""  # empty means unset, as in paths.py
    if source_root and _inside(resolved, _absolute(Path(source_root))):
        raise ValueError("refusing to write demo data into KOKPIT_CLAUDE_DIR "
                         f"(the session root kokpit reads): {resolved} "
                         "-- unset that variable first if it already points at a demo tree")
    existing = None if force else _first_session_file(resolved)
    if existing is not None:
        raise ValueError("refusing to merge demo data into a directory that already holds "
                         f"session files: {existing} (use --force to write anyway)")
    return resolved


def _absolute(path: Path) -> Path:
    try:
        return path.expanduser().resolve()
    except (OSError, RuntimeError):  # unresolvable path (no home dir, symlink loop)
        return path.absolute()


def _inside(path: Path, other: Path) -> bool:
    """Is ``path`` ``other`` itself or below it? (both already absolute)"""
    return path == other or other in path.parents


def _first_session_file(directory: Path) -> Path | None:
    """Lowest ``*.jsonl`` already under the target, or None. Unlistable target counts empty."""
    try:
        return min((p for p in directory.rglob("*.jsonl") if p.is_file()), key=str, default=None)
    except OSError:  # pragma: no cover - target replaced/unreadable mid-scan
        return None


def _window_start(anchor: datetime, days: int) -> datetime:
    """First instant of the window: midnight of the oldest UTC day it covers.

    A count so large that the window leaves the calendar is an error with a friendly line
    rather than an ``OverflowError`` traceback — the same rule as ``runlog.parse_since``.
    """
    try:
        return anchor.replace(hour=0) - timedelta(days=days - 1)
    except (OverflowError, ValueError):
        raise ValueError(f"--days window is out of range: {days}") from None


def _window_days(days: Any) -> int:
    """Window length in days, validated the way the reports validate theirs."""
    try:
        count = int(days)
    except (TypeError, ValueError):
        raise ValueError(f"--days must be a whole number, got {days!r}") from None
    if count < 1:
        raise ValueError(f"--days must be >= 1, got {count}")
    return count


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="demo_data.py",
        description="Generate a synthetic Claude Code session tree for trying kokpit out")
    p.add_argument("--out", default=str(DEFAULT_OUT),
                   help=f"where to write the tree (default: {DEFAULT_OUT})")
    p.add_argument("--days", type=int, default=DEFAULT_DAYS,
                   help=f"spread entries over this many whole UTC days (default: {DEFAULT_DAYS})")
    p.add_argument("--seed", type=int, default=DEFAULT_SEED,
                   help=f"same seed, same tree (default: {DEFAULT_SEED})")
    p.add_argument("--force", action="store_true",
                   help="write even if the target already holds session files (they merge)")
    return p


def _use_utf8_output() -> None:
    """Same reason as ``kokpit.cli``: the path we print may not be encodable in cp1252."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError, OSError):
            pass


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    _use_utf8_output()
    try:
        summary = generate(Path(args.out), days=args.days, seed=args.seed, force=args.force)
    except (ValueError, OSError) as e:
        print(f"demo_data: error: {e}", file=sys.stderr)
        return 2
    print(f"out       {summary['out']}")
    print(f"          {summary['projects']} projects, {summary['files']} session files, "
          f"{summary['events']} events, {summary['malformed_lines']} malformed lines")
    print(f"window    {summary['window_start']} .. {summary['window_end']} "
          f"({summary['days']} days, seed {summary['seed']})")
    # Both variables, always: KOKPIT_CLAUDE_DIR alone points the reader at the demo tree
    # while kokpit keeps writing into the real ~/.kokpit, and demo rows that land there
    # are never pruned again (pruning is scoped to the scan root).
    print("next      set BOTH, or these fake events end up in your real warehouse for good:")
    print("            KOKPIT_HOME       = a scratch dir (kokpit writes only here)")
    print(f"            KOKPIT_CLAUDE_DIR = {summary['out']}")
    print("          then run: kokpit ingest   (unset both again for your real data)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
