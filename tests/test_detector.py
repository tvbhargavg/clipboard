"""Unit tests for content classification, previewing, and privacy checks."""

from __future__ import annotations

import unittest

from ubuntu_clipboard_manager.detector import (
    classify_text,
    is_sensitive_source,
    make_preview_text,
)
from ubuntu_clipboard_manager.models import ContentType


class TestDetector(unittest.TestCase):
    def test_classify_urls(self) -> None:
        self.assertEqual(classify_text("https://ubuntu.com/download"), ContentType.URL)
        self.assertEqual(classify_text("http://localhost:8080/api?a=1"), ContentType.URL)
        self.assertEqual(classify_text("www.example.org/docs"), ContentType.URL)
        self.assertEqual(classify_text("Visit https://ubuntu.com today"), ContentType.TEXT)

    def test_classify_code(self) -> None:
        py_code = "import os\ndef greet(name):\n    return f'hi {name}'"
        self.assertEqual(classify_text(py_code), ContentType.CODE)
        self.assertEqual(classify_text('{"name": "ubuntu", "lts": true}'), ContentType.CODE)
        self.assertEqual(classify_text("SELECT id, name FROM users WHERE active = 1;"), ContentType.CODE)
        self.assertEqual(classify_text("#!/usr/bin/env bash\necho hello"), ContentType.CODE)

    def test_classify_plain_text(self) -> None:
        self.assertEqual(classify_text("Remember to buy groceries after work."), ContentType.TEXT)

    def test_sensitive_source_detection(self) -> None:
        excluded = ["keepassxc", "bitwarden", "1password"]
        self.assertTrue(is_sensitive_source("KeePassXC", ["text/plain"], excluded))
        self.assertTrue(is_sensitive_source("org.bitwarden.desktop", ["text/plain"], excluded))
        self.assertTrue(
            is_sensitive_source("firefox", ["text/plain", "x-kde-passwordManagerHint"], excluded)
        )
        self.assertFalse(is_sensitive_source("firefox", ["text/plain"], excluded))

    def test_preview_truncation(self) -> None:
        long_text = "\n".join(f"Line {i}" for i in range(20))
        preview = make_preview_text(long_text, max_chars=50, max_lines=3)
        self.assertTrue(preview.endswith("…"))
        self.assertLessEqual(len(preview), 51)


if __name__ == "__main__":
    unittest.main()
