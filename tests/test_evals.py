"""Eval koşucusu: keşif/doğrulama, notlama, sahte `claude` ile uçtan uca koşu, ambar.

Hiçbir test gerçek `claude` çalıştırmaz: KOKPIT_CLAUDE_BIN, `fake_claude.py`'yi işaret
eder (AGENTS.md kural 1 — testlerde de ağ yok). Beklenen sayılar elle değil, koşucunun
kendi sözleşmesinden (EVAL_RESULT_FIELDS) türetilir.
"""
import json
import sys
from pathlib import Path

import duckdb
import pytest

from kokpit import evals as ev
from kokpit import runlog as rl
from kokpit import warehouse as wh
from kokpit import reports as rp

FAKE = Path(__file__).parent / "fake_claude.py"
FAKE_BIN = [sys.executable, str(FAKE)]


def _vaka(kok: Path, vaka_id: str, prompt: str = "FAKE:ECHO tamam",
          assertions: dict | None = None, meta: dict | None = None) -> Path:
    """Golden set'e tek vaka yaz; varsayılanlar geçerli ve 'pass' verecek şekildedir."""
    d = kok / vaka_id
    (d / "expected").mkdir(parents=True)
    (d / "task.md").write_text(prompt, encoding="utf-8")
    varsayilan_meta = {"model": "claude-sonnet-4-5",
                      "limits": {"timeout_s": 30, "trials_default": 2}}
    (d / "meta.json").write_text(
        json.dumps({**varsayilan_meta, **(meta or {})}), encoding="utf-8")
    varsayilan_assert = {"exit_code": 0,
                         "assertions": [{"type": "contains", "value": "tamam"}]}
    (d / "expected" / "assertions.json").write_text(
        json.dumps(assertions if assertions is not None else varsayilan_assert),
        encoding="utf-8")
    return d


# --- kesif ve dogrulama -------------------------------------------------------

def test_discovery_finds_valid_tasks_and_names_invalid_ones(tmp_path: Path):
    _vaka(tmp_path, "001-saglam")
    _vaka(tmp_path, "002-saglam")
    (tmp_path / "003-istemsiz").mkdir()  # task.md yok
    bozuk = _vaka(tmp_path, "004-bozuk-meta")
    (bozuk / "meta.json").write_text("{bozuk", encoding="utf-8")
    (tmp_path / "BENIOKU.md").write_text("dizin degil", encoding="utf-8")  # yok sayilir

    tasks, invalid = ev.discover_tasks(tmp_path)
    assert [t.task_id for t in tasks] == ["001-saglam", "002-saglam"]
    assert {b["task_id"] for b in invalid} == {"003-istemsiz", "004-bozuk-meta"}
    assert all(b["reason"] for b in invalid)  # sebepsiz gecersizlik yok


def test_missing_tasks_dir_is_empty_not_an_error(tmp_path: Path):
    assert ev.discover_tasks(tmp_path / "hic-yok") == ([], [])


@pytest.mark.parametrize("assertions, sebep", [
    ({"assertions": []}, "hiç assertion yok"),
    ({"assertions": [{"type": "yepyeni", "value": "x"}]}, "type bilinmiyor"),
    ({"assertions": [{"type": "contains", "value": ""}]}, "value"),
    ({"assertions": [{"type": "regex", "value": "(acik"}]}, "derlenemedi"),
    ({"assertions": [{"type": "contains", "value": "x", "flags": ["Z"]}]}, "flags"),
    ({"exit_code": "sifir", "assertions": [{"type": "contains", "value": "x"}]},
     "exit_code"),
])
def test_invalid_assertions_keep_the_task_out_of_the_run(tmp_path: Path,
                                                         assertions, sebep):
    """Yanlış cetvelle not vermek para yakar: doğrulanamayan vaka hiç koşulmaz."""
    _vaka(tmp_path, "001-supheli", assertions=assertions)
    tasks, invalid = ev.discover_tasks(tmp_path)
    assert tasks == []
    assert len(invalid) == 1 and sebep in invalid[0]["reason"]


def test_model_must_be_pinned(tmp_path: Path):
    d = _vaka(tmp_path, "001-modelsiz")
    (d / "meta.json").write_text("{}", encoding="utf-8")
    tasks, invalid = ev.discover_tasks(tmp_path)
    assert tasks == [] and "model" in invalid[0]["reason"]


def test_task_hash_ignores_line_endings_but_not_content(tmp_path: Path):
    unix = ev.task_hash("satir\niki", '{"a": 1}')
    windows = ev.task_hash("satir\r\niki", '{"a": 1}')
    degisik = ev.task_hash("satir\nuc", '{"a": 1}')
    assert unix == windows != degisik  # checkout bicimi skoru kaydirmamali


# --- notlama ------------------------------------------------------------------

def _gorev(**kw) -> ev.EvalTask:
    temel = dict(task_id="t", directory=Path("."), prompt="p", model="m",
                 allowed_tools=(), timeout_s=30.0, trials_default=2, exit_code=0)
    temel.update(kw)
    return ev.EvalTask(**temel)


def test_grade_passes_only_when_every_assertion_holds():
    gorev = _gorev(assertions=[
        {"type": "contains", "value": "2026", "flags": []},
        {"type": "not_contains", "value": "TODO", "flags": []},
        {"type": "regex", "value": "^rapor", "flags": ["M", "I"]},
    ])
    iyi = ev.grade("Rapor basligi\n2026 yili", 0, gorev)
    assert iyi["status"] == "pass" and iyi["assertions_failed"] == 0
    assert iyi["assertions_total"] == 4  # exit_code da bir notlayicidir

    kotu = ev.grade("Rapor TODO 2026", 0, gorev)
    assert kotu["status"] == "fail" and kotu["assertions_failed"] == 1
    assert "not_contains" in kotu["first_failure"]


def test_grade_normalizes_crlf_on_both_sides():
    gorev = _gorev(exit_code=None,
                   assertions=[{"type": "contains", "value": "bir\niki", "flags": []}])
    assert ev.grade("once bir\r\niki sonra", 0, gorev)["status"] == "pass"


def test_grade_first_failure_is_the_first_in_order():
    gorev = _gorev(assertions=[{"type": "contains", "value": "yok-boyle", "flags": []},
                               {"type": "contains", "value": "bu-da-yok", "flags": []}])
    sonuc = ev.grade("bambaska", 3, gorev)
    assert sonuc["first_failure"] == "exit_code == 0"  # exit_code once kontrol edilir
    assert sonuc["assertions_failed"] == 3


# --- claude cozumleme ---------------------------------------------------------

def test_resolve_claude_bin_env_forms(monkeypatch):
    monkeypatch.setenv("KOKPIT_CLAUDE_BIN", r"C:\bir\claude.cmd")
    assert ev.resolve_claude_bin() == [r"C:\bir\claude.cmd"]

    monkeypatch.setenv("KOKPIT_CLAUDE_BIN", json.dumps(FAKE_BIN))
    assert ev.resolve_claude_bin() == FAKE_BIN

    monkeypatch.setenv("KOKPIT_CLAUDE_BIN", "[bozuk json")
    with pytest.raises(ValueError, match="KOKPIT_CLAUDE_BIN"):
        ev.resolve_claude_bin()

    monkeypatch.setenv("KOKPIT_CLAUDE_BIN", "[]")
    with pytest.raises(ValueError):
        ev.resolve_claude_bin()

    monkeypatch.delenv("KOKPIT_CLAUDE_BIN")
    monkeypatch.setattr(ev.shutil, "which", lambda _ad: None)
    assert ev.resolve_claude_bin() is None


def test_resolve_pins_relative_paths_before_trials_change_cwd(tmp_path: Path,
                                                              monkeypatch):
    """Regresyon: göreli `tests/fake_claude.py` deneme cwd'sinde hiçbir şeyi adlandırmaz;
    duman testinde her deneme sessizce error'a düşmüştü. Çözüm: resolve anında sabitle."""
    monkeypatch.chdir(FAKE.parent.parent)  # depo kökü: tests/fake_claude.py buradan görünür
    monkeypatch.setenv("KOKPIT_CLAUDE_BIN",
                       json.dumps([sys.executable, "tests/fake_claude.py"]))
    cmd = ev.resolve_claude_bin()
    assert Path(cmd[1]).is_absolute() and Path(cmd[1]).is_file()

    monkeypatch.setenv("KOKPIT_CLAUDE_BIN", "claude")  # PATH adı dosya değil: dokunulmaz
    assert ev.resolve_claude_bin() == ["claude"]

    _vaka(tmp_path / "tasks", "001-goreli")
    tasks, _ = ev.discover_tasks(tmp_path / "tasks")
    ozet = ev.run_eval(tasks, tmp_path / "runs", cmd, trials=1)
    assert ozet["rows"][0]["status"] == "pass"  # goreli yolla da deneme kosar


def test_harness_version_comes_from_the_binary():
    assert ev.harness_version(FAKE_BIN) == "9.9.9 (fake-claude)"
    assert ev.harness_version([sys.executable, "boyle-bir-dosya-yok.py"]) == "unknown"


# --- uctan uca kosu (sahte claude ile) ----------------------------------------

def _kos(tmp_path: Path, **kw):
    tasks, invalid = ev.discover_tasks(tmp_path / "tasks")
    assert invalid == []
    return ev.run_eval(tasks, tmp_path / "runs", FAKE_BIN, **kw)


def test_run_eval_grades_writes_artifacts_and_summarizes(tmp_path: Path):
    kok = tmp_path / "tasks"
    _vaka(kok, "001-gecer", prompt='FAKE:ECHO {"durum": "hazir"}',
          assertions={"exit_code": 0, "assertions": [
              {"type": "contains", "value": '"durum"'},
              {"type": "not_contains", "value": "```"}]})
    _vaka(kok, "002-kalir", prompt="FAKE:ECHO yanlis cevap",
          assertions={"assertions": [{"type": "contains", "value": "dogru"}]})

    ozet = _kos(tmp_path, trials=2)
    assert (ozet["tasks"], ozet["trials"]) == (2, 4)
    assert (ozet["passed"], ozet["failed"], ozet["errors"]) == (2, 2, 0)
    assert ozet["pass_rate"] == 0.5 and ozet["pass_k"] == 0.5

    kosu_dizini = Path(ozet["run_dir"])
    manifest = json.loads((kosu_dizini / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["eval_run_id"] == ozet["eval_run_id"]
    assert manifest["harness_version"] == "9.9.9 (fake-claude)"
    assert [t["task_id"] for t in manifest["tasks"]] == ["001-gecer", "002-kalir"]

    for satir in ozet["rows"]:
        iz = Path(satir["transcript_path"])
        assert (iz / "stdout.txt").is_file() and (iz / "grade.json").is_file()
        assert (iz / "result.json").is_file()
        assert satir["harness_version"] == "9.9.9 (fake-claude)"
        assert satir["cost_usd"] == 0.0123 and satir["tokens_in"] == 100
        assert satir["session_id"] == "fake-sess-0001" and satir["task_hash"]
    kalan = [s for s in ozet["rows"] if s["task_id"] == "002-kalir"]
    assert all(s["status"] == "fail" and "dogru" in s["first_failure"] for s in kalan)


def test_run_eval_passes_model_and_allowed_tools_to_the_command(tmp_path: Path):
    kok = tmp_path / "tasks"
    _vaka(kok, "001-aracli", meta={"allowed_tools": ["Read", "Bash(ls*)"]})
    ozet = _kos(tmp_path, model="baska-model")

    (satir,) = [s for s in ozet["rows"] if s["trial"] == 1]
    assert satir["model"] == "baska-model"  # gecersiz kilma satira da yazilir
    sonuc = json.loads((Path(satir["transcript_path"]) / "result.json")
                       .read_text(encoding="utf-8"))
    argv = sonuc["fake_argv"]
    assert argv[:3] == ["-p", "--output-format", "json"]
    assert argv[argv.index("--model") + 1] == "baska-model"
    assert argv[argv.index("--allowedTools") + 1] == "Read,Bash(ls*)"


def test_run_eval_copies_task_files_into_an_isolated_cwd(tmp_path: Path):
    kok = tmp_path / "tasks"
    vaka = _vaka(kok, "001-girdili")
    (vaka / "files").mkdir()
    (vaka / "files" / "girdi.txt").write_text("veri", encoding="utf-8")
    ozet = _kos(tmp_path, trials=1)

    (satir,) = ozet["rows"]
    sonuc = json.loads((Path(satir["transcript_path"]) / "result.json")
                       .read_text(encoding="utf-8"))
    assert sonuc["fake_cwd_files"] == ["girdi.txt"]  # deneme kendi cwd'sinde kosar
    assert (vaka / "files" / "girdi.txt").read_text(encoding="utf-8") == "veri"


@pytest.mark.parametrize("isaret, beklenen_hata", [
    ("FAKE:BADJSON", "no-json"),
    ("FAKE:EXIT3", "no-json"),
    ("FAKE:ISERROR", "claude-error"),
])
def test_harness_breakage_is_error_never_fail(tmp_path: Path, isaret, beklenen_hata):
    """error/fail ayrimi pazarliksiz: altyapi arizasi 'model kotulesti' diye okunmaz."""
    _vaka(tmp_path / "tasks", "001-ariza", prompt=isaret)
    ozet = _kos(tmp_path, trials=1)
    (satir,) = ozet["rows"]
    assert satir["status"] == "error" and beklenen_hata in satir["first_failure"]
    assert ozet["errors"] == 1 and ozet["failed"] == 0
    assert ozet["pass_k"] == 0.0  # error da guvenilirlik sayisini dusurur


def test_timeout_lands_as_error_and_the_sweep_goes_on(tmp_path: Path):
    kok = tmp_path / "tasks"
    _vaka(kok, "001-donuk", prompt="FAKE:SLEEP", meta={"limits": {"timeout_s": 1}})
    _vaka(kok, "002-canli")
    ozet = _kos(tmp_path, trials=1)
    durumlar = {s["task_id"]: s for s in ozet["rows"]}
    assert durumlar["001-donuk"]["status"] == "error"
    assert durumlar["001-donuk"]["first_failure"] == "timeout"
    assert durumlar["002-canli"]["status"] == "pass"  # ariza supurmeyi durdurmaz


def test_missing_cost_stays_unknown_never_zero(tmp_path: Path):
    _vaka(tmp_path / "tasks", "001-maliyetsiz", prompt="FAKE:NOCOST FAKE:ECHO tamam")
    ozet = _kos(tmp_path, trials=1)
    (satir,) = ozet["rows"]
    assert satir["status"] == "pass" and satir["cost_usd"] is None


def test_two_runs_in_the_same_second_get_distinct_ids(tmp_path: Path):
    _vaka(tmp_path / "tasks", "001-hizli")
    bir = _kos(tmp_path, trials=1)
    iki = _kos(tmp_path, trials=1)
    assert bir["eval_run_id"] != iki["eval_run_id"]
    assert Path(bir["run_dir"]) != Path(iki["run_dir"])


# --- ambar --------------------------------------------------------------------

def test_eval_table_columns_are_the_contract(tmp_path: Path):
    con = wh.connect(tmp_path / "k.duckdb")
    kolonlar = tuple(r[0] for r in con.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = 'fact_eval_results' ORDER BY ordinal_position").fetchall())
    assert kolonlar == ev.EVAL_RESULT_FIELDS
    con.close()


def test_load_eval_results_is_idempotent_per_run(tmp_path: Path):
    _vaka(tmp_path / "tasks", "001-gecer")
    ozet = _kos(tmp_path, trials=2)
    con = wh.connect(tmp_path / "k.duckdb")

    assert wh.load_eval_results(con, ozet["eval_run_id"], ozet["rows"]) == 2
    assert wh.load_eval_results(con, ozet["eval_run_id"], ozet["rows"]) == 2
    assert con.execute("SELECT count(*) FROM fact_eval_results").fetchone()[0] == 2
    assert con.execute(
        "SELECT count(*) FROM fact_eval_results WHERE ts IS NOT NULL").fetchone()[0] == 2
    con.close()


def test_report_evals_computes_the_two_honest_ratios(tmp_path: Path):
    kok = tmp_path / "tasks"
    _vaka(kok, "001-hep-gecer")
    _vaka(kok, "002-hep-kalir", prompt="FAKE:ECHO yanlis",
          assertions={"assertions": [{"type": "contains", "value": "dogru"}]})
    _vaka(kok, "003-maliyetsiz", prompt="FAKE:NOCOST FAKE:ECHO tamam")
    ozet = _kos(tmp_path, trials=2)
    con = wh.connect(tmp_path / "k.duckdb")
    wh.load_eval_results(con, ozet["eval_run_id"], ozet["rows"])

    (rapor,) = rp.evals_overview(con)
    assert rapor["run"] == ozet["eval_run_id"]
    assert (rapor["tasks"], rapor["trials"], rapor["k"]) == (3, 6, 2)
    assert (rapor["passed"], rapor["failed"], rapor["errors"]) == (4, 2, 0)
    assert rapor["pass_rate"] == round(4 / 6, 3)
    assert rapor["pass_k"] == round(2 / 3, 3)  # 2 gorevin butun denemeleri gecti
    assert rapor["recorded_cost"] == round(4 * 0.0123, 6)  # yalniz kayitli maliyet
    assert rapor["unpriced_trials"] == 2 and rapor["total_cost_display"].endswith("+?")
    con.close()


# --- kendi kayitlari ----------------------------------------------------------

def test_eval_trials_are_self_runs():
    assert rl.is_self_run({"agent": "kokpit-eval"}) is True
    assert rl.is_self_run({"agent": "kokpit"}) is True
    assert rl.is_self_run({"agent": "n8n"}) is False

    ozet = rl.summarize([{"agent": "kokpit-eval", "status": "ok"},
                         {"agent": "n8n", "status": "fail"}])
    assert ozet["runs"] == 1 and ozet["self_runs"] == 1
