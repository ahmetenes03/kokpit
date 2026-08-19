import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pytest

from kokpit import claude_sessions as cs
from kokpit import cli
from kokpit import pricing as pr
from kokpit import reports as rp
from kokpit import runlog as rl
from kokpit import warehouse as wh

FIXTURES = Path(__file__).parent / "fixtures" / "claude_projects"
ORNEK = "-home-user-projeler-ornek"
DENEME = "-home-user-projeler-deneme"
YENI = "-home-user-projeler-yeni"

GENIS = 3650  # fikstur tarihleri eskidikce testler bozulmasin diye kasten genis pencere
BUGUN = datetime.now(timezone.utc).strftime("%Y-%m-%d")
TOKEN_ALANLARI = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")


# --- yardimcilar: beklenenler her zaman ayristiricidan turetilir ---------------

def _events(root: Path = FIXTURES) -> list[dict]:
    """Agactaki tum olaylar, proje adiyla zenginlestirilmis."""
    olaylar = []
    for path in cs.scan_projects_dir(root):
        proje = cs.project_name_from_path(path, root)
        for olay in cs.iter_session_events(path)[0]:
            olaylar.append({**olay, "project": proje})
    return olaylar


def _group(olaylar: list[dict], anahtar) -> dict[str, list[dict]]:
    kovalar: dict[str, list[dict]] = {}
    for olay in olaylar:
        kovalar.setdefault(anahtar(olay), []).append(olay)
    return kovalar


def _expected(olaylar: list[dict]) -> dict:
    """Bir kovanin beklenen toplamlari; tahmin modele gore, yalnizca costUSD'siz satirlara."""
    tahmin, fiyatsiz = 0.0, 0
    for model, grup in _group(olaylar, lambda e: e["model"] or rp.UNKNOWN_MODEL).items():
        eksik = [e for e in grup if e["cost_usd"] is None]
        tutar = pr.estimate_cost({a: sum(e[a] for e in eksik) for a in TOKEN_ALANLARI}, model)
        if tutar is None:
            fiyatsiz += len(eksik)
        else:
            tahmin += tutar
    girdi = sum(e["input_tokens"] for e in olaylar)
    onbellek = sum(e["cache_read_tokens"] for e in olaylar)
    return {
        "events": len(olaylar),
        "input_tokens": girdi,
        "output_tokens": sum(e["output_tokens"] for e in olaylar),
        "cache_read": onbellek,
        "cache_write": sum(e["cache_write_tokens"] for e in olaylar),
        "cache_share": round(onbellek / (girdi + onbellek), 3) if girdi + onbellek else None,
        "recorded_cost": sum(e["cost_usd"] for e in olaylar if e["cost_usd"] is not None),
        "estimated_cost": tahmin,
        "unpriced_events": fiyatsiz,
    }


def _assert_row(satir: dict, olaylar: list[dict]) -> None:
    """Rapor satiri, ayni olaylardan elde hesaplanan beklenene esit mi? (maliyet: mikro-dolar)"""
    beklenen = _expected(olaylar)
    kurus = 10 ** -rp.COST_DECIMALS  # rapor yuvarlamasinin belgelenmis siniri
    for alan in ("events", "input_tokens", "output_tokens", "cache_read", "cache_write",
                 "cache_share", "unpriced_events"):
        assert satir[alan] == beklenen[alan], alan
    assert satir["recorded_cost"] == pytest.approx(beklenen["recorded_cost"], abs=kurus)
    assert satir["estimated_cost"] == pytest.approx(beklenen["estimated_cost"], abs=kurus)
    assert satir["total_cost"] == pytest.approx(
        beklenen["recorded_cost"] + beklenen["estimated_cost"], abs=2 * kurus)
    assert satir["unknown_pricing"] is (beklenen["unpriced_events"] > 0)


def _ingested(tmp_path: Path, root: Path = FIXTURES):
    con = wh.connect(tmp_path / "k.duckdb")
    wh.ingest_claude(con, root)
    return con


def _satir(uuid: str, ts, model: str = "claude-opus-5", oturum: str = "oturum-eeee5555",
           **kullanim) -> str:
    """Sentetik bir olay satiri (yalnizca tmp kopyalara yazilir)."""
    tokenlar = {"input_tokens": 0, "output_tokens": 0,
                "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
    tokenlar.update(kullanim)
    return json.dumps({
        "type": "assistant", "uuid": uuid, "sessionId": oturum, "timestamp": ts,
        "cwd": "/home/user/projeler/yeni",
        "message": {"role": "assistant", "model": model, "usage": tokenlar},
    }, ensure_ascii=False) + "\n"


def _tree_with(tmp_path: Path, *satirlar: str) -> Path:
    """Fikstur agacinin kopyasi + ek bir oturum dosyasi; repodaki orijinaller korunur."""
    root = tmp_path / "projects"
    shutil.copytree(FIXTURES, root)
    (root / YENI).mkdir()
    (root / YENI / "oturum-eeee5555.jsonl").write_text("".join(satirlar), encoding="utf-8")
    return root


def _runlog(tmp_path: Path) -> Path:
    p = tmp_path / "runlog.jsonl"
    rl.append_run(p, rl.RunRecord(task="bir", status="ok", cost_usd=0.25))
    rl.append_run(p, rl.RunRecord(task="iki", status="fail", intervention=True))
    rl.append_run(p, rl.RunRecord(task="uc", status="partial", cost_usd=0.05))
    rl.append_run(p, rl.RunRecord(task="dort", status="ok"))
    return p


# --- daily -------------------------------------------------------------------

def test_daily_rows_match_parser_totals_per_utc_day(tmp_path: Path):
    con = _ingested(tmp_path)
    satirlar = {r["day"]: r for r in rp.daily(con, GENIS)}
    gunler = _group(_events(), lambda e: e["ts"][:10])  # ayristirici ts'i UTC'ye normalize etti
    assert set(satirlar) == set(gunler) == {"2026-08-17", "2026-08-18"}
    for gun, olaylar in gunler.items():
        _assert_row(satirlar[gun], olaylar)
    con.close()


def test_daily_is_sorted_oldest_first(tmp_path: Path):
    con = _ingested(tmp_path)
    gunler = [r["day"] for r in rp.daily(con, GENIS)]
    assert gunler == sorted(gunler)
    con.close()


def test_daily_cache_share_is_cache_read_over_prompt_tokens(tmp_path: Path):
    con = _ingested(tmp_path, _tree_with(tmp_path, _satir("e-1", f"{BUGUN}T00:00:00.000Z",
                                                          output_tokens=50)))
    for satir in rp.daily(con, GENIS):
        payda = satir["input_tokens"] + satir["cache_read"]
        beklenen = round(satir["cache_read"] / payda, 3) if payda else None
        assert satir["cache_share"] == beklenen
    bugun = [r for r in rp.daily(con, GENIS) if r["day"] == BUGUN][0]
    assert bugun["cache_share"] is None  # istem tokeni yok → oran uydurulmaz, None
    onbellekli = [r for r in rp.daily(con, GENIS) if r["day"] == "2026-08-17"][0]
    assert onbellekli["cache_share"] == round(46400 / (78 + 46400), 3)
    con.close()


def test_daily_keeps_recorded_and_estimated_cost_separate(tmp_path: Path):
    con = _ingested(tmp_path)
    gun = [r for r in rp.daily(con, GENIS) if r["day"] == "2026-08-17"][0]
    olaylar = [e for e in _events() if e["ts"].startswith("2026-08-17")]
    kayitli = [e for e in olaylar if e["cost_usd"] is not None]

    assert len(kayitli) == 1 and kayitli[0]["cost_usd"] == 0.0123  # fikstur tek costUSD tasiyor
    assert gun["recorded_cost"] == pytest.approx(0.0123)
    assert gun["estimated_cost"] > 0
    assert gun["total_cost"] == pytest.approx(gun["recorded_cost"] + gun["estimated_cost"])
    # kayitli satirin tokenlari tahmine karismamali: hepsini fiyatlamak daha pahali cikardi
    hepsi = _group(olaylar, lambda e: e["model"] or rp.UNKNOWN_MODEL)
    tamami = sum(pr.estimate_cost({a: sum(e[a] for e in grup) for a in TOKEN_ALANLARI}, model) or 0
                 for model, grup in hepsi.items())
    assert gun["estimated_cost"] < tamami
    assert gun["total_cost_display"].startswith("~$")  # tahmin karistigi isaretleniyor
    con.close()


def test_daily_window_covers_only_the_last_n_days(tmp_path: Path):
    root = _tree_with(tmp_path, _satir("e-1", f"{BUGUN}T00:00:00.000Z", input_tokens=10))
    con = _ingested(tmp_path, root)
    assert [r["day"] for r in rp.daily(con, 1)] == [BUGUN]  # eski fiksturler pencere disinda
    assert [r["day"] for r in rp.daily(con, GENIS)] == ["2026-08-17", "2026-08-18", BUGUN]
    con.close()


def test_null_ts_rows_land_in_the_unknown_date_bucket(tmp_path: Path):
    root = _tree_with(
        tmp_path,
        _satir("e-1", "dun aksam", input_tokens=10, output_tokens=20),   # ayristirilamaz metin
        _satir("e-2", 1755590400, input_tokens=5),                       # str bile degil
        _satir("e-3", f"{BUGUN}T00:00:00.000Z", input_tokens=1),
    )
    con = _ingested(tmp_path, root)
    for pencere in (1, GENIS):  # damgasiz satir hicbir pencerede kaybolmaz
        kova = [r for r in rp.daily(con, pencere) if r["day"] == rp.UNKNOWN_DATE]
        assert len(kova) == 1 and kova[0]["events"] == 2
        assert kova[0]["input_tokens"] == 15 and kova[0]["output_tokens"] == 20
    assert [r["day"] for r in rp.daily(con, GENIS)][-1] == rp.UNKNOWN_DATE  # en sonda listelenir
    con.close()


def test_daily_totals_equal_the_whole_warehouse(tmp_path: Path):
    con = _ingested(tmp_path)
    satirlar = rp.daily(con, GENIS)
    assert sum(r["events"] for r in satirlar) == len(_events())
    _assert_row(_toplam(satirlar), _events())
    con.close()


def _toplam(satirlar: list[dict]) -> dict:
    """Rapor satirlarini tek kovaya indir (kova-baginmsiz alanlar icin)."""
    girdi = sum(r["input_tokens"] for r in satirlar)
    onbellek = sum(r["cache_read"] for r in satirlar)
    return {
        "events": sum(r["events"] for r in satirlar),
        "input_tokens": girdi,
        "output_tokens": sum(r["output_tokens"] for r in satirlar),
        "cache_read": onbellek,
        "cache_write": sum(r["cache_write"] for r in satirlar),
        "cache_share": round(onbellek / (girdi + onbellek), 3) if girdi + onbellek else None,
        "recorded_cost": sum(r["recorded_cost"] for r in satirlar),
        "estimated_cost": sum(r["estimated_cost"] for r in satirlar),
        "total_cost": sum(r["total_cost"] for r in satirlar),
        "unpriced_events": sum(r["unpriced_events"] for r in satirlar),
        "unknown_pricing": any(r["unknown_pricing"] for r in satirlar),
    }


# --- models ------------------------------------------------------------------

def test_models_rows_match_parser_totals(tmp_path: Path):
    con = _ingested(tmp_path)
    satirlar = {r["model"]: r for r in rp.models(con, GENIS)}
    modeller = _group(_events(), lambda e: e["model"] or rp.UNKNOWN_MODEL)
    assert set(satirlar) == set(modeller)
    assert set(satirlar) == {"claude-opus-5", "claude-sonnet-4-5", "claude-haiku-4-5",
                             rp.UNKNOWN_MODEL}
    for model, olaylar in modeller.items():
        _assert_row(satirlar[model], olaylar)
    con.close()


def test_models_flags_unknown_pricing_and_reports_no_estimate(tmp_path: Path):
    con = _ingested(tmp_path)
    bilinmeyen = [r for r in rp.models(con, GENIS) if r["model"] == rp.UNKNOWN_MODEL][0]
    olay = [e for e in _events() if not e["model"]][0]

    assert pr.price_for_model(olay["model"]) is None
    assert pr.estimate_cost(olay, olay["model"]) is None  # fiyat yok → maliyet bilinmiyor
    assert bilinmeyen["unknown_pricing"] is True
    assert bilinmeyen["unpriced_events"] == 1
    assert bilinmeyen["estimated_cost"] == 0.0        # uydurulmus sifir degil...
    assert bilinmeyen["total_cost_display"].endswith("+?")  # ...eksik oldugu isaretli
    assert bilinmeyen["events"] == 1 and bilinmeyen["output_tokens"] == 210

    bilinen = [r for r in rp.models(con, GENIS) if r["model"] == "claude-opus-5"][0]
    assert bilinen["unknown_pricing"] is False and bilinen["estimated_cost"] > 0
    con.close()


def test_models_sorted_by_total_cost_desc(tmp_path: Path):
    con = _ingested(tmp_path)
    maliyetler = [r["total_cost"] for r in rp.models(con, GENIS)]
    assert maliyetler == sorted(maliyetler, reverse=True)
    assert rp.models(con, GENIS)[0]["model"] == "claude-opus-5"  # en pahali model basta
    con.close()


def test_models_window_and_unknown_date_rows(tmp_path: Path):
    root = _tree_with(tmp_path, _satir("e-1", "dun aksam", model="claude-haiku-4-5",
                                       input_tokens=1000))
    con = _ingested(tmp_path, root)
    haiku = [r for r in rp.models(con, 1) if r["model"] == "claude-haiku-4-5"][0]
    assert haiku["events"] == 1 and haiku["input_tokens"] == 1000  # damgasiz satir dar pencerede de var
    assert [r["model"] for r in rp.models(con, 1)] == ["claude-haiku-4-5"]
    con.close()


# --- projects ----------------------------------------------------------------

def test_projects_rows_match_parser_totals_with_session_counts(tmp_path: Path):
    con = _ingested(tmp_path)
    satirlar = {r["project"]: r for r in rp.projects(con, GENIS)}
    projeler = _group(_events(), lambda e: e["project"] or rp.UNKNOWN_PROJECT)
    assert set(satirlar) == set(projeler) == {ORNEK, DENEME}
    for proje, olaylar in projeler.items():
        _assert_row(satirlar[proje], olaylar)
        assert satirlar[proje]["sessions"] == len({e["session_id"] for e in olaylar})
    assert satirlar[ORNEK]["sessions"] == 2 and satirlar[DENEME]["sessions"] == 1
    con.close()


def test_projects_sorted_by_total_cost_desc(tmp_path: Path):
    con = _ingested(tmp_path)
    maliyetler = [r["total_cost"] for r in rp.projects(con, GENIS)]
    assert maliyetler == sorted(maliyetler, reverse=True)
    con.close()


def test_project_and_model_totals_reconcile(tmp_path: Path):
    con = _ingested(tmp_path)
    raporlar = [rp.daily(con, GENIS), rp.models(con, GENIS), rp.projects(con, GENIS)]
    toplamlar = [_toplam(r) for r in raporlar]
    for alan in ("events", "input_tokens", "output_tokens", "cache_read", "cache_write",
                 "unpriced_events"):
        assert len({t[alan] for t in toplamlar}) == 1, alan
    kurus = 10 ** -rp.COST_DECIMALS
    for alan in ("recorded_cost", "estimated_cost", "total_cost"):
        assert toplamlar[1][alan] == pytest.approx(toplamlar[0][alan], abs=4 * kurus), alan
        assert toplamlar[2][alan] == pytest.approx(toplamlar[0][alan], abs=4 * kurus), alan
    con.close()


# --- ayni olayin ikinci kopyasi ----------------------------------------------

def test_a_copied_session_tree_is_not_counted_twice(tmp_path: Path):
    """Regresyon: kok altindaki yedek klasoru her olayi iki kez sayip faturayi ikiye katliyordu."""
    root = tmp_path / "projects"
    shutil.copytree(FIXTURES, root)
    shutil.copytree(FIXTURES, root / "yedek")  # ayni dosyalar, ayni event_id'ler
    con = wh.connect(tmp_path / "k.duckdb")
    wh.ingest_claude(con, root)
    olaylar = _events(FIXTURES)
    ham = con.execute("SELECT count(*) FROM raw_claude_events").fetchone()[0]
    assert ham == 2 * len(olaylar)  # ambar iki kopyayi da tutar: silen taraf rapor degil

    for rapor in (rp.daily(con, GENIS), rp.models(con, GENIS), rp.projects(con, GENIS)):
        _assert_row(_toplam(rapor), olaylar)  # tek kopyanin toplamlari, iki kati degil

    projeler = {r["project"]: r for r in rp.projects(con, GENIS)}
    assert set(projeler) == {ORNEK, DENEME}  # "yedek" kovasi hic olusmaz
    assert projeler[ORNEK]["sessions"] == 2  # oturum sayimi da tekillestirilmis
    con.close()


# --- runs_overview -----------------------------------------------------------

def test_runs_overview_summarizes_fact_runs(tmp_path: Path):
    con = wh.connect(tmp_path / "k.duckdb")
    wh.ingest_runlog(con, _runlog(tmp_path))
    (satir,) = rp.runs_overview(con, 30)
    assert satir == {
        "runs": 4, "ok": 2, "success_rate": 0.5, "intervention_rate": 0.25,
        "total_cost": 0.3, "runs_with_cost": 2, "self_runs": 0,
    }
    con.close()


def test_runs_overview_is_one_row_even_when_empty(tmp_path: Path):
    con = wh.connect(tmp_path / "k.duckdb")
    assert rp.runs_overview(con, 30) == [{
        "runs": 0, "ok": 0, "success_rate": None, "intervention_rate": None,
        "total_cost": 0.0, "runs_with_cost": 0, "self_runs": 0,
    }]
    con.close()


def test_runs_overview_excludes_kokpits_own_runs_by_default(tmp_path: Path):
    """Regresyon: 24 zamanlanmis yutum, 2 gercek kosunun oranini 0.5'ten 0.962'ye cikariyordu."""
    p = tmp_path / "runlog.jsonl"
    rl.append_run(p, rl.RunRecord(task="gece raporu", agent="n8n", status="ok", cost_usd=0.25))
    rl.append_run(p, rl.RunRecord(task="deneme", agent="n8n", status="fail", intervention=True))
    for _ in range(24):
        rl.append_run(p, rl.RunRecord(task="kokpit ingest", agent=rl.SELF_AGENT, status="ok"))
    con = wh.connect(tmp_path / "k.duckdb")
    wh.ingest_runlog(con, p)

    (satir,) = rp.runs_overview(con, 30)
    assert satir["runs"] == 2 and satir["ok"] == 1
    assert satir["success_rate"] == 0.5 and satir["intervention_rate"] == 0.5
    assert satir["total_cost"] == 0.25 and satir["runs_with_cost"] == 1
    assert satir["self_runs"] == 24                  # gizlenen sayilir, gorunmez degil

    (hepsi,) = rp.runs_overview(con, 30, include_self=True)
    assert hepsi["runs"] == 26 and hepsi["ok"] == 25  # eski davranis: bayrakla geri gelir
    assert hepsi["success_rate"] == 0.962 and hepsi["self_runs"] == 24
    con.close()


def test_runs_overview_keeps_rows_whose_agent_is_missing(tmp_path: Path):
    """Ajani NULL olan satir sahibinindir: 'kokpit degil' filtresi onu dusurmemeli."""
    con = wh.connect(tmp_path / "k.duckdb")
    con.execute("INSERT INTO fact_runs (run_id, ts, task, status) "
                "VALUES ('ajansiz', now(), 'x', 'ok')")
    (satir,) = rp.runs_overview(con, 30)
    assert satir["runs"] == 1 and satir["ok"] == 1 and satir["self_runs"] == 0
    con.close()


def test_runs_overview_keeps_rows_with_unreadable_ts(tmp_path: Path):
    con = wh.connect(tmp_path / "k.duckdb")
    wh.ingest_runlog(con, _runlog(tmp_path))
    con.execute(
        "INSERT INTO fact_runs (run_id, ts, task, status, intervention, cost_usd) "
        "VALUES ('damgasiz', TRY_CAST('dun aksam' AS TIMESTAMPTZ), 'x', 'ok', true, 0.1)"
    )
    (satir,) = rp.runs_overview(con, 1)
    assert satir["runs"] == 5 and satir["ok"] == 3  # damgasiz satir sessizce dusurulmedi
    assert satir["total_cost"] == pytest.approx(0.4)
    con.close()


# --- sozlesme ve sinirlar ----------------------------------------------------

def test_reports_return_json_safe_plain_values(tmp_path: Path):
    """TIMESTAMPTZ Python'a hic materialize edilmemeli (pytz tuzagi) — tarihler metin."""
    con = _ingested(tmp_path)
    wh.ingest_runlog(con, _runlog(tmp_path))
    for satirlar in (rp.daily(con, GENIS), rp.models(con, GENIS),
                     rp.projects(con, GENIS), rp.runs_overview(con, GENIS)):
        assert json.loads(json.dumps(satirlar)) == satirlar
        for satir in satirlar:
            for deger in satir.values():
                assert deger is None or isinstance(deger, (str, int, float, bool))
    assert all(isinstance(r["day"], str) for r in rp.daily(con, GENIS))
    con.close()


def test_empty_warehouse_yields_empty_reports(tmp_path: Path):
    con = wh.connect(tmp_path / "k.duckdb")
    assert rp.daily(con, 14) == [] and rp.models(con, 30) == [] and rp.projects(con, 30) == []
    con.close()


def test_invalid_window_is_rejected(tmp_path: Path):
    con = _ingested(tmp_path)
    for rapor in (rp.daily, rp.models, rp.projects, rp.runs_overview):
        for gun in (0, -3, "yedi"):
            with pytest.raises(ValueError):
                rapor(con, gun)
    con.close()


# --- CLI ---------------------------------------------------------------------

def _cli_env(tmp_path: Path, monkeypatch, root: Path | None = None) -> Path:
    """KOKPIT_HOME ve KOKPIT_CLAUDE_DIR'i tmp kopyalara baglar; gercek ~/.claude'a dokunmaz."""
    monkeypatch.setenv("KOKPIT_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("KOKPIT_CLAUDE_DIR", str(root or _tree_with(
        tmp_path, _satir("e-1", f"{BUGUN}T00:00:00.000Z", input_tokens=10, output_tokens=20))))
    return tmp_path / "home"


def test_cli_ingest_then_report_daily_json(tmp_path: Path, monkeypatch, capsys):
    home = _cli_env(tmp_path, monkeypatch)
    assert cli.main(["log", "--task", "gece", "--cost", "0.5"]) == 0
    capsys.readouterr()

    assert cli.main(["ingest", "--json"]) == 0
    ozet = json.loads(capsys.readouterr().out)
    assert ozet["claude"]["events_loaded"] == len(_events(Path(ozet["claude_dir"])))
    assert ozet["runlog"] == {"rows_loaded": 1, "skipped_malformed": 0}
    assert Path(ozet["db"]) == home / "kokpit.duckdb" and Path(ozet["db"]).exists()

    assert cli.main(["report", "daily", "--json"]) == 0
    rapor = json.loads(capsys.readouterr().out)
    assert rapor["report"] == "daily" and rapor["days"] == 14  # varsayilan pencere
    assert [r["day"] for r in rapor["rows"]][-1] == BUGUN
    assert rapor["rows"][-1]["events"] == 1 and rapor["rows"][-1]["output_tokens"] == 20

    assert cli.main(["report", "models", "--days", str(GENIS), "--json"]) == 0
    assert len(json.loads(capsys.readouterr().out)["rows"]) == 4


def test_cli_ingest_is_repeatable_and_prints_text_summary(tmp_path: Path, monkeypatch, capsys):
    _cli_env(tmp_path, monkeypatch)
    assert cli.main(["ingest"]) == 0
    ilk = capsys.readouterr().out
    assert "files seen" in ilk and "events" in ilk

    assert cli.main(["ingest"]) == 0
    ikinci = capsys.readouterr().out
    assert "4 files seen, 0 loaded, 4 unchanged" in ikinci  # ikinci tur artimli


def test_cli_report_text_tables_render_and_label_estimates(tmp_path: Path, monkeypatch, capsys):
    _cli_env(tmp_path, monkeypatch, root=FIXTURES)
    cli.main(["log", "--task", "gece", "--cost", "0.5"])
    cli.main(["ingest"])
    capsys.readouterr()

    metinler = {}
    for hangi, baslik in (("daily", "day"), ("models", "model"),
                          ("projects", "project"), ("runs", "runs")):
        assert cli.main(["report", hangi, "--days", str(GENIS)]) == 0
        metinler[hangi] = capsys.readouterr().out
        cikti = metinler[hangi].splitlines()
        assert cikti[0].split()[0] == baslik
        assert set(cikti[1]) <= {"-", " "}                  # ayrac satiri
        assert len({len(s) for s in cikti[:3]}) == 1        # sutunlar hizali
    assert "~ = includes estimated cost" in metinler["daily"]  # tahmin acikca etiketli
    assert "+? = model missing" in metinler["models"]
    assert "~ = includes estimated cost" not in metinler["runs"]  # runlog maliyeti kayitli


def test_cli_report_on_empty_warehouse_is_not_an_error(tmp_path: Path, monkeypatch, capsys):
    _cli_env(tmp_path, monkeypatch)
    assert cli.main(["report", "projects"]) == 0
    assert "no data" in capsys.readouterr().out


def test_cli_claude_dir_flag_overrides_env(tmp_path: Path, monkeypatch, capsys):
    _cli_env(tmp_path, monkeypatch, root=tmp_path / "hic-yok")
    assert cli.main(["ingest", "--json", "--claude-dir", str(FIXTURES)]) == 0
    ozet = json.loads(capsys.readouterr().out)
    assert ozet["claude_dir"] == str(FIXTURES)
    assert ozet["claude"]["events_loaded"] == len(_events())


def test_cli_bad_window_exits_with_error(tmp_path: Path, monkeypatch, capsys):
    _cli_env(tmp_path, monkeypatch)
    cli.main(["ingest"])
    capsys.readouterr()
    assert cli.main(["report", "daily", "--days", "0"]) == 2  # sessizce bos rapor degil
    assert "error" in capsys.readouterr().err
