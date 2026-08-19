# Gece İnşası — İlerleme Günlüğü

Kurallar: her dilimde (1) FEATURES.json'dan sıradaki failing özellik, (2) test-önce yaklaşım,
(3) `python -m pytest -q` yeşil olmadan feature "passing" yapılmaz, (4) her dilim commit'lenir,
(5) bu dosyaya 2-4 satır işlenir. Kullanıcının makinesine/vault'una ASLA dokunulmaz — her şey sandbox'ta.
Bitiş: tüm özellikler passing VEYA İstanbul ~07:30 (UTC 04:30) → final inceleme + zip + gece raporu + döngüyü durdur.

## 2026-08-19 00:2x UTC+3 — Dilim 1 (M1)
- Repo iskeleti + SPEC.md + FEATURES.json kuruldu.
- runlog modülü: append/read/summarize + since filtresi; bozuk satır toleransı.
- CLI: `kokpit log|runs|summary` (--json destekli). 8 test yeşil. Duman testi geçti.
- Commit: 246df53. Sıradaki: M2 Claude Code oturum ayrıştırıcı (önce sentetik fikstürler).
