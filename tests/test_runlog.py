import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from kokpit import runlog as rl


def _rec(**kw):
    base = dict(task="t", status="ok")
    base.update(kw)
    return rl.RunRecord(**base)


def test_append_and_read_roundtrip(tmp_path: Path):
    p = tmp_path / "runlog.jsonl"
    rid = rl.append_run(p, _rec(task="deneme", cost_usd=0.5, tokens_in=100))
    rows, skipped = rl.read_runs(p)
    assert skipped == 0 and len(rows) == 1
    assert rows[0]["run_id"] == rid
    assert rows[0]["task"] == "deneme"
    assert rows[0]["cost_usd"] == 0.5


def test_invalid_status_rejected():
    with pytest.raises(ValueError):
        _rec(status="basarili")


def test_empty_task_rejected():
    with pytest.raises(ValueError):
        rl.RunRecord(task="")


def test_malformed_lines_skipped_not_fatal(tmp_path: Path):
    p = tmp_path / "runlog.jsonl"
    rl.append_run(p, _rec())
    with p.open("a", encoding="utf-8") as f:
        f.write("{bozuk json\n\n{\"ts\": 42}\n")
    rl.append_run(p, _rec())
    rows, skipped = rl.read_runs(p)
    assert len(rows) == 2
    assert skipped == 2  # bozuk json + ts tipi bozuk; boş satır sayılmaz


def test_since_filter(tmp_path: Path):
    p = tmp_path / "runlog.jsonl"
    old = _rec()
    old.ts = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
    rl.append_run(p, old)
    rl.append_run(p, _rec())
    rows, _ = rl.read_runs(p, since=datetime.now(timezone.utc) - timedelta(days=7))
    assert len(rows) == 1


def test_parse_since():
    now = datetime(2026, 8, 19, 12, 0, tzinfo=timezone.utc)
    assert rl.parse_since("7d", now) == now - timedelta(days=7)
    assert rl.parse_since("24h", now) == now - timedelta(hours=24)
    assert rl.parse_since("90m", now) == now - timedelta(minutes=90)
    with pytest.raises(ValueError):
        rl.parse_since("yarin")


def test_summarize_rates_and_costs(tmp_path: Path):
    rows = [
        json.loads(json.dumps({"status": "ok", "cost_usd": 1.0, "intervention": False,
                               "tokens_in": 10, "tokens_out": 5, "cache_read": 100, "cache_write": 0})),
        {"status": "fail", "cost_usd": 0.5, "intervention": True,
         "tokens_in": 1, "tokens_out": 1, "cache_read": 0, "cache_write": 2},
        {"status": "ok", "cost_usd": None, "intervention": False,
         "tokens_in": 0, "tokens_out": 0, "cache_read": 0, "cache_write": 0},
    ]
    s = rl.summarize(rows)
    assert s["runs"] == 3 and s["ok"] == 2
    assert s["success_rate"] == pytest.approx(0.667, abs=1e-3)
    assert s["intervention_rate"] == pytest.approx(0.333, abs=1e-3)
    assert s["total_cost_usd"] == 1.5
    assert s["cost_per_ok_run"] == 0.75
    assert s["tokens_in"] == 11 and s["cache_read"] == 100


def test_summarize_empty():
    s = rl.summarize([])
    assert s["runs"] == 0 and s["success_rate"] is None
