"""Simple, lightweight, zero-dependency PDF viewer server.

Works on:
  - Windows / macOS / Linux (for testing & local use)
  - Android via Termux (pkg install python) or over Wi-Fi from your PC

Run:
    python app.py
    python app.py --port 8080
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import socket
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

# ---------------------------------------------------------------------------
# Easy-to-edit settings
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
PDFS_DIR = BASE_DIR / "pdfs"
DEFAULT_HOST = "0.0.0.0"  # Allows phones on the same Wi-Fi to connect
DEFAULT_PORT = 8000

# Ensure modern MIME types are registered consistently on Windows
mimetypes.add_type("application/manifest+json", ".json")
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("application/pdf", ".pdf")


def get_local_ip() -> str:
    """Return this machine's Wi-Fi/LAN IP address (best effort)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def list_library_pdfs() -> list[dict[str, object]]:
    """List PDF files stored in the ./pdfs folder."""
    if not PDFS_DIR.exists():
        return []

    items = []
    for path in sorted(PDFS_DIR.iterdir(), key=lambda p: p.name.lower()):
        if path.is_file() and path.suffix.lower() == ".pdf":
            items.append(
                {
                    "name": path.name,
                    "size_kb": round(path.stat().st_size / 1024, 1),
                    "url": f"/pdfs/{quote(path.name)}",
                }
            )
    return items


class PdfViewerHandler(SimpleHTTPRequestHandler):
    """Serves the viewer UI and safely exposes files inside ./pdfs."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(STATIC_DIR), **kwargs)

    def do_GET(self) -> None:
        parsed_path = urlparse(self.path).path

        # API: list PDFs saved in the local ./pdfs folder
        if parsed_path == "/api/pdfs":
            self._send_json({"pdfs": list_library_pdfs()})
            return

        # Serve a PDF from ./pdfs (with path-traversal protection)
        if parsed_path.startswith("/pdfs/"):
            self._serve_pdf(parsed_path.removeprefix("/pdfs/"))
            return

        # Serve static UI files (index.html, manifest.json, sw.js, icon.svg)
        super().do_GET()

    def _send_json(self, data: dict, status: int = 200) -> None:
        payload = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def _serve_pdf(self, raw_name: str) -> None:
        filename = unquote(raw_name)
        pdfs_root = PDFS_DIR.resolve()
        target = (pdfs_root / filename).resolve()

        # Block attempts to escape the ./pdfs folder (e.g. "../secret.pdf")
        if not target.is_relative_to(pdfs_root) or not target.is_file():
            self.send_error(404, "PDF not found")
            return
        if target.suffix.lower() != ".pdf":
            self.send_error(403, "Only .pdf files can be served")
            return

        size = target.stat().st_size
        self.send_response(200)
        self.send_header("Content-Type", "application/pdf")
        self.send_header("Content-Length", str(size))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()

        with target.open("rb") as f:
            while chunk := f.read(64 * 1024):
                self.wfile.write(chunk)

    def log_message(self, format: str, *args) -> None:
        """Keep console logs short and easy to read."""
        print(f"[{self.log_date_time_string()}] {format % args}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Lightweight PDF Viewer Server")
    parser.add_argument("--host", default=DEFAULT_HOST, help="Bind address (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="Port number (default: 8000)")
    args = parser.parse_args()

    STATIC_DIR.mkdir(exist_ok=True)
    PDFS_DIR.mkdir(exist_ok=True)

    server = ThreadingHTTPServer((args.host, args.port), PdfViewerHandler)
    lan_ip = get_local_ip()

    print("=" * 52)
    print("  Pocket PDF Viewer is running!")
    print("=" * 52)
    print(f"  On this PC:       http://localhost:{args.port}")
    print(f"  On your Android:  http://{lan_ip}:{args.port}")
    print(f"  Library folder:   {PDFS_DIR}")
    print("  Press Ctrl+C to stop.")
    print("=" * 52)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
