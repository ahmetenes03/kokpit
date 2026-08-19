"""`kokpit export`: pano beslemesi olan tek JSON belgesi.

Rapor sayilarinin dogrulugu test_reports.py'de; burasi belgenin sekli, tek pencerenin
dort rapora da gecmesi, ASCII saflik, atomik yazim ve cikis kodlariyla ilgilenir.
Beklenen satirlar her zaman raporlarin kendisinden turetilir, elle kopyalanmaz.
"""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from kokpit import cli
from kokpit import reports as rp
from kokpit import runlog as rl
from kokpit import warehouse as wh

FIXTURES = Path(__file__).parent / "fixtures" / "claude_projects"

GENIS = 3650  # fikstur tarihleri eskidikce testler bozulmasin diye kasten genis pencere
TURKCE_PROJE = "-home-user-projeler-ölçüm"
TURKCE_MODEL = "claude-ölçüm-4"


def _env(tmp_path: Path, monkeypatch, root: Path = FIXTURES) -> Path:
    """CLI'yi tmp kopyalara bagla; gercek ~/.kokpit ve ~/.claude'a asla dokunulmaz."""
    monkeypatch.setenv("KOKPIT_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("KOKPIT_CLAUDE_DIR", str(root))
    return tmp_path / "home"


def _ingest(capsys, *ek: str) -> None:
    assert cli.main(["ingest", *ek]) == 0
    capsys.readouterr()


def _belge(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _dogrudan(home: Path, gun: int) -> dict[str, list[dict]]:
    """Ayni ambara dogrudan rapor cagrilari: beklenen, belgenin degil kodun kaynagidir."""
    con = wh.connect(home / "kokpit.duckdb")
    try:
        return {"daily": rp.daily(con, gun), "models": rp.models(con, gun),
                "projects": rp.projects(con, gun), "runs": rp.runs_overview(con, gun)}
    finally:
        con.close()


def _satir(uuid: str, an: datetime, model: str) -> str:
    """Sentetik bir olay satiri (yalnizca tmp kopyalara yazilir)."""
    return json.dumps({
        "type": "assistant", "uuid": uuid, "sessionId": f"oturum-{uuid}",
        "timestamp": an.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "message": {"role": "assistant", "model": model,
                    "usage": {"input_tokens": 10, "output_tokens": 20,
                              "cache_read_input_tokens": 100,
                              "cache_creation_input_tokens": 5}},
    }, ensure_ascii=False) + "\n"


def _iki_gunluk_agac(tmp_path: Path) -> Path:
    """Iki proje: biri bugun, biri 10 gun once — dar pencere birini disarida birakmali."""
    kok = tmp_path / "projects"
    simdi = datetime.now(timezone.utc)
    for proje, an, model in (("bugun", simdi, "claude-opus-5"),
                             ("eski", simdi - timedelta(days=10), "claude-haiku-4-5")):
        klasor = kok / f"-home-user-projeler-{proje}"
        klasor.mkdir(parents=True)
        (klasor / f"oturum-{proje}.jsonl").write_text(_satir(proje, an, model), encoding="utf-8")
    return kok


# --- belgenin sekli ve icerigi ------------------------------------------------

def test_export_document_matches_direct_report_calls(tmp_path: Path, monkeypatch, capsys):
    """Tam zincir: yutum → disa aktarim → ayristirma; satirlar raporlarin birebir aynisi."""
    home = _env(tmp_path, monkeypatch)
    _ingest(capsys)
    hedef = tmp_path / "pano" / "export.json"

    assert cli.main(["export", "--out", str(hedef), "--days", str(GENIS)]) == 0
    yakalanan = capsys.readouterr()
    assert str(hedef) in yakalanan.out and f"{GENIS} days" in yakalanan.out
    assert yakalanan.err == ""

    belge = _belge(hedef)
    assert list(belge) == ["generated_at", "kokpit_version", "days", "reports"]
    assert list(belge["reports"]) == ["daily", "models", "projects", "runs"]
    assert belge["days"] == GENIS
    assert belge["kokpit_version"] == rp.kokpit_version() and belge["kokpit_version"]
    assert belge["reports"] == _dogrudan(home, GENIS)  # tek kaynak: raporlarin kendisi
    assert belge["reports"]["daily"] and len(belge["reports"]["runs"]) == 1  # bos esitlik degil


def test_generated_at_is_a_parseable_utc_stamp(tmp_path: Path, monkeypatch, capsys):
    """Damga metindir (TIMESTAMPTZ materyalize edilmez) ama okuyan onu ayristirabilmeli."""
    home = _env(tmp_path, monkeypatch)
    _ingest(capsys)
    assert cli.main(["export"]) == 0
    capsys.readouterr()

    damga = datetime.fromisoformat(_belge(home / "export.json")["generated_at"])
    assert damga.utcoffset() == timedelta(0)  # UTC, yerel saat degil
    assert abs(datetime.now(timezone.utc) - damga) < timedelta(minutes=5)


def test_default_target_is_export_json_under_kokpit_home(tmp_path: Path, monkeypatch, capsys):
    home = _env(tmp_path, monkeypatch)
    _ingest(capsys)
    assert cli.main(["export"]) == 0
    assert str(home / "export.json") in capsys.readouterr().out
    assert _belge(home / "export.json")["days"] == rp.EXPORT_DEFAULT_DAYS  # tek varsayilan: 30


def test_export_creates_missing_parent_directories(tmp_path: Path, monkeypatch, capsys):
    _env(tmp_path, monkeypatch)
    hedef = tmp_path / "yeni" / "alt" / "besleme.json"
    assert cli.main(["export", "--out", str(hedef)]) == 0
    capsys.readouterr()
    assert _belge(hedef)["reports"]["runs"]  # klasor yoktu, dosya yine de eksiksiz


def test_export_on_an_empty_home_still_writes_a_valid_document(tmp_path: Path, monkeypatch,
                                                               capsys):
    """Hic yutum yapilmamis ambar bir hata degil: pano bos ama gecerli bir belge okur."""
    home = _env(tmp_path, monkeypatch)
    assert cli.main(["export"]) == 0
    assert capsys.readouterr().err == ""

    raporlar = _belge(home / "export.json")["reports"]
    assert raporlar["daily"] == [] and raporlar["models"] == [] and raporlar["projects"] == []
    (ozet,) = raporlar["runs"]
    assert ozet["runs"] == 0 and ozet["success_rate"] is None  # sifir uydurulmaz


# --- tek pencere dort rapora birden --------------------------------------------

def test_days_reaches_all_four_reports(tmp_path: Path, monkeypatch, capsys):
    """`--days` her rapora ayni pencereyi verir: panodaki iki grafik ayni donemi anlatir."""
    home = _env(tmp_path, monkeypatch, root=_iki_gunluk_agac(tmp_path))
    simdi = datetime.now(timezone.utc)
    for gorev, an in (("bugunku", simdi), ("eski", simdi - timedelta(days=10))):
        rl.append_run(home / "runlog.jsonl",
                      rl.RunRecord(task=gorev, agent="n8n", ts=an.isoformat()))
    _ingest(capsys, "--no-self-log")  # kokpit'in kendi kaydi sayimi bulandirmasin

    belgeler = {}
    for gun in (1, GENIS):
        hedef = tmp_path / f"export-{gun}.json"
        assert cli.main(["export", "--out", str(hedef), "--days", str(gun)]) == 0
        capsys.readouterr()
        belgeler[gun] = _belge(hedef)
        assert belgeler[gun]["days"] == gun
        assert belgeler[gun]["reports"] == _dogrudan(home, gun)

    for ad in ("daily", "models", "projects"):  # dar pencere 10 gun onceyi disarida birakir
        assert len(belgeler[1]["reports"][ad]) == 1, ad
        assert len(belgeler[GENIS]["reports"][ad]) == 2, ad
    assert belgeler[1]["reports"]["runs"][0]["runs"] == 1      # runlog raporu da pencereli
    assert belgeler[GENIS]["reports"]["runs"][0]["runs"] == 2


# --- bicim: ASCII, sikistirilmis, --pretty, stdout -----------------------------

def test_export_file_is_pure_ascii_and_survives_the_round_trip(tmp_path: Path, monkeypatch,
                                                               capsys):
    """Dosya ASCII kacisliyla yazilir (hangi kod sayfasinda acilirsa acilsin), veri bozulmaz."""
    kok = tmp_path / "projects"
    (kok / TURKCE_PROJE).mkdir(parents=True)
    (kok / TURKCE_PROJE / "oturum-tttt1111.jsonl").write_text(
        _satir("tttt1111", datetime.now(timezone.utc), TURKCE_MODEL), encoding="utf-8")
    home = _env(tmp_path, monkeypatch, root=kok)
    _ingest(capsys)

    assert cli.main(["export"]) == 0
    capsys.readouterr()
    ham = (home / "export.json").read_text(encoding="utf-8")
    assert ham.isascii() and ham.endswith("\n")

    belge = json.loads(ham)
    assert [s["project"] for s in belge["reports"]["projects"]] == [TURKCE_PROJE]
    assert [s["model"] for s in belge["reports"]["models"]] == [TURKCE_MODEL]


def test_pretty_changes_the_shape_but_not_the_content(tmp_path: Path, monkeypatch, capsys):
    _env(tmp_path, monkeypatch)
    _ingest(capsys)
    sade, sik = tmp_path / "sade.json", tmp_path / "sik.json"
    assert cli.main(["export", "--out", str(sade)]) == 0
    assert cli.main(["export", "--out", str(sik), "--pretty"]) == 0
    capsys.readouterr()

    sade_metin = sade.read_text(encoding="utf-8")
    sik_metin = sik.read_text(encoding="utf-8")
    assert len(sade_metin.splitlines()) == 1 and '": "' not in sade_metin  # bosluksuz
    assert len(sik_metin.splitlines()) > 20 and "\n  " in sik_metin
    assert len(sik_metin) > len(sade_metin)

    belgeler = [json.loads(sade_metin), json.loads(sik_metin)]
    for belge in belgeler:
        belge.pop("generated_at")  # tek fark: iki calisma, iki damga
    assert belgeler[0] == belgeler[1]


def test_out_dash_writes_the_document_to_stdout_and_no_file(tmp_path: Path, monkeypatch, capsys):
    """`--out -` borulanmak icindir: stdout'ta belgeden baska hicbir sey olmaz."""
    home = _env(tmp_path, monkeypatch)
    _ingest(capsys)

    assert cli.main(["export", "--out", "-", "--days", str(GENIS)]) == 0
    yakalanan = capsys.readouterr()
    assert yakalanan.err == "" and yakalanan.out.isascii()
    belge = json.loads(yakalanan.out)  # ozet satiri karismis olsaydi bu ayristirma patlardi
    assert belge["reports"] == _dogrudan(home, GENIS)
    assert not (home / "export.json").exists()  # '-' bir dosya adi degildir


# --- atomik yazim ve hata yollari ----------------------------------------------

def test_a_crash_mid_write_leaves_the_previous_export_intact(tmp_path: Path, monkeypatch, capsys):
    """Regresyon korumasi: pano yarim belge okumamali, coken yazim eskisini yok etmemeli."""
    home = _env(tmp_path, monkeypatch)
    _ingest(capsys)
    hedef = home / "export.json"
    assert cli.main(["export"]) == 0
    capsys.readouterr()
    onceki = hedef.read_bytes()

    def yarida_kopan_yazim(_belge, stream, **_kwargs):
        stream.write('{"generated_at": "yar')  # yaziya baslandi...
        raise OSError("disk dolu")             # ...ve tam ortasinda koptu

    monkeypatch.setattr(cli.json, "dump", yarida_kopan_yazim)
    assert cli.main(["export"]) == 2
    assert "kokpit: error: disk dolu" in capsys.readouterr().err
    assert hedef.read_bytes() == onceki                  # onceki disa aktarim aynen duruyor
    assert list(home.glob("*.tmp")) == []                # yarim gecici dosya da kalmadi


def test_a_nonsense_window_is_a_friendly_error(tmp_path: Path, monkeypatch, capsys):
    """Pencere sorgudan da yazimdan da once dogrulanir: dosyaya hic dokunulmaz."""
    home = _env(tmp_path, monkeypatch)
    _ingest(capsys)
    assert cli.main(["export", "--days", "0"]) == 2
    assert "days must be >= 1" in capsys.readouterr().err
    assert not (home / "export.json").exists()


def test_a_target_that_cannot_be_written_is_a_friendly_error(tmp_path: Path, monkeypatch, capsys):
    """Hedef bir klasorse ham traceback degil tek satirlik hata; gecici dosya temizlenir."""
    _env(tmp_path, monkeypatch)
    klasor = tmp_path / "klasor"
    klasor.mkdir()
    assert cli.main(["export", "--out", str(klasor)]) == 2
    assert "kokpit: error:" in capsys.readouterr().err
    assert list(tmp_path.glob("*.tmp")) == []


def test_version_falls_back_to_unknown_without_package_metadata(tmp_path: Path, monkeypatch,
                                                                capsys):
    """Kurulmamis bir agactan calisirken surum uydurulmaz."""
    home = _env(tmp_path, monkeypatch)

    import kokpit

    def kurulu_degil(_ad: str) -> str:
        raise kokpit.metadata.PackageNotFoundError("kokpit")

    monkeypatch.setattr(kokpit.metadata, "version", kurulu_degil)
    assert cli.main(["export"]) == 0
    assert "kokpit unknown" in capsys.readouterr().out
    assert _belge(home / "export.json")["kokpit_version"] == "unknown"


# --- salt-okunur bir islem: kendi kaydini yazmaz -------------------------------

def test_export_never_writes_a_runlog_record(tmp_path: Path, monkeypatch, capsys):
    """Disa aktarim bir kosu degil, bir sorudur: dakikada bir yenilenen pano runlog'u sismez."""
    home = _env(tmp_path, monkeypatch)
    _ingest(capsys)
    once = (home / "runlog.jsonl").read_bytes()  # yalnizca yutumun kendi kaydi

    for komut in (["export"], ["export", "--out", "-"], ["export", "--pretty"]):
        assert cli.main(komut) == 0
        capsys.readouterr()
    assert (home / "runlog.jsonl").read_bytes() == once
