"""Typed local attachments for browser-chat providers."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path


class AttachmentKind(str, Enum):
    """A semantic hint used to select the provider's appropriate file input."""

    AUTO = "auto"
    IMAGE = "image"
    AUDIO = "audio"
    VIDEO = "video"
    DOCUMENT = "document"
    ARCHIVE = "archive"
    OTHER = "other"


@dataclass(frozen=True)
class Attachment:
    """A local file and optional semantic type hint.

    The provider UI remains the authority on what it accepts.  ``kind`` helps
    choose among separate image/file/audio controls when a site exposes them.
    """

    path: str | Path
    kind: AttachmentKind = AttachmentKind.AUTO


@dataclass(frozen=True)
class AttachmentCapabilities:
    """Runtime file-input information exposed by the currently open provider."""

    provider: str
    file_input_count: int
    accept_values: tuple[str, ...]


IMAGE_EXTENSIONS = frozenset({".avif", ".bmp", ".gif", ".heic", ".heif", ".jpeg", ".jpg", ".png", ".svg", ".tif", ".tiff", ".webp"})
AUDIO_EXTENSIONS = frozenset({".aac", ".aiff", ".flac", ".m4a", ".mp3", ".oga", ".ogg", ".opus", ".wav", ".weba", ".wma"})
VIDEO_EXTENSIONS = frozenset({".avi", ".m4v", ".mkv", ".mov", ".mp4", ".mpeg", ".mpg", ".webm"})
DOCUMENT_EXTENSIONS = frozenset({".csv", ".doc", ".docx", ".epub", ".html", ".md", ".odt", ".pdf", ".ppt", ".pptx", ".rtf", ".txt", ".xls", ".xlsx"})
ARCHIVE_EXTENSIONS = frozenset({".7z", ".gz", ".rar", ".tar", ".zip"})


def infer_attachment_kind(path: str | Path) -> AttachmentKind:
    """Infer a broad attachment type from a filename extension."""
    suffix = Path(path).suffix.casefold()
    if suffix in IMAGE_EXTENSIONS:
        return AttachmentKind.IMAGE
    if suffix in AUDIO_EXTENSIONS:
        return AttachmentKind.AUDIO
    if suffix in VIDEO_EXTENSIONS:
        return AttachmentKind.VIDEO
    if suffix in DOCUMENT_EXTENSIONS:
        return AttachmentKind.DOCUMENT
    if suffix in ARCHIVE_EXTENSIONS:
        return AttachmentKind.ARCHIVE
    return AttachmentKind.OTHER
