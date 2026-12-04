# -*- coding: utf-8 -*-
"""Unit tests for intelligent multi-signal hook scoring, silence trimming, and visual motion."""
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from analyze_hook import rank_hook_candidates, tr_upper  # noqa: E402
from hook_audio import (  # noqa: E402
    SR_ANALYSIS,
    compute_visual_motion_timeline,
    run_cmd,
    segment_by_silence,
    segment_mixed_audio,
    tight_trim_in_silence,
)


class TestAnalyzeHook(unittest.TestCase):
    def test_silence_segmentation_and_tight_trim_snap_to_fps(self):
        sr = SR_ANALYSIS
        total = np.zeros(int(sr * 6.0), dtype=np.float32)
        t1 = np.arange(int(1.5 * sr)) / sr
        t2 = np.arange(int(3.0 * sr)) / sr
        total[int(0.30 * sr) : int(1.80 * sr)] = 0.25 * np.sin(2 * np.pi * 240.0 * t1)
        total[int(2.20 * sr) : int(5.20 * sr)] = 0.35 * np.sin(2 * np.pi * 310.0 * t2)

        utts = segment_by_silence(total, sample_rate=sr, silence_db=-45.0, min_silence_ms=60.0)
        self.assertEqual(len(utts), 2)
        self.assertAlmostEqual(utts[0]["start"], 0.15, delta=0.05)
        self.assertAlmostEqual(utts[1]["start"], 2.00, delta=0.05)

        ta, tb = tight_trim_in_silence(total, utts[1]["start"], utts[1]["end"], sample_rate=sr, pad_s=0.04, fps=30)
        self.assertGreaterEqual(ta, 2.12)
        self.assertLessEqual(tb, 5.30)

    def test_multi_domain_scoring_and_sov_subject_extraction(self):
        # Non-aviation finance/software video transcript to verify domain-agnostic smart ranking
        utterances = [
            {"start": 0.0, "end": 2.6, "dur": 2.6, "rms_db": -22.0, "peak_db": -10.0, "gap_in": 0.0, "gap_out": 0.2},
            {"start": 12.0, "end": 14.5, "dur": 2.5, "rms_db": -21.0, "peak_db": -9.0, "gap_in": 0.2, "gap_out": 0.2},
            {"start": 32.0, "end": 34.4, "dur": 2.4, "rms_db": -20.5, "peak_db": -8.0, "gap_in": 0.1, "gap_out": 0.05},
            {"start": 34.5, "end": 37.3, "dur": 2.8, "rms_db": -15.5, "peak_db": -2.0, "gap_in": 0.28, "gap_out": 0.28},
        ]
        words = [
            {"word": "Merhaba", "start": 0.1, "end": 0.5},
            {"word": "arkadaşlar", "start": 0.6, "end": 1.2},
            {"word": "hoş", "start": 1.3, "end": 1.6},
            {"word": "geldiniz.", "start": 1.7, "end": 2.4},
            {"word": "Ama", "start": 12.1, "end": 12.4},
            {"word": "maliyeti", "start": 12.5, "end": 13.0},
            {"word": "biraz", "start": 13.1, "end": 13.6},
            {"word": "artıyor.", "start": 13.7, "end": 14.3},
            {"word": "Nvidia", "start": 32.1, "end": 32.6},
            {"word": "çipi", "start": 32.7, "end": 33.1},
            {"word": "üretirken", "start": 33.2, "end": 34.3},
            {"word": "maliyeti", "start": 34.6, "end": 35.1},
            {"word": "sıfıra", "start": 35.2, "end": 35.7},
            {"word": "indirdi", "start": 35.8, "end": 36.2},
            {"word": "ama", "start": 36.3, "end": 36.5},
            {"word": "rekor", "start": 36.6, "end": 36.9},
            {"word": "kırdı!", "start": 37.0, "end": 37.25},
        ]
        ranked = rank_hook_candidates(utterances, words, total_dur=45.0, min_dur=2.0, max_dur=3.6)
        self.assertGreaterEqual(len(ranked), 1)
        texts = [c["text"] for c in ranked]
        self.assertFalse(any("Merhaba" in t or t.startswith("Ama") for t in texts))
        top = ranked[0]
        self.assertIn("maliyeti sıfıra indirdi", top["text"])
        self.assertEqual(top["context_subject"], "Nvidia")
        self.assertTrue(top["suggested_headline"].startswith("NVİDİA:"))
        self.assertGreater(top["breakdown"]["prosody"], 12.0)
        self.assertGreater(top["breakdown"]["curiosity"], 5.0)

    def test_tr_upper_preserves_turkish_characters(self):
        self.assertEqual(tr_upper("kızılelma kendi radarıyla"), "KIZILELMA KENDİ RADARIYLA")

    def test_visual_motion_timeline_distinguishes_static_vs_moving(self):
        with tempfile.TemporaryDirectory() as tmp:
            vid = Path(tmp) / "motion_test.mp4"
            # First 2s static color, next 2s moving testsrc2
            run_cmd([
                "ffmpeg", "-v", "error", "-y",
                "-f", "lavfi", "-i", "color=c=#F4EFE4:size=160x284:rate=30:duration=2.0",
                "-f", "lavfi", "-i", "testsrc2=size=160x284:rate=30:duration=2.0",
                "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
                "-map", "[v]", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                str(vid),
            ])
            tl = compute_visual_motion_timeline(vid, sample_fps=4.0)
            static_m = [v for t, v in tl if t < 1.8]
            moving_m = [v for t, v in tl if t > 2.2]
            self.assertTrue(len(static_m) > 0 and len(moving_m) > 0)
            self.assertLess(max(static_m), min(moving_m))

    def test_mixed_audio_adaptive_segmentation_splits_with_music_bed(self):
        with tempfile.TemporaryDirectory() as tmp:
            mix_wav = Path(tmp) / "mixed.wav"
            # Continuous -34dB mid-band music bed (440Hz) + two 850Hz voice bursts (0.3-2.5s and 3.0-5.4s)
            run_cmd([
                "ffmpeg", "-v", "error", "-y",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=6.0",
                "-f", "lavfi", "-i", "sine=frequency=850:sample_rate=48000:duration=2.2",
                "-f", "lavfi", "-i", "sine=frequency=950:sample_rate=48000:duration=2.4",
                "-filter_complex",
                "[0:a]volume=-15dB[bg];"
                "[1:a]volume=+2dB,adelay=300|300[v1];"
                "[2:a]volume=+2dB,adelay=3000|3000[v2];"
                "[bg][v1][v2]amix=inputs=3:normalize=0,atrim=0:6.0[out]",
                "-map", "[out]", "-c:a", "pcm_s16le", str(mix_wav),
            ])
            words = [
                {"word": "İlk", "start": 0.35, "end": 0.9},
                {"word": "cümle.", "start": 1.0, "end": 2.4},
                {"word": "İkinci", "start": 3.05, "end": 3.9},
                {"word": "rekor.", "start": 4.0, "end": 5.3},
            ]
            _, utts, active_db = segment_mixed_audio(mix_wav, words=words, silence_db=-45.0)
            self.assertGreaterEqual(len(utts), 2)
            self.assertGreater(active_db, -45.0)


if __name__ == "__main__":
    unittest.main()
