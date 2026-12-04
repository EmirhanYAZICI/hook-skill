# Instagram Reels / Shorts Hook Seçim ve Akustik Sınır Kuralları

## 1. İdeal Hook Süresi ve Ritim

- **Hedef aralık:** `2.0s – 3.5s` (sert alt sınır `1.8s`, sert üst sınır `3.8s`).
- `1.8s` altı izleyiciye cümleyi tamamlamadan kesinti hissi verir; `4.0s` üstü "ön izleme" olmaktan çıkar, videoyu uzatıp sıkıcılaştırır.

## 2. Akustik Sessizlik Kapısı (`<-45 dB`)

Whisper (`faster-whisper`) kelime başlangıç/bitiş zamanları konuşma hızına bağlı olarak `±100–300 ms` sapabilir. Bu nedenle kesim zamanı doğrudan Whisper'dan değil, **20 ms pencereyle ölçülen RMS ses enerjisinden** çıkarılır:

1. `ffmpeg` ile ses `16 kHz mono s16le` PCM'e açılır.
2. En az `60 ms` boyunca `RMS < -45 dB` olan sessizlik bölgeleri tespit edilir.
3. Her aday cümlenin başlangıç ve bitiş sınırı, en yakın gerçek sessizlik boşluğunun ortasına oturtulur (`gap_in`, `gap_out`).
4. Ses kesiminde ani DC sıçramasını (`click`) önlemek için başa ve sona `15 ms` doğrusal `afade` uygulanır.

## 3. Çok Sinyalli Akıllı Puanlama (`score_candidate_smart`)

`analyze_hook.py` tek bir konu sözlüğüne bağlı kalmadan herhangi bir dikey videoda (savunma, finans, teknoloji, hikâye) en yüksek tutma potansiyelli anı 6 boyutla puanlar:

| Sinyal Boyutu | Hesaplama | Açıklama |
|---|---|---|
| **Bağlaç & Dolgu Elemesi** | Zorunlu Filtre | `ama`, `fakat`, `çünkü`, `yani`, `ve`, `sonra` ile başlayanlar ve *"Merhaba arkadaşlar, hoş geldiniz, abone olmayı..."* gibi giriş/kapanış dolguları elenir. |
| **Konuşmacı Prosodi Z-Skoru** | `prosody` | Her kesitin ses yüksekliği (`RMS dB`) ve konuşma hızı (`WPS`) kendi konuşmacı ortalamasına göre normalize edilir; punch (crest factor) + cümle öncesi dramatik duraklama (`gap_in >= 0.20s`) ödüllendirilir. |
| **Merak Boşluğu & Zıtlık** | `curiosity` | Soru kancaları (`?`, `sence`, `nasıl`, `hangisi`), cümle içi zıtlık dönüşleri (`ama`, `aslında`, `bile`, `rağmen`, `instead`) ve niceliksel şok rakamları (`\d+`, `%`, `kat`). |
| **Evrensel Etki Kökleri** | `action_density` | Eylem, keşif, rekor, kriz, risk, gizem ve kırılma kökleri (`vurdu`, `rekor`, `gizli`, `sıfır`, `ilk`, `hata`, `milyon` vb.). |
| **Bütünlük & Özne Çözümü** | `completeness` | Tam yargı bitişi (`.?!`), çift taraflı temiz sessizlik (`>= 80 ms`) ve SOV cümle başından otomatik özne (`anchor`) tespiti (`KIZILELMA: ...`). |
| **Görsel Hareket Enerjisi** | `visual` (`--video`) | Video verilirse `ffmpeg` luma farkı zaman serisinden en dinamik sahne hareketine ek puan verir. |

## 4. Konuşma Sesi Özne Tamamlama Kuralı

Eğer seçilen doruk cümlesi özne ismi içermiyorsa (ör. `"Hedefi kendi radarıyla buldu ve Gökdoğan füzesiyle vurdu."`):
- Önce önceki kelimenin tam öncesinde temiz bir nefes boşluğu olup olmadığına bakılır (`"Kızılelma"` ile `"hedefi"` arası devamlı ise ekleme yapılmaz).
- Aday cümle **kesilmeden** korunur, görsel katmanda **ilk karede** (`frame 0`) kalın başlık bandı ile özne netleştirilir:
  - Örnek: `KIZILELMA: {KENDİ RADARIYLA} VURDU!`
  - Sol üst rozet: `ÖN İZLEME` | `01:14 // GÖKDOĞAN`
- Böylece izleyici hem doğal, kesintisiz ses akışını duyar hem de ilk 0.2 saniyede kimden bahsedildiğini anlar.

## 5. Geri Sarma / Ön İzleme Köprüsü (`0.35–0.45 sn`)

Hook tamamlandıktan hemen sonra videonun `00:00`'dan başlayacağını izleyiciye sezgisel anlatan kısa bir köprü yerleştirilir:
- **Süre:** `0.40–0.45 sn` (30 fps'de `12–14` kare).
- **Görsel:** Siyah karartma **kesinlikle yasaktır**. Tema zeminine uygun yüksek kontrastlı parlak flaş + diyagonal bıçak / hızlı geri sarma kartı:
  - Konstrüktivist tema: `#FCF9F2` arşiv kağıdı + `#D52B1E` 72° diyagonal süpürme + `01:17 → 00:00` geri sayan zaman damgası + `PEKİ BURAYA {NASIL GELDİK?}`.
  - Koyu taktiksel tema: `#0B1220` buzlu cam flaş + `#FFC21A` geri sarma göstergesi.
- **Ses:** Konuşma olmayan `0.45 sn` aralıkta `rewind_snap.wav` + yumuşak `whoosh.wav` (konuşmaya çarpmayacak şekilde `0.35x` ölçek + sidechain).
