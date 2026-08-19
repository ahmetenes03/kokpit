import hashlib
from pathlib import Path

from kokpit import claude_sessions as cs

FIXTURES = Path(__file__).parent / "fixtures" / "claude_projects"
ORNEK_DIR = FIXTURES / "-home-user-projeler-ornek"
DENEME_DIR = FIXTURES / "-home-user-projeler-deneme"

NORMAL = ORNEK_DIR / "oturum-aaaa1111.jsonl"      # message.usage, temiz
LEGACY = ORNEK_DIR / "oturum-bbbb2222.jsonl"      # top-level usage + costUSD + bozuk satir
KARISIK = DENEME_DIR / "oturum-cccc3333.jsonl"    # tip cesitliligi + JSON-ama-obje-degil satir


def _by_id(events: list[dict]) -> dict[str, dict]:
    return {e["event_id"]: e for e in events}


# --- scan_projects_dir -------------------------------------------------------

def test_scan_finds_only_jsonl_sorted_by_path():
    files = cs.scan_projects_dir(FIXTURES)
    assert files == [KARISIK, NORMAL, LEGACY]  # deneme < ornek, sonra dosya adi
    assert all(p.suffix == ".jsonl" for p in files)


def test_scan_missing_root_is_empty_not_fatal(tmp_path: Path):
    assert cs.scan_projects_dir(tmp_path / "hic-yok") == []


def test_scan_root_that_is_a_file_is_empty(tmp_path: Path):
    f = tmp_path / "root.jsonl"
    f.write_text("{}\n", encoding="utf-8")
    assert cs.scan_projects_dir(f) == []


def test_scan_empty_dir_is_empty(tmp_path: Path):
    (tmp_path / "bos").mkdir()
    assert cs.scan_projects_dir(tmp_path / "bos") == []


# --- project_name_from_path --------------------------------------------------

def test_project_name_is_first_component_under_root():
    assert cs.project_name_from_path(NORMAL, FIXTURES) == "-home-user-projeler-ornek"
    assert cs.project_name_from_path(KARISIK, FIXTURES) == "-home-user-projeler-deneme"


def test_project_name_handles_nested_and_direct_and_outside(tmp_path: Path):
    root = tmp_path / "projects"
    (root / "-proje-a" / "alt").mkdir(parents=True)
    nested = root / "-proje-a" / "alt" / "s.jsonl"
    direct = root / "s.jsonl"
    for p in (nested, direct):
        p.write_text("{}\n", encoding="utf-8")
    assert cs.project_name_from_path(nested, root) == "-proje-a"  # sadece ilk bilesen
    assert cs.project_name_from_path(direct, root) == ""          # proje klasoru yok
    assert cs.project_name_from_path(tmp_path / "baska" / "s.jsonl", root) == ""
    assert cs.project_name_from_path(root, root) == ""            # root'un kendisi


def test_project_name_tolerates_relative_root(tmp_path: Path, monkeypatch):
    root = tmp_path / "projects"
    (root / "-proje-b").mkdir(parents=True)
    f = root / "-proje-b" / "s.jsonl"
    f.write_text("{}\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert cs.project_name_from_path(f, Path("projects")) == "-proje-b"


# --- iter_session_events: sayilar --------------------------------------------

def test_normal_file_counts():
    events, errors = cs.iter_session_events(NORMAL)
    assert (len(events), errors) == (3, 0)  # user + summary + bos satir sayilmaz


def test_legacy_file_counts_one_malformed_line():
    events, errors = cs.iter_session_events(LEGACY)
    assert (len(events), errors) == (3, 1)  # usage:null olan satir hata degil, atlanir


def test_karisik_file_counts_json_that_is_not_an_object_as_error():
    events, errors = cs.iter_session_events(KARISIK)
    assert (len(events), errors) == (2, 1)


def test_usageless_entries_are_skipped_not_errors():
    events, _ = cs.iter_session_events(NORMAL)
    ids = _by_id(events)
    assert "aaaa1111-0001" not in ids  # user turn
    assert all(e["entry_type"] == "assistant" for e in events)
    events, _ = cs.iter_session_events(KARISIK)
    ids = _by_id(events)
    assert "cccc3333-0001" not in ids and "cccc3333-0003" not in ids  # user + system


def test_parsing_is_deterministic_and_repeatable():
    first = cs.iter_session_events(LEGACY)
    second = cs.iter_session_events(LEGACY)
    assert first == second


def test_every_event_has_the_documented_field_set():
    for path in cs.scan_projects_dir(FIXTURES):
        events, _ = cs.iter_session_events(path)
        for e in events:
            assert tuple(e.keys()) == cs.EVENT_FIELDS


# --- iter_session_events: alan cikarimi --------------------------------------

def test_message_usage_extraction_exact_values():
    events, _ = cs.iter_session_events(NORMAL)
    e = _by_id(events)["aaaa1111-0002"]
    assert e == {
        "event_id": "aaaa1111-0002",
        "session_id": "oturum-aaaa1111",
        "ts": "2026-08-17T09:00:12+00:00",
        "model": "claude-opus-5",
        "role": "assistant",
        "entry_type": "assistant",
        "input_tokens": 12,
        "output_tokens": 340,
        "cache_read_tokens": 18000,
        "cache_write_tokens": 250,
        "cost_usd": None,
        "is_sidechain": False,
        "cwd": "/home/user/projeler/ornek",
    }


def test_sidechain_flag_true_and_default_false():
    events, _ = cs.iter_session_events(NORMAL)
    ids = _by_id(events)
    assert ids["aaaa1111-0004"]["is_sidechain"] is True
    assert ids["aaaa1111-0003"]["is_sidechain"] is False  # anahtar hic yok → False


def test_top_level_usage_and_model_and_numeric_cost():
    events, _ = cs.iter_session_events(LEGACY)
    e = _by_id(events)["bbbb2222-0001"]
    assert e["model"] == "claude-sonnet-4-5"  # entry.model, message yok
    assert e["cost_usd"] == 0.0123
    assert (e["input_tokens"], e["output_tokens"]) == (40, 900)
    assert (e["cache_read_tokens"], e["cache_write_tokens"]) == (5000, 1200)
    assert e["role"] == ""  # message yok → rol bilinmiyor


def test_naive_timestamp_treated_as_utc():
    events, _ = cs.iter_session_events(LEGACY)
    assert _by_id(events)["bbbb2222-0001"]["ts"] == "2026-08-17T10:15:30+00:00"


def test_offset_timestamp_normalized_to_utc():
    events, _ = cs.iter_session_events(KARISIK)
    ids = _by_id(events)
    assert ids["cccc3333-0002"]["ts"] == "2026-08-18T09:30:05+00:00"  # +03:00 → UTC
    assert ids["cccc3333-0004"]["ts"] == "2026-08-18T09:31:00+00:00"


def test_missing_model_and_non_numeric_cost():
    events, _ = cs.iter_session_events(LEGACY)
    e = _by_id(events)["bbbb2222-0003"]
    assert e["model"] == ""          # ne message.model ne entry.model
    assert e["cost_usd"] is None     # costUSD "0.02" string → guvenilmez, None
    assert e["output_tokens"] == 210


def test_missing_uuid_and_session_id_fall_back():
    events, _ = cs.iter_session_events(LEGACY)
    fallback = [e for e in events if not e["event_id"].startswith("bbbb2222-")]
    assert len(fallback) == 1
    e = fallback[0]
    assert e["session_id"] == "oturum-bbbb2222"  # dosya adi (stem)
    raw = [ln for ln in LEGACY.read_text(encoding="utf-8").splitlines() if '"input_tokens":11' in ln][0]
    beklenen = "ln-" + hashlib.sha256(raw.strip().encode("utf-8")).hexdigest()[:16]
    assert e["event_id"] == beklenen  # satir hash'i, deterministik


def test_token_values_coerced_and_missing_fields_zero():
    events, _ = cs.iter_session_events(KARISIK)
    e = _by_id(events)["cccc3333-0002"]
    assert e["input_tokens"] == 7        # "7" string olarak gelmisti
    assert e["output_tokens"] == 0       # anahtar yok
    assert e["cache_read_tokens"] == 2048
    assert e["cache_write_tokens"] == 0


def test_empty_usage_dict_still_yields_zero_event():
    events, _ = cs.iter_session_events(KARISIK)
    e = _by_id(events)["cccc3333-0004"]
    assert (e["input_tokens"], e["output_tokens"]) == (0, 0)
    assert (e["cache_read_tokens"], e["cache_write_tokens"]) == (0, 0)
    assert e["cost_usd"] is None  # costUSD: null
    assert e["model"] == "claude-haiku-4-5" and e["is_sidechain"] is True


def test_cwd_present_or_empty_string():
    events, _ = cs.iter_session_events(LEGACY)
    ids = _by_id(events)
    assert ids["bbbb2222-0001"]["cwd"] == "/home/user/projeler/ornek"
    yoksuz = [e for e in events if e["event_id"].startswith("ln-")][0]
    assert yoksuz["cwd"] == ""  # cwd anahtari hic yok


# --- dayaniklilik ------------------------------------------------------------

def test_missing_file_returns_empty_without_error():
    assert cs.iter_session_events(Path("/tmp/kokpit-yok-boyle-bir-dosya.jsonl")) == ([], 0)


def test_empty_and_whitespace_only_file_returns_empty(tmp_path: Path):
    p = tmp_path / "bos.jsonl"
    p.write_text("\n   \n\n", encoding="utf-8")
    assert cs.iter_session_events(p) == ([], 0)


def test_garbage_file_never_raises(tmp_path: Path):
    p = tmp_path / "bozuk.jsonl"
    p.write_bytes(b"\x00\xff not json\n{\"yarim\": \n42\n\"metin\"\n")
    events, errors = cs.iter_session_events(p)
    assert events == [] and errors == 4  # her satir hatali, hicbiri exception degil


def test_unknown_fields_are_ignored(tmp_path: Path):
    p = tmp_path / "gelecek-surum.jsonl"
    p.write_text(
        '{"type":"assistant","uuid":"x-1","sessionId":"s","timestamp":"2026-08-19T00:00:00Z",'
        '"yeniAlan":{"a":1},"message":{"role":"assistant","model":"m","usage":'
        '{"input_tokens":1,"output_tokens":2,"cache_read_input_tokens":3,'
        '"cache_creation_input_tokens":4,"server_tool_use":{"web_search_requests":9}}}}\n',
        encoding="utf-8",
    )
    events, errors = cs.iter_session_events(p)
    assert errors == 0 and len(events) == 1
    assert tuple(events[0].keys()) == cs.EVENT_FIELDS
    assert events[0]["cache_write_tokens"] == 4


def test_weird_types_do_not_crash(tmp_path: Path):
    p = tmp_path / "tipler.jsonl"
    p.write_text(
        '{"uuid":42,"sessionId":null,"timestamp":1755590400,"type":["assistant"],'
        '"cwd":7,"isSidechain":"evet","costUSD":true,'
        '"message":["liste"],"usage":{"input_tokens":true,"output_tokens":"abc"}}\n',
        encoding="utf-8",
    )
    events, errors = cs.iter_session_events(p)
    assert errors == 0 and len(events) == 1
    e = events[0]
    assert e["event_id"].startswith("ln-")   # uuid str degil → hash
    assert e["session_id"] == "tipler"       # dosya adi
    assert e["ts"] == ""                     # str olmayan timestamp
    assert e["entry_type"] == "" and e["cwd"] == "" and e["model"] == ""
    assert e["is_sidechain"] is True         # truthy string
    assert e["cost_usd"] is None             # bool sayi sayilmaz
    assert (e["input_tokens"], e["output_tokens"]) == (0, 0)


def test_non_finite_numbers_are_unknown_not_a_crash(tmp_path: Path):
    """Regresyon: JSON'un NaN/Infinity sozde-degerleri $nan maliyet ve OverflowError uretiyordu."""
    p = tmp_path / "nan.jsonl"
    p.write_text(
        '{"uuid":"n-1","costUSD":NaN,"usage":{"input_tokens":5}}\n'
        '{"uuid":"n-2","costUSD":Infinity,"usage":{"input_tokens":5}}\n'
        '{"uuid":"n-3","costUSD":0.5,"usage":{"input_tokens":Infinity,'
        '"output_tokens":NaN,"cache_read_input_tokens":"1e999"}}\n',
        encoding="utf-8",
    )
    events, errors = cs.iter_session_events(p)
    assert errors == 0 and len(events) == 3  # hicbiri dusmez
    e = _by_id(events)
    assert e["n-1"]["cost_usd"] is None and e["n-2"]["cost_usd"] is None  # fiyatlanmamis sayilir
    assert e["n-3"]["cost_usd"] == 0.5
    assert (e["n-3"]["input_tokens"], e["n-3"]["output_tokens"]) == (0, 0)
    assert e["n-3"]["cache_read_tokens"] == 0  # sonsuza tasan metin de 0


def test_unparseable_timestamp_kept_as_is(tmp_path: Path):
    p = tmp_path / "zaman.jsonl"
    p.write_text(
        '{"uuid":"z-1","timestamp":"dun aksam","usage":{"input_tokens":1}}\n',
        encoding="utf-8",
    )
    events, _ = cs.iter_session_events(p)
    assert events[0]["ts"] == "dun aksam"  # veri kaybetme, oldugu gibi tasi
