"""Unit tests for GNOME shortcut handling and GSettings serialization."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ubuntu_clipboard_manager.config import AppConfig
from ubuntu_clipboard_manager.desktop_integration import (
    CUSTOM_KEY_PATH,
    MEDIA_KEYS_SCHEMA,
    SHELL_KEYBINDINGS_SCHEMA,
    apply_gnome_shortcut,
    format_gsettings_strv,
    parse_gsettings_strv,
    restore_gnome_shortcut,
)


class TestDesktopIntegration(unittest.TestCase):
    def test_strv_parse_and_format(self) -> None:
        self.assertEqual(parse_gsettings_strv("@as []"), [])
        self.assertEqual(parse_gsettings_strv("['<Super>v', '<Super>m']"), ["<Super>v", "<Super>m"])
        self.assertEqual(format_gsettings_strv([]), "@as []")
        self.assertEqual(
            format_gsettings_strv(["<Super>v", "<Super>m"]),
            "['<Super>v', '<Super>m']",
        )

    def test_apply_and_restore_super_v_conflict(self) -> None:
        fake_store = {
            (SHELL_KEYBINDINGS_SCHEMA, "toggle-message-tray"): "['<Super>v', '<Super>m']",
            (MEDIA_KEYS_SCHEMA, "custom-keybindings"): "@as []",
        }

        def fake_run(args: list[str]) -> tuple[bool, str]:
            cmd = args[0]
            if cmd == "list-schemas":
                return True, f"{MEDIA_KEYS_SCHEMA}\n{SHELL_KEYBINDINGS_SCHEMA}"
            if cmd == "get":
                return True, fake_store.get((args[1], args[2]), "@as []")
            if cmd == "set":
                fake_store[(args[1], args[2])] = args[3]
                return True, ""
            if cmd == "reset":
                fake_store.pop((args[1], args[2]), None)
                return True, ""
            return False, "unknown"

        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig()
            with (
                patch("ubuntu_clipboard_manager.desktop_integration.shutil.which", return_value="/usr/bin/gsettings"),
                patch("ubuntu_clipboard_manager.desktop_integration._run_gsettings", side_effect=fake_run),
                patch.object(AppConfig, "config_path", return_value=Path(tmp) / "config.json"),
            ):
                ok, msg = apply_gnome_shortcut("<Super>v", cfg)
                self.assertTrue(ok)
                self.assertIn("notification tray", msg)
                self.assertEqual(
                    fake_store[(SHELL_KEYBINDINGS_SCHEMA, "toggle-message-tray")],
                    "['<Super>m']",
                )
                self.assertEqual(
                    fake_store[(MEDIA_KEYS_SCHEMA, "custom-keybindings")],
                    f"['{CUSTOM_KEY_PATH}']",
                )
                self.assertEqual(cfg.previous_toggle_message_tray, ["<Super>v", "<Super>m"])

                ok_r, _ = restore_gnome_shortcut(cfg)
                self.assertTrue(ok_r)
                self.assertEqual(
                    fake_store[(SHELL_KEYBINDINGS_SCHEMA, "toggle-message-tray")],
                    "['<Super>v', '<Super>m']",
                )
                self.assertEqual(fake_store[(MEDIA_KEYS_SCHEMA, "custom-keybindings")], "@as []")
                self.assertIsNone(cfg.previous_toggle_message_tray)


if __name__ == "__main__":
    unittest.main()
