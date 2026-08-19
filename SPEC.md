# Kokpit — Personal Agentic Engineering Cockpit

## Philosophy

**Aggregation, not implementation.** Kokpit is a thin layer that reads data other tools
already emit (Claude Code session JSONL, headless `--output-format json` results, custom
automation logs), unifies it in DuckDB, and answers: *what did my agents do, at what cost,
with how much intervention?* It never wraps or replaces a harness.

Design rules (from the owner's system principles):
1. Bind only to **documented, stable surfaces**: JSONL files on disk, CLI JSON outputs.
   Never internal APIs of Claude Code/Codex/Hermes.
2. Local-first, free-first: Python stdlib + DuckDB. No services, no accounts.
3. Read-only towards sources. Kokpit's only writes: its own runlog + its own DuckDB file.
4. Windows-first paths (the owner's machine), but OS-agnostic code.
5. Every feature lands with tests. `pytest -q` green is the definition of done.

## v0.1 — runlog (M1)

- `kokpit log` — append one run record (JSONL) for any automation/agent run:
  `run_id, ts, task, agent, model, status(ok|fail|partial), duration_ms,
  tokens_in, tokens_out, cache_read, cache_write, cost_usd, intervention(bool),
  error, meta(dict)`.
- Default runlog path: `~/.kokpit/runlog.jsonl` (override: `KOKPIT_HOME` env).
- `kokpit runs --since 7d [--json]` — list runs (newest first).
- `kokpit summary --since 7d` — count, success rate, intervention rate,
  total cost, cost per completed task.
- Malformed lines are skipped and counted, never crash.

## v0.2 — Claude Code ingest + warehouse (M2-M4)

- **M2 parser**: read Claude Code project session files
  (`~/.claude/projects/**/*.jsonl`). Defensive: schema drift tolerated; extract
  per-entry: session_id, project_dir, ts, model, usage tokens
  (input/output/cache_read/cache_creation), costUSD when present, message role/type.
  Unknown fields ignored; parser failures counted per file, never fatal.
  Fixtures: synthetic sample files in `tests/fixtures/` (never real data in repo).
- **M3 warehouse** (DuckDB, file `~/.kokpit/kokpit.duckdb`):
  - `raw_claude_events` (one row per JSONL entry with usage), `fact_runs` (from runlog).
  - Incremental load: per-file watermark table `ingest_files(path, mtime_ns, size,
    entries, errors, loaded_at)`; reload only new/changed files; idempotent
    (delete+reinsert per file transaction).
- **M4 reports**:
  - `kokpit ingest` — scan+load runlog & Claude sessions (paths configurable via
    `KOKPIT_CLAUDE_DIR`, default `~/.claude/projects`).
  - `kokpit report daily [--days 14]`, `kokpit report runs` — per-day: events, tokens by class
    (incl. cache share), est. cost.
  - `kokpit report models [--since 30d]` — per-model aggregates.
  - `kokpit report projects [--since 30d]` — per-project-dir aggregates.
  - `--json` on every report (machine-readable; future dashboard feeds on this).
- Cost estimation: costUSD used when present in data; otherwise estimated from a
  **pricing table in `pricing.py`** (editable; ships with clearly-marked
  approximate Aug-2026 prices and an `UNKNOWN` fallback that reports tokens only).
  Reports must label estimated vs recorded cost.

## Explicit non-goals (v0.x)

- No dashboard UI (v0.3, built together in the morning — dataviz rules apply).
- No Codex/Hermes parsers yet (roadmap: docs/mimari.md). RunRecord.meta stays in JSONL, not warehoused.
- No eval runner (separate milestone later).
- No writes to any external system; no network calls at all.

## Morning acceptance check (owner, on Windows)

1. `pip install -e .` inside the repo → `kokpit --help` works.
2. `kokpit ingest` against real `~/.claude/projects` → nonzero events, zero crashes.
3. `kokpit report daily` numbers roughly reconcile with `npx ccusage daily`
   (cache-token cost dominance expected; see docs/kurulum-windows.md §5).
