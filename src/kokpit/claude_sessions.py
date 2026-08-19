"""Claude Code session JSONL parser. Read-only, schema-drift tolerant.

Claude Code writes one JSONL file per session under ``~/.claude/projects/<encoded-dir>/``.
That file layout is the stable surface Kokpit binds to; the *entry schema* is not
guaranteed, so every field here is optional and every failure is counted instead of
raised. One event is produced per entry that carries a token-usage dict; entries
without usage (user turns, summaries, system/hook records) are skipped silently.
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Keys an event dict always carries (stable contract for the M3 warehouse loader).
EVENT_FIELDS = (
    "event_id",
    "session_id",
    "ts",
    "model",
    "role",
    "entry_type",
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "cost_usd",
    "is_sidechain",
    "cwd",
)


def scan_projects_dir(root: Path) -> list[Path]:
    """All ``*.jsonl`` session files under root, recursive, sorted by full path.

    Missing/unreadable root (or a root that is a file) → empty list, never raises.
    """
    try:
        if not root.is_dir():
            return []
        return sorted((p for p in root.rglob("*.jsonl") if p.is_file()), key=str)
    except OSError:
        return []


def project_name_from_path(file_path: Path, root: Path) -> str:
    """Encoded project dir name: the first path component of file_path under root.

    Returns "" when the file is not under root, or sits directly in root (no
    project dir to name).
    """
    try:
        rel = _resolve(file_path).relative_to(_resolve(root))
    except (ValueError, OSError):
        return ""
    return rel.parts[0] if len(rel.parts) > 1 else ""


def iter_session_events(file_path: Path) -> tuple[list[dict], int]:
    """Parse one session file → (events, error_count).

    Errors are lines that are not a JSON object, plus entries whose extraction
    blows up on unexpected types. Blank lines and usage-less entries are neither
    events nor errors. A missing file is ([], 0); any other OS-level read failure
    counts as one error. Never raises.
    """
    events: list[dict] = []
    errors = 0
    try:
        with file_path.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    errors += 1
                    continue
                if not isinstance(entry, dict):
                    errors += 1  # valid JSON, but not an entry object
                    continue
                try:
                    event = _event_from_entry(entry, line, file_path)
                except (AttributeError, KeyError, TypeError, ValueError):
                    errors += 1
                    continue
                if event is not None:
                    events.append(event)
    except FileNotFoundError:
        return [], 0
    except OSError:
        return events, errors + 1
    return events, errors


def _event_from_entry(entry: dict, raw_line: str, file_path: Path) -> dict | None:
    """One entry → event dict, or None when the entry carries no usage dict."""
    usage = _usage_dict(entry)
    if usage is None:
        return None
    message = entry.get("message")
    message = message if isinstance(message, dict) else {}
    return {
        "event_id": _as_str(entry.get("uuid")) or _line_hash(raw_line),
        "session_id": _as_str(entry.get("sessionId")) or file_path.stem,
        "ts": _normalize_ts(entry.get("timestamp")),
        "model": _as_str(message.get("model")) or _as_str(entry.get("model")),
        "role": _as_str(message.get("role")) or _as_str(entry.get("role")),
        "entry_type": _as_str(entry.get("type")),
        "input_tokens": _as_int(usage.get("input_tokens")),
        "output_tokens": _as_int(usage.get("output_tokens")),
        "cache_read_tokens": _as_int(usage.get("cache_read_input_tokens")),
        "cache_write_tokens": _as_int(usage.get("cache_creation_input_tokens")),
        "cost_usd": _as_cost(entry.get("costUSD")),
        "is_sidechain": bool(entry.get("isSidechain", False)),
        "cwd": _as_str(entry.get("cwd")),
    }


def _usage_dict(entry: dict) -> dict | None:
    """Usage lives at message.usage (current) or at the top level (legacy/headless)."""
    message = entry.get("message")
    if isinstance(message, dict) and isinstance(message.get("usage"), dict):
        return message["usage"]
    if isinstance(entry.get("usage"), dict):
        return entry["usage"]
    return None


def _resolve(path: Path) -> Path:
    """Absolute, symlink-free form so relative vs absolute inputs still compare."""
    return path.resolve()


def _line_hash(raw_line: str) -> str:
    """Deterministic fallback id for entries without a uuid ('ln-' marks it synthetic)."""
    return "ln-" + hashlib.sha256(raw_line.encode("utf-8", "replace")).hexdigest()[:16]


def _normalize_ts(value: Any) -> str:
    """ISO-8601 → UTC ISO string. Naive stamps are assumed UTC; unparseable text is kept."""
    if not isinstance(value, str) or not value.strip():
        return ""
    raw = value.strip()
    text = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return raw
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _as_int(value: Any) -> int:
    """Token counts arrive as int, occasionally as numeric str; anything else → 0.

    JSON has no NaN, but ``json`` accepts the ``NaN``/``Infinity`` literals anyway, and
    ``int(inf)`` raises ``OverflowError`` — which this module promises never to do. A
    non-finite count is junk, so it counts as 0.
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


def _as_cost(value: Any) -> float | None:
    """costUSD only when the source recorded a real, finite number; anything else is unknown.

    ``NaN``/``Infinity`` would poison every sum downstream and render as ``$nan`` (and as
    invalid strict JSON), so they are unknown cost, not recorded cost.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        cost = float(value)
    except OverflowError:  # an int too large for a float is not a price
        return None
    return cost if math.isfinite(cost) else None


def _as_str(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""
