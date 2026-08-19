"""Kayitli sahte `claude`: testler gercek binary'yi (ve agi) asla kullanmaz.

`KOKPIT_CLAUDE_BIN='["<python>", "<bu dosya>"]'` ile calistirilir. Davranisi istemin
icindeki FAKE:* isaretleri belirler; boylece her deneme senaryosu (pass/fail/error)
tek sahte ile kaydedilebilir. Cikti, `claude -p --output-format json` belgesinin
sekline sadik kalir; test dogrulayabilsin diye `fake_argv` ve `fake_cwd_files`
alanlarini da tasir (ayristirici bilinmeyen alanlari zaten yok sayar).
"""
import json
import os
import sys
import time


def main() -> int:
    argv = sys.argv[1:]
    if "--version" in argv:
        print("9.9.9 (fake-claude)")
        return 0
    prompt = sys.stdin.buffer.read().decode("utf-8")
    if "FAKE:SLEEP" in prompt:
        time.sleep(30)
    if "FAKE:BADJSON" in prompt:
        print("this is not { json")
        return 0
    if "FAKE:EXIT3" in prompt:
        print("boom", file=sys.stderr)
        return 3
    if "FAKE:ISERROR" in prompt:
        print(json.dumps({"type": "result", "is_error": True, "result": "",
                          "session_id": "fake-err"}))
        return 0
    result = "tamam"
    marker = "FAKE:ECHO "
    if marker in prompt:
        result = prompt.split(marker, 1)[1].strip()
    model = argv[argv.index("--model") + 1] if "--model" in argv else "fake-model"
    doc = {
        "type": "result", "subtype": "success", "is_error": False,
        "result": result, "session_id": "fake-sess-0001", "num_turns": 1,
        "usage": {"input_tokens": 100, "output_tokens": 25,
                  "cache_read_input_tokens": 700, "cache_creation_input_tokens": 10},
        "model": model,
        "fake_argv": argv,
        "fake_cwd_files": sorted(os.listdir(".")),
    }
    if "FAKE:NOCOST" not in prompt:
        doc["total_cost_usd"] = 0.0123
    print(json.dumps(doc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
