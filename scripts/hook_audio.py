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


