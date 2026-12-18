"""Pocket PDF — Lightweight, 100% offline PDF reader built with Kivy & Python.

On Android:
  - Renders PDFs directly on-device using Android's built-in PdfRenderer
    via pyjnius (zero internet, zero external JS/CDN, tiny APK).
  - Opens PDFs via the native Android document picker (ACTION_OPEN_DOCUMENT)
    and supports 'Open with Pocket PDF' from Files / WhatsApp / Downloads.

On Desktop (Windows / macOS / Linux):
  - Uses PyMuPDF (fitz) or pypdfium2 if installed for local preview & testing.
"""

from __future__ import annotations

import math
import threading
import time
from pathlib import Path
from typing import Callable

from kivy.app import App
from kivy.clock import Clock
from kivy.core.image import Image as CoreImage
from kivy.core.window import Window
from kivy.graphics import Color, RoundedRectangle
from kivy.graphics.texture import Texture
from kivy.metrics import dp, sp
from kivy.properties import BooleanProperty, NumericProperty, StringProperty
from kivy.uix.anchorlayout import AnchorLayout
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.filechooser import FileChooserListView
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.image import Image
from kivy.uix.label import Label
from kivy.uix.modalview import ModalView
from kivy.uix.scrollview import ScrollView
from kivy.uix.textinput import TextInput
from kivy.utils import get_color_from_hex

from android_bridge import (
    AndroidFilePicker,
    bind_new_intent,
    get_android_library_dirs,
    get_launch_intent_pdf,
    is_android,
    set_system_bar_colors,
)
from pdf_engine import (
    PdfDocument,
    PdfEngineError,
    RenderedPage,
    get_available_backend,
    normalize_rotation,
    open_pdf_document,
)
from storage import AppStorage, RecentPdf, format_size, list_local_library_pdfs

# ---------------------------------------------------------------------------
# Theme palette (matches Pocket PDF dark theme)
# ---------------------------------------------------------------------------
BG_COLOR = get_color_from_hex("#0f172a")
SURFACE_COLOR = get_color_from_hex("#1e293b")
SURFACE_ALT_COLOR = get_color_from_hex("#273549")
BORDER_COLOR = (0.58, 0.64, 0.72, 0.22)
TEXT_COLOR = get_color_from_hex("#f1f5f9")
MUTED_COLOR = get_color_from_hex("#94a3b8")
ACCENT_COLOR = get_color_from_hex("#38bdf8")
ACCENT_TEXT_COLOR = get_color_from_hex("#082f49")
DANGER_COLOR = get_color_from_hex("#f87171")
TOAST_BG_COLOR = (0.01, 0.02, 0.09, 0.92)

MIN_ZOOM = 0.4
MAX_ZOOM = 4.0
ZOOM_STEP = 0.25
BASE_DIR = Path(__file__).resolve().parent


# ---------------------------------------------------------------------------
# Reusable styled UI widgets
# ---------------------------------------------------------------------------
class RoundedButton(Button):
    """Flat, touch-friendly rounded button without Kivy's default bevel skin."""

    fill_color = (0.06, 0.09, 0.16, 1.0)
    fill_active_color = (0.20, 0.25, 0.33, 1.0)
    radius_dp = NumericProperty(10)

    def __init__(
        self,
        bg_color=None,
        down_color=None,
        text_color=None,
        border=True,
        radius_dp: float = 10,
        **kwargs,
    ) -> None:
        self._bg_normal = bg_color if bg_color is not None else BG_COLOR
        self._bg_down = down_color if down_color is not None else SURFACE_ALT_COLOR
        self._has_border = border
        self._selected = False
        self.radius_dp = radius_dp

        kwargs.setdefault("background_normal", "")
        kwargs.setdefault("background_down", "")
        kwargs.setdefault("background_disabled_normal", "")
        kwargs.setdefault("background_color", (0, 0, 0, 0))
        kwargs.setdefault("color", text_color if text_color is not None else TEXT_COLOR)
        kwargs.setdefault("font_size", sp(13))
        kwargs.setdefault("bold", False)
        super().__init__(**kwargs)

        with self.canvas.before:
            self._bg_instr = Color(*self._bg_normal)
            self._bg_rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(self.radius_dp)])
            self._border_instr = Color(*(BORDER_COLOR if self._has_border else (0, 0, 0, 0)))
            self._border_rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(self.radius_dp)])
            self._inner_instr = Color(*self._bg_normal)
            self._inner_rect = RoundedRectangle(
                pos=(self.x + dp(1), self.y + dp(1)),
                size=(max(0, self.width - dp(2)), max(0, self.height - dp(2))),
                radius=[dp(max(2, self.radius_dp - 1))],
            )

        self.bind(pos=self._sync_canvas, size=self._sync_canvas, state=self._sync_canvas, disabled=self._sync_canvas)
        self._sync_canvas()

    def set_selected(self, selected: bool) -> None:
        self._selected = bool(selected)
        self._sync_canvas()

    def set_palette(self, bg_color, text_color=None, down_color=None) -> None:
        self._bg_normal = bg_color
        if down_color is not None:
            self._bg_down = down_color
        if text_color is not None:
            self.color = text_color
        self._sync_canvas()

    def _sync_canvas(self, *_args) -> None:
        r = dp(self.radius_dp)
        inset = dp(1) if self._has_border else 0

        if self.disabled:
            base = (self._bg_normal[0], self._bg_normal[1], self._bg_normal[2], 0.45)
            self.opacity = 0.5
        else:
            self.opacity = 1.0
            base = self._bg_down if self.state == "down" else self._bg_normal

        border_col = ACCENT_COLOR if (self._selected and not self.disabled) else (
            BORDER_COLOR if self._has_border else (0, 0, 0, 0)
        )
        self._bg_instr.rgba = base
        self._bg_rect.pos = self.pos
        self._bg_rect.size = self.size
        self._bg_rect.radius = [r]

        self._border_instr.rgba = border_col
        self._border_rect.pos = self.pos
        self._border_rect.size = self.size
        self._border_rect.radius = [r]

        self._inner_instr.rgba = base
        self._inner_rect.pos = (self.x + inset, self.y + inset)
        self._inner_rect.size = (max(0, self.width - 2 * inset), max(0, self.height - 2 * inset))
        self._inner_rect.radius = [dp(max(2, self.radius_dp - 1))]


class PanelBox(BoxLayout):
    """BoxLayout with a solid or rounded background color."""

    def __init__(self, bg_color=SURFACE_COLOR, radius_dp: float = 0, border: bool = False, **kwargs) -> None:
        super().__init__(**kwargs)
        self._radius = radius_dp
        self._border = border
        with self.canvas.before:
            self._border_col = Color(*(BORDER_COLOR if border else (0, 0, 0, 0)))
            self._border_rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(radius_dp)])
            self._bg_col = Color(*bg_color)
            self._bg_rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(radius_dp)])
        self.bind(pos=self._sync, size=self._sync)
        self._sync()

    def _sync(self, *_args) -> None:
        r = dp(self._radius)
        inset = dp(1) if self._border else 0
        self._border_rect.pos = self.pos
        self._border_rect.size = self.size
        self._border_rect.radius = [r]
        self._bg_rect.pos = (self.x + inset, self.y + inset)
        self._bg_rect.size = (max(0, self.width - 2 * inset), max(0, self.height - 2 * inset))
        self._bg_rect.radius = [dp(max(0, self._radius - 1))] if r > 0 else [0]


class ToastBanner(Label):
    """Lightweight floating pill notification."""

    def __init__(self, **kwargs) -> None:
        kwargs.setdefault("size_hint", (None, None))
        kwargs.setdefault("height", dp(34))
        kwargs.setdefault("color", TEXT_COLOR)
        kwargs.setdefault("font_size", sp(12))
        kwargs.setdefault("halign", "center")
        kwargs.setdefault("valign", "middle")
        kwargs.setdefault("padding", (dp(16), dp(6)))
        super().__init__(**kwargs)
        with self.canvas.before:
            Color(*TOAST_BG_COLOR)
            self._rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(17)])
        self.bind(pos=self._sync, size=self._sync, texture_size=self._fit_width)
        self.opacity = 0.0

    def _fit_width(self, *_args) -> None:
        max_w = max(dp(120), Window.width - dp(32))
        self.width = min(max_w, self.texture_size[0] + dp(32))
        self.text_size = (None, None)

    def _sync(self, *_args) -> None:
        self._rect.pos = self.pos
        self._rect.size = self.size


# ---------------------------------------------------------------------------
# Touch-friendly PDF ScrollView (swipe, pinch zoom, double tap)
# ---------------------------------------------------------------------------
class PdfScrollView(ScrollView):
    """ScrollView enhanced with swipe-to-turn, pinch-to-zoom, and double-tap."""

    def __init__(
        self,
        on_swipe: Callable[[int], None],
        on_pinch_zoom: Callable[[float], None],
        on_double_tap: Callable[[], None],
        is_fit_width: Callable[[], bool],
        **kwargs,
    ) -> None:
        kwargs.setdefault("do_scroll_x", True)
        kwargs.setdefault("do_scroll_y", True)
        kwargs.setdefault("bar_width", dp(3))
        kwargs.setdefault("bar_color", (0.22, 0.74, 0.97, 0.55))
        kwargs.setdefault("bar_inactive_color", (0.58, 0.64, 0.72, 0.2))
        kwargs.setdefault("scroll_type", ["bars", "content"])
        super().__init__(**kwargs)

        self._on_swipe = on_swipe
        self._on_pinch_zoom = on_pinch_zoom
        self._on_double_tap = on_double_tap
        self._is_fit_width = is_fit_width

        self._touches: dict[int, tuple[float, float]] = {}
        self._pinch_start_dist: float | None = None
        self._pinch_last_ratio: float = 1.0
        self._swipe_start: tuple[float, float] | None = None
        self._last_tap_time: float = 0.0

    def on_touch_down(self, touch):
        if not self.collide_point(*touch.pos):
            return super().on_touch_down(touch)

        self._touches[touch.uid] = (touch.x, touch.y)

        if len(self._touches) == 2:
            pts = list(self._touches.values())
            self._pinch_start_dist = max(10.0, math.hypot(pts[1][0] - pts[0][0], pts[1][1] - pts[0][1]))
            self._pinch_last_ratio = 1.0
            self._swipe_start = None
            return True

        if len(self._touches) == 1 and not getattr(touch, "is_mouse_scrolling", False):
            now = time.monotonic()
            if now - self._last_tap_time < 0.28:
                self._last_tap_time = 0.0
                self._on_double_tap()
                return True
            self._last_tap_time = now
            self._swipe_start = (touch.x, touch.y)

        return super().on_touch_down(touch)

    def on_touch_move(self, touch):
        if touch.uid in self._touches:
            self._touches[touch.uid] = (touch.x, touch.y)

        if len(self._touches) == 2 and self._pinch_start_dist is not None:
            pts = list(self._touches.values())
            dist = max(10.0, math.hypot(pts[1][0] - pts[0][0], pts[1][1] - pts[0][1]))
            self._pinch_last_ratio = dist / self._pinch_start_dist
            return True

        return super().on_touch_move(touch)

    def on_touch_up(self, touch):
        was_pinching = self._pinch_start_dist is not None
        self._touches.pop(touch.uid, None)

        if was_pinching:
            if len(self._touches) < 2:
                ratio = self._pinch_last_ratio
                self._pinch_start_dist = None
                self._pinch_last_ratio = 1.0
                if abs(ratio - 1.0) > 0.08:
                    self._on_pinch_zoom(ratio)
            return True

        if self._swipe_start is not None and self._is_fit_width():
            dx = touch.x - self._swipe_start[0]
            dy = touch.y - self._swipe_start[1]
            self._swipe_start = None
            if abs(dx) > dp(68) and abs(dy) < dp(48):
                self._on_swipe(1 if dx < 0 else -1)
                return True

        self._swipe_start = None
        return super().on_touch_up(touch)


# ---------------------------------------------------------------------------
# Library / Recent Files Modal
# ---------------------------------------------------------------------------
class LibraryModal(ModalView):
    """Offline modal displaying Recent PDFs (with last page) & local pdfs/."""

    def __init__(
        self,
        storage: AppStorage,
        library_dirs: list[Path],
        on_select: Callable[[str, str, int], None],
        **kwargs,
    ) -> None:
        kwargs.setdefault("size_hint", (0.94, 0.86))
        kwargs.setdefault("background", "")
        kwargs.setdefault("background_color", (0, 0, 0, 0))
        kwargs.setdefault("overlay_color", (0, 0, 0, 0.62))
        super().__init__(**kwargs)

        self._storage = storage
        self._library_dirs = library_dirs
        self._on_select = on_select

        root = PanelBox(
            bg_color=SURFACE_COLOR,
            radius_dp=16,
            border=True,
            orientation="vertical",
            padding=dp(14),
            spacing=dp(10),
        )

        # Header
        header = BoxLayout(size_hint_y=None, height=dp(42), spacing=dp(8))
        header.add_widget(
            Label(
                text="Library & Recent",
                font_size=sp(16),
                bold=True,
                color=TEXT_COLOR,
                halign="left",
                valign="middle",
                text_size=(dp(200), None),
            )
        )
        clear_btn = RoundedButton(
            text="Clear",
            size_hint=(None, 1),
            width=dp(68),
            bg_color=BG_COLOR,
            text_color=MUTED_COLOR,
        )
        clear_btn.bind(on_release=self._clear_recent)
        header.add_widget(clear_btn)

        close_btn = RoundedButton(
            text="Close",
            size_hint=(None, 1),
            width=dp(70),
            bg_color=BG_COLOR,
        )
        close_btn.bind(on_release=lambda *_: self.dismiss())
        header.add_widget(close_btn)
        root.add_widget(header)

        # Scrollable list
        scroll = ScrollView(do_scroll_x=False, bar_width=dp(3))
        self._list_box = BoxLayout(
            orientation="vertical",
            size_hint_y=None,
            spacing=dp(8),
            padding=(0, dp(2), 0, dp(6)),
        )
        self._list_box.bind(minimum_height=self._list_box.setter("height"))
        scroll.add_widget(self._list_box)
        root.add_widget(scroll)

        self.add_widget(root)
        self.populate()

    def _clear_recent(self, *_args) -> None:
        self._storage.clear_recent()
        self.populate()

    def _remove_recent(self, source: str) -> None:
        self._storage.remove_recent(source)
        self.populate()

    def _add_section_label(self, text: str) -> None:
        lbl = Label(
            text=text,
            size_hint_y=None,
            height=dp(26),
            font_size=sp(12),
            bold=True,
            color=MUTED_COLOR,
            halign="left",
            valign="bottom",
        )
        lbl.bind(size=lambda inst, val: setattr(inst, "text_size", val))
        self._list_box.add_widget(lbl)

    def _add_pdf_row(self, item: RecentPdf, removable: bool = False) -> None:
        row = BoxLayout(size_hint_y=None, height=dp(58), spacing=dp(6))

        meta_parts = []
        if item.page_count > 0:
            meta_parts.append(f"p. {item.last_page + 1}/{item.page_count}")
        size_txt = format_size(item.size_bytes)
        if size_txt:
            meta_parts.append(size_txt)
        subtitle = "  •  ".join(meta_parts) if meta_parts else "Offline PDF"

        btn = RoundedButton(bg_color=BG_COLOR, border=True, radius_dp=10, text="")
        inner = BoxLayout(
            orientation="vertical",
            size_hint=(None, None),
            padding=(dp(12), dp(7)),
            spacing=dp(2),
        )
        name_lbl = Label(
            text=item.name,
            font_size=sp(13),
            bold=True,
            color=TEXT_COLOR,
            halign="left",
            valign="middle",
            shorten=True,
            shorten_from="right",
        )
        name_lbl.bind(size=lambda inst, val: setattr(inst, "text_size", val))
        sub_lbl = Label(
            text=subtitle,
            font_size=sp(11),
            color=MUTED_COLOR,
            halign="left",
            valign="middle",
        )
        sub_lbl.bind(size=lambda inst, val: setattr(inst, "text_size", val))
        inner.add_widget(name_lbl)
        inner.add_widget(sub_lbl)
        btn.add_widget(inner)
        btn.bind(pos=lambda inst, val: setattr(inner, "pos", val), size=lambda inst, val: setattr(inner, "size", val))
        btn.bind(
            on_release=lambda *_, s=item.source, n=item.name, sz=item.size_bytes: (
                self.dismiss(),
                self._on_select(s, n, sz),
            )
        )
        row.add_widget(btn)

        if removable:
            del_btn = RoundedButton(
                text="x",
                size_hint=(None, 1),
                width=dp(42),
                bg_color=BG_COLOR,
                text_color=DANGER_COLOR,
                border=True,
                radius_dp=10,
            )
            del_btn.bind(on_release=lambda *_, s=item.source: self._remove_recent(s))
            row.add_widget(del_btn)

        self._list_box.add_widget(row)

    def populate(self) -> None:
        self._list_box.clear_widgets()

        recent = self._storage.recent
        self._add_section_label("RECENT")
        if recent:
            for item in recent:
                self._add_pdf_row(item, removable=True)
        else:
            empty = Label(
                text="No recent PDFs yet. Tap Open PDF to pick one from your device.",
                size_hint_y=None,
                height=dp(48),
                font_size=sp(12),
                color=MUTED_COLOR,
                halign="left",
                valign="middle",
            )
            empty.bind(size=lambda inst, val: setattr(inst, "text_size", val))
            self._list_box.add_widget(empty)

        local_pdfs = list_local_library_pdfs(self._library_dirs)
        self._add_section_label("LOCAL LIBRARY FOLDER")
        if local_pdfs:
            for item in local_pdfs:
                self._add_pdf_row(item, removable=False)
        else:
            folder_hint = (
                "No PDFs found in the app's private pdfs folder yet."
                if is_android()
                else f"Drop .pdf files into: {BASE_DIR / 'pdfs'}"
            )
            empty_lib = Label(
                text=folder_hint,
                size_hint_y=None,
                height=dp(48),
                font_size=sp(12),
                color=MUTED_COLOR,
                halign="left",
                valign="middle",
            )
            empty_lib.bind(size=lambda inst, val: setattr(inst, "text_size", val))
            self._list_box.add_widget(empty_lib)


# ---------------------------------------------------------------------------
# Desktop File Chooser Modal
# ---------------------------------------------------------------------------
class DesktopFileChooserModal(ModalView):
    """Lightweight offline PDF picker for Windows / macOS / Linux testing."""

    def __init__(self, start_path: Path, on_picked: Callable[[str, str, int], None], **kwargs) -> None:
        kwargs.setdefault("size_hint", (0.94, 0.88))
        kwargs.setdefault("background", "")
        kwargs.setdefault("background_color", (0, 0, 0, 0))
        kwargs.setdefault("overlay_color", (0, 0, 0, 0.62))
        super().__init__(**kwargs)

        self._on_picked = on_picked

        root = PanelBox(
            bg_color=SURFACE_COLOR,
            radius_dp=16,
            border=True,
            orientation="vertical",
            padding=dp(14),
            spacing=dp(10),
        )
        root.add_widget(
            Label(
                text="Choose a PDF file",
                size_hint_y=None,
                height=dp(32),
                font_size=sp(16),
                bold=True,
                color=TEXT_COLOR,
                halign="left",
                valign="middle",
            )
        )

        self._chooser = FileChooserListView(path=str(start_path), filters=["*.pdf", "*.PDF"])
        self._chooser.bind(on_submit=self._on_submit)
        root.add_widget(self._chooser)

        actions = BoxLayout(size_hint_y=None, height=dp(42), spacing=dp(8))
        cancel_btn = RoundedButton(text="Cancel", bg_color=BG_COLOR)
        cancel_btn.bind(on_release=lambda *_: self.dismiss())
        open_btn = RoundedButton(
            text="Open",
            bg_color=ACCENT_COLOR,
            down_color=ACCENT_COLOR,
            text_color=ACCENT_TEXT_COLOR,
            border=False,
            bold=True,
        )
        open_btn.bind(on_release=self._open_selected)
        actions.add_widget(cancel_btn)
        actions.add_widget(open_btn)
        root.add_widget(actions)

        self.add_widget(root)

    def _on_submit(self, _chooser, selection, _touch) -> None:
        if selection:
            self._finish(selection[0])

    def _open_selected(self, *_args) -> None:
        if self._chooser.selection:
            self._finish(self._chooser.selection[0])

    def _finish(self, path_str: str) -> None:
        p = Path(path_str)
        if p.is_file():
            size = p.stat().st_size
            self.dismiss()
            self._on_picked(str(p.resolve()), p.name, size)


# ---------------------------------------------------------------------------
# Main Kivy Application
# ---------------------------------------------------------------------------
class PocketPdfApp(App):
    title = "Pocket PDF"
    doc_title = StringProperty("Pocket PDF")
    night_mode = BooleanProperty(False)

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._doc: PdfDocument | None = None
        self._doc_lock = threading.Lock()
        self._render_seq = 0
        self._page_index = 0
        self._page_count = 0
        self._scale = 1.0
        self._fit_width = True
        self._rotation = 0
        self._resize_event = None
        self._toast_event = None
        self._android_picker = AndroidFilePicker()
        self._active_modal: ModalView | None = None
        self._storage: AppStorage | None = None
        self._library_dirs: list[Path] = []
        self._page_image: Image | None = None

    def build(self):
        Window.clearcolor = BG_COLOR
        Window.bind(size=self._on_window_resize, on_keyboard=self._on_keyboard)

        self._storage = AppStorage(self.user_data_dir)
        self.night_mode = self._storage.night_mode
        self._library_dirs = self._collect_library_dirs()

        if is_android():
            set_system_bar_colors("#0f172a")

        # Root container with floating toast overlay
        self._root_float = FloatLayout()
        shell = BoxLayout(orientation="vertical", size_hint=(1, 1))

        # --- Top toolbar ---
        topbar = PanelBox(
            bg_color=SURFACE_COLOR,
            size_hint_y=None,
            height=dp(54),
            padding=(dp(12), dp(8)),
            spacing=dp(8),
        )
        self._title_label = Label(
            text=self.doc_title,
            font_size=sp(15),
            bold=True,
            color=TEXT_COLOR,
            halign="left",
            valign="middle",
            shorten=True,
            shorten_from="right",
        )
        self._title_label.bind(size=lambda inst, val: setattr(inst, "text_size", val))
        topbar.add_widget(self._title_label)

        open_btn = RoundedButton(
            text="Open PDF",
            size_hint=(None, 1),
            width=dp(90),
            bg_color=ACCENT_COLOR,
            down_color=ACCENT_COLOR,
            text_color=ACCENT_TEXT_COLOR,
            border=False,
            bold=True,
        )
        open_btn.bind(on_release=lambda *_: self.prompt_open_pdf())
        topbar.add_widget(open_btn)

        lib_btn = RoundedButton(text="Library", size_hint=(None, 1), width=dp(74), bg_color=BG_COLOR)
        lib_btn.bind(on_release=lambda *_: self.open_library())
        topbar.add_widget(lib_btn)
        shell.add_widget(topbar)

        # --- Center viewer area ---
        self._viewer_host = FloatLayout()

        # Welcome / empty state card
        self._empty_anchor = AnchorLayout(anchor_x="center", anchor_y="center", padding=dp(20))
        empty_card = PanelBox(
            bg_color=SURFACE_COLOR,
            radius_dp=16,
            border=True,
            orientation="vertical",
            size_hint=(None, None),
            width=min(dp(340), max(dp(260), Window.width - dp(40))),
            height=dp(230),
            padding=dp(22),
            spacing=dp(12),
        )
        empty_card.add_widget(
            Label(text="Pocket PDF", font_size=sp(21), bold=True, color=TEXT_COLOR, size_hint_y=None, height=dp(32))
        )
        backend_note = (
            "100% offline. Files open straight from your phone using Android's built-in PDF renderer."
            if is_android()
            else (
                f"Offline desktop preview ready (engine: {get_available_backend()})."
                if get_available_backend() != "none"
                else "No desktop PDF engine installed yet (pip install pymupdf). Android uses built-in PdfRenderer."
            )
        )
        desc = Label(
            text=backend_note,
            font_size=sp(13),
            color=MUTED_COLOR,
            halign="center",
            valign="middle",
        )
        desc.bind(size=lambda inst, val: setattr(inst, "text_size", val))
        empty_card.add_widget(desc)

        empty_actions = BoxLayout(size_hint_y=None, height=dp(42), spacing=dp(10))
        choose_btn = RoundedButton(
            text="Choose PDF",
            bg_color=ACCENT_COLOR,
            down_color=ACCENT_COLOR,
            text_color=ACCENT_TEXT_COLOR,
            border=False,
            bold=True,
        )
        choose_btn.bind(on_release=lambda *_: self.prompt_open_pdf())
        empty_lib_btn = RoundedButton(text="Open Library", bg_color=BG_COLOR)
        empty_lib_btn.bind(on_release=lambda *_: self.open_library())
        empty_actions.add_widget(choose_btn)
        empty_actions.add_widget(empty_lib_btn)
        empty_card.add_widget(empty_actions)
        self._empty_card = empty_card
        self._empty_anchor.add_widget(empty_card)

        # PDF scroll viewer
        self._scroll = PdfScrollView(
            on_swipe=self._handle_swipe,
            on_pinch_zoom=self._handle_pinch_zoom,
            on_double_tap=self._handle_double_tap,
            is_fit_width=lambda: self._fit_width,
        )
        self._page_container = AnchorLayout(
            anchor_x="center",
            anchor_y="top",
            size_hint=(None, None),
            padding=(dp(10), dp(12), dp(10), dp(16)),
        )
        self._page_image = Image(size_hint=(None, None), fit_mode="contain")
        self._page_container.add_widget(self._page_image)
        self._scroll.add_widget(self._page_container)
        self._scroll.opacity = 0.0
        self._scroll.disabled = True

        self._viewer_host.add_widget(self._scroll)
        self._viewer_host.add_widget(self._empty_anchor)
        shell.add_widget(self._viewer_host)

        # --- Bottom toolbar (2 compact touch-friendly rows on phones, 1 row on wide screens) ---
        self._bottombar = PanelBox(
            bg_color=SURFACE_COLOR,
            orientation="vertical",
            size_hint_y=None,
            height=dp(96),
            padding=(dp(10), dp(6)),
            spacing=dp(6),
        )
        self._nav_group = BoxLayout(spacing=dp(6), size_hint_y=None, height=dp(39))
        self._tools_group = BoxLayout(spacing=dp(6), size_hint_y=None, height=dp(39))

        self._prev_btn = RoundedButton(text="< Prev", bg_color=BG_COLOR)
        self._prev_btn.bind(on_release=lambda *_: self.go_to_page(self._page_index - 1))

        self._page_input = TextInput(
            text="0",
            multiline=False,
            input_filter="int",
            halign="center",
            font_size=sp(13),
            size_hint=(None, 1),
            width=dp(56),
            background_normal="",
            background_active="",
            background_color=BG_COLOR,
            foreground_color=TEXT_COLOR,
            cursor_color=ACCENT_COLOR,
            padding=(dp(4), dp(9)),
        )
        self._page_input.bind(on_text_validate=self._on_page_input_submit)

        self._page_count_lbl = Label(
            text="/ 0",
            size_hint=(None, 1),
            width=dp(52),
            font_size=sp(13),
            color=MUTED_COLOR,
            halign="left",
            valign="middle",
        )
        self._next_btn = RoundedButton(text="Next >", bg_color=BG_COLOR)
        self._next_btn.bind(on_release=lambda *_: self.go_to_page(self._page_index + 1))

        self._nav_group.add_widget(self._prev_btn)
        self._nav_group.add_widget(self._page_input)
        self._nav_group.add_widget(self._page_count_lbl)
        self._nav_group.add_widget(self._next_btn)

        self._zoom_out_btn = RoundedButton(text="-", bg_color=BG_COLOR)
        self._zoom_out_btn.bind(on_release=lambda *_: self.adjust_zoom(-ZOOM_STEP))
        self._fit_btn = RoundedButton(text="Fit", bg_color=BG_COLOR)
        self._fit_btn.bind(on_release=lambda *_: self.fit_to_width())
        self._zoom_in_btn = RoundedButton(text="+", bg_color=BG_COLOR)
        self._zoom_in_btn.bind(on_release=lambda *_: self.adjust_zoom(ZOOM_STEP))
        self._rotate_btn = RoundedButton(text="Rot", bg_color=BG_COLOR)
        self._rotate_btn.bind(on_release=lambda *_: self.rotate_page())
        self._night_btn = RoundedButton(text="Dark", bg_color=BG_COLOR)
        self._night_btn.bind(on_release=lambda *_: self.toggle_night_mode())
        self._night_btn.set_selected(self.night_mode)

        self._tools_group.add_widget(self._zoom_out_btn)
        self._tools_group.add_widget(self._fit_btn)
        self._tools_group.add_widget(self._zoom_in_btn)
        self._tools_group.add_widget(self._rotate_btn)
        self._tools_group.add_widget(self._night_btn)

        self._bottombar.add_widget(self._nav_group)
        self._bottombar.add_widget(self._tools_group)
        shell.add_widget(self._bottombar)

        self._root_float.add_widget(shell)

        # Floating toast pill
        self._toast = ToastBanner(pos_hint={"center_x": 0.5, "top": 0.89})
        self._root_float.add_widget(self._toast)

        self._update_controls()
        Clock.schedule_once(lambda *_: self._reflow_bottombar(), 0)
        return self._root_float

    def on_start(self) -> None:
        if is_android():
            bind_new_intent(lambda s, n, sz: Clock.schedule_once(lambda *_: self.open_pdf(s, n, sz), 0))
            launch = get_launch_intent_pdf()
            if launch is not None:
                Clock.schedule_once(lambda *_: self.open_pdf(*launch), 0.1)

    def on_stop(self) -> None:
        self._close_current_doc()

    def _collect_library_dirs(self) -> list[Path]:
        dirs: list[Path] = []
        if is_android():
            dirs.extend(get_android_library_dirs())
        else:
            dirs.append(BASE_DIR / "pdfs")
        return dirs

    def _reflow_bottombar(self) -> None:
        wide = Window.width >= dp(640)
        self._bottombar.clear_widgets()
        if self._nav_group.parent is not None:
            self._nav_group.parent.remove_widget(self._nav_group)
        if self._tools_group.parent is not None:
            self._tools_group.parent.remove_widget(self._tools_group)

        if wide:
            self._bottombar.orientation = "horizontal"
            self._bottombar.height = dp(52)
            self._nav_group.size_hint_x = 0.44
            self._tools_group.size_hint_x = 0.56
            self._bottombar.add_widget(self._nav_group)
            self._bottombar.add_widget(self._tools_group)
        else:
            self._bottombar.orientation = "vertical"
            self._bottombar.height = dp(96)
            self._nav_group.size_hint_x = 1.0
            self._tools_group.size_hint_x = 1.0
            self._bottombar.add_widget(self._nav_group)
            self._bottombar.add_widget(self._tools_group)

        self._empty_card.width = min(dp(340), max(dp(260), Window.width - dp(40)))

    def show_toast(self, message: str, duration: float = 1.8) -> None:
        if self._toast_event is not None:
            self._toast_event.cancel()
        self._toast.text = message
        self._toast.opacity = 1.0
        self._toast_event = Clock.schedule_once(self._hide_toast, duration)

    def _hide_toast(self, *_args) -> None:
        self._toast.opacity = 0.0
        self._toast_event = None

    def _update_controls(self) -> None:
        has_doc = self._doc is not None and self._page_count > 0
        self._prev_btn.disabled = not has_doc or self._page_index <= 0
        self._next_btn.disabled = not has_doc or self._page_index >= self._page_count - 1
        self._page_input.disabled = not has_doc
        self._zoom_out_btn.disabled = not has_doc
        self._zoom_in_btn.disabled = not has_doc
        self._fit_btn.disabled = not has_doc
        self._rotate_btn.disabled = not has_doc
        self._fit_btn.set_selected(has_doc and self._fit_width)
        self._night_btn.set_selected(self.night_mode)
        self._night_btn.text = "Light" if self.night_mode else "Dark"
        self._page_input.text = str(self._page_index + 1) if has_doc else "0"
        self._page_count_lbl.text = f"/ {self._page_count}" if has_doc else "/ 0"

    # ------------------------------------------------------------------
    # Opening files & Library
    # ------------------------------------------------------------------
    def prompt_open_pdf(self) -> None:
        if is_android():
            fallback_dir = self._library_dirs[0] if self._library_dirs else Path(self.user_data_dir) / "pdfs"
            started = self._android_picker.open(
                on_picked=lambda s, n, sz: Clock.schedule_once(lambda *_: self.open_pdf(s, n, sz), 0),
                on_error=lambda msg: Clock.schedule_once(lambda *_: self.show_toast(msg, 3.2), 0),
                fallback_dir=fallback_dir,
            )
            if started:
                return

        default_dir = BASE_DIR / "pdfs"
        if not default_dir.is_dir() or not any(default_dir.glob("*.pdf")):
            home = Path.home()
            default_dir = home / "Documents" if (home / "Documents").is_dir() else home

        modal = DesktopFileChooserModal(start_path=default_dir, on_picked=self.open_pdf)
        self._track_modal(modal)
        modal.open()

    def open_library(self) -> None:
        if self._storage is None:
            return
        modal = LibraryModal(
            storage=self._storage,
            library_dirs=self._library_dirs,
            on_select=self.open_pdf,
        )
        self._track_modal(modal)
        modal.open()

    def _track_modal(self, modal: ModalView) -> None:
        self._active_modal = modal
        modal.bind(on_dismiss=lambda *_: self._clear_modal(modal))

    def _clear_modal(self, modal: ModalView) -> None:
        if self._active_modal is modal:
            self._active_modal = None

    def _close_current_doc(self) -> None:
        with self._doc_lock:
            doc = self._doc
            self._doc = None
            if doc is not None:
                doc.close()

    def open_pdf(self, source: str, name: str | None = None, size_bytes: int = 0) -> None:
        self.show_toast("Opening PDF...", duration=4.0)

        def _worker() -> None:
            try:
                new_doc = open_pdf_document(source, name=name)
            except PdfEngineError as exc:
                Clock.schedule_once(lambda *_, msg=str(exc): self.show_toast(msg, 4.0), 0)
                return
            except Exception as exc:
                Clock.schedule_once(
                    lambda *_, msg=f"Could not open PDF: {exc}": self.show_toast(msg, 3.5), 0
                )
                return

            if new_doc.page_count <= 0:
                new_doc.close()
                Clock.schedule_once(lambda *_: self.show_toast("This PDF has no pages.", 3.0), 0)
                return

            Clock.schedule_once(lambda *_: self._finish_open_pdf(new_doc, size_bytes), 0)

        threading.Thread(target=_worker, daemon=True).start()

    def _finish_open_pdf(self, new_doc: PdfDocument, size_bytes: int) -> None:
        self._close_current_doc()
        self._doc = new_doc
        self._page_count = new_doc.page_count
        self._rotation = 0
        self._fit_width = True

        saved_page = self._storage.get_last_page(new_doc.source) if self._storage else 0
        self._page_index = max(0, min(saved_page, self._page_count - 1))

        if self._storage:
            self._storage.record_opened(
                source=new_doc.source,
                name=new_doc.name,
                page_count=self._page_count,
                last_page=self._page_index,
                size_bytes=size_bytes,
            )

        self.doc_title = new_doc.name
        self._title_label.text = new_doc.name
        self._empty_anchor.opacity = 0.0
        self._empty_anchor.disabled = True
        self._scroll.opacity = 1.0
        self._scroll.disabled = False

        self._update_controls()
        self._schedule_render(reset_scroll=True)
        resumed = f" (resumed p. {self._page_index + 1})" if self._page_index > 0 else ""
        self.show_toast(f"Loaded {self._page_count} page(s){resumed}")

    # ------------------------------------------------------------------
    # Navigation, Zoom, Rotate, Night Mode
    # ------------------------------------------------------------------
    def go_to_page(self, index: int) -> None:
        if self._doc is None or self._page_count <= 0:
            return
        clamped = max(0, min(int(index), self._page_count - 1))
        if clamped == self._page_index:
            self._update_controls()
            return
        self._page_index = clamped
        if self._storage:
            self._storage.update_progress(self._doc.source, self._page_index, self._page_count)
        self._update_controls()
        self._schedule_render(reset_scroll=True)

    def _on_page_input_submit(self, instance: TextInput) -> None:
        text = instance.text.strip()
        if not text:
            self._update_controls()
            return
        try:
            target = int(text) - 1
        except ValueError:
            self._update_controls()
            return
        self.go_to_page(target)

    def adjust_zoom(self, delta: float) -> None:
        if self._doc is None:
            return
        self._fit_width = False
        self._scale = max(MIN_ZOOM, min(self._scale + delta, MAX_ZOOM))
        self._update_controls()
        self._schedule_render(reset_scroll=False)
        self.show_toast(f"{int(round(self._scale * 100))}%", 0.9)

    def fit_to_width(self) -> None:
        if self._doc is None:
            return
        self._fit_width = True
        self._update_controls()
        self._schedule_render(reset_scroll=False)

    def rotate_page(self) -> None:
        if self._doc is None:
            return
        self._rotation = normalize_rotation(self._rotation + 90)
        self._schedule_render(reset_scroll=True)
        self.show_toast(f"Rotated {self._rotation} deg", 0.9)

    def toggle_night_mode(self) -> None:
        self.night_mode = not self.night_mode
        if self._storage:
            self._storage.set_night_mode(self.night_mode)
        self._update_controls()
        if self._doc is not None:
            self._schedule_render(reset_scroll=False)
        self.show_toast("Dark pages on" if self.night_mode else "Light pages on", 1.1)

    def _handle_swipe(self, direction: int) -> None:
        self.go_to_page(self._page_index + direction)

    def _handle_pinch_zoom(self, ratio: float) -> None:
        if self._doc is None:
            return
        self._fit_width = False
        self._scale = max(MIN_ZOOM, min(self._scale * ratio, MAX_ZOOM))
        self._update_controls()
        self._schedule_render(reset_scroll=False)
        self.show_toast(f"{int(round(self._scale * 100))}%", 0.9)

    def _handle_double_tap(self) -> None:
        if self._doc is None:
            return
        if self._fit_width:
            self._fit_width = False
            self._scale = min(MAX_ZOOM, self._scale * 1.8)
            self._update_controls()
            self._schedule_render(reset_scroll=False)
            self.show_toast(f"{int(round(self._scale * 100))}%", 0.9)
        else:
            self.fit_to_width()

    # ------------------------------------------------------------------
    # Rendering pipeline (single locked worker, main-thread texture upload)
    # ------------------------------------------------------------------
    def _schedule_render(self, reset_scroll: bool = False) -> None:
        if self._doc is None:
            return

        self._render_seq += 1
        seq = self._render_seq
        page_index = self._page_index
        rotation = self._rotation
        night_mode = self.night_mode
        fit_width = self._fit_width
        requested_scale = self._scale
        available_w = max(dp(200), self._viewer_host.width - dp(20))

        def _worker() -> None:
            with self._doc_lock:
                doc = self._doc
                if doc is None or seq != self._render_seq:
                    return
                try:
                    page_w, _page_h = doc.get_page_size(page_index, rotation)
                    eff_scale = (
                        max(MIN_ZOOM, min(available_w / max(1.0, page_w), MAX_ZOOM))
                        if fit_width
                        else requested_scale
                    )
                    rendered = doc.render_page(
                        page_index=page_index,
                        scale=eff_scale,
                        rotation=rotation,
                        night_mode=night_mode,
                    )
                except Exception as exc:
                    Clock.schedule_once(
                        lambda *_, msg=f"Render error: {exc}": self.show_toast(msg, 3.0), 0
                    )
                    return

            Clock.schedule_once(
                lambda *_: self._apply_rendered_page(seq, rendered, eff_scale, reset_scroll), 0
            )

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_rendered_page(
        self,
        seq: int,
        rendered: RenderedPage,
        scale: float,
        reset_scroll: bool,
    ) -> None:
        if seq != self._render_seq or self._page_image is None:
            return

        self._scale = scale
        texture: Texture | None = None
        if rendered.image_path:
            texture = CoreImage(rendered.image_path, nocache=True).texture
        elif rendered.rgba_bytes is not None:
            texture = Texture.create(size=(rendered.width, rendered.height), colorfmt=rendered.colorfmt)
            texture.blit_buffer(rendered.rgba_bytes, colorfmt=rendered.colorfmt, bufferfmt="ubyte")
            texture.flip_vertical()

        if texture is None:
            return

        self._page_image.texture = texture
        self._page_image.size = (rendered.width, rendered.height)

        container_w = max(self._scroll.width, rendered.width + dp(20))
        container_h = max(self._scroll.height, rendered.height + dp(28))
        self._page_container.size = (container_w, container_h)

        if reset_scroll:
            self._scroll.scroll_y = 1.0
            self._scroll.scroll_x = 0.5 if rendered.width <= self._scroll.width else 0.0

    # ------------------------------------------------------------------
    # Window resize & keyboard / Android Back button handling
    # ------------------------------------------------------------------
    def _on_window_resize(self, *_args) -> None:
        self._reflow_bottombar()
        if self._doc is None or not self._fit_width:
            return
        if self._resize_event is not None:
            self._resize_event.cancel()
        self._resize_event = Clock.schedule_once(lambda *_: self._schedule_render(reset_scroll=False), 0.18)

    def _on_keyboard(self, _window, key: int, _scancode, _codepoint, _modifiers) -> bool:
        # Escape / Android hardware Back button closes active modal first
        if key == 27:
            if self._active_modal is not None:
                self._active_modal.dismiss()
                return True
            return False

        # Ignore shortcuts while typing in the page jump input
        if self._page_input.focus:
            return False

        if key == 276 or key == 280:  # Left / PageUp
            self.go_to_page(self._page_index - 1)
            return True
        if key == 275 or key == 281 or key == 32:  # Right / PageDown / Space
            self.go_to_page(self._page_index + 1)
            return True
        if key in (43, 61):  # + / =
            self.adjust_zoom(ZOOM_STEP)
            return True
        if key == 45:  # -
            self.adjust_zoom(-ZOOM_STEP)
            return True
        if key == ord("f"):
            self.fit_to_width()
            return True
        if key == ord("r"):
            self.rotate_page()
            return True
        if key == ord("n"):
            self.toggle_night_mode()
            return True
        if key == ord("o"):
            self.prompt_open_pdf()
            return True
        if key == ord("l"):
            self.open_library()
            return True
        return False


if __name__ == "__main__":
    PocketPdfApp().run()
