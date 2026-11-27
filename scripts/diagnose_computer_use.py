"""Manual Windows POC. No real sites or accounts; one verified browser click."""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import sys
import threading
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.computer.adapters import BrowserAdapter, DesktopAdapter, computer_status


class Fixture(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/":
            body = b'<html><title>JARVIS POC</title><a href="/done">JARVIS test link</a></html>'
        elif self.path == "/done":
            body = b'<html><title>JARVIS POC OK</title><h1>Success</h1></html>'
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


def main():
    status = computer_status()
    print(json.dumps(status, ensure_ascii=False, indent=2), flush=True)
    if not status["ok"]:
        return 1
    windows = DesktopAdapter().list_windows()
    print(f"DESKTOP OK: {len(windows)} windows; titles omitted", flush=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    browser = None
    try:
        origin = f"http://127.0.0.1:{server.server_port}"
        browser = BrowserAdapter("jarvis-poc-" + uuid.uuid4().hex[:12], origin)
        t = time.perf_counter()
        browser.open_fixture()
        browser.snapshot_fixture()
        browser.click_fixture()
        print(f"BROWSER CLICK VERIFIED: {(time.perf_counter() - t)*1000:.0f} ms", flush=True)
    finally:
        try:
            if browser is not None:
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
    print("COMPUTER USE POC OK", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
