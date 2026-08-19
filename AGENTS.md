# AGENTS.md — kokpit

Personal agentic engineering cockpit: reads what other tools already write to disk
(Claude Code session JSONL, its own runlog), unifies it in DuckDB, reports cost and
intervention. Docs are Turkish; code, identifiers and commit messages stay English.

## Module map (`src/kokpit/`)

| Module | Owns |
|---|---|
| `paths.py` | Every path resolution. `KOKPIT_HOME` (writes), `KOKPIT_CLAUDE_DIR` (read-only source). Nothing else builds paths. |
| `runlog.py` | `RunRecord` dataclass, append-only JSONL, `parse_since`, `summarize`. Kokpit's own write surface. |
| `claude_sessions.py` | Defensive Claude Code JSONL parser. Owns `EVENT_FIELDS` — the 13-field contract everything downstream depends on. |
| `warehouse.py` | DuckDB schema (`raw_claude_events`, `fact_runs`, `ingest_files`), incremental ingest, watermarks. |
| `pricing.py` | `PRICES_USD_PER_MTOK` table + `estimate_cost`. Approximate by design, hand-edited, no network. |
| `reports.py` | `daily` / `models` / `projects` / `runs_overview` / `evals_overview`, plus `export_document` (the first four over one window). Aggregate in SQL, price in Python, return JSON-safe dicts. |
| `evals.py` | Eval runner v0: golden-set discovery/validation, `EVAL_RESULT_FIELDS` contract, deterministic graders, one `claude -p` subprocess per trial (see SPEC's sanctioned exception). |
| `cli.py` | argparse wiring + text table rendering only. No business logic lives here. |

Tests mirror modules one-to-one in `tests/`; synthetic session fixtures live in
`tests/fixtures/claude_projects/` (never real user data in the repo).

## Commands

```bash
pip install -e ".[dev]"          # editable install + pytest
python -m pytest -q              # 211 tests, must be green before anything is "done"

# synthetic ~/.claude/projects tree when there is no real data (stdlib only, deterministic):
python scripts/demo_data.py --out /tmp/kokpit-demo/projects --days 14 --seed 42

# end-to-end smoke against fixtures, isolated from real data:
export KOKPIT_HOME=/tmp/kokpit-smoke
export KOKPIT_CLAUDE_DIR=tests/fixtures/claude_projects
kokpit ingest                    # 3 files seen, 3 loaded, 8 events, 2 parse errors
kokpit ingest                    # 3 files seen, 0 loaded, 3 unchanged  (idempotence)
kokpit report daily
kokpit report models --json
kokpit export --out -             # every report in one JSON document (dashboard feed)
kokpit vacuum --dry-run           # what would be pruned; nothing is deleted

# eval smoke without the real binary (the test suite runs trials the same way):
# point KOKPIT_CLAUDE_BIN at the recorded fake, as a JSON argv list:
#   KOKPIT_CLAUDE_BIN='["C:/Python313/python.exe", "tests/fake_claude.py"]'
kokpit eval run --dry-run         # discovery + counts, spawns nothing
kokpit eval run --trials 1        # fake trials, graded and warehoused
kokpit report evals
```

Always export `KOKPIT_HOME` before running the CLI in a sandbox: the default writes to
`~/.kokpit`.

## Hard rules

1. **Dependencies: Python stdlib + duckdb.** `pytest` is the only dev extra. No network
   calls anywhere, at runtime or in tests. The one sanctioned exception (see SPEC):
   `kokpit eval run` spawns `claude -p` subprocesses at runtime. Tests still never do —
   they run the recorded fake (`tests/fake_claude.py`) via `KOKPIT_CLAUDE_BIN`.
2. **Every feature lands with tests.** Prefer test-first. Assertions derive expected
   values from the parser, not from hand-copied constants.
3. **Defensive parsing.** Source data may drift. Count errors, never raise: malformed
   lines, wrong types, missing files are all counters, not exceptions.
4. **Never materialize a TIMESTAMPTZ into Python.** duckdb's Python client needs `pytz`
   for that and we do not ship it. Select `ts::VARCHAR`, `strftime(ts, ...)` or
   `epoch(ts)` instead. This is a real crash, not a style preference.
5. **Recorded and estimated cost never mix.** `costUSD` is only accepted when it is a
   real number. Unknown model means unpriced and flagged (`+?`), never a fabricated zero.
6. **Read-only toward sources.** Everything kokpit writes lives under `KOKPIT_HOME` by
   default: `runlog.jsonl`, `kokpit.duckdb`, `export.json` (`kokpit export --out` may
   send that one elsewhere; atomic, never appends to the runlog), and eval trial
   artifacts under `evals/runs/` — transcripts can carry real data, so they never land
   in the repo. The golden set (`evals/tasks/`) is read-only to the runner.
7. **Schema follows the contract.** Warehouse DDL is derived from `EVENT_FIELDS`; adding
   a parser field without a declared type must fail loudly at import, not silently drop.
8. **Windows-first paths, OS-agnostic code.** `pathlib` everywhere. CLI output is UTF-8:
   `main()` reconfigures stdout/stderr with `errors="backslashreplace"` because the owner's
   console may be cp1252 and project/model/task names come from data. `--json` stays pure
   ASCII (`ensure_ascii=True`), so a redirected report survives any code page.

## Process discipline

- `FEATURES.json` is the work queue: pick the next `failing` feature, implement, flip to
  `passing` only when `python -m pytest -q` is green.
- `PROGRESS.md` gets 2-4 lines per slice: what landed, the design decision behind it, and
  what the next slice must know. Write the trap you just discovered — that is the point.
- One slice, one commit. Do not touch the owner's machine or vault; sandbox only.
