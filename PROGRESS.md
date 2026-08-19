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

## 00:1x UTC — Dilim 2 (M2) — Opus uyguladı, Fable doğruladı
- claude_sessions.py: savunmacı parser; EVENT_FIELDS sabit sözleşmesi (13 alan), UTC-normalize ts.
- 3 sentetik fikstür dosyası + 29 test; toplam 37 test yeşil (bağımsız doğrulandı).
- Karar notu: costUSD yalnız gerçek sayı kabul (tahmini-vs-kayıtlı maliyet dürüstlüğü için).
- Sıradaki: M3 DuckDB ambarı (Opus'a devredilecek, watermark + idempotent yükleme).

## 00:3x UTC — Dilim 3 (M3) — Opus uyguladı, Fable doğruladı+hijyen
- warehouse.py: EVENT_FIELDS'ten türetilen şema (drift imkansız), TRY_CAST ts, dosya-başına atomik yükleme, watermark.
- 20 yeni test (mutasyon-kontrollü: 6 tohum hata, 6'sı yakalandı); toplam 57 yeşil.
- Fable hijyen: .gitignore eklendi, pyc'ler repo dışına, test kaynak sızıntısı düzeltildi (-W error temiz).
- M4 için kritik not: TIMESTAMPTZ'yi Python'a materialize etme (pytz tuzağı) → raporlar strftime/::VARCHAR kullanacak.

## 01:1x UTC — Dilim 4 (M4) — Opus uyguladı (13/13 mutasyon yakalandı), Fable doğruladı
- pricing.py (tahmini/kayıtlı maliyet ayrımı dürüst), reports.py (SQL agregat + Python fiyatlama),
  CLI: ingest + report daily|models|projects|runs (--json). 96 test yeşil.
- Uçtan uca duman: fikstürlerle ingest→rapor zinciri çalışıyor; cache_share ~%99 (gerçekçi!).
- Sıradaki: M5 docs + bağımsız çekişmeli inceleme + gece raporu/teslim paketi.
