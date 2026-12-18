"""Offline persistence for Pocket PDF (recent files, last read page, settings).

Uses Python standard library only so it runs identically on Windows, macOS,
Linux, and Android.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

MAX_RECENT_ITEMS = 25
STATE_FILENAME = "pocket_pdf_state.json"


@dataclass
class RecentPdf:
    """Metadata saved for a previously opened PDF."""

    source: str
    name: str
    last_page: int = 0  # 0-based page index
    page_count: int = 0
    size_bytes: int = 0
    updated_at: float = 0.0

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RecentPdf | None:
        source = str(data.get("source", "")).strip()
        if not source:
            return None
        name = str(data.get("name", "")).strip() or _infer_name(source)
        return cls(
            source=source,
            name=name,
            last_page=max(0, int(data.get("last_page", 0) or 0)),
            page_count=max(0, int(data.get("page_count", 0) or 0)),
            size_bytes=max(0, int(data.get("size_bytes", 0) or 0)),
            updated_at=float(data.get("updated_at", 0.0) or 0.0),
        )


def _infer_name(source: str) -> str:
    """Extract a readable filename from a filesystem path or content URI."""
    cleaned = source.replace("\\", "/").rstrip("/")
    tail = cleaned.rsplit("/", 1)[-1]
    return tail or "Document.pdf"


def format_size(size_bytes: int) -> str:
    """Format a byte count into a compact human-readable string."""
    if size_bytes <= 0:
        return ""
    if size_bytes < 1024:
        return f"{size_bytes} B"
    kb = size_bytes / 1024.0
    if kb < 1024:
        return f"{kb:.1f} KB"
    mb = kb / 1024.0
    return f"{mb:.1f} MB"


class AppStorage:
    """Lightweight JSON store for recent PDFs, reading positions, and preferences."""

    def __init__(self, data_dir: str | Path) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.state_path = self.data_dir / STATE_FILENAME
        self.night_mode: bool = False
        self.recent: list[RecentPdf] = []
        self.load()

    def load(self) -> None:
        """Load saved state from disk, ignoring corrupt or missing files."""
        if not self.state_path.exists():
            return
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return

        if not isinstance(raw, dict):
            return

        self.night_mode = bool(raw.get("night_mode", False))
        loaded_recent: list[RecentPdf] = []
        seen: set[str] = set()
        for entry in raw.get("recent", []):
            if not isinstance(entry, dict):
                continue
            item = RecentPdf.from_dict(entry)
            if item and item.source not in seen:
                seen.add(item.source)
                loaded_recent.append(item)
        self.recent = loaded_recent[:MAX_RECENT_ITEMS]

    def save(self) -> None:
        """Persist state atomically using a temporary file."""
        payload = {
            "night_mode": self.night_mode,
            "recent": [asdict(item) for item in self.recent[:MAX_RECENT_ITEMS]],
        }
        tmp_path = self.state_path.with_suffix(".tmp")
        try:
            tmp_path.write_text(
                json.dumps(payload, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            os.replace(tmp_path, self.state_path)
        except OSError:
            # Non-fatal on restricted filesystems
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass

    def get_last_page(self, source: str) -> int:
        """Return the saved 0-based page index for a PDF, or 0 if unknown."""
        for item in self.recent:
            if item.source == source:
                return max(0, item.last_page)
        return 0

    def record_opened(
        self,
        source: str,
        name: str,
        page_count: int = 0,
        last_page: int = 0,
        size_bytes: int = 0,
    ) -> RecentPdf:
        """Insert or move a PDF to the top of the recent list and save."""
        existing = next((i for i in self.recent if i.source == source), None)
        if existing is not None:
            self.recent.remove(existing)
            if size_bytes <= 0:
                size_bytes = existing.size_bytes
            if page_count <= 0:
                page_count = existing.page_count

        clamped_page = max(0, last_page)
        if page_count > 0:
            clamped_page = min(clamped_page, page_count - 1)

        item = RecentPdf(
            source=source,
            name=name or _infer_name(source),
            last_page=clamped_page,
            page_count=max(0, page_count),
            size_bytes=max(0, size_bytes),
            updated_at=time.time(),
        )
        self.recent.insert(0, item)
        self.recent = self.recent[:MAX_RECENT_ITEMS]
        self.save()
        return item

    def update_progress(self, source: str, page_index: int, page_count: int = 0) -> None:
        """Save the user's current reading page for a previously opened PDF."""
        for item in self.recent:
            if item.source == source:
                if page_count > 0:
                    item.page_count = page_count
                clamped = max(0, page_index)
                if item.page_count > 0:
                    clamped = min(clamped, item.page_count - 1)
                item.last_page = clamped
                item.updated_at = time.time()
                self.save()
                return

    def remove_recent(self, source: str) -> None:
        """Remove a single entry from the recent history."""
        before = len(self.recent)
        self.recent = [item for item in self.recent if item.source != source]
        if len(self.recent) != before:
            self.save()

    def clear_recent(self) -> None:
        """Clear all recent history."""
        if self.recent:
            self.recent = []
            self.save()

    def set_night_mode(self, enabled: bool) -> None:
        """Save the night-mode reading preference."""
        if self.night_mode != bool(enabled):
            self.night_mode = bool(enabled)
            self.save()


def list_local_library_pdfs(folders: list[str | Path]) -> list[RecentPdf]:
    """Scan local folders for .pdf files without modifying them."""
    found: list[RecentPdf] = []
    seen_paths: set[str] = set()

    for folder in folders:
        directory = Path(folder)
        if not directory.is_dir():
            continue
        try:
            entries = sorted(directory.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            continue

        for path in entries:
            if not path.is_file() or path.suffix.lower() != ".pdf":
                continue
            resolved = str(path.resolve())
            if resolved in seen_paths:
                continue
            seen_paths.add(resolved)
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            found.append(RecentPdf(source=resolved, name=path.name, size_bytes=size))

    return found
