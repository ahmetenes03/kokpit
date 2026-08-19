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

Yüklenen her dosya için **stderr**'e bir ilerleme satırı düşer
(`yükleniyor: oturum-xxxx.jsonl (37 events)`), yani `kokpit ingest --json > ozet.json`
yaparken bile ekranda ilerlemeyi görürsün. Veritabanının kabul etmediği bir dosya varsa
(ör. bir satırdaki token sayısı BIGINT'e sığmıyorsa) yalnızca **o dosya** atlanır:
`yüklenemedi: <yol>` satırı stderr'e yazılır, özete `N files failed` eklenir, kalan
dosyalar normal yüklenir ve o dosya bir sonraki `ingest`'te tekrar denenir. Kaynaktan
silinmiş oturum dosyalarının satırları da bu sırada ambardan düşer
(`N deleted files pruned`) — sayılar diskteki gerçeği takip eder.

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

Görsel özet için pano — tek dosya, sunucu yok, tarayıcıda açılır:

```powershell
kokpit dashboard --open          # $KOKPIT_HOME\dashboard.html üretir ve açar
```

Eval koşucusu (`kokpit eval run`) gerçek `claude` CLI'ını çağırır; Windows'ta `claude`
PATH'te bir `.cmd` shim'idir ve kendiliğinden bulunur. Bulunamazsa (ya da testteki gibi
sahteyle koşmak istersen) `KOKPIT_CLAUDE_BIN` ayarla — düz yol ya da JSON argv listesi.
Önce `kokpit eval run --dry-run` ile ne koşacağına bak; ayrıntı README "Eval koşucusu".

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
token'ların ~%99'u cache okumasıdır. `cache_share` sütunu tam olarak şudur:
`cache_read / (input + cache_read)` — yani *istem tarafındaki* token'ların ne kadarının
cache'ten okunduğu; `cache_write` bu orana **hiç** girmez (ne pay ne payda). ccusage'ın
cache muhasebesi farklıdır: cache yazma ve okumayı kendi toplamlarında başka türlü
gruplar ve `--mode calculate` ile hepsini yeniden fiyatlar, dolayısıyla oradaki cache
sayılarıyla bu sütunu birebir karşılaştırma. Cache okuması
input fiyatının onda birinden fiyatlanır, ama hacmi o kadar büyüktür ki faturayı o belirler
— dolayısıyla iki aracın cache muhasebesindeki küçük bir fark toplamda gözle görülür
bir sapma yaratır. Beklenti "aynı sayı" değil, **aynı büyüklük mertebesi ve aynı trend**.

## 6. Sorun giderme

| Belirti | Sebep / çözüm |
|---|---|
| `0 files seen` | Claude Code oturum klasörü bulunamadı. Yol yanlışsa hata vermez, boş sayar. `dir $env:USERPROFILE\.claude\projects` ile kontrol et, gerekirse `KOKPIT_CLAUDE_DIR` ayarla. |
| `(no data - run kokpit ingest first?)` | Ambar boş. Önce `kokpit ingest`, sonra rapor. |
| `UYARI: demo verisi gerçek ambara yükleniyor olabilir` | Yutulan kök `scripts/demo_data.py` ile üretilmiş (kökünde `KOKPIT-DEMO.txt` var). Demoyu denerken **`KOKPIT_HOME`'u da** ayrı bir klasöre ayarla: sahte satırlar gerçek ambara girerse orada kalır, çünkü budama yalnızca o anki tarama köküne göre çalışır. Bilerek yapıyorsan `$env:KOKPIT_ALLOW_DEMO = "1"`. Zaten karıştıysa `%USERPROFILE%\.kokpit\kokpit.duckdb` dosyasını sil ve gerçek veriyle yeniden yut. |
| `kokpit runs` kendi yutumlarını göstermiyor | Kasıtlı: `agent=kokpit` kayıtları sahibinin başarı/müdahale oranlarını belirlemesin diye gizlenir (gecede 24 yutum, iki gerçek koşunun oranını 0.5'ten 0.96'ya taşır). Kaç tane olduğunu `self_runs` söyler; hepsini görmek için `--include-self` (`runs`, `summary`, `report runs`), hiç yazmamak için `--no-self-log` ya da kalıcı olarak `setx KOKPIT_SELF_LOG 0`. |
| Rapor boş ama yutum olay saydı | Pencere dar olabilir: `--days 90` dene. Tarihi okunamayan satırlar `unknown-date` kovasında görünür, kaybolmaz. |
| `kokpit: error: days must be >= 1` | `--days` en az 1 olmalı; bugün = `--days 1`. |
| `kokpit: error: unusable --since value` | `--since` biçimi pozitif bir sayı + birim: `7d`, `24h`, `90m`. `0d` ve `-1d` bir pencere tanımlamaz. |
| `kokpit: database error: ...` | Ambar dosyası açılamadı: başka bir `kokpit`/DuckDB süreci dosyayı kilitliyor olabilir (onu kapat), ya da dosya bozuk/eski şemadadır — `%USERPROFILE%\.kokpit\kokpit.duckdb` dosyasını silip `kokpit ingest` ile yeniden kur (kaynaklar salt-okunur, veri kaybı olmaz). |
| Konsolda bozuk karakter | Kokpit çıktısı **UTF-8**'dir (veriden gelen proje/model/görev adları ASCII olmayabilir); kokpit başlarken stdout/stderr'i UTF-8'e alır ve kodlanamayan karakteri `\xNN` biçiminde yazar — yani çökmez, sadece görüntü bozulur. Düzgün görünmesi için `chcp 65001` ya da Windows Terminal kullan. `--json` çıktısı her zaman saf ASCII'dir (Türkçe harfler `\uXXXX` kaçışlarıyla), yani her kabuğa güvenle yönlendirilebilir. |
| Sayılar bir günden sonra hiç değişmiyor | Aynı tik içinde aynı boyuta yeniden yazılan bir dosya "değişmemiş" görünür. `kokpit ingest` yeniden çalıştır; ısrar ederse `kokpit.duckdb` dosyasını silip yeniden yut (veri kaynağı salt-okunur, kayıp olmaz). |
