# -*- coding: utf-8 -*-
"""Shared audio, acoustic boundary, SFX synthesis, and loudness helpers for hook-skil."""
import json
import math
import re
import subprocess
import wave
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

SR_ANALYSIS = 16000
SR_MASTER = 48000


def run_cmd(cmd: List[str]) -> subprocess.CompletedProcess:
    """Execute a subprocess command and raise RuntimeError with stderr tail on failure."""
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "")[-2000:]
        raise RuntimeError(f"Command failed ({proc.returncode}): {' '.join(cmd[:6])}...\n{tail}")
    return proc


def probe_media(path: Path) -> Dict[str, Any]:
    """Return duration, fps, width, height, and audio presence via ffprobe."""
    proc = run_cmd([
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration:stream=codec_type,width,height,r_frame_rate,sample_rate,channels",
        "-of",
        "json",
        str(path),
    ])
    data = json.loads(proc.stdout or "{}")
    dur = float((data.get("format") or {}).get("duration") or 0.0)
    v_stream = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
    fps = 0.0
    if v_stream and v_stream.get("r_frame_rate"):
        num, _, den = str(v_stream["r_frame_rate"]).partition("/")
        if den and float(den) > 0:
            fps = float(num) / float(den)
        elif num:
            fps = float(num)
    return {
        "duration": dur,
        "has_video": v_stream is not None,
        "has_audio": a_stream is not None,
        "width": int(v_stream["width"]) if v_stream and "width" in v_stream else 0,
        "height": int(v_stream["height"]) if v_stream and "height" in v_stream else 0,
        "fps": fps,
        "sample_rate": int(a_stream["sample_rate"]) if a_stream and "sample_rate" in a_stream else 0,
        "channels": int(a_stream["channels"]) if a_stream and "channels" in a_stream else 0,
    }


def load_pcm_mono(path: Path, sample_rate: int = SR_ANALYSIS) -> np.ndarray:
    """Decode any audio or video file to normalized mono float32 PCM via ffmpeg."""
    proc = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(path),
            "-vn",
            "-f",
            "s16le",
            "-ac",
            "1",
            "-ar",
            str(sample_rate),
            "-",
        ],
        capture_output=True,
        check=True,
    )
    if not proc.stdout:
        return np.zeros(0, dtype=np.float32)
    return np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def compute_rms_db_frames(
    samples: np.ndarray,
    sample_rate: int = SR_ANALYSIS,
    win_ms: float = 20.0,
) -> List[Tuple[float, float]]:
    """Return list of (center_time_sec, rms_db) across fixed short windows."""
    win = max(1, int(sample_rate * (win_ms / 1000.0)))
    frames: List[Tuple[float, float]] = []
    for i in range(0, max(0, len(samples) - win + 1), win):
        seg = samples[i : i + win]
        rms = float(np.sqrt(np.mean(seg * seg) + 1e-12))
        db = 20.0 * math.log10(rms + 1e-9)
        frames.append(((i + win * 0.5) / sample_rate, db))
    return frames


def detect_silence_regions(
    samples: np.ndarray,
    sample_rate: int = SR_ANALYSIS,
    silence_db: float = -45.0,
    min_silence_ms: float = 60.0,
    win_ms: float = 20.0,
) -> List[Tuple[float, float]]:
    """Detect contiguous silence spans where RMS stays below silence_db for >= min_silence_ms."""
    frames = compute_rms_db_frames(samples, sample_rate=sample_rate, win_ms=win_ms)
    if not frames:
        return []
    half_win = (win_ms / 1000.0) * 0.5
    min_sil_sec = min_silence_ms / 1000.0
    regions: List[Tuple[float, float]] = []
    in_sil = False
    start_t = 0.0
    for t, db in frames:
        if db < silence_db:
            if not in_sil:
                in_sil = True
                start_t = max(0.0, t - half_win)
        else:
            if in_sil:
                end_t = max(start_t, t - half_win)
                if end_t - start_t >= min_sil_sec:
                    regions.append((round(start_t, 3), round(end_t, 3)))
                in_sil = False
    if in_sil:
        end_t = len(samples) / float(sample_rate)
        if end_t - start_t >= min_sil_sec:
            regions.append((round(start_t, 3), round(end_t, 3)))
    return regions


def segment_by_silence(
    samples: np.ndarray,
    sample_rate: int = SR_ANALYSIS,
    silence_db: float = -45.0,
    min_silence_ms: float = 60.0,
) -> List[Dict[str, float]]:
    """Split audio into speech utterances separated by true silence midpoints."""
    total_dur = len(samples) / float(sample_rate) if sample_rate > 0 else 0.0
    if total_dur <= 0.0:
        return []
    silences = detect_silence_regions(
        samples,
        sample_rate=sample_rate,
        silence_db=silence_db,
        min_silence_ms=min_silence_ms,
    )
    cuts: List[Tuple[float, float]] = []
    prev_cut = 0.0
    for s0, s1 in silences:
        mid = round((s0 + s1) * 0.5, 3)
        if mid - prev_cut >= 0.15:
            cuts.append((prev_cut, mid))
        prev_cut = mid
    if total_dur - prev_cut >= 0.15:
        cuts.append((prev_cut, round(total_dur, 3)))

    utterances: List[Dict[str, float]] = []
    for a, b in cuts:
        i0 = max(0, int(a * sample_rate))
        i1 = min(len(samples), int(b * sample_rate))
        sub = samples[i0:i1]
        if len(sub) == 0:
            continue
        rms_db = 20.0 * math.log10(float(np.sqrt(np.mean(sub * sub) + 1e-12)) + 1e-9)
        peak_db = 20.0 * math.log10(float(np.max(np.abs(sub)) + 1e-12))
        if rms_db < silence_db + 2.0:
            continue
        gap_in = 0.0
        gap_out = 0.0
        for s0, s1 in silences:
            mid = round((s0 + s1) * 0.5, 3)
            if abs(mid - a) < 0.01:
                gap_in = round(s1 - s0, 3)
            if abs(mid - b) < 0.01:
                gap_out = round(s1 - s0, 3)
        utterances.append({
            "start": round(a, 3),
            "end": round(b, 3),
            "dur": round(b - a, 3),
            "rms_db": round(rms_db, 2),
            "peak_db": round(peak_db, 2),
            "gap_in": gap_in,
            "gap_out": gap_out,
        })
    return utterances


def tight_trim_in_silence(
    samples: np.ndarray,
    start_s: float,
    end_s: float,
    sample_rate: int = SR_ANALYSIS,
    silence_db: float = -45.0,
    pad_s: float = 0.04,
    fps: int = 30,
) -> Tuple[float, float]:
    """Tighten outer silence inside [start_s, end_s] down to pad_s and snap to fps grid."""
    i0 = max(0, int(start_s * sample_rate))
    i1 = min(len(samples), int(end_s * sample_rate))
    if i1 <= i0:
        return round(start_s, 3), round(end_s, 3)

    win = max(1, int(0.01 * sample_rate))
    thresh = 10.0 ** (silence_db / 20.0)
    speech_first = i0
    for idx in range(i0, i1 - win, win):
        rms = float(np.sqrt(np.mean(samples[idx : idx + win] ** 2) + 1e-12))
        if rms >= thresh:
            speech_first = idx
            break
    speech_last = i1
    for idx in range(i1 - win, i0, -win):
        rms = float(np.sqrt(np.mean(samples[idx : idx + win] ** 2) + 1e-12))
        if rms >= thresh:
            speech_last = idx + win
            break

    tight_a = max(start_s, (speech_first / float(sample_rate)) - pad_s)
    tight_b = min(end_s, (speech_last / float(sample_rate)) + pad_s)
    if tight_b - tight_a < 0.3:
        return round(start_s, 3), round(end_s, 3)

    # Snap duration cleanly to integer frame boundary
    dur_frames = max(1, round((tight_b - tight_a) * fps))
    tight_b = tight_a + (dur_frames / float(fps))
    return round(tight_a, 3), round(tight_b, 3)


def compute_visual_motion_timeline(
    video_path: Path,
    sample_fps: float = 4.0,
) -> List[Tuple[float, float]]:
    """Measure frame-to-frame normalized visual motion energy (0..1) via downscaled grayscale pipe."""
    w, h = 96, 170
    proc = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(video_path),
            "-an",
            "-vf",
            f"fps={sample_fps},scale={w}:{h},format=gray",
            "-f",
            "rawvideo",
            "-",
        ],
        capture_output=True,
    )
    if proc.returncode != 0 or not proc.stdout:
        return []
    frame_bytes = w * h
    n_frames = len(proc.stdout) // frame_bytes
    if n_frames < 2:
        return []
    arr = np.frombuffer(proc.stdout[: n_frames * frame_bytes], dtype=np.uint8).reshape((n_frames, frame_bytes)).astype(np.float32)
    diffs = np.mean(np.abs(arr[1:] - arr[:-1]), axis=1) / 255.0
    return [((idx + 0.5) / sample_fps, float(val)) for idx, val in enumerate(diffs)]


