---
name: hook-skil
description: Use when adding a 2-3 second viral cold-open hook to an Instagram Reels, YouTube Shorts, or vertical video by pulling the most exciting logical narration moment to frame 00:00 and transitioning smoothly back to the full story from the beginning.
---

# hook-skil — Instagram Reels / Shorts Cold-Open Hook Sistemi

Var olan veya yeni üretilen dikey videoların (`1080x1920`) en heyecan verici, kendi başına mantıklı **2–3.5 saniyelik** zirve anını **gerçek akustik sessizlik sınırlarından** çekip videonun ilk saniyesine (`00:00`) yerleştirir; hemen ardından **0.35–0.45 sn'lik geri sarma / ön izleme köprüsü** ile videoyu sıfırdan başlatarak izleyici tutma oranını (retention) yükseltir.

**Temel İlke:** Kanca (hook), videonun kalitesini bozmadan izleyiciye *"Az sonra ne olacak?"* merakı vermelidir. Kırpılmış kelime, siyaha kararma (`black fade`), kaymış altyazı veya `00:00`'da bağlamdan kopuk cümle **kural ihlalidir — ruhuna da aykırıdır.**

---

## Ne Zaman Hangi Mod Kullanılır?

| Proje Durumu | Zorunlu Mod | Neden? |
|---|---|---|
| Remotion / `build_project` kaynak dosyaları mevcut (`Scenes.tsx`, `subtitles.ts`, `mix.json`) | **Kaynak Proje Modu** (`scripts/apply_hook_remotion.py`) | `final.mp4`'e ham FFmpeg yaması atılırsa zaman damgası (`01:14`), ilerleme çubuğu (`06 // ...`) ve ses miksajı bozulur; kaynak senkron kaydırılıp temiz render alınır. |
| Yalnızca bitmiş `.mp4` dosyası var (kaynak proje yok) | **Bağımsız MP4 Modu** (`scripts/apply_hook_mp4.py`) | Re-encode (`libx264`), tema uyumlu flash/geri sarma köprüsü, `afade` ses rampası ve iki geçişli `loudnorm` ile tek adımda güvenli kanca ekler. |

---

## Değiştirilemez 6 Hook Kuralı

1. **Akustik Sessizlik Sınırı Zorunludur:** Whisper kelime zaman damgaları ±150–300 ms kayabilir; kesim noktası asla yalnızca JSON'dan alınmaz. `scripts/analyze_hook.py` ile `<-45 dB` gerçek sessizlik boşluğu (`>= 60 ms`) doğrulanır; önceki veya sonraki kelimenin fonemi kesilmez.
2. **Mantıksal Bütünlük ("Ama / Ve / Diğeri" Yasağı):** Kanca cümlesi tek başına anlamlı ve **2.0–3.8 sn** aralığında (ideal `2.4–3.5 sn`) olmalıdır. `"Ama..."`, `"Fakat..."`, `"Çünkü..."`, `"Yani..."`, `"Ve..."` gibi bağlaçla başlayan parçalar elenir. Özne belirsizse (`"Hedefi kendi radarıyla buldu..."`) üst başlıkta özne mutlaka açık yazılır (`KIZILELMA: KENDİ RADARIYLA VURDU!`).
3. **Zorunlu Geri Sarma Köprüsü (Siyah Ekran Yasağı):** Hook bitiminde doğrudan ana girişe sert kesme veya siyah `fade=t=out` yapılmaz (`blackdetect` hatası!). Yerine **0.35–0.45 sn** süreli parlak kağıt/tema flaşlı geri sarma köprüsü (`01:17 → 00:00` + `PEKİ BURAYA NASIL GELDİK?` + `rewind_snap.wav`) konur.
4. **Tam Zaman Kaydırma Senkronu (`shift_sec`):** `shift_sec = hook_dur + bridge_sec` (30 fps karesine yuvarlanır). Remotion modunda `SUB_BLOCKS`, `SceneBlock`, `mix.json` tüm `cues` ve `TOTAL_DUR` birebir `+shift_sec` kaydırılır; zaman sayacı hook'ta ön izleme anını gösterip köprü sonunda `00:00.00`'a sıfırlanır.
5. **Temiz Ses & Mikro-Fade:** Her kesim noktasında `15 ms` `afade` uygulanır; arka plan müziği ve SFX yeniden `sidechaincompress` + iki geçişli `loudnorm` (`-16.0 LUFS`, `True Peak <= -4.0 dBFS`) ile mastering edilir.
6. **Otomatik Ölçümlü Doğrulama:** "Kulakla dinledim" veya tahmini kontrol yoktur. Teslimden önce `scripts/verify_hook.py` çalıştırılır; kritik kareler görsel olarak okunur.

---

## Adım Adım İş Akışı

### 1. Akıllı Çok Sinyalli Hook Adaylarını Bul (`analyze_hook.py`)
```bash
python scripts/analyze_hook.py --audio ses.mp3 [--transcript transcript.json] [--video final.mp4] [--fixes fixes.json] --min-dur 2.0 --max-dur 3.6 --out hook_candidates.json
```
- `<-45 dB` gerçek sessizlik aralıklarını ve 30 fps'e kilitli `tight_start`/`tight_end` kesim noktalarını çıkarır (`--transcript` verilmezse yerel Whisper ile otomatik üretir).
- Konuşmacı bazlı akustik enerji/duraklama sıçramasını (`prosody z-score`), merak/zıtlık/sayısal şok yoğunluğunu (`curiosity`), görsel hareket enerjisini (`--video`) birleştirerek puanlar.
- Bağımlı bağlaçları ve intro dolgu cümlelerini eler; öznesiz başlayan doruk cümleleri için cümle başından özneyi (`anchor`) çözüp `suggested_headline` üretir.

### 2A. Kaynak Proje Modu (Remotion `build_project` varsa)
```bash
python scripts/apply_hook_remotion.py \
  --project build_project \
  --transcript transcript.json \
  --fixes fixes.json \
  --hook-start 73.98 \
  --hook-end 77.38 \
  --bridge-sec 0.45 \
  --shift-scenes
```
Ardından:
1. `build_project/src/Main.tsx` içinde Studio ön izlemesi için `<Audio src={staticFile('voice_hooked.wav')} />` güncellemesi yapılır.
2. `build_project/src/scenes/Scenes.tsx` başına Hook sahnesi + `0.40s` Rewind Bridge sahnesi eklenir (ilk ana sahnenin `inType`'ı `"none"` yerine `"whipRight"`/`"dissolve"` yapılır).
3. `build_project/src/components/Chrome.tsx` içinde `t < hookDur` iken `ÖN İZLEME` rozeti ve doruk saati, `hookDur <= t < shiftSec` iken geri sarma sayacı, `t >= shiftSec` iken `t - shiftSec` ile `00:00.00` sıfırlaması etkinleştirilir.
4. Kontrol et, render al ve ses miksajını çalıştır:
```bash
cd build_project
python <ucak-skill>/scripts/check_overruns.py src/scenes/Scenes.tsx public/clips --fps 30
npx remotion render src/index.ts Main out/edit_silent.mp4 --crf=17 --concurrency=3
python <ucak-skill>/scripts/mix_voice_forward.py mix.json
```

### 2B. Bağımsız MP4 Modu (Sadece bitmiş `.mp4` varsa)
```bash
python scripts/apply_hook_mp4.py \
  --input final.mp4 \
  --hook-start 73.98 \
  --hook-end 77.38 \
  --bridge-sec 0.40 \
  --headline "ÖN İZLEME // PEKİ BURAYA NASIL GELDİK?" \
  --out final_hooked.mp4
```

### 3. Otomatik Hook & QA Doğrulaması (`verify_hook.py`)
```bash
python scripts/verify_hook.py final_hooked.mp4 --hook-end 3.40 --shift-sec 3.85 --project build_project --sheet out/hook_sheet.png
```

---

## Rasyonalizasyon (Bahane) ve Kırmızı Bayraklar Tablosu

| Agent Bahanesi | Gerçek |
|---|---|
| *"Render 8 dakika sürüyor, `final.mp4`'ü `-c copy` ile kesip geçeyim."* | `-c copy` keyframe dışında donma ve ses-görüntü kayması üretir. Ayrıca kaynak proje varken `final.mp4` yaması zaman damgasını ve adım çubuğunu (`06 // ...`) bozar. |
| *"Whisper `73.70` demiş, `73.65` keseyim nefes payı olsun."* | Whisper başlangıcı gerçek akustik sınırdan kayabilir; `73.65`'te önceki kelimenin (`uçarken`) son hecesi hâlâ `-23 dB` seviyesindedir. Mutlaka `analyze_hook.py` sessizlik kapısını kullan. |
| *"Ama / Ve ile başlıyor ama sesi heyecanlı, idare eder."* | Bağlaçla açılan ilk saniye Instagram kaydırmasını durdurmaz; izleyiciye bağlam kopuk gelir. Bağımlı bağlaçları ele. |
| *"Hook ile 00:00 arasına siyah fade koyayım temiz dursun."* | Siyah ekran `blackdetect` kapısından kalır ve açık zeminli/hızlı Reels ritmini öldürür. Tema uyumlu flash/wipe geri sarma köprüsü kullan. |
| *"İlk 5 saniyeyi kullanıcı kendisi dinleyip kontrol etsin."* | Agent otomatik akustik + LUFS + `blackdetect` + altyazı senkron doğrulamasını (`verify_hook.py`) kendisi çalıştırmak zorundadır. |

**Kırmızı Bayraklar — DUR ve Düzelt:**
- Whisper JSON zamanını ses zarfına bakmadan doğrudan FFmpeg'e vermek
- Hook içinde `TEARDOWN`, `REMOTION`, `SKILL`, `AI` gibi iç terim göstermek
- Hook + Köprü eklendikten sonra `subtitles.ts` ve `mix.json` zamanlarını kaydırmayı unutmak
- `00:00` geçişinde `blackdetect` tetikleyen siyah fade bırakmak
