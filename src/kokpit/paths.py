"""Central path resolution. Everything Kokpit writes lives under KOKPIT_HOME."""
from __future__ import annotations

import os
from pathlib import Path


def kokpit_home() -> Path:
    """Kokpit's own data directory (runlog, duckdb). Created on demand.

    An *empty* KOKPIT_HOME means "unset", not "the current directory": a shell that
    exports the variable without a value must not scatter kokpit's files into cwd.
    """
    home = Path(os.environ.get("KOKPIT_HOME") or Path.home() / ".kokpit")
    home.mkdir(parents=True, exist_ok=True)
    return home


def runlog_path() -> Path:
    return kokpit_home() / "runlog.jsonl"


def db_path() -> Path:
    return kokpit_home() / "kokpit.duckdb"


def claude_projects_dir() -> Path:
    """Where Claude Code stores session JSONL files. Read-only source.

    Empty means unset here too, otherwise ``KOKPIT_CLAUDE_DIR=`` would silently scan cwd.
    """
    return Path(os.environ.get("KOKPIT_CLAUDE_DIR") or Path.home() / ".claude" / "projects")
