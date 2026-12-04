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
