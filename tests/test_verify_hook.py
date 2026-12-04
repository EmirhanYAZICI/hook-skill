# -*- coding: utf-8 -*-
"""Unit tests for verify_hook project validation and UI hygiene regex."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from verify_hook import check_remotion_project  # noqa: E402


class TestVerifyHook(unittest.TestCase):
    def test_valid_remotion_project_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp)
            (proj / "src" / "data").mkdir(parents=True)
            (proj / "src" / "scenes").mkdir(parents=True)

            blocks = [
                {"text": "Hedefi vurdu.", "start": 0.0, "end": 3.2, "words": [{"w": "Hedefi", "s": 0.0, "e": 0.5}]},
                {"text": "Bayraktar Kızılelma,", "start": 3.8, "end": 5.0, "words": [{"w": "Bayraktar", "s": 3.8, "e": 4.3}]},
            ]
            (proj / "src" / "data" / "subtitles.ts").write_text(
                "export type SubWord = {w: string; s: number; e: number};\n"
                "export type SubBlock = {text: string; start: number; end: number; words: SubWord[]};\n"
                f"export const SUB_BLOCKS: SubBlock[] = {json.dumps(blocks)};\n",
                encoding="utf-8",
            )
            (proj / "mix.json").write_text(
                json.dumps({"cues": [[0.0, "whoosh", 0.6], [3.4, "rewind_snap", 0.8]]}),
                encoding="utf-8",
            )
            (proj / "src" / "scenes" / "Scenes.tsx").write_text(
                "import {TOTAL_FRAMES} from '../theme';\nexport const AllScenes = () => null;\n",
                encoding="utf-8",
            )
            errors = check_remotion_project(proj, hook_end=3.40, shift_sec=3.80)
            self.assertEqual(errors, [])

    def test_catches_bridge_subtitle_bleed_and_forbidden_ui_label(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp)
            (proj / "src" / "data").mkdir(parents=True)
            (proj / "src" / "scenes").mkdir(parents=True)

            blocks = [
                {"text": "Hedefi vurdu.", "start": 0.0, "end": 3.2, "words": []},
                {"text": "Bridge bleed", "start": 3.55, "end": 3.70, "words": []},
                {"text": "Başlangıç", "start": 3.80, "end": 4.80, "words": []},
            ]
            (proj / "src" / "data" / "subtitles.ts").write_text(
                f"export const SUB_BLOCKS: SubBlock[] = {json.dumps(blocks)};\n",
                encoding="utf-8",
            )
            (proj / "mix.json").write_text(json.dumps({"cues": []}), encoding="utf-8")
            (proj / "src" / "scenes" / "Scenes.tsx").write_text(
                'export const Label = () => <span>"TEARDOWN"</span>; // TOTAL_FRAMES\n',
                encoding="utf-8",
            )
            errors = check_remotion_project(proj, hook_end=3.40, shift_sec=3.80)
            self.assertTrue(any("overlap rewind bridge" in e for e in errors))
            self.assertTrue(any("rewind_snap" in e for e in errors))
            self.assertTrue(any("Forbidden internal UI term" in e for e in errors))


if __name__ == "__main__":
    unittest.main()
