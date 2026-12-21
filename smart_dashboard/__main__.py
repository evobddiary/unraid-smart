import json
import os
import socket
import sys
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import ThreadingUnixStreamServer
from threading import Event, Lock, Thread
from urllib.parse import parse_qs, urlsplit

from .bridge import collect_periodically
from .direct import DASHBOARD_ID
from .store import MAX_INTERVAL, MIN_INTERVAL, Store


DATA = Path(os.environ.get("SMART_DASHBOARD_DATA", "/data"))
SOCKET = DATA / "dashboard.sock"
WEB_PORT = 8080


class Dashboard(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(10)
        super().setup()

    def allowed_host(self):
        host = getattr(self.server, "network_host", None)
        return host is None or self.headers.get_all("Host") == [host]

    def do_GET(self):
        if not self.allowed_host():
            return self.send_error(403)
        request = urlsplit(self.path)
        if request.path == "/health":
            self.send_body(200, "text/plain", b"ok\n")
        elif request.path == "/":
            self.send_body(200, "text/html; charset=utf-8", Path(__file__).with_name("dashboard.html").read_bytes())
        elif request.path == "/api/history":
            serial = parse_qs(request.query).get("serial", [""])[0]
            body = {"disks": self.server.store.disks(), "history": self.server.store.history(serial),
                    "tests": self.server.store.results(serial), "activity": self.server.store.activity()}
            self.send_json(body)
        elif request.path == "/api/settings":
            self.send_json({"interval_minutes": self.server.store.interval_minutes(),
                            "editable": bool(getattr(self.server, "network_host", None))})
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path != "/api/settings":
            return self.send_error(404)
        host = getattr(self.server, "network_host", None)
        if not host or not self.allowed_host() or self.headers.get_all("Origin") != ["http://" + host]:
            return self.send_error(403)
        if self.headers.get_content_type() != "application/json":
            return self.send_error(415)
        lengths = self.headers.get_all("Content-Length", [])
        if self.headers.get("Transfer-Encoding") or len(lengths) != 1:
            return self.send_error(400)
        try:
            length = int(lengths[0])
            if not 0 < length <= 1024:
                return self.send_error(400)
            settings = json.loads(self.rfile.read(length))
            if not isinstance(settings, dict) or settings.keys() != {"interval_minutes"}:
                return self.send_error(400)
            minutes = settings["interval_minutes"]
            with self.server.settings_lock:
                self.server.store.set_interval(minutes)
                self.server.interval_changed(minutes)
        except (ValueError, TimeoutError):
            return self.send_error(400, f"Enter a whole number from {MIN_INTERVAL} to {MAX_INTERVAL}.")
        self.send_json({"interval_minutes": minutes, "editable": True})

    def send_json(self, body):
        self.send_body(200, "application/json", json.dumps(body).encode())

    def send_body(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def address_string(self):
        return "local"


def health():
    if os.geteuid() == 0:
        os.setgroups([])
        os.setgid(DASHBOARD_ID)
        os.setuid(DASHBOARD_ID)
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(3)
        connection.connect(str(SOCKET))
        connection.sendall(b"GET /health HTTP/1.0\r\n\r\n")
        if connection.makefile("rb").readline().split()[1:2] != [b"200"]:
            return 1
    host = os.environ.get("SMART_WEB_HOST")
    if host:
        with socket.create_connection(("127.0.0.1", WEB_PORT), timeout=3) as connection:
            connection.sendall(f"GET /health HTTP/1.1\r\nHost: {host}\r\n\r\n".encode())
            if connection.makefile("rb").readline().split()[1:2] != [b"200"]:
                return 1
    return 0


def record_direct_message(store, line):
    message = json.loads(line)
    if "error" in message:
        detail = f"{message['serial']}: {message['error']}"
        store.log_activity("read_failed", detail, at=message["collected"])
        return False
    report = message["report"]
    store.record(report["serial_number"], report, message["collected"])
    return True


def consume_direct_samples(store):
    for line in sys.stdin:
        record_direct_message(store, line)


def notify_direct_interval(minutes):
    # Fixed-width, numeric-only control message to the privileged collector.
    os.write(sys.stdout.fileno(), minutes.to_bytes(2, "big"))


def serve(direct=False):
    DATA.mkdir(parents=True, exist_ok=True)
    store = Store(DATA / "smart.sqlite3")
    store.log_activity("startup", "Dashboard process started.")
    if direct:
        initial = sys.stdin.readline()
        if not initial or not record_direct_message(store, initial):
            return 1
        notify_direct_interval(store.interval_minutes())
    if SOCKET.exists():
        if not SOCKET.is_socket():
            raise RuntimeError("The dashboard socket path is occupied.")
        SOCKET.unlink()
    host = os.environ.get("SMART_WEB_HOST")
    changed = Event()
    with ExitStack() as stack:
        web = stack.enter_context(ThreadingHTTPServer(("0.0.0.0", WEB_PORT), Dashboard)) if host else None
        local = stack.enter_context(ThreadingUnixStreamServer(str(SOCKET), Dashboard))
        local.store = store
        SOCKET.chmod(0o600)
        if direct:
            Thread(target=consume_direct_samples, args=(store,), daemon=True).start()
        else:
            Thread(target=collect_periodically, args=(store,), kwargs={"changed": changed}, daemon=True).start()
        if web is None:
            return local.serve_forever()
        web.store = store
        web.network_host = host
        web.settings_lock = Lock()
        web.interval_changed = notify_direct_interval if direct else lambda _: changed.set()
        Thread(target=local.serve_forever, daemon=True).start()
        try:
            web.serve_forever()
        finally:
            local.shutdown()


if __name__ == "__main__":
    if sys.argv[1:] == ["health"]:
        sys.exit(health())
    if sys.argv[1:] == ["sample-status"]:
        store = Store(DATA / "smart.sqlite3")
        print(json.dumps({"drives_with_samples": sum(bool(store.history(disk)) for disk in store.disks())}))
        sys.exit(0)
    sys.exit(serve(direct=sys.argv[1:] == ["stdin-samples"]))
