"""CLI davranisi: kodlama, savunmaci gosterim, hata mesajlari, ilerleme satirlari.

Rapor sayilarinin dogrulugu test_reports.py'de; burasi terminale ne yazildigi ile ilgilenir.
"""
import io
import json
import sys
from pathlib import Path

import pytest

from kokpit import cli
from kokpit import runlog as rl

FIXTURES = Path(__file__).parent / "fixtures" / "claude_projects"

# Kokpit'in cp1252'de kodlanamayan tipik verisi: Turkce proje/gorev adlari.
TURKCE = "gunluk ozet cikar: sunum sayfasi"
CP1252_DISI = "islem başarılı: şğİ"


def _env(tmp_path: Path, monkeypatch, root: Path = FIXTURES) -> Path:
    """CLI'yi tmp kopyalara bagla; gercek ~/.kokpit ve ~/.claude'a asla dokunulmaz."""
    monkeypatch.setenv("KOKPIT_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("KOKPIT_CLAUDE_DIR", str(root))
    return tmp_path / "home"


def _console(monkeypatch, encoding: str = "cp1252") -> tuple[io.BytesIO, io.BytesIO]:
    """sys.stdout/stderr'i verilen kodlamayla ham bir konsola baglar (Windows yonlendirmesi)."""
    ham = (io.BytesIO(), io.BytesIO())
    for akis, adi in zip(ham, ("stdout", "stderr")):
        monkeypatch.setattr(sys, adi, io.TextIOWrapper(akis, encoding=encoding, errors="strict"))
    return ham


def _read(ham: io.BytesIO) -> str:
    sys.stdout.flush()
    sys.stderr.flush()
    return ham.getvalue().decode("utf-8")


def _runlog_lines(home: Path) -> list[dict]:
    return [json.loads(s) for s in
            (home / "runlog.jsonl").read_text(encoding="utf-8").splitlines() if s.strip()]


# --- kodlama (cp1252 konsolu) -------------------------------------------------

def test_output_survives_a_cp1252_console(tmp_path: Path, monkeypatch):
    """Regresyon: cp1252'ye yonlendirilmis stdout, Turkce bir gorev adinda cokuyordu."""
    _env(tmp_path, monkeypatch)
    assert cli.main(["log", "--task", CP1252_DISI, "--agent", "ajan", "--cost", "0.5"]) == 0
    cikti, hata = _console(monkeypatch)

    assert cli.main(["runs"]) == 0  # once: UnicodeEncodeError
    metin = _read(cikti)
    assert CP1252_DISI in metin and _read(hata) == ""
    assert sys.stdout.encoding == "utf-8"


def test_ingest_progress_survives_a_cp1252_console(tmp_path: Path, monkeypatch):
    """Ilerleme satiri ('yukleniyor: ...') stderr'e yazilir ve o da ASCII disidir."""
    _env(tmp_path, monkeypatch)
    cikti, hata = _console(monkeypatch)
    assert cli.main(["ingest"]) == 0
    assert "yükleniyor:" in _read(hata)
    assert "files seen" in _read(cikti)


def test_streams_that_cannot_be_reconfigured_are_tolerated(tmp_path: Path, monkeypatch):
    """reconfigure() olmayan bir akis (sarmalanmis stdout) hata degildir."""
    class Sade:
        def __init__(self) -> None:
            self.parcalar: list[str] = []

        def write(self, text: str) -> int:
            self.parcalar.append(text)
            return len(text)

        def flush(self) -> None:
            pass

    _env(tmp_path, monkeypatch)
    sade = Sade()
    monkeypatch.setattr(sys, "stdout", sade)
    assert cli.main(["report", "daily"]) == 0
    assert "no data" in "".join(sade.parcalar)


def test_json_output_is_pure_ascii(tmp_path: Path, monkeypatch, capsys):
    """--json her zaman ASCII kacislariyla yazilir: hangi konsola dokulurse dokulsun okunur."""
    home = _env(tmp_path, monkeypatch)
    cli.main(["log", "--task", CP1252_DISI, "--meta", "not=ölçüm"])
    cli.main(["ingest"])
    capsys.readouterr()
    for komut in (["runs", "--json"], ["summary", "--json"], ["ingest", "--json"],
                  ["report", "daily", "--json"]):
        assert cli.main(komut) == 0
        out = capsys.readouterr().out
        assert out.isascii(), komut
        json.loads(out)  # ASCII kacisli da olsa gecerli JSON
    assert _runlog_lines(home)[0]["task"] == CP1252_DISI  # dosyada veri bozulmadi


# --- runs listesi: bozuk degerler ---------------------------------------------

def _bozuk_runlog(home: Path) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "runlog.jsonl").write_text(
        '{"run_id":"r1","ts":"2026-08-17T09:00:00+00:00","task":null,"status":null,'
        '"agent":null,"cost_usd":true,"intervention":false}\n'
        '{"run_id":"r2","ts":"2026-08-17T09:00:01+00:00","task":42,"status":"ok",'
        '"agent":["liste"],"cost_usd":"0.50","tokens_in":[1,2]}\n'
        '{"run_id":"r3","ts":"2026-08-17T09:00:02+00:00","task":"saglam","status":"ok",'
        '"agent":"ajan","cost_usd":0.25,"intervention":true}\n',
        encoding="utf-8",
    )


def test_runs_listing_survives_malformed_records(tmp_path: Path, monkeypatch, capsys):
    """Regresyon: None task dilimleniyor, None status bicimlendiriliyor ve CLI cokuyordu."""
    home = _env(tmp_path, monkeypatch)
    _bozuk_runlog(home)
    assert cli.main(["runs"]) == 0
    satirlar = capsys.readouterr().out.splitlines()
    assert len(satirlar) == 3
    assert satirlar[0].endswith("saglam [I]")           # en yeni ustte
    assert "$0.2500" in satirlar[0]
    assert "$1.0000" not in satirlar[2]                 # cost_usd=true bir maliyet degil
    assert satirlar[2].split()[1] == "?"                # status yok → '?'
    assert all(s.startswith("2026-08-17T09:00:0") for s in satirlar)


def test_summary_survives_malformed_records(tmp_path: Path, monkeypatch, capsys):
    home = _env(tmp_path, monkeypatch)
    _bozuk_runlog(home)
    assert cli.main(["summary"]) == 0
    ozet = dict(s.split(maxsplit=1) for s in capsys.readouterr().out.splitlines())
    assert ozet["runs"] == "3"
    assert ozet["total_cost_usd"] == "0.25"  # yalnizca gercek sayi
    assert ozet["runs_with_cost"] == "1"
    assert ozet["tokens_in"] == "0"          # [1, 2] bir sayim degil, bos da gorunmez


def test_text_output_strips_control_characters(tmp_path: Path, monkeypatch, capsys):
    """Veriden gelen ANSI kacisi/satir sonu terminali surmemeli: '?' olur."""
    home = _env(tmp_path, monkeypatch)
    home.mkdir(parents=True, exist_ok=True)
    (home / "runlog.jsonl").write_text(
        '{"run_id":"r1","ts":"2026-08-17T09:00:00+00:00","status":"ok",'
        '"task":"\\u001b[31mkirmizi\\u0000\\nikinci satir","agent":"a\\u007fb"}\n',
        encoding="utf-8",
    )
    assert cli.main(["runs"]) == 0
    metin = capsys.readouterr().out
    assert len(metin.splitlines()) == 1  # veri yeni satir uyduramaz
    assert "\x1b" not in metin and "\x00" not in metin and "\x7f" not in metin
    assert "?[31mkirmizi??ikinci satir" in metin and "a?b" in metin


def test_report_table_strips_control_characters(tmp_path: Path, monkeypatch, capsys):
    """Ayni kural tablo hucrelerinde: model adi veridir, bicimlendirme degil."""
    root = tmp_path / "projects" / "-home-user-projeler-kacis"
    root.mkdir(parents=True)
    (root / "oturum-iiii9999.jsonl").write_text(
        '{"uuid":"i-1","timestamp":"2026-08-17T09:00:00.000Z","message":{"role":"assistant",'
        '"model":"claude-opus-5\\u001b[2J","usage":{"input_tokens":5}}}\n',
        encoding="utf-8",
    )
    _env(tmp_path, monkeypatch, root=tmp_path / "projects")
    cli.main(["ingest"])
    capsys.readouterr()
    assert cli.main(["report", "models", "--days", "3650"]) == 0
    metin = capsys.readouterr().out
    assert "\x1b" not in metin and "claude-opus-5?[2J" in metin


# --- ingest: ilerleme, basarisiz dosyalar, silinenler -------------------------

def test_ingest_reports_progress_and_failures_on_stderr(tmp_path: Path, monkeypatch, capsys):
    """Regresyon: BIGINT'e sigmayan tek dosya butun yutumu durduruyordu; simdi raporlanir."""
    root = tmp_path / "projects" / "-home-user-projeler-bozuk"
    root.mkdir(parents=True)
    bozuk = root / "oturum-jjjj0000.jsonl"
    bozuk.write_text('{"uuid":"j-1","usage":{"input_tokens":10000000000000000000000000}}\n',
                     encoding="utf-8")
    saglam = root / "oturum-kkkk1111.jsonl"
    saglam.write_text('{"uuid":"k-1","timestamp":"2026-08-17T09:00:00.000Z",'
                      '"usage":{"input_tokens":3}}\n', encoding="utf-8")
    _env(tmp_path, monkeypatch, root=tmp_path / "projects")

    assert cli.main(["ingest"]) == 0
    yakalanan = capsys.readouterr()
    assert f"yükleniyor: {saglam.name} (1 events)" in yakalanan.err
    assert f"yüklenemedi: {bozuk.resolve()}" in yakalanan.err
    assert f"yükleniyor: {bozuk.name}" not in yakalanan.err
    assert "1 files failed" in yakalanan.out
    assert "2 files seen, 1 loaded" in yakalanan.out

    saglam.unlink()  # kaynaktan silinen dosya ambardan da dusmeli
    assert cli.main(["ingest"]) == 0
    yakalanan = capsys.readouterr()
    assert "1 deleted files pruned" in yakalanan.out
    assert "1 files failed" in yakalanan.out  # bozuk dosya hala orada, hala sayiliyor


def test_ingest_json_lists_failed_files(tmp_path: Path, monkeypatch, capsys):
    root = tmp_path / "projects" / "-home-user-projeler-bozuk"
    root.mkdir(parents=True)
    bozuk = root / "oturum-jjjj0000.jsonl"
    bozuk.write_text('{"uuid":"j-1","usage":{"input_tokens":10000000000000000000000000}}\n',
                     encoding="utf-8")
    _env(tmp_path, monkeypatch, root=tmp_path / "projects")

    assert cli.main(["ingest", "--json"]) == 0
    yakalanan = capsys.readouterr()
    ozet = json.loads(yakalanan.out)["claude"]
    assert ozet["files_failed"] == 1 and ozet["failed_files"] == [str(bozuk.resolve())]
    assert "yüklenemedi:" in yakalanan.err  # JSON stdout'ta kalir, tanilar stderr'de


# --- hata yollari -------------------------------------------------------------

def test_unusable_database_file_is_a_friendly_message(tmp_path: Path, monkeypatch, capsys):
    """Regresyon: bozuk/kilitli duckdb dosyasi ham traceback dokuyordu."""
    home = _env(tmp_path, monkeypatch)
    home.mkdir(parents=True)
    (home / "kokpit.duckdb").write_bytes(b"bu bir duckdb dosyasi degil" * 10)
    assert cli.main(["ingest"]) == 2
    hata = capsys.readouterr().err
    assert hata.count("\n") == 1  # tek satir
    assert hata.startswith("kokpit: database error:")
    assert "lock" in hata and "kokpit.duckdb" in hata


def test_bad_since_value_is_a_friendly_message(tmp_path: Path, monkeypatch, capsys):
    _env(tmp_path, monkeypatch)
    assert cli.main(["runs", "--since", "0d"]) == 2
    assert "kokpit: error:" in capsys.readouterr().err
    assert cli.main(["summary", "--since", "9999999999999d"]) == 2
    assert "out of range" in capsys.readouterr().err


# --- kokpit log --meta --------------------------------------------------------

def test_meta_pairs_land_in_the_record(tmp_path: Path, monkeypatch, capsys):
    home = _env(tmp_path, monkeypatch)
    assert cli.main(["log", "--task", TURKCE, "--meta", "kaynak=n8n",
                     "--meta", "komut=python -c a=b", "--meta", "bos="]) == 0
    capsys.readouterr()
    (kayit,) = _runlog_lines(home)
    assert kayit["meta"] == {"kaynak": "n8n", "komut": "python -c a=b", "bos": ""}
    assert kayit["task"] == TURKCE


def test_meta_without_a_value_is_rejected(tmp_path: Path, monkeypatch, capsys):
    home = _env(tmp_path, monkeypatch)
    assert cli.main(["log", "--task", "t", "--meta", "kaynaksiz"]) == 2
    assert "--meta expects KEY=VALUE" in capsys.readouterr().err
    assert not (home / "runlog.jsonl").exists()  # yarim kayit yazilmaz


def test_log_without_meta_keeps_an_empty_dict(tmp_path: Path, monkeypatch, capsys):
    home = _env(tmp_path, monkeypatch)
    assert cli.main(["log", "--task", "t"]) == 0
    capsys.readouterr()
    assert _runlog_lines(home)[0]["meta"] == {}


def test_meta_is_not_warehoused_but_survives_ingest(tmp_path: Path, monkeypatch, capsys):
    """meta JSONL'de kalir (SPEC): yutum onu gormezden gelir ama kaydi dusurmez."""
    home = _env(tmp_path, monkeypatch)
    cli.main(["log", "--task", "t", "--cost", "0.5", "--meta", "kaynak=n8n"])
    capsys.readouterr()
    assert cli.main(["ingest", "--json"]) == 0
    ozet = json.loads(capsys.readouterr().out)
    assert ozet["runlog"] == {"rows_loaded": 1, "skipped_malformed": 0}
    assert _runlog_lines(home)[0]["meta"] == {"kaynak": "n8n"}


def test_record_written_by_log_reads_back_identically(tmp_path: Path, monkeypatch, capsys):
    """ASCII kacisli yazilan runlog satiri okundugunda ayni metni verir."""
    home = _env(tmp_path, monkeypatch)
    cli.main(["log", "--task", CP1252_DISI, "--agent", "ajan", "--meta", "not=ölçüm"])
    capsys.readouterr()
    ham = (home / "runlog.jsonl").read_text(encoding="utf-8")
    assert ham.isascii()  # dosyanin kendisi ASCII: her editor ve konsol okur
    rows, skipped = rl.read_runs(home / "runlog.jsonl")
    assert skipped == 0
    assert rows[0]["task"] == CP1252_DISI and rows[0]["meta"] == {"not": "ölçüm"}


@pytest.mark.parametrize("komut", [["runs"], ["summary"], ["report", "daily"]])
def test_commands_are_quiet_on_an_empty_home(tmp_path: Path, monkeypatch, capsys, komut):
    _env(tmp_path, monkeypatch)
    assert cli.main(komut) == 0
    assert capsys.readouterr().err == ""


# --- dogfooding: yutum kendini runlog'a yazar ---------------------------------

def test_ingest_logs_itself_into_the_runlog(tmp_path: Path, monkeypatch, capsys):
    home = _env(tmp_path, monkeypatch)
    assert cli.main(["ingest", "--json"]) == 0
    ozet = json.loads(capsys.readouterr().out)["claude"]

    (kayit,) = _runlog_lines(home)  # tam olarak bir kayit: kendi kaydi kendini tetiklemiyor
    assert kayit["task"] == "kokpit ingest" and kayit["agent"] == "kokpit"
    assert kayit["status"] == "ok" and kayit["error"] == ""
    assert kayit["meta"] == {a: ozet[a] for a in ("files_loaded", "events_loaded", "files_failed")}
    assert isinstance(kayit["duration_ms"], int) and kayit["duration_ms"] >= 0
    assert kayit["cost_usd"] is None  # kokpit'in kendi token maliyeti yok, sifir uydurulmaz


def test_a_rejected_file_makes_the_self_record_partial(tmp_path: Path, monkeypatch, capsys):
    root = tmp_path / "projects" / "-home-user-projeler-bozuk"
    root.mkdir(parents=True)
    (root / "oturum-jjjj0000.jsonl").write_text(
        '{"uuid":"j-1","usage":{"input_tokens":10000000000000000000000000}}\n', encoding="utf-8")
    home = _env(tmp_path, monkeypatch, root=tmp_path / "projects")

    assert cli.main(["ingest"]) == 0  # yutum devam etti, ama tam degil
    capsys.readouterr()
    (kayit,) = _runlog_lines(home)
    assert kayit["status"] == "partial" and kayit["meta"]["files_failed"] == 1


def test_no_self_log_leaves_the_runlog_untouched(tmp_path: Path, monkeypatch, capsys):
    home = _env(tmp_path, monkeypatch)
    assert cli.main(["ingest", "--no-self-log"]) == 0
    assert "files seen" in capsys.readouterr().out  # yutum yine calisti
    assert not (home / "runlog.jsonl").exists()


def test_self_record_shows_up_in_runs_and_in_the_next_ingest(tmp_path: Path, monkeypatch, capsys):
    """Kayit bu turda degil, bir sonraki yutumda ambara girer: dogfooding, ozyineleme degil."""
    _env(tmp_path, monkeypatch)
    assert cli.main(["ingest"]) == 0
    capsys.readouterr()

    assert cli.main(["runs"]) == 0
    (satir,) = capsys.readouterr().out.splitlines()
    assert "kokpit ingest" in satir and "kokpit " in satir

    assert cli.main(["ingest", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["runlog"]["rows_loaded"] == 1  # ilk turun kaydi
    assert cli.main(["report", "runs", "--json"]) == 0
    (ozet,) = json.loads(capsys.readouterr().out)["rows"]
    assert ozet["runs"] == 1 and ozet["ok"] == 1 and ozet["runs_with_cost"] == 0


def test_a_runlog_that_cannot_be_written_does_not_break_ingest(tmp_path: Path, monkeypatch, capsys):
    """Kendi kaydini yazamamak basarili bir yutumu kirmizi yapmaz: uyari, cikis kodu degil."""
    home = _env(tmp_path, monkeypatch)

    def patlayan_kayit(*_args, **_kwargs):
        raise OSError("disk dolu")

    monkeypatch.setattr(cli.rl, "append_run", patlayan_kayit)
    assert cli.main(["ingest"]) == 0
    yakalanan = capsys.readouterr()
    assert "8 events" in yakalanan.out  # yutum ozeti eksiksiz yazildi
    assert "kendi koşu kaydı yazılamadı: disk dolu" in yakalanan.err
    assert not (home / "runlog.jsonl").exists()
