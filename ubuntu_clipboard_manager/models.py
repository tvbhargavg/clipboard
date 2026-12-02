"""Data models for Ubuntu Clipboard Manager."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class ContentType(str, Enum):
    """Supported clipboard item categories."""

    TEXT = "text"
    URL = "url"
    CODE = "code"
    IMAGE = "image"


@dataclass(slots=True)
class ClipboardItem:
    """Represents a single persisted clipboard entry."""

    id: int
    content_type: ContentType
    text_content: str | None
    preview_text: str
    content_hash: str
    mime_type: str
    image_path: str | None
    thumb_path: str | None
    image_width: int
    image_height: int
    byte_size: int
    source_app: str
    is_pinned: bool
    created_at: float
    last_used_at: float
