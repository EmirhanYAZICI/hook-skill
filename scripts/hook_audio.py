# -*- coding: utf-8 -*-
"""Shared audio, acoustic boundary, SFX synthesis, and loudness helpers for hook-skill."""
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


def load_voice_band_pcm(path: Path, sample_rate: int = SR_ANALYSIS) -> np.ndarray:
    """Decode audio filtered to 280-3400 Hz speech band so background music/bass drops out."""
    proc = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(path),
            "-vn",
            "-af",
            "highpass=f=280,lowpass=f=3400",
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


def _local_rms_valley(
    samples: np.ndarray,
    center_t: float,
    sample_rate: int = SR_ANALYSIS,
    search_radius: float = 0.14,
) -> float:
    """Find the timestamp of minimum 20ms RMS energy within +/- search_radius around center_t."""
    win = max(1, int(0.02 * sample_rate))
    i0 = max(0, int((center_t - search_radius) * sample_rate))
    i1 = min(len(samples) - win, int((center_t + search_radius) * sample_rate))
    if i1 <= i0:
        return round(center_t, 3)
    best_t = center_t
    best_e = float("inf")
    step = max(1, win // 2)
    for idx in range(i0, i1, step):
        seg = samples[idx : idx + win]
        e = float(np.mean(seg * seg))
        if e < best_e:
            best_e = e
            best_t = (idx + win * 0.5) / float(sample_rate)
    return round(best_t, 3)


def segment_mixed_audio(
    path: Path,
    words: Optional[List[Dict[str, Any]]] = None,
    silence_db: float = -45.0,
    min_silence_ms: float = 60.0,
    sample_rate: int = SR_ANALYSIS,
) -> Tuple[np.ndarray, List[Dict[str, float]], float]:
    """Segment both dry voiceovers and music-mixed videos into clean speech utterances.

    Returns (analysis_samples, utterances, active_silence_db).
    """
    raw_samples = load_pcm_mono(path, sample_rate=sample_rate)
    utts = segment_by_silence(raw_samples, sample_rate=sample_rate, silence_db=silence_db, min_silence_ms=min_silence_ms)
    if len(utts) >= 4:
        return raw_samples, utts, silence_db

    # Mixed audio fallback: isolate 280-3400Hz speech band and adapt threshold to music floor
    vb_samples = load_voice_band_pcm(path, sample_rate=sample_rate)
    frames = compute_rms_db_frames(vb_samples, sample_rate=sample_rate, win_ms=20.0)
    dbs = [db for _, db in frames] or [silence_db]
    p15 = float(np.percentile(dbs, 15))
    adaptive_db = round(min(-28.0, max(silence_db, p15 + 3.5)), 2)
    utts = segment_by_silence(vb_samples, sample_rate=sample_rate, silence_db=adaptive_db, min_silence_ms=max(140.0, min_silence_ms))

    # Build clean sentence/clause utterances from Whisper boundaries snapped to voice-band RMS valleys
    if words:
        total_dur = len(vb_samples) / float(sample_rate)
        clause_spans: List[Tuple[float, float, float, float]] = []
        buf: List[Dict[str, Any]] = []
        for i, w in enumerate(words):
            buf.append(w)
            w_txt = str(w.get("word", "")).strip()
            end_t = float(w["end"])
            next_s = float(words[i + 1]["start"]) if i + 1 < len(words) else total_dur
            gap = next_s - end_t
            is_sent_end = w_txt.endswith((".", "!", "?"))
            is_clause_pause = (w_txt.endswith(",") and gap >= 0.08) or (gap >= 0.14)
            buf_dur = end_t - float(buf[0]["start"])
            if is_sent_end or (is_clause_pause and buf_dur >= 1.8) or i == len(words) - 1:
                raw_s = float(buf[0]["start"])
                raw_e = end_t
                prev_e = float(words[i - len(buf)]["end"]) if (i - len(buf)) >= 0 else 0.0
                g_in = max(0.0, raw_s - prev_e)
                g_out = max(0.0, gap)
                cut_s = _local_rms_valley(vb_samples, max(0.0, raw_s - min(0.18, g_in * 0.5)), sample_rate=sample_rate) if raw_s > 0.08 else 0.0
                cut_e = _local_rms_valley(vb_samples, min(total_dur, raw_e + min(0.18, g_out * 0.5)), sample_rate=sample_rate)
                if cut_e - cut_s >= 1.7:
                    clause_spans.append((cut_s, cut_e, g_in, g_out))
                buf = []

        # Also extract sliding sub-clauses inside long sentences when comma/gerund breaks exist
        sub_clauses: List[Tuple[float, float, float, float]] = []
        for i, w in enumerate(words):
            w_txt = str(w.get("word", "")).strip()
            prev_e = float(words[i - 1]["end"]) if i > 0 else 0.0
            starts_clause = (i == 0) or words[i - 1]["word"].strip().endswith((".", "!", "?", ",")) or words[i - 1]["word"].strip().lower().endswith(("ken", "sa", "se")) or (float(w["start"]) - prev_e >= 0.14)
            if not starts_clause:
                continue
            for j in range(i + 2, len(words)):
                wj_txt = str(words[j].get("word", "")).strip()
                span_dur = float(words[j]["end"]) - float(w["start"])
                if span_dur > 3.85:
                    break
                if span_dur >= 1.95 and wj_txt.endswith((".", "!", "?")):
                    next_s = float(words[j + 1]["start"]) if j + 1 < len(words) else total_dur
                    g_in = max(0.0, float(w["start"]) - prev_e)
                    g_out = max(0.0, next_s - float(words[j]["end"]))
                    cut_s = _local_rms_valley(vb_samples, (prev_e + float(w["start"])) * 0.5, sample_rate=sample_rate, search_radius=0.24)
                    cut_e = _local_rms_valley(vb_samples, (float(words[j]["end"]) + min(total_dur, next_s)) * 0.5 if next_s > float(words[j]["end"]) else float(words[j]["end"]) + 0.08, sample_rate=sample_rate, search_radius=0.22)
                    sub_clauses.append((cut_s, cut_e, g_in, g_out))

        merged_utts: List[Dict[str, float]] = []
        seen = set()
        for a, b, gi, go in clause_spans + sub_clauses:
            key = (round(a, 2), round(b, 2))
            if key in seen or b <= a:
                continue
            seen.add(key)
            i0, i1 = max(0, int(a * sample_rate)), min(len(vb_samples), int(b * sample_rate))
            sub = vb_samples[i0:i1]
            if len(sub) == 0:
                continue
            rms_db = 20.0 * math.log10(float(np.sqrt(np.mean(sub * sub) + 1e-12)) + 1e-9)
            peak_db = 20.0 * math.log10(float(np.max(np.abs(sub)) + 1e-12))
            merged_utts.append({
                "start": round(a, 3),
                "end": round(b, 3),
                "dur": round(b - a, 3),
                "rms_db": round(rms_db, 2),
                "peak_db": round(peak_db, 2),
                "gap_in": round(gi, 3),
                "gap_out": round(go, 3),
            })
        if merged_utts:
            utts = merged_utts

    return vb_samples, utts, adaptive_db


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


def write_mono_wav(path: Path, samples: np.ndarray, sample_rate: int = SR_MASTER) -> Path:
    """Write float32 samples (-1..1) cleanly to 16-bit mono PCM WAV."""
    path.parent.mkdir(parents=True, exist_ok=True)
    peak = float(np.max(np.abs(samples))) if len(samples) else 0.0
    if peak > 0.92:
        samples = samples * (0.92 / peak)
    pcm = np.clip(samples * 32767.0, -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return path


def synthesize_rewind_sfx(out_path: Path, dur: float = 0.42, sample_rate: int = SR_MASTER) -> Path:
    """Synthesize a crisp tape-rewind + mechanical lock snap SFX for the 00:00 bridge."""
    n = max(1, int(round(dur * sample_rate)))
    t = np.arange(n, dtype=np.float64) / sample_rate

    # Downward pitch-zip into rapid upward snap + filtered air rush
    zip_dur = dur * 0.72
    zip_mask = t < zip_dur
    f_sweep = np.where(zip_mask, 1650.0 * np.exp(-t * 4.5) + 420.0 * (t / max(0.01, zip_dur)), 0.0)
    phase = 2.0 * np.pi * np.cumsum(f_sweep) / sample_rate
    zip_tone = np.sin(phase) * np.sin(np.pi * np.clip(t / max(0.01, zip_dur), 0.0, 1.0)) ** 0.8 * 0.36

    rng = np.random.default_rng(77)
    noise = np.convolve(rng.normal(0.0, 1.0, n), np.ones(12) / 12.0, mode="same")
    air = noise * np.sin(np.pi * (t / dur)) ** 1.3 * 0.28

    # Crisp end mechanical snap near 84% of bridge
    snap_t = np.maximum(0.0, t - dur * 0.82)
    snap_env = np.where(t >= dur * 0.82, np.exp(-snap_t * 58.0), 0.0)
    snap = (np.sin(2.0 * np.pi * 1240.0 * snap_t) * 0.42 + np.sin(2.0 * np.pi * 195.0 * snap_t) * 0.48) * snap_env

    mixed = zip_tone + air + snap
    return write_mono_wav(out_path, mixed.astype(np.float32), sample_rate=sample_rate)


def measure_lufs_and_peak(path: Path) -> Tuple[Optional[float], Optional[float]]:
    """Measure integrated LUFS and true peak dBFS via ffmpeg ebur128."""
    proc = run_cmd(["ffmpeg", "-v", "info", "-i", str(path), "-af", "ebur128=peak=true", "-f", "null", "-"])
    err = proc.stderr or ""
    lufs = re.findall(r"I:\s*(-?\d+\.\d+)\s*LUFS", err)
    peak = re.findall(r"Peak:\s*(-?\d+\.\d+)\s*dBFS", err)
    return (float(lufs[-1]) if lufs else None, float(peak[-1]) if peak else None)


def two_pass_loudnorm(src: Path, dst: Path, target_lufs: float = -16.0, target_tp: float = -4.3) -> Path:
    """Apply linear two-pass EBU R128 loudness normalization to WAV or audio file."""
    proc = run_cmd([
        "ffmpeg",
        "-v",
        "info",
        "-i",
        str(src),
        "-af",
        f"loudnorm=I={target_lufs}:TP={target_tp}:LRA=7:print_format=json",
        "-f",
        "null",
        "-",
    ])
    err = proc.stderr or ""
    m = json.loads(err[err.rindex("{") : err.rindex("}") + 1])
    af = (
        f"loudnorm=I={target_lufs}:TP={target_tp}:LRA=7:"
        f"measured_I={m['input_i']}:measured_TP={m['input_tp']}:measured_LRA={m['input_lra']}:"
        f"measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true,"
        f"aresample={SR_MASTER}"
    )
    run_cmd(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-af", af, "-c:a", "pcm_f32le", str(dst)])
    return dst
