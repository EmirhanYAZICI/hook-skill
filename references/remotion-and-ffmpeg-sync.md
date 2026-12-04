# Remotion ve FFmpeg Zaman Kaydırma Sözleşmesi

## 1. Kare Hizalaması (`FPS = 30`)

Tüm süreler `fps = 30` tam kare sınırına kilitlenir, aksi halde ses ile video arasında ondalık kayma birikir:

```python
hook_frames = round((hook_end - hook_start) * 30)
bridge_frames = round(bridge_sec * 30)
shift_frames = hook_frames + bridge_frames
shift_sec = round(shift_frames / 30.0, 4)
```

## 2. Remotion Projesi Güncelleme Kontrol Listesi

`apply_hook_remotion.py` çalıştırıldığında şu katmanların **tamamı** senkron güncellenir:

1. **Seslendirme (`public/voice_hooked.wav`):**
   - `hook_slice`: `voiceover[hook_start : hook_end]` + `15 ms` `afade=in/out`.
   - `bridge_silence`: tam `bridge_sec` (ör. `0.45s`) sessizlik (`anullsrc`, `48 kHz mono/stereo` eşleşmiş).
   - `full_voiceover`: orijinal `voice.mp3` + başında `10 ms` `afade=in`.
   - Birleştirme sonrası tam süre: `hook_dur + bridge_sec + orig_vo_dur`.
2. **Altyazılar (`src/data/subtitles.ts`):**
   - Hook aralığındaki kelimeler (`hook_start <= mid <= hook_end`) `0.00`'a sıfırlanır (`w.s - hook_start`, `w.e - hook_start`), `fixes.json` düzeltmeleri uygulanır ve `SUB_BLOCKS` başına eklenir.
   - Orijinal `SUB_BLOCKS` içindeki her blok ve kelime zamanına `+shift_sec` eklenir.
3. **Müzik ve SFX (`mix.json` + `sfx/n/rewind_snap.wav`):**
   - `rewind_snap.wav` sentezlenir (aşağı yükselen geri sarma taraması + mekanik tık).
   - `sfx/music_bed.wav` süresi `new_total_dur + 2.0s` altındaysa otomatik uzatılır.
   - Orijinal `cues` listesi `+shift_sec` kaydırılır; başa `[0.0, "whoosh", 0.65]`, `[0.10, "intro_hit", 0.78]` ve köprüye `[hook_dur, "rewind_snap", 0.75]` eklenir.
   - `mix.json` içindeki `voiceover`, `duration` ve `music.cut_at` güncellenir.
4. **Sahneler (`src/scenes/Scenes.tsx`, `src/Main.tsx`, `src/theme.ts`, `src/components/Chrome.tsx`):**
   - `Main.tsx` içindeki Studio ön izleme `<Audio>` kaynağı `staticFile('voice_hooked.wav')` yapılır.
   - `TOTAL_DUR` `orig_total_dur + shift_sec` olarak güncellenir.
   - Mevcut tüm `<SceneBlock fromSec={...} toSec={...}>` blokları `+shift_sec` kaydırılır.
   - En başa `HookScene` (`0 -> hook_dur`) ve `HookBridgeScene` (`hook_dur -> shift_sec`) yerleştirilir.
   - `Chrome.tsx` içinde `t < hook_dur` iken ön izleme rozeti + orijinal doruk zaman sayacı; `hook_dur <= t < shift_sec` iken `01:17 → 00:00` geri sarma animasyonu; `t >= shift_sec` iken `t - shift_sec` sıfırlanmış zaman sayacı gösterilir.

## 3. Bağımsız FFmpeg Modu (`apply_hook_mp4.py`)

Kaynak proje olmadığında FFmpeg şu güvenli zinciri uygular:
- `libx264 -crf 17 -preset medium -pix_fmt yuv420p -r 30` (asla `-c copy` kullanılmaz).
- Hook segmenti `[hook_start, hook_end]` kesilir, isteğe bağlı üst ön izleme etiketi (`drawbox` + `drawtext`, yalnızca temiz Türkçe ifadeler) eklenir.
- Siyah ekran yerine `0.40s` kağıt/aydınlık flaş köprüsü (`color=c=#F4EFE4` veya son kareden yüksek parlaklıklı `eq=brightness=0.35:saturation=0.3` + `rewind_snap.wav`) üretilir.
- İki geçişli `loudnorm` ile `-16.0 LUFS` / `True Peak <= -4.3 dBFS` garantilenir.
