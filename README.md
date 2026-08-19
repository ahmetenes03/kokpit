# Kokpit

Kişisel agentic engineering kokpiti: ajan koşularını, token maliyetlerini ve müdahale
oranını tek yerde toplar.

## Felsefe: toplama, uygulama değil

Kokpit hiçbir harness'ı sarmalamaz, hiçbir modeli çağırmaz, ağa hiç çıkmaz. Araçların
zaten diske yazdığı veriyi okur (Claude Code oturum JSONL dosyaları, kendi runlog'un),
DuckDB'de birleştirir ve tek bir soruyu cevaplar: *ajanlarım ne yaptı, kaça mal oldu, ne
kadar elle müdahale gerekti?* Bağlandığı yüzeyler dar ve belgelidir — diskteki JSONL
dosyaları, CLI JSON çıktıları; iç API'lere asla değmez. Kaynaklara karşı salt-okunurdur.
Bağımlılık listesi: Python stdlib + DuckDB.

## Hızlı başlangıç

```
$ pip install -e ".[dev]"
$ kokpit --help
usage: kokpit [-h] {log,runs,summary,ingest,report,export,dashboard,eval,vacuum} ...

Personal agentic engineering cockpit

positional arguments:
  {log,runs,summary,ingest,report,export,dashboard,eval,vacuum}
    log                 append one run record
    runs                list runs, newest first
    summary             aggregate stats over runs
    ingest              load runlog + Claude Code sessions into the warehouse
    report              aggregates over the warehouse
    export              write every report into one JSON document
    dashboard           render the reports into one self-contained HTML page
    eval                run the golden set through `claude -p` and grade it
    vacuum              prune rows whose session files are gone from disk
```

## Gerçek veri olmadan dene (demo)

Henüz Claude Code oturumun yoksa sentetik bir ağaç üret ve zincirin tamamını çalıştır.
Üreteç yalnızca stdlib kullanır, kokpit'i içe aktarmaz — kurulumdan önce de çalışır:

```
$ python scripts/demo_data.py --out /tmp/kokpit-deneme/projects --days 14 --seed 42
out       /tmp/kokpit-deneme/projects
          3 projects, 9 session files, 185 events, 5 malformed lines
window    2026-08-06 .. 2026-08-19 (14 days, seed 42)
next      set BOTH, or these fake events end up in your real warehouse for good:
            KOKPIT_HOME       = a scratch dir (kokpit writes only here)
            KOKPIT_CLAUDE_DIR = /tmp/kokpit-deneme/projects
          then run: kokpit ingest   (unset both again for your real data)

$ export KOKPIT_HOME=/tmp/kokpit-deneme/home KOKPIT_CLAUDE_DIR=/tmp/kokpit-deneme/projects
$ kokpit ingest
db        /tmp/kokpit-deneme/home/kokpit.duckdb
runlog    0 runs (0 malformed skipped)
claude    /tmp/kokpit-deneme/projects
          9 files seen, 9 loaded, 0 unchanged
          185 events, 5 parse errors

$ kokpit report daily          # aşağıda 9 satırın ilki ve sonuncusu
day         events     in     out    cache_r  cache_w  cache_share        cost
----------  ------  -----  ------  ---------  -------  -----------  ----------
2026-08-07      15    392  14,484    669,191   14,705        0.999  ~$0.2343+?
2026-08-19      18    777  22,639    722,595   10,417        0.999    ~$0.4587
```

**İkisini de ayarla.** Yalnızca `KOKPIT_CLAUDE_DIR` verirsen demo olayları *gerçek*
ambara (`~/.kokpit/kokpit.duckdb`) yazılır ve orada kalır: budama yalnızca o anki tarama
köküne göre çalışır, gerçek veriye dönünce sahte satırlar silinmez. Üreteç ağacın köküne
`KOKPIT-DEMO.txt` bırakır; `kokpit ingest` bu işareti görürse stderr'e uyarı yazar
(bilerek yapıyorsan `KOKPIT_ALLOW_DEMO=1` ile sustur). Üreteç ayrıca içinde `*.jsonl`
bulunan bir klasöre yazmayı (`--force` olmadan) ve `KOKPIT_CLAUDE_DIR`'in içine yazmayı
reddeder — iki ağaç karışırsa sayılar bir daha ayrılamaz.

Beklenen şekil: son 14 günün çoğunda bir satır (bugün dahil), `in` üç haneli, `cache_r`
yüz binler — yani ~%99 cache payı, gerçek trafiğin şekli; maliyet `~$…` (tahmin karıştı)
ve bazı satırlarda `+?` (ağaca kasten fiyatlanamayan bir model karıştırıldı). `parse errors`
sıfır değildir: bozuk satırlar da bilerek üretilir, sayılır, çökme sebebi olmaz. Sayılar
tohuma ve o günün tarihine göre değişir; aynı `--seed` aynı ağacı yazar. `report models`,
`report projects` ve `report runs` de aynı ağaçta çalışır. Veri tamamen sahtedir: proje
adları `ornek`, oturumlar uydurma, fiyatlanamayan model her ağaca bilerek ekilir.

## İki veri akışı

```
 (1) senin otomasyonların ──kokpit log──> ~/.kokpit/runlog.jsonl ─┐
                                                                  ├─ingest─> ~/.kokpit/kokpit.duckdb ─> report / export
 (2) Claude Code ──kendiliğinden──> ~/.claude/projects/**/*.jsonl ─┘       (fact_runs + raw_claude_events)
```

**runlog** kaynak bağımsızdır: n8n, PowerShell betiği, Hermes rutini, elle çalıştırdığın
herhangi bir şey tek satırla kaydedilir. **Claude Code yutumunda** senin yapman gereken
hiçbir şey yok; dosyalar zaten yazılıyor, `kokpit ingest` okuyor. `KOKPIT_HOME`
(varsayılan `~/.kokpit`) Kokpit'in yazdığı tek yerdir; `KOKPIT_CLAUDE_DIR` (varsayılan
`~/.claude/projects`) salt-okunur kaynak kökü — `kokpit ingest --claude-dir` ile tek
seferlik de verilebilir.

## Kullanım

Aşağıdaki çıktıların hepsi gerçek; depodaki **sentetik fikstürlerle** üretildi.

### Koşu kaydı

```
$ export KOKPIT_HOME=/tmp/kokpit-demo
$ export KOKPIT_CLAUDE_DIR=tests/fixtures/claude_projects
$ kokpit log --task "gece raporu derle" --agent claude-code --tokens-in 1200 --tokens-out 3400 --cost 0.0312
f5ea4ab15e43
$ kokpit summary --since 7d
runs                 2
ok                   1
success_rate         0.5
intervention_rate    0.5
total_cost_usd       0.0352
cost_per_ok_run      0.0352
runs_with_cost       2
tokens_in            1200
tokens_out           3400
cache_read           0
cache_write          0
self_runs            0
skipped_malformed    0
```

`kokpit runs --since 7d` aynı kayıtları yeniden eskiye listeler; `[I]` = elle müdahale.
Kokpit'in **kendi** yutum kayıtları (`agent=kokpit`) bu sayıların hiçbirine karışmaz:
gecede 24 kez çalışan bir zamanlanmış yutum, iki gerçek koşunun başarı oranını 0.5'ten
0.96'ya çıkarırdı. Gizlenirler ama görünmez değildirler — `self_runs` kaç tane olduğunu
söyler, `--include-self` hepsini geri getirir (`runs`, `summary` ve `report runs`).
Kayda serbest alan eklemek için `--meta KEY=VALUE` (tekrarlanabilir):
`kokpit log --task "gece raporu" --meta kaynak=n8n --meta calisma=42`. Değerler metin
olarak saklanır ve `meta` alanı JSONL'de kalır (ambara taşınmaz, bkz. SPEC).

### Yutum ve raporlar

```
$ kokpit ingest
db        /tmp/kokpit-demo/kokpit.duckdb
runlog    2 runs (0 malformed skipped)
claude    tests/fixtures/claude_projects
          3 files seen, 3 loaded, 0 unchanged
          8 events, 2 parse errors
```

İkinci çalıştırma `0 loaded, 3 unchanged` der: yutum artımlıdır, değişmeyen dosya açılmaz
bile. `2 parse errors` fikstürlerdeki kasıtlı bozuk satırlardır — sayılır, asla çökmez.
Yüklenen her dosya stderr'e bir satır düşer (`yükleniyor: <dosya> (<n> events)`); veritabanının
reddettiği dosya `yüklenemedi: <yol>` ile bildirilir ve **yalnızca o dosya** atlanır, kaynaktan
silinmiş dosyaların satırları da bu sırada ambardan düşer.

Kokpit kendi yutumunu da runlog'a yazar (`task=kokpit ingest`, `agent=kokpit`, süre ile
dosya/olay/ayrıştırma-hatası sayıları `meta`'da; reddedilen dosya varsa `partial` — ayrıştırma
hataları kaynaktaki normal kaymadır, durumu `partial` yapmaz ama `meta`'da sayılır): kokpit
kendi işini de ölçer. Kayıt yutum bittikten *sonra* eklenir, yani ambara bir sonraki yutumda
girer — dogfooding, özyineleme değil; raporlarda sahibinin koşularına da karışmaz (yukarı bak).
Kapatmak için `kokpit ingest --no-self-log`, kalıcı kapatmak için `KOKPIT_SELF_LOG=0`; kaydın
yazılıp yazılmadığını `--json` çıktısındaki `self_logged` söyler. Runlog yazılamazsa stderr'e
uyarı düşer, yutum yine başarılıdır.

```
$ kokpit report daily
day         events  in    out  cache_r  cache_w  cache_share        cost
----------  ------  --  -----  -------  -------  -----------  ----------
2026-08-17       6  78  1,661   46,400    1,554        0.998  ~$0.0459+?
2026-08-18       2   7      0    2,048        0        0.997    ~$0.0011

~ = includes estimated cost (pricing.py, 2026-08 (approximate)); +? = model missing from the pricing table

$ kokpit report models            # aynı uyarı satırı burada da yazılır
model              events  in  out  cache_r  cache_w  cache_share       cost
-----------------  ------  --  ---  -------  -------  -----------  ---------
claude-opus-5           3  24  460   41,048      250        0.999   ~$0.0337
claude-sonnet-4-5       2  51  933    5,000    1,264         0.99   ~$0.0128
claude-haiku-4-5        2   3   58      900       40        0.997   ~$0.0004
unknown-model           1   7  210    1,500        0        0.995  $0.0000+?
```

Diğer raporlar: `kokpit report projects` (proje klasörü başına, oturum sayısıyla) ve
`kokpit report runs` (runlog'un tek satırlık özeti). Pencere `--days N` ile ayarlanır
(varsayılan: `daily` 14, diğerleri 30 tam UTC günü, bugün dahil). Her rapor `--json`
kabul eder; JSON çıktı tablodaki her sütunu **ve** ham `recorded_cost` / `estimated_cost`
alanlarını taşır — panonun besleneceği yüzey budur (aşağıya bak).

### Dışa aktarma (pano beslemesi)

`kokpit export` dört raporun tamamını **tek bir JSON belgesine** yazar; pano dört ayrı
komut çağırmak yerine bu dosyayı okur:

```
$ kokpit export
out       /tmp/kokpit-demo/export.json
          30 days: daily 2, models 4, projects 2, runs 1 rows
          kokpit 0.2.0, 2,499 bytes
```

Belgenin şekli: `generated_at` (ISO-8601 UTC damgası), `kokpit_version` (kurulu sürüm;
kurulmamış bir ağaçtan çalışıyorsa `unknown`), `days` ve `reports` → `daily` / `models` /
`projects` / `runs`. Satırlar raporların `--json` çıktısındaki alanların aynısıdır.

- `--days N` **dört rapora da aynı** pencereyi verir (varsayılan 30 tam UTC günü, bugün
  dahil). Tek başına `report daily` 14 gün kullanır; panodaki günlük grafiğin model
  tablosuyla aynı dönemi anlatması için dışa aktarımda tek pencere vardır ve `days`
  belgenin içinde taşınır.
- `--out PATH` hedefi değiştirir (varsayılan `$KOKPIT_HOME/export.json`), `--out -` ise
  belgeyi stdout'a yazar: `kokpit export --out - | jq .reports.models`. Stdout modunda
  çıktıda belgeden başka hiçbir şey olmaz, dosya da yazılmaz.
- Dosya **atomik** yazılır: aynı klasörde geçici bir dosyaya yazılıp `os.replace` ile yerine
  taşınır. Yarıda kalan bir yazım (disk dolu, Ctrl-C) bir önceki dışa aktarımı bozmaz; pano
  hiçbir zaman yarım belge okumaz.
- Dosya `ensure_ascii=True` ile yazılır (Türkçe proje/model adları `\uXXXX` kaçışlarıyla
  korunur) ve varsayılan olarak sıkıştırılmıştır; `--pretty` okunabilir/diff'lenebilir
  biçim verir.
- Dışa aktarma **salt-okunur** bir işlemdir: `ingest`'in aksine runlog'a kendi kaydını
  yazmaz — dakikada bir yenilenen bir pano runlog'u şişirmesin diye.

### Pano

```
$ kokpit dashboard [--days 30] [--out PATH] [--open]
out       /tmp/kokpit-demo/dashboard.html
          30 days: daily 9, models 4, projects 3, runs 1 rows
          16,659 bytes, kokpit 0.3.0
```

`kokpit dashboard` export belgesini **kendi kendine yeten tek bir HTML sayfasına**
çevirir: veri, stiller ve grafikler (inline SVG) dosyanın içindedir — sunucu yok, ağ
isteği yok, CDN yok; dosyayı tarayıcıda açmak yeter (`--open` bunu senin yerine yapar).
Sayfada dört KPI kutusu (maliyet, olay, cache payı, koşular), günlük maliyet sütun
grafiği, cache payı çizgisi ve model/proje maliyet çubukları var; her grafiğin altında
`tablo` ikizi, her markta hover/klavye tooltip'i bulunur. Maliyet dürüstlük işaretleri
(`~`, `+?`) raporlardan aynen taşınır, yeniden hesaplanmaz. Açık/koyu tema sistem
tercihine uyar. `export` gibi salt-okunurdur: runlog'a kayıt yazmaz, dosya atomik
yazılır — pano hiçbir zaman yarım sayfa görmez.

## Eval koşucusu (regresyon radarı)

Tek soru: *promptu / modeli / araç iznini değiştirdiğimde daha önce çözülmüş ne bozuldu?*
Golden set depoda `evals/tasks/` altında yaşar (vaka nasıl eklenir: `evals/README.md`;
tasarım ve kasıtlı kesintiler: `docs/eval-tasarim-taslagi.md`). Bu, kokpit'in "asla model
çağırmaz" kuralının **tek bilinçli istisnasıdır**: `kokpit eval run` her deneme için bir
`claude -p --output-format json` alt süreci başlatır (belgeli CLI yüzeyi — SPEC'te
"sanctioned exception" bölümü). Testler asla gerçek binary çalıştırmaz.

```
$ kokpit eval run --dry-run        # ne koşardı: vaka/deneme sayısı, hiçbir şey başlamaz
$ kokpit eval run                  # sıralı, yavaş, anlaşılır: vaka başına k deneme
$ kokpit eval run --task 001-... --trials 1   # yineleme sırasında ucuz tek atış
$ kokpit report evals              # koşu başına satır: pass_rate, pass^k, maliyet
```

Bilinmesi gerekenler:

- **Üç sonuç asla karışmaz:** `pass` (bütün assertion'lar geçti), `fail` (notlayıcı
  geçmedi), `error` (altyapı arızası: timeout, JSON gelmedi, `is_error`). Yoksa bir
  kesinti "model kötüleşti" diye okunurdu.
- **İki oran:** `pass_rate` = geçen deneme / toplam deneme (keşif); `pass^k` = k
  denemenin hepsi geçen görev / görev (güvenilirlik). `k` rapor satırında görünür; k=3'te
  3/3 bile gerçek oranı %95 güvenle ancak ≈0.37'den yukarı bağlar — küçük k, geniş hata
  payı.
- **Maliyet yalnız kayıtlıdır** (`total_cost_usd`); kaydı olmayan deneme `+?` ile
  bildirilir, hiçbir şey tahmin edilmez. Eval koşuları cache-fakiridir: token başına
  maliyet günlük kullanımdan yüksek çıkar, arıza değil işin doğası.
- Her deneme runlog'a `agent="kokpit-eval"` ile yazılır ve tıpkı `agent="kokpit"` gibi
  senin oranlarına **karışmaz** (`self_runs` sayar, `--include-self` gösterir).
  Deneme çıktıları `$KOKPIT_HOME/evals/runs/<ts>/` altına gider, asla depoya.
- Görev dosyaları JSON'dur (tasarım taslağındaki YAML yerine — stdlib kuralı):
  `task.md` + `meta.json` (model **sabitlenir**, `allowed_tools` varsayılanı boş) +
  `expected/assertions.json` (`exit_code`, `contains`, `not_contains`, `regex`).
- `KOKPIT_CLAUDE_BIN` binary'yi geçersiz kılar (düz yol ya da JSON argv listesi) —
  testlerin sahte `claude`'u da böyle koşuluyor; `KOKPIT_EVALS_DIR` golden set kökünü
  taşır (vault'ta özel vaka tutmak için).

### Bakım: vacuum ve şema göçü

`ingest` budaması yalnızca o anki tarama köküne bakar; artık taranmayan bir kökten
yüklenmiş satırlar (silinmiş bir demo ağacı, eski bir `KOKPIT_CLAUDE_DIR`) ambarda kalır.
`kokpit vacuum` ambarın bildiği **bütün** dosyaları diske karşı doğrular ve gerçekten
kaybolmuş olanların satırlarını watermark'larıyla birlikte siler; `--dry-run` yalnız
sayıları söyler, `--json` makine-okunur özet verir. Doğrulanamayan yol (erişilemeyen
sürücü) diskte sayılır — şüphe satır silmez.

Şema göçü kendiliğindendir: kokpit güncellenip alan sözleşmesi büyüdüğünde eski
`kokpit.duckdb` silinmez; ilk bağlanan komut eksik sütunları ekler, stderr'e tek satırla
bildirir ve gerekiyorsa watermark'ları sıfırlar — sonraki `kokpit ingest` her dosyayı
yeniden okuyup yeni sütunları doldurur. Yalnızca tip kayması elle müdahale ister (mesaj
söyler: db dosyasını sil, yeniden yut).

## Maliyet nasıl hesaplanır

İki tür sayı vardır ve Kokpit bunları **asla karıştırmaz**: **kayıtlı** maliyet kaynağın
kendi yazdığı `costUSD`'dir (yalnız gerçek bir sayıysa kabul edilir; `"0.02"` metni veya
`null` "bilinmiyor" demektir), **tahmini** maliyet ise `costUSD` taşımayan satırlar için
`src/kokpit/pricing.py` tablosundan hesaplanır. Raporda `$0.0123` tamamının kayıtlı
olduğunu, `~$0.0459` içinde tahmin bulunduğunu, `+?` ise bir kısmının hiç fiyatlanamadığını
(model tabloda yok → gerçek tutar bundan **yüksek**) gösterir.

`pricing.py` tablosu **yaklaşıktır ve otoriter değildir** (Ağustos 2026 anlık görüntüsü).
Kokpit ağa çıkmadığı için güncel fiyatı bilemez: sayıya güvenmeden önce sağlayıcının fiyat
sayfasıyla doğrula, sapmışsa `PRICES_USD_PER_MTOK` sözlüğünü elle düzelt. Tablodaki bir
hata kayıtlı maliyeti bozamaz, çünkü ikisi ayrı toplanır; tabloda bulunmayan model sıfır
sayılmaz, fiyatlanmaz ve `+?` ile bildirilir.

## Devamı

- `docs/kurulum-windows.md` — Windows kurulumu, ilk gerçek yutum, `ccusage` ile mutabakat
- `docs/mimari.md` — modül haritası, tasarım kararları, bilinen sınırlar, yol haritası
- `AGENTS.md` — bu depoda çalışacak ajanlar için kurallar
- `SPEC.md` — kapsam ve hedef-dışı listesi; `CHANGELOG.md` — sürüm geçmişi

Testler: `python -m pytest -q` (211 test). Yeşil değilse özellik "bitti" sayılmaz.
