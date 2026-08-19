# Gece Raporu — Kokpit v0.2 (19 Ağustos 2026, 00:00–05:30 İstanbul)

Günaydın! Sen uyurken Kokpit'in ilk iki sürümü tamamlandı. Özet aşağıda; detaylı iz PROGRESS.md ve git geçmişinde.

## Ne inşa edildi

**Kokpit v0.2** — kişisel agentic engineering kokpitinin veri katmanı:

- `kokpit log/runs/summary` — her otomasyon koşusu için runlog (başarı/müdahale oranı, maliyet)
- `kokpit ingest` — Claude Code oturum dosyalarını (`~/.claude/projects`) DuckDB ambarına artımsal yükler
- `kokpit report daily|models|projects|runs` — gün/model/proje bazında token ve maliyet raporları (`--json` dahil)
- `scripts/demo_data.py` — gerçek veri olmadan denemek için gerçekçi sahte veri üreteci
- Dogfooding: her ingest kendi koşusunu runlog'a yazar — kokpit kendini izliyor

## Sayılarla gece

| Metrik | Değer |
|---|---|
| Test | **197 yeşil** (`-W error` dahil), 0 kırmızı |
| Commit | 10 (her dilim ayrı, mesajlar Türkçe) |
| Çekişmeli inceleme | 2 tur, 23 bulgu (1 KRİTİK + 5 HIGH + 8 MEDIUM + 9 LOW) — **tamamı düzeltildi** + regresyon testleri |
| Mutasyon kontrolü | 77 tohum hata → 77 yakalandı |
| İş bölümü | Orkestrasyon/inceleme/commit: Fable · Uygulama: 6 Opus alt-ajanı |

## Bilmen gereken tasarım kararları

1. **Agregasyon, implementasyon değil**: yalnız belgeli yüzeylere bağlanır (JSONL dosyaları). Kaynaklara karşı read-only; tek yazdığı yer `~/.kokpit/`.
2. **Kayıtlı vs tahmini maliyet asla karışmaz**: veride `costUSD` varsa kayıtlı; yoksa `pricing.py`'deki YAKLAŞIK tablodan tahmin (`~` işareti). Tabloyu güncel fiyatlarla doğrulamalısın — dosya düzenlenebilir.
3. **Savunmacı ayrıştırma**: bozuk satır/şema kayması sayılır, asla çökertmez. Bir dosyanın hatası diğerlerinin yüklenmesini durdurmaz.
4. **Türkçe-Windows gerçeği**: cp1252 konsol/pipe çökmesi inceleme sırasında yakalandı ve düzeltildi (UTF-8 reconfigure + ASCII-safe JSON). Kontrol karakterleri sanitize edilir.
5. **Çift sayım koruması**: yedek klasör kopyaları ve dosyalar-arası aynı event dedupe edilir; silinen kaynak dosyaların satırları temizlenir.

## Sabah kabul adımları (10 dk)

```powershell
# 1) Zip'i aç → C:\Projeler\kokpit  (vault'a DEĞİL — yerleşim kuralı)
cd C:\Projeler\kokpit
pip install -e ".[dev]"
python -m pytest -q          # beklenen: 197 passed

# 2) Önce demo ile dene (gerçek veriye dokunmadan)
#    İKİ değişken de şart: yalnız KOKPIT_CLAUDE_DIR verirsen sahte olaylar GERÇEK ambara
#    yazılır ve orada kalır (budama tarama köküne göre çalışır, geri dönünce silinmez).
python scripts/demo_data.py --out $env:TEMP\kokpit-demo --days 7
$env:KOKPIT_HOME = "$env:TEMP\kokpit-demo-home"
$env:KOKPIT_CLAUDE_DIR = "$env:TEMP\kokpit-demo"
kokpit ingest
kokpit report daily

# 3) Gerçek verinle  (demo değişkenlerini önce kaldır)
Remove-Item Env:KOKPIT_HOME
Remove-Item Env:KOKPIT_CLAUDE_DIR
kokpit ingest                 # ~/.claude/projects'i okur (read-only)
kokpit report daily
kokpit report models
npx ccusage@latest daily      # mutabakat — sayılar NEDEN birebir tutmaz: docs/kurulum-windows.md §5
```

## Açık sorular / sabah birlikte karar vereceklerimiz

1. **Gerçek veri doğrulaması**: parser sentetik fikstürlerle test edildi; senin gerçek oturum dosyalarında şema sürprizi çıkarsa (`parse errors` yüksekse) ilk iş ona bakmak.
2. **pricing.py fiyat doğrulaması**: tablo "yaklaşık, Ağustos 2026" — abonelik kullandığın için maliyetler zaten "gerçek para" değil ama tahminin anlamlı olması için güncellemeye değer.
3. **v0.3 dashboard**: veri katmanı hazır; görsel katmanı (Evidence.dev tarzı veya basit HTML) birlikte tasarlayalım — dataviz kuralları uygulanacak.
4. **Codex/Hermes ingest**: yol haritasında (docs/mimari.md); Codex aboneliğin dönünce eklenir.
5. Bilinen sınırlar: şema migration yok (EVENT_FIELDS büyürse db dosyasını silip yeniden ingest), `RunRecord.meta` ambara taşınmaz (JSONL'de kalır) — ikisi de belgeli.

## Süreçten notlar (öğrenme günlüğün için)

- Çekişmeli inceleme iki turda da paranın karşılığını verdi: 1. tur senin kurulumunda patlayacak cp1252 çökmesini, 2. tur ise KRİTİK bir doküman hatasını yakaladı — sabah kabul adımları demo veriyi gerçek ambara kalıcı karıştıracaktı. Ders: incelemesiz hiçbir dilim 'bitti' değildir (dokümanlar dahil).
- Her ajana "kendi işini mutasyonla test et" şartı koyduk; 57/57 yakalama bu disiplinin çıktısı.
- Bu gece kendisi bir "uzun-ufuklu ajan koşusu" vakasıydı: FEATURES.json (hepsi failing başladı) + PROGRESS.md + dilim-başına-commit — alan haritasındaki harness desenlerinin birebir uygulaması.
