"""Central path resolution. Everything Kokpit writes lives under KOKPIT_HOME."""
from __future__ import annotations

import os
from pathlib import Path


# File ``scripts/demo_data.py`` drops at the root of every tree it writes. The name is
# duplicated there on purpose: the generator imports nothing from kokpit so that it runs
# from a fresh checkout (a test pins the two spellings together).
DEMO_MARKER_NAME = "KOKPIT-DEMO.txt"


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


def export_path() -> Path:
    """Default target of ``kokpit export``; ``--out`` sends the document anywhere else.

    Under KOKPIT_HOME like everything else kokpit writes, so a dashboard has one directory
    to watch and a `rm -rf $KOKPIT_HOME` still removes every file kokpit ever created.
    """
    return kokpit_home() / "export.json"


def dashboard_path() -> Path:
    """Default target of ``kokpit dashboard``; ``--out`` sends the page anywhere else."""
    return kokpit_home() / "dashboard.html"


def evals_tasks_dir() -> Path:
    """Golden set root the eval runner reads. ``KOKPIT_EVALS_DIR`` or ``./evals/tasks``.

    Relative to the *current directory* by design: the golden set is versioned in the
    repo, so ``kokpit eval`` is normally run from a checkout. Point ``KOKPIT_EVALS_DIR``
    somewhere else (a vault directory, another repo) to keep private cases out of git.
    """
    return Path(os.environ.get("KOKPIT_EVALS_DIR") or Path("evals") / "tasks")


def eval_runs_dir() -> Path:
    """Where eval trial artifacts land: under KOKPIT_HOME like every other kokpit write.

    Transcripts can carry real data, so they belong next to the runlog and the
    warehouse, not inside the repo where a ``git add -A`` would publish them.
    """
    return kokpit_home() / "evals" / "runs"


def claude_projects_dir() -> Path:
    """Where Claude Code stores session JSONL files. Read-only source.

    Empty means unset here too, otherwise ``KOKPIT_CLAUDE_DIR=`` would silently scan cwd.
    """
    return Path(os.environ.get("KOKPIT_CLAUDE_DIR") or Path.home() / ".claude" / "projects")


def demo_marker(root: Path) -> Path | None:
    """The demo marker covering ``root``: the file itself, or one in an ancestor.

    Finding one means the session files about to be read are synthetic, so a caller can
    warn before they land in a warehouse that also holds real data — demo rows are pruned
    only while the demo tree is still the scan root, so they outlive the experiment.
    A marker *below* root is not searched: the scan root is what names the tree.
    """
    try:
        base = Path(root).expanduser().resolve()
    except (OSError, RuntimeError):  # unresolvable path (no home dir, symlink loop)
        base = Path(root).absolute()
    for directory in (base, *base.parents):
        marker = directory / DEMO_MARKER_NAME
        try:
            if marker.is_file():
                return marker
        except OSError:  # pragma: no cover - unreadable directory on the way up
            return None
    return None
