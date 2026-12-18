[app]

# (str) Title of your application
title = Pocket PDF

# (str) Package name
package.name = pocketpdf

# (str) Package domain (needed for android/ios packaging)
package.domain = org.pocketpdf

# (str) Source code where the main.py live
source.dir = .

# (list) Source files to include (only Python files for a tiny APK!)
source.include_exts = py,png,jpg,kv,atlas

# (list) Source files to exclude
source.exclude_dirs = tests,bin,.buildozer,.venv,.venv-apk,.github,static,pdfs,assets,__pycache__,.git
source.exclude_patterns = app.py,README.md,requirements.txt,test_*.py

# (str) Application versioning
version = 1.0.0

# (list) Application requirements
# Intentionally minimal: NO numpy, NO pillow, NO pymupdf, NO pdf.js.
# On Android, PDFs render natively via android.graphics.pdf.PdfRenderer.
requirements = python3,kivy,pyjnius

# (list) Supported orientations
orientation = all

# (bool) Indicate if the application should be fullscreen or not
fullscreen = 0

# (str) Presplash background color (matches Pocket PDF dark theme)
android.presplash_color = #0f172a

# (list) Permissions
# Empty on purpose: ACTION_OPEN_DOCUMENT uses Android's built-in file picker,
# so no broad storage permission prompts are required on Android 10+.
# For legacy Android 9 and below, you may optionally add:
# android.permissions = READ_EXTERNAL_STORAGE

# (int) Target Android API
android.api = 34

# (int) Minimum API your APK/AAB will support (PdfRenderer requires API 21+)
android.minapi = 24

# (str) Android NDK API to use
android.ndk_api = 24

# (str) Pin python-for-Android to Python 3.11 for compatibility with pip < 26
android.p4a_commit = 6b66944a2f51e0c848c7ac51e04a771324067ecc

# (list) The Android archs to build for
android.archs = arm64-v8a,armeabi-v7a

# (bool) Allow backup of recent files / reading progress
android.allow_backup = True

# (str) XML file registering "Open with Pocket PDF" for .pdf files
android.manifest.intent_filters = android_intent_filters.xml

# (str) Launch mode so opening another PDF reuses the running app window
android.manifest.launch_mode = singleTask

# (bool) Automatically accept Android SDK license agreements in CI/WSL
android.accept_sdk_license = True

[buildozer]

# (int) Log level (0 = error only, 1 = info, 2 = debug)
log_level = 2

# (int) Display warning if buildozer is run as root
warn_on_root = 1
