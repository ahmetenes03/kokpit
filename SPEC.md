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

## v0.3 — export, maintenance, eval runner (M6)

- `kokpit export` — every report in one atomically-written JSON document over one shared
  window: the dashboard feed.
- **Schema migration on connect**: missing contract columns are ADDed in place; when
  `raw_claude_events` gained one, watermarks reset so the next ingest backfills. Type
  drift fails loudly. **`kokpit vacuum`**: prune rows whose source files are gone from
  disk, whatever scan root loaded them (the deleted-demo-tree broom). `--dry-run` reports
  without deleting.
- **Eval runner v0** (`kokpit eval run|list`, `kokpit report evals`; design:
  docs/eval-tasarim-taslagi.md): golden-set tasks under `evals/tasks/` — `task.md` +
  `meta.json` (pinned model, allowed_tools default empty, limits) +
  `expected/assertions.json` (JSON, not the draft's YAML: stdlib rule). Each trial is one
  `claude -p --output-format json` subprocess in its own scratch cwd, prompt over stdin,
  output decoded UTF-8. Graders are deterministic (`exit_code`, `contains`,
  `not_contains`, `regex`); `pass`/`fail`/`error` never fold together. Per-trial rows
  land in `fact_eval_results` (DDL derived from `EVAL_RESULT_FIELDS`, like the session
  contract) and in the runlog as `agent="kokpit-eval"` — hidden from the owner's rates
  exactly like `agent="kokpit"` (`SELF_AGENTS`). Trial artifacts go to
  `$KOKPIT_HOME/evals/runs/<ts>/`, never into the repo. Reports carry `pass_rate`
  (exploration) and `pass^k` (reliability) with `k` visible, and recorded-only cost.

### The one sanctioned exception to "never calls a model"

The philosophy above says Kokpit wraps no harness and calls no model. `kokpit eval run`
is the single, explicit exception: it spawns `claude -p` subprocesses — a documented CLI
surface, so the "documented, stable surfaces only" rule still holds — and thereby reaches
the network *through that subprocess*. The exception's scope is exactly that command: no
other command spawns anything, and the test suite never does (trials in tests run a
recorded fake selected via `KOKPIT_CLAUDE_BIN`).

## v0.3 addendum — dashboard

- `kokpit dashboard` renders the export document into one self-contained HTML page:
  inline SVG built in Python (testable geometry), data/styles/tooltip script baked in,
  zero external requests. Read-only and atomic like `export`; honesty markers travel
  unchanged from the reports; every data-sourced string is HTML-escaped. Dataviz rules
  applied (single-hue marks, hairline grid, table-view twin per chart, hover layer,
  light/dark from the validated palette).

## Explicit non-goals (v0.x)

- No Codex/Hermes parsers yet (roadmap: docs/mimari.md). RunRecord.meta stays in JSONL, not warehoused.
- Eval v0 cuts on purpose: no LLM-as-judge, no trajectory replay, no multi-turn sessions,
  no parallel trials, no CI wiring, no `json_schema` assertion type
  (docs/eval-tasarim-taslagi.md §1 lists them all).
- No writes to any external system; no network calls at all — except through the
  sanctioned `kokpit eval` subprocess above.

## Morning acceptance check (owner, on Windows)

1. `pip install -e .` inside the repo → `kokpit --help` works.
2. `kokpit ingest` against real `~/.claude/projects` → nonzero events, zero crashes.
3. `kokpit report daily` numbers roughly reconcile with `npx ccusage daily`
   (cache-token cost dominance expected; see docs/kurulum-windows.md §5).
