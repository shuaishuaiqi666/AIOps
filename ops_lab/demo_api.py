"""Lightweight upstream HTTP service for the AIOps monitoring lab.

Exposes:
  - GET /health     -> 200 OK
  - GET /metrics    -> Prometheus text exposition metrics
  - POST /boom/oom  -> Intentionally allocate memory to trigger OOMKilled (137)
"""

from http.server import BaseHTTPRequestHandler, HTTPServer
import os
import time

START_TIME = time.time()
REQ_TOTAL = 0
ERR_5XX_TOTAL = 0
LEAK_BUCKET: list[bytes] = []


def _read_rss_bytes() -> int:
    try:
        with open("/proc/self/statm", "r", encoding="utf-8") as fh:
            rss_pages = int(fh.read().split()[1])
        return rss_pages * os.sysconf("SC_PAGE_SIZE")
    except Exception:
        return 12 * 1024 * 1024


class DemoHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        global REQ_TOTAL, ERR_5XX_TOTAL
        REQ_TOTAL += 1
        if self.path == "/metrics":
            rss = _read_rss_bytes()
            body = (
                "# HELP demo_api_requests_total Total HTTP requests\n"
                "# TYPE demo_api_requests_total counter\n"
                f"demo_api_requests_total {REQ_TOTAL}\n"
                "# HELP demo_api_http_5xx_total Total 5xx responses\n"
                "# TYPE demo_api_http_5xx_total counter\n"
                f"demo_api_http_5xx_total {ERR_5XX_TOTAL}\n"
                "# HELP demo_api_memory_bytes Process resident memory bytes\n"
                "# TYPE demo_api_memory_bytes gauge\n"
                f"demo_api_memory_bytes {rss}\n"
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path == "/fail":
            ERR_5XX_TOTAL += 1
            self.send_response(500)
            self.end_headers()
            self.wfile.write(b'{"error": "simulated upstream failure"}\n')
            return

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"status": "ok", "service": "demo-api"}\n')

    def do_POST(self):  # noqa: N802
        if self.path == "/boom/oom":
            for _ in range(100):
                LEAK_BUCKET.append(b"x" * (4 * 1024 * 1024))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"allocated\n")
            return
        self.send_response(404)
        self.end_headers()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8001"))
    print(f"ops-demo-api listening on 0.0.0.0:{port}", flush=True)
    HTTPServer(("0.0.0.0", port), DemoHandler).serve_forever()
