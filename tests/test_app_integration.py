"""Integration tests for ClipboardManager, UI widgets, and GNOME extension syntax."""

from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image

from ubuntu_clipboard_manager.clipboard_backend import ClipboardManager
from ubuntu_clipboard_manager.config import AppConfig
from ubuntu_clipboard_manager.storage import ClipboardStorage


def _sample_png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (40, 40), (30, 144, 255)).save(buf, format="PNG")
    return buf.getvalue()


class TestClipboardManagerIntegration(unittest.TestCase):
    def test_record_pause_and_privacy_filtering(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig()
            storage = ClipboardStorage(Path(tmp))
            events: list[str] = []
            mgr = ClipboardManager(storage, cfg, on_history_changed=lambda: events.append("changed"))

            # Normal text
            item = mgr.record_text("sudo apt update", source_app="gnome-terminal")
            self.assertIsNotNone(item)
            self.assertEqual(len(events), 1)

            # Excluded password manager
            ignored_app = mgr.record_text("MyS3cretP@ss", source_app="KeePassXC")
            self.assertIsNone(ignored_app)

            # Password manager MIME hint
            ignored_hint = mgr.record_text(
                "another-secret",
                source_app="firefox",
                mime_types=["text/plain", "x-kde-passwordManagerHint"],
            )
            self.assertIsNone(ignored_hint)

            # Paused monitoring
            cfg.monitoring_paused = True
            self.assertIsNone(mgr.record_text("while paused"))
            self.assertIsNone(mgr.record_image(_sample_png()))

            # Resumed monitoring + image
            cfg.monitoring_paused = False
            img_item = mgr.record_image(_sample_png(), "image/png", "Screenshot")
            self.assertIsNotNone(img_item)
            self.assertEqual(len(storage.list_items()), 2)
            storage.close()

    def test_ignore_self_restore_prevents_loop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig()
            storage = ClipboardStorage(Path(tmp))
            mgr = ClipboardManager(storage, cfg)
            item = mgr.record_text("reusable snippet")
            self.assertIsNotNone(item)

            # Simulate marking hash as ignored during clipboard restore
            from ubuntu_clipboard_manager.detector import compute_text_hash

            mgr._mark_ignore(compute_text_hash("reusable snippet"))
            self.assertIsNone(mgr.record_text("reusable snippet"))
            storage.close()

    def test_copy_prefers_extension_without_overwriting_gdk_clipboard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig()
            storage = ClipboardStorage(Path(tmp))
            mgr = ClipboardManager(storage, cfg)
            item = mgr.record_text("extension owned text")
            self.assertIsNotNone(item)

            mock_display = MagicMock()
            with (
                patch(
                    "ubuntu_clipboard_manager.clipboard_backend.set_clipboard_via_extension",
                    return_value=True,
                ) as mock_ext,
                patch(
                    "ubuntu_clipboard_manager.clipboard_backend.Gdk.Display.get_default",
                    return_value=mock_display,
                ),
            ):
                ok = mgr.copy_item_to_clipboard(item)
                self.assertTrue(ok)
                mock_ext.assert_called_once_with(text="extension owned text")
                mock_display.get_clipboard.assert_not_called()

            storage.close()

    def test_copy_falls_back_to_gdk_clipboard_when_extension_inactive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig()
            storage = ClipboardStorage(Path(tmp))
            mgr = ClipboardManager(storage, cfg)
            item = mgr.record_text("fallback text")
            self.assertIsNotNone(item)

            mock_cb = MagicMock()
            mock_display = MagicMock()
            mock_display.get_clipboard.return_value = mock_cb
            with (
                patch(
                    "ubuntu_clipboard_manager.clipboard_backend.set_clipboard_via_extension",
                    return_value=False,
                ),
                patch(
                    "ubuntu_clipboard_manager.clipboard_backend.Gdk.Display.get_default",
                    return_value=mock_display,
                ),
            ):
                ok = mgr.copy_item_to_clipboard(item)
                self.assertTrue(ok)
                mock_cb.set.assert_called_once_with("fallback text")

            storage.close()


if __name__ == "__main__":
    unittest.main()
