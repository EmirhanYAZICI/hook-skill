# hook-skil

Instagram Reels, YouTube Shorts ve dikey videolar (`1080x1920 @ 30 fps`) için **Cold-Open / Flash-Forward Hook** üretim ve senkronizasyon becerisi.

Videonun metnindeki ve seslendirmesindeki en heyecan verici, kendi başına mantıklı **2.0–3.6 saniyelik** doruk anını gerçek akustik sessizlik sınırlarından (`<-45 dB`) çıkarır; videonun `00:00` karesine yerleştirir ve **0.40 sn geri sarma köprüsü** (`rewind_snap.wav` + parlak kağıt/tema flaşı) ile hikayeyi sıfırdan başlatır.

## Öne Çıkan Yetenekler

- **`scripts/analyze_hook.py`:** `ffmpeg` 16 kHz PCM RMS zarfıyla gerçek `<-45 dB` sessizlik sınırlarını + 30 fps `tight_start`/`tight_end` kesimini bulur; konuşmacıya göre normalize prosodi z-skoru, merak/zıtlık/sayı yoğunluğu ve opsiyonel görsel hareket enerjisiyle (`--video`) herhangi bir konudaki en heyecanlı anı bulur, özne başlığı önerir (`suggested_headline`).
- **`scripts/apply_hook_remotion.py`:** Remotion projelerinde (`Scenes.tsx`, `subtitles.ts`, `mix.json`, `theme.ts`) hook seslendirmesini (`15 ms` micro-fade + köprü sessizliği), altyazı bloklarını, SFX/müzik zamanlamalarını ve `SceneBlock` zamanlarını **30 fps tam kare sınırına** hizalayarak senkron kaydırır.
- **`scripts/apply_hook_mp4.py`:** Kaynak projesi olmayan bitmiş `.mp4` videolarına doğrudan re-encode, siyah karartmasız geri sarma flaş köprüsü, `rewind_snap.wav` ve iki geçişli `loudnorm` (`-16.0 LUFS`, `True Peak <= -4.3 dBFS`) ile güvenli hook ekler.
- **`scripts/verify_hook.py`:** Çözünürlük, FPS, LUFS/True Peak, `blackdetect`, `freezedetect`, altyazı/miksaj senkronu ve arayüz hijyenini otomatik doğrular.

## Kurulum ve Test

```bash
cp -r hook-skil ~/.agents/skills/
cp -r hook-skil ~/.gemini/antigravity/skills/

python -m unittest discover -s tests -v
```
