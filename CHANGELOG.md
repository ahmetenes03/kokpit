# Changelog

Biçim: [Keep a Changelog](https://keepachangelog.com/tr/1.1.0/),
sürümleme: [Semantic Versioning](https://semver.org/lang/tr/).

## [Yayınlanmamış]

(boş)

## [0.3.0] - 2026-08-19

Pano, eval koşucusu v0, dışa aktarma ve ambar bakımı.

### Eklendi
- **`kokpit dashboard`** — export belgesini kendi kendine yeten tek bir HTML sayfasına
  çevirir: inline SVG grafikler Python tarafında üretilir (geometri pytest ile test
  edilir), veri/stil/tooltip betiği gömülüdür, hiçbir dış istek yoktur. Dört KPI kutusu,
  günlük maliyet sütunları, cache payı çizgisi, model/proje maliyet çubukları; her
  grafiğin `tablo` ikizi ve hover/klavye tooltip'i var. Maliyet işaretleri (`~`, `+?`)
  raporlardan aynen taşınır; veriden gelen her metin HTML-kaçışlıdır (oturum dosyası
  sayfaya script enjekte edemez). Açık/koyu tema sistem tercihini izler. `export` gibi
  salt-okunur ve atomik; `--days`, `--out`, `--open`.
- **Eval koşucusu v0** (`kokpit eval run|list`, `kokpit report evals`): depodaki golden
  set (`evals/tasks/`, vaka = `task.md` + `meta.json` + `expected/assertions.json` —
  YAML yerine JSON, stdlib kuralı) `claude -p --output-format json` alt süreçleriyle
  koşulur ve deterministik notlayıcılarla puanlanır (`exit_code`, `contains`,
  `not_contains`, `regex`; CRLF/LF normalize edilir). SPEC'e yazılmış **tek bilinçli
  istisna**: modeli çağıran tek yüzey budur, testler asla gerçek binary koşmaz
  (`KOKPIT_CLAUDE_BIN` + `tests/fake_claude.py`). `pass`/`fail`/`error` ayrı tutulur;
  deneme başına satır `fact_eval_results`'a (`EVAL_RESULT_FIELDS` sözleşmesinden
  türetilen DDL) ve runlog'a (`agent="kokpit-eval"`, sahibin oranlarına karışmaz —
  `SELF_AGENTS`) yazılır. Çıktılar `$KOKPIT_HOME/evals/runs/<ts>/` altına gider;
  rapor `pass_rate` + `pass^k` (k görünür) + yalnız kayıtlı maliyet taşır.
  `--dry-run`, `--task`, `--trials`, `--model`, `--tasks-dir`/`KOKPIT_EVALS_DIR`,
  `--no-self-log`. İki örnek şablon vaka ve `evals/README.md` depoda.
- **Şema göçü** — ambar, sözleşme büyüdü diye silinmek zorunda değil: `connect` eksik
  sütunları `ALTER TABLE` ile yerinde ekler; `raw_claude_events` sütun kazandıysa
  watermark'lar sıfırlanır ve sonraki yutum tüm dosyaları yeniden okuyup yeni sütunları
  doldurur (kaynaklar salt-okunur, bu veri kaybı değil tek seferlik tam okumadır). Tip
  kayması onarılmaz: anlaşılır bir hata db dosyasını silip yeniden yutmayı söyler.
  Göçü hangi komut yaptıysa stderr'e tek satırla bildirir; sözleşmede artık olmayan
  (veya elle eklenmiş) fazla sütun hoş görülür.
- **`kokpit vacuum`** — diskte artık var olmayan oturum dosyalarının satırlarını ambardan
  ve watermark tablosundan söker. `ingest` budaması o anki tarama köküyle sınırlıdır;
  vacuum taranmayan köklerden kalan satırlara da ulaşır (silinmiş demo ağacı senaryosunun
  süpürgesi). `--dry-run` yalnız raporlar, `--json` makine-okunur özet verir. Varlığı
  doğrulanamayan yol (erişilemeyen sürücü) diskte sayılır: şüphe satır silmez. Vacuum
  runlog'a kendi kaydını yazmaz — ambar bakımı sahibin bir koşusu değildir.
- **`kokpit export`** — panonun besleneceği tek JSON belgesi: `generated_at` (ISO-8601 UTC),
  `kokpit_version`, `days` ve `reports` → `daily`/`models`/`projects`/`runs`. `--out PATH`
  (varsayılan `$KOKPIT_HOME/export.json`), `--out -` ile stdout, `--pretty` ile okunabilir
  biçim; varsayılan çıktı sıkıştırılmış ve `ensure_ascii=True`. `--days N` **dört rapora da
  aynı** pencereyi verir (varsayılan 30; tek başına `report daily` 14 kullanır) ve pencere
  belgenin içinde taşınır. Dosya atomik yazılır (aynı klasörde geçici dosya + `os.replace`):
  yarıda kalan yazım bir önceki dışa aktarımı bozmaz, pano yarım belge okumaz. Dışa aktarma
  salt-okunurdur: `ingest`'in aksine runlog'a kendi kaydını yazmaz.
- Dokümantasyon: `README.md`, `AGENTS.md`, `docs/kurulum-windows.md`, `docs/mimari.md`,
  bu dosya.
- `kokpit log --meta KEY=VALUE` (tekrarlanabilir): `RunRecord.meta` artık CLI'dan
  doldurulabiliyor; değerler metin olarak saklanır, alan JSONL'de kalır.
- `kokpit ingest` yüklediği her dosya için stderr'e ilerleme satırı yazıyor
  (`yükleniyor: <dosya> (<n> events)`), yükleyemediklerini `yüklenemedi: <yol>` ile
  bildiriyor; özet `files_failed` / `failed_files` / `files_removed` taşıyor.
- `scripts/demo_data.py`: gerçek veri olmadan denemek için sentetik Claude Code oturum
  ağacı üreteci (yalnızca stdlib, `--out/--days/--seed`, aynı tohum aynı ağaç). Gerçek bir
  `~/.claude` ağacına yazmayı reddeder; README'de "Gerçek veri olmadan dene (demo)".
- Dogfooding: `kokpit ingest` kendi koşusunu runlog'a yazıyor (`task=kokpit ingest`,
  `agent=kokpit`, süre + `meta`'da dosya/olay sayıları, reddedilen dosya varsa `partial`).
  Kayıt yutumdan sonra eklenir, ambara bir sonraki yutumda girer; runlog yazılamazsa
  uyarı verilir ama yutum başarılı sayılır. `--no-self-log` ile kapatılır.
- `--include-self` bayrağı (`kokpit runs`, `summary`, `report runs`) ve her üç yüzeyde
  `self_runs` sayacı: kokpit'in kendi kayıtları gizlidir ama görünmez değildir.
- `KOKPIT_SELF_LOG=0` (kalıcı `--no-self-log`) ve `KOKPIT_ALLOW_DEMO=1` (demo uyarısını
  sustur) ortam anahtarları; `kokpit ingest --json` çıktısı `self_logged` taşıyor.
- `scripts/demo_data.py --force` ve ağaç kökünde `KOKPIT-DEMO.txt` işareti; `kokpit
  ingest` bu işareti görürse stderr'e uyarı yazıyor.

### Düzeltildi
- **cp1252 konsolunda çökme:** CLI başlarken stdout/stderr'i UTF-8 +
  `backslashreplace`'e alıyor; ASCII olmayan proje/model/görev adları artık
  `UnicodeEncodeError` üretmiyor. Tüm `--json` çıktıları `ensure_ascii=True`.
- **Bozuk runlog değerlerinde çökme:** `summarize` ve `kokpit runs` liste/sözlük/metin
  gibi kaymış değerlerde çökmüyor; `true` bir maliyet (1.0) veya token sayısı (1) olarak
  sayılmıyor, `"0.50"` metni "bilinmiyor" olarak kalıyor.
- **NaN/Infinity maliyet ve token:** `costUSD: NaN` artık kayıtlı maliyet sayılmıyor
  (rapor `$nan` yazmıyor, JSON geçerli kalıyor); sonsuz token sayıları `int()` taşması
  yerine 0 olarak ele alınıyor.
- **Tek bozuk dosya bütün yutumu durduruyordu:** veritabanının reddettiği dosya geri
  alınıp `files_failed`'a yazılıyor, kalan dosyalar yükleniyor, watermark ilerlemiyor.
- **Ham `duckdb` hataları:** kilitli/bozuk ambar dosyası artık traceback yerine tek
  satırlık `kokpit: database error: ...` mesajı ve çıkış kodu 2 üretiyor.
- **Kopyalanmış oturum klasörleri faturayı ikiye katlıyordu:** raporlar olayları
  `event_id` başına tekilleştiriyor; kaynaktan silinen dosyaların satırları yutumda
  ambardan düşüyor (`files_removed`).
- **Yavaş yükleme:** olaylar 500'lük çok-satırlı `VALUES` deyimleriyle yazılıyor
  (~1.2k satır/s → ~5k satır/s).
- **Boş ortam değişkeni:** `KOKPIT_HOME=` / `KOKPIT_CLAUDE_DIR=` artık "ayarlanmamış"
  demek; çalışma klasörüne dosya saçılmıyor.
- **`--since` sınırları:** `0d`, `-1d` ve taşan pencereler (`9999999999999d`) artık
  `OverflowError` yerine anlaşılır bir hata veriyor.
- Metin tablolarındaki ve `kokpit runs` listesindeki kontrol karakterleri (ANSI kaçışı,
  satır sonu, NUL, DEL) `?` ile değiştiriliyor: veri terminali sürükleyemez.
- **Demo verisi gerçek ambara sızıyordu:** belgelenen tarif yalnızca `KOKPIT_CLAUDE_DIR`
  ayarlıyordu, dolayısıyla sahte olaylar `~/.kokpit/kokpit.duckdb` dosyasına yazılıyor ve
  budama kök bazlı olduğu için orada kalıyordu. Tarif artık iki değişkeni de ayarlayıp
  kaldırıyor, üreteç bunu çıktısında söylüyor ve yutum demo işaretini görünce uyarıyor.
- **Kendi kayıtları sahibin oranlarını belirliyordu:** `agent=kokpit` satırları
  `summarize` ve `runs_overview` sayılarının dışında (24 zamanlanmış yutum, iki gerçek
  koşunun başarı oranını 0.5'ten 0.962'ye taşıyordu); `--include-self` eski davranışı verir.
- **Gece yarısı saatinde bugünün satırı yoktu:** üreteç en yeni oturumu capadan geriye
  kaydırırken 00:00-00:59 UTC arasında dünkü güne düşüyordu; kuyruk artık günün geçmiş
  kısmıyla sınırlanıyor.
- **Demo üreteci iki ağacı birleştirebiliyordu:** içinde `*.jsonl` bulunan bir klasöre
  (`--force` olmadan) ve `KOKPIT_CLAUDE_DIR`'in altına yazmak reddediliyor; `--days`
  taşması (`10**6`) ham `OverflowError` yerine anlaşılır hata veriyor.
- **`--meta` aynı anahtarı sessizce eziyordu:** tekrarlanan anahtar artık çıkış kodu 2
  ile hata; kendi koşu kaydının `meta`'sı `parse_errors` ve `runlog_skipped_malformed`
  sayaçlarını da taşıyor (durum yalnızca reddedilen dosya varsa `partial`).

### Değişti
- `reports._cache_share` belgesi kesinleşti: oran `cache_read / (input + cache_read)`,
  `cache_write` orana girmez (bkz. `docs/kurulum-windows.md` §5, ccusage farkı).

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
