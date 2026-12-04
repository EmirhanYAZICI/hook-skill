# -*- coding: utf-8 -*-
"""Intelligent multi-signal cold-open hook analyzer for any vertical video topic.

Combines:
1. True acoustic silence segmentation (<-45 dB RMS gate) + 30fps frame-snapped tight bounds.
2. Speaker-normalized prosody z-scores (loudness spike, punch/crest, speech-rate dynamics, dramatic pauses).
3. Topic-agnostic narrative & curiosity-gap scoring (questions, mid-sentence contrast, numbers/extremes,
   filler/greeting rejection, multi-domain impact roots).
4. Context-aware implicit-subject extraction (resolves subject from preceding transcript words).
5. Optional visual motion energy scoring from video frames (--video) and auto-transcription fallback.

Usage:
    python scripts/analyze_hook.py --audio ses.mp3 --transcript transcript.json [--video final.mp4] [--fixes fixes.json] [--out hook_candidates.json]
"""
import argparse
import json
import os
import re
import statistics
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from hook_audio import (  # noqa: E402
    compute_visual_motion_timeline,
    probe_media,
    segment_mixed_audio,
    tight_trim_in_silence,
)

DEPENDENT_OPENERS = {
    "ama", "fakat", "ancak", "lakin", "çünkü", "cunku", "yani", "ve", "veya",
    "de", "da", "oysa", "halbuki", "dolayısıyla", "dolayisiyla", "üstelik", "ustelik",
    "sonra", "ardından", "ardindan", "böylece", "boylece",
    "but", "and", "so", "because", "however", "therefore", "although", "yet", "then",
}

PRONOUN_OR_OBJECT_OPENERS = {
    "bu", "bunu", "bunun", "bunlar", "şu", "o", "onu", "onun", "diğeri", "digeri",
    "biri", "ikisi", "it", "this", "that", "they", "these", "those", "he", "she",
}

FILLER_PHRASES = (
    "merhaba arkadaşlar", "hoş geldiniz", "hos geldiniz", "abone olmayı", "abone olmayi",
    "beğenmeyi unutmayın", "begenmeyi unutmayin", "bugün sizlerle", "bugun sizlerle",
    "videoya geçmeden", "welcome back", "don't forget to subscribe", "like and subscribe",
)

CONTRAST_MARKERS = {
    "ama", "fakat", "ancak", "aslında", "aslinda", "bile", "rağmen", "ragmen",
    "yerine", "tersine", "oysa", "sadece", "yalnızca", "yalnizca", "tamamen",
    "actually", "instead", "even", "never", "without", "despite", "only",
}

CURIOSITY_QUESTION_WORDS = {
    "sence", "sizce", "neden", "nasıl", "nasil", "niye", "hangi", "hangisi",
    "kim", "kaç", "kac", "ne", "mı", "mi", "mu", "mü",
    "why", "how", "which", "what", "who", "would",
}

HIGH_IMPACT_ROOTS = (
    # Action / Climax / Competition
    "vurdu", "düşür", "dusur", "patl", "imha", "kazan", "kaybet", "kilit", "yakal",
    "çarp", "carp", "kır", "kir", "aşmak", "asmak", "geçti", "gecti", "yıktı", "yikti",
    # Discovery / Contrast / Shock / Exclusivity
    "rekor", "gizli", "yasak", "imkansız", "imkansiz", "inanılmaz", "inanilmaz", "şaşırt", "sasirt",
    "tehlike", "kriz", "çök", "cok", "hata", "gerçek", "gercek", "kanıt", "kanit", "sıfır", "sifir",
    "ilk", "tek", "en ", "fark", "bedava", "milyon", "milyar", "trilyon", "kat ",
    # Technical / Domain specifics
    "radar", "füze", "fuze", "gökdoğan", "gokdogan", "isabet", "süpersonik", "supersonik", "güçlü", "guclu",
    "yapay", "zeka", "algoritma", "maliyet", "hız", "hiz", "zırh", "zirh", "titanyum", "titanium",
    "çelik", "celik", "mazot", "mermi", "mühimmat", "muhimmat", "taşır", "tasir", "korur", "aşar", "asar",
    "uçamaz", "ucamaz", "ton ", "tonu", "tondan",
    # English universal impact
    "record", "secret", "banned", "impossible", "destroyed", "strike", "hit", "crash",
    "million", "billion", "zero", "fastest", "mistake", "truth", "proof", "warning",
)

STOP_PROPER_NOUNS = {
    "Ve", "Ama", "Fakat", "Ancak", "Peki", "Yani", "Biri", "Diğeri", "İkisi", "Bu", "Şu", "O",
    "Bugün", "Yarın", "Önce", "Sonra", "Neredeyse", "Yaklaşık", "Sence", "Sizce", "Hadi", "Asıl",
    "Burnundaki", "Gövdedeki", "Kanadındaki", "Altındaki", "Üstündeki",
    "The", "This", "That", "And", "But", "So", "Why", "How", "What", "When", "Here",
}


def _clean_token(word: str) -> str:
    return re.sub(r"[^\wçğıöşüÇĞİÖŞÜ-]+", "", word.strip().lower())


def tr_upper(text: str) -> str:
    """Turkish-safe uppercase conversion preserving dotted İ and dotless I."""
    return text.replace("i", "İ").replace("ı", "I").upper()


def auto_transcribe_if_missing(audio_path: Path, out_json: Path, language: str = "tr") -> Path:
    """Run local faster-whisper transcription when no transcript JSON was supplied."""
    try:
        from faster_whisper import WhisperModel  # type: ignore
        import numpy as np
        pcm = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(audio_path), "-vn", "-f", "s16le", "-ac", "1", "-ar", "16000", "-"],
            capture_output=True,
            check=True,
        ).stdout
        audio = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768.0
        model = WhisperModel("small", device="cpu", compute_type="int8")
        segs, info = model.transcribe(
            audio,
            language=None if language == "auto" else language,
            word_timestamps=True,
            beam_size=5,
        )
        words, text = [], []
        for s in segs:
            text.append(s.text.strip())
            for w in s.words:
                words.append({
                    "word": w.word.strip(),
                    "start": round(w.start, 3),
                    "end": round(w.end, 3),
                    "probability": round(w.probability, 3),
                })
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(json.dumps({
            "text": " ".join(text),
            "word_timestamps": words,
            "language": info.language,
            "duration": round(len(audio) / 16000, 3),
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        return out_json
    except ImportError:
        base_venv = Path(os.path.expanduser("~")) / "Projects" / "OpenMontage" / ".venv"
        venv_py = base_venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        if venv_py.exists() and Path(sys.executable).resolve() != venv_py.resolve():
            subprocess.run(
                [str(venv_py), str(Path(__file__).resolve()), "--_transcribe-only", str(audio_path), str(out_json), language],
                check=True,
            )
            return out_json
        raise RuntimeError(
            "faster_whisper is not installed in the active Python environment; supply --transcript JSON."
        )


def load_words(transcript_path: Path) -> List[Dict[str, Any]]:
    """Load word_timestamps from Whisper JSON transcript."""
    data = json.loads(transcript_path.read_text(encoding="utf-8"))
    raw = data.get("word_timestamps") or []
    words: List[Dict[str, Any]] = []
    for item in raw:
        w_txt = str(item.get("word", "")).strip()
        if not w_txt:
            continue
        words.append({
            "word": w_txt,
            "start": float(item["start"]),
            "end": float(item["end"]),
        })
    return words


def _words_in_span(words: List[Dict[str, Any]], start: float, end: float) -> List[Dict[str, Any]]:
    return [
        w for w in words
        if (w["start"] + w["end"]) * 0.5 >= start - 0.02 and (w["start"] + w["end"]) * 0.5 <= end + 0.02
    ]


def _clean_text_join(seg_words: List[Dict[str, Any]]) -> str:
    txt = " ".join(w["word"] for w in seg_words)
    txt = re.sub(r"\s+([,?.!:])", r"\1", txt)
    txt = re.sub(r"\s+'", "'", txt)
    txt = re.sub(r"-\s+", "-", txt)
    txt = re.sub(r"\s+-", "-", txt)
    return txt.strip()


def extract_context_subject(
    words: List[Dict[str, Any]],
    seg_words: List[Dict[str, Any]],
    start_s: float,
) -> Tuple[bool, Optional[str], str]:
    """Detect whether the candidate needs a visual subject anchor and resolve it from sentence start."""
    if not seg_words:
        return False, None, ""
    first_raw = seg_words[0]["word"].strip()
    first_tok = _clean_token(first_raw)
    has_named_entity = any(
        (w["word"][:1].isupper() and re.sub(r"[^\wçğıöşüÇĞİÖŞÜ]+", "", w["word"]) not in STOP_PROPER_NOUNS and idx > 0)
        or (idx == 0 and first_raw[:1].isupper() and first_tok not in PRONOUN_OR_OBJECT_OPENERS and first_raw.rstrip(",.!?") not in STOP_PROPER_NOUNS)
        for idx, w in enumerate(seg_words[:4])
    )
    needs_anchor = (first_tok in PRONOUN_OR_OBJECT_OPENERS) or (first_raw[:1].islower()) or (not has_named_entity)
    if not needs_anchor:
        return False, None, tr_upper(_clean_text_join(seg_words))

    # Find start of the current (or immediately preceding) sentence and scan forward (SOV subject-first order)
    prior_all = [w for w in words if w["end"] <= start_s + 0.05]
    sent_start_idx = max(0, len(prior_all) - 16)
    for idx in range(len(prior_all) - 1, sent_start_idx - 1, -1):
        if prior_all[idx]["word"].strip().endswith((".", "?", "!")):
            # If sentence boundary is right before hook, look one sentence further back; otherwise start after boundary
            if idx < len(prior_all) - 1:
                sent_start_idx = idx + 1
                break
    window = prior_all[sent_start_idx:]
    subject: Optional[str] = None
    for w in window:
        clean_w = re.sub(r"[^\wçğıöşüÇĞİÖŞÜ-]+", "", w["word"].split("'")[0])
        if len(clean_w) >= 2 and clean_w[0].isupper() and clean_w not in STOP_PROPER_NOUNS:
            subject = clean_w
            break

    headline_body = _clean_text_join(seg_words)
    if subject:
        suggested = f"{tr_upper(subject)}: {tr_upper(headline_body)}"
    else:
        suggested = tr_upper(headline_body)
    return True, subject, suggested


def score_candidate_smart(
    text: str,
    word_count: int,
    dur: float,
    rms_db: float,
    peak_db: float,
    gap_in: float,
    gap_out: float,
    start_s: float,
    total_dur: float,
    baseline_rms_mean: float,
    baseline_rms_std: float,
    baseline_wps: float,
    visual_motion_z: float,
    min_dur: float,
    max_dur: float,
) -> Tuple[float, Dict[str, float], List[str]]:
    """Score candidate across speaker prosody, curiosity gap, density, completeness, and visual energy."""
    reasons: List[str] = []
    tokens = [_clean_token(t) for t in text.split() if _clean_token(t)]
    if not tokens:
        return -999.0, {}, ["empty"]

    first = tokens[0]
    if first in DEPENDENT_OPENERS:
        return -60.0, {}, [f"rejected: conjunction_opener('{first}')"]

    lower_txt = text.lower()
    if any(fp in lower_txt for fp in FILLER_PHRASES):
        return -55.0, {}, ["rejected: intro_or_outro_filler"]

    if not (min_dur <= dur <= max_dur):
        return -40.0, {}, [f"out_of_range({dur:.2f}s)"]

    # 1. Duration fitness (sweet spot 2.4s .. 3.45s)
    dur_score = max(6.0, 24.0 - abs(dur - 2.95) * 9.5)

    # 2. Speaker-normalized prosody (relative loudness + dynamic punch + dramatic pause + pace shift)
    z_rms = (rms_db - baseline_rms_mean) / max(1.2, baseline_rms_std)
    crest_db = max(0.0, peak_db - rms_db)
    wps = word_count / max(0.3, dur)
    pace_delta = abs(wps - baseline_wps)
    prosody_score = 0.0
    prosody_score += max(-6.0, min(14.0, 5.0 + z_rms * 6.5))
    prosody_score += min(6.0, max(0.0, (crest_db - 10.0) * 0.7))
    prosody_score += min(6.0, pace_delta * 4.5)
    if gap_in >= 0.20:
        prosody_score += 5.0
        reasons.append(f"dramatic_pause_in={gap_in:.2f}s")

    # 3. Curiosity-gap, quantitative shock & universal impact density
    curiosity_score = 0.0
    if text.strip().endswith("?"):
        curiosity_score += 18.0
        reasons.append("question_hook")
    if any(t in CURIOSITY_QUESTION_WORDS for t in tokens):
        curiosity_score += 8.0
    # Mid-sentence contrast (excluding index 0 which was already checked)
    if any(t in CONTRAST_MARKERS for t in tokens[1:]):
        curiosity_score += 10.0
        reasons.append("mid_sentence_contrast")
    # Numbers / percentages / quantities
    nums = re.findall(r"\d+(?:[.,]\d+)?%?", text)
    if nums:
        curiosity_score += min(16.0, len(nums) * 8.0)
        reasons.append(f"quantitative({','.join(nums[:2])})")

    matched_roots = set()
    for root in HIGH_IMPACT_ROOTS:
        if root in lower_txt:
            matched_roots.add(root.strip())
    action_density_score = min(45.0, len(matched_roots) * 11.5)
    if matched_roots:
        reasons.append(f"impact_roots({','.join(sorted(matched_roots)[:5])})")

    # 4. Completeness & acoustic boundary cleanliness
    completeness_score = 0.0
    if text.strip().endswith((".", "!", "?")):
        completeness_score += 14.0
    else:
        completeness_score -= 36.0
        reasons.append("incomplete_ending")
    if gap_in >= 0.08:
        completeness_score += 7.0
    if gap_out >= 0.08:
        completeness_score += 7.0

    if first in PRONOUN_OR_OBJECT_OPENERS:
        completeness_score -= 9.0
        reasons.append(f"needs_subject_anchor('{first}')")

    # 5. Narrative position (reject existing 00:00 opening <4.5s; reward climax/reveal zone 35%-96%)
    position_score = 0.0
    if total_dur > 15.0:
        if start_s < 4.5:
            return -55.0, {}, ["rejected: already_opening_line"]
        pos_ratio = start_s / total_dur
        if start_s < 8.5:
            position_score -= 22.0
            reasons.append("too_early_intro")
        elif 0.35 <= pos_ratio <= 0.96:
            position_score += 10.0
            reasons.append("climax_zone")
        elif pos_ratio > 0.96:
            position_score += 6.0

    # 6. Visual motion score (if video analyzed)
    visual_score = round(max(-4.0, min(14.0, visual_motion_z * 6.0)), 2) if visual_motion_z != 0.0 else 0.0
    if visual_score >= 4.0:
        reasons.append(f"high_visual_motion(+{visual_score:.1f})")

    total = round(
        dur_score + prosody_score + curiosity_score + action_density_score + completeness_score + position_score + visual_score,
        2,
    )
    breakdown = {
        "duration": round(dur_score, 2),
        "prosody": round(prosody_score, 2),
        "curiosity": round(curiosity_score, 2),
        "action_density": round(action_density_score, 2),
        "completeness": round(completeness_score, 2),
        "position": round(position_score, 2),
        "visual": round(visual_score, 2),
    }
    return total, breakdown, reasons


def rank_hook_candidates(
    utterances: List[Dict[str, float]],
    words: List[Dict[str, Any]],
    total_dur: float,
    samples: Optional[Any] = None,
    visual_timeline: Optional[List[Tuple[float, float]]] = None,
    min_dur: float = 1.9,
    max_dur: float = 3.7,
    fps: int = 30,
    silence_db: float = -45.0,
    allow_merge: bool = True,
) -> List[Dict[str, Any]]:
    """Build single and adjacent-pair candidates and rank them using multi-signal retention intelligence."""
    raw_spans: List[Dict[str, Any]] = [dict(u) for u in utterances]

    if allow_merge:
        for i in range(len(utterances) - 1):
            u1, u2 = utterances[i], utterances[i + 1]
            merged_dur = round(u2["end"] - u1["start"], 3)
            if min_dur <= merged_dur <= max_dur and (u2["start"] - u1["end"]) <= 0.35:
                # Only merge if u1 starts cleanly after a sentence boundary or first word is capitalized
                prior_w = [w for w in words if w["end"] <= u1["start"] + 0.02]
                u1_words = _words_in_span(words, u1["start"], u1["end"])
                starts_clean = (not prior_w) or prior_w[-1]["word"].strip().endswith((".", "!", "?"))
                if not starts_clean:
                    continue
                if u1_words and len(u1_words) <= 2 and u1_words[-1]["word"].strip().endswith("."):
                    continue
                raw_spans.append({
                    "start": u1["start"],
                    "end": u2["end"],
                    "dur": merged_dur,
                    "rms_db": round((u1["rms_db"] + u2["rms_db"]) * 0.5, 2),
                    "peak_db": max(u1["peak_db"], u2["peak_db"]),
                    "gap_in": u1["gap_in"],
                    "gap_out": u2["gap_out"],
                })

    # Compute speaker baseline prosody stats across all speech utterances
    rms_vals = [u["rms_db"] for u in utterances] or [-20.0]
    baseline_rms_mean = statistics.mean(rms_vals)
    baseline_rms_std = statistics.pstdev(rms_vals) if len(rms_vals) > 1 else 2.0
    wps_vals = [
        len(_words_in_span(words, u["start"], u["end"])) / max(0.3, u["dur"])
        for u in utterances
    ] or [2.2]
    baseline_wps = statistics.mean(wps_vals)

    # Compute visual motion baseline if video timeline provided
    vis_mean = 0.0
    vis_std = 1.0
    if visual_timeline:
        m_vals = [v for _, v in visual_timeline]
        vis_mean = statistics.mean(m_vals)
        vis_std = max(0.005, statistics.pstdev(m_vals) if len(m_vals) > 1 else 0.02)

    ranked: List[Dict[str, Any]] = []
    seen_ranges = set()
    for sp in raw_spans:
        key = (sp["start"], sp["end"])
        if key in seen_ranges:
            continue
        seen_ranges.add(key)
        seg_words = _words_in_span(words, sp["start"], sp["end"])
        if not seg_words:
            continue
        text = _clean_text_join(seg_words)

        vis_z = 0.0
        if visual_timeline:
            span_m = [v for t, v in visual_timeline if sp["start"] <= t <= sp["end"]]
            if span_m:
                vis_z = (statistics.mean(span_m) - vis_mean) / vis_std

        score, breakdown, reasons = score_candidate_smart(
            text=text,
            word_count=len(seg_words),
            dur=sp["dur"],
            rms_db=sp["rms_db"],
            peak_db=sp["peak_db"],
            gap_in=sp["gap_in"],
            gap_out=sp["gap_out"],
            start_s=sp["start"],
            total_dur=total_dur,
            baseline_rms_mean=baseline_rms_mean,
            baseline_rms_std=baseline_rms_std,
            baseline_wps=baseline_wps,
            visual_motion_z=vis_z,
            min_dur=min_dur,
            max_dur=max_dur,
        )
        if score <= -20.0:
            continue

        needs_anchor, subject_ctx, suggested_headline = extract_context_subject(words, seg_words, sp["start"])
        if samples is not None:
            tight_a, tight_b = tight_trim_in_silence(samples, sp["start"], sp["end"], silence_db=silence_db, fps=fps)
        else:
            tight_a, tight_b = sp["start"], sp["end"]

        ranked.append({
            "start": sp["start"],
            "end": sp["end"],
            "dur": sp["dur"],
            "tight_start": tight_a,
            "tight_end": tight_b,
            "tight_dur": round(tight_b - tight_a, 3),
            "text": text,
            "score": score,
            "breakdown": breakdown,
            "rms_db": sp["rms_db"],
            "gap_in": sp["gap_in"],
            "gap_out": sp["gap_out"],
            "needs_subject_headline": needs_anchor,
            "context_subject": subject_ctx,
            "suggested_headline": suggested_headline,
            "reasons": reasons,
        })

    ranked.sort(key=lambda x: x["score"], reverse=True)
    return ranked


def main() -> None:
    if len(sys.argv) >= 5 and sys.argv[1] == "--_transcribe-only":
        auto_transcribe_if_missing(Path(sys.argv[2]), Path(sys.argv[3]), language=sys.argv[4])
        return

    ap = argparse.ArgumentParser(description="Intelligent acoustic + semantic + visual hook analyzer")
    ap.add_argument("--audio", required=True, help="Audio or video file path (e.g. ses.mp3 or final.mp4)")
    ap.add_argument("--transcript", default=None, help="Whisper JSON transcript (auto-transcribes if omitted)")
    ap.add_argument("--video", default=None, help="Optional video MP4 for visual motion energy scoring")
    ap.add_argument("--fixes", default=None, help="Optional ASR fixes.json to clean word text")
    ap.add_argument("--language", default="tr", help="Whisper language when auto-transcribing (default: tr)")
    ap.add_argument("--min-dur", type=float, default=2.0, help="Minimum hook duration in seconds")
    ap.add_argument("--max-dur", type=float, default=3.65, help="Maximum hook duration in seconds")
    ap.add_argument("--silence-db", type=float, default=-45.0, help="Silence threshold in dBFS")
    ap.add_argument("--fps", type=int, default=30, help="Frame rate for tight frame-snapped cut bounds")
    ap.add_argument("--top", type=int, default=8, help="Number of top candidates to display")
    ap.add_argument("--out", default=None, help="Optional JSON output path")
    args = ap.parse_args()

    audio_path = Path(args.audio)
    if not audio_path.exists():
        print(f"ERROR: Audio file not found: {audio_path}", file=sys.stderr)
        sys.exit(1)

    if args.transcript:
        transcript_path = Path(args.transcript)
        if not transcript_path.exists():
            print(f"ERROR: Transcript JSON not found: {transcript_path}", file=sys.stderr)
            sys.exit(1)
    else:
        transcript_path = audio_path.with_name(audio_path.stem + "_hook_transcript.json")
        print(f"No --transcript supplied; running local Whisper -> {transcript_path}")
        auto_transcribe_if_missing(audio_path, transcript_path, language=args.language)

    words = load_words(transcript_path)
    if args.fixes:
        from apply_hook_remotion import apply_word_fixes  # noqa: E402
        fixes_map = json.loads(Path(args.fixes).read_text(encoding="utf-8"))
        fixed = apply_word_fixes([{"w": w["word"], "s": w["start"], "e": w["end"]} for w in words], fixes_map)
        words = [{"word": w["w"], "start": w["s"], "end": w["e"]} for w in fixed]

    samples, utterances, active_db = segment_mixed_audio(
        audio_path,
        words=words,
        silence_db=args.silence_db,
        min_silence_ms=60.0,
    )
    total_dur = len(samples) / 16000.0

    video_for_motion: Optional[Path] = None
    if args.video:
        video_for_motion = Path(args.video)
    else:
        info = probe_media(audio_path)
        if info["has_video"]:
            video_for_motion = audio_path

    visual_timeline = compute_visual_motion_timeline(video_for_motion) if video_for_motion and video_for_motion.exists() else None

    candidates = rank_hook_candidates(
        utterances=utterances,
        words=words,
        total_dur=total_dur,
        samples=samples,
        visual_timeline=visual_timeline,
        min_dur=args.min_dur,
        max_dur=args.max_dur,
        fps=args.fps,
        silence_db=active_db,
    )

    print(f"Analyzed {total_dur:.2f}s ({len(utterances)} acoustic segments) -> {len(candidates)} smart hook candidates\n")
    for idx, c in enumerate(candidates[: args.top], start=1):
        subj = f" | anchor={c['context_subject']}" if c.get("context_subject") else ""
        print(
            f"#{idx} [score={c['score']:5.1f}] tight=[{c['tight_start']:6.2f} -> {c['tight_end']:6.2f}] "
            f"({c['tight_dur']:.2f}s){subj} | {c['text']}"
        )
        print(f"    breakdown={c['breakdown']} | reasons={', '.join(c['reasons'])}")
        if c.get("needs_subject_headline"):
            print(f"    suggested_headline: {c['suggested_headline']}")

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps({"audio": str(audio_path), "total_dur": round(total_dur, 3), "candidates": candidates}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"\nSaved -> {out_path}")


if __name__ == "__main__":
    main()
