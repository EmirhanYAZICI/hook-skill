# -*- coding: utf-8 -*-
"""Apply a cold-open 2-3.5s hook + bright rewind bridge directly onto any finished MP4 video.

Never uses -c copy (avoids keyframe freezes) and never dips to black (uses bright paper/highlight flash + rewind SFX).
Normalizes final audio with two-pass loudnorm (-16.0 LUFS, TP <= -4.3 dBFS).

Usage:
    python scripts/apply_hook_mp4.py --input final.mp4 --hook-start 74.00 --hook-end 77.40 --out final_hooked.mp4
"""
import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Optional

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


def _escape_drawtext(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace("%", "\\%")
    )


def apply_hook_to_mp4(
    input_mp4: Path,
    out_mp4: Path,
    hook_start: float,
    hook_end: float,
    bridge_sec: float = 0.40,
    badge_text: str = "ON IZLEME",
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

        # Optional clean badge on hook video (uses safe font if provided or system Impact/Arial)
        badge_filter = ""
        if badge_text and font_path and font_path.exists():
            fp_esc = str(font_path).replace("\\", "/").replace(":", "\\:")
            txt_esc = _escape_drawtext(badge_text)
            badge_filter = (
                f",drawbox=x=40:y=66:w=230:h=46:color=#D52B1E@0.95:t=fill"
                f",drawtext=fontfile='{fp_esc}':text='{txt_esc}':fontcolor=#FAF7EE:fontsize=24:x=58:y=78"
            )

        hook_fade_out = max(0.0, hook_dur - 0.015)
        main_dur = info["duration"]

        # Video: [hook] -> [bright paper flash bridge] -> [main video from 00:00]
        # Audio: [hook audio] -> [rewind SFX padded to bridge_dur] -> [main audio from 00:00]
        raw_concat = tmp_dir / "raw_concat.mp4"
        fc = (
            f"[0:v]trim=start={hook_start:.3f}:end={hook_end:.3f},setpts=PTS-STARTPTS,"
            f"fps={fps},scale={w}:{h},{sar_fix}{badge_filter}[hv];"
            f"color=c={bridge_color}:s={w}x{h}:r={fps}:d={bridge_dur:.3f},"
            f"drawbox=x=0:y={h // 2 - 12}:w={w}:h=24:color=#D52B1E@0.85:t=fill,{sar_fix}[bv];"
            f"[0:v]setpts=PTS-STARTPTS,fps={fps},scale={w}:{h},{sar_fix}[mv];"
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
            "-i", str(input_mp4),
            "-i", str(rewind_wav),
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
    ap.add_argument("--badge", default="ON IZLEME", help="Top badge text (empty to disable)")
    ap.add_argument("--bridge-color", default="#F4EFE4", help="Bridge flash hex color (never pure black)")
    ap.add_argument("--font", default=None, help="Optional TTF font path for badge drawtext")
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
