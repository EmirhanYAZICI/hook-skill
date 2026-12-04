# -*- coding: utf-8 -*-
"""End-to-end integration test for standalone MP4 hook application and verify_hook checks."""
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from apply_hook_mp4 import apply_hook_to_mp4  # noqa: E402
from hook_audio import measure_lufs_and_peak, probe_media, run_cmd  # noqa: E402
from verify_hook import detect_black_spans, detect_frozen_spans  # noqa: E402


class TestApplyHookMp4EndToEnd(unittest.TestCase):
    def test_applies_hook_with_bright_bridge_and_passes_qa(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            src_mp4 = tmp_dir / "sample_edit.mp4"
            out_mp4 = tmp_dir / "sample_hooked.mp4"

            # Build an 8-second colorful moving synthetic video + audible voice-level tone
            run_cmd([
                "ffmpeg", "-v", "error", "-y",
                "-f", "lavfi", "-i", "testsrc2=size=1080x1920:rate=30:duration=8.0",
                "-f", "lavfi", "-i", "sine=frequency=330:sample_rate=48000:duration=8.0",
                "-af", "volume=-16dB",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k",
                str(src_mp4),
            ])

            apply_hook_to_mp4(
                input_mp4=src_mp4,
                out_mp4=out_mp4,
                hook_start=4.50,
                hook_end=7.00,
                bridge_sec=0.40,
                badge_text="ON IZLEME",
            )

            info = probe_media(out_mp4)
            self.assertEqual(info["width"], 1080)
            self.assertEqual(info["height"], 1920)
            self.assertAlmostEqual(info["duration"], 8.0 + 2.50 + 0.40, delta=0.25)

            lufs, tp = measure_lufs_and_peak(out_mp4)
            self.assertIsNotNone(lufs)
            self.assertAlmostEqual(lufs, -16.0, delta=1.5)
            self.assertLessEqual(tp, -3.5)

            blacks = detect_black_spans(out_mp4, total_dur=info["duration"])
            freezes = detect_frozen_spans(out_mp4)
            self.assertEqual(blacks, [])
            self.assertEqual(freezes, [])


if __name__ == "__main__":
    unittest.main()
