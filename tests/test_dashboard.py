"""Pano: saf render fonksiyonu (geometri, kaçış, dürüstlük işaretleri) + CLI davranışı.

`dashboard.render` saf bir fonksiyondur: export belgesi girer, HTML metni çıkar.
Testler belgeyi elle kurar (kaçış/uç durumlar) ya da fikstürlerden geçirir (bütünlük).
"""
import json
from pathlib import Path

import pytest

from kokpit import cli
from kokpit import dashboard as dp
from kokpit import reports as rp
from kokpit import warehouse as wh

FIXTURES = Path(__file__).parent / "fixtures" / "claude_projects"


def _gun(gun: str, **kw) -> dict:
    satir = {"day": gun, "events": 10, "input_tokens": 100, "output_tokens": 500,
             "cache_read": 9_900, "cache_write": 40, "cache_share": 0.99,
             "recorded_cost": 0.0, "estimated_cost": 0.05, "total_cost": 0.05,
             "total_cost_display": "~$0.0500", "unknown_pricing": False,
             "unpriced_events": 0}
    satir.update(kw)
    return satir


def _belge(daily=None, models=None, projects=None, runs=None) -> dict:
    return {"generated_at": "2026-08-19T12:00:00+00:00", "kokpit_version": "0.3.0",
            "days": 30, "reports": {"daily": daily or [], "models": models or [],
                                    "projects": projects or [],
                                    "runs": runs or [{"runs": 0, "self_runs": 0}]}}


# --- render: yapi ve geometri --------------------------------------------------

def test_render_is_a_complete_standalone_page():
    html = dp.render(_belge(daily=[_gun("2026-08-18"), _gun("2026-08-19")]))
    assert html.startswith("<!doctype html>") and html.rstrip().endswith("</html>")
    assert '<meta charset="utf-8">' in html
    assert "Kokpit — pano" in html
    assert "http" not in html.split("</title>")[1]  # dis kaynak yok: ag istegi yok
    assert "prefers-color-scheme: dark" in html     # koyu tema secilmis, cevrilmis degil


def test_render_draws_one_column_per_day_and_skips_unknown_date():
    gunler = [_gun("2026-08-17"), _gun("2026-08-18"), _gun("2026-08-19"),
              _gun("unknown-date")]
    html = dp.render(_belge(daily=gunler))
    assert html.count('class="bar"') == 3          # tarihsiz satir cizilmez
    assert "1 satır tarihsiz" in html              # ama sessizce de kaybolmaz
    assert ">unknown-date<" in html                # tablo ikizinde durur


def test_render_charts_carry_tooltips_tables_and_focus():
    html = dp.render(_belge(
        daily=[_gun("2026-08-19", events=18)],
        models=[{"model": "claude-opus-5", "events": 3, "input_tokens": 24,
                 "output_tokens": 460, "cache_read": 41_048, "cache_write": 250,
                 "total_cost": 0.0337, "total_cost_display": "~$0.0337",
                 "unknown_pricing": False}],
        projects=[{"project": "-c-projeler-ornek", "sessions": 2, "events": 5,
                   "input_tokens": 50, "output_tokens": 900, "total_cost": 0.01,
                   "total_cost_display": "$0.0100", "unknown_pricing": False}]))
    assert "18 olay" in html                        # tooltip metni marka gomulu
    assert html.count('tabindex="0"') >= 3          # klavye odagi da ayni bilgiyi verir
    assert html.count("<details>") >= 3             # her grafigin tablo ikizi var
    assert "claude-opus-5" in html and "-c-projeler-ornek" in html


def test_render_empty_document_says_what_to_do_and_never_crashes():
    html = dp.render(_belge())
    assert "kokpit ingest" in html and "<svg" not in html
    assert dp.render({}).startswith("<!doctype html>")  # bos sozlukte bile sayfa cikar


def test_render_escapes_hostile_names_everywhere():
    """Proje/model adi veridir: veri sayfaya script enjekte edemez."""
    saldiri = '<script>alert(1)</script>"onmouseover="x'
    html = dp.render(_belge(
        models=[{"model": saldiri, "events": 1, "input_tokens": 1, "output_tokens": 1,
                 "cache_read": 0, "cache_write": 0, "total_cost": 5.0,
                 "total_cost_display": "$5.0000", "unknown_pricing": False}],
        projects=[{"project": saldiri, "sessions": 1, "events": 1, "input_tokens": 1,
                   "output_tokens": 1, "total_cost": 1.0,
                   "total_cost_display": "$1.0000", "unknown_pricing": False}]))
    assert "<script>alert" not in html
    assert '"onmouseover=' not in html.replace("&quot;onmouseover=", "")


def test_render_repeats_the_honesty_markers_never_rederives():
    gunler = [_gun("2026-08-19", recorded_cost=0.1, estimated_cost=0.2, total_cost=0.3,
                   total_cost_display="~$0.3000+?", unknown_pricing=True)]
    html = dp.render(_belge(daily=gunler))
    assert "~$0.3000+?" in html                     # gunun kendi isareti aynen
    assert "~$0.3000+?" in html.split('class="kpis"')[1].split('class="card"')[0]
    assert "fiyatlanamayan model" in html           # dipnot aciklamasi sayfada


def test_render_kpis_from_fixture_pipeline(tmp_path: Path):
    """Fikstur→ambar→export→render zinciri: KPI'lar rapordan turetilir, uydurulmaz."""
    con = wh.connect(tmp_path / "k.duckdb")
    wh.ingest_claude(con, FIXTURES)
    belge = rp.export_document(con, 3650)  # fiksturlerin sabit tarihleri pencereye girsin
    con.close()
    html = dp.render(belge)
    toplam_olay = sum(r["events"] for r in belge["reports"]["daily"])
    assert f">{toplam_olay}<" in html.replace(",", "")  # olay KPI degeri
    assert html.count('class="bar"') >= len(
        [r for r in belge["reports"]["daily"] if r["day"] != "unknown-date"])


def test_nice_scale_tops_are_clean_and_cover_the_max():
    for degeri in (0.0037, 0.41, 7, 950, 123456):
        top, ticks = dp._nice_scale(degeri)
        assert top >= degeri and ticks[0] == 0.0 and ticks[-1] == pytest.approx(top)
    assert dp._nice_scale(0) == (1.0, [0.0])        # veri yokken de olcek gecerli


def test_compact_figures_follow_the_stat_tile_contract():
    assert dp._compact(1284) == "1,284"
    assert dp._compact(12_900) == "12.9K"
    assert dp._compact(4_200_000) == "4.2M"
    assert dp._compact(None) == "0"


# --- CLI ----------------------------------------------------------------------

def _env(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setenv("KOKPIT_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("KOKPIT_CLAUDE_DIR", str(FIXTURES))
    return tmp_path / "home"


def test_cli_dashboard_writes_the_page_atomically(tmp_path: Path, monkeypatch, capsys):
    home = _env(tmp_path, monkeypatch)
    assert cli.main(["ingest", "--no-self-log"]) == 0
    capsys.readouterr()
    assert cli.main(["dashboard"]) == 0
    cikti = capsys.readouterr().out
    hedef = home / "dashboard.html"
    assert hedef.exists() and str(hedef) in cikti and "bytes" in cikti
    assert list(home.glob("*.tmp")) == []           # gecici dosya kalmaz
    icerik = hedef.read_text(encoding="utf-8")
    assert icerik.startswith("<!doctype html>") and "Kokpit" in icerik

    ozel = tmp_path / "alt" / "pano.html"
    assert cli.main(["dashboard", "--out", str(ozel), "--days", "7"]) == 0
    capsys.readouterr()
    assert ozel.exists()


def test_cli_dashboard_is_read_only_and_validates_days(tmp_path: Path, monkeypatch, capsys):
    home = _env(tmp_path, monkeypatch)
    assert cli.main(["dashboard"]) == 0             # bos ambar: sayfa yine cikar
    capsys.readouterr()
    assert not (home / "runlog.jsonl").exists()     # export gibi: kosu kaydi yazmaz

    assert cli.main(["dashboard", "--days", "0"]) == 2
    assert "days must be >= 1" in capsys.readouterr().err


def test_cli_dashboard_open_uses_the_browser(tmp_path: Path, monkeypatch, capsys):
    _env(tmp_path, monkeypatch)
    acilan: list[str] = []
    import webbrowser
    monkeypatch.setattr(webbrowser, "open", lambda url: acilan.append(url) or True)
    assert cli.main(["dashboard", "--open"]) == 0
    capsys.readouterr()
    assert len(acilan) == 1 and acilan[0].startswith("file:")
