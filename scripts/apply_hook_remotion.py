# -*- coding: utf-8 -*-
"""Apply a cold-open hook + rewind bridge to a Remotion video project cleanly in sync.

Updates:
1. Slices hook voiceover from original voiceover with 15ms micro-fades, inserts silent rewind bridge,
   and prepends to full voiceover -> public/voice_hooked.wav (leaving original voice.mp3 untouched).
2. Prepends hook word blocks (0..hook_dur) + shifts all original SUB_BLOCKS (+shift_sec) in src/data/subtitles.ts.
3. Synthesizes sfx/n/rewind_snap.wav, extends sfx/music_bed.wav if needed, shifts mix.json cues (+shift_sec),
   and adds hook opener + rewind bridge cues.
4. Updates TOTAL_DUR in src/theme.ts and optionally shifts <SceneBlock fromSec toSec> in src/scenes/Scenes.tsx.

Usage:
    python scripts/apply_hook_remotion.py --project build_project --transcript transcript.json --hook-start 74.00 --hook-end 77.40 --bridge-sec 0.40 [--fixes fixes.json] [--shift-scenes]
"""
import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from hook_audio import (  # noqa: E402
    SR_MASTER,
    probe_media,
    run_cmd,
    synthesize_rewind_sfx,
)


def frame_align(hook_dur: float, bridge_sec: float, fps: int = 30) -> Tuple[int, int, int, float, float, float]:
    """Snap hook, bridge, and total shift durations to exact frame boundaries."""
    hook_frames = max(1, round(hook_dur * fps))
    bridge_frames = max(1, round(bridge_sec * fps))
    shift_frames = hook_frames + bridge_frames
    return (
        hook_frames,
        bridge_frames,
        shift_frames,
        round(hook_frames / fps, 4),
        round(bridge_frames / fps, 4),
        round(shift_frames / fps, 4),
    )


def apply_word_fixes(words: List[Dict[str, Any]], fixes: Dict[str, str]) -> List[Dict[str, Any]]:
    """Apply fixes.json merge ('a+b': 'ab') and replacement rules to Whisper word timestamps."""
    merges = {tuple(k.split("+")): v for k, v in fixes.items() if "+" in k}
    simple = {k: v for k, v in fixes.items() if "+" not in k}
    out: List[Dict[str, Any]] = []
    i = 0
    while i < len(words):
        matched = False
        for parts, val in merges.items():
            n = len(parts)
            if [w["w"] for w in words[i : i + n]] == list(parts):
                out.append({"w": val, "s": words[i]["s"], "e": words[i + n - 1]["e"]})
                i += n
                matched = True
                break
        if matched:
            continue

        cur = dict(words[i])
        if cur["w"].startswith("'") and out:
            out[-1]["w"] += cur["w"]
            out[-1]["e"] = cur["e"]
            i += 1
            continue

        cur["w"] = simple.get(cur["w"], cur["w"])
        out.append(cur)
        i += 1
    return out


def build_blocks(words: List[Dict[str, Any]], max_words: int = 3, max_chars: int = 23, max_span: float = 1.45) -> List[Dict[str, Any]]:
    """Group timed words into crisp 1-3 word Reels subtitle blocks."""
    blocks: List[Dict[str, Any]] = []
    buf: List[Dict[str, Any]] = []
    for w in words:
        if buf:
            cand = " ".join(x["w"] for x in buf) + " " + w["w"]
            span = w["e"] - buf[0]["s"]
            ends_clause = buf[-1]["w"][-1:] in ".?!:,"
            if len(buf) >= max_words or len(cand) > max_chars or span > max_span or ends_clause:
                blocks.append({
                    "text": " ".join(x["w"] for x in buf),
                    "start": round(buf[0]["s"], 3),
                    "end": round(buf[-1]["e"], 3),
                    "words": buf,
                })
                buf = []
        buf.append(w)
    if buf:
        blocks.append({
            "text": " ".join(x["w"] for x in buf),
            "start": round(buf[0]["s"], 3),
            "end": round(buf[-1]["e"], 3),
            "words": buf,
        })
    return blocks


def parse_subtitles_ts(ts_path: Path) -> List[Dict[str, Any]]:
    """Extract SUB_BLOCKS JSON array from an existing subtitles.ts file."""
    raw = ts_path.read_text(encoding="utf-8")
    m = re.search(r"export\s+const\s+SUB_BLOCKS\s*:\s*SubBlock\[\]\s*=\s*(\[.*\])\s*;", raw, re.S)
    if not m:
        raise ValueError(f"Could not locate SUB_BLOCKS array in {ts_path}")
    return json.loads(m.group(1))


def write_subtitles_ts(ts_path: Path, blocks: List[Dict[str, Any]]) -> None:
    """Write formatted SUB_BLOCKS back to TypeScript."""
    lines = [
        "// Auto-generated from Whisper word timestamps (with cold-open hook sync)",
        "export type SubWord = {w: string; s: number; e: number};",
        "export type SubBlock = {text: string; start: number; end: number; words: SubWord[]};",
        "",
        "export const SUB_BLOCKS: SubBlock[] = " + json.dumps(blocks, ensure_ascii=False, indent=2) + ";",
        "",
    ]
    ts_path.write_text("\n".join(lines), encoding="utf-8")


def shift_subtitles_blocks(
    orig_blocks: List[Dict[str, Any]],
    transcript_words: List[Dict[str, Any]],
    hook_start: float,
    hook_end: float,
    hook_dur_aligned: float,
    shift_sec: float,
    fixes: Optional[Dict[str, str]] = None,
) -> List[Dict[str, Any]]:
    """Prepend re-timed hook subtitle blocks and shift all original blocks by +shift_sec."""
    raw_words = [
        {"w": str(w["word"]).strip(), "s": float(w["start"]), "e": float(w["end"])}
        for w in transcript_words
    ]
    fixed_words = apply_word_fixes(raw_words, fixes or {})
    hook_words: List[Dict[str, Any]] = []
    for w in fixed_words:
        mid = (w["s"] + w["e"]) * 0.5
        if hook_start - 0.02 <= mid <= hook_end + 0.02:
            rel_s = max(0.0, round(w["s"] - hook_start, 3))
            rel_e = min(hook_dur_aligned, max(rel_s + 0.04, round(w["e"] - hook_start, 3)))
            hook_words.append({"w": w["w"], "s": rel_s, "e": rel_e})

    if hook_words:
        # Capitalize first word cleanly if lowercase mid-sentence pickup (e.g. 'hedefi' -> 'Hedefi')
        first_w = hook_words[0]["w"]
        if first_w and first_w[0].islower():
            hook_words[0]["w"] = first_w[0].upper() + first_w[1:]

    hook_blocks = build_blocks(hook_words)
    shifted_orig: List[Dict[str, Any]] = []
    for blk in orig_blocks:
        shifted_orig.append({
            "text": blk["text"],
            "start": round(float(blk["start"]) + shift_sec, 3),
            "end": round(float(blk["end"]) + shift_sec, 3),
            "words": [
                {
                    "w": wd["w"],
                    "s": round(float(wd["s"]) + shift_sec, 3),
                    "e": round(float(wd["e"]) + shift_sec, 3),
                }
                for wd in blk["words"]
            ],
        })
    return hook_blocks + shifted_orig


def build_hooked_voiceover(
    orig_vo: Path,
    out_vo: Path,
    hook_start: float,
    hook_end: float,
    hook_dur_aligned: float,
    bridge_sec_aligned: float,
) -> Path:
    """Slice hook voiceover, insert exact silent bridge, and concat with original voiceover."""
    out_vo.parent.mkdir(parents=True, exist_ok=True)
    fade_out_st = max(0.0, hook_dur_aligned - 0.015)
    fc = (
        f"[0:a]aresample={SR_MASTER},aformat=channel_layouts=mono,"
        f"atrim=start={hook_start}:end={hook_end},asetpts=PTS-STARTPTS,"
        f"apad=whole_dur={hook_dur_aligned},atrim=0:{hook_dur_aligned},"
        f"afade=t=in:st=0:d=0.015,afade=t=out:st={fade_out_st:.4f}:d=0.015[hv];"
        f"anullsrc=r={SR_MASTER}:cl=mono:d={bridge_sec_aligned:.4f}[br];"
        f"[0:a]aresample={SR_MASTER},aformat=channel_layouts=mono,"
        f"afade=t=in:st=0:d=0.010[mv];"
        f"[hv][br][mv]concat=n=3:v=0:a=1[out]"
    )
    run_cmd(["ffmpeg", "-v", "error", "-y", "-i", str(orig_vo), "-filter_complex", fc, "-map", "[out]", "-c:a", "pcm_f32le", str(out_vo)])
    return out_vo


def ensure_music_length(music_path: Path, min_dur: float) -> None:
    """Loop-extend music_bed.wav cleanly if shorter than min_dur."""
    if not music_path.exists():
        return
    info = probe_media(music_path)
    if info["duration"] >= min_dur:
        return
    tmp = music_path.with_name(music_path.stem + "_ext.wav")
    fade_st = max(0.0, min_dur - 0.8)
    run_cmd([
        "ffmpeg",
        "-v",
        "error",
        "-y",
        "-stream_loop",
        "-1",
        "-i",
        str(music_path),
        "-t",
        f"{min_dur:.3f}",
        "-af",
        f"afade=t=out:st={fade_st:.3f}:d=0.75,aresample={SR_MASTER}",
        "-c:a",
        "pcm_f32le",
        str(tmp),
    ])
    tmp.replace(music_path)


def update_mix_config(
    mix_path: Path,
    hook_dur_aligned: float,
    shift_sec: float,
    new_voiceover_rel: str,
) -> Dict[str, Any]:
    """Shift mix.json cues, update total duration, add hook + rewind SFX cues."""
    cfg = json.loads(mix_path.read_text(encoding="utf-8"))
    orig_dur = float(cfg["duration"])
    new_dur = round(orig_dur + shift_sec, 3)

    orig_cues = cfg.get("cues", [])
    shifted_cues = [
        [round(float(t) + shift_sec, 3), name, gain]
        for t, name, gain in orig_cues
    ]

    hook_cues = [
        [0.0, "whoosh", 0.62],
        [0.08, "intro_hit", 0.78],
        [round(hook_dur_aligned, 3), "rewind_snap", 0.80],
    ]
    cfg["cues"] = hook_cues + shifted_cues
    cfg["voiceover"] = new_voiceover_rel
    cfg["duration"] = new_dur
    if isinstance(cfg.get("music"), dict):
        orig_cut = float(cfg["music"].get("cut_at", orig_dur - 0.8))
        cfg["music"]["cut_at"] = round(orig_cut + shift_sec, 3)

    mix_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return cfg


def update_theme_total_dur(theme_path: Path, new_total_dur: float, fps: int = 30) -> None:
    """Update TOTAL_DUR constant in src/theme.ts cleanly."""
    src = theme_path.read_text(encoding="utf-8")
    expected_frames = round(new_total_dur * fps)
    updated, count = re.subn(
        r"(export\s+const\s+TOTAL_DUR\s*=\s*)[0-9.]+([^;\n]*);",
        rf"\g<1>{new_total_dur:.2f}; // shifted for cold-open hook ({expected_frames} frames @ {fps}fps)",
        src,
        count=1,
    )
    if count != 1:
        raise ValueError(f"Could not update TOTAL_DUR in {theme_path}")
    theme_path.write_text(updated, encoding="utf-8")


def shift_scenes_tsx(scenes_path: Path, shift_sec: float) -> int:
    """Shift only <SceneBlock fromSec toSec> attributes and TOTAL_FRAMES - f(X) offsets in Scenes.tsx."""
    src = scenes_path.read_text(encoding="utf-8")
    shifted_blocks = 0

    def _shift_tag(match: re.Match) -> str:
        nonlocal shifted_blocks
        tag = match.group(0)
        tag = re.sub(
            r"(fromSec\s*=\s*\{)([0-9.]+)(\})",
            lambda m: f"{m.group(1)}{round(float(m.group(2)) + shift_sec, 3)}{m.group(3)}",
            tag,
        )
        tag = re.sub(
            r"(toSec\s*=\s*\{)([0-9.]+)(\})",
            lambda m: f"{m.group(1)}{round(float(m.group(2)) + shift_sec, 3)}{m.group(3)}",
            tag,
        )
        shifted_blocks += 1
        return tag

    out = re.sub(r"<SceneBlock\b[^>]*?>", _shift_tag, src, flags=re.S)
    # Also update any explicit TOTAL_FRAMES - f(sceneStart) expressions so final sub-block keeps exact duration
    out = re.sub(
        r"(TOTAL_FRAMES\s*-\s*f\()([0-9.]+)(\))",
        lambda m: f"{m.group(1)}{round(float(m.group(2)) + shift_sec, 3)}{m.group(3)}",
        out,
    )
    scenes_path.write_text(out, encoding="utf-8")
    return shifted_blocks


def main() -> None:
    ap = argparse.ArgumentParser(description="Apply cold-open hook sync to a Remotion video project")
    ap.add_argument("--project", required=True, help="Remotion build_project directory")
    ap.add_argument("--transcript", required=True, help="Whisper transcript.json")
    ap.add_argument("--fixes", default=None, help="Optional ASR fixes.json")
    ap.add_argument("--hook-start", type=float, required=True, help="Acoustic hook start time (s)")
    ap.add_argument("--hook-end", type=float, required=True, help="Acoustic hook end time (s)")
    ap.add_argument("--bridge-sec", type=float, default=0.40, help="Rewind bridge duration (s)")
    ap.add_argument("--fps", type=int, default=30, help="Composition FPS (default: 30)")
    ap.add_argument("--shift-scenes", action="store_true", help="Shift SceneBlock fromSec/toSec in src/scenes/Scenes.tsx")
    args = ap.parse_args()

    proj = Path(args.project)
    mix_path = proj / "mix.json"
    subs_path = proj / "src" / "data" / "subtitles.ts"
    theme_path = proj / "src" / "theme.ts"
    scenes_path = proj / "src" / "scenes" / "Scenes.tsx"
    transcript_path = Path(args.transcript)

    if args.hook_end <= args.hook_start:
        print("ERROR: hook-end must be > hook-start", file=sys.stderr)
        sys.exit(2)

    hook_f, bridge_f, shift_f, hook_dur_a, bridge_a, shift_sec = frame_align(
        args.hook_end - args.hook_start,
        args.bridge_sec,
        fps=args.fps,
    )

    mix_cfg = json.loads(mix_path.read_text(encoding="utf-8"))
    orig_vo_rel = mix_cfg["voiceover"]
    orig_vo = proj / orig_vo_rel
    if orig_vo.name == "voice_hooked.wav" and (proj / "public" / "voice.mp3").exists():
        orig_vo = proj / "public" / "voice.mp3"

    hooked_vo = proj / "public" / "voice_hooked.wav"
    build_hooked_voiceover(orig_vo, hooked_vo, args.hook_start, args.hook_end, hook_dur_a, bridge_a)

    # Generate rewind_snap.wav in sfx_dir
    sfx_dir = proj / mix_cfg.get("sfx_dir", "sfx/n")
    synthesize_rewind_sfx(sfx_dir / "rewind_snap.wav", dur=max(0.35, bridge_a))

    # Update subtitles.ts
    transcript_data = json.loads(transcript_path.read_text(encoding="utf-8"))
    fixes_data = json.loads(Path(args.fixes).read_text(encoding="utf-8")) if args.fixes else {}
    orig_blocks = parse_subtitles_ts(subs_path)
    new_blocks = shift_subtitles_blocks(
        orig_blocks=orig_blocks,
        transcript_words=transcript_data["word_timestamps"],
        hook_start=args.hook_start,
        hook_end=args.hook_end,
        hook_dur_aligned=hook_dur_a,
        shift_sec=shift_sec,
        fixes=fixes_data,
    )
    write_subtitles_ts(subs_path, new_blocks)

    # Update mix.json & extend music_bed if needed
    updated_mix = update_mix_config(mix_path, hook_dur_a, shift_sec, "public/voice_hooked.wav")
    if isinstance(updated_mix.get("music"), dict) and updated_mix["music"].get("file"):
        ensure_music_length(proj / updated_mix["music"]["file"], updated_mix["duration"] + 2.0)

    # Update TOTAL_DUR in theme.ts
    update_theme_total_dur(theme_path, updated_mix["duration"], fps=args.fps)

    shifted_count = 0
    if args.shift_scenes and scenes_path.exists():
        shifted_count = shift_scenes_tsx(scenes_path, shift_sec)

    print(
        json.dumps(
            {
                "hook_dur_sec": hook_dur_a,
                "hook_frames": hook_f,
                "bridge_sec": bridge_a,
                "bridge_frames": bridge_f,
                "shift_sec": shift_sec,
                "shift_frames": shift_f,
                "new_total_dur": updated_mix["duration"],
                "subtitle_blocks": len(new_blocks),
                "scenes_shifted": shifted_count,
                "voice_hooked": str(hooked_vo),
            },
            indent=2,
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
