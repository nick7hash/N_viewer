"""Lightweight offline PDF rendering engine with pluggable backends.

Backend priority:
  1. Android: built-in android.graphics.pdf.PdfRenderer via pyjnius
     (zero external libraries, 100% offline, tiny APK size).
  2. Desktop: PyMuPDF (fitz) if installed.
  3. Desktop: pypdfium2 if installed.
"""

from __future__ import annotations

import math
import tempfile
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Tuple

from android_bridge import is_android, is_content_uri

# Guardrails to keep RAM usage low and stay within mobile GPU texture limits.
MAX_TEXTURE_DIM = 4096
MAX_RENDER_PIXELS = 4_500_000
MIN_RENDER_DIM = 16


class PdfEngineError(RuntimeError):
    """Raised when a PDF cannot be opened or no rendering backend is available."""


@dataclass(frozen=True)
class RenderedPage:
    """Rendered PDF page ready to load into a Kivy Texture.

    Either `rgba_bytes` (raw top-to-bottom pixels in `colorfmt`) OR `image_path`
    (lossless PNG written natively on Android to avoid Python byte-array loops).
    """

    width: int
    height: int
    page_index: int
    scale: float
    rotation: int
    night_mode: bool
    rgba_bytes: bytes | None = None
    colorfmt: str = "rgba"
    image_path: str | None = None


def clamp_render_dimensions(
    base_width: float,
    base_height: float,
    scale: float,
    max_dim: int = MAX_TEXTURE_DIM,
    max_pixels: int = MAX_RENDER_PIXELS,
) -> Tuple[int, int, float]:
    """Compute safe integer render dimensions without exceeding GPU/RAM budgets.

    Returns (pixel_width, pixel_height, effective_scale).
    """
    bw = max(1.0, float(base_width))
    bh = max(1.0, float(base_height))
    s = max(0.1, float(scale))

    w = bw * s
    h = bh * s

    # Cap longest side to max_dim
    longest = max(w, h)
    if longest > max_dim:
        factor = max_dim / longest
        s *= factor
        w = bw * s
        h = bh * s

    # Cap total pixel area to max_pixels
    area = w * h
    if area > max_pixels:
        factor = math.sqrt(max_pixels / area)
        s *= factor
        w = bw * s
        h = bh * s

    pw = max(MIN_RENDER_DIM, int(round(w)))
    ph = max(MIN_RENDER_DIM, int(round(h)))
    return pw, ph, s


def normalize_rotation(rotation: int) -> int:
    """Normalize arbitrary angles to one of 0, 90, 180, or 270 degrees."""
    return (int(rotation) // 90 * 90) % 360


def get_available_backend() -> str:
    """Return the name of the active PDF backend, or 'none'."""
    if is_android():
        return "android"
    try:
        import pymupdf  # noqa: F401

        return "pymupdf"
    except ImportError:
        pass
    try:
        import fitz  # noqa: F401

        return "pymupdf"
    except ImportError:
        pass
    try:
        import pypdfium2  # noqa: F401

        return "pypdfium2"
    except ImportError:
        pass
    return "none"


class PdfDocument(ABC):
    """Common interface for all offline PDF rendering backends."""

    source: str
    name: str
    page_count: int

    @abstractmethod
    def get_page_size(self, page_index: int, rotation: int = 0) -> Tuple[float, float]:
        """Return (width, height) in PDF points (72 dpi) after rotation."""

    @abstractmethod
    def render_page(
        self,
        page_index: int,
        scale: float,
        rotation: int = 0,
        night_mode: bool = False,
    ) -> RenderedPage:
        """Render a single page to RGBA bytes."""

    @abstractmethod
    def close(self) -> None:
        """Release underlying native resources."""

    def __enter__(self) -> PdfDocument:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


class AndroidPdfDocument(PdfDocument):
    """Uses Android's built-in PdfRenderer API via pyjnius (Android 5.0+)."""

    def __init__(self, source: str, name: str | None = None) -> None:
        from jnius import autoclass

        self.source = source
        self.name = name or Path(source).name or "Document.pdf"

        self._Bitmap = autoclass("android.graphics.Bitmap")
        self._BitmapConfig = autoclass("android.graphics.Bitmap$Config")
        self._CompressFormat = autoclass("android.graphics.Bitmap$CompressFormat")
        self._Canvas = autoclass("android.graphics.Canvas")
        self._Color = autoclass("android.graphics.Color")
        self._ColorMatrix = autoclass("android.graphics.ColorMatrix")
        self._ColorMatrixColorFilter = autoclass("android.graphics.ColorMatrixColorFilter")
        self._Matrix = autoclass("android.graphics.Matrix")
        self._Paint = autoclass("android.graphics.Paint")
        self._PdfRenderer = autoclass("android.graphics.pdf.PdfRenderer")
        self._PdfPage = autoclass("android.graphics.pdf.PdfRenderer$Page")
        self._ParcelFileDescriptor = autoclass("android.os.ParcelFileDescriptor")
        self._FileOutputStream = autoclass("java.io.FileOutputStream")

        # Keep rendered PNG inside Android's private cache directory.
        try:
            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            cache_dir = Path(str(PythonActivity.mActivity.getCacheDir().getAbsolutePath()))
        except Exception:
            cache_dir = Path(tempfile.gettempdir())
        self._render_dir = cache_dir / "pocket_pdf_render"
        self._render_dir.mkdir(parents=True, exist_ok=True)
        self._render_seq = 0

        try:
            if source.startswith("content://"):
                PythonActivity = autoclass("org.kivy.android.PythonActivity")
                Uri = autoclass("android.net.Uri")
                resolver = PythonActivity.mActivity.getContentResolver()
                self._pfd = resolver.openFileDescriptor(Uri.parse(source), "r")
            else:
                local_path = source.removeprefix("file://") if source.startswith("file://") else source
                File = autoclass("java.io.File")
                self._pfd = self._ParcelFileDescriptor.open(
                    File(local_path), self._ParcelFileDescriptor.MODE_READ_ONLY
                )

            if self._pfd is None:
                raise PdfEngineError("Android could not open the selected PDF file.")

            self._renderer = self._PdfRenderer(self._pfd)
            self.page_count = int(self._renderer.getPageCount())
        except PdfEngineError:
            self.close()
            raise
        except Exception as exc:
            self.close()
            raise PdfEngineError(f"Could not open PDF on Android: {exc}") from exc

    def _open_page(self, page_index: int):
        if self._renderer is None:
            raise PdfEngineError("Document is closed.")
        idx = max(0, min(int(page_index), self.page_count - 1))
        return idx, self._renderer.openPage(idx)

    def get_page_size(self, page_index: int, rotation: int = 0) -> Tuple[float, float]:
        rot = normalize_rotation(rotation)
        _, page = self._open_page(page_index)
        try:
            w = float(page.getWidth())
            h = float(page.getHeight())
        finally:
            page.close()
        return (h, w) if rot in (90, 270) else (w, h)

    def render_page(
        self,
        page_index: int,
        scale: float,
        rotation: int = 0,
        night_mode: bool = False,
    ) -> RenderedPage:
        rot = normalize_rotation(rotation)
        idx, page = self._open_page(page_index)
        bitmap = None
        inverted_bitmap = None
        try:
            src_w = float(page.getWidth())
            src_h = float(page.getHeight())
            rot_w, rot_h = (src_h, src_w) if rot in (90, 270) else (src_w, src_h)

            pw, ph, eff_scale = clamp_render_dimensions(rot_w, rot_h, scale)
            bitmap = self._Bitmap.createBitmap(pw, ph, self._BitmapConfig.ARGB_8888)
            bitmap.eraseColor(self._Color.WHITE)

            # Apply scale + rotation matrix directly inside Android PdfRenderer
            matrix = self._Matrix()
            matrix.postScale(eff_scale, eff_scale)
            if rot == 90:
                matrix.postRotate(90.0)
                matrix.postTranslate(float(pw), 0.0)
            elif rot == 180:
                matrix.postRotate(180.0)
                matrix.postTranslate(float(pw), float(ph))
            elif rot == 270:
                matrix.postRotate(270.0)
                matrix.postTranslate(0.0, float(ph))

            page.render(bitmap, None, matrix, self._PdfPage.RENDER_MODE_FOR_DISPLAY)

            output_bitmap = bitmap
            if night_mode:
                # Native Skia color-matrix inversion: fast, zero Python pixel loop.
                # Slightly softens pure white->black to reduce eye strain (#e8e8e8 on #121212).
                inverted_bitmap = self._Bitmap.createBitmap(pw, ph, self._BitmapConfig.ARGB_8888)
                canvas = self._Canvas(inverted_bitmap)
                paint = self._Paint()
                cm = self._ColorMatrix(
                    [
                        -0.88, 0.0, 0.0, 0.0, 232.0,
                        0.0, -0.88, 0.0, 0.0, 232.0,
                        0.0, 0.0, -0.88, 0.0, 238.0,
                        0.0, 0.0, 0.0, 1.0, 0.0,
                    ]
                )
                paint.setColorFilter(self._ColorMatrixColorFilter(cm))
                canvas.drawBitmap(bitmap, 0.0, 0.0, paint)
                output_bitmap = inverted_bitmap

            # Write crisp lossless PNG directly via native Java FileOutputStream.
            # Avoids pyjnius signed byte[] conversion overhead and keeps RAM low.
            self._render_seq = (self._render_seq + 1) % 2
            out_path = self._render_dir / f"page_{self._render_seq}.png"
            fos = self._FileOutputStream(str(out_path))
            try:
                output_bitmap.compress(self._CompressFormat.PNG, 100, fos)
                fos.flush()
            finally:
                fos.close()

            return RenderedPage(
                width=pw,
                height=ph,
                image_path=str(out_path),
                page_index=idx,
                scale=eff_scale,
                rotation=rot,
                night_mode=night_mode,
            )
        finally:
            page.close()
            if inverted_bitmap is not None:
                inverted_bitmap.recycle()
            if bitmap is not None:
                bitmap.recycle()

    def close(self) -> None:
        renderer = getattr(self, "_renderer", None)
        self._renderer = None
        if renderer is not None:
            try:
                renderer.close()
            except Exception:
                pass
        pfd = getattr(self, "_pfd", None)
        self._pfd = None
        if pfd is not None:
            try:
                pfd.close()
            except Exception:
                pass


class PyMuPdfDocument(PdfDocument):
    """Desktop PDF renderer powered by PyMuPDF (fitz)."""

    def __init__(self, source: str, name: str | None = None) -> None:
        try:
            import pymupdf as fitz
        except ImportError:
            import fitz

        self._fitz = fitz
        self.source = source
        self.name = name or Path(source).name or "Document.pdf"
        try:
            self._doc = fitz.open(source)
        except Exception as exc:
            raise PdfEngineError(f"Could not open PDF: {exc}") from exc
        if self._doc.needs_pass:
            self.close()
            raise PdfEngineError("Password-protected PDFs are not supported yet.")
        self.page_count = int(self._doc.page_count)

    def get_page_size(self, page_index: int, rotation: int = 0) -> Tuple[float, float]:
        rot = normalize_rotation(rotation)
        idx = max(0, min(int(page_index), self.page_count - 1))
        rect = self._doc[idx].rect
        w, h = float(rect.width), float(rect.height)
        return (h, w) if rot in (90, 270) else (w, h)

    def render_page(
        self,
        page_index: int,
        scale: float,
        rotation: int = 0,
        night_mode: bool = False,
    ) -> RenderedPage:
        rot = normalize_rotation(rotation)
        idx = max(0, min(int(page_index), self.page_count - 1))
        page = self._doc[idx]
        rot_w, rot_h = self.get_page_size(idx, rot)
        pw, ph, eff_scale = clamp_render_dimensions(rot_w, rot_h, scale)

        matrix = self._fitz.Matrix(eff_scale, eff_scale).prerotate(rot)
        pix = page.get_pixmap(matrix=matrix, alpha=False, colorspace=self._fitz.csRGB)
        if night_mode:
            pix.invert_irect(pix.irect)

        return RenderedPage(
            width=int(pix.width),
            height=int(pix.height),
            rgba_bytes=pix.samples,
            colorfmt="rgb",
            page_index=idx,
            scale=eff_scale,
            rotation=rot,
            night_mode=night_mode,
        )

    def close(self) -> None:
        doc = getattr(self, "_doc", None)
        self._doc = None
        if doc is not None:
            try:
                doc.close()
            except Exception:
                pass


class PdfiumDocument(PdfDocument):
    """Desktop fallback PDF renderer powered by pypdfium2."""

    def __init__(self, source: str, name: str | None = None) -> None:
        import pypdfium2 as pdfium

        self.source = source
        self.name = name or Path(source).name or "Document.pdf"
        try:
            self._doc = pdfium.PdfDocument(source)
        except Exception as exc:
            raise PdfEngineError(f"Could not open PDF: {exc}") from exc
        self.page_count = len(self._doc)

    def get_page_size(self, page_index: int, rotation: int = 0) -> Tuple[float, float]:
        rot = normalize_rotation(rotation)
        idx = max(0, min(int(page_index), self.page_count - 1))
        page = self._doc[idx]
        try:
            w, h = page.get_size()
        finally:
            page.close()
        return (float(h), float(w)) if rot in (90, 270) else (float(w), float(h))

    def render_page(
        self,
        page_index: int,
        scale: float,
        rotation: int = 0,
        night_mode: bool = False,
    ) -> RenderedPage:
        rot = normalize_rotation(rotation)
        idx = max(0, min(int(page_index), self.page_count - 1))
        rot_w, rot_h = self.get_page_size(idx, rot)
        _, _, eff_scale = clamp_render_dimensions(rot_w, rot_h, scale)

        page = self._doc[idx]
        try:
            bitmap = page.render(scale=eff_scale, rotation=rot)
            pil_image = bitmap.to_pil().convert("RGBA")
        finally:
            page.close()

        if night_mode:
            from PIL import Image, ImageOps

            r, g, b, a = pil_image.split()
            rgb = ImageOps.invert(Image.merge("RGB", (r, g, b)))
            pil_image = Image.merge("RGBA", (*rgb.split(), a))

        return RenderedPage(
            width=pil_image.width,
            height=pil_image.height,
            rgba_bytes=pil_image.tobytes(),
            page_index=idx,
            scale=eff_scale,
            rotation=rot,
            night_mode=night_mode,
        )

    def close(self) -> None:
        doc = getattr(self, "_doc", None)
        self._doc = None
        if doc is not None:
            try:
                doc.close()
            except Exception:
                pass


def open_pdf_document(source: str, name: str | None = None) -> PdfDocument:
    """Open a PDF using the best offline rendering backend available."""
    if not source:
        raise PdfEngineError("No PDF file selected.")

    if is_android():
        return AndroidPdfDocument(source, name=name)

    if is_content_uri(source):
        raise PdfEngineError("Android content:// URIs can only be opened on Android.")

    if not Path(source).is_file():
        raise PdfEngineError(f"File not found: {source}")

    backend = get_available_backend()
    if backend == "pymupdf":
        return PyMuPdfDocument(source, name=name)
    if backend == "pypdfium2":
        return PdfiumDocument(source, name=name)

    raise PdfEngineError(
        "No desktop PDF renderer installed. Install PyMuPDF (`pip install pymupdf`) "
        "or pypdfium2 (`pip install pypdfium2`) to preview PDFs on PC. "
        "On Android, the app uses the built-in system PdfRenderer with no extra installs."
    )
