# Pocket PDF (Offline Kivy App)

A lightweight, **100% offline** PDF reader written in Python with **Kivy**. It installs directly on your Android phone as a standalone `.apk` with **no server, no browser, and no internet connection required**.

## How It Stays Lightweight & Offline
- **On Android:** Renders PDFs directly on-device using Android's built-in `android.graphics.pdf.PdfRenderer` via `pyjnius` — so the APK only needs `python3,kivy,pyjnius` (no `numba`, no `pdf.js` CDN, no `PyMuPDF`/`PDFium` NDK cross-compile bloat).
- **On Desktop (PC testing):** Uses `pymupdf` (`fitz`) or `pypdfium2` automatically if installed.
- **No broad storage permission nag:** Uses Android's native document picker (`ACTION_OPEN_DOCUMENT`) with persistable read access (falling back to saving a local copy if the source app does not grant persistent access).
- **Open directly from other apps:** Registered in `android_intent_filters.xml` so tapping a `.pdf` in Files, Downloads, or WhatsApp offers **Open with Pocket PDF**.

## Project Structure

```text
N_viewer/
├── main.py                      # Kivy UI, touch gestures, keyboard shortcuts
├── pdf_engine.py                # Offline PDF renderer (Android PdfRenderer / PyMuPDF / pypdfium2)
├── android_bridge.py            # Android file picker, VIEW intents, theme bars (no-op on PC)
├── storage.py                   # Offline JSON store (recent PDFs, last read page, dark mode)
├── buildozer.spec               # Android APK build config (minimal: python3,kivy,pyjnius)
├── android_intent_filters.xml   # Registers "Open with Pocket PDF" for application/pdf
├── requirements.txt             # Optional desktop preview dependencies
├── pdfs/                        # Optional local folder scanned by Library on desktop
├── app.py                       # (Legacy) zero-dependency HTTP server version
└── static/                      # (Legacy) browser/PWA UI for app.py
```

## Features
- Open any PDF from phone storage offline (`Open PDF` button or `Open with Pocket PDF`)
- **Recent files & automatic resume** — remembers the last page you were reading for every PDF
- Local **Library** modal (`./pdfs` on PC, app's `files/pdfs` folder on Android)
- Touch gestures: **swipe left/right** to turn pages (at Fit width), **pinch-to-zoom**, and **double-tap** zoom toggle
- Buttons for Prev / Next, jump-to-page input, Zoom `−` / `Fit` / `+`, **Rotate 90°**, and **Dark pages** (fast native color-matrix inversion on Android)
- Responsive bottom toolbar (2 comfortable rows on narrow phones, 1 row on wide screens)
- Desktop keyboard shortcuts: `←`/`→` (or `Space`), `+`/`-`, `f` (Fit), `r` (Rotate), `n` (Dark mode), `o` (Open), `l` (Library), `Esc` (Close popup)

---

## 1. Test on Your Windows PC

> **Important:** Your PC currently has **Python 3.15.2**, and Kivy's pre-built Windows wheels currently support **Python 3.8–3.14**. Install **Python 3.13** (or 3.12 / 3.14) to run the Kivy preview locally on Windows.

```powershell
# Using Python 3.13 (or 3.12 / 3.14)
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py
```

---

## 2. Build the Standalone Android `.apk` (Buildozer)

Buildozer runs on **Linux** (on Windows, use **WSL2 Ubuntu**).

1. Inside Ubuntu / WSL2, install Buildozer and system build tools:
   ```bash
   sudo apt update
   sudo apt install -y git zip unzip openjdk-17-jdk python3-pip autoconf libtool pkg-config zlib1g-dev libncurses5-dev libncursesw5-dev libtinfo5 cmake libffi-dev libssl-dev
   pip3 install --user buildozer cython
   ```
2. Navigate to this folder (from WSL2, `D:\myfolio\N_viewer` is `/mnt/d/myfolio/N_viewer`) and copy it to your Linux home for faster builds:
   ```bash
   cp -r /mnt/d/myfolio/N_viewer ~/pocket_pdf
   cd ~/pocket_pdf
   buildozer -v android debug
   ```
3. The first build downloads the Android SDK/NDK and builds `python3`, `kivy`, and `pyjnius`. Later builds are much faster.
4. Copy the generated `.apk` from `bin/` to your Android phone and install it.

> **Tip:** Make sure `android.accept_sdk_license = True` stays set in `buildozer.spec` for unattended builds.

---

## 3. Customizing
- **Theme colors:** Edit `BG_COLOR`, `SURFACE_COLOR`, and `ACCENT_COLOR` near the top of `main.py`.
- **Zoom / memory guardrails:** Edit `MIN_ZOOM`, `MAX_ZOOM`, `ZOOM_STEP` in `main.py` and `MAX_TEXTURE_DIM` / `MAX_RENDER_PIXELS` in `pdf_engine.py`.
- **App icon / package name:** Update `title`, `package.name`, `package.domain`, or add `icon.filename = ...` (PNG) in `buildozer.spec`.
- **Legacy web server:** You can still run `python app.py` anytime if you want the old Wi-Fi/browser version.
