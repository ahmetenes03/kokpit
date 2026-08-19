# Golden set — eval vakaları

Vaka = `tasks/` altında bir dizin; dört parça (bkz. `docs/eval-tasarim-taslagi.md`):

```
tasks/001-ornek/
  task.md                     # ajana gidecek istem (UTF-8)
  meta.json                   # neden var: kaynak, sabitlenmiş model, limitler
  expected/assertions.json    # deterministik notlayıcılar (v0: exit_code, contains, not_contains, regex)
  files/                      # opsiyonel: göreve salt-okunur girdi dosyaları
```

Vaka ekleme kuralları:

1. **Gerçek bir hatadan doğar.** `meta.json.source` hangi koşuda ne bozulduğunu söyler
   (`source_ref` runlog `run_id`/`session_id` ile izlenebilir). Sentetik senaryo değil,
   yaşadığın 20-50 vaka — buradaki `00x-ornek-*` dizinleri yalnızca biçim şablonudur.
2. **Kişisel veri redakte edilir.** Bu dizin git'te: depoda gerçek kullanıcı verisi
   bulunmaz kuralı burada da geçerli.
3. **Model sabitlenir** (`meta.json.model`, alias değil): alias sürüklenmesi skoru
   sessizce kaydırır. `allowed_tools` varsayılanı boştur; ağ araçları kapalı kalır.
4. **Sonuç puanlanır, adım değil.** Zamana/tarihe bağlı assertion yazma; yeni vakayı
   ilk koşudan önce kendin oku (istem, izinli araçlarla yeniden çalıştırılacak).

Koşu: `kokpit eval run [--task ID] [--trials K] [--dry-run]`. Çıktılar depoya değil
`$KOKPIT_HOME/evals/runs/<ts>/` altına yazılır; trend `kokpit report evals`.
