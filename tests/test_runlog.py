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


def test_summarize_survives_drifted_token_types():
    """Regresyon: list/str/dict token degerlerinde int() cagrisi ozeti cokertiyordu."""
    rows = [
        {"status": "ok", "tokens_in": [1, 2], "tokens_out": "abc", "cache_read": {"a": 1},
         "cache_write": None},
        {"status": "ok", "tokens_in": "250", "tokens_out": 5.9, "cache_read": True,
         "cache_write": 7},
    ]
    s = rl.summarize(rows)
    assert s["runs"] == 2
    assert s["tokens_in"] == 250        # "250" sayilir, [1, 2] sayilmaz
    assert s["tokens_out"] == 5          # 5.9 kirpilir, "abc" 0
    assert s["cache_read"] == 0          # True bir sayim degildir
    assert s["cache_write"] == 7


def test_summarize_counts_only_real_numbers_as_cost():
    """Regresyon: True maliyet olarak 1.0 sayiliyordu; metin maliyet ise 'bilinmiyor'dur."""
    rows = [{"status": "ok", "cost_usd": 0.25},
            {"status": "ok", "cost_usd": True},
            {"status": "ok", "cost_usd": "0.50"}]
    s = rl.summarize(rows)
    assert s["total_cost_usd"] == 0.25 and s["runs_with_cost"] == 1


def test_summarize_ignores_non_finite_cost():
    """NaN/sonsuz maliyet bir sayi degildir: toplami $nan yapmaz, bilinmeyen kalir."""
    rows = [{"status": "ok", "cost_usd": 0.25},
            {"status": "ok", "cost_usd": float("nan")},
            {"status": "ok", "cost_usd": float("inf")},
            {"status": "ok", "cost_usd": 10 ** 400}]  # float'a sigmayan int
    s = rl.summarize(rows)
    assert s["total_cost_usd"] == 0.25 and s["runs_with_cost"] == 1
    assert s["cost_per_ok_run"] == 0.0625


def test_as_cost_and_as_count_rules():
    assert rl.as_cost(0.5) == 0.5 and rl.as_cost(2) == 2.0
    assert [rl.as_cost(v) for v in (True, "0.5", None, float("nan"), float("-inf"))] == [None] * 5
    assert [rl.as_count(v) for v in (7, 7.9, "7", " 7 ")] == [7, 7, 7, 7]
    assert [rl.as_count(v) for v in (True, None, "x", [1], float("nan"))] == [0] * 5


def test_parse_since_rejects_empty_and_absurd_windows():
    """Regresyon: '0d' sessizce simdi'yi veriyordu, buyuk sayilar OverflowError firlatiyordu."""
    now = datetime(2026, 8, 19, 12, 0, tzinfo=timezone.utc)
    # son deger: Arap-Hint rakami, isdigit() True ama int() icin gecerli degil
    for bozuk in ("0d", "0h", "-1d", "7 d", "d", "", "9999999999999d", "99999999d", "٢d",
                  "9" * 5000 + "d"):  # int() 4300 haneden sonra kendisi ValueError atar
        with pytest.raises(ValueError):
            rl.parse_since(bozuk, now)
    assert rl.parse_since("1d", now) == now - timedelta(days=1)
    with pytest.raises(ValueError) as hata:  # hata satiri kullanicinin girdisini kirpar
        rl.parse_since("9" * 5000 + "d", now)
    assert len(str(hata.value)) < 120
