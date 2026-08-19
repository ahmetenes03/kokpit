# Mimari

Kokpit yedi modülden oluşur; her biri tek bir şeyin sahibidir. Kural şu: bir bilgi
nerede tanımlıysa oradan türetilir, ikinci bir yerde tekrar yazılmaz.

## Veri akışı

```
  KAYNAKLAR (salt-okunur)              KOKPIT (yazdığı tek yer: KOKPIT_HOME)

  senin otomasyonların
        │  cli: kokpit log
        ▼
  ~/.kokpit/runlog.jsonl ─────────┐
                                  │  warehouse.ingest_runlog
                                  │  (truncate + insert, tek işlem)
  Claude Code                     │
        │  kendiliğinden yazar    ▼
        ▼                   ┌───────────────────────────────┐
  ~/.claude/projects/       │    ~/.kokpit/kokpit.duckdb    │
     <encoded-dir>/*.jsonl  │                               │
        │                   │  fact_runs                    │
        │  claude_sessions  │  raw_claude_events            │
        │  .iter_session_-  │  ingest_files (watermark)     │
        │   events          └───────────────────────────────┘
        ▼                                  │
  olay listesi (EVENT_FIELDS)              │  reports.py: SQL'de agrega
        │                                  ▼
        │  warehouse.ingest_claude    (kova, model) satırları
        │  (dosya başına DELETE+INSERT)     │
        └──────────────────────────►        │  pricing.py: Python'da fiyatla
                                            ▼
                                      cli.py: tablo | --json
```

## Modüller

| Modül | Sahibi olduğu şey |
|---|---|
| `paths.py` | Tüm yol çözümü. `KOKPIT_HOME` (yazma), `KOKPIT_CLAUDE_DIR` (okuma). Başka hiçbir modül yol kurmaz. |
| `runlog.py` | `RunRecord`, ekleme-tek-yönlü JSONL, `parse_since`, `summarize`. |
| `claude_sessions.py` | Savunmacı JSONL ayrıştırıcı ve **`EVENT_FIELDS`** sözleşmesi. |
| `warehouse.py` | DuckDB şeması, artımlı yükleme, watermark, atomik işlemler. |
| `pricing.py` | Fiyat tablosu + `estimate_cost`. Elle düzenlenir, ağa çıkmaz. |
| `reports.py` | `daily` / `models` / `projects` / `runs_overview` / `evals_overview`. |
| `evals.py` | Eval koşucusu: golden set keşfi/doğrulaması, `EVAL_RESULT_FIELDS` sözleşmesi, deterministik notlayıcılar, deneme başına bir `claude -p` alt süreci (SPEC'teki tek istisna). |
| `dashboard.py` | Export belgesi → tek dosyalık HTML pano. SVG Python'da üretilir (test edilebilir geometri), veriden gelen her metin kaçışlanır, dış istek sıfır. |
| `cli.py` | argparse + metin tablosu. İş mantığı yok. |

## Tasarım kararları

**EVENT_FIELDS sözleşmesi.** Ayrıştırıcı her olayda aynı 13 anahtarı döndürmeye söz verir.
Ambarın alt akışındaki her şey bu söze dayanır; alan eklemek/çıkarmak tek yerde yapılır.

**Şema sözleşmeden türetilir.** `RAW_EVENT_COLUMNS = EVENT_FIELDS + (project, source_file)`
ve DDL bu demetten üretilir — yani ayrıştırıcı ile tablo arasında sessiz kayma imkânsız.
Tipi bildirilmemiş bir alan eklenirse modül `import` anında `KeyError` ile patlar; yanlış
davranış yerine gürültülü hata tercih edilir.

**Dosya başına atomik yükleme + watermark.** `ingest_files(path, mtime_ns, size, entries,
errors, loaded_at)` tablosu her oturum dosyasının son okunan halini tutar. `(mtime_ns,
size)` aynıysa dosya açılmaz bile; değiştiyse `DELETE ... WHERE source_file = ?` + yeniden
`INSERT` **tek işlem** içinde yapılır. Sonuç: iki kez yutmak ne satır çoğaltır ne de yarım
yazılmış dosya bırakır. Runlog'da watermark yok — küçük ve yalnızca eklendiği için
truncate+insert hem daha ucuz hem doğası gereği idempotent.

**Bir bozuk dosya bir dosyadır.** Veritabanının reddettiği bir satır (BIGINT'e sığmayan
token sayısı gibi) yalnızca kendi dosyasının işlemini geri alır: `files_failed` sayacına
yazılır, döngü devam eder, watermark yerinde kalır — yani sonraki `ingest` o dosyayı
tekrar dener ve ağacın geri kalanı bu arada güncel kalır. Aksi hâlde tek satır bütün
yutumu durdurup watermark'ı dondururdu.

**Ambar diski takip eder.** Tarama kökünden kaybolan bir oturum dosyasının satırları
yutumun sonunda silinir (`files_removed`). Silme *yol önekiyle* sınırlıdır: başka bir
kökten yüklenmiş satırlar bu çalışmanın işi değildir ve listelenemeyen bir kök (yanlış
yazılmış `KOKPIT_CLAUDE_DIR`) hiçbir şey silmez — yanlış bir yol ambarı boşaltmamalı.
Kök dışında kalan hayaletlerin süpürgesi ayrı bir komuttur: `kokpit vacuum` ambarın
bildiği *bütün* dosyaları diske karşı doğrular ve gerçekten kaybolmuş olanların
satırlarını (watermark'larıyla birlikte) siler. Doğrulanamayan yol diskte sayılır —
erişilemeyen bir sürücü ambarı boşaltamaz; `--dry-run` aynı sayıları söyler, silmez.

**Şema sözleşmeyi göçle takip eder.** Eski bir ambara bağlanan `connect`, sözleşmenin
kazandığı sütunları `ALTER TABLE` ile ekler (mevcut satırlarda NULL kalırlar) ve
`raw_claude_events` sütun kazandıysa watermark'ları sıfırlar: sonraki yutum her dosyayı
yeniden okur ve yeni sütunları doldurur — kaynaklar salt-okunur olduğu için bunun maliyeti
tek tam okumadır, veri değil. Fazla sütun hoş görülür (INSERT'ler sütunlarını adlandırır),
tip kayması ise onarılmaz: veriyi yeniden yazmak göç değil yeniden yutumdur, o yüzden net
bir hatayla durur. Göçü ilk hangi komut yaptıysa stderr'e tek satır bildirir.

**Aynı olay iki dosyada olabilir.** Kök altına düşen bir yedek/senkron kopyası aynı
`event_id`'leri ikinci kez getirir. Ambar ikisini de saklar (dosyalar gerçekten oradadır),
ama raporlar olayları `event_id` başına tek satıra indiren bir görünümden okur
(`reports._EVENTS`), yani kopyalanmış bir klasör faturayı ikiye katlamaz.

**Kokpit kendi kayıtlarını sayılara katmaz.** Her yutum runlog'a bir satır yazar
(`agent=kokpit`) ve o satır bir sonraki yutumda `fact_runs`'a girer. Bu kayıtlar sahibinin
otomasyonlarıyla aynı dosyada durur ama aynı ölçüye girmez: gecede 24 kez çalışan ve hep
başarılı olan bir zamanlanmış yutum, iki gerçek koşunun başarı oranını 0.5'ten 0.96'ya
taşır — ölçtüğün şey artık senin işin değil, kokpit'in kendisidir. Bu yüzden
`runlog.summarize`, `reports.runs_overview` ve `kokpit runs` bu satırları varsayılan olarak
dışarıda bırakır. Sessizce değil: her üç yüzey de `self_runs` sayısını söyler ve
`--include-self` ham hâli geri getirir. Kaydı hiç yazmamak için `--no-self-log` ya da
kalıcı olarak `KOKPIT_SELF_LOG=0`.

**Demo verisi gerçek ambarı kirletmemeli.** `scripts/demo_data.py` ürettiği ağacın köküne
`KOKPIT-DEMO.txt` bırakır; `kokpit ingest` kökte ya da üst klasörlerinden birinde bu
işareti görürse stderr'e uyarır (`KOKPIT_ALLOW_DEMO=1` susturur). Sebep asimetrik bir
tehlike: yalnızca `KOKPIT_CLAUDE_DIR` ayarlanıp `KOKPIT_HOME` unutulursa sahte olaylar
gerçek ambara yazılır ve **budama onları temizlemez** — budama tarama köküne göre çalışır,
gerçek veriye dönüldüğünde demo satırlarının kökü artık taranmıyordur. Üreteç tarafında da
üç kapı var: `.claude` içeren yol, `KOKPIT_CLAUDE_DIR`'in altı ve içinde `*.jsonl` bulunan
bir klasör (`--force` olmadan) reddedilir.

**Toplu INSERT.** Olaylar tek tek değil, 500'lük çok-satırlı `VALUES` deyimleriyle
yüklenir: `executemany` satır başına bir tur atıyordu (~1.2k satır/s), bu biçim ~5k
satır/s veriyor. Bağımlılık yok, parametre bağlama aynı; sadece deyim sayısı azaldı.
İlerleme çıktısı ambarın işi değil: `ingest_claude` yüklediği her dosya için verilen
`on_file` geri çağrısını çağırır, yazdıran taraf CLI'dır.

**Zaman damgaları: TRY_CAST.** Ayrıştırıcı ISO metnini UTC'ye normalize eder ama
okuyamadığını olduğu gibi bırakır; ambar `TRY_CAST(? AS TIMESTAMPTZ)` ile yükler, yani
çözülemeyen damga yükü düşürmez, `NULL` olur. Raporlarda pencere koşulu bilerek
`(ts IS NULL OR ts >= ...)` biçimindedir: okunamayan bir damga bir *olgudur*, filtre değil
— satır `unknown-date` kovasında görünür, sessizce kaybolmaz. Aynı mantık boş model ve
boş proje için de geçerli (`unknown-model`, `unknown-project`).

**pytz tuzağı.** duckdb'nin Python istemcisi bir TIMESTAMPTZ **değerini** Python'a
taşımak için `pytz` ister; kokpit onu bağımlılık listesine almaz. Bu yüzden hiçbir sorgu
`ts`'yi doğrudan seçmez: `strftime(ts, '%Y-%m-%d')`, `ts::VARCHAR` veya `epoch(ts)`
kullanılır. Yan fayda: rapor satırları hiç dönüşüm gerekmeden JSON'a serileşir.

**Maliyet dürüstlüğü.** `costUSD` yalnızca gerçek, **sonlu** bir sayıysa kabul edilir
(`"0.02"` metni, `true`, `NaN`/`Infinity` ya da `null` "bilinmiyor"dur; JSON ayrıştırıcısı
`NaN` sözcüğünü kabul ettiği için bu gerçek bir olasılıktır). Kayıtlı ve tahmini maliyet ayrı birikeçlerde toplanır ve
raporda ayrı alanlar olarak çıkar; ekranda `~` tahmin karışımını, `+?` fiyatlanamayan bir
kısım olduğunu bildirir. Tabloda olmayan model **sıfır sayılmaz**; fiyatlanmaz ve toplamın
eksik olduğu açıkça söylenir.

**SQL'de agrega, Python'da fiyat.** SQL `(kova, model)` kırılımında sayar ve ayrıca
"henüz fiyatlanmamış" token'ları `CASE WHEN cost_usd IS NULL` ile ayrı toplar; Python bu
satırları model fiyatıyla çarpıp kovaya katlar. Model kırılımı yalnızca doğru fiyatı
uygulayabilmek için vardır, çağıran onu görmez. Bölüşüm bilinçli: sayma işi veritabanının,
fiyat tablosu ise elle düzenlenen ve testlenen Python verisidir.

**Eval: tek istisna, dar tutulur.** `kokpit eval run` modeli çağıran tek yüzeydir ve
bunu bir alt süreçle, belgeli CLI çıktısı üzerinden yapar (SPEC'teki "sanctioned
exception"). Sözleşme deseni aynen tekrarlanır: `fact_eval_results` DDL'i
`EVAL_RESULT_FIELDS`'ten türetilir, koşu başına DELETE+INSERT idempotenttir, `pass` /
`fail` / `error` ayrımı pazarlıksızdır (altyapı arızası model gerilemesi gibi okunmasın)
ve deneme kayıtları `SELF_AGENTS` üzerinden sahibin oranlarının dışında tutulur.
Doğrulama kasıtlı olarak *katıdır* — oturum ayrıştırıcısının aksine: yanlış yazılmış bir
assertion gerçek para harcanan denemeyi yanlış cetvelle notlar, o yüzden doğrulanamayan
vaka hiç koşulmaz. Bilinen yan etki: her deneme Claude Code'un kendi oturum JSONL'ini de
yazar; bu satırlar `report daily|models|projects`'e karışır (v0 sınırı, aşağıda).

## Test stratejisi

- Kaynak modül başına bir test modülü; toplam 197 test (`python -m pytest -q`).
- Fikstürler `tests/fixtures/claude_projects/` altında **sentetiktir** — depoda asla gerçek
  kullanıcı verisi bulunmaz. Kasten düşmancadır: yarım kesilmiş JSON satırı, nesne olmayan
  geçerli JSON, metin `costUSD`, `usage: null`, boş `usage`, uuid'siz girdi, naive ve
  offset'li damgalar, bir de görmezden gelinmesi gereken `.txt` dosyası.
- Beklenen değerler elle yazılmaz, **ayrıştırıcıdan türetilir**; böylece fikstür değişince
  test de kendiliğinden doğru kalır.
- Mutasyon kontrolü: kaynağa kasten hata ekilip testlerin yakalayıp yakalamadığı ölçüldü
  (M3'te 6/6, M4'te 13/13 yakalandı). Yeşil testin gerçekten koruma sağladığının kanıtı bu.
- Uyarılar hata sayılır (`-W error` temiz).

## Bilinen sınırlar

- **Aynı tik + aynı boyut.** Bir dosya aynı mtime tiki içinde aynı boyuta yeniden yazılırsa
  değişmemiş görünür. Pratikte nadir; farkındalıkla kabul edilmiş bir ödünç.
- **Runlog yüklemesi ya hep ya hiç.** `ingest_runlog` dosya başına değil satır kümesi
  bazında çalışır; veritabanı bir satırı reddederse (ör. BIGINT'e sığmayan `tokens_in`)
  işlem geri alınır ve hata CLI'ya çıkar — kullanıcı `kokpit: database error: ...` görür,
  yarım yükleme olmaz. Oturum dosyalarındaki gibi tek satırlık izolasyon burada yok.
- **Codex/Hermes ayrıştırıcıları yok.** SPEC'te "stub + TODO" deniyor; şu an modül bile yok,
  yalnızca bu satır TODO görevi görüyor.
- **`meta` alanı ambarda yok.** `RunRecord.meta` serbest biçimli sözlük olduğu için
  `fact_runs`'a taşınmadı; JSONL'de duruyor.
- **Sidechain ayrımı raporlanmıyor.** `is_sidechain` saklanır ama hiçbir rapor onunla
  filtrelemez veya kırmaz.
- **Eval trafiği kullanım raporlarını şişirebilir.** Her deneme Claude Code'un kendi
  oturum dosyasını da yazar; bir sonraki `ingest` onları yutar ve `report
  daily|models|projects` eval trafiğini gerçek kullanım gibi sayar. v0'da eleme yok
  (tasarım taslağı §4 bir yol öneriyor); denemeler ayrı geçici köklerde koştuğu için
  proje kırılımında kendi kodlanmış klasörlerinde görünürler.

## Yol haritası (v0.3+)

1. **Pano — v0.3'te indi** (`kokpit dashboard`). Söz verildiği gibi yeni veri yolu
   açılmadı: sayfa `export_document`'in aynısını okur. Sonraki adım export'a `evals`
   raporunu ekleyip panoda eval trendini göstermek olabilir.
2. **Eval koşucusu — v0 indi.** Sıradaki adımlar tasarım taslağının kasıtlı kesintileri:
   ilk gerçek vakaların seçimi (sahiple), LLM-as-judge eşiği, eval trafiğinin kullanım
   raporlarından elenmesi.
3. **Codex/Hermes yutumu.** Aynı desen: diskteki belgeli dosya biçimini oku, `EVENT_FIELDS`
   benzeri bir sözleşmeye çevir, aynı ambara yaz. Her yeni kaynak kendi fikstürleriyle gelir.

(Vacuum ve şema göçü v0.3'te indi; yukarıdaki "Tasarım kararları" bölümüne bak.)
