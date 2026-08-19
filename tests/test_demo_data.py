"""Demo veri ureteci: belirlenimcilik, ayristirilabilirlik ve uctan uca duman testi.

`scripts/demo_data.py` bir paket degil ve kokpit'i ice aktarmiyor (kurulum olmadan da
calissin diye), bu yuzden dosyadan yuklenir. Beklenen degerler elle yazilmaz: ureticinin
dondurdugu ozet ile ayristiricinin/raporun sonucu karsilastirilir.
"""
import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from kokpit import claude_sessions as cs
from kokpit import cli
from kokpit import paths

URETEC = Path(__file__).resolve().parents[1] / "scripts" / "demo_data.py"
SABIT_AN = datetime(2026, 8, 19, 12, 34, 56, tzinfo=timezone.utc)  # capa: bayt karsilastirmasi icin


def _yukle():
    spec = importlib.util.spec_from_file_location("demo_data", URETEC)
    modul = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modul)
    return modul


demo = _yukle()


def _agac(kok: Path) -> dict[str, bytes]:
    """Agacin tamami: goreli yol → ham baytlar (karsilastirma metin degil, bayt duzeyinde)."""
    return {p.relative_to(kok).as_posix(): p.read_bytes() for p in sorted(kok.rglob("*.jsonl"))}


def _olaylar(kok: Path) -> tuple[list[dict], int]:
    """Agactaki tum olaylar + ayristirici hata sayisi."""
    olaylar: list[dict] = []
    hatalar = 0
    for path in cs.scan_projects_dir(kok):
        bulunan, hata = cs.iter_session_events(path)
        olaylar += bulunan
        hatalar += hata
    return olaylar, hatalar


# --- belirlenimcilik ----------------------------------------------------------

def test_same_seed_writes_a_byte_identical_tree(tmp_path: Path):
    ilk = demo.generate(tmp_path / "ilk", days=9, seed=42, now=SABIT_AN)
    ikinci = demo.generate(tmp_path / "ikinci", days=9, seed=42, now=SABIT_AN)
    assert _agac(tmp_path / "ilk") == _agac(tmp_path / "ikinci") != {}
    assert {k: v for k, v in ilk.items() if k != "out"} == \
           {k: v for k, v in ikinci.items() if k != "out"}


def test_a_different_seed_gives_a_different_tree(tmp_path: Path):
    """Tohum gercekten kullaniliyor mu? (sabitlenmis bir uretec bu testi gecemez)"""
    demo.generate(tmp_path / "a", days=9, seed=42, now=SABIT_AN)
    demo.generate(tmp_path / "b", days=9, seed=43, now=SABIT_AN)
    assert _agac(tmp_path / "a") != _agac(tmp_path / "b")


def test_regenerating_into_the_same_dir_overwrites(tmp_path: Path):
    """--force ile ikinci calistirma dosyalarin uzerine yazar, yanina yeni kopya birakmaz."""
    ilk = demo.generate(tmp_path / "agac", days=9, seed=42, now=SABIT_AN)
    once = _agac(tmp_path / "agac")
    ikinci = demo.generate(tmp_path / "agac", days=9, seed=42, now=SABIT_AN, force=True)
    assert _agac(tmp_path / "agac") == once and ilk["files"] == ikinci["files"]


# --- uretilen veri: ayristirilabilir ve gercekci -------------------------------

def test_generated_tree_parses_and_matches_the_summary(tmp_path: Path):
    ozet = demo.generate(tmp_path / "agac", days=14, seed=1, now=SABIT_AN)
    olaylar, hatalar = _olaylar(tmp_path / "agac")

    assert len(olaylar) == ozet["events"] > 0          # "tahmini" sayi degil, tam sayi
    assert hatalar == ozet["malformed_lines"] > 0      # bozuk satirlar sayilir, cokme yok
    assert len({o["session_id"] for o in olaylar}) == ozet["files"]
    assert all(set(o) == set(cs.EVENT_FIELDS) for o in olaylar)


def test_tree_carries_a_realistic_mix(tmp_path: Path):
    ozet = demo.generate(tmp_path / "agac", days=14, seed=1, now=SABIT_AN)
    olaylar, _ = _olaylar(tmp_path / "agac")
    modeller = {o["model"] for o in olaylar}

    assert demo.UNPRICED_MODEL in modeller               # rapor "+?" gosterebilsin
    assert len(modeller & {"claude-opus-5", "claude-sonnet-4-5", "claude-haiku-4-5"}) >= 2
    assert any(o["is_sidechain"] for o in olaylar)
    assert [o["cost_usd"] for o in olaylar if o["cost_usd"] is not None] != []  # eski costUSD
    assert ozet["projects"] >= 3 and ozet["files"] >= 2 * ozet["projects"]


def test_token_counts_stay_in_the_documented_ranges(tmp_path: Path):
    demo.generate(tmp_path / "agac", days=14, seed=1, now=SABIT_AN)
    olaylar, _ = _olaylar(tmp_path / "agac")
    for alan, aralik in (("input_tokens", demo.INPUT_TOKENS),
                         ("output_tokens", demo.OUTPUT_TOKENS),
                         ("cache_read_tokens", demo.CACHE_READ_TOKENS)):
        assert all(aralik[0] <= o[alan] <= aralik[1] for o in olaylar), alan
    yazma = [o["cache_write_tokens"] for o in olaylar]
    assert all(o == 0 or demo.CACHE_WRITE_TOKENS[0] <= o <= demo.CACHE_WRITE_TOKENS[1]
               for o in yazma)
    assert 0 in yazma and max(yazma) > 0                 # hem yazan hem yazmayan turlar var
    assert sum(o["cache_read_tokens"] for o in olaylar) > \
           10 * sum(o["input_tokens"] for o in olaylar)  # onbellek agirlikli, gercek trafik gibi


def test_usageless_entries_are_neither_events_nor_errors(tmp_path: Path):
    """Kullanici turlari ve ozet satirlari sessizce atlanir: satir sayisi olaydan buyuk."""
    ozet = demo.generate(tmp_path / "agac", days=14, seed=1, now=SABIT_AN)
    satirlar = sum(len(p.read_text(encoding="utf-8").splitlines())
                   for p in (tmp_path / "agac").rglob("*.jsonl"))
    assert satirlar > ozet["events"] + ozet["malformed_lines"]


# --- zaman: her sey rapor penceresinde -----------------------------------------

@pytest.mark.parametrize("gun", [1, 3, 14])
def test_timestamps_stay_inside_the_report_window(tmp_path: Path, gun: int):
    """Uretecin penceresi raporunkiyle ayni: tam UTC gunleri, bugun dahil, gelecek yok."""
    demo.generate(tmp_path / "agac", days=gun, seed=5, now=SABIT_AN)
    olaylar, _ = _olaylar(tmp_path / "agac")
    baslangic = SABIT_AN.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=gun - 1)
    capa = SABIT_AN.replace(minute=0, second=0, microsecond=0)

    damgalar = [datetime.fromisoformat(o["ts"]) for o in olaylar]
    assert damgalar and all(baslangic <= d <= capa for d in damgalar)
    assert max(damgalar).strftime("%Y-%m-%d") == SABIT_AN.strftime("%Y-%m-%d")  # bugunun satiri


def test_a_window_shorter_than_a_session_still_fits(tmp_path: Path):
    """`--days 1` gunun ilk saatinde: pencere sifir saniye, her sey tam 00:00'a duser.

    Bugunun 00:00'i hem pencerenin basi hem capadir, arada gecmis zaman yoktur: butun
    girdiler ayni ana yigilir. Bozuk degil, dejenere bir pencere — onemli olan hicbir
    damganin bugunun disina (ozellikle gelecege ya da dune) tasmamasi.
    """
    gece = datetime(2026, 8, 19, 0, 30, tzinfo=timezone.utc)  # capa: 00:00, pencere 0 saniye
    ozet = demo.generate(tmp_path / "agac", days=1, seed=11, now=gece)
    olaylar, _ = _olaylar(tmp_path / "agac")
    assert len(olaylar) == ozet["events"] > 0
    assert {o["ts"][:10] for o in olaylar} == {"2026-08-19"}          # tamami bugun
    assert {o["ts"] for o in olaylar} == {"2026-08-19T00:00:00+00:00"}


@pytest.mark.parametrize("saat", [0, 1, 12, 23])
@pytest.mark.parametrize("gun", [1, 14])
def test_the_newest_event_always_lands_on_the_anchor_day(tmp_path: Path, saat: int, gun: int):
    """Regresyon: 00:00-00:59 UTC arasinda en yeni olay DUNE dusuyordu (kuyruk capadan geriye).

    Degismez kural: uretilen en buyuk damganin gunu = capanin gunu, saat kac olursa olsun.
    """
    an = datetime(2026, 8, 19, saat, 40, tzinfo=timezone.utc)
    ozet = demo.generate(tmp_path / f"agac-{saat}-{gun}", days=gun, seed=5, now=an)
    olaylar, _ = _olaylar(tmp_path / f"agac-{saat}-{gun}")
    en_yeni = max(datetime.fromisoformat(o["ts"]) for o in olaylar)

    assert en_yeni.strftime("%Y-%m-%d") == ozet["window_end"] == "2026-08-19"
    assert en_yeni <= an.replace(minute=0)  # gelecege tasmaz


@pytest.mark.parametrize("tohum", [1, 2, 3, 4, 5])
def test_the_newest_event_stays_within_the_recent_tail(tmp_path: Path, tohum: int):
    """Son oturum 'az once' biter: capaya olan mesafe kuyruk suresini asmaz."""
    an = datetime(2026, 8, 19, 12, 0, tzinfo=timezone.utc)
    demo.generate(tmp_path / f"agac{tohum}", days=14, seed=tohum, now=an)
    olaylar, _ = _olaylar(tmp_path / f"agac{tohum}")
    uzaklik = (an - max(datetime.fromisoformat(o["ts"]) for o in olaylar)).total_seconds()
    assert 0 <= uzaklik <= demo.RECENT_TAIL_SECONDS


def test_the_recent_tail_is_not_zero(tmp_path: Path):
    """Kuyruk sifir olsaydi her agacin son olayi tam capaya otururdu: dagilim bekleriz."""
    an = datetime(2026, 8, 19, 12, 0, tzinfo=timezone.utc)
    son_damgalar = set()
    for tohum in range(1, 6):
        demo.generate(tmp_path / f"agac{tohum}", days=14, seed=tohum, now=an)
        olaylar, _ = _olaylar(tmp_path / f"agac{tohum}")
        son_damgalar.add(max(datetime.fromisoformat(o["ts"]) for o in olaylar))
    assert len(son_damgalar) > 1 and min(son_damgalar) < an


# --- uctan uca: uret → yut → raporla -------------------------------------------

def test_generate_then_ingest_then_report_daily(tmp_path: Path, monkeypatch, capsys):
    ozet = demo.generate(tmp_path / "projects", days=14, seed=3)  # gercek saat: pencerede olmali
    monkeypatch.setenv("KOKPIT_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("KOKPIT_CLAUDE_DIR", ozet["out"])

    assert cli.main(["ingest", "--json"]) == 0
    yutum = json.loads(capsys.readouterr().out)["claude"]
    assert yutum["files_loaded"] == ozet["files"] and yutum["files_failed"] == 0
    assert yutum["events_loaded"] == ozet["events"]
    assert yutum["parse_errors"] == ozet["malformed_lines"]

    assert cli.main(["report", "daily", "--json"]) == 0
    rapor = json.loads(capsys.readouterr().out)
    satirlar = rapor["rows"]
    assert rapor["days"] == ozet["days"]                      # varsayilan pencere = 14 gun
    assert sum(r["events"] for r in satirlar) == ozet["events"]  # tek olay bile pencere disinda degil
    assert [r["day"] for r in satirlar] == sorted(r["day"] for r in satirlar)
    # Son satir capanin gunudur; kiyas ureticinin bildirdigi capaya yapilir, o anki duvar
    # saatine degil — test tam gece yarisinda calissa bile kayan bir beklenti olusmaz.
    assert satirlar[-1]["day"] == ozet["window_end"]
    assert satirlar[-1]["cache_share"] > 0.9                  # onbellek agirlikli trafik
    assert any(r["unknown_pricing"] for r in satirlar)        # fiyatsiz model "+?" ile bildirilir


def test_the_unpriced_model_is_planted_not_merely_likely(tmp_path: Path, monkeypatch):
    """Karisimdan cikarilsa bile agacta fiyatsiz bir olay kalir: sans degil, ekili bir girdi.

    Fiyatsiz modelin agirligi %3; 150 olayli bir agacta 'genelde cikar' rastlantidir.
    Modeli karisimdan tamamen silip yine bulmak, ekimin gercekten yapildigini kanitlar.
    """
    monkeypatch.setattr(demo, "MODEL_WEIGHTS",
                        tuple(p for p in demo.MODEL_WEIGHTS if p[0] != demo.UNPRICED_MODEL))
    demo.generate(tmp_path / "agac", days=14, seed=1, now=SABIT_AN)
    olaylar, _ = _olaylar(tmp_path / "agac")
    fiyatsiz = [o for o in olaylar if o["model"] == demo.UNPRICED_MODEL]
    assert len(fiyatsiz) == 1                      # tam olarak ekilen girdi
    assert fiyatsiz[0]["cost_usd"] is None         # kayitli maliyeti yok: rapor onu fiyatlamali


@pytest.mark.parametrize("tohum", [1, 2, 3, 4, 5])
def test_every_tree_shows_the_unpriced_model_in_the_models_report(
        tmp_path: Path, monkeypatch, capsys, tohum: int):
    """Fiyatsiz model rastgele degil, planlanmis: her tohumda rapor '+?' gostermeli."""
    ozet = demo.generate(tmp_path / "projects", days=14, seed=tohum, now=SABIT_AN)
    monkeypatch.setenv("KOKPIT_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("KOKPIT_CLAUDE_DIR", ozet["out"])
    assert cli.main(["ingest"]) == 0
    capsys.readouterr()

    assert cli.main(["report", "models", "--days", "3650"]) == 0
    metin = capsys.readouterr().out
    assert demo.UNPRICED_MODEL in metin
    assert "+?" in metin and "+? = model missing from the pricing table" in metin


# --- betik arayuzu -------------------------------------------------------------

def test_main_prints_where_it_wrote_and_how_much(tmp_path: Path, capsys):
    hedef = tmp_path / "agac"
    assert demo.main(["--out", str(hedef), "--days", "3", "--seed", "7"]) == 0
    cikti = capsys.readouterr().out
    assert str(hedef.resolve()) in cikti and "seed 7" in cikti and "3 days" in cikti
    olaylar, _ = _olaylar(hedef)
    assert f"{len(olaylar)} events" in cikti


def test_main_tells_the_user_to_set_both_env_vars(tmp_path: Path, capsys):
    """Regresyon: yalnizca KOKPIT_CLAUDE_DIR onerilirse demo olaylari gercek ambara duser."""
    assert demo.main(["--out", str(tmp_path / "agac"), "--days", "2"]) == 0
    cikti = capsys.readouterr().out
    assert "KOKPIT_HOME" in cikti and "KOKPIT_CLAUDE_DIR" in cikti
    assert "kokpit ingest" in cikti


def test_bad_window_is_a_friendly_message(tmp_path: Path, capsys):
    assert demo.main(["--out", str(tmp_path / "agac"), "--days", "0"]) == 2
    assert "--days must be >= 1" in capsys.readouterr().err
    assert not (tmp_path / "agac").exists()  # yarim agac birakilmaz


def test_an_absurd_window_is_a_friendly_message_too(tmp_path: Path, capsys):
    """Regresyon: --days 1000000 takvimin disina tasip ham OverflowError dokuyordu."""
    assert demo.main(["--out", str(tmp_path / "agac"), "--days", str(10 ** 6)]) == 2
    hata = capsys.readouterr().err
    assert "--days window is out of range" in hata and hata.count("\n") == 1
    assert not (tmp_path / "agac").exists()
    with pytest.raises(ValueError, match="out of range"):
        demo.generate(tmp_path / "agac", days=10 ** 6, seed=1, now=SABIT_AN)


@pytest.mark.parametrize("gizli", [".claude", ".CLAUDE"])
def test_writing_into_a_real_claude_tree_is_refused(tmp_path: Path, capsys, gizli: str):
    """Kokpit kaynaklarina karsi salt-okunurdur: sahte oturumlar gercek agaca karisamaz."""
    gercek = tmp_path / gizli / "projects"
    with pytest.raises(ValueError, match="refusing to write"):
        demo.generate(gercek, days=3, seed=1, now=SABIT_AN)
    assert demo.main(["--out", str(gercek)]) == 2
    assert "refusing to write" in capsys.readouterr().err
    assert not gercek.exists()


def test_writing_into_the_configured_session_root_is_refused(tmp_path: Path, monkeypatch, capsys):
    """KOKPIT_CLAUDE_DIR nereyi gosteriyorsa orasi gercek kaynaktir: adi .claude olmasa da."""
    kaynak = tmp_path / "ClaudeData" / "projects"
    kaynak.mkdir(parents=True)
    monkeypatch.setenv("KOKPIT_CLAUDE_DIR", str(kaynak))

    for hedef in (kaynak, kaynak / "alt-klasor"):
        with pytest.raises(ValueError, match="KOKPIT_CLAUDE_DIR"):
            demo.generate(hedef, days=3, seed=1, now=SABIT_AN)
    assert demo.main(["--out", str(kaynak), "--force"]) == 2  # --force bu kapiyi acmaz
    assert "refusing to write demo data into KOKPIT_CLAUDE_DIR" in capsys.readouterr().err
    assert list(kaynak.iterdir()) == []

    demo.generate(tmp_path / "baska", days=3, seed=1, now=SABIT_AN)  # disarisi serbest


def test_merging_into_a_dir_that_already_has_sessions_needs_force(tmp_path: Path, capsys):
    """Iki agacin birbirine karismasi sayilari ikiye katlar ve geri ayrilamaz: --force ister."""
    hedef = tmp_path / "agac"
    assert demo.main(["--out", str(hedef), "--days", "3", "--seed", "7"]) == 0
    capsys.readouterr()

    assert demo.main(["--out", str(hedef), "--days", "3", "--seed", "8"]) == 2
    hata = capsys.readouterr().err
    assert "already holds session files" in hata and "--force" in hata

    assert demo.main(["--out", str(hedef), "--days", "3", "--seed", "8", "--force"]) == 0
    assert "session files" in capsys.readouterr().out

    yabanci = tmp_path / "yabanci"  # baska bir aracin yazdigi tek dosya bile yeter
    (yabanci / "alt").mkdir(parents=True)
    (yabanci / "alt" / "oturum.jsonl").write_text("{}\n", encoding="utf-8")
    assert demo.main(["--out", str(yabanci)]) == 2
    assert "already holds session files" in capsys.readouterr().err


# --- belgelenmis tarif ---------------------------------------------------------

@pytest.mark.parametrize("belge", ["README.md", "AGENTS.md", "docs/gece-raporu.md"])
def test_the_documented_demo_recipe_sets_both_env_vars(belge: str):
    """Regresyon: tarif yalnizca KOKPIT_CLAUDE_DIR ayarliyordu.

    O halde sahte olaylar gercek ambara (`~/.kokpit/kokpit.duckdb`) yazilir ve orada
    kalir: budama tarama kokune gore calisir, gercek veriye donunce demo satirlarinin
    koku artik taranmiyordur. Yutum komutundan once iki degisken de gecmeli.
    """
    metin = (URETEC.parents[1] / belge).read_text(encoding="utf-8")
    tarif = metin[metin.rindex("demo_data.py"):]        # demo tarifinin bulundugu blok
    ilk_yutum = tarif.index("kokpit ingest")
    assert "KOKPIT_HOME" in tarif[:ilk_yutum], belge
    assert "KOKPIT_CLAUDE_DIR" in tarif[:ilk_yutum], belge


# --- demo isareti: yutum uyarabilsin ------------------------------------------

def test_every_tree_is_marked_as_demo_data(tmp_path: Path):
    ozet = demo.generate(tmp_path / "agac", days=3, seed=1, now=SABIT_AN)
    isaret = Path(ozet["out"]) / demo.DEMO_MARKER_NAME
    metin = isaret.read_text(encoding="utf-8")
    assert isaret.is_file() and "KOKPIT_HOME" in metin and "KOKPIT_ALLOW_DEMO" in metin
    assert demo.DEMO_MARKER_NAME == paths.DEMO_MARKER_NAME  # ureteci ve okuyucu ayni adi bilir
    assert paths.demo_marker(Path(ozet["out"])) == isaret.resolve()
    assert paths.demo_marker(tmp_path) is None              # isaret asagida aranmaz
