# Eval koşucusu — v0 tasarım taslağı

**Durum: v0 uygulandı (2026-08-19).** Sahip kararları: §7'de soru 8 → (1) aynı depoda
`kokpit eval` + SPEC istisnası; soru 2 → depoda redaksiyonla (+ `KOKPIT_EVALS_DIR`
kaçış yolu); soru 4 → k=3 varsayılan, model vaka başına sabit. Uygulama farkları:
YAML yerine **JSON** (stdlib kuralı; `tomllib` 3.11+, depo 3.10 destekler),
`json_schema` assertion tipi v0'da yok, koşu çıktıları `evals/_runs/` yerine
`$KOKPIT_HOME/evals/runs/` (soru 7 → AGENTS kural 6 korunur). Soru 3 (ilk gerçek
vakalar), 5 (judge eşiği), 6 (CI) ve 9'un rapor-eleme yarısı hâlâ açık.

Çerçeve iki kaynaktan: Anthropic'in ["Demystifying evals for AI agents"](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents)
sözlüğü — *task → trials → transcript + outcome → graders → harness* — ve Hamel Husain'in
["Your AI Product Needs Evals"](https://hamel.dev/blog/posts/evals/) yazısındaki **önce hata
analizi** disiplini. Ortak hüküm: eval yazmadan önce transkriptlerine bak, hata modlarını elle
etiketle; golden set sentetik senaryolardan değil **senin yaşadığın 20-50 gerçek vakadan**
doğar. Bu doküman altyapıyı tarif ediyor, **ilk vakaları sen seçeceksin** (§7 soru 3) —
altyapı hazır ama içi boşsa hiçbir şey ölçmez.

## 1. Amaç ve kapsam sınırı

Cevaplanacak tek soru: *promptu / modeli / araç iznini değiştirdiğimde daha önce çözülmüş ne
bozuldu?* Ölçüt tek sayı değil, zaman içindeki eğri — "eval skoru = regresyon radarı".

**v0 şunları YAPMAZ**, hepsi kasıtlı, hepsi sonra açılabilir:

- **LLM-as-judge yok.** Hamel'in L1'i (assertion/birim test) ile başlanır. Hizalanmamış judge
  yanlış pusuladır; hizalama için önce elle etiketlenmiş vaka birikmesi gerekir.
- **Ajan trajectory replay yok.** Kaydedilmiş bir oturumu adım adım oynatmak ayrı bir makine
  ister; v0 yalnızca **tek-atım `claude -p` görevleri** koşar.
- **Adım dizisi puanlanmaz.** Anthropic'in ilkesi: sonucu puanla. Ajan geçerli alternatif yol
  bulur; "şu aracı şu sırada çağırdı mı" kontrolü yanlış negatif fabrikasıdır.
- **Çok-turlu oturum, ortam kurulumu (docker/db seed), paralel koşu, CI (§7 soru 6), pano ve
  kaynaklara yazma yok.** Sıralı, yavaş, anlaşılır.

### Kabul edilmesi gereken bir sınır ihlali

README ve SPEC bugün şunu diyor: *"Kokpit hiçbir harness'ı sarmalamaz, hiçbir modeli çağırmaz,
ağa hiç çıkmaz."* Eval koşucusu **`claude -p` çalıştırır**, yani alt süreç üzerinden ağa çıkar.
Bu, kokpit'in bugünkü kimliğiyle çelişir; sessizce geçilecek bir detay değil. Üç seçenek, karar
senin (§7 soru 8): **(1) ayrı komut, aynı depo** — `kokpit eval` tek dış-süreç çağıran yüzey
olur, SPEC'e istisna yazılır, testler asla `claude` çağırmaz (kayıtlı sahte çıktı dosyalarıyla
koşar, böylece `AGENTS.md` kural 1 "testlerde de ağ yok" korunur); **(2) ayrı paket** —
`kokpit-eval` kokpit'i kütüphane olarak kullanır, kokpit saf kalır; **(3) erteleme** — eval'i
promptfoo koşar, kokpit yalnız sonucu yutar. Bu doküman (1)'i varsayıyor çünkü en az hareketli
parçası olan bu; ama (3) en ucuzu.

## 2. Golden set: klasör yapısı

Depoda, git'te versiyonlu, görev başına bir dizin:

```
evals/
  README.md                        # vaka nasıl eklenir, 10 satır
  tasks/
    001-rapor-tarihinde-yil-yok/
      task.md                      # ajana gidecek istem (UTF-8, tek dosya)
      meta.yaml                    # provenans: hangi gerçek hatadan doğdu
      expected/assertions.yaml     # grader'ların girdisi
      files/ornek-rapor.md         # opsiyonel: göreve salt-okunur girdi
    002-json-cikti-kod-blogunda/   # aynı dört parça
  _runs/                           # .gitignore — koşu çıktısı asla commit'lenmez
    2026-08-21T09-12-33Z/
      manifest.json                # harness sürümü, model, k, görev listesi
      001-rapor-tarihinde-yil-yok/trial-1/{result.json,stdout.txt,grade.json}
```

`meta.yaml` — bir vakanın **neden var olduğu** burada durur; en önemli alan `source`:

```yaml
id: 001-rapor-tarihinde-yil-yok
title: Haftalık rapor başlığında yıl eksik kalıyor
source: gerçek hata — 2026-08-14 gece brifingi "14 Ağustos" yazdı, yıl yoktu
source_ref: {runlog_run_id: f5ea4ab15e43, session_id: null}   # izlenebilirlik
created: 2026-08-21
tags: [rapor, biçim, tarih]
model: claude-sonnet-4-5      # sabitlenir; alias sürüklenmesi skoru sessizce kaydırır
allowed_tools: []             # bu görev araç istemiyor → hiçbiri açık değil
limits: {timeout_s: 120, trials_default: 3}
```

`expected/assertions.yaml` — v0'da beş tip, hepsi deterministik ve ucuz:

```yaml
exit_code: 0
assertions:
  - {type: contains,     value: "2026"}
  - {type: not_contains, value: "TODO"}       # gerçek hataların çoğu negatiftir
  - {type: regex,        value: "^# .+ \\(\\d{4}-\\d{2}-\\d{2}\\)$", flags: [M]}
  - {type: json_schema,  file: expected/rapor.schema.json}
```

`json_schema` bir bağımlılık sorusu doğurur (`jsonschema` stdlib'de yok — `AGENTS.md` kural 1):
§7 soru 1.

## 3. Koşucu akışı

```
kokpit eval run [--task ID] [--trials K] [--model M] [--dry-run] [--json]
```

1. **Seç.** `evals/tasks/` taranır; `--dry-run` hiçbir şey çağırmadan görev/deneme sayısını ve
   tahmini maliyeti yazar (§5).
2. **Koş.** Her deneme bir alt süreç:
   `claude -p --output-format json --model <meta.model> --allowed-tools <meta.allowed_tools>`.
   İstem **argüman değil stdin** ile verilir (Windows'ta tırnak/uzunluk cehennemi); çalışma
   dizini **denemeye özel geçici klasör** — Anthropic'in "denemeler arası ortam durumunu izole
   et" kuralı, aynı zamanda §6'daki injection yüzeyini daraltan şey.
   `--dangerously-skip-permissions` asla kullanılmaz; izin `allowed_tools` ile daraltılır.
3. **Kaydet.** Çıktı `_runs/<ts>/<task>/trial-N/result.json`. `claude -p`'nin JSON çıktısı
   `total_cost_usd`, token dökümü, `num_turns`, `session_id`, `is_error` taşır — **belgeli
   yüzey**, kokpit'in bağlanma kuralına uygun. Ayrıştırma savunmacıdır: alan kaymışsa sayılır.
4. **Puanla.** Bir deneme **ancak bütün assertion'lar geçerse** `pass`. Üç sonuç ayrı tutulur:
   `pass` / `fail` (grader geçmedi) / `error` (harness patladı: timeout, süreç çökmesi, JSON
   gelmedi). Bu ayrım pazarlıksız — yoksa altyapı arızası "model kötüleşti" diye okunur.
5. **Yaz.** Her deneme → `fact_eval_results`'ta bir satır **ve** runlog'da bir satır
   (`agent="kokpit-eval"`, `task="eval:<task_id>#<trial>"`, pass→ok / fail→fail / error→partial).
6. **Raporla.** `kokpit report evals [--days 30] [--json]` — koşu başına bir satır, trend.

**pass^k hesabı.** İki sayı, karıştırılmadan: `pass_rate` (pass@1 tahmini) = geçen deneme /
toplam deneme, keşif için; `pass^k` = **k denemenin hepsi geçen görev** / toplam görev,
güvenilirlik için. `k` sabit olmalı, yoksa iki koşu kıyaslanamaz — o yüzden rapor satırında
görünür. **Dürüstlük notu:** k=3 ile `pass^k = 1.0` "güvenilir" demek değildir; 3/3 geçen bir
görevin gerçek başarı olasılığının %95 güvenle alt sınırı ≈ 0.37'dir (`0.05^(1/3)`). Küçük k,
geniş hata payı demektir ve sayı bunu söylemelidir.

## 4. Kokpit entegrasyonu

**Yeni tablo, aynı desen.** `fact_eval_results` DDL'i tıpkı `raw_claude_events` gibi bir alan
sözleşmesinden (`EVAL_RESULT_FIELDS`) türetilir — sessiz kayma imkânsız, tipi bildirilmemiş
alan `import` anında patlar. Alanlar: `eval_run_id, ts, task_id, trial, status, model,
harness_version, duration_ms, tokens_in, tokens_out, cache_read, cache_write, cost_usd,
num_turns, session_id, assertions_total, assertions_failed, first_failure, transcript_path,
task_hash`. `task_hash` = `task.md` + `assertions.yaml` içerik hash'i: görev metni değişince
eski satırlarla kıyas yapılmamalı, hash bunu görünür kılar (config kayması sessiz arıza
modudur). `ts` `TRY_CAST` ile girer ve **hiçbir sorgu onu Python'a materialize etmez** (pytz
tuzağı, kural 4). Yükleme koşu başına DELETE+INSERT tek işlem, `_runs/<ts>` watermark anahtarı
— aynı koşuyu iki kez yutmak satır çoğaltmaz.

**Kayıtlı vs tahmini maliyet, aynen geçerli.** `claude -p`'nin verdiği `total_cost_usd`
**kayıtlı** maliyettir (gerçek ve sonlu bir sayıysa — `runlog.as_cost` kuralı birebir); yoksa
`pricing.py`'den **tahmin** edilir, ayrı birikeçte toplanır, raporda `~` ve `+?` aynı anlamla
çıkar. Abonelikte bu tutar "gerçek para" değildir ama koşular arası kıyas birimidir — rapor
bunu dipnotla söylemeli.

**Self-log dışlaması, genişletilerek.** `agent="kokpit-eval"` satırları senin başarı oranını
tam da `agent="kokpit"` gibi bozar: bir süpürme 60 satır yazar ve iki gerçek koşunun oranını
belirler. O yüzden `runlog.SELF_AGENT` tek string olmaktan çıkıp
`SELF_AGENTS = frozenset({"kokpit", "kokpit-eval"})` olur; `is_self_run` üyelik kontrolü yapar,
`reports._SELF_RUN` `agent IN (...)` olur. `--include-self` ve `self_runs` aynı sözleşmeyi
korur: gizli ama görünmez değil. (Eval'e ayrı bayrak: §7 soru 9.)

**Beklenmedik yan etki — ve ucuz bir kazanç.** Her deneme Claude Code'un kendi oturum JSONL'ini
`~/.claude/projects` altına yazar. (a) `session_id` üzerinden `raw_claude_events`'e **join**
edilebilir, token/maliyet detayı için yeni ayrıştırıcı gerekmez; (b) ama `report
daily|models|projects` eval trafiğini de sayıp gerçek kullanımını şişirir. Öneri: denemeler ayrı
geçici kökte koştuğu için kendi kodlanmış proje klasörüne düşer ve raporlar bu öneki eleyebilir
— eleme sessiz olmaz, kaç satır elendiği söylenir.

**Windows gerçeği.** `claude` bir `.cmd` shim'idir → `shutil.which` + `shell=False`; alt süreç
çıktısı **açıkça UTF-8** decode edilir (konsol cp1252 olabilir); `task.md` `encoding="utf-8"`
ile okunur; assertion karşılaştırmasında satır sonu normalize edilir (CRLF/LF farkı `contains`
ve `regex`'i sessizce düşürür); geçici dizinler kısa yolda tutulur.

## 5. Maliyet tahmini

20 görev × 3 deneme = **60 `claude -p` koşusu**. `pricing.py` (yaklaşık, Ağu 2026):

| Senaryo | Deneme başına token | Sonnet | Opus |
|---|---|---|---|
| Kısa görev (araçsız, tek atım) | ~2k in + 0.8k out | ~$0.012 | ~$0.030 |
| Araçlı görev (3-5 tur, bağlam tekrar gider) | ~8k in + 2k out | ~$0.036 | ~$0.090 |
| **60 denemelik tam süpürme** | | **~$0.7 – $2.2** | **~$1.8 – $5.4** |

Yani **bir tam süpürme kabaca $1-6.** Asıl fark yaratan nokta: eval koşuları
**cache-fakiridir.** Normal kullanımda token'ların ~%99'u cache okumasıdır (fiyatın onda
biri); 60 ayrı kısa oturumda cache neredeyse hiç tutmaz, yani token başına maliyet günlük
kullanımından belirgin biçimde **yüksektir** ve `cache_share` sütunu eval satırlarında düşük
çıkar — arıza değil, işin doğası.

Abonelik penceresine etkisi: bir tam süpürme orta boy bir kodlama oturumu mertebesinde yer
kaplar. Öneri: **her prompt değişikliğinde tam süpürme koşma** — yineleme sırasında
`--task X --trials 1` (~$0.01-0.09), tam süpürme günde bir kez ya da elle. Bu sayılar
tahmindir; ilk süpürmeden sonra `fact_eval_results.cost_usd` **ölçülmüş** sayıyı verir ve bu
tablo çöpe atılır — ambara yazmanın sebebi zaten bu.

## 6. Riskler

**Eval'in kendisi bir injection yüzeyidir.** `task.md` bir isteme dönüşüp araç izni olan bir
ajana gider. Vaka gerçek bir hatadan doğuyorsa içinde güvenilmeyen içerik olabilir (bir web
sayfası, bir e-posta, ajanın okuduğu yabancı bir dosya) — o zaman her süpürme o injection'ı
gerçek izinlerle **yeniden çalıştırır.** Azaltma: `allowed_tools` görev başına açıkça bildirilir
ve varsayılanı boştur; ağ araçları (WebFetch/WebSearch) kapalıdır; koşu izole geçici dizinde
olur (asla depo, asla vault); `expected/` veri olarak okunur, talimat olarak değil; yeni vaka
ilk koşudan **önce** senin tarafından okunur. Transkriptler gerçek veri taşıyabilir: `_runs/`
`.gitignore`'dadır ve `evals/tasks/` için `tests/fixtures/` kuralı aynen geçerlidir — **depoda
gerçek kullanıcı verisi bulunmaz.**

**Windows yol/kodlama.** §4'teki liste; en sinsi ikisi cp1252 decode ile bozulan çıktının ve
CRLF farkının doğru cevabı "fail" göstermesi — grader hatası, model hatası kılığında.

**Determinizm sınırları.** `claude -p` sıcaklık vermez; aynı istem farklı araç dizisi üretir;
model alias'ı (`sonnet`) altında sürüm sürüklenir; saat/tarih bağımlı bir görev bir gün sonra
kendiliğinden düşer. Azaltma: sonucu puanla (adımı değil), zamana bağlı assertion yazma,
`meta.yaml`'da model dizesini sabitle, her koşuya `harness_version` (`claude --version`) yaz.
Ve **doygunluk**: her şey %100 geçiyorsa set ölçmeyi bırakmıştır, yeni vaka gerekir. Son olarak
**grader hatası** — yanlış yazılmış bir assertion iyi cevabı "fail" damgalar; bir sayı
düştüğünde önce **başarısız transkripti oku**, sonra modele inan ya da inanma.

## 7. Sahiple tartışılacak açık sorular

1. **Assertion DSL mi, düz Python test dosyası mı?** YAML veri olarak kalır, ajan üretebilir,
   ama ifade gücü sınırlı ve `json_schema` bağımlılık sorusu açıyor. Görev başına bir
   `test_task.py` ise pytest'in tamamını bedavaya verir (depoda zaten var) — ama golden set
   "veri" olmaktan çıkıp kod olur ve güvenilmeyen bir vaka artık çalıştırılabilir kod taşır.
   Hangisi?
2. **Golden set depoda mı, vault'ta mı?** Gerçek hata metinleri kişisel veri içerebilir; depo
   ise açık ve versiyonlu. Depo + redaksiyon mu, vault'ta özel dizin + `KOKPIT_EVALS_DIR`
   ortam değişkeni mi?
3. **İlk 5 gerçek hata vakası hangileri?** Bu doküman altyapıyı tarif ediyor, içeriği sen
   vereceksin. Son haftaların transkriptlerinden/runlog'undan hangi 5 somut arıza ilk vakalar
   olsun? (Hamel'in adım sıfırı: judge değil, önce transkript okuma.)
4. **Kaç deneme (k) ve hangi model varsayılan?** k=3 ucuz ama hata payı geniş (§3); k=5
   maliyeti %67 artırır. Varsayılan model Sonnet mi (ucuz, süpürme sık koşulur) yoksa günlük
   kullandığın model mi (ölçtüğün şey gerçek olsun)?
5. **Judge ne zaman eklenir?** Önerilen eşik: en az 30-50 elle etiketlenmiş transkript
   biriktikten *sonra*, ve yalnız assertion'ların kapatamadığı vakalarda. Judge'ın senin
   yargınla uyum oranı hangi seviyenin altında kabul edilmez — %80? %90?
6. **CI'da mı, elle mi?** Elle = kontrol sende ama unutulur. CI (claude-code-action) = her
   PR'da koşar, ama abonelik penceresini yer ve CI'da model çağıran bir iş yeni bir sır
   yönetimi sorunudur. Ara yol: elle + haftalık zamanlanmış tek süpürme?
7. **Transkriptler nereye yazılır?** `AGENTS.md` kural 6 "kokpit yalnız `KOKPIT_HOME` altına
   iki dosya yazar" diyor; `evals/_runs/` bunu deler. `KOKPIT_HOME/evals/runs/` kuralı korur
   ama koşu çıktısı golden set'ten uzağa düşer. Hangisi?
8. **Ağa çıkma istisnası kabul mü?** §1'deki üç seçenek: (1) aynı depoda ayrı komut + SPEC'e
   istisna, (2) ayrı `kokpit-eval` paketi, (3) promptfoo koşsun, kokpit yalnız yutsun. Seçim
   mimarinin kimliğini belirliyor — listenin en önemli sorusu bu.
9. **Eval koşuları `report runs`'ta nasıl görünmeli?** `agent="kokpit"` gibi tamamen gizlensin
   mi (öneri), yoksa kendi bayrağıyla (`--include-eval`) ayrı kategori mi olsun? Bir de eval
   trafiğinin `report daily|models|projects`'i şişirmesi (§4): varsayılan eleme mi, yoksa
   "hepsi senin harcaman, görünsün" mü?
