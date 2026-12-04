# -*- coding: utf-8 -*-
"""Repository hygiene tests: zero BOM, zero invisible Unicode, zero AI watermarks."""
import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".git", "node_modules", "__pycache__", "out"}
TEXT_EXTS = {".py", ".ts", ".tsx", ".js", ".mjs", ".css", ".html", ".json", ".md"}
INVISIBLE_CHARS = ("\ufeff", "\u200b", "\u200c", "\u200d", "\u2060", "\u202a", "\u202b", "\u202c", "\u202d", "\u202e")
WATERMARK_RE = re.compile(r"(Co-Authored-By:|Generated with (?:Claude|Antigravity|Gemini))", re.I)


class TestHookSkillHygiene(unittest.TestCase):
    def test_no_invisible_unicode_or_watermarks(self):
        for path in REPO_ROOT.rglob("*"):
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            if path.is_file() and path.suffix.lower() in TEXT_EXTS:
                if "tests" in path.parts:
                    continue
                text = path.read_text(encoding="utf-8")
                for ch in INVISIBLE_CHARS:
                    self.assertNotIn(ch, text, f"Invisible char {repr(ch)} found in {path}")
                self.assertIsNone(WATERMARK_RE.search(text), f"Watermark found in {path}")


if __name__ == "__main__":
    unittest.main()
