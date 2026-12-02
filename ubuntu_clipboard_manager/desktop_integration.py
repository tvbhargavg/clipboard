"""GNOME shortcut configuration, conflict resolution, extension, and autostart helpers."""

from __future__ import annotations

import ast
import os
import shutil
import subprocess
from pathlib import Path

from .config import AppConfig

MEDIA_KEYS_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys"
CUSTOM_KEY_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys.custom-keybinding"
CUSTOM_KEY_PATH = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/ubuntu-clipboard-manager/"
SHELL_KEYBINDINGS_SCHEMA = "org.gnome.shell.keybindings"
EXTENSION_UUID = "ubuntu-clipboard-manager@local"


def _run_gsettings(args: list[str]) -> tuple[bool, str]:
    if not shutil.which("gsettings"):
        return False, "gsettings command not found"
    try:
        res = subprocess.run(
            ["gsettings", *args],
            capture_output=True,
            text=True,
            timeout=3.0,
        )
        return res.returncode == 0, (res.stdout.strip() or res.stderr.strip())
    except Exception as exc:
        return False, str(exc)


def parse_gsettings_strv(raw: str) -> list[str]:
    """Parse a gsettings string array literal like \"['<Super>v', '<Super>m']\" or '@as []'."""
    cleaned = raw.strip()
    if not cleaned or cleaned == "@as []":
        return []
    try:
        parsed = ast.literal_eval(cleaned)
        if isinstance(parsed, list):
            return [str(x) for x in parsed]
    except (ValueError, SyntaxError):
        pass
    return []


def format_gsettings_strv(items: list[str]) -> str:
    """Format a Python list of strings into a GVariant string array literal."""
    if not items:
        return "@as []"
    escaped = [item.replace("\\", "\\\\").replace("'", "\\'") for item in items]
    return "[" + ", ".join(f"'{item}'" for item in escaped) + "]"


def _schema_exists(schema: str) -> bool:
    ok, out = _run_gsettings(["list-schemas"])
    if not ok:
        return False
    return schema in out.splitlines()


def apply_gnome_shortcut(binding: str, config: AppConfig) -> tuple[bool, str]:
    """Configure GNOME custom keybinding and resolve conflicts (e.g. Super+V notification tray)."""
    if not shutil.which("gsettings"):
        return False, "GNOME gsettings not available in this environment."
    if not _schema_exists(MEDIA_KEYS_SCHEMA):
        return False, "GNOME media-keys schema not found (non-GNOME desktop)."

    conflict_note = ""
    # Resolve default Ubuntu GNOME conflict: org.gnome.shell.keybindings toggle-message-tray -> ['<Super>v', '<Super>m']
    if _schema_exists(SHELL_KEYBINDINGS_SCHEMA):
        ok, raw_tray = _run_gsettings(["get", SHELL_KEYBINDINGS_SCHEMA, "toggle-message-tray"])
        if ok:
            current_tray = parse_gsettings_strv(raw_tray)
            normalized_binding = binding.strip()
            matches = [b for b in current_tray if b.lower() == normalized_binding.lower()]
            if matches:
                if config.previous_toggle_message_tray is None:
                    config.previous_toggle_message_tray = list(current_tray)
                remaining = [b for b in current_tray if b.lower() != normalized_binding.lower()]
                _run_gsettings([
                    "set",
                    SHELL_KEYBINDINGS_SCHEMA,
                    "toggle-message-tray",
                    format_gsettings_strv(remaining),
                ])
                conflict_note = " (reassigned from GNOME notification tray; Super+M remains active)"

    ok, raw_list = _run_gsettings(["get", MEDIA_KEYS_SCHEMA, "custom-keybindings"])
    if not ok:
        return False, f"Could not read GNOME custom keybindings: {raw_list}"

    paths = parse_gsettings_strv(raw_list)
    if CUSTOM_KEY_PATH not in paths:
        paths.append(CUSTOM_KEY_PATH)
        ok_set, err = _run_gsettings([
            "set",
            MEDIA_KEYS_SCHEMA,
            "custom-keybindings",
            format_gsettings_strv(paths),
        ])
        if not ok_set:
            return False, f"Failed to register custom keybinding path: {err}"

    target = f"{CUSTOM_KEY_SCHEMA}:{CUSTOM_KEY_PATH}"
    steps = [
        (["set", target, "name", "Ubuntu Clipboard Manager"]),
        (["set", target, "command", "ubuntu-clipboard-manager --toggle"]),
        (["set", target, "binding", binding]),
    ]
    for args in steps:
        ok_step, err = _run_gsettings(args)
        if not ok_step:
            return False, f"Failed to set shortcut property: {err}"

    config.shortcut_binding = binding
    config.save()
    return True, f"Bound to {binding}{conflict_note}"


def restore_gnome_shortcut(config: AppConfig) -> tuple[bool, str]:
    """Remove custom keybinding and restore previous GNOME toggle-message-tray binding."""
    if not shutil.which("gsettings") or not _schema_exists(MEDIA_KEYS_SCHEMA):
        return False, "GNOME gsettings not available."

    ok, raw_list = _run_gsettings(["get", MEDIA_KEYS_SCHEMA, "custom-keybindings"])
    if ok:
        paths = parse_gsettings_strv(raw_list)
        if CUSTOM_KEY_PATH in paths:
            new_paths = [p for p in paths if p != CUSTOM_KEY_PATH]
            _run_gsettings([
                "set",
                MEDIA_KEYS_SCHEMA,
                "custom-keybindings",
                format_gsettings_strv(new_paths),
            ])
        target = f"{CUSTOM_KEY_SCHEMA}:{CUSTOM_KEY_PATH}"
        for key in ("name", "command", "binding"):
            _run_gsettings(["reset", target, key])

    if config.previous_toggle_message_tray is not None and _schema_exists(SHELL_KEYBINDINGS_SCHEMA):
        _run_gsettings([
            "set",
            SHELL_KEYBINDINGS_SCHEMA,
            "toggle-message-tray",
            format_gsettings_strv(config.previous_toggle_message_tray),
        ])
        config.previous_toggle_message_tray = None
        config.save()

    return True, "Restored default GNOME shortcuts."


def enable_gnome_extension() -> tuple[bool, str]:
    """Enable the companion GNOME Shell extension via GSettings and CLI."""
    ext_dirs = (
        Path("/usr/share/gnome-shell/extensions") / EXTENSION_UUID,
        Path.home() / ".local" / "share" / "gnome-shell" / "extensions" / EXTENSION_UUID,
    )
    if not any(d.exists() for d in ext_dirs):
        return False, "Extension files not installed."

    gsettings_ok = False
    already_enabled = False
    if _schema_exists("org.gnome.shell"):
        ok_en, raw_en = _run_gsettings(["get", "org.gnome.shell", "enabled-extensions"])
        if ok_en:
            enabled = parse_gsettings_strv(raw_en)
            if EXTENSION_UUID in enabled:
                already_enabled = True
                gsettings_ok = True
            else:
                enabled.append(EXTENSION_UUID)
                gsettings_ok, _ = _run_gsettings([
                    "set",
                    "org.gnome.shell",
                    "enabled-extensions",
                    format_gsettings_strv(enabled),
                ])

        ok_dis, raw_dis = _run_gsettings(["get", "org.gnome.shell", "disabled-extensions"])
        if ok_dis:
            disabled = parse_gsettings_strv(raw_dis)
            if EXTENSION_UUID in disabled:
                already_enabled = False
                disabled = [x for x in disabled if x != EXTENSION_UUID]
                _run_gsettings([
                    "set",
                    "org.gnome.shell",
                    "disabled-extensions",
                    format_gsettings_strv(disabled),
                ])

    cli_ok = already_enabled
    cli_msg = ""
    if not already_enabled and shutil.which("gnome-extensions"):
        try:
            res = subprocess.run(
                ["gnome-extensions", "enable", EXTENSION_UUID],
                capture_output=True,
                text=True,
                timeout=3.0,
            )
            cli_ok = res.returncode == 0
            cli_msg = res.stderr.strip() or res.stdout.strip()
        except Exception as exc:
            cli_msg = str(exc)

    if cli_ok or gsettings_ok:
        return True, "GNOME Shell clipboard extension enabled."
    return False, cli_msg or "Could not enable GNOME Shell extension."


def ensure_user_desktop_setup(config: AppConfig) -> None:
    """Idempotently configure Super+V shortcut and GNOME Shell extension."""
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
    is_gnome = ("gnome" in desktop) if desktop else _schema_exists(MEDIA_KEYS_SCHEMA)
    if not is_gnome:
        config.desktop_initialized = True
        config.save()
        return

    if not config.desktop_initialized:
        apply_gnome_shortcut(config.shortcut_binding or "<Super>v", config)
        config.desktop_initialized = True
        config.save()

    # Always ensure the companion extension is enabled on GNOME sessions
    enable_gnome_extension()
