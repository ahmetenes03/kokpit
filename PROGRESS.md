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

## 02:3x UTC — Dilim 5 (M5) — Docs (Opus) + çekişmeli inceleme (taze Opus) + düzeltmeler (Opus), Fable doğrulama
- Docs: README, AGENTS.md, kurulum-windows (ccusage mutabakatı ölçülerek yazıldı), mimari, CHANGELOG.
- İnceleme: 3 HIGH (cp1252 çökmesi!, bozuk runlog değerleri, bool-maliyet), 6 MEDIUM (dosya-başına izolasyon,
  duckdb.Error, çapraz-dosya dedupe+vacuum, yavaş insert ~3.9x hızlandı, NaN maliyet, boş env var) — hepsi
  düzeltildi + her birine regresyon testi; 17/17 mutasyon yakalandı. 134 test yeşil (-W error dahil).
- Fable bağımsız probe: cp1252 pipe çökmüyor; yedek-klasör kopyası çift saymıyor (8 event sabit).
- Sıradaki: B1 demo veri üreteci, B2 dogfood runlog, B3 gece raporu + zip teslim.

## 05:2x UTC+3 — Dilim 6 (B1+B2+B3) — kapanış
- B1: demo_data.py (deterministik, .claude-koruması) + 15 test. B2: dogfood self-log + 5 test. 154 yeşil.
- Fable uçtan uca: demo→ingest(192 event)→rapor→self-log zinciri doğrulandı.
- B3: gece raporu yazıldı, zip hazırlanıyor. Gece vardiyası tamamlandı — kullanıcı dönene kadar döngü durduruluyor.

## 06:5x UTC+3 — Dilim 7 — B1+B2'nin taze incelemesi + düzeltmeler (kullanıcı uyarısı üzerine devam)
- KRİTİK yakalandı: gece raporundaki kabul adımları KOKPIT_HOME'suz demo ingest'le gerçek ambarı zehirleyecekti → docs düzeltildi + KOKPIT-DEMO.txt marker + ingest uyarısı.
- HIGH: self-log metrikleri çarpıtıyordu → agent='kokpit' varsayılan dışlanır (self_runs ayrı), --include-self/KOKPIT_SELF_LOG=0.
- HIGH: gece yarısı saat-penceresi flake'i düzeltildi. +MEDIUM/LOW: --force, overflow, --meta dup, test sertleştirme.
- 197 test yeşil; 20/20 mutasyon yakalandı. Fable bağımsız probe: marker uyarısı + self-log ayrımı çalışıyor.

## 2026-08-19 gündüz — Dilim 9 — vacuum + şema göçü (v0.3 oturumu, sahiple kararlar alındı)
- Sahip kararları: pano=tek dosyalık HTML üreten `kokpit dashboard`; eval=aynı depoda `kokpit eval`+SPEC istisnası; golden set=depoda redaksiyonla (k=3, model sabit); hepsi + push bu oturumda.
- Şema göçü: `connect` eksik sütunu ALTER ile ekler, `raw_claude_events` büyüdüyse watermark sıfırlanır (sonraki ingest doldurur); tip kayması net hatayla durur; fazla sütun hoş görülür. Göç stderr'e bildirilir (`_connect` her komutta).
- `kokpit vacuum [--dry-run]`: kök-dışı hayalet satırların süpürgesi; doğrulanamayan yol diskte sayılır. Self-log yok (bakım ≠ koşu).
- 222 test yeşil (-W error dahil). Tuzak notu: eval görev dosyaları YAML değil JSON olacak — requires-python 3.10 (tomllib yok) + kural 1 (stdlib).

## 2026-08-19 gündüz — Dilim 10 — eval koşucusu v0 (SPEC istisnasıyla)
- evals.py: EVAL_RESULT_FIELDS sözleşmesi, katı vaka doğrulaması (yanlış cetvel para yakar → doğrulanamayan vaka koşulmaz), pass/fail/error ayrımı, deneme başına izole cwd + stdin istem + UTF-8 decode.
- Tek istisna SPEC'e yazıldı; testler sahte claude ile (KOKPIT_CLAUDE_BIN=JSON argv listesi — .bat/quoting cehennemi yerine). SELF_AGENTS={kokpit, kokpit-eval}; drift'li agent alanı (liste) is_self_run'ı çökertti → isinstance koruması + test.
- fact_eval_results şeması sözleşmeden; koşu başına DELETE+INSERT; report evals: pass_rate + pass^k (k görünür) + yalnız kayıtlı maliyet. 2 örnek şablon vaka + evals/README.
- 256 test yeşil (-W error). Tuzak: kokpit_version() paket köküne taşındı (reports._version'dı) — test_export iki yerden güncellemek gerekti.

## 2026-08-19 gündüz — Dilim 11 — pano (kokpit dashboard)
- dashboard.py: export belgesi → tek dosyalık HTML; SVG Python'da (geometri pytest'te), JS yalnız tooltip katmanı, veriden gelen metin her yerde kaçışlı (enjeksiyon testi var). Dataviz disiplinleri: tek renk marklar (iş=magnitude), tablo ikizi, hover+klavye, açık/koyu referans paleti.
- Kritik karar: JSON gömme yerine sunucu-tarafı SVG → </script> enjeksiyon yüzeyi hiç doğmadı, geometri test edilebilir oldu.
- Duman: demo→ingest→dashboard 16.7KB sayfa; +? işareti fiyatlanamayan demo modelini KPI'da doğru taşıdı. Tuzak: PowerShell Select-String büyük/küçük duyarsız — Türkçe "okunan" kelimesi "NaN" kontrolüne yanlış pozitif verdi.
- 268 test yeşil (-W error).

## 2026-08-19 gündüz — Dilim 12 — 0.3.0 kesimi + uçtan uca duman + push
- Sürüm 0.3.0 (pyproject + CHANGELOG kesimi); test/sürüm sayıları dokümanlarla eşitlendi.
- Duman zinciri (demo→ingest→eval(fake)→report evals→dashboard→vacuum) KRİTİK yakaladı: KOKPIT_CLAUDE_BIN'deki göreli yol deneme cwd'sinde kayboluyordu → resolve anında mutlaklaştırma + regresyon testi. Ders: testlerdeki mutlak yol, dokümandaki göreli örneği hiç sınamamıştı.
- 269 test yeşil (-W error). GitHub origin'e ilk push bu dilimle.

## 08:0x UTC+3 — Dilim 8 — export + eval tasarımı (kullanıcı döndü, döngü kapanıyor)
- `kokpit export`: atomik yazım (tmp+os.replace), tek pencere, 14 test; toplam 211 yeşil.
- docs/eval-tasarim-taslagi.md: v0 tasarım önerisi + sahiple tartışılacak 9 açık soru (en kritiği: ağa çıkma istisnası).
- Codex parser dilimi bilinçli bekletildi: kullanıcıyla lokale taşıma + açık soruların cevabı önce.
