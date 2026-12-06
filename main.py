"""Entry-point launcher for ScholarStudio AI Report & Thesis Company."""

from __future__ import annotations

import threading
import time
import webbrowser

import uvicorn


def _open_browser_later(url: str) -> None:
    time.sleep(1.4)
    try:
        webbrowser.open(url)
    except Exception:
        pass


if __name__ == "__main__":
    host = "127.0.0.1"
    port = 8765
    url = f"http://{host}:{port}"
    print("=" * 64)
    print("  ScholarStudio AI — Công ty AI Viết Báo cáo & Luận văn")
    print(f"  Đang mở giao diện Web tại: {url}")
    print("  (Nhấn Ctrl + C tại cửa sổ này khi muốn tắt ứng dụng)")
    print("=" * 64)
    threading.Thread(target=_open_browser_later, args=(url,), daemon=True).start()
    uvicorn.run("backend.main:app", host=host, port=port, reload=False)
