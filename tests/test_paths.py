"""Yol cozumu: her sey KOKPIT_HOME altina yazilir, kaynak koku salt-okunur okunur."""
from pathlib import Path

from kokpit import paths


def _fake_home(monkeypatch, tmp_path: Path) -> Path:
    """Path.home()'u tmp'ye baglar: test gercek ev klasorunde dosya olusturmasin."""
    ev = tmp_path / "ev"
    ev.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: ev))
    return ev


def test_env_values_are_used_when_set(tmp_path: Path, monkeypatch):
    _fake_home(monkeypatch, tmp_path)
    monkeypatch.setenv("KOKPIT_HOME", str(tmp_path / "veri"))
    monkeypatch.setenv("KOKPIT_CLAUDE_DIR", str(tmp_path / "oturumlar"))
    assert paths.kokpit_home() == tmp_path / "veri"
    assert paths.runlog_path() == tmp_path / "veri" / "runlog.jsonl"
    assert paths.db_path() == tmp_path / "veri" / "kokpit.duckdb"
    assert paths.claude_projects_dir() == tmp_path / "oturumlar"
    assert (tmp_path / "veri").is_dir()  # yazma klasoru talep uzerine acilir


def test_unset_env_falls_back_to_the_home_directory(tmp_path: Path, monkeypatch):
    ev = _fake_home(monkeypatch, tmp_path)
    monkeypatch.delenv("KOKPIT_HOME", raising=False)
    monkeypatch.delenv("KOKPIT_CLAUDE_DIR", raising=False)
    assert paths.kokpit_home() == ev / ".kokpit"
    assert paths.claude_projects_dir() == ev / ".claude" / "projects"


def test_empty_env_value_is_unset_not_the_current_directory(tmp_path: Path, monkeypatch):
    """Regresyon: `set KOKPIT_HOME=` bos degeri cwd'ye cozuluyor, dosyalar oraya dokuluyordu."""
    ev = _fake_home(monkeypatch, tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("KOKPIT_HOME", "")
    monkeypatch.setenv("KOKPIT_CLAUDE_DIR", "")
    assert paths.kokpit_home() == ev / ".kokpit"
    assert paths.claude_projects_dir() == ev / ".claude" / "projects"
    assert not (tmp_path / "runlog.jsonl").exists()
    assert list(tmp_path.iterdir()) == [ev]  # cwd'ye hicbir sey yazilmadi
