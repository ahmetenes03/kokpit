# Windows'ta kurulum ve ilk çalıştırma

Bu doküman senin makinen için: Windows 11, PowerShell, Claude Code kurulu.

## 1. Depoyu nereye koymalı

```
C:\Projeler\kokpit
```

Kısa, boşluksuz, Türkçe karaktersiz bir yol — uzun yol ve kodlama sorunlarını baştan
keser. (`git config --global core.longpaths true` zaten ayarlı olsun.)

**Vault'un içine koyma.** Vault markdown bilgi tabanı; Obsidian Git 15-30 dakikada bir
otomatik commit atıyor. Kokpit ayrı bir kod deposudur ve kendi git geçmişi vardır — iç içe
iki repo, bir de vault'a `.venv`/`__pycache__` sızması demek. Aynı kural OneDrive için de
geçerli: canlı senkron klasörüne konmaz.

Kokpit'in **verisi** de depoda durmaz; varsayılan olarak `C:\Users\<ad>\.kokpit\` altına
yazar (`runlog.jsonl` ve `kokpit.duckdb`). Başka bir yer istersen `KOKPIT_HOME`.

## 2. Kurulum

```powershell
cd C:\Projeler\kokpit
pip install -e .
kokpit --help
```

Test de çalıştıracaksan `pip install -e ".[dev]"` kullan, sonra `python -m pytest -q`.

`kokpit` komutu bulunamazsa Python'un `Scripts` klasörü PATH'te değildir; geçici çözüm:
`python -m kokpit.cli --help`.

## 3. İlk gerçek yutum

`kokpit ingest` varsayılan olarak `~/.claude/projects` klasörünü okur; Windows'ta bu
`C:\Users\<ad>\.claude\projects` demektir. Yani normalde hiçbir parametre gerekmez:

```powershell
kokpit ingest
```

Çıktı şu biçimdedir (sayılar örnek):

```
db        C:\Users\<ad>\.kokpit\kokpit.duckdb
runlog    0 runs (0 malformed skipped)
claude    C:\Users\<ad>\.claude\projects
          128 files seen, 128 loaded, 0 unchanged
          9431 events, 3 parse errors
```

İlk çalıştırma bütün dosyaları okur; ikincisi neredeyse anında biter çünkü yutum
artımlıdır — dosyanın `(mtime, boyut)` ikilisi değişmediyse dosya açılmaz bile. Birkaç
`parse errors` normaldir (yarım yazılmış son satır, şema değişikliği); sayılır, çökmez.

Claude Code'u standart dışı bir yere kurduysan yolu ver:

```powershell
$env:KOKPIT_CLAUDE_DIR = "D:\ClaudeData\projects"
kokpit ingest
# veya tek seferlik:
kokpit ingest --claude-dir "D:\ClaudeData\projects"
```

Kalıcı yapmak için `setx KOKPIT_CLAUDE_DIR "D:\ClaudeData\projects"` (yeni terminal
gerekir).

## 4. Raporlar

```powershell
kokpit report daily              # son 14 UTC günü
kokpit report daily --days 30
kokpit report models             # son 30 gün, model başına
kokpit report projects           # proje klasörü başına + oturum sayısı
kokpit report runs               # kendi runlog'unun özeti
kokpit report daily --json | Out-File -Encoding utf8 gunluk.json
```

Maliyet sütunundaki `~` tahmin içerdiğini, `+?` bir kısmının hiç fiyatlanamadığını
gösterir (bkz. README, "Maliyet nasıl hesaplanır").

## 5. ccusage ile mutabakat

Kabul kontrolü: kokpit'in sayıları [ccusage](https://ccusage.com) ile *kabaca* tutmalı.

```powershell
npx ccusage@latest daily                      # tüm ajan CLI'ları birlikte
npx ccusage@latest claude daily               # yalnız Claude Code
npx ccusage@latest claude daily --mode calculate -z UTC
kokpit report daily --days 30
```

### Sayılar neden birebir tutmaz

Tutmaması **beklenir**; ikisi farklı soruları cevaplıyor. Başlıca dört sebep:

1. **Sayım birimi farklı.** Kokpit olay düzeyinde sayar: usage taşıyan her JSONL girdisi
   bir satırdır, sidechain (alt ajan) olayları dahil, hiçbir eleme yok. ccusage kendi
   tekilleştirmesini uygular ve beklediği alanları taşımayan girdileri atar. Deponun
   sentetik fikstürlerinde aynı dosyalar için kokpit 78 input / 1.661 output token
   sayarken ccusage 20 / 518 gördü. Fikstürler kasıtlı olarak bozuk satır içerdiği için
   bu fark abartılıdır; gerçek veride çok daha yakın olur, ama sıfırlanmaz.
2. **Maliyet modu farklı.** ccusage'ın üç modu var: `auto` (varsayılan — veride `costUSD`
   varsa onu kullanır, yoksa hesaplar), `calculate` (her zaman token'dan hesaplar,
   `costUSD`'yi yok sayar), `display` (yalnız `costUSD`, olmayanı $0.00 gösterir). Kokpit
   `auto`'ya benzer davranır ama ikisini **ayrı toplar** ve raporda ayrı gösterir. Alt
   satırları karşılaştırmak için `auto` (varsayılan), kendi fiyat tablonun ne kadar
   doğru olduğunu ölçmek için `--mode calculate` kullan.
3. **Fiyat kaynağı farklı.** ccusage fiyatları LiteLLM veritabanından çevrimiçi çeker;
   kokpit ağa hiç çıkmaz ve `src/kokpit/pricing.py` içindeki elle yazılmış tabloyu
   kullanır. Bu tablo **yaklaşıktır** (Ağustos 2026 anlık görüntüsü, otoriter değil).
   Rakamlara güvenmeden önce sağlayıcının güncel fiyat sayfasıyla doğrula ve sapmışsa
   `PRICES_USD_PER_MTOK` sözlüğünü düzenle — dosya tam da bunun için elle düzenlenebilir.
   Ayrıca cache fiyatları oradaki iki orandan türetilir (okuma 0.1x, yazma 1.25x input).
4. **Gün sınırı farklı.** Kokpit her zaman UTC gününe göre gruplar; ccusage varsayılan
   olarak sistem saat dilimini kullanır. Türkiye'de UTC+3 olduğu için gece yarısı
   civarındaki oturumlar bir gün kayar. Adil karşılaştırma için ccusage'a `-z UTC` ver.

Bunların üstüne **cache token baskınlığı** gelir: gerçek Claude Code kullanımında
token'ların ~%99'u cache okumasıdır (`cache_share` sütunu bunu gösterir). Cache okuması
input fiyatının onda birinden fiyatlanır, ama hacmi o kadar büyüktür ki faturayı o belirler
— dolayısıyla iki aracın cache muhasebesindeki küçük bir fark toplamda gözle görülür
bir sapma yaratır. Beklenti "aynı sayı" değil, **aynı büyüklük mertebesi ve aynı trend**.

## 6. Sorun giderme

| Belirti | Sebep / çözüm |
|---|---|
| `0 files seen` | Claude Code oturum klasörü bulunamadı. Yol yanlışsa hata vermez, boş sayar. `dir $env:USERPROFILE\.claude\projects` ile kontrol et, gerekirse `KOKPIT_CLAUDE_DIR` ayarla. |
| `(no data - run kokpit ingest first?)` | Ambar boş. Önce `kokpit ingest`, sonra rapor. |
| Rapor boş ama yutum olay saydı | Pencere dar olabilir: `--days 90` dene. Tarihi okunamayan satırlar `unknown-date` kovasında görünür, kaybolmaz. |
| `kokpit: error: days must be >= 1` | `--days` en az 1 olmalı; bugün = `--days 1`. |
| `kokpit: error: unparseable --since value` | `--since` biçimi `7d`, `24h`, `90m`. |
| Konsolda bozuk karakter | Kokpit çıktısı ASCII'dir; sorun kabuk kodlamasındadır. `chcp 65001` ya da Windows Terminal kullan. |
| Sayılar bir günden sonra hiç değişmiyor | Aynı tik içinde aynı boyuta yeniden yazılan bir dosya "değişmemiş" görünür. `kokpit ingest` yeniden çalıştır; ısrar ederse `kokpit.duckdb` dosyasını silip yeniden yut (veri kaynağı salt-okunur, kayıp olmaz). |
