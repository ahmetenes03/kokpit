"""Kokpit CLI. Subcommands: log, runs, summary (M1); ingest, report (M2-M4)."""
from __future__ import annotations

import argparse
import json
import sys

from . import runlog as rl
from .paths import runlog_path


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
    )
    run_id = rl.append_run(runlog_path(), rec)
    print(run_id)
    return 0


def _cmd_runs(args: argparse.Namespace) -> int:
    since = rl.parse_since(args.since) if args.since else None
    rows, skipped = rl.read_runs(runlog_path(), since=since)
    rows = rows[::-1]  # newest first
    if args.json:
        print(json.dumps({"runs": rows, "skipped_malformed": skipped}, ensure_ascii=False, indent=2))
        return 0
    if not rows:
        print("(no runs)" + (f"  [skipped malformed: {skipped}]" if skipped else ""))
        return 0
    for r in rows:
        cost = f"${r['cost_usd']:.4f}" if isinstance(r.get("cost_usd"), (int, float)) else "-"
        flag = " [I]" if r.get("intervention") else ""
        print(f"{r.get('ts','?')[:19]}  {r.get('status','?'):7}  {cost:>9}  "
              f"{r.get('agent','')or'-':12}  {r.get('task','')[:60]}{flag}")
    if skipped:
        print(f"[skipped malformed lines: {skipped}]", file=sys.stderr)
    return 0


def _cmd_summary(args: argparse.Namespace) -> int:
    since = rl.parse_since(args.since) if args.since else None
    rows, skipped = rl.read_runs(runlog_path(), since=since)
    s = rl.summarize(rows)
    s["skipped_malformed"] = skipped
    if args.json:
        print(json.dumps(s, ensure_ascii=False, indent=2))
    else:
        for k, v in s.items():
            print(f"{k:20} {v}")
    return 0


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
    lg.set_defaults(func=_cmd_log)

    rn = sub.add_parser("runs", help="list runs, newest first")
    rn.add_argument("--since", default=None, help="e.g. 7d, 24h, 90m")
    rn.add_argument("--json", action="store_true")
    rn.set_defaults(func=_cmd_runs)

    sm = sub.add_parser("summary", help="aggregate stats over runs")
    sm.add_argument("--since", default=None)
    sm.add_argument("--json", action="store_true")
    sm.set_defaults(func=_cmd_summary)

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (ValueError, OSError) as e:
        print(f"kokpit: error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
