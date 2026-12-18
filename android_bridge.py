"""Android platform helpers using pyjnius.

Safe to import on Windows, macOS, and Linux — Android APIs are only imported
when actually running on Android.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Callable

REQUEST_CODE_OPEN_PDF = 41021

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._() -]+")


def is_android() -> bool:
    """Return True when running inside python-for-android / Kivy on Android."""
    return "ANDROID_ARGUMENT" in os.environ


def sanitize_filename(name: str, fallback: str = "document.pdf") -> str:
    """Sanitize a display name into a safe local filename ending in .pdf."""
    cleaned = _SAFE_FILENAME_RE.sub("_", (name or "").strip()).strip(" .")
    if not cleaned:
        cleaned = fallback
    if not cleaned.lower().endswith(".pdf"):
        cleaned = f"{cleaned}.pdf"
    return cleaned


def is_content_uri(source: str) -> bool:
    """Return True for Android content:// or file:// URIs."""
    return source.startswith("content://") or source.startswith("file://")


def get_android_library_dirs() -> list[Path]:
    """Return app-local folders where users can drop offline PDFs on Android."""
    dirs: list[Path] = []
    if not is_android():
        return dirs
    try:
        from jnius import autoclass

        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        activity = PythonActivity.mActivity
        if activity is None:
            return dirs

        internal_files = activity.getFilesDir()
        if internal_files is not None:
            dirs.append(Path(str(internal_files.getAbsolutePath())) / "pdfs")

        external_files = activity.getExternalFilesDir(None)
        if external_files is not None:
            dirs.append(Path(str(external_files.getAbsolutePath())) / "pdfs")
    except Exception:
        return dirs
    return dirs


def query_uri_metadata(uri_str: str) -> tuple[str, int]:
    """Return (display_name, size_bytes) for an Android content:// URI."""
    fallback_name = "Document.pdf"
    if not is_android():
        return fallback_name, 0

    cursor = None
    try:
        from jnius import autoclass

        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        Uri = autoclass("android.net.Uri")
        OpenableColumns = autoclass("android.provider.OpenableColumns")

        resolver = PythonActivity.mActivity.getContentResolver()
        uri = Uri.parse(uri_str)
        projection = [OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE]
        cursor = resolver.query(uri, projection, None, None, None)

        name = fallback_name
        size = 0
        if cursor is not None and cursor.moveToFirst():
            name_idx = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
            size_idx = cursor.getColumnIndex(OpenableColumns.SIZE)
            if name_idx >= 0 and not cursor.isNull(name_idx):
                raw_name = str(cursor.getString(name_idx) or "").strip()
                if raw_name:
                    name = raw_name
            if size_idx >= 0 and not cursor.isNull(size_idx):
                size = max(0, int(cursor.getLong(size_idx)))
        return name, size
    except Exception:
        return fallback_name, 0
    finally:
        if cursor is not None:
            try:
                cursor.close()
            except Exception:
                pass


def copy_uri_to_local_file(
    uri_str: str,
    dest_dir: str | Path,
    display_name: str = "document.pdf",
) -> Path:
    """Copy an Android content:// URI stream into local app storage."""
    from jnius import autoclass

    PythonActivity = autoclass("org.kivy.android.PythonActivity")
    Uri = autoclass("android.net.Uri")
    Channels = autoclass("java.nio.channels.Channels")
    FileOutputStream = autoclass("java.io.FileOutputStream")
    ByteBuffer = autoclass("java.nio.ByteBuffer")

    target_dir = Path(dest_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = target_dir / sanitize_filename(display_name)

    resolver = PythonActivity.mActivity.getContentResolver()
    uri = Uri.parse(uri_str)
    input_stream = resolver.openInputStream(uri)
    if input_stream is None:
        raise OSError("Could not open input stream for selected PDF.")

    in_channel = None
    out_stream = None
    out_channel = None
    try:
        in_channel = Channels.newChannel(input_stream)
        out_stream = FileOutputStream(str(target_path))
        out_channel = out_stream.getChannel()
        buf = ByteBuffer.allocateDirect(64 * 1024)
        while in_channel.read(buf) != -1:
            buf.flip()
            while buf.hasRemaining():
                out_channel.write(buf)
            buf.clear()
        out_stream.flush()
    finally:
        for handle in (out_channel, out_stream, in_channel, input_stream):
            if handle is not None:
                try:
                    handle.close()
                except Exception:
                    pass

    return target_path


def _try_persist_read_permission(intent, uri) -> bool:
    """Persist read access for a document URI across app restarts."""
    try:
        from jnius import autoclass

        Intent = autoclass("android.content.Intent")
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        flags = intent.getFlags() & Intent.FLAG_GRANT_READ_URI_PERMISSION
        if flags:
            PythonActivity.mActivity.getContentResolver().takePersistableUriPermission(
                uri, flags
            )
            return True
    except Exception:
        return False
    return False


class AndroidFilePicker:
    """Wraps Android's Storage Access Framework PDF picker (ACTION_OPEN_DOCUMENT)."""

    def __init__(self) -> None:
        self._bound = False
        self._on_picked: Callable[[str, str, int], None] | None = None
        self._on_error: Callable[[str], None] | None = None

    def open(
        self,
        on_picked: Callable[[str, str, int], None],
        on_error: Callable[[str], None] | None = None,
        fallback_dir: str | Path | None = None,
    ) -> bool:
        """Open the native Android PDF picker. Returns False if not on Android."""
        if not is_android():
            return False

        self._on_picked = on_picked
        self._on_error = on_error
        self._fallback_dir = Path(fallback_dir) if fallback_dir else None

        try:
            from android import activity as android_activity
            from jnius import autoclass

            Intent = autoclass("android.content.Intent")
            PythonActivity = autoclass("org.kivy.android.PythonActivity")

            if not self._bound:
                android_activity.bind(on_activity_result=self._handle_activity_result)
                self._bound = True

            intent = Intent(Intent.ACTION_OPEN_DOCUMENT)
            intent.addCategory(Intent.CATEGORY_OPENABLE)
            intent.setType("application/pdf")
            intent.addFlags(
                Intent.FLAG_GRANT_READ_URI_PERMISSION
                | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION
            )
            PythonActivity.mActivity.startActivityForResult(intent, REQUEST_CODE_OPEN_PDF)
            return True
        except Exception as exc:
            if self._on_error:
                self._on_error(f"Could not open file picker: {exc}")
            return False

    def _handle_activity_result(self, request_code: int, result_code: int, intent) -> None:
        if request_code != REQUEST_CODE_OPEN_PDF:
            return

        try:
            from jnius import autoclass

            Activity = autoclass("android.app.Activity")
            if result_code != Activity.RESULT_OK or intent is None:
                return

            uri = intent.getData()
            if uri is None:
                return

            uri_str = str(uri.toString())
            name, size = query_uri_metadata(uri_str)
            persisted = _try_persist_read_permission(intent, uri)

            # If Android did not grant persistable access, copy once for offline reopen.
            source = uri_str
            if not persisted and self._fallback_dir is not None:
                try:
                    copied = copy_uri_to_local_file(uri_str, self._fallback_dir, name)
                    source = str(copied)
                    if size <= 0:
                        size = copied.stat().st_size
                except Exception:
                    source = uri_str

            if self._on_picked:
                self._on_picked(source, name, size)
        except Exception as exc:
            if self._on_error:
                self._on_error(f"Failed to read selected PDF: {exc}")


def get_launch_intent_pdf() -> tuple[str, str, int] | None:
    """If launched via 'Open with Pocket PDF', return (source, name, size)."""
    if not is_android():
        return None
    try:
        from jnius import autoclass

        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        return _extract_pdf_from_intent(PythonActivity.mActivity.getIntent())
    except Exception:
        return None


def bind_new_intent(callback: Callable[[str, str, int], None]) -> bool:
    """Listen for PDF VIEW intents arriving while the app is already open."""
    if not is_android():
        return False
    try:
        from android import activity as android_activity

        def _handler(intent) -> None:
            info = _extract_pdf_from_intent(intent)
            if info is not None:
                callback(*info)

        android_activity.bind(on_new_intent=_handler)
        return True
    except Exception:
        return False


def _extract_pdf_from_intent(intent) -> tuple[str, str, int] | None:
    if intent is None:
        return None
    try:
        from jnius import autoclass

        Intent = autoclass("android.content.Intent")
        action = str(intent.getAction() or "")
        if action != str(Intent.ACTION_VIEW):
            return None
        uri = intent.getData()
        if uri is None:
            return None
        uri_str = str(uri.toString())
        if uri_str.startswith("file://"):
            path = uri.getPath()
            if path:
                local = Path(str(path))
                size = local.stat().st_size if local.is_file() else 0
                return str(local), local.name, size
        name, size = query_uri_metadata(uri_str)
        return uri_str, name, size
    except Exception:
        return None


def set_system_bar_colors(bg_hex: str = "#0f172a") -> None:
    """Match Android status/navigation bars to the app's dark theme."""
    if not is_android():
        return
    try:
        from android.runnable import run_on_ui_thread
        from jnius import autoclass

        @run_on_ui_thread
        def _apply() -> None:
            try:
                Color = autoclass("android.graphics.Color")
                PythonActivity = autoclass("org.kivy.android.PythonActivity")
                window = PythonActivity.mActivity.getWindow()
                color = Color.parseColor(bg_hex)
                window.setStatusBarColor(color)
                window.setNavigationBarColor(color)
            except Exception:
                pass

        _apply()
    except Exception:
        pass
