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


