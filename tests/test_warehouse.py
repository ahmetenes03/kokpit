import os
import shutil
from pathlib import Path

import duckdb
import pytest

from kokpit import claude_sessions as cs
from kokpit import runlog as rl
from kokpit import warehouse as wh

FIXTURES = Path(__file__).parent / "fixtures" / "claude_projects"
ORNEK = "-home-user-projeler-ornek"
DENEME = "-home-user-projeler-deneme"

# Fikstur agacina eklenecek gecerli bir olay satiri (yalnizca kopyaya yazilir).
YENI_SATIR = (
    '{"type":"assistant","uuid":"aaaa1111-0005","sessionId":"oturum-aaaa1111",'
    '"timestamp":"2026-08-17T09:03:00.000Z","cwd":"/home/user/projeler/ornek",'
    '"message":{"role":"assistant","model":"claude-opus-5","usage":{"input_tokens":9,'
    '"output_tokens":77,"cache_read_input_tokens":100,"cache_creation_input_tokens":5}}}\n'
)


def _parser_totals(root: Path) -> tuple[int, int, int]:
    """(dosya, olay, hata) — sayilar ayristiricidan turetilir, elle yazilmaz."""
    files = cs.scan_projects_dir(root)
    events = errors = 0
    for path in files:
        parsed, file_errors = cs.iter_session_events(path)
        events += len(parsed)
        errors += file_errors
    return len(files), events, errors


def _copy_fixtures(tmp_path: Path) -> Path:
    """Fikstur agacinin yazilabilir kopyasi; repodaki orijinallere asla dokunulmaz."""
    root = tmp_path / "projects"
    shutil.copytree(FIXTURES, root)
    return root


def _touch(path: Path, extra_ns: int = 2_000_000_000) -> None:
    """mtime'i ileri al: kaba zaman cozunurlugu olan dosya sistemlerinde de degisim gorulsun."""
    stamp = path.stat().st_mtime_ns + extra_ns
    os.utime(path, ns=(stamp, stamp))


def _scalar(con, sql: str, params: list | None = None):
    return con.execute(sql, params or []).fetchone()[0]


def _ozet(**alanlar) -> dict:
    """Beklenen yutum ozeti: her sayac sifir, testin soyledikleri ustune yazilir."""
    beklenen = {"files_seen": 0, "files_loaded": 0, "files_skipped": 0, "files_failed": 0,
                "files_removed": 0, "events_loaded": 0, "parse_errors": 0, "failed_files": []}
    beklenen.update(alanlar)
    return beklenen


def _columns(con, table: str) -> tuple[str, ...]:
    rows = con.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = ? ORDER BY ordinal_position",
        [table],
    ).fetchall()
    return tuple(r[0] for r in rows)


def _run(**kw) -> rl.RunRecord:
    base = dict(task="t", status="ok")
    base.update(kw)
    return rl.RunRecord(**base)


# --- schema ------------------------------------------------------------------

def test_connect_creates_db_and_schema(tmp_path: Path):
    db = tmp_path / "alt" / "kokpit.duckdb"  # ust klasor de acilmali
    con = wh.connect(db)
    assert db.exists()
    tables = {r[0] for r in con.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main'"
    ).fetchall()}
    assert {"raw_claude_events", "fact_runs", "ingest_files"} <= tables
    con.close()


def test_connect_is_idempotent_and_keeps_data(tmp_path: Path):
    db = tmp_path / "kokpit.duckdb"
    con = wh.connect(db)
    wh.ingest_claude(con, FIXTURES)
    before = _scalar(con, "SELECT count(*) FROM raw_claude_events")
    con.close()
    tekrar = wh.connect(db)  # ayni dosyada ikinci connect patlamamali
    assert _scalar(tekrar, "SELECT count(*) FROM raw_claude_events") == before
    ucuncu = wh.connect(db)
    assert _scalar(ucuncu, "SELECT count(*) FROM ingest_files") > 0
    tekrar.close()
    ucuncu.close()


def test_raw_event_columns_are_the_parser_contract_plus_provenance(tmp_path: Path):
    con = wh.connect(tmp_path / "k.duckdb")
    assert _columns(con, "raw_claude_events") == cs.EVENT_FIELDS + ("project", "source_file")
    assert _columns(con, "fact_runs") == wh.FACT_RUN_COLUMNS
    assert _columns(con, "ingest_files") == (
        "path", "mtime_ns", "size", "entries", "errors", "loaded_at"
    )
    tipler = dict(con.execute(
        "SELECT column_name, data_type FROM information_schema.columns "
        "WHERE table_name = 'raw_claude_events'"
    ).fetchall())
    assert tipler["ts"] == "TIMESTAMP WITH TIME ZONE"
    assert tipler["cost_usd"] == "DOUBLE" and tipler["is_sidechain"] == "BOOLEAN"
    con.close()


# --- ingest_claude: ilk yukleme ----------------------------------------------

def test_first_ingest_loads_every_fixture_event(tmp_path: Path):
    files, events, errors = _parser_totals(FIXTURES)
    assert files > 0 and events > 0 and errors > 0  # fikstur gercekten veri iceriyor
    con = wh.connect(tmp_path / "k.duckdb")
    ozet = wh.ingest_claude(con, FIXTURES)
    assert ozet == _ozet(files_seen=files, files_loaded=files,
                         events_loaded=events, parse_errors=errors)
    assert _scalar(con, "SELECT count(*) FROM raw_claude_events") == events
    assert _scalar(con, "SELECT count(DISTINCT event_id) FROM raw_claude_events") == events
    con.close()


def test_watermark_row_per_file_matches_parser(tmp_path: Path):
    con = wh.connect(tmp_path / "k.duckdb")
    wh.ingest_claude(con, FIXTURES)
    for path in cs.scan_projects_dir(FIXTURES):
        events, errors = cs.iter_session_events(path)
        row = con.execute(
            "SELECT mtime_ns, size, entries, errors, loaded_at IS NOT NULL "
            "FROM ingest_files WHERE path = ?",
            [str(path.resolve())],
        ).fetchone()
        assert row == (path.stat().st_mtime_ns, path.stat().st_size, len(events), errors, True)
    con.close()


def test_event_values_survive_the_roundtrip(tmp_path: Path):
    con = wh.connect(tmp_path / "k.duckdb")
    wh.ingest_claude(con, FIXTURES)
    row = con.execute(
        "SELECT session_id, ts::VARCHAR, model, role, entry_type, input_tokens, output_tokens, "
        "cache_read_tokens, cache_write_tokens, cost_usd, is_sidechain, cwd, project "
        "FROM raw_claude_events WHERE event_id = 'aaaa1111-0002'"
    ).fetchone()
    assert row == (
        "oturum-aaaa1111", "2026-08-17 09:00:12+00", "claude-opus-5", "assistant", "assistant",
        12, 340, 18000, 250, None, False, "/home/user/projeler/ornek", ORNEK,
    )
    kayitli = _scalar(con, "SELECT cost_usd FROM raw_claude_events WHERE event_id = 'bbbb2222-0001'")
    assert kayitli == 0.0123  # costUSD veride varsa aynen tasinir
    assert _scalar(con, "SELECT count(*) FROM raw_claude_events WHERE is_sidechain") == 2
    con.close()


def test_project_column_matches_fixture_dir_names(tmp_path: Path):
    con = wh.connect(tmp_path / "k.duckdb")
    wh.ingest_claude(con, FIXTURES)
    projeler = dict(con.execute(
        "SELECT project, count(*) FROM raw_claude_events GROUP BY project"
    ).fetchall())
    beklenen: dict[str, int] = {}
    for path in cs.scan_projects_dir(FIXTURES):
        proje = cs.project_name_from_path(path, FIXTURES)
        beklenen[proje] = beklenen.get(proje, 0) + len(cs.iter_session_events(path)[0])
    assert projeler == beklenen
    assert set(projeler) == {ORNEK, DENEME}
    con.close()


def test_source_file_is_the_absolute_scanned_path(tmp_path: Path):
    con = wh.connect(tmp_path / "k.duckdb")
    wh.ingest_claude(con, FIXTURES)
    kaynaklar = {r[0] for r in con.execute(
        "SELECT DISTINCT source_file FROM raw_claude_events"
    ).fetchall()}
    assert kaynaklar == {str(p.resolve()) for p in cs.scan_projects_dir(FIXTURES)}
    assert kaynaklar == {r[0] for r in con.execute("SELECT path FROM ingest_files").fetchall()}
    con.close()


# --- ingest_claude: artimli yukleme ------------------------------------------

def test_second_ingest_skips_everything_unchanged(tmp_path: Path):
    files, events, _ = _parser_totals(FIXTURES)
    con = wh.connect(tmp_path / "k.duckdb")
    wh.ingest_claude(con, FIXTURES)
    ikinci = wh.ingest_claude(con, FIXTURES)
    assert ikinci == _ozet(files_seen=files, files_skipped=files)
    assert _scalar(con, "SELECT count(*) FROM raw_claude_events") == events
    con.close()


def test_changed_file_reloads_alone_and_without_duplicates(tmp_path: Path):
    root = _copy_fixtures(tmp_path)
    files, events, _ = _parser_totals(root)
    con = wh.connect(tmp_path / "k.duckdb")
    wh.ingest_claude(con, root)
    degisen = root / ORNEK / "oturum-aaaa1111.jsonl"
    onceki_digerleri = _scalar(
        con, "SELECT count(*) FROM raw_claude_events WHERE source_file <> ?",
        [str(degisen.resolve())],
    )

    degisen.write_text(degisen.read_text(encoding="utf-8") + YENI_SATIR, encoding="utf-8")
    _touch(degisen)

    ozet = wh.ingest_claude(con, root)
    assert ozet["files_loaded"] == 1 and ozet["files_skipped"] == files - 1
    assert ozet["events_loaded"] == len(cs.iter_session_events(degisen)[0])
    assert _scalar(con, "SELECT count(*) FROM raw_claude_events") == events + 1
    toplam, tekil = con.execute(
        "SELECT count(*), count(DISTINCT event_id) FROM raw_claude_events WHERE source_file = ?",
        [str(degisen.resolve())],
    ).fetchone()
    assert toplam == tekil  # dosya silinip yeniden yazildi, kopya yok
    assert _scalar(con, "SELECT count(*) FROM raw_claude_events WHERE event_id = 'aaaa1111-0005'") == 1
    assert _scalar(
        con, "SELECT count(*) FROM raw_claude_events WHERE source_file <> ?",
        [str(degisen.resolve())],
    ) == onceki_digerleri  # diger dosyalara dokunulmadi
    con.close()


def test_touch_only_reload_is_idempotent(tmp_path: Path):
    root = _copy_fixtures(tmp_path)
    _, events, _ = _parser_totals(root)
    con = wh.connect(tmp_path / "k.duckdb")
    wh.ingest_claude(con, root)
    dokunulan = root / DENEME / "oturum-cccc3333.jsonl"
    _touch(dokunulan)  # icerik ayni, yalnizca mtime degisti

    ozet = wh.ingest_claude(con, root)
    assert ozet["files_loaded"] == 1
    assert _scalar(con, "SELECT count(*) FROM raw_claude_events") == events  # tekrar yok
    assert _scalar(con, "SELECT mtime_ns FROM ingest_files WHERE path = ?",
                   [str(dokunulan.resolve())]) == dokunulan.stat().st_mtime_ns
    con.close()


def test_shrinking_file_drops_its_stale_rows(tmp_path: Path):
    root = _copy_fixtures(tmp_path)
    con = wh.connect(tmp_path / "k.duckdb")
    wh.ingest_claude(con, root)
    bosaltilan = root / ORNEK / "oturum-bbbb2222.jsonl"
    bosaltilan.write_text("", encoding="utf-8")
    _touch(bosaltilan)

    ozet = wh.ingest_claude(con, root)
    assert ozet["files_loaded"] == 1 and ozet["events_loaded"] == 0
    assert _scalar(con, "SELECT count(*) FROM raw_claude_events WHERE source_file = ?",
                   [str(bosaltilan.resolve())]) == 0
    assert _scalar(con, "SELECT entries FROM ingest_files WHERE path = ?",
                   [str(bosaltilan.resolve())]) == 0
    con.close()


def test_failed_load_rolls_back_rows_and_watermark(tmp_path: Path, monkeypatch):
    root = _copy_fixtures(tmp_path)
    con = wh.connect(tmp_path / "k.duckdb")
    wh.ingest_claude(con, root)
    onceki = _scalar(con, "SELECT count(*) FROM raw_claude_events")
    imza = con.execute("SELECT count(*), sum(entries) FROM ingest_files").fetchone()
    degisen = root / ORNEK / "oturum-aaaa1111.jsonl"
    degisen.write_text(degisen.read_text(encoding="utf-8") + YENI_SATIR, encoding="utf-8")
    _touch(degisen)

    monkeypatch.setattr(wh, "_RAW_EVENT_INSERT_HEAD",
                        "INSERT INTO raw_claude_events (yok) VALUES ")
    ozet = wh.ingest_claude(con, root)  # sayilir, firlatilmaz
    monkeypatch.undo()

    assert ozet["files_failed"] == 1 and ozet["failed_files"] == [str(degisen.resolve())]
    assert ozet["files_loaded"] == 0 and ozet["events_loaded"] == 0
    assert _scalar(con, "SELECT count(*) FROM raw_claude_events") == onceki  # yarim yazim yok
    assert con.execute("SELECT count(*), sum(entries) FROM ingest_files").fetchone() == imza
    assert wh.ingest_claude(con, root)["files_loaded"] == 1  # duzelince tekrar denenebilir
    assert _scalar(con, "SELECT count(*) FROM raw_claude_events") == onceki + 1
    con.close()


def test_one_unloadable_file_does_not_stop_the_rest(tmp_path: Path):
    """Regresyon: BIGINT'e sigmayan tek satir butun yutumu oldurup sonraki dosyalari birakiyordu."""
    root = _copy_fixtures(tmp_path)
    files, events, errors = _parser_totals(root)
    bozuk_dir = root / "-home-user-projeler-aaa-bozuk"  # tarama sirasinda hepsinden once
    bozuk_dir.mkdir()
    bozuk = bozuk_dir / "oturum-ffff6666.jsonl"
    bozuk.write_text(
        '{"uuid":"f-1","timestamp":"2026-08-17T09:00:00.000Z",'
        '"usage":{"input_tokens":10000000000000000000000000}}\n',
        encoding="utf-8",
    )
    con = wh.connect(tmp_path / "k.duckdb")

    ozet = wh.ingest_claude(con, root)
    assert ozet == _ozet(files_seen=files + 1, files_loaded=files, files_failed=1,
                         failed_files=[str(bozuk.resolve())],
                         events_loaded=events, parse_errors=errors)
    assert _scalar(con, "SELECT count(*) FROM raw_claude_events") == events  # digerleri yuklendi
    assert _scalar(con, "SELECT count(*) FROM raw_claude_events WHERE source_file = ?",
                   [str(bozuk.resolve())]) == 0
    assert _scalar(con, "SELECT count(*) FROM ingest_files WHERE path = ?",
                   [str(bozuk.resolve())]) == 0  # watermark yok: sonraki tur tekrar dener

    tekrar = wh.ingest_claude(con, root)
    assert tekrar["files_failed"] == 1 and tekrar["files_skipped"] == files
    bozuk.write_text('{"uuid":"f-1","usage":{"input_tokens":3}}\n', encoding="utf-8")
    _touch(bozuk)
    assert wh.ingest_claude(con, root)["files_loaded"] == 1  # duzelince yuklenir
    assert _scalar(con, "SELECT count(*) FROM raw_claude_events") == events + 1
    con.close()


def test_deleted_source_file_loses_its_rows(tmp_path: Path):
    """Regresyon: diskten silinen oturum dosyasinin satirlari ambarda sonsuza kadar kaliyordu."""
    root = _copy_fixtures(tmp_path)
    files, events, _ = _parser_totals(root)
    con = wh.connect(tmp_path / "k.duckdb")
    wh.ingest_claude(con, root)
    silinen = root / ORNEK / "oturum-bbbb2222.jsonl"
    silinen_olay = len(cs.iter_session_events(silinen)[0])
    assert silinen_olay > 0
    silinen.unlink()

    ozet = wh.ingest_claude(con, root)
    assert ozet["files_seen"] == files - 1 and ozet["files_removed"] == 1
    assert _scalar(con, "SELECT count(*) FROM raw_claude_events WHERE source_file = ?",
                   [str(silinen.resolve())]) == 0
    assert _scalar(con, "SELECT count(*) FROM ingest_files WHERE path = ?",
                   [str(silinen.resolve())]) == 0
    assert _scalar(con, "SELECT count(*) FROM raw_claude_events") == events - silinen_olay
    assert wh.ingest_claude(con, root)["files_removed"] == 0  # tekrar silinecek bir sey yok
    con.close()


def test_pruning_only_touches_the_root_being_scanned(tmp_path: Path):
    """Baska bir kokten yuklenen satirlar ve okunamayan bir kok ambari bosaltmamali."""
    a = _copy_fixtures(tmp_path)
    b = tmp_path / "digeri" / "-home-user-projeler-baska"
    b.mkdir(parents=True)
    (b / "oturum-gggg7777.jsonl").write_text(
        '{"uuid":"g-1","timestamp":"2026-08-17T09:00:00.000Z","usage":{"input_tokens":4}}\n',
        encoding="utf-8",
    )
    _, a_olay, _ = _parser_totals(a)
    con = wh.connect(tmp_path / "k.duckdb")
    wh.ingest_claude(con, a)
    wh.ingest_claude(con, tmp_path / "digeri")
    assert _scalar(con, "SELECT count(*) FROM raw_claude_events") == a_olay + 1

    assert wh.ingest_claude(con, tmp_path / "digeri")["files_removed"] == 0
    assert wh.ingest_claude(con, tmp_path / "hic-yok")["files_removed"] == 0  # kok yok → dokunma
    assert _scalar(con, "SELECT count(*) FROM raw_claude_events") == a_olay + 1
    con.close()


def test_large_file_loads_in_chunks_without_losing_rows(tmp_path: Path):
    """Toplu INSERT parcalara boluyor: parca sinirinda satir kaybi/kopyasi olmamali."""
    sayi = 2 * wh._INSERT_CHUNK_ROWS + 7  # en az iki tam parca + artik
    root = tmp_path / "projects" / "-home-user-projeler-buyuk"
    root.mkdir(parents=True)
    (root / "oturum-hhhh8888.jsonl").write_text("".join(
        '{"uuid":"h-%d","timestamp":"2026-08-17T09:00:00.000Z",'
        '"message":{"role":"assistant","model":"claude-opus-5",'
        '"usage":{"input_tokens":%d,"output_tokens":1}}}\n' % (i, i)
        for i in range(sayi)
    ), encoding="utf-8")
    con = wh.connect(tmp_path / "k.duckdb")

    ozet = wh.ingest_claude(con, tmp_path / "projects")
    assert ozet["events_loaded"] == sayi
    toplam, tekil, girdi = con.execute(
        "SELECT count(*), count(DISTINCT event_id), sum(input_tokens) FROM raw_claude_events"
    ).fetchone()
    assert (toplam, tekil, girdi) == (sayi, sayi, sayi * (sayi - 1) // 2)
    con.close()


def test_on_file_callback_reports_every_loaded_file(tmp_path: Path):
    """Ilerleme geri cagrisi yalnizca gercekten yuklenen dosyalar icin, olay sayisiyla calisir."""
    root = _copy_fixtures(tmp_path)
    con = wh.connect(tmp_path / "k.duckdb")
    gorulen: list[tuple[str, int]] = []
    wh.ingest_claude(con, root, on_file=lambda path, olay: gorulen.append((path, olay)))
    assert gorulen == [(str(p.resolve()), len(cs.iter_session_events(p)[0]))
                       for p in cs.scan_projects_dir(root)]

    gorulen.clear()
    wh.ingest_claude(con, root, on_file=lambda path, olay: gorulen.append((path, olay)))
    assert gorulen == []  # degismeyen dosya yuklenmez, bildirilmez
    con.close()


def test_watermark_key_does_not_depend_on_cwd(tmp_path: Path, monkeypatch):
    root = _copy_fixtures(tmp_path)
    files, events, _ = _parser_totals(root)
    con = wh.connect(tmp_path / "k.duckdb")
    monkeypatch.chdir(tmp_path)
    wh.ingest_claude(con, Path("projects"))  # goreli kokten yukle
    monkeypatch.undo()

    ozet = wh.ingest_claude(con, root)  # mutlak kokten tekrar: hepsi atlanmali
    assert ozet["files_loaded"] == 0 and ozet["files_skipped"] == files
    assert _scalar(con, "SELECT count(*) FROM raw_claude_events") == events
    assert all(Path(r[0]).is_absolute() for r in
               con.execute("SELECT path FROM ingest_files").fetchall())
    con.close()


def test_missing_root_and_empty_root_are_noops(tmp_path: Path):
    con = wh.connect(tmp_path / "k.duckdb")
    assert wh.ingest_claude(con, tmp_path / "hic-yok") == _ozet()
    (tmp_path / "bos").mkdir()
    assert wh.ingest_claude(con, tmp_path / "bos") == _ozet()
    assert _scalar(con, "SELECT count(*) FROM raw_claude_events") == 0
    con.close()


# --- zaman damgasi -----------------------------------------------------------

def test_unreadable_timestamps_are_stored_as_null(tmp_path: Path):
    root = tmp_path / "projects" / "-home-user-projeler-zaman"
    root.mkdir(parents=True)
    (root / "oturum-dddd4444.jsonl").write_text(
        '{"uuid":"z-ok","timestamp":"2026-08-17T09:00:12.000Z","usage":{"input_tokens":1}}\n'
        '{"uuid":"z-metin","timestamp":"dun aksam","usage":{"input_tokens":2}}\n'
        '{"uuid":"z-sayi","timestamp":1755590400,"usage":{"input_tokens":3}}\n',
        encoding="utf-8",
    )
    con = wh.connect(tmp_path / "k.duckdb")
    ozet = wh.ingest_claude(con, tmp_path / "projects")
    assert ozet["events_loaded"] == 3 and ozet["parse_errors"] == 0
    bos = [r[0] for r in con.execute(
        "SELECT event_id FROM raw_claude_events WHERE ts IS NULL ORDER BY event_id"
    ).fetchall()]
    assert bos == ["z-metin", "z-sayi"]  # ayristirilamayan metin ve bos damga → NULL
    assert _scalar(con, "SELECT ts::VARCHAR FROM raw_claude_events WHERE event_id = 'z-ok'") \
        == "2026-08-17 09:00:12+00"
    con.close()


# --- ingest_runlog -----------------------------------------------------------

def test_runlog_roundtrip_and_reingest_is_idempotent(tmp_path: Path):
    p = tmp_path / "runlog.jsonl"
    ilk = rl.append_run(p, _run(task="bir", agent="claude", cost_usd=0.5, tokens_in=100,
                                cache_read=2048))
    rl.append_run(p, _run(task="iki", status="fail", intervention=True, duration_ms=1200,
                          error="zaman asimi"))
    rl.append_run(p, _run(task="uc", status="partial"))
    con = wh.connect(tmp_path / "k.duckdb")

    assert wh.ingest_runlog(con, p) == {"rows_loaded": 3, "skipped_malformed": 0}
    assert _scalar(con, "SELECT count(*) FROM fact_runs") == 3
    assert con.execute(
        "SELECT task, status, agent, cost_usd, tokens_in, cache_read, duration_ms, intervention, "
        "error, ts IS NOT NULL FROM fact_runs WHERE run_id = ?", [ilk]
    ).fetchone() == ("bir", "ok", "claude", 0.5, 100, 2048, None, False, "", True)
    assert _scalar(con, "SELECT count(*) FROM fact_runs WHERE cost_usd IS NULL") == 2
    assert _scalar(con, "SELECT count(*) FROM fact_runs WHERE intervention") == 1
    assert _scalar(con, "SELECT count(*) FROM fact_runs WHERE ts IS NOT NULL") == 3

    assert wh.ingest_runlog(con, p) == {"rows_loaded": 3, "skipped_malformed": 0}
    assert _scalar(con, "SELECT count(DISTINCT run_id) FROM fact_runs") == 3
    assert _scalar(con, "SELECT count(*) FROM fact_runs") == 3  # tam yeniden yukleme, kopya yok
    con.close()


def test_runlog_malformed_lines_are_counted_not_loaded(tmp_path: Path):
    p = tmp_path / "runlog.jsonl"
    rl.append_run(p, _run(task="saglam"))
    with p.open("a", encoding="utf-8") as f:
        f.write("{bozuk json\n\n{\"ts\": 42}\n")
    rl.append_run(p, _run(task="ikinci"))
    con = wh.connect(tmp_path / "k.duckdb")
    assert wh.ingest_runlog(con, p) == {"rows_loaded": 2, "skipped_malformed": 2}
    assert _scalar(con, "SELECT count(*) FROM fact_runs") == 2
    con.close()


def test_runlog_new_rows_appear_and_missing_file_empties_table(tmp_path: Path):
    p = tmp_path / "runlog.jsonl"
    rl.append_run(p, _run(task="bir"))
    con = wh.connect(tmp_path / "k.duckdb")
    wh.ingest_runlog(con, p)
    rl.append_run(p, _run(task="iki"))
    assert wh.ingest_runlog(con, p)["rows_loaded"] == 2
    assert {r[0] for r in con.execute("SELECT task FROM fact_runs").fetchall()} == {"bir", "iki"}

    p.unlink()
    assert wh.ingest_runlog(con, p) == {"rows_loaded": 0, "skipped_malformed": 0}
    assert _scalar(con, "SELECT count(*) FROM fact_runs") == 0
    con.close()


def test_runlog_load_failure_rolls_back_and_still_raises(tmp_path: Path, monkeypatch):
    """Runlog yuklemesi dosya basina degildir: hata yutulmaz, cagirana (CLI) birakilir."""
    p = tmp_path / "runlog.jsonl"
    rl.append_run(p, _run(task="bir"))
    con = wh.connect(tmp_path / "k.duckdb")
    wh.ingest_runlog(con, p)

    monkeypatch.setattr(wh, "_FACT_RUN_INSERT", "INSERT INTO fact_runs (yok) VALUES (?)")
    with pytest.raises(duckdb.Error):
        wh.ingest_runlog(con, p)
    monkeypatch.undo()

    assert _scalar(con, "SELECT count(*) FROM fact_runs") == 1  # DELETE de geri alindi
    assert wh.ingest_runlog(con, p)["rows_loaded"] == 1
    con.close()


def test_runlog_non_finite_numbers_land_as_null(tmp_path: Path):
    """Regresyon: NaN maliyet toplami zehirliyor, sonsuz sure int() ile yuklemeyi cokertiyordu."""
    p = tmp_path / "runlog.jsonl"
    p.write_text(
        '{"run_id":"r-nan","ts":"2026-08-17T09:00:00+00:00","task":"t","status":"ok",'
        '"cost_usd":NaN,"duration_ms":Infinity,"tokens_in":NaN}\n'
        '{"run_id":"r-ok","ts":"2026-08-17T09:00:01+00:00","task":"t","status":"ok",'
        '"cost_usd":0.25,"duration_ms":10,"tokens_in":5}\n',
        encoding="utf-8",
    )
    con = wh.connect(tmp_path / "k.duckdb")
    assert wh.ingest_runlog(con, p) == {"rows_loaded": 2, "skipped_malformed": 0}
    assert con.execute(
        "SELECT cost_usd, duration_ms, tokens_in FROM fact_runs WHERE run_id = 'r-nan'"
    ).fetchone() == (None, None, 0)  # bilinmiyor; sifir maliyet uydurulmaz
    assert _scalar(con, "SELECT sum(cost_usd) FROM fact_runs") == 0.25
    con.close()


def test_runlog_and_claude_loads_do_not_disturb_each_other(tmp_path: Path):
    _, events, _ = _parser_totals(FIXTURES)
    p = tmp_path / "runlog.jsonl"
    rl.append_run(p, _run(task="bir"))
    con = wh.connect(tmp_path / "k.duckdb")
    wh.ingest_claude(con, FIXTURES)
    wh.ingest_runlog(con, p)
    wh.ingest_runlog(con, p)
    assert _scalar(con, "SELECT count(*) FROM raw_claude_events") == events
    assert _scalar(con, "SELECT count(*) FROM fact_runs") == 1
    con.close()


# --- sema gocu ----------------------------------------------------------------

def _eskit(db: Path, sql: str) -> None:
    """Ambari 'eski surumden kalma' hale getir: ham baglantiyla verilen DDL uygulanir."""
    con = duckdb.connect(str(db))
    con.execute(sql)
    con.close()


def test_migration_adds_missing_event_column_and_resets_watermarks(tmp_path: Path):
    db = tmp_path / "k.duckdb"
    root = _copy_fixtures(tmp_path)
    con = wh.connect(db)
    wh.ingest_claude(con, root)
    olaylar = _scalar(con, "SELECT count(*) FROM raw_claude_events")
    con.close()
    _eskit(db, "ALTER TABLE raw_claude_events DROP COLUMN cwd")  # sozlesmenin eski hali

    gocler: list[dict] = []
    con = wh.connect(db, on_migrate=gocler.append)
    assert gocler == [{"added": ["raw_claude_events.cwd"], "watermarks_reset": True}]
    assert "cwd" in _columns(con, "raw_claude_events")
    assert _scalar(con, "SELECT count(*) FROM ingest_files") == 0  # tam yeniden okuma icin
    assert _scalar(con, "SELECT count(*) FROM raw_claude_events") == olaylar  # veri durur
    assert _scalar(con, "SELECT count(*) FROM raw_claude_events WHERE cwd IS NULL") == olaylar

    ozet = wh.ingest_claude(con, root)  # sonraki yutum yeni sutunu doldurur
    assert ozet["files_loaded"] == ozet["files_seen"]
    assert _scalar(con, "SELECT count(*) FROM raw_claude_events WHERE cwd IS NOT NULL") > 0
    con.close()


def test_migration_on_fact_runs_keeps_watermarks(tmp_path: Path):
    db = tmp_path / "k.duckdb"
    con = wh.connect(db)
    wh.ingest_claude(con, FIXTURES)
    filigran = _scalar(con, "SELECT count(*) FROM ingest_files")
    assert filigran > 0
    con.close()
    _eskit(db, "ALTER TABLE fact_runs DROP COLUMN error")

    gocler: list[dict] = []
    con = wh.connect(db, on_migrate=gocler.append)
    assert gocler == [{"added": ["fact_runs.error"], "watermarks_reset": False}]
    assert _scalar(con, "SELECT count(*) FROM ingest_files") == filigran  # olaylar okunmaz
    con.close()


def test_migration_rejects_type_drift_loudly(tmp_path: Path):
    db = tmp_path / "k.duckdb"
    wh.connect(db).close()
    _eskit(db, "ALTER TABLE raw_claude_events DROP COLUMN ts")
    _eskit(db, "ALTER TABLE raw_claude_events ADD COLUMN ts VARCHAR")

    with pytest.raises(ValueError, match="raw_claude_events.ts"):
        wh.connect(db)


def test_migration_tolerates_extra_columns(tmp_path: Path):
    """Sozlesmeden cikan (veya baska araclarin ekledigi) sutun goc sebebi degildir."""
    db = tmp_path / "k.duckdb"
    wh.connect(db).close()
    _eskit(db, "ALTER TABLE raw_claude_events ADD COLUMN fazladan VARCHAR")

    gocler: list[dict] = []
    con = wh.connect(db, on_migrate=gocler.append)
    assert gocler == []  # degisen bir sey yok: geri cagri hic duyulmaz
    ozet = wh.ingest_claude(con, FIXTURES)  # adlandirilmis INSERT fazla sutunu dert etmez
    assert ozet["files_loaded"] == ozet["files_seen"]
    con.close()


def test_fresh_db_never_calls_on_migrate(tmp_path: Path):
    gocler: list[dict] = []
    con = wh.connect(tmp_path / "k.duckdb", on_migrate=gocler.append)
    con.close()
    tekrar = wh.connect(tmp_path / "k.duckdb", on_migrate=gocler.append)
    tekrar.close()
    assert gocler == []


# --- vacuum -------------------------------------------------------------------

def test_vacuum_prunes_files_gone_from_disk(tmp_path: Path):
    root = _copy_fixtures(tmp_path)
    files, events, _ = _parser_totals(root)
    silinecek = cs.scan_projects_dir(root)[0]
    silinecek_olay = len(cs.iter_session_events(silinecek)[0])
    con = wh.connect(tmp_path / "k.duckdb")
    wh.ingest_claude(con, root)
    silinecek.unlink()

    prova = wh.vacuum(con, dry_run=True)
    assert prova["files_known"] == files and prova["files_missing"] == 1
    assert prova["events_pruned"] == silinecek_olay and prova["watermarks_pruned"] == 1
    assert prova["dry_run"] is True
    assert _scalar(con, "SELECT count(*) FROM raw_claude_events") == events  # prova silmez

    gercek = wh.vacuum(con)
    assert gercek["events_pruned"] == silinecek_olay and gercek["dry_run"] is False
    assert _scalar(con, "SELECT count(*) FROM raw_claude_events") == events - silinecek_olay
    assert _scalar(con, "SELECT count(*) FROM ingest_files") == files - 1

    tekrar = wh.vacuum(con)  # ikinci supurme: silinecek bir sey kalmadi
    assert tekrar["files_missing"] == 0 and tekrar["events_pruned"] == 0
    con.close()


def test_vacuum_reaches_rows_outside_the_current_scan_root(tmp_path: Path):
    """Demo sizintisi senaryosu: kok artik taranmiyor, ingest budayamaz — vacuum budar."""
    demo = _copy_fixtures(tmp_path)
    con = wh.connect(tmp_path / "k.duckdb")
    wh.ingest_claude(con, demo)
    assert _scalar(con, "SELECT count(*) FROM raw_claude_events") > 0
    shutil.rmtree(demo)

    baska_kok = tmp_path / "baska"
    baska_kok.mkdir()
    ozet = wh.ingest_claude(con, baska_kok)  # baska kokten yutum: eski satirlara dokunmaz
    assert ozet["files_removed"] == 0
    assert _scalar(con, "SELECT count(*) FROM raw_claude_events") > 0

    sonuc = wh.vacuum(con)
    assert sonuc["files_missing"] == sonuc["files_known"] > 0
    assert _scalar(con, "SELECT count(*) FROM raw_claude_events") == 0
    assert _scalar(con, "SELECT count(*) FROM ingest_files") == 0
    con.close()


def test_vacuum_keeps_files_still_on_disk(tmp_path: Path):
    root = _copy_fixtures(tmp_path)
    _, events, _ = _parser_totals(root)
    con = wh.connect(tmp_path / "k.duckdb")
    wh.ingest_claude(con, root)

    sonuc = wh.vacuum(con)
    assert sonuc["files_missing"] == 0 and sonuc["missing_files"] == []
    assert _scalar(con, "SELECT count(*) FROM raw_claude_events") == events
    con.close()
