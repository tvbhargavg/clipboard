"""Unit tests for configuration management."""

from __future__ import annotations

import os
import stat
import tempfile
import unittest
from pathlib import Path

from ubuntu_clipboard_manager.config import AppConfig


class TestAppConfig(unittest.TestCase):
    def test_defaults_and_save_load_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "sub" / "config.json"
            cfg = AppConfig(
                max_history_items=150,
                retention_days=14,
                theme_mode="dark",
                shortcut_binding="<Control><Alt>v",
                monitoring_paused=True,
            )
            cfg.save(cfg_path)

            self.assertTrue(cfg_path.exists())
            file_mode = stat.S_IMODE(os.stat(cfg_path).st_mode)
            self.assertEqual(file_mode, 0o600)

            loaded = AppConfig.load(cfg_path)
            self.assertEqual(loaded.max_history_items, 150)
            self.assertEqual(loaded.retention_days, 14)
            self.assertEqual(loaded.theme_mode, "dark")
            self.assertEqual(loaded.shortcut_binding, "<Control><Alt>v")
            self.assertTrue(loaded.monitoring_paused)

    def test_validation_clamps_out_of_range(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg = AppConfig(
                max_history_items=-5,
                retention_days=99999,
                theme_mode="neon",
                shortcut_binding="   ",
            )
            cfg.save(cfg_path)
            loaded = AppConfig.load(cfg_path)
            self.assertEqual(loaded.max_history_items, 10)
            self.assertEqual(loaded.retention_days, 3650)
            self.assertEqual(loaded.theme_mode, "system")
            self.assertEqual(loaded.shortcut_binding, "<Super>v")

    def test_corrupt_json_falls_back_to_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg_path.write_text("{broken json", encoding="utf-8")
            loaded = AppConfig.load(cfg_path)
            self.assertEqual(loaded.max_history_items, 200)
            self.assertEqual(loaded.theme_mode, "system")


if __name__ == "__main__":
    unittest.main()
