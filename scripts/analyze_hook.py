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
    load_pcm_mono,
    probe_media,
    segment_by_silence,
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
    "yapay", "zeka", "algoritma", "maliyet", "hız", "hiz",
    # English universal impact
    "record", "secret", "banned", "impossible", "destroyed", "strike", "hit", "crash",
    "million", "billion", "zero", "fastest", "mistake", "truth", "proof", "warning",
)

STOP_PROPER_NOUNS = {
    "Ve", "Ama", "Fakat", "Ancak", "Peki", "Yani", "Biri", "Diğeri", "İkisi", "Bu", "Şu", "O",
    "Bugün", "Yarın", "Önce", "Sonra", "Neredeyse", "Yaklaşık", "Sence", "Sizce", "Hadi", "Asıl",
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
        venv_py = Path(os.path.expanduser("~")) / "Projects" / "OpenMontage" / ".venv" / "Scripts" / "python.exe"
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


