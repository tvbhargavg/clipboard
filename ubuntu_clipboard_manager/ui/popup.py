"""Windows 11-inspired compact clipboard history popup window."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, GLib, Gtk

from ..clipboard_backend import ClipboardManager
from ..config import AppConfig
from ..dbus_service import activate_popup_via_extension
from ..models import ClipboardItem, ContentType
from ..storage import ClipboardStorage
from .card import ClipboardCardRow
from .preferences import PreferencesWindow


def load_css() -> None:
    """Load bundled CSS styling onto the default GDK display."""
    display = Gdk.Display.get_default()
    if display is None:
        return
    css_path = Path(__file__).with_name("style.css")
    if not css_path.exists():
        return
    provider = Gtk.CssProvider()
    provider.load_from_path(str(css_path))
    Gtk.StyleContext.add_provider_for_display(
        display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )


def apply_theme(theme_mode: str) -> None:
    """Apply system, light, or dark theme via Libadwaita StyleManager."""
    manager = Adw.StyleManager.get_default()
    scheme = {
        "light": Adw.ColorScheme.FORCE_LIGHT,
        "dark": Adw.ColorScheme.FORCE_DARK,
    }.get(theme_mode, Adw.ColorScheme.DEFAULT)
    manager.set_color_scheme(scheme)


class ClipboardPopupWindow(Adw.ApplicationWindow):
    """Compact, keyboard-friendly clipboard popup window."""

    def __init__(
        self,
        application: Adw.Application,
        storage: ClipboardStorage,
        manager: ClipboardManager,
        config: AppConfig,
        on_pause_toggled: Callable[[bool], None],
        on_config_changed: Callable[[AppConfig], None],
        on_apply_shortcut: Callable[[str], tuple[bool, str]],
        on_restore_shortcut: Callable[[], tuple[bool, str]],
        check_extension_active: Callable[[], bool],
    ) -> None:
        super().__init__(application=application)
        self.storage = storage
        self.manager = manager
        self.config = config
        self._on_pause_toggled = on_pause_toggled
        self._on_config_changed = on_config_changed
        self._on_apply_shortcut = on_apply_shortcut
        self._on_restore_shortcut = on_restore_shortcut
        self._check_extension_active = check_extension_active

        self._active_filter: str = "all"  # "all", "pinned", "image", "url"
        self._dialog_open: bool = False
        self._search_timer_id: int = 0
        self._last_copied_flash_id: int = 0
        self._last_show_monotonic: float = 0.0
        self._activate_retry_id: int = 0
        self._suppress_search_change: bool = False
        self._prefs_win: PreferencesWindow | None = None

        self.set_title("Clipboard")
        self.set_default_size(396, 540)
        self.set_size_request(360, 420)
        self.set_resizable(False)
        self.set_decorated(False)
        self.set_hide_on_close(True)
        self.add_css_class("clipboard-popup")

        load_css()
        apply_theme(config.theme_mode)

        self._build_ui()
        self._connect_signals()
        self.refresh_list()

    def _build_ui(self) -> None:
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        root.add_css_class("popup-shell")

        # --- Top header inside WindowHandle for dragging ---
        handle = Gtk.WindowHandle()
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        header.add_css_class("popup-header")

        title_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        title_col.set_hexpand(True)

        title_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        icon = Gtk.Image.new_from_icon_name("edit-paste-symbolic")
        title_row.append(icon)

        title_lbl = Gtk.Label(label="Clipboard")
        title_lbl.add_css_class("popup-title")
        title_lbl.set_xalign(0.0)
        title_row.append(title_lbl)
        title_col.append(title_row)

        self._count_lbl = Gtk.Label(label="0 items")
        self._count_lbl.add_css_class("popup-subtitle")
        self._count_lbl.set_xalign(0.0)
        title_col.append(self._count_lbl)

        header.append(title_col)

        self._pause_btn = Gtk.Button()
        self._pause_btn.add_css_class("flat")
        self._pause_btn.add_css_class("header-icon-btn")
        self._pause_btn.connect("clicked", self._on_pause_btn_clicked)
        header.append(self._pause_btn)

        clear_btn = Gtk.Button.new_from_icon_name("edit-clear-all-symbolic")
        clear_btn.add_css_class("flat")
        clear_btn.add_css_class("header-icon-btn")
        clear_btn.set_tooltip_text("Clear clipboard history")
        clear_btn.connect("clicked", self._on_clear_clicked)
        header.append(clear_btn)

        prefs_btn = Gtk.Button.new_from_icon_name("preferences-system-symbolic")
        prefs_btn.add_css_class("flat")
        prefs_btn.add_css_class("header-icon-btn")
        prefs_btn.set_tooltip_text("Preferences")
        prefs_btn.connect("clicked", self._on_prefs_clicked)
        header.append(prefs_btn)

        close_btn = Gtk.Button.new_from_icon_name("window-close-symbolic")
        close_btn.add_css_class("flat")
        close_btn.add_css_class("header-icon-btn")
        close_btn.set_tooltip_text("Close (Esc)")
        close_btn.connect("clicked", lambda _b: self.hide_popup())
        header.append(close_btn)

        handle.set_child(header)
        root.append(handle)

        # --- Search Entry ---
        self._search_entry = Gtk.SearchEntry()
        self._search_entry.set_placeholder_text("Search clipboard history…")
        self._search_entry.add_css_class("search-box")
        self._search_entry.set_hexpand(True)
        root.append(self._search_entry)

        # --- Compact filter pills ---
        filter_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        filter_box.add_css_class("filter-strip")

        self._filter_buttons: dict[str, Gtk.ToggleButton] = {}
        first_btn: Gtk.ToggleButton | None = None
        for key, label in (("all", "All"), ("pinned", "Pinned"), ("image", "Images"), ("url", "Links")):
            btn = Gtk.ToggleButton(label=label)
            btn.add_css_class("flat")
            btn.add_css_class("filter-pill")
            if first_btn is None:
                first_btn = btn
                btn.set_active(True)
            else:
                btn.set_group(first_btn)
            btn.connect("toggled", self._on_filter_toggled, key)
            filter_box.append(btn)
            self._filter_buttons[key] = btn
        root.append(filter_box)

        # --- Status Banner (Paused / Wayland re-login hint) ---
        self._status_banner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._status_banner.add_css_class("status-banner")
        self._status_banner.set_visible(False)
        self._status_label = Gtk.Label()
        self._status_label.set_xalign(0.0)
        self._status_label.set_hexpand(True)
        self._status_label.set_wrap(True)
        self._status_banner.append(self._status_label)
        self._status_action_btn = Gtk.Button(label="Resume")
        self._status_action_btn.add_css_class("flat")
        self._status_action_btn.connect("clicked", self._on_banner_action)
        self._status_banner.append(self._status_action_btn)
        root.append(self._status_banner)

        # --- Scrollable Card List / Empty State Stack ---
        self._stack = Gtk.Stack()
        self._stack.set_vexpand(True)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_vexpand(True)

        self._list_box = Gtk.ListBox()
        self._list_box.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self._list_box.set_activate_on_single_click(True)
        self._list_box.add_css_class("card-list")
        scrolled.set_child(self._list_box)
        self._stack.add_named(scrolled, "list")

        empty_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        empty_box.set_valign(Gtk.Align.CENTER)
        empty_box.set_halign(Gtk.Align.CENTER)
        empty_box.add_css_class("empty-state-box")
        empty_icon = Gtk.Image.new_from_icon_name("edit-copy-symbolic")
        empty_icon.set_pixel_size(40)
        empty_box.append(empty_icon)
        self._empty_title = Gtk.Label(label="Clipboard is empty")
        self._empty_title.add_css_class("title-4")
        empty_box.append(self._empty_title)
        self._empty_sub = Gtk.Label(label="Copy text, links, code, or images to see them here.")
        self._empty_sub.set_wrap(True)
        self._empty_sub.set_justify(Gtk.Justification.CENTER)
        empty_box.append(self._empty_sub)
        self._stack.add_named(empty_box, "empty")

        root.append(self._stack)

        # --- Footer ---
        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        footer.add_css_class("popup-footer")
        self._footer_hint = Gtk.Label(label="Enter: Copy · Ctrl+P: Pin · Del: Remove · Esc: Close")
        self._footer_hint.set_hexpand(True)
        self._footer_hint.set_xalign(0.0)
        footer.append(self._footer_hint)
        root.append(footer)

        self.set_content(root)
        self._sync_pause_state_ui()

    def _connect_signals(self) -> None:
        self._search_entry.connect("search-changed", self._on_search_changed)
        self._search_entry.connect("activate", self._on_search_activate)
        self._list_box.connect("row-activated", self._on_row_activated)
        self.connect("notify::is-active", self._on_is_active_changed)

        key_ctrl = Gtk.EventControllerKey()
        key_ctrl.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        key_ctrl.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key_ctrl)

    def show_popup(self, activation_token: str | None = None) -> None:
        """Present popup, focus search, and capture current clipboard if needed."""
        self._last_show_monotonic = time.monotonic()
        if self._activate_retry_id:
            GLib.source_remove(self._activate_retry_id)
            self._activate_retry_id = 0

        self.manager.capture_from_gdk_clipboard()
        self._sync_pause_state_ui()
        self.refresh_list()
        self.set_default_size(396, 540)
        if activation_token:
            self.set_startup_id(activation_token)
        self.set_visible(True)
        self.present()
        activate_popup_via_extension()
        self._activate_retry_id = GLib.timeout_add(60, self._ensure_popup_activated)
        self._search_entry.grab_focus()
        first_row = self._list_box.get_row_at_index(0)
        if first_row is not None:
            self._list_box.select_row(first_row)

    def _ensure_popup_activated(self) -> bool:
        self._activate_retry_id = 0
        if self.is_visible() and not self.is_active():
            activate_popup_via_extension()
        return False

    def hide_popup(self) -> None:
        if self._activate_retry_id:
            GLib.source_remove(self._activate_retry_id)
            self._activate_retry_id = 0
        if self._search_timer_id:
            GLib.source_remove(self._search_timer_id)
            self._search_timer_id = 0
        if self._search_entry.get_text():
            self._suppress_search_change = True
            self._search_entry.set_text("")
            self._suppress_search_change = False
        self.set_visible(False)

    def toggle_popup(self, activation_token: str | None = None) -> None:
        if self.is_visible():
            session = os.environ.get("XDG_SESSION_TYPE", "").lower()
            if (
                session == "wayland"
                and not self.is_active()
                and (time.monotonic() - self._last_show_monotonic) > 0.3
            ):
                self.show_popup(activation_token=activation_token)
            else:
                self.hide_popup()
        else:
            self.show_popup(activation_token=activation_token)

    def _sync_pause_state_ui(self) -> None:
        paused = self.config.monitoring_paused
        if paused:
            self._pause_btn.set_icon_name("media-playback-start-symbolic")
            self._pause_btn.set_tooltip_text("Resume clipboard monitoring")
            self._status_label.set_text("Clipboard monitoring is paused.")
            self._status_action_btn.set_visible(True)
            self._status_banner.set_visible(True)
            return

        # Check if on GNOME Wayland without active extension bridge
        session = os.environ.get("XDG_SESSION_TYPE", "").lower()
        desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
        if session == "wayland" and "gnome" in desktop and not self._check_extension_active():
            self._pause_btn.set_icon_name("media-playback-pause-symbolic")
            self._pause_btn.set_tooltip_text("Pause clipboard monitoring")
            self._status_label.set_text(
                "Log out and back in once to activate background Wayland capture."
            )
            self._status_action_btn.set_visible(False)
            self._status_banner.set_visible(True)
            return

        self._pause_btn.set_icon_name("media-playback-pause-symbolic")
        self._pause_btn.set_tooltip_text("Pause clipboard monitoring")
        self._status_banner.set_visible(False)

    def refresh_list(self) -> None:
        """Reload filtered items from SQLite and rebuild cards."""
        child = self._list_box.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._list_box.remove(child)
            child = nxt

        query = self._search_entry.get_text()
        pinned_only = self._active_filter == "pinned"
        ctype = {
            "image": ContentType.IMAGE,
            "url": ContentType.URL,
        }.get(self._active_filter)

        items = self.storage.list_items(
            search_query=query,
            content_type=ctype,
            pinned_only=pinned_only,
            limit=self.config.max_history_items,
        )

        total, pinned = self.storage.count_items()
        self._count_lbl.set_text(
            f"{total} item{'s' if total != 1 else ''}"
            + (f" · {pinned} pinned" if pinned else "")
        )

        if not items:
            if query.strip() or self._active_filter != "all":
                self._empty_title.set_text("No matching items")
                self._empty_sub.set_text("Try a different search term or filter.")
            else:
                self._empty_title.set_text("Clipboard is empty")
                self._empty_sub.set_text("Copy text, links, code, or images to see them here.")
            self._stack.set_visible_child_name("empty")
            return

        self._stack.set_visible_child_name("list")
        for idx, item in enumerate(items, start=1):
            row = ClipboardCardRow(
                item=item,
                index_hint=idx if idx <= 9 else None,
                on_pin_toggle=self._handle_pin_toggle,
                on_delete=self._handle_delete_item,
            )
            self._list_box.append(row)

        first = self._list_box.get_row_at_index(0)
        if first is not None:
            self._list_box.select_row(first)

    def _on_search_changed(self, _entry: Gtk.SearchEntry) -> None:
        if self._suppress_search_change:
            return
        if self._search_timer_id:
            GLib.source_remove(self._search_timer_id)
        self._search_timer_id = GLib.timeout_add(90, self._run_debounced_search)

    def _run_debounced_search(self) -> bool:
        self._search_timer_id = 0
        self.refresh_list()
        return False

    def _on_search_activate(self, _entry: Gtk.SearchEntry) -> None:
        row = self._list_box.get_selected_row() or self._list_box.get_row_at_index(0)
        if isinstance(row, ClipboardCardRow):
            self._activate_item(row.item)

    def _on_filter_toggled(self, btn: Gtk.ToggleButton, key: str) -> None:
        if btn.get_active():
            self._active_filter = key
            self.refresh_list()

    def _on_row_activated(self, _lb: Gtk.ListBox, row: Gtk.ListBoxRow) -> None:
        if isinstance(row, ClipboardCardRow):
            self._activate_item(row.item)

    def _activate_item(self, item: ClipboardItem) -> None:
        self.manager.copy_item_to_clipboard(item)
        self._footer_hint.set_text("Copied to clipboard!")
        if self._last_copied_flash_id:
            GLib.source_remove(self._last_copied_flash_id)
        self._last_copied_flash_id = GLib.timeout_add(
            1400, self._reset_footer_hint
        )
        self.hide_popup()

    def _reset_footer_hint(self) -> bool:
        self._last_copied_flash_id = 0
        self._footer_hint.set_text("Enter: Copy · Ctrl+P: Pin · Del: Remove · Esc: Close")
        return False

    def _handle_pin_toggle(self, item_id: int) -> None:
        self.storage.toggle_pinned(item_id)
        self.refresh_list()

    def _handle_delete_item(self, item_id: int) -> None:
        self.storage.delete_item(item_id)
        self.refresh_list()

    def _on_pause_btn_clicked(self, _btn: Gtk.Button) -> None:
        new_paused = not self.config.monitoring_paused
        self._on_pause_toggled(new_paused)
        self._sync_pause_state_ui()

    def _on_banner_action(self, _btn: Gtk.Button) -> None:
        self._on_pause_toggled(False)
        self._sync_pause_state_ui()

    def _on_clear_clicked(self, _btn: Gtk.Button) -> None:
        self._dialog_open = True
        dialog = Adw.AlertDialog(
            heading="Clear Clipboard History?",
            body="Choose whether to keep pinned items or delete everything.",
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("clear_unpinned", "Keep Pinned")
        dialog.add_response("clear_all", "Clear All")
        dialog.set_response_appearance("clear_all", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("clear_unpinned")
        dialog.set_close_response("cancel")
        dialog.connect("response", self._on_clear_dialog_response)
        dialog.present(self)

    def _on_clear_dialog_response(self, _dialog: Adw.AlertDialog, response: str) -> None:
        self._dialog_open = False
        if response == "clear_unpinned":
            self.storage.clear_history(keep_pinned=True)
            self.refresh_list()
        elif response == "clear_all":
            self.storage.clear_history(keep_pinned=False)
            self.refresh_list()

    def _on_prefs_clicked(self, _btn: Gtk.Button | None) -> None:
        if self._prefs_win is not None:
            self._prefs_win.present()
            return
        self._dialog_open = True
        win = PreferencesWindow(
            parent=self,
            config=self.config,
            on_config_changed=self._handle_prefs_updated,
            on_apply_shortcut=self._on_apply_shortcut,
            on_restore_shortcut=self._on_restore_shortcut,
            on_prune_now=lambda: self.storage.prune(
                self.config.max_history_items, self.config.retention_days
            ),
        )
        self._prefs_win = win
        win.connect("close-request", self._on_prefs_closed)
        win.present()

    def _on_prefs_closed(self, _win: Gtk.Window) -> bool:
        self._prefs_win = None
        self._dialog_open = False
        self.refresh_list()
        return False

    def _handle_prefs_updated(self, new_cfg: AppConfig) -> None:
        apply_theme(new_cfg.theme_mode)
        self._on_config_changed(new_cfg)

    def _on_is_active_changed(self, _win: Gtk.Window, _pspec: object) -> None:
        if (time.monotonic() - self._last_show_monotonic) < 0.25:
            return
        if (
            self.config.close_on_focus_loss
            and not self._dialog_open
            and not self.is_active()
            and self.is_visible()
        ):
            self.hide_popup()

    def _move_selection(self, delta: int) -> None:
        selected = self._list_box.get_selected_row()
        idx = selected.get_index() if selected is not None else -1
        target_idx = max(0, idx + delta)
        target = self._list_box.get_row_at_index(target_idx)
        if target is not None:
            self._list_box.select_row(target)
            target.grab_focus()

    def _on_key_pressed(
        self,
        _ctrl: Gtk.EventControllerKey,
        keyval: int,
        _keycode: int,
        state: Gdk.ModifierType,
    ) -> bool:
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        alt = bool(state & Gdk.ModifierType.ALT_MASK)

        if keyval == Gdk.KEY_Escape:
            if self._search_entry.get_text():
                self._search_entry.set_text("")
                self._search_entry.grab_focus()
            else:
                self.hide_popup()
            return True

        if ctrl and keyval in (Gdk.KEY_f, Gdk.KEY_F):
            self._search_entry.grab_focus()
            return True

        if keyval == Gdk.KEY_Down:
            self._move_selection(1)
            return True

        if keyval == Gdk.KEY_Up:
            self._move_selection(-1)
            return True

        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            row = self._list_box.get_selected_row()
            if isinstance(row, ClipboardCardRow):
                self._activate_item(row.item)
                return True

        if keyval == Gdk.KEY_Delete and not self._search_entry.has_focus():
            row = self._list_box.get_selected_row()
            if isinstance(row, ClipboardCardRow):
                self._handle_delete_item(row.item.id)
                return True

        if ctrl and keyval in (Gdk.KEY_p, Gdk.KEY_P):
            row = self._list_box.get_selected_row()
            if isinstance(row, ClipboardCardRow):
                self._handle_pin_toggle(row.item.id)
                return True

        if alt and Gdk.KEY_1 <= keyval <= Gdk.KEY_9:
            idx = keyval - Gdk.KEY_1
            row = self._list_box.get_row_at_index(idx)
            if isinstance(row, ClipboardCardRow):
                self._activate_item(row.item)
                return True

        return False
