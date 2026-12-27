import json
import logging
import secrets
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

logger = logging.getLogger(__name__)


class FixtureSite:
    # Local own-site P4 fixture: loopback-only HTTP server simulating
    # selection, upload, submit, notification, acceptance and payment
    # endpoints with independent receipts. Never binds a public interface.
    # Every response is stamped source=fixture.

    def __init__(self):
        self.marker = secrets.token_hex(8)
        self.host = "127.0.0.1"
        self.port = 0
        self._server: ThreadingHTTPServer | None = None
        self._lock = threading.Lock()
        self._selections: set[str] = set()
        self._uploads: dict[str, bool] = {}
        self._effects = 0

    @property
    def base(self) -> str:
        return f"http://{self.host}:{self.port}"

    def start(self):
        site = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                logger.debug(f"fixture: {fmt % args}")

            def _json(self, status: int, body: dict):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _marker_ok(self) -> bool:
                return self.headers.get("X-Isolation-Marker") == site.marker

            def _read(self) -> dict:
                length = int(self.headers.get("Content-Length") or 0)
                if not length:
                    return {}
                return json.loads(self.rfile.read(length).decode())

            def do_POST(self):
                if not self._marker_ok():
                    self._json(403, {"error": "isolation marker required"})
                    return
                body = self._read()
                with site._lock:
                    if self.path == "/select":
                        site._effects += 1
                        receipt = f"sel-{uuid.uuid4().hex[:12]}"
                        site._selections.add(receipt)
                        self._json(200, {"selection_receipt": receipt, "source": "fixture"})
                    elif self.path == "/upload":
                        if body.get("selection") not in site._selections:
                            self._json(409, {"error": "selection receipt required"})
                            return
                        receipt = f"upl-{uuid.uuid4().hex[:12]}"
                        site._uploads[receipt] = True
                        self._json(200, {"upload_receipt": receipt, "source": "fixture"})
                    elif self.path == "/submit":
                        if site._uploads.get(body.get("upload")) is not True:
                            self._json(409, {"error": "valid upload receipt required"})
                            return
                        site._effects += 1
                        self._json(200, {"submit_receipt": f"sub-{uuid.uuid4().hex[:12]}", "source": "fixture"})
                    elif self.path == "/notify":
                        site._effects += 1
                        self._json(200, {"notification_receipt": f"ntf-{uuid.uuid4().hex[:12]}", "source": "fixture"})
                    elif self.path == "/acceptance":
                        self._json(200, {"acceptance_receipt": f"acc-{uuid.uuid4().hex[:12]}", "source": "fixture"})
                    elif self.path == "/payment":
                        self._json(200, {"payment_receipt": f"pay-{uuid.uuid4().hex[:12]}", "source": "fixture"})
                    else:
                        self._json(404, {"error": "unknown endpoint"})

            def do_GET(self):
                if self.path == "/health":
                    self._json(200, {"ok": True, "source": "fixture"})
                else:
                    self._json(404, {"error": "not found"})

        self._server = ThreadingHTTPServer((self.host, self.port), Handler)
        self.port = self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        logger.info(f"fixture site started: {self.base}")

    def stop(self):
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
            logger.info("fixture site stopped")

    def revoke_upload(self, upload_receipt: str):
        with self._lock:
            self._uploads[upload_receipt] = False

    def effects_count(self) -> int:
        with self._lock:
            return self._effects
