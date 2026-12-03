"""Main entry point and Adw.Application lifecycle for Ubuntu Clipboard Manager."""

from __future__ import annotations

import argparse
import os
import signal
import sys

from gi.repository import Gio, GLib

from . import __app_id__, __app_name__, __version__
from .config import AppConfig
from .dbus_service import (
    call_daemon_method,
)
from .desktop_integration import (
    apply_gnome_shortcut,
    enable_gnome_extension,
    restore_gnome_shortcut,
)


def _create_app(start_hidden: bool) -> object:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw

    from .clipboard_backend import ClipboardManager
    from .dbus_service import ClipboardDBusService, is_extension_bridge_active
    from .desktop_integration import ensure_user_desktop_setup
    from .storage import ClipboardStorage
    from .tray import TrayIndicator
    from .ui.popup import ClipboardPopupWindow

    class ClipboardApp(Adw.Application):
        """Single-instance GTK4/Libadwaita background daemon and popup controller."""

        def __init__(self, start_hidden: bool = True) -> None:
            super().__init__(
                application_id=__app_id__,
                flags=Gio.ApplicationFlags.NON_UNIQUE,
            )
            self._start_hidden = start_hidden
            self._config = AppConfig.load()
            self._storage: ClipboardStorage | None = None
            self._manager: ClipboardManager | None = None
            self._popup: ClipboardPopupWindow | None = None
            self._dbus: ClipboardDBusService | None = None
            self._tray: TrayIndicator | None = None
            self._held = False

        def do_activate(self) -> None:
            if not self._held:
                self.hold()
                self._held = True
                self._initialize_services()

            if not self._start_hidden and self._popup is not None:
                self._popup.show_popup()
            self._start_hidden = False

        def _initialize_services(self) -> None:
            ensure_user_desktop_setup(self._config)

            self._storage = ClipboardStorage()
            self._storage.prune(
                max_unpinned=self._config.max_history_items,
                retention_days=self._config.retention_days,
            )
            self._manager = ClipboardManager(
                storage=self._storage,
                config=self._config,
                on_history_changed=self._on_history_changed,
            )
            self._popup = ClipboardPopupWindow(
                application=self,
                storage=self._storage,
                manager=self._manager,
                config=self._config,
                on_pause_toggled=self._set_paused,
                on_config_changed=self._on_config_changed,
                on_apply_shortcut=lambda b: apply_gnome_shortcut(b, self._config),
                on_restore_shortcut=lambda: restore_gnome_shortcut(self._config),
                check_extension_active=is_extension_bridge_active,
            )

            self._dbus = ClipboardDBusService(
                on_toggle=lambda token=None: GLib.idle_add(self._toggle_popup, token),
                on_show=lambda token=None: GLib.idle_add(self._show_popup, token),
                on_hide=lambda: GLib.idle_add(self._hide_popup),
                on_quit=lambda: GLib.idle_add(self.quit_app),
                on_set_paused=lambda p: GLib.idle_add(self._set_paused, p),
                get_paused=lambda: self._config.monitoring_paused,
                on_record_text=self._dbus_record_text,
                on_record_image=self._dbus_record_image,
            )
            self._dbus.start()
            self._manager.start_monitoring()

            self._tray = TrayIndicator(
                on_open=lambda token=None: GLib.idle_add(self._show_popup, token),
                on_toggle_pause=lambda: GLib.idle_add(
                    self._set_paused, not self._config.monitoring_paused
                ),
                on_open_prefs=lambda token=None: GLib.idle_add(self._open_prefs, token),
                on_clear_unpinned=lambda: GLib.idle_add(self._clear_unpinned),
                on_quit=lambda: GLib.idle_add(self.quit_app),
                is_paused=lambda: self._config.monitoring_paused,
            )
            if self._config.show_tray_icon:
                self._tray.start()

        def _dbus_record_text(self, text: str, source_app: str, mime_types: list[str]) -> None:
            def _run() -> bool:
                if self._manager is not None:
                    self._manager.record_text(text, source_app, mime_types)
                return False

            GLib.idle_add(_run)

        def _dbus_record_image(
            self, data: bytes, mime_type: str, source_app: str, mime_types: list[str]
        ) -> None:
            def _run() -> bool:
                if self._manager is not None:
                    self._manager.record_image(data, mime_type, source_app, mime_types)
                return False

            GLib.idle_add(_run)

        def _on_history_changed(self) -> None:
            if self._popup is not None and self._popup.is_visible():
                self._popup.refresh_list()

        def _toggle_popup(self, activation_token: str | None = None) -> bool:
            if self._popup is not None:
                self._popup.toggle_popup(activation_token=activation_token)
            return False

        def _show_popup(self, activation_token: str | None = None) -> bool:
            if self._popup is not None:
                self._popup.show_popup(activation_token=activation_token)
            return False

        def _hide_popup(self) -> bool:
            if self._popup is not None:
                self._popup.hide_popup()
            return False

        def _open_prefs(self, activation_token: str | None = None) -> bool:
            if self._popup is not None:
                self._popup.show_popup(activation_token=activation_token)
                self._popup._on_prefs_clicked(None)
            return False

        def _clear_unpinned(self) -> bool:
            if self._storage is not None:
                self._storage.clear_history(keep_pinned=True)
                if self._popup is not None:
                    self._popup.refresh_list()
            return False

        def _set_paused(self, paused: bool) -> bool:
            self._config.monitoring_paused = bool(paused)
            self._config.save()
            if self._dbus is not None:
                self._dbus.emit_state_changed(self._config.monitoring_paused)
            if self._tray is not None:
                self._tray.notify_state_changed()
            if self._popup is not None and self._popup.is_visible():
                self._popup._sync_pause_state_ui()
            return False

        def _on_config_changed(self, new_cfg: AppConfig) -> None:
            self._config = new_cfg
            if self._tray is not None:
                if new_cfg.show_tray_icon:
                    self._tray.start()
                else:
                    self._tray.stop()

        def quit_app(self) -> bool:
            if self._manager is not None:
                self._manager.stop_monitoring()
            if self._tray is not None:
                self._tray.stop()
            if self._dbus is not None:
                self._dbus.stop()
            if self._storage is not None:
                self._storage.close()
            if self._held:
                self.release()
                self._held = False
            self.quit()
            return False

    return ClipboardApp(start_hidden=start_hidden)


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="ubuntu-clipboard-manager",
        description=__app_name__,
    )
    parser.add_argument("--daemon", action="store_true", help="Run background daemon")
    parser.add_argument("--toggle", action="store_true", help="Toggle clipboard popup")
    parser.add_argument("--show", action="store_true", help="Show clipboard popup")
    parser.add_argument("--hide", action="store_true", help="Hide clipboard popup")
    parser.add_argument("--quit", action="store_true", help="Quit background daemon")
    parser.add_argument("--setup-user", action="store_true", help="Configure GNOME shortcut and extension")
    parser.add_argument("--restore-shortcut", action="store_true", help="Restore default GNOME Super+V shortcut")
    parser.add_argument("--version", action="store_true", help="Print version and exit")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv if argv is not None else sys.argv[1:])

    if args.version:
        print(f"{__app_name__} {__version__}")
        return 0

    if args.setup_user:
        cfg = AppConfig.load()
        ok_sc, msg_sc = apply_gnome_shortcut(cfg.shortcut_binding or "<Super>v", cfg)
        ok_ext, msg_ext = enable_gnome_extension()
        cfg.desktop_initialized = True
        cfg.save()
        print(f"Shortcut: {ok_sc} - {msg_sc}")
        print(f"Extension: {ok_ext} - {msg_ext}")
        return 0

    if args.restore_shortcut:
        cfg = AppConfig.load()
        ok, msg = restore_gnome_shortcut(cfg)
        print(f"Restore: {ok} - {msg}")
        return 0

    if args.quit:
        call_daemon_method("Quit")
        return 0

    if args.hide:
        call_daemon_method("Hide")
        return 0

    token = os.environ.get("XDG_ACTIVATION_TOKEN") or None

    if args.toggle:
        if call_daemon_method("Toggle", activation_token=token):
            return 0
        # Daemon not running yet: start it with popup visible
        start_hidden = False
    elif args.show:
        if call_daemon_method("Show", activation_token=token):
            return 0
        start_hidden = False
    elif args.daemon:
        if call_daemon_method("Ping"):
            return 0  # Already running
        start_hidden = True
    else:
        # Launched from app launcher: if daemon already runs, show popup; otherwise start & show
        if call_daemon_method("Show", activation_token=token):
            return 0
        start_hidden = False

    GLib.set_prgname("ubuntu-clipboard-manager")
    GLib.set_application_name(__app_name__)

    app = _create_app(start_hidden=start_hidden)
    signal.signal(signal.SIGINT, lambda *_a: GLib.idle_add(app.quit_app))
    signal.signal(signal.SIGTERM, lambda *_a: GLib.idle_add(app.quit_app))
    return app.run([])


if __name__ == "__main__":
    raise SystemExit(main())
