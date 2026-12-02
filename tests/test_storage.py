"""Unit tests for SQLite persistence, deduplication, images, search, and pruning."""

from __future__ import annotations

import io
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from PIL import Image

from ubuntu_clipboard_manager.models import ContentType
from ubuntu_clipboard_manager.storage import ClipboardStorage


def _make_png(color: tuple[int, int, int] = (53, 132, 228), size: tuple[int, int] = (32, 24)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


class TestClipboardStorage(unittest.TestCase):
    def test_text_persistence_across_restart(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            s1 = ClipboardStorage(data_dir)
            item, created = s1.add_text("Hello Ubuntu 24.04", source_app="gnome-terminal")
            self.assertTrue(created)
            self.assertIsNotNone(item)
            s1.close()

            s2 = ClipboardStorage(data_dir)
            items = s2.list_items()
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0].text_content, "Hello Ubuntu 24.04")
            self.assertEqual(items[0].source_app, "gnome-terminal")
            self.assertEqual(items[0].content_type, ContentType.TEXT)
            s2.close()

    def test_consecutive_and_existing_duplicate_handling(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            s = ClipboardStorage(Path(tmp))
            first, created1 = s.add_text("alpha")
            second, created2 = s.add_text("alpha")
            self.assertTrue(created1)
            self.assertFalse(created2)
            self.assertEqual(first.id, second.id)
            self.assertEqual(len(s.list_items()), 1)

            s.add_text("beta")
            bumped, created3 = s.add_text("alpha")
            self.assertTrue(created3)
            items = s.list_items()
            self.assertEqual(len(items), 2)
            self.assertEqual(items[0].text_content, "alpha")
            self.assertEqual(bumped.id, first.id)
            s.close()

    def test_image_storage_thumbnail_and_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            s = ClipboardStorage(data_dir)
            png = _make_png((200, 40, 40), (640, 480))
            item, created = s.add_image(png, "image/png", source_app="Screenshot")
            self.assertTrue(created)
            self.assertIsNotNone(item)
            self.assertEqual(item.content_type, ContentType.IMAGE)
            self.assertEqual(item.image_width, 640)
            self.assertEqual(item.image_height, 480)
            self.assertTrue(Path(item.image_path).exists())
            self.assertTrue(Path(item.thumb_path).exists())

            # Consecutive duplicate image ignored
            _, dup = s.add_image(png)
            self.assertFalse(dup)

            # Corrupt image rejected
            bad_item, bad_created = s.add_image(b"not-an-image")
            self.assertIsNone(bad_item)
            self.assertFalse(bad_created)

            # Deleting item deletes image files
            img_path = Path(item.image_path)
            thumb_path = Path(item.thumb_path)
            self.assertTrue(s.delete_item(item.id))
            self.assertFalse(img_path.exists())
            self.assertFalse(thumb_path.exists())
            s.close()

    def test_pinning_search_clear_and_pruning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            s = ClipboardStorage(Path(tmp))
            i1, _ = s.add_text("first item")
            i2, _ = s.add_text("https://example.com/100%_test")
            i3, _ = s.add_text("third item")
            s.set_pinned(i1.id, True)

            # Pinned appears first
            ordered = s.list_items()
            self.assertEqual(ordered[0].id, i1.id)
            self.assertTrue(ordered[0].is_pinned)

            # Search escapes % and _ wildcards properly
            found = s.list_items(search_query="100%_")
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0].id, i2.id)

            # Prune keeps pinned even if max_unpinned=1
            s.prune(max_unpinned=1, retention_days=0)
            remaining = s.list_items()
            self.assertEqual({x.id for x in remaining}, {i1.id, i3.id})

            # Clear keeping pinned
            s.clear_history(keep_pinned=True)
            remaining2 = s.list_items()
            self.assertEqual([x.id for x in remaining2], [i1.id])

            # Clear all
            s.clear_history(keep_pinned=False)
            self.assertEqual(s.list_items(), [])
            s.close()

    def test_age_retention_pruning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            s = ClipboardStorage(Path(tmp))
            old_item, _ = s.add_text("stale item")
            pinned_old, _ = s.add_text("pinned stale")
            s.set_pinned(pinned_old.id, True)
            fresh_item, _ = s.add_text("fresh item")

            old_ts = time.time() - (40 * 86400)
            with sqlite3.connect(str(s.db_path)) as conn:
                conn.execute(
                    "UPDATE clipboard_items SET last_used_at = ? WHERE id IN (?, ?)",
                    (old_ts, old_item.id, pinned_old.id),
                )
                conn.commit()

            removed = s.prune(max_unpinned=100, retention_days=30)
            self.assertEqual(removed, 1)
            remaining_ids = {x.id for x in s.list_items()}
            self.assertEqual(remaining_ids, {pinned_old.id, fresh_item.id})
            s.close()


if __name__ == "__main__":
    unittest.main()
