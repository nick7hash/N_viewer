# Pocket PDF Viewer

A simple, lightweight, readable PDF viewer powered by a **zero-dependency Python server** and a mobile-first **PDF.js** UI.

## Why not Numba?
- **Numba** depends on LLVM (`llvmlite`), which does not ship Android builds — so it cannot be bundled into an Android app.
- Desktop C-extension PDF engines like `pymupdf` and `pypdfium2` also lack standard out-of-the-box Android wheels.
- **PDF.js** renders PDFs fast directly on the device using the browser/WebView canvas — so files you pick stay **100% local on your phone** (never uploaded to the server).

## Project Structure

```text
pdf_viewer/
├── app.py                # Tiny Python server (stdlib only — no pip installs!)
├── pdfs/                 # Optional: drop .pdf files here for the Library drawer
└── static/
    ├── index.html        # Entire UI, styles, and PDF controls (easy to edit)
    ├── manifest.json     # Android Home Screen / PWA app metadata
    ├── sw.js             # Service worker (offline cache on localhost / HTTPS)
    └── icon.svg          # App icon
```

### Easy places to customize
- **Port / host:** `DEFAULT_PORT` and `DEFAULT_HOST` at the top of `app.py`
- **Colors / night mode:** `:root` CSS variables at the top of `static/index.html`
- **Zoom step / limits:** `ZOOM_STEP`, `MIN_ZOOM`, `MAX_ZOOM` in `static/index.html`
- **PDF.js version:** `<script src="...">` and `PDFJS_WORKER_URL` in `static/index.html`

## Features
- Open any PDF from your phone or PC storage (stays local in memory)
- Optional **Library** drawer to browse PDFs placed in `pdfs/`
- Prev / Next buttons, jump-to-page input, and **swipe left/right** on touch screens
- Zoom `−` / `+` / `Fit` width, **Rotate 90°**, and **Night mode** (inverted dark pages)
- Drag & drop and keyboard arrows (`←`, `→`, `+`, `-`) on desktop

---

## 1. Test on Your Windows PC

```powershell
cd D:\myfolio\numba_test\pdf_viewer
python app.py
```

Open `http://localhost:8000` in your browser, then click **Open PDF** (or drop a PDF into `pdfs/` and click **Library**).

---

## 2. Test on Your Android Phone (Over Wi-Fi)

1. Connect your PC and Android phone to the **same Wi-Fi network**.
2. Run `python app.py` on your PC — it prints a line like:
   ```text
   On your Android:  http://192.168.1.25:8000
   ```
3. Open that URL in **Chrome on Android**.
4. Tap **Open PDF** to view any PDF stored on your phone, or tap **Library** for PDFs in your PC's `pdfs/` folder.

> If your phone can't connect, allow Python through Windows Defender Firewall for Private networks (or test port `8000`).

---

## 3. Install on Your Android Phone

### Option A: Fastest (No SDK, No APK Build) — Termux + Chrome
Runs the exact same Python app directly on your phone on `http://localhost:8000` (which also unlocks offline service-worker caching and full PWA install):

1. Install **Termux** from F-Droid or GitHub Releases (avoid the outdated Play Store version).
2. Inside Termux:
   ```bash
   pkg update && pkg install python -y
   ```
3. Copy the `pdf_viewer` folder to your phone (for example into `~/pdf_viewer`).
4. Run it:
   ```bash
   cd ~/pdf_viewer
   python app.py
   ```
5. Open `http://localhost:8000` in Chrome on your phone.
6. Tap **⋮ → Install app** (or **Add to Home screen**) to put **Pocket PDF** on your home screen like a standalone app.

> Tip: For `http://<PC-IP>:8000` over Wi-Fi, Chrome still lets you tap **⋮ → Add to Home screen** as a shortcut, though offline service-worker caching requires `localhost` or `https://`.

### Option B: Build a Real Standalone `.apk` (Optional — Flet)
If you want a single installable `.apk` file with no Termux needed, you can wrap this same `static/index.html` inside a **Flet** app using `flet-webview` (which uses Android's native WebView).

Things to know before starting:
- `flet-webview` works on **Android / iOS / Web / macOS**, **not** Windows desktop — so you test the UI via `app.py` (or `flet run --web`), then build for Android.
- Flet's Android runtime (`serious_python`) currently targets **Python 3.12–3.14** (not 3.15 yet), so use **Python 3.13** in a virtual environment for the APK build.
- The first `flet build apk` downloads **Flutter, OpenJDK 17, and the Android SDK** (several GB).

Steps:
```powershell
# 1. Install Python 3.13 (if not installed) and create a build venv
py -3.13 -m venv .venv-apk
.\.venv-apk\Scripts\Activate.ps1
pip install flet flet-webview

# 2. Create a minimal main.py that points ft.WebView at your hosted/bundled viewer
#    and add pyproject.toml with requires-python = ">=3.13,<3.14"

# 3. Build the Android APK
flet build apk --python-version 3.13

# 4. Copy the generated .apk from build/apk/ (or build/sapk/outputs/) to your phone and install it
```

---

## Quick Troubleshooting
- **"PDF.js failed to load"**: Make sure the device has internet access once so `pdf.min.js` and `pdf.worker.min.js` load from `cdnjs` (and get cached on `localhost`).
- **Port already in use**: Run `python app.py --port 8080`.
