"""Individual clipboard history card widget."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gtk, Pango

from ..models import ClipboardItem, ContentType


def format_relative_time(ts: float) -> str:
    """Return a concise human-readable relative timestamp."""
    delta = max(0, int(time.time() - ts))
    if delta < 45:
        return "Just now"
    if delta < 3600:
        return f"{delta // 60}m ago"
    if delta < 86400:
        return f"{delta // 3600}h ago"
    days = delta // 86400
    if days == 1:
        return "Yesterday"
    if days < 30:
        return f"{days}d ago"
    return time.strftime("%b %d", time.localtime(ts))


def format_bytes(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes / (1024 * 1024):.1f} MB"


class ClipboardCardRow(Gtk.ListBoxRow):
    """ListBoxRow rendering a Windows 11-style clipboard card."""

    def __init__(
        self,
        item: ClipboardItem,
        index_hint: int | None,
        on_pin_toggle: Callable[[int], None],
        on_delete: Callable[[int], None],
    ) -> None:
        super().__init__()
        self.item = item
        self.set_activatable(True)
        self.set_selectable(True)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        card.add_css_class("clip-card")
        if item.is_pinned:
            card.add_css_class("clip-card-pinned")

        # Top row: content preview on left, pin & delete buttons on right
        top_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        top_row.set_valign(Gtk.Align.START)

        content_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        content_box.set_hexpand(True)
        self._build_preview(content_box, item)
        top_row.append(content_box)

        actions_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        actions_box.set_valign(Gtk.Align.START)

        pin_btn = Gtk.Button.new_from_icon_name("view-pin-symbolic")
        pin_btn.add_css_class("flat")
        pin_btn.add_css_class("card-action-btn")
        if item.is_pinned:
            pin_btn.add_css_class("card-pin-active")
            pin_btn.set_tooltip_text("Unpin item (Ctrl+P)")
        else:
            pin_btn.set_tooltip_text("Pin item (Ctrl+P)")
        pin_btn.connect("clicked", lambda _btn: on_pin_toggle(item.id))
        actions_box.append(pin_btn)

        del_btn = Gtk.Button.new_from_icon_name("edit-delete-symbolic")
        del_btn.add_css_class("flat")
        del_btn.add_css_class("card-action-btn")
        del_btn.set_tooltip_text("Delete item (Delete)")
        del_btn.connect("clicked", lambda _btn: on_delete(item.id))
        actions_box.append(del_btn)

        top_row.append(actions_box)
        card.append(top_row)

        # Bottom metadata bar
        meta_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)

        badge_text = {
            ContentType.URL: "Link",
            ContentType.CODE: "Code",
            ContentType.IMAGE: "Image",
            ContentType.TEXT: "Text",
        }[item.content_type]
        badge = Gtk.Label(label=badge_text)
        badge.add_css_class("clip-badge")
        if item.content_type == ContentType.URL:
            badge.add_css_class("clip-badge-url")
        meta_row.append(badge)

        if item.is_pinned:
            pin_badge = Gtk.Label(label="Pinned")
            pin_badge.add_css_class("clip-badge")
            meta_row.append(pin_badge)

        meta_parts = [format_relative_time(item.last_used_at)]
        if item.source_app:
            meta_parts.append(item.source_app)
        if item.content_type == ContentType.IMAGE:
            meta_parts.append(f"{item.image_width}×{item.image_height}")
            meta_parts.append(format_bytes(item.byte_size))
        elif item.text_content:
            char_len = len(item.text_content)
            meta_parts.append(f"{char_len} chars")

        meta_label = Gtk.Label(label=" · ".join(meta_parts))
        meta_label.set_use_markup(False)
        meta_label.set_xalign(0.0)
        meta_label.set_hexpand(True)
        meta_label.set_ellipsize(Pango.EllipsizeMode.END)
        meta_label.add_css_class("clip-meta")
        meta_row.append(meta_label)

        if index_hint is not None and 1 <= index_hint <= 9:
            hint_label = Gtk.Label(label=f"Alt+{index_hint}")
            hint_label.add_css_class("clip-badge-shortcut")
            meta_row.append(hint_label)

        card.append(meta_row)
        self.set_child(card)

    def _build_preview(self, container: Gtk.Box, item: ClipboardItem) -> None:
        if item.content_type == ContentType.IMAGE:
            img_file = item.thumb_path or item.image_path
            if img_file and Path(img_file).exists():
                frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
                frame.add_css_class("clip-image-frame")
                picture = Gtk.Picture.new_for_filename(img_file)
                picture.set_content_fit(Gtk.ContentFit.CONTAIN)
                picture.set_can_shrink(True)
                picture.set_size_request(-1, min(130, max(64, item.image_height)))
                frame.append(picture)
                container.append(frame)
                return

        label = Gtk.Label()
        label.set_use_markup(False)
        label.set_text(item.preview_text)
        label.set_xalign(0.0)
        label.set_wrap(True)
        label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        label.set_lines(4)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        label.set_selectable(False)

        if item.content_type == ContentType.CODE:
            label.add_css_class("clip-preview-code")
        elif item.content_type == ContentType.URL:
            label.add_css_class("clip-preview-url")
        else:
            label.add_css_class("clip-preview-text")

        container.append(label)
