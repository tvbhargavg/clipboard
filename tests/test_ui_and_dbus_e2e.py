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
bus.call_sync(DBUS_BUS_NAME, DBUS_OBJECT_PATH, DBUS_INTERFACE, "Toggle", None, None, Gio.DBusCallFlags.NONE, 2000, None)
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


if __name__ == "__main__":
    unittest.main()
