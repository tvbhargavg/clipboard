"""Multi-backend clipboard capture and restoration manager."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Callable

import gi

gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib

from .config import AppConfig
from .dbus_service import set_clipboard_via_extension
from .detector import compute_bytes_hash, compute_text_hash, is_sensitive_source
from .models import ClipboardItem, ContentType
from .storage import ClipboardStorage

SUPPORTED_IMAGE_MIMES = ("image/png", "image/jpeg", "image/webp", "image/bmp")


class ClipboardManager:
    """Coordinates clipboard monitoring, deduplication, privacy filtering, and restoration."""

    def __init__(
        self,
        storage: ClipboardStorage,
        config: AppConfig,
        on_history_changed: Callable[[], None] | None = None,
    ) -> None:
        self.storage = storage
        self.config = config
        self.on_history_changed = on_history_changed

        self._ignore_hash: str | None = None
        self._ignore_until: float = 0.0
        self._gdk_clipboard: Gdk.Clipboard | None = None
        self._gdk_handler_id: int = 0
        self._wl_proc: subprocess.Popen[bytes] | None = None
        self._last_wl_hash: str | None = None

    def start_monitoring(self) -> None:
        """Start native background monitoring when supported by the current session."""
        session_type = os.environ.get("XDG_SESSION_TYPE", "").lower()
        desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()

        display = Gdk.Display.get_default()
        if display is not None:
            self._gdk_clipboard = display.get_clipboard()
            if session_type == "x11" or "x11" in type(display).__name__.lower():
                self._gdk_handler_id = self._gdk_clipboard.connect(
                    "changed", self._on_gdk_clipboard_changed
                )

        # On non-GNOME wlroots Wayland compositors, wl-paste --watch can monitor natively
        if session_type == "wayland" and "gnome" not in desktop and shutil.which("wl-paste"):
            self._start_wl_paste_watcher()

    def stop_monitoring(self) -> None:
        if self._gdk_clipboard is not None and self._gdk_handler_id:
            self._gdk_clipboard.disconnect(self._gdk_handler_id)
            self._gdk_handler_id = 0
        if self._wl_proc is not None:
            try:
                self._wl_proc.terminate()
                self._wl_proc.wait(timeout=1.0)
            except Exception:
                try:
                    self._wl_proc.kill()
                except Exception:
                    pass
            self._wl_proc = None

    def _start_wl_paste_watcher(self) -> None:
        # Poll lightly only when wl-paste supports wlr-data-control; exits cleanly if unsupported.
        def _check_once() -> bool:
            if self.config.monitoring_paused:
                return True
            try:
                res = subprocess.run(
                    ["wl-paste", "--list-types"],
                    capture_output=True,
                    text=True,
                    timeout=0.8,
                )
                if res.returncode != 0:
                    return False  # Compositor does not support wlr-data-control; stop polling
                mimes = [line.strip() for line in res.stdout.splitlines() if line.strip()]
                if is_sensitive_source("", mimes, self.config.excluded_apps):
                    return True
                img_mime = next((m for m in SUPPORTED_IMAGE_MIMES if m in mimes), None)
                if img_mime:
                    data_res = subprocess.run(
                        ["wl-paste", "--type", img_mime],
                        capture_output=True,
                        timeout=1.5,
                    )
                    if data_res.returncode == 0 and data_res.stdout:
                        h = compute_bytes_hash(data_res.stdout)
                        if h != self._last_wl_hash:
                            self._last_wl_hash = h
                            self.record_image(data_res.stdout, img_mime, "", mimes)
                elif any(m.startswith("text/") or m == "UTF8_STRING" for m in mimes):
                    txt_res = subprocess.run(
                        ["wl-paste", "--no-newline"],
                        capture_output=True,
                        text=True,
                        timeout=1.0,
                    )
                    if txt_res.returncode == 0 and txt_res.stdout:
                        h = compute_text_hash(txt_res.stdout)
                        if h != self._last_wl_hash:
                            self._last_wl_hash = h
                            self.record_text(txt_res.stdout, "", mimes)
            except Exception:
                return False
            return True

        GLib.timeout_add(900, _check_once)

    def _mark_ignore(self, content_hash: str) -> None:
        self._ignore_hash = content_hash
        self._ignore_until = time.monotonic() + 2.5

    def _should_ignore(self, content_hash: str) -> bool:
        if self._ignore_hash and time.monotonic() <= self._ignore_until:
            if content_hash == self._ignore_hash:
                self._ignore_hash = None
                return True
        return False

    def record_text(
        self,
        text: str,
        source_app: str = "",
        mime_types: list[str] | None = None,
    ) -> ClipboardItem | None:
        if self.config.monitoring_paused:
            return None
        if not text or not text.strip():
            return None
        if is_sensitive_source(source_app, mime_types, self.config.excluded_apps):
            return None
        if self._should_ignore(compute_text_hash(text)):
            return None

        item, changed = self.storage.add_text(
            text=text,
            source_app=source_app,
            max_bytes=self.config.max_text_bytes,
        )
        if changed:
            self.storage.prune(
                max_unpinned=self.config.max_history_items,
                retention_days=self.config.retention_days,
            )
            if self.on_history_changed:
                self.on_history_changed()
        return item

    def record_image(
        self,
        data: bytes,
        mime_type: str = "image/png",
        source_app: str = "",
        mime_types: list[str] | None = None,
    ) -> ClipboardItem | None:
        if self.config.monitoring_paused:
            return None
        if not data:
            return None
        if is_sensitive_source(source_app, mime_types, self.config.excluded_apps):
            return None
        if self._should_ignore(compute_bytes_hash(data)):
            return None

        item, changed = self.storage.add_image(
            image_bytes=data,
            mime_type=mime_type,
            source_app=source_app,
            max_bytes=self.config.max_image_bytes,
        )
        if changed:
            self.storage.prune(
                max_unpinned=self.config.max_history_items,
                retention_days=self.config.retention_days,
            )
            if self.on_history_changed:
                self.on_history_changed()
        return item

    def _on_gdk_clipboard_changed(self, clipboard: Gdk.Clipboard) -> None:
        if not self.config.monitoring_paused:
            self.capture_from_gdk_clipboard(clipboard)

    def capture_from_gdk_clipboard(self, clipboard: Gdk.Clipboard | None = None) -> None:
        """Read current clipboard contents via Gdk.Clipboard (requires focus on Wayland)."""
        if self.config.monitoring_paused:
            return
        cb = clipboard or self._gdk_clipboard
        if cb is None:
            display = Gdk.Display.get_default()
            if display is None:
                return
            cb = display.get_clipboard()
            self._gdk_clipboard = cb

        if cb.is_local():
            return

        formats = cb.get_formats()
        mimes = list(formats.get_mime_types()) if formats else []
        if is_sensitive_source("", mimes, self.config.excluded_apps):
            return

        img_mime = next((m for m in SUPPORTED_IMAGE_MIMES if m in mimes), None)
        if img_mime:
            cb.read_async(
                [img_mime],
                GLib.PRIORITY_DEFAULT,
                None,
                self._on_gdk_image_ready,
                img_mime,
            )
            return

        if formats and formats.contain_gtype(str):
            cb.read_text_async(None, self._on_gdk_text_ready)
        elif any(m.startswith("text/") or m == "UTF8_STRING" for m in mimes):
            cb.read_text_async(None, self._on_gdk_text_ready)

    def _on_gdk_text_ready(self, clipboard: Gdk.Clipboard, res: Gio.AsyncResult) -> None:
        try:
            text = clipboard.read_text_finish(res)
            if text:
                self.record_text(text)
        except GLib.Error:
            pass

    def _on_gdk_image_ready(
        self, clipboard: Gdk.Clipboard, res: Gio.AsyncResult, mime_type: str
    ) -> None:
        try:
            stream, _out_mime = clipboard.read_finish(res)
            if stream is None:
                return
            self._read_image_stream_async(stream, mime_type, [], 0)
        except GLib.Error:
            pass

    def _read_image_stream_async(
        self,
        stream: Gio.InputStream,
        mime_type: str,
        chunks: list[bytes],
        total: int,
    ) -> None:
        limit = self.config.max_image_bytes + 1
        if total >= limit:
            try:
                stream.close(None)
            except GLib.Error:
                pass
            return

        def _on_chunk(src: Gio.InputStream, res: Gio.AsyncResult) -> None:
            try:
                gbytes = src.read_bytes_finish(res)
                chunk = gbytes.get_data() if gbytes is not None else b""
            except GLib.Error:
                try:
                    src.close(None)
                except GLib.Error:
                    pass
                return

            if not chunk:
                try:
                    src.close(None)
                except GLib.Error:
                    pass
                if 0 < total <= self.config.max_image_bytes:
                    self.record_image(b"".join(chunks), mime_type)
                return

            chunks.append(chunk)
            new_total = total + len(chunk)
            if new_total > self.config.max_image_bytes:
                try:
                    src.close(None)
                except GLib.Error:
                    pass
                return
            self._read_image_stream_async(src, mime_type, chunks, new_total)

        stream.read_bytes_async(65536, GLib.PRIORITY_DEFAULT, None, _on_chunk)

    def copy_item_to_clipboard(self, item: ClipboardItem) -> bool:
        """Restore a stored ClipboardItem back to the system clipboard."""
        self.storage.mark_used(item.id)

        if item.content_type == ContentType.IMAGE and item.image_path:
            img_file = Path(item.image_path)
            if not img_file.exists():
                return False
            data = img_file.read_bytes()
            self._mark_ignore(compute_bytes_hash(data))

            # Prefer GNOME Shell St.Clipboard if active so ownership persists reliably
            ok = set_clipboard_via_extension(image_bytes=data, mime_type="image/png")

            if not ok:
                display = Gdk.Display.get_default()
                if display is not None:
                    provider = Gdk.ContentProvider.new_for_bytes("image/png", GLib.Bytes.new(data))
                    display.get_clipboard().set_content(provider)
                    ok = True

            if not ok and shutil.which("wl-copy"):
                subprocess.Popen(
                    ["wl-copy", "--type", "image/png"],
                    stdin=subprocess.PIPE,
                ).communicate(data, timeout=2.0)
                ok = True
            return ok

        text = item.text_content or ""
        self._mark_ignore(compute_text_hash(text))
        ok = set_clipboard_via_extension(text=text)

        if not ok:
            display = Gdk.Display.get_default()
            if display is not None:
                display.get_clipboard().set(text)
                ok = True

        if not ok and os.environ.get("XDG_SESSION_TYPE", "").lower() == "x11" and shutil.which("xclip"):
            proc = subprocess.Popen(["xclip", "-selection", "clipboard"], stdin=subprocess.PIPE)
            proc.communicate(text.encode("utf-8"), timeout=2.0)
            ok = proc.returncode == 0

        return ok
