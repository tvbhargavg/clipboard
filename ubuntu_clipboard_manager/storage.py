"""SQLite and local image storage for Ubuntu Clipboard Manager."""

from __future__ import annotations

import io
import os
import sqlite3
import threading
import time
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from .config import ensure_private_dir, get_data_dir
from .detector import (
    classify_text,
    compute_bytes_hash,
    compute_text_hash,
    make_preview_text,
)
from .models import ClipboardItem, ContentType

# Guard against malformed decompression-bomb images
Image.MAX_IMAGE_PIXELS = 40_000_000

THUMB_MAX_SIZE = (340, 140)


class ClipboardStorage:
    """Thread-safe local SQLite storage with WAL mode and image asset cleanup."""

    def __init__(self, data_dir: Path | None = None) -> None:
        self.data_dir = ensure_private_dir(data_dir or get_data_dir())
        self.images_dir = ensure_private_dir(self.data_dir / "images")
        self.db_path = self.data_dir / "history.db"
        self._lock = threading.RLock()
        self._conn = self._open_connection()
        self._init_schema()

    def _open_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            os.chmod(self.db_path, 0o600)
        except OSError:
            pass
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA temp_store=MEMORY;")
        return conn

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS clipboard_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    content_type TEXT NOT NULL,
                    text_content TEXT,
                    preview_text TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    mime_type TEXT NOT NULL,
                    image_path TEXT,
                    thumb_path TEXT,
                    image_width INTEGER NOT NULL DEFAULT 0,
                    image_height INTEGER NOT NULL DEFAULT 0,
                    byte_size INTEGER NOT NULL DEFAULT 0,
                    source_app TEXT NOT NULL DEFAULT '',
                    is_pinned INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    last_used_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_items_pinned_used
                    ON clipboard_items(is_pinned DESC, last_used_at DESC);
                CREATE INDEX IF NOT EXISTS idx_items_hash
                    ON clipboard_items(content_hash);
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _row_to_item(row: sqlite3.Row) -> ClipboardItem:
        return ClipboardItem(
            id=int(row["id"]),
            content_type=ContentType(row["content_type"]),
            text_content=row["text_content"],
            preview_text=row["preview_text"],
            content_hash=row["content_hash"],
            mime_type=row["mime_type"],
            image_path=row["image_path"],
            thumb_path=row["thumb_path"],
            image_width=int(row["image_width"]),
            image_height=int(row["image_height"]),
            byte_size=int(row["byte_size"]),
            source_app=row["source_app"],
            is_pinned=bool(row["is_pinned"]),
            created_at=float(row["created_at"]),
            last_used_at=float(row["last_used_at"]),
        )

    def _get_latest_item(self) -> ClipboardItem | None:
        row = self._conn.execute(
            "SELECT * FROM clipboard_items ORDER BY last_used_at DESC, id DESC LIMIT 1"
        ).fetchone()
        return self._row_to_item(row) if row else None

    def add_text(
        self,
        text: str,
        source_app: str = "",
        max_bytes: int = 1_048_576,
    ) -> tuple[ClipboardItem | None, bool]:
        """Store a text/URL/code clipboard entry.

        Returns (item, created_or_updated). Returns (existing_item, False) if it
        matches the most recent entry consecutively.
        """
        if not text or not text.strip():
            return None, False

        encoded = text.encode("utf-8", errors="replace")
        if len(encoded) > max_bytes:
            # Safely truncate UTF-8 without splitting multi-byte chars
            text = encoded[:max_bytes].decode("utf-8", errors="ignore")
            encoded = text.encode("utf-8")

        content_hash = compute_text_hash(text)
        content_type = classify_text(text)
        preview = make_preview_text(text)
        now = time.time()

        with self._lock:
            latest = self._get_latest_item()
            if latest and latest.content_hash == content_hash and latest.content_type != ContentType.IMAGE:
                return latest, False

            existing = self._conn.execute(
                "SELECT * FROM clipboard_items WHERE content_hash = ? AND content_type != ? LIMIT 1",
                (content_hash, ContentType.IMAGE.value),
            ).fetchone()

            if existing is not None:
                self._conn.execute(
                    """
                    UPDATE clipboard_items
                    SET last_used_at = ?, source_app = COALESCE(NULLIF(?, ''), source_app)
                    WHERE id = ?
                    """,
                    (now, source_app, existing["id"]),
                )
                self._conn.commit()
                updated = self.get_item(int(existing["id"]))
                return updated, True

            cur = self._conn.execute(
                """
                INSERT INTO clipboard_items (
                    content_type, text_content, preview_text, content_hash,
                    mime_type, image_path, thumb_path, image_width, image_height,
                    byte_size, source_app, is_pinned, created_at, last_used_at
                ) VALUES (?, ?, ?, ?, ?, NULL, NULL, 0, 0, ?, ?, 0, ?, ?)
                """,
                (
                    content_type.value,
                    text,
                    preview,
                    content_hash,
                    "text/plain",
                    len(encoded),
                    source_app,
                    now,
                    now,
                ),
            )
            self._conn.commit()
            return self.get_item(int(cur.lastrowid)), True

    def add_image(
        self,
        image_bytes: bytes,
        mime_type: str = "image/png",
        source_app: str = "",
        max_bytes: int = 10_485_760,
    ) -> tuple[ClipboardItem | None, bool]:
        """Validate, thumbnail, and store an image clipboard entry."""
        if not image_bytes or len(image_bytes) > max_bytes:
            return None, False

        try:
            with Image.open(io.BytesIO(image_bytes)) as img:
                img.load()
                width, height = img.size
                if width <= 0 or height <= 0:
                    return None, False
                normalized_buf = io.BytesIO()
                save_img = img.convert("RGBA") if img.mode in ("P", "LA", "RGBA") else img.convert("RGB")
                save_img.save(normalized_buf, format="PNG", optimize=True)
                png_bytes = normalized_buf.getvalue()

                thumb_img = save_img.copy()
                thumb_img.thumbnail(THUMB_MAX_SIZE, Image.Resampling.LANCZOS)
                thumb_buf = io.BytesIO()
                thumb_img.save(thumb_buf, format="PNG", optimize=True)
                thumb_bytes = thumb_buf.getvalue()
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
            return None, False

        content_hash = compute_bytes_hash(png_bytes)
        now = time.time()

        with self._lock:
            latest = self._get_latest_item()
            if latest and latest.content_hash == content_hash and latest.content_type == ContentType.IMAGE:
                return latest, False

            existing = self._conn.execute(
                "SELECT * FROM clipboard_items WHERE content_hash = ? AND content_type = ? LIMIT 1",
                (content_hash, ContentType.IMAGE.value),
            ).fetchone()

            if existing is not None:
                self._conn.execute(
                    "UPDATE clipboard_items SET last_used_at = ? WHERE id = ?",
                    (now, existing["id"]),
                )
                self._conn.commit()
                return self.get_item(int(existing["id"])), True

            img_path = self.images_dir / f"{content_hash}.png"
            thumb_path = self.images_dir / f"{content_hash}_thumb.png"
            self._write_private_bytes(img_path, png_bytes)
            self._write_private_bytes(thumb_path, thumb_bytes)

            preview = f"Image · {width} × {height}"
            cur = self._conn.execute(
                """
                INSERT INTO clipboard_items (
                    content_type, text_content, preview_text, content_hash,
                    mime_type, image_path, thumb_path, image_width, image_height,
                    byte_size, source_app, is_pinned, created_at, last_used_at
                ) VALUES (?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (
                    ContentType.IMAGE.value,
                    preview,
                    content_hash,
                    "image/png",
                    str(img_path),
                    str(thumb_path),
                    width,
                    height,
                    len(png_bytes),
                    source_app,
                    now,
                    now,
                ),
            )
            self._conn.commit()
            return self.get_item(int(cur.lastrowid)), True

    @staticmethod
    def _write_private_bytes(path: Path, data: bytes) -> None:
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            os.replace(tmp, path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def get_item(self, item_id: int) -> ClipboardItem | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM clipboard_items WHERE id = ?", (item_id,)
            ).fetchone()
            return self._row_to_item(row) if row else None

    def list_items(
        self,
        search_query: str = "",
        content_type: ContentType | None = None,
        pinned_only: bool = False,
        limit: int = 200,
    ) -> list[ClipboardItem]:
        """List clipboard entries ordered with pinned first, then most recently used."""
        clauses: list[str] = []
        params: list[object] = []

        if pinned_only:
            clauses.append("is_pinned = 1")
        if content_type is not None:
            clauses.append("content_type = ?")
            params.append(content_type.value)

        q = search_query.strip()
        if q:
            escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            like_val = f"%{escaped}%"
            clauses.append(
                "(COALESCE(text_content, '') LIKE ? ESCAPE '\\' "
                "OR preview_text LIKE ? ESCAPE '\\' "
                "OR source_app LIKE ? ESCAPE '\\')"
            )
            params.extend([like_val, like_val, like_val])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = (
            f"SELECT * FROM clipboard_items {where_sql} "
            "ORDER BY is_pinned DESC, last_used_at DESC, id DESC LIMIT ?"
        )
        params.append(limit)

        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
            return [self._row_to_item(r) for r in rows]

    def set_pinned(self, item_id: int, pinned: bool) -> ClipboardItem | None:
        with self._lock:
            self._conn.execute(
                "UPDATE clipboard_items SET is_pinned = ? WHERE id = ?",
                (1 if pinned else 0, item_id),
            )
            self._conn.commit()
            return self.get_item(item_id)

    def toggle_pinned(self, item_id: int) -> ClipboardItem | None:
        item = self.get_item(item_id)
        if not item:
            return None
        return self.set_pinned(item_id, not item.is_pinned)

    def mark_used(self, item_id: int) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE clipboard_items SET last_used_at = ? WHERE id = ?",
                (time.time(), item_id),
            )
            self._conn.commit()

    def delete_item(self, item_id: int) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT image_path, thumb_path FROM clipboard_items WHERE id = ?",
                (item_id,),
            ).fetchone()
            if not row:
                return False
            self._conn.execute("DELETE FROM clipboard_items WHERE id = ?", (item_id,))
            self._conn.commit()
            self._cleanup_orphaned_images()
            return True

    def clear_history(self, keep_pinned: bool = True) -> int:
        """Delete unpinned items (or all items if keep_pinned=False)."""
        with self._lock:
            if keep_pinned:
                cur = self._conn.execute("DELETE FROM clipboard_items WHERE is_pinned = 0")
            else:
                cur = self._conn.execute("DELETE FROM clipboard_items")
            self._conn.commit()
            self._cleanup_orphaned_images()
            return cur.rowcount

    def prune(self, max_unpinned: int = 200, retention_days: int = 30) -> int:
        """Enforce max unpinned item count and age retention policy."""
        removed = 0
        with self._lock:
            if retention_days > 0:
                cutoff = time.time() - (retention_days * 86400)
                cur = self._conn.execute(
                    "DELETE FROM clipboard_items WHERE is_pinned = 0 AND last_used_at < ?",
                    (cutoff,),
                )
                removed += cur.rowcount

            if max_unpinned >= 0:
                cur = self._conn.execute(
                    """
                    DELETE FROM clipboard_items
                    WHERE is_pinned = 0
                      AND id NOT IN (
                        SELECT id FROM clipboard_items
                        WHERE is_pinned = 0
                        ORDER BY last_used_at DESC, id DESC
                        LIMIT ?
                      )
                    """,
                    (max_unpinned,),
                )
                removed += cur.rowcount

            if removed > 0:
                self._conn.commit()
                self._cleanup_orphaned_images()
        return removed

    def count_items(self) -> tuple[int, int]:
        """Return (total_count, pinned_count)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS total, COALESCE(SUM(is_pinned), 0) AS pinned FROM clipboard_items"
            ).fetchone()
            return int(row["total"]), int(row["pinned"])

    def _cleanup_orphaned_images(self) -> None:
        rows = self._conn.execute(
            "SELECT image_path, thumb_path FROM clipboard_items WHERE image_path IS NOT NULL OR thumb_path IS NOT NULL"
        ).fetchall()
        referenced: set[Path] = set()
        for r in rows:
            if r["image_path"]:
                referenced.add(Path(r["image_path"]))
            if r["thumb_path"]:
                referenced.add(Path(r["thumb_path"]))

        for p in self.images_dir.iterdir():
            if p.is_file() and p not in referenced:
                try:
                    p.unlink()
                except OSError:
                    pass
