# Changelog

Biçim: [Keep a Changelog](https://keepachangelog.com/tr/1.1.0/),
sürümleme: [Semantic Versioning](https://semver.org/lang/tr/).

## [Yayınlanmamış]

### Eklendi
- Dokümantasyon: `README.md`, `AGENTS.md`, `docs/kurulum-windows.md`, `docs/mimari.md`,
  bu dosya.

## [0.2.0] - 2026-08-19

Claude Code oturum yutumu, DuckDB ambarı ve raporlar (M2-M4).

### Eklendi
- `claude_sessions.py`: Claude Code oturum JSONL ayrıştırıcısı; şema kaymasına toleranslı,
  13 alanlık `EVENT_FIELDS` sözleşmesi, UTC'ye normalize zaman damgası.
- `warehouse.py`: DuckDB ambarı — `raw_claude_events`, `fact_runs`, `ingest_files`;
  şema `EVENT_FIELDS`'ten türetilir, böylece ayrıştırıcı ile tablo arasında kayma olamaz.
- Artımlı ve idempotent yutum: dosya başına `(mtime_ns, size)` watermark'ı, yeniden
  yükleme tek işlemde DELETE+INSERT.
- `pricing.py`: elle düzenlenebilir fiyat tablosu (USD / 1M token), en uzun anahtar
  eşleşmesi, bilinmeyen model için tahmin üretmeme.
- `reports.py`: `daily`, `models`, `projects`, `runs_overview`; SQL'de agrega, Python'da
  fiyatlama, JSON'a hazır düz sözlükler.
- CLI: `kokpit ingest` ve `kokpit report daily|models|projects|runs`, hepsi `--json`
  destekli; `--days` ile tam UTC gün penceresi.
- `KOKPIT_CLAUDE_DIR` ortam değişkeni ve `kokpit ingest --claude-dir` ile kaynak kökü
  değiştirilebilir.
- Sentetik oturum fikstürleri (`tests/fixtures/claude_projects/`); depoda gerçek veri yok.

### Değişti
- Zaman damgası okunamayan satırlar artık düşürülmüyor: ambara `NULL` olarak giriyor ve
  raporlarda `unknown-date` kovasında görünüyor.

### Notlar
- Kayıtlı (`costUSD`) ve tahmini maliyet hiçbir yerde toplanmadan karıştırılmaz; raporda
  `~` tahmin içerdiğini, `+?` bir kısmın hiç fiyatlanamadığını gösterir.
- Fiyat tablosu **yaklaşıktır** (Ağustos 2026 anlık görüntüsü) ve kullanıcının elle
  güncellemesi beklenir; kokpit ağa çıkmaz.
- Şema göçü yok: `EVENT_FIELDS` büyürse mevcut `kokpit.duckdb` silinip yeniden yutulmalı.

## [0.1.0] - 2026-08-19

İskelet ve runlog (M1).

### Eklendi
- Depo iskeleti, `SPEC.md`, `FEATURES.json`, `PROGRESS.md` çalışma düzeni.
- `paths.py`: tüm yol çözümü tek yerde; `KOKPIT_HOME` (varsayılan `~/.kokpit`).
- `runlog.py`: `RunRecord` veri sınıfı, ekleme-tek-yönlü JSONL runlog, `--since`
  ayrıştırma (`7d`/`24h`/`90m`), özet toplama.
- CLI: `kokpit log`, `kokpit runs`, `kokpit summary` (`--json` destekli).
- Bozuk satır toleransı: okunamayan satırlar sayılır ve atlanır, asla çökme sebebi olmaz.
