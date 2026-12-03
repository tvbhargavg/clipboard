"""End-to-end test using real GTK4 Broadway display, daemon process, and Session D-Bus."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path


class TestUIAndDBusE2E(unittest.TestCase):
    def test_daemon_dbus_ui_and_tray_e2e(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runtime_dir = Path(tmp) / "run"
            runtime_dir.mkdir(parents=True, exist_ok=True)
            env = os.environ.copy()
            env["XDG_CONFIG_HOME"] = str(Path(tmp) / "cfg")
            env["XDG_DATA_HOME"] = str(Path(tmp) / "data")
            env["XDG_RUNTIME_DIR"] = str(runtime_dir)
            env["GDK_BACKEND"] = "broadway"
            env["BROADWAY_DISPLAY"] = ":5"
            env["ADW_DISABLE_PORTAL"] = "1"
            env["XDG_CURRENT_DESKTOP"] = "X-Test"
            cfg_dir = Path(env["XDG_CONFIG_HOME"]) / "ubuntu-clipboard-manager"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            (cfg_dir / "config.json").write_text('{"desktop_initialized": true}', encoding="utf-8")

            client_script = r"""
import io, os, time
from pathlib import Path
from gi.repository import Gio, GLib
from PIL import Image
from ubuntu_clipboard_manager.dbus_service import DBUS_BUS_NAME, DBUS_OBJECT_PATH, DBUS_INTERFACE
from ubuntu_clipboard_manager.storage import ClipboardStorage

bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
for _ in range(40):
    try:
        ok = bus.call_sync(
            DBUS_BUS_NAME, DBUS_OBJECT_PATH, DBUS_INTERFACE,
            "Ping", None, GLib.VariantType("(b)"), Gio.DBusCallFlags.NONE, 500, None
        ).unpack()[0]
        if ok:
            break
    except GLib.Error:
        time.sleep(0.1)
else:
    raise RuntimeError("Daemon did not respond to Ping")

for txt, src in [
    ("Plain note & <tag>", "gedit"),
    ("https://ubuntu.com/desktop", "firefox"),
    ("def hello():\n    return 42", "code"),
]:
    bus.call_sync(
        DBUS_BUS_NAME, DBUS_OBJECT_PATH, DBUS_INTERFACE,
        "RecordText", GLib.Variant("(ssas)", (txt, src, ["text/plain"])),
        None, Gio.DBusCallFlags.NONE, 2000, None
    )

buf = io.BytesIO()
Image.new("RGB", (64, 48), (53, 132, 228)).save(buf, format="PNG")
img_bytes = buf.getvalue()
param = GLib.Variant.new_tuple(
    GLib.Variant.new_from_bytes(GLib.VariantType("ay"), GLib.Bytes.new(img_bytes), True),
    GLib.Variant.new_string("image/png"),
    GLib.Variant.new_string("Screenshot"),
    GLib.Variant.new_strv(["image/png"]),
)
bus.call_sync(
    DBUS_BUS_NAME, DBUS_OBJECT_PATH, DBUS_INTERFACE,
    "RecordImage", param, None, Gio.DBusCallFlags.NONE, 2000, None
)

bus.call_sync(
    DBUS_BUS_NAME, DBUS_OBJECT_PATH, DBUS_INTERFACE,
    "SetPaused", GLib.Variant("(b)", (True,)), None, Gio.DBusCallFlags.NONE, 2000, None
)
paused = bus.call_sync(
    DBUS_BUS_NAME, DBUS_OBJECT_PATH, DBUS_INTERFACE,
    "GetPaused", None, GLib.VariantType("(b)"), Gio.DBusCallFlags.NONE, 2000, None
).unpack()[0]
assert paused is True
bus.call_sync(
    DBUS_BUS_NAME, DBUS_OBJECT_PATH, DBUS_INTERFACE,
    "SetPaused", GLib.Variant("(b)", (False,)), None, Gio.DBusCallFlags.NONE, 2000, None
)

tray_res = bus.call_sync(
    "org.kde.StatusNotifierItem-ubuntu-clipboard-manager",
    "/StatusNotifierItem/Menu",
    "com.canonical.dbusmenu",
    "GetLayout",
    GLib.Variant("(iias)", (0, 1, [])),
    GLib.VariantType("(u(ia{sv}av))"),
    Gio.DBusCallFlags.NONE,
    2000,
    None,
).unpack()
assert len(tray_res[1][2]) == 7

bus.call_sync(DBUS_BUS_NAME, DBUS_OBJECT_PATH, DBUS_INTERFACE, "Show", None, None, Gio.DBusCallFlags.NONE, 2000, None)
time.sleep(0.25)
bus.call_sync(DBUS_BUS_NAME, DBUS_OBJECT_PATH, DBUS_INTERFACE, "Toggle", None, None, Gio.DBusCallFlags.NONE, 2000, None)
time.sleep(0.15)
bus.call_sync(
    DBUS_BUS_NAME, DBUS_OBJECT_PATH, DBUS_INTERFACE,
    "ToggleWithToken", GLib.Variant("(s)", ("test-token-123",)),
    None, Gio.DBusCallFlags.NONE, 2000, None
)
time.sleep(0.15)
bus.call_sync(
    DBUS_BUS_NAME, DBUS_OBJECT_PATH, DBUS_INTERFACE,
    "ShowWithToken", GLib.Variant("(s)", ("test-token-456",)),
    None, Gio.DBusCallFlags.NONE, 2000, None
)
time.sleep(0.15)
bus.call_sync(DBUS_BUS_NAME, DBUS_OBJECT_PATH, DBUS_INTERFACE, "Hide", None, None, Gio.DBusCallFlags.NONE, 2000, None)

# Check persisted items in SQLite
storage = ClipboardStorage(Path(os.environ["XDG_DATA_HOME"]) / "ubuntu-clipboard-manager")
items = storage.list_items()
assert len(items) == 4, f"Expected 4 items, got {len(items)}"
storage.close()

bus.call_sync(DBUS_BUS_NAME, DBUS_OBJECT_PATH, DBUS_INTERFACE, "Quit", None, None, Gio.DBusCallFlags.NONE, 2000, None)
print("E2E_SUCCESS", flush=True)
"""
            client_path = Path(tmp) / "client.py"
            client_path.write_text(client_script, encoding="utf-8")

            sock_path = runtime_dir / "bw.sock"
            cmd = (
                f"gtk4-broadwayd -u {sock_path} :5 >/dev/null 2>&1 & "
                "BW_PID=$!; "
                "sleep 0.3; "
                "PYTHONPATH=/var/www/html/clipboard python3 -m ubuntu_clipboard_manager.main --daemon & "
                "DM_PID=$!; "
                f"PYTHONPATH=/var/www/html/clipboard python3 {client_path}; "
                "RC=$?; "
                "wait $DM_PID 2>/dev/null || true; "
                "kill $BW_PID 2>/dev/null || true; "
                "wait $BW_PID 2>/dev/null || true; "
                "exit $RC"
            )
            res = subprocess.run(
                ["dbus-run-session", "--", "bash", "-c", cmd],
                env=env,
                capture_output=True,
                text=True,
                timeout=15.0,
            )
            self.assertEqual(
                res.returncode,
                0,
                msg=f"E2E failed (rc={res.returncode})\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}",
            )
            self.assertIn("E2E_SUCCESS", res.stdout)
            self.assertNotIn("Theme parser error", res.stderr)
            self.assertNotIn("Failed to set text", res.stderr)

    def test_popup_reopen_and_preferences_layout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runtime_dir = Path(tmp) / "run"
            runtime_dir.mkdir(parents=True, exist_ok=True)
            env = os.environ.copy()
            env["XDG_CONFIG_HOME"] = str(Path(tmp) / "cfg")
            env["XDG_DATA_HOME"] = str(Path(tmp) / "data")
            env["XDG_RUNTIME_DIR"] = str(runtime_dir)
            env["GDK_BACKEND"] = "broadway"
            env["BROADWAY_DISPLAY"] = ":18"
            env["ADW_DISABLE_PORTAL"] = "1"
            env["XDG_CURRENT_DESKTOP"] = "X-Test"

            script = r"""
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, GLib
from ubuntu_clipboard_manager.clipboard_backend import ClipboardManager
from ubuntu_clipboard_manager.config import AppConfig
from ubuntu_clipboard_manager.storage import ClipboardStorage
from ubuntu_clipboard_manager.ui.popup import ClipboardPopupWindow
from ubuntu_clipboard_manager.ui.preferences import PreferencesWindow

app = Adw.Application(application_id="org.local.TestUI")
def on_activate(a):
    cfg = AppConfig()
    st = ClipboardStorage()
    mgr = ClipboardManager(st, cfg)
    mgr.record_text("first item", "gedit")
    mgr.record_text("second item", "code")
    win = ClipboardPopupWindow(
        application=a, storage=st, manager=mgr, config=cfg,
        on_pause_toggled=lambda p: None,
        on_config_changed=lambda c: None,
        on_apply_shortcut=lambda s: (True, f"Bound to {s}"),
        on_restore_shortcut=lambda: (True, "Restored"),
        check_extension_active=lambda: True,
    )
    win.show_popup()
    def step1():
        assert win.is_visible()
        row = win._list_box.get_row_at_index(0)
        assert row is not None
        win._activate_item(row.item)
        assert not win.is_visible()
        GLib.timeout_add(120, step2)
        return False
    def step2():
        win.show_popup(activation_token="tok-1")
        assert win.is_visible()
        assert win._list_box.get_row_at_index(0) is not None
        prefs = PreferencesWindow(
            parent=win, config=cfg,
            on_config_changed=lambda c: None,
            on_apply_shortcut=lambda s: (True, f"Bound to {s}"),
            on_restore_shortcut=lambda: (True, "Restored"),
            on_prune_now=lambda: 0,
        )
        prefs.present()
        def check_prefs():
            assert prefs.get_width() >= 600, f"Expected prefs width >= 600, got {prefs.get_width()}"
            assert prefs._shortcut_row.get_subtitle() == "Super+V", prefs._shortcut_row.get_subtitle()
            prefs._start_shortcut_capture(None)
            def after_cap():
                h = prefs._shortcut_row.get_height()
                assert h < 95, f"Shortcut row wrapped too tall: {h}px"
                assert prefs._capture_btn.get_label() == "Press keys…"
                # Simulate Esc cancelling capture
                handled = prefs._on_key_pressed(None, Gdk.KEY_Escape, 0, Gdk.ModifierType(0))
                assert handled is True
                assert prefs._capture_btn.get_label() == "Change…"
                assert prefs._shortcut_status_row.get_subtitle() == "Active"
                st.close()
                a.quit()
                return False
            GLib.timeout_add(100, after_cap)
            return False
        GLib.timeout_add(100, check_prefs)
        return False
    GLib.timeout_add(100, step1)

app.connect("activate", on_activate)
app.run([])
print("UI_LAYOUT_OK", flush=True)
"""
            script_path = Path(tmp) / "ui_test.py"
            script_path.write_text(script, encoding="utf-8")
            sock_path = runtime_dir / "bw.sock"
            cmd = (
                f"gtk4-broadwayd -u {sock_path} :18 >/dev/null 2>&1 & "
                "BW_PID=$!; "
                "sleep 0.3; "
                f"PYTHONPATH=/var/www/html/clipboard python3 {script_path}; "
                "RC=$?; "
                "kill $BW_PID 2>/dev/null || true; "
                "wait $BW_PID 2>/dev/null || true; "
                "exit $RC"
            )
            res = subprocess.run(
                ["dbus-run-session", "--", "bash", "-c", cmd],
                env=env,
                capture_output=True,
                text=True,
                timeout=15.0,
            )
            self.assertEqual(
                res.returncode,
                0,
                msg=f"UI layout test failed (rc={res.returncode})\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}",
            )
            self.assertIn("UI_LAYOUT_OK", res.stdout)
            self.assertNotIn("Failed to set text", res.stderr)


if __name__ == "__main__":
    unittest.main()
