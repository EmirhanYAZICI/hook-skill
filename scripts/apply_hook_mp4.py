# -*- coding: utf-8 -*-
"""Apply a cold-open 2-3.5s hook + bright Constructivist rewind bridge directly onto any finished MP4 video.

Never uses -c copy (avoids keyframe freezes) and never dips to black (uses bright paper/highlight flash + rewind SFX).
Normalizes final audio with two-pass loudnorm (-16.0 LUFS, TP <= -4.3 dBFS).

Usage:
    python scripts/apply_hook_mp4.py --input final.mp4 --hook-start 20.90 --hook-end 23.30 --out final_hooked.mp4
"""
import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Optional, Tuple

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from hook_audio import (  # noqa: E402
    SR_MASTER,
    measure_lufs_and_peak,
    probe_media,
    run_cmd,
    synthesize_rewind_sfx,
    two_pass_loudnorm,
)


def _find_turkish_font(preferred: Optional[Path] = None) -> Optional[Path]:
    candidates = [
        preferred,
        Path(r"C:\Windows\Fonts\arialbd.ttf"),
        Path(r"C:\Windows\Fonts\consolab.ttf"),
        Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ]
    for p in candidates:
        if p and p.exists():
            return p
    return None


def _render_constructivist_assets(
    tmp_dir: Path,
    w: int,
    h: int,
    badge_text: str,
    bridge_color: str,
    font_path: Optional[Path],
) -> Tuple[Optional[Path], Optional[Path]]:
    """Render crisp Constructivist RGBA hook badge overlay and bright 1080x1920 rewind bridge PNG via PIL."""
    try:
        from PIL import Image, ImageDraw, ImageFont  # type: ignore
    except ImportError:
        return None, None

    f_bold = _find_turkish_font(font_path)
    f_mono = _find_turkish_font(Path(r"C:\Windows\Fonts\consolab.ttf")) or f_bold

    def load_font(p: Optional[Path], size: int):
        if p and p.exists():
            return ImageFont.truetype(str(p), size)
        return ImageFont.load_default()

    # 1. Hook top-left badge overlay (covers DOSYA // ... red left pill cleanly at 42..231, 134..165)
    badge_png: Optional[Path] = None
    if badge_text:
        ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)
        bx0, by0, bx1, by1 = 42, 134, 231, 165
        d.rectangle([bx0, by0, bx1, by1], fill=(213, 43, 30, 255))
        font_b = load_font(f_mono, 18)
        bbox = d.textbbox((0, 0), badge_text, font=font_b)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        tx = bx0 + (bx1 - bx0 - tw) // 2 - bbox[0]
        ty = by0 + (by1 - by0 - th) // 2 - bbox[1]
        d.text((tx, ty), badge_text, fill=(250, 247, 238, 255), font=font_b)
        badge_png = tmp_dir / "hook_badge_overlay.png"
        ov.save(badge_png)

    # 2. Bright Archival Constructivist Rewind Bridge Frame (1080x1920)
    bg_hex = bridge_color.lstrip("#")
    bg_rgb = tuple(int(bg_hex[i : i + 2], 16) for i in (0, 2, 4)) if len(bg_hex) == 6 else (244, 239, 228)
    ink = (20, 18, 16)
    red = (213, 43, 30)
    ivory = (250, 247, 238)
    paper_hi = (252, 249, 242)

    br = Image.new("RGB", (w, h), bg_rgb)
    draw = ImageDraw.Draw(br)

    # Subtle 48px drafting grid
    for gx in range(0, w, 48):
        draw.line([(gx, 0), (gx, h)], fill=(234, 228, 216), width=1)
    for gy in range(0, h, 48):
        draw.line([(0, gy), (w, gy)], fill=(234, 228, 216), width=1)

    # Diagonal crimson accent rails
    draw.line([(w - 380, 310), (w + 40, 195)], fill=(238, 207, 198), width=22)
    draw.line([(0, h - 190), (360, h - 295)], fill=(238, 207, 198), width=14)

    # Top masthead & timecode
    font_sm = load_font(f_mono, 18)
    draw.rounded_rectangle([40, 132, 340, 168], radius=7, fill=paper_hi, outline=ink, width=3)
    draw.rectangle([42, 134, 175, 166], fill=red)
    draw.text((54, 141), "BAŞA SAR", fill=ivory, font=font_sm)
    draw.text((190, 141), "00:00.00", fill=ink, font=font_sm)

    draw.rounded_rectangle([w - 200, 132, w - 40, 168], radius=7, fill=paper_hi, outline=ink, width=3)
    draw.ellipse([w - 184, 144, w - 172, 156], fill=red)
    draw.text((w - 160, 141), "00:00.00", fill=ink, font=font_sm)

    # Headline banner above main card
    draw.rounded_rectangle([185, 466, w - 175, 534], radius=8, fill=red)
    draw.rounded_rectangle([180, 460, w - 180, 528], radius=8, fill=paper_hi, outline=ink, width=3)
    font_hl = load_font(f_bold, 36)
    hl_txt = "PEKİ HİKAYE NASIL BAŞLIYOR?"
    hb = draw.textbbox((0, 0), hl_txt, font=font_hl)
    draw.text(((w - (hb[2] - hb[0])) // 2 - hb[0], 476), hl_txt, fill=ink, font=font_hl)

    # Central Constructivist Rewind Card
    draw.rounded_rectangle([48, 566, w - 32, 1126], radius=10, fill=(232, 192, 184))
    draw.rounded_rectangle([40, 556, w - 40, 1118], radius=10, fill=paper_hi, outline=ink, width=4)

    # Red rewind pill inside card
    pill_w, pill_h = 540, 86
    px0 = (w - pill_w) // 2
    py0 = 720
    draw.rounded_rectangle([px0 + 7, py0 + 7, px0 + pill_w + 7, py0 + pill_h + 7], radius=8, fill=ink)
    draw.rounded_rectangle([px0, py0, px0 + pill_w, py0 + pill_h], radius=8, fill=red, outline=ink, width=3)
    font_pill = load_font(f_mono, 36)
    p_txt = "<<  BAŞA SAR  ->  00:00"
    pb = draw.textbbox((0, 0), p_txt, font=font_pill)
    draw.text(((w - (pb[2] - pb[0])) // 2 - pb[0], py0 + 24), p_txt, fill=ivory, font=font_pill)

    font_big = load_font(f_bold, 44)
    b_txt = "BAŞTAN İZLEYELİM"
    bb = draw.textbbox((0, 0), b_txt, font=font_big)
    draw.text(((w - (bb[2] - bb[0])) // 2 - bb[0], 848), b_txt, fill=ink, font=font_big)

    font_sub = load_font(f_mono, 20)
    s_txt = "00:00 // İLK SAHNE BAŞLIYOR"
    sb = draw.textbbox((0, 0), s_txt, font=font_sub)
    draw.text(((w - (sb[2] - sb[0])) // 2 - sb[0], 914), s_txt, fill=(69, 63, 55), font=font_sub)

    bridge_png = tmp_dir / "rewind_bridge.png"
    br.save(bridge_png)
    return badge_png, bridge_png


def apply_hook_to_mp4(
    input_mp4: Path,
    out_mp4: Path,
    hook_start: float,
    hook_end: float,
    bridge_sec: float = 0.40,
    badge_text: str = "ÖN İZLEME",
    bridge_color: str = "#F4EFE4",
    font_path: Optional[Path] = None,
    target_lufs: float = -16.0,
    target_tp: float = -4.3,
) -> Path:
    """Create a hooked MP4 by prepending [hook_start..hook_end] + bright rewind bridge + full video."""
    info = probe_media(input_mp4)
    if not info["has_video"] or not info["has_audio"]:
        raise ValueError(f"Input must contain both video and audio streams: {input_mp4}")
    if hook_end <= hook_start or hook_end > info["duration"] + 0.05:
        raise ValueError(f"Invalid hook range {hook_start}..{hook_end} for duration {info['duration']}")

    fps = round(info["fps"]) if info["fps"] > 0 else 30
    w, h = info["width"] or 1080, info["height"] or 1920
    hook_dur = round((hook_end - hook_start) * fps) / float(fps)
    bridge_dur = max(0.30, round(bridge_sec * fps) / float(fps))
    sar_fix = "setsar=1"

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        rewind_wav = synthesize_rewind_sfx(tmp_dir / "rewind_snap.wav", dur=bridge_dur)
        badge_png, bridge_png = _render_constructivist_assets(
            tmp_dir=tmp_dir,
            w=w,
            h=h,
            badge_text=badge_text,
            bridge_color=bridge_color,
            font_path=font_path,
        )

        hook_fade_out = max(0.0, hook_dur - 0.015)
        main_dur = info["duration"]
        raw_concat = tmp_dir / "raw_concat.mp4"

        inputs = ["-i", str(input_mp4), "-i", str(rewind_wav)]
        next_idx = 2
        if badge_png and bridge_png:
            inputs += ["-loop", "1", "-t", f"{hook_dur:.3f}", "-i", str(badge_png)]
            badge_idx = next_idx
            next_idx += 1
            inputs += ["-loop", "1", "-t", f"{bridge_dur:.3f}", "-i", str(bridge_png)]
            bridge_idx = next_idx
            fc_video = (
                f"[0:v]trim=start={hook_start:.3f}:end={hook_end:.3f},setpts=PTS-STARTPTS,"
                f"fps={fps},scale={w}:{h},{sar_fix}[hv_base];"
                f"[hv_base][{badge_idx}:v]overlay=0:0:shortest=1,{sar_fix}[hv];"
                f"[{bridge_idx}:v]fps={fps},scale={w}:{h},format=yuv420p,{sar_fix}[bv];"
            )
        elif bridge_png:
            inputs += ["-loop", "1", "-t", f"{bridge_dur:.3f}", "-i", str(bridge_png)]
            bridge_idx = next_idx
            fc_video = (
                f"[0:v]trim=start={hook_start:.3f}:end={hook_end:.3f},setpts=PTS-STARTPTS,"
                f"fps={fps},scale={w}:{h},{sar_fix}[hv];"
                f"[{bridge_idx}:v]fps={fps},scale={w}:{h},format=yuv420p,{sar_fix}[bv];"
            )
        else:
            fc_video = (
                f"[0:v]trim=start={hook_start:.3f}:end={hook_end:.3f},setpts=PTS-STARTPTS,"
                f"fps={fps},scale={w}:{h},{sar_fix}[hv];"
                f"color=c={bridge_color}:s={w}x{h}:r={fps}:d={bridge_dur:.3f},"
                f"drawbox=x=0:y={h // 2 - 12}:w={w}:h=24:color=#D52B1E@0.85:t=fill,{sar_fix}[bv];"
            )

        fc = (
            fc_video
            + f"[0:v]setpts=PTS-STARTPTS,fps={fps},scale={w}:{h},{sar_fix}[mv];"
            f"[hv][bv][mv]concat=n=3:v=1:a=0[vout];"
            f"[0:a]aresample={SR_MASTER},atrim=start={hook_start:.3f}:end={hook_end:.3f},asetpts=PTS-STARTPTS,"
            f"apad=whole_dur={hook_dur:.3f},atrim=0:{hook_dur:.3f},"
            f"afade=t=in:st=0:d=0.015,afade=t=out:st={hook_fade_out:.3f}:d=0.015[ha];"
            f"[1:a]aresample={SR_MASTER},aformat=channel_layouts=stereo,volume=0.85,"
            f"apad=whole_dur={bridge_dur:.3f},atrim=0:{bridge_dur:.3f}[ba];"
            f"[0:a]aresample={SR_MASTER},afade=t=in:st=0:d=0.012,atrim=0:{main_dur:.3f}[ma];"
            f"[ha][ba][ma]concat=n=3:v=0:a=1[aout]"
        )

        run_cmd([
            "ffmpeg", "-v", "error", "-y",
            *inputs,
            "-filter_complex", fc,
            "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-crf", "17", "-preset", "medium", "-pix_fmt", "yuv420p",
            "-c:a", "pcm_f32le",
            str(raw_concat),
        ])

        norm_wav = two_pass_loudnorm(raw_concat, tmp_dir / "master.wav", target_lufs=target_lufs, target_tp=target_tp)
        out_mp4.parent.mkdir(parents=True, exist_ok=True)
        run_cmd([
            "ffmpeg", "-v", "error", "-y",
            "-i", str(raw_concat),
            "-i", str(norm_wav),
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "320k",
            "-movflags", "+faststart", "-shortest",
            str(out_mp4),
        ])
    return out_mp4


def main() -> None:
    ap = argparse.ArgumentParser(description="Prepend a cold-open hook + bright rewind bridge to any finished MP4")
    ap.add_argument("--input", required=True, help="Source finished MP4")
    ap.add_argument("--hook-start", type=float, required=True, help="Hook start second")
    ap.add_argument("--hook-end", type=float, required=True, help="Hook end second")
    ap.add_argument("--bridge-sec", type=float, default=0.40, help="Rewind bridge duration (s)")
    ap.add_argument("--badge", default="ÖN İZLEME", help="Top badge text (empty to disable)")
    ap.add_argument("--bridge-color", default="#F4EFE4", help="Bridge flash hex color (never pure black)")
    ap.add_argument("--font", default=None, help="Optional TTF font path for badge and bridge text")
    ap.add_argument("--lufs", type=float, default=-16.0, help="Target integrated LUFS")
    ap.add_argument("--tp", type=float, default=-4.3, help="Target true peak dBFS")
    ap.add_argument("--out", required=True, help="Output hooked MP4 path")
    args = ap.parse_args()

    out_path = apply_hook_to_mp4(
        input_mp4=Path(args.input),
        out_mp4=Path(args.out),
        hook_start=args.hook_start,
        hook_end=args.hook_end,
        bridge_sec=args.bridge_sec,
        badge_text=args.badge,
        bridge_color=args.bridge_color,
        font_path=Path(args.font) if args.font else None,
        target_lufs=args.lufs,
        target_tp=args.tp,
    )
    lufs, tp = measure_lufs_and_peak(out_path)
    info = probe_media(out_path)
    print(json.dumps({
        "out": str(out_path),
        "duration": round(info["duration"], 3),
        "lufs": lufs,
        "true_peak_dbfs": tp,
    }, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
