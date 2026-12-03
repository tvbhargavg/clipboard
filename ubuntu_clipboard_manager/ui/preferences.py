"""Preferences window for Ubuntu Clipboard Manager."""

from __future__ import annotations

from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, Gtk

from ..config import AppConfig


def _keyval_to_accel(keyval: int, state: Gdk.ModifierType) -> str | None:
    """Convert a GTK key press event to a GNOME gsettings accelerator string."""
    # Ignore bare modifier keys
    if keyval in (
        Gdk.KEY_Super_L,
        Gdk.KEY_Super_R,
        Gdk.KEY_Control_L,
        Gdk.KEY_Control_R,
        Gdk.KEY_Alt_L,
        Gdk.KEY_Alt_R,
        Gdk.KEY_Shift_L,
        Gdk.KEY_Shift_R,
        Gdk.KEY_Meta_L,
        Gdk.KEY_Meta_R,
        Gdk.KEY_ISO_Level3_Shift,
    ):
        return None

    mods = state & Gtk.accelerator_get_default_mod_mask()
    if not mods:
        return None
    name = Gtk.accelerator_name(keyval, mods)
    return name or None


def _format_shortcut_label(binding: str) -> str:
    """Format a GTK/GNOME accelerator string into a clean human-readable label."""
    ok, keyval, mods = Gtk.accelerator_parse(binding)
    if ok and keyval:
        label = Gtk.accelerator_get_label(keyval, mods)
        if label:
            return label
    return binding


class PreferencesWindow(Adw.PreferencesWindow):
    """Settings dialog for storage, appearance, shortcut, and privacy."""

    def __init__(
        self,
        parent: Gtk.Window,
        config: AppConfig,
        on_config_changed: Callable[[AppConfig], None],
        on_apply_shortcut: Callable[[str], tuple[bool, str]],
        on_restore_shortcut: Callable[[], tuple[bool, str]],
        on_prune_now: Callable[[], int],
    ) -> None:
        super().__init__(transient_for=parent, modal=True)
        self.set_title("Clipboard Preferences")
        self.set_default_size(620, 560)
        self.set_size_request(500, 440)
        self.set_search_enabled(False)

        self._config = config
        self._on_config_changed = on_config_changed
        self._on_apply_shortcut = on_apply_shortcut
        self._on_restore_shortcut = on_restore_shortcut
        self._on_prune_now = on_prune_now
        self._capturing_shortcut = False

        # --- General & Appearance Page ---
        general_page = Adw.PreferencesPage(
            title="General", icon_name="preferences-system-symbolic"
        )

        ui_group = Adw.PreferencesGroup(title="Popup and Appearance")

        self._theme_row = Adw.ComboRow(title="Theme")
        self._theme_row.set_subtitle("Follow Ubuntu style or force light/dark mode")
        theme_model = Gtk.StringList.new(["System", "Light", "Dark"])
        self._theme_row.set_model(theme_model)
        theme_idx = {"system": 0, "light": 1, "dark": 2}.get(config.theme_mode, 0)
        self._theme_row.set_selected(theme_idx)
        self._theme_row.connect("notify::selected", self._on_theme_changed)
        ui_group.add(self._theme_row)

        self._focus_close_row = Adw.SwitchRow(
            title="Close popup when clicking outside",
            subtitle="Mimics Windows 11 Win+V auto-dismiss behavior",
        )
        self._focus_close_row.set_active(config.close_on_focus_loss)
        self._focus_close_row.connect("notify::active", self._on_focus_close_changed)
        ui_group.add(self._focus_close_row)

        self._tray_row = Adw.SwitchRow(
            title="Show top-bar indicator menu",
            subtitle="Provides pause, preferences, and quit controls",
        )
        self._tray_row.set_active(config.show_tray_icon)
        self._tray_row.connect("notify::active", self._on_tray_changed)
        ui_group.add(self._tray_row)

        general_page.add(ui_group)

        # Shortcut group
        shortcut_group = Adw.PreferencesGroup(
            title="Keyboard Shortcut",
            description="Configured via GNOME custom keybindings",
        )
        self._shortcut_row = Adw.ActionRow(
            title="Open Clipboard Popup",
            subtitle=_format_shortcut_label(config.shortcut_binding),
        )
        self._shortcut_row.set_use_markup(False)
        self._shortcut_row.set_title_lines(1)
        self._shortcut_row.set_subtitle_lines(1)

        self._capture_btn = Gtk.Button(label="Change…")
        self._capture_btn.set_valign(Gtk.Align.CENTER)
        self._capture_btn.set_tooltip_text("Click and press a new keyboard shortcut")
        self._capture_btn.connect("clicked", self._start_shortcut_capture)
        self._shortcut_row.add_suffix(self._capture_btn)
        shortcut_group.add(self._shortcut_row)

        reset_row = Adw.ActionRow(
            title="Reset to Default",
            subtitle="Restore Super+V shortcut",
        )
        reset_row.set_use_markup(False)
        reset_row.set_title_lines(1)
        reset_btn = Gtk.Button(label="Default (Super+V)")
        reset_btn.set_valign(Gtk.Align.CENTER)
        reset_btn.connect("clicked", self._reset_shortcut_default)
        reset_row.add_suffix(reset_btn)
        shortcut_group.add(reset_row)

        self._shortcut_status_row = Adw.ActionRow(
            title="GNOME Shortcut Status",
            subtitle="Active",
        )
        self._shortcut_status_row.set_use_markup(False)
        shortcut_group.add(self._shortcut_status_row)
        general_page.add(shortcut_group)

        self.add(general_page)

        # --- History & Privacy Page ---
        privacy_page = Adw.PreferencesPage(
            title="History & Privacy", icon_name="security-high-symbolic"
        )

        storage_group = Adw.PreferencesGroup(
            title="Local Retention",
            description="Pinned items are never automatically deleted.",
        )

        self._limit_row = Adw.SpinRow.new_with_range(10, 2000, 10)
        self._limit_row.set_title("Maximum unpinned items")
        self._limit_row.set_value(config.max_history_items)
        self._limit_row.connect("notify::value", self._on_limit_changed)
        storage_group.add(self._limit_row)

        self._days_row = Adw.SpinRow.new_with_range(0, 365, 1)
        self._days_row.set_title("Auto-delete unpinned items after (days)")
        self._days_row.set_subtitle("Set to 0 to keep unpinned items indefinitely")
        self._days_row.set_value(config.retention_days)
        self._days_row.connect("notify::value", self._on_days_changed)
        storage_group.add(self._days_row)

        prune_row = Adw.ActionRow(
            title="Run cleanup now",
            subtitle="Enforce item count and age limits immediately",
        )
        prune_btn = Gtk.Button(label="Clean Up")
        prune_btn.set_valign(Gtk.Align.CENTER)
        prune_btn.connect("clicked", self._on_prune_clicked)
        prune_row.add_suffix(prune_btn)
        storage_group.add(prune_row)
        privacy_page.add(storage_group)

        exclusions_group = Adw.PreferencesGroup(
            title="Excluded Applications",
            description="Comma-separated window classes or app IDs ignored during copy (password managers are excluded by default).",
        )
        self._excluded_entry = Adw.EntryRow(title="Excluded WM_CLASS / App IDs")
        self._excluded_entry.set_text(", ".join(config.excluded_apps))
        self._excluded_entry.connect("apply", self._on_excluded_apply)
        self._excluded_entry.set_show_apply_button(True)
        exclusions_group.add(self._excluded_entry)
        privacy_page.add(exclusions_group)

        self.add(privacy_page)

        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        key_ctrl.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key_ctrl)

    def _save_and_notify(self) -> None:
        self._config.save()
        self._on_config_changed(self._config)

    def _on_theme_changed(self, row: Adw.ComboRow, _pspec: object) -> None:
        idx = row.get_selected()
        self._config.theme_mode = ("system", "light", "dark")[idx] if idx < 3 else "system"
        self._save_and_notify()

    def _on_focus_close_changed(self, row: Adw.SwitchRow, _pspec: object) -> None:
        self._config.close_on_focus_loss = row.get_active()
        self._save_and_notify()

    def _on_tray_changed(self, row: Adw.SwitchRow, _pspec: object) -> None:
        self._config.show_tray_icon = row.get_active()
        self._save_and_notify()

    def _on_limit_changed(self, row: Adw.SpinRow, _pspec: object) -> None:
        self._config.max_history_items = int(row.get_value())
        self._save_and_notify()

    def _on_days_changed(self, row: Adw.SpinRow, _pspec: object) -> None:
        self._config.retention_days = int(row.get_value())
        self._save_and_notify()

    def _on_prune_clicked(self, btn: Gtk.Button) -> None:
        removed = self._on_prune_now()
        btn.set_label(f"Removed {removed}" if removed else "Up to date")

    def _on_excluded_apply(self, row: Adw.EntryRow) -> None:
        items = [part.strip().lower() for part in row.get_text().split(",") if part.strip()]
        self._config.excluded_apps = items
        self._save_and_notify()

    def _start_shortcut_capture(self, _btn: Gtk.Button | None) -> None:
        self._capturing_shortcut = True
        self._capture_btn.set_label("Press keys…")
        self._shortcut_status_row.set_subtitle("Waiting for shortcut key press… (Esc to cancel)")

    def _reset_shortcut_default(self, _btn: Gtk.Button | None) -> None:
        self._capturing_shortcut = False
        self._capture_btn.set_label("Change…")
        ok, msg = self._on_apply_shortcut("<Super>v")
        if ok:
            self._config.shortcut_binding = "<Super>v"
            self._save_and_notify()
            self._shortcut_row.set_subtitle(_format_shortcut_label("<Super>v"))
        self._shortcut_status_row.set_subtitle(msg)

    def _on_key_pressed(
        self,
        _ctrl: Gtk.EventControllerKey,
        keyval: int,
        _keycode: int,
        state: Gdk.ModifierType,
    ) -> bool:
        if not self._capturing_shortcut:
            return False

        if keyval == Gdk.KEY_Escape:
            self._capturing_shortcut = False
            self._capture_btn.set_label("Change…")
            self._shortcut_status_row.set_subtitle("Active")
            return True

        accel = _keyval_to_accel(keyval, state)
        if not accel:
            return True

        self._capturing_shortcut = False
        self._capture_btn.set_label("Change…")
        ok, msg = self._on_apply_shortcut(accel)
        if ok:
            self._config.shortcut_binding = accel
            self._save_and_notify()
            self._shortcut_row.set_subtitle(_format_shortcut_label(accel))
        self._shortcut_status_row.set_subtitle(msg)
        return True
