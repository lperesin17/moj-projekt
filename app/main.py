"""Zagon aplikacije Value Bot: lokalni strežnik + okno (pywebview) ali brskalnik kot rezerva."""

from __future__ import annotations

import sys
import time
import urllib.request
import webbrowser

from app.server import start_server


def selftest() -> int:
    """Preveri, da se aplikacija zažene (uporablja ga gradnja na GitHubu)."""
    httpd, url = start_server()
    with urllib.request.urlopen(url + "api/health", timeout=5) as r:
        ok = r.status == 200
    with urllib.request.urlopen(url, timeout=5) as r:
        ok = ok and b"Value Bot" in r.read()
    import anthropic  # noqa: F401 – preveri, da je paket vključen
    from value_bot import pipeline  # noqa: F401
    httpd.shutdown()
    print("SELFTEST OK" if ok else "SELFTEST FAIL")
    return 0 if ok else 1


def main() -> int:
    if "--selftest" in sys.argv:
        return selftest()
    httpd, url = start_server()
    try:
        import webview  # pywebview
    except ImportError:
        webview = None
    if webview is not None and "--browser" not in sys.argv:
        webview.create_window("Value Bot", url, width=1280, height=900, min_size=(800, 600))
        webview.start()
    else:
        webbrowser.open(url)
        print(f"Value Bot teče na {url} (Ctrl+C za izhod)")
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
    httpd.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
