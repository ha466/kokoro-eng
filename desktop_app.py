"""
desktop_app.py — Native desktop wrapper around the Kokoro TTS server.

Starts the FastAPI server in a background thread on a free port,
then opens a native OS window pointing at the UI. Closing the window
shuts everything down. Designed to be packaged with PyInstaller.
"""

from __future__ import annotations

import argparse
import logging
import os
import socket
import sys
import threading
import time
from pathlib import Path

# When frozen, make sure cwd is next to the exe so the voices/ folder
# and any logs end up in a sensible place.
if getattr(sys, "frozen", False):
    os.chdir(Path(sys.executable).parent)

# Set a default log level before importing server so its module-level
# config still wins.
logging.basicConfig(level=logging.INFO)
log = logging.getLogger("kokoro-desktop")


def _find_free_port(preferred: int = 8880) -> int:
    """Return preferred port if free, else an OS-assigned free port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", preferred))
            return preferred
        except OSError:
            pass
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_for_server(url: str, timeout: float = 60.0) -> bool:
    import urllib.request
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(0.3)
    return False


def _run_server(host: str, port: int) -> None:
    import uvicorn
    from server import app
    uvicorn.run(app, host=host, port=port, log_level="info", access_log=False)


def main() -> int:
    parser = argparse.ArgumentParser(description="Kokoro TTS desktop app")
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "8880")))
    parser.add_argument("--host", default=os.getenv("HOST", "127.0.0.1"))
    parser.add_argument("--no-window", action="store_true",
                        help="Run as a headless server (no native window)")
    parser.add_argument("--browser", action="store_true",
                        help="Open in default web browser instead of native window")
    args = parser.parse_args()

    port = _find_free_port(args.port)
    url = f"http://{args.host}:{port}"

    log.info("Starting server on %s …", url)
    server_thread = threading.Thread(
        target=_run_server, args=(args.host, port), daemon=True
    )
    server_thread.start()

    log.info("Waiting for server to become ready …")
    if not _wait_for_server(f"{url}/health", timeout=120):
        log.error("Server failed to start within 120 seconds")
        return 1
    log.info("Server is ready")

    if args.no_window:
        log.info("Headless mode — press Ctrl+C to stop")
        try:
            while server_thread.is_alive():
                server_thread.join(timeout=1.0)
        except KeyboardInterrupt:
            log.info("Stopping …")
        return 0

    if args.browser:
        import webbrowser
        webbrowser.open(url)
        log.info("Opened in browser. Close this terminal to stop.")
        try:
            while server_thread.is_alive():
                server_thread.join(timeout=1.0)
        except KeyboardInterrupt:
            pass
        return 0

    # Native window via pywebview
    try:
        import webview
    except ImportError:
        log.warning("pywebview not installed — falling back to default browser")
        import webbrowser
        webbrowser.open(url)
        try:
            while server_thread.is_alive():
                server_thread.join(timeout=1.0)
        except KeyboardInterrupt:
            pass
        return 0

    webview.create_window(
        "Kokoro TTS",
        url,
        width=1100,
        height=820,
        min_size=(800, 600),
    )
    webview.start()  # blocks until window closes
    log.info("Window closed, exiting")
    return 0


if __name__ == "__main__":
    sys.exit(main())
