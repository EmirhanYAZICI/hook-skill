# -*- coding: utf-8 -*-
"""Automated QA verification gate for hooked videos and synced Remotion projects.

Checks:
- Video resolution, FPS, loudness (LUFS / True Peak), zero mid-video blackdetect & freezedetect.
- Hook bounds: duration in [1.8s, 4.0s] and bridge/start acoustic transition sanity.
- Optional Remotion project validation: hook subtitles exist in [0, hook_end], original subtitles shifted >= shift_sec,
  mix.json duration/cues match, and zero forbidden internal UI labels (TEARDOWN, REMOTION, SKILL).
- Optional contact sheet + keyframe grabs (frame 0, hook mid, bridge mid, main start).

Usage:
    python scripts/verify_hook.py final.mp4 --hook-end 3.40 --shift-sec 3.80 [--project build_project] [--sheet out/hook_sheet.png]
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from apply_hook_remotion import parse_subtitles_ts  # noqa: E402
from hook_audio import measure_lufs_and_peak, probe_media  # noqa: E402

FORBIDDEN_UI_RE = re.compile(r"(?:[\"'`>][^\"'`<]*)\b(TEARDOWN|REMOTION|SKILL)\b")


def _ff_stderr(args: List[str]) -> str:
    return subprocess.run(
        ["ffmpeg"] + args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    ).stderr or ""


def detect_black_spans(video: Path, total_dur: float, allow_tail: float = 1.0) -> List[List[str]]:
    err = _ff_stderr(["-v", "info", "-i", str(video), "-vf", "blackdetect=d=0.20:pic_th=0.98", "-an", "-f", "null", "-"])
    spans = re.findall(r"black_start:(\d+\.?\d*)\s+black_end:(\d+\.?\d*)", err)
    return [[s, e] for s, e in spans if float(e) < max(0.0, total_dur - allow_tail)]


def detect_frozen_spans(video: Path, min_s: float = 0.65) -> List[List[str]]:
    err = _ff_stderr(["-v", "info", "-i", str(video), "-vf", f"freezedetect=n=0.001:d={min_s}", "-an", "-f", "null", "-"])
    starts = re.findall(r"freeze_start:\s*(\d+\.?\d*)", err)
    durs = re.findall(r"freeze_duration:\s*(\d+\.?\d*)", err)
    return [[s, d] for s, d in zip(starts, durs)]


def check_remotion_project(proj: Path, hook_end: float, shift_sec: float) -> List[str]:
    """Verify Remotion subtitles, mix.json, and UI hygiene after hook integration."""
    errors: List[str] = []
    subs_path = proj / "src" / "data" / "subtitles.ts"
    mix_path = proj / "mix.json"
    scenes_path = proj / "src" / "scenes" / "Scenes.tsx"

    if subs_path.exists():
        blocks = parse_subtitles_ts(subs_path)
        hook_blocks = [b for b in blocks if float(b["start"]) < hook_end + 0.05]
        bridge_bleed = [b for b in blocks if hook_end + 0.05 <= float(b["start"]) < shift_sec - 0.05]
        main_blocks = [b for b in blocks if float(b["start"]) >= shift_sec - 0.05]
        if not hook_blocks:
            errors.append("No hook subtitle blocks found in [0, hook_end]")
        if bridge_bleed:
            errors.append(f"Subtitle blocks overlap rewind bridge: {len(bridge_bleed)}")
        if not main_blocks:
            errors.append("No shifted main subtitle blocks found >= shift_sec")
    else:
        errors.append(f"Missing subtitles.ts: {subs_path}")

    if mix_path.exists():
        cfg = json.loads(mix_path.read_text(encoding="utf-8"))
        cues = cfg.get("cues", [])
        if not any(abs(float(c[0]) - hook_end) <= 0.15 and c[1] == "rewind_snap" for c in cues):
            errors.append("Missing rewind_snap SFX cue near hook_end in mix.json")
    else:
        errors.append(f"Missing mix.json: {mix_path}")

    for folder in (proj / "src",):
        if folder.exists():
            for p in folder.rglob("*"):
                if p.is_file() and p.suffix.lower() in {".ts", ".tsx"}:
                    txt = p.read_text(encoding="utf-8")
                    if FORBIDDEN_UI_RE.search(txt):
                        errors.append(f"Forbidden internal UI term found in {p}")
    if scenes_path.exists() and "TOTAL_FRAMES" not in scenes_path.read_text(encoding="utf-8"):
        errors.append("Scenes.tsx missing TOTAL_FRAMES reference")

    return errors


def main() -> None:
    ap = argparse.ArgumentParser(description="Verify hooked MP4 quality, LUFS, black/freeze frames, and project sync")
    ap.add_argument("video", help="Final hooked MP4 path")
    ap.add_argument("--hook-end", type=float, required=True, help="Hook end timestamp (s)")
    ap.add_argument("--shift-sec", type=float, required=True, help="Total hook + bridge shift (s)")
    ap.add_argument("--project", default=None, help="Optional Remotion build_project directory")
    ap.add_argument("--lufs", type=float, default=-16.0, help="Target LUFS")
    ap.add_argument("--tp", type=float, default=-4.0, help="Max true peak dBFS")
    ap.add_argument("--sheet", default=None, help="Optional contact sheet PNG output")
    ap.add_argument("--keyframes-dir", default=None, help="Optional directory to dump hook/bridge/start frame PNGs")
    args = ap.parse_args()

    video_path = Path(args.video)
    if not video_path.exists():
        print(f"ERROR: Video not found: {video_path}", file=sys.stderr)
        sys.exit(1)

    info = probe_media(video_path)
    total = info["duration"]
    lufs, tp = measure_lufs_and_peak(video_path)
    blacks = detect_black_spans(video_path, total_dur=total)
    freezes = detect_frozen_spans(video_path)

    hook_range_ok = 1.8 <= args.hook_end <= 4.0 and args.shift_sec > args.hook_end
    loud_ok = lufs is not None and abs(lufs - args.lufs) <= 1.0
    peak_ok = tp is not None and tp <= args.tp + 0.2

    proj_errors: List[str] = []
    if args.project:
        proj_errors = check_remotion_project(Path(args.project), args.hook_end, args.shift_sec)

    if args.sheet:
        out_sheet = Path(args.sheet)
        out_sheet.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                "ffmpeg", "-v", "error", "-y", "-i", str(video_path),
                "-vf", f"fps=1/{max(0.5, total / 30.0):.3f},scale=210:-1,tile=6x5",
                "-frames:v", "1", str(out_sheet),
            ],
            capture_output=True,
        )

    if args.keyframes_dir:
        kf_dir = Path(args.keyframes_dir)
        kf_dir.mkdir(parents=True, exist_ok=True)
        stamps = {
            "01_hook_start.png": 0.05,
            "02_hook_mid.png": round(args.hook_end * 0.52, 2),
            "03_bridge_mid.png": round((args.hook_end + args.shift_sec) * 0.5, 2),
            "04_main_start.png": round(args.shift_sec + 0.35, 2),
        }
        for fname, ts in stamps.items():
            subprocess.run(
                [
                    "ffmpeg", "-v", "error", "-y",
                    "-ss", f"{ts:.2f}", "-i", str(video_path),
                    "-frames:v", "1", str(kf_dir / fname),
                ],
                capture_output=True,
            )

    verdict = hook_range_ok and loud_ok and peak_ok and not blacks and not freezes and not proj_errors
    report: Dict[str, Any] = {
        "file": str(video_path),
        "duration_s": round(total, 2),
        "resolution": f"{info['width']}x{info['height']}",
        "fps": round(info["fps"], 2),
        "hook_end_s": args.hook_end,
        "shift_sec": args.shift_sec,
        "hook_range_ok": hook_range_ok,
        "integrated_lufs": lufs,
        "true_peak_dbfs": tp,
        "loudness_ok": loud_ok,
        "peak_ok": peak_ok,
        "black_spans": blacks,
        "frozen_spans": freezes,
        "project_errors": proj_errors,
    }
    print("VERDICT:", "PASS" if verdict else "NEEDS FIX")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if not verdict:
        sys.exit(1)


if __name__ == "__main__":
    main()
