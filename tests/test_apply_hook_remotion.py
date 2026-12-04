# -*- coding: utf-8 -*-
"""Unit tests for apply_hook_remotion synchronization helpers."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from apply_hook_remotion import (  # noqa: E402
    frame_align,
    shift_scenes_tsx,
    shift_subtitles_blocks,
    update_mix_config,
    update_theme_total_dur,
)


class TestApplyHookRemotion(unittest.TestCase):
    def test_frame_alignment_zero_drift(self):
        hf, bf, sf, h_s, b_s, s_s = frame_align(3.40, 0.40, fps=30)
        self.assertEqual(hf, 102)
        self.assertEqual(bf, 12)
        self.assertEqual(sf, 114)
        self.assertAlmostEqual(s_s, 3.80, places=4)

    def test_shift_scenes_does_not_corrupt_mediaclip_fromsec(self):
        sample = """
export const AllScenes = () => (
  <>
    <SceneBlock fromSec={0.0} toSec={3.75} inType="none" outType="zoomIn">
      <MediaClip src="clips/hero.mp4" fromSec={0.55} speed={1.0} />
    </SceneBlock>
    <SceneBlock fromSec={90.25} toSec={99.60} inType="diagonalRedWipe" outType="none">
      <S from={f(5.80)} durationInFrames={Math.max(1, TOTAL_FRAMES - f(90.25) - f(5.80))}>
        <div />
      </S>
    </SceneBlock>
  </>
);
"""
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "Scenes.tsx"
            p.write_text(sample, encoding="utf-8")
            shifted = shift_scenes_tsx(p, 3.80)
            out = p.read_text(encoding="utf-8")
            self.assertEqual(shifted, 2)
            self.assertIn("fromSec={3.8} toSec={7.55}", out)
            self.assertIn('<MediaClip src="clips/hero.mp4" fromSec={0.55}', out)
            self.assertIn("TOTAL_FRAMES - f(94.05)", out)

    def test_subtitles_mix_and_theme_shift(self):
        orig_blocks = [
            {"text": "Bayraktar Kızılelma,", "start": 0.0, "end": 1.28, "words": [{"w": "Bayraktar", "s": 0.0, "e": 0.62}, {"w": "Kızılelma,", "s": 0.62, "e": 1.28}]}
        ]
        words = [
            {"word": "hedefi", "start": 74.05, "end": 74.40},
            {"word": "buldu", "start": 75.20, "end": 75.70},
            {"word": "vurdu.", "start": 76.95, "end": 77.32},
        ]
        blocks = shift_subtitles_blocks(orig_blocks, words, 74.0, 77.4, 3.40, 3.80)
        self.assertEqual(blocks[0]["words"][0]["w"], "Hedefi")
        self.assertLess(blocks[0]["end"], 3.41)
        self.assertAlmostEqual(blocks[-1]["start"], 3.80, places=3)

        with tempfile.TemporaryDirectory() as tmp:
            mix_p = Path(tmp) / "mix.json"
            mix_p.write_text(json.dumps({
                "duration": 99.6,
                "voiceover": "public/voice.mp3",
                "music": {"file": "sfx/music_bed.wav", "cut_at": 98.8},
                "cues": [[1.4, "swipe_whoosh", 0.6]],
            }), encoding="utf-8")
            updated = update_mix_config(mix_p, 3.40, 3.80, "public/voice_hooked.wav")
            self.assertAlmostEqual(updated["duration"], 103.4, places=2)
            self.assertIn([3.4, "rewind_snap", 0.8], updated["cues"])
            self.assertIn([5.2, "swipe_whoosh", 0.6], updated["cues"])

            theme_p = Path(tmp) / "theme.ts"
            theme_p.write_text("export const TOTAL_DUR = 99.6;\n", encoding="utf-8")
            update_theme_total_dur(theme_p, 103.4, fps=30)
            self.assertIn("TOTAL_DUR = 103.40;", theme_p.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
