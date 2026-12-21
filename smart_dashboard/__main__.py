import json
import os
import socket
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from socketserver import ThreadingUnixStreamServer
from threading import Thread
from urllib.parse import parse_qs, urlsplit

from .bridge import collect_periodically
from .direct import DASHBOARD_ID
from .store import Store


DATA = Path(os.environ.get("SMART_DASHBOARD_DATA", "/data"))
SOCKET = DATA / "dashboard.sock"


class Dashboard(BaseHTTPRequestHandler):
    def do_GET(self):
        request = urlsplit(self.path)
        if request.path == "/health":
            self.send_body(200, "text/plain", b"ok\n")
        elif request.path == "/":
            self.send_body(200, "text/html; charset=utf-8", Path(__file__).with_name("dashboard.html").read_bytes())
        elif request.path == "/api/history":
            serial = parse_qs(request.query).get("serial", [""])[0]
            body = {"disks": self.server.store.disks(), "history": self.server.store.history(serial),
                    "tests": self.server.store.results(serial)}
            self.send_body(200, "application/json", json.dumps(body).encode())
        else:
            self.send_error(404)

    def send_body(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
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
        return 0 if connection.makefile("rb").readline().split()[1:2] == [b"200"] else 1


def record_direct_sample(store, line):
    sample = json.loads(line)
    report = sample["report"]
    store.record(report["serial_number"], report, sample["collected"])


def consume_direct_samples(store):
    for line in sys.stdin:
        record_direct_sample(store, line)


def serve(direct=False):
    DATA.mkdir(parents=True, exist_ok=True)
    store = Store(DATA / "smart.sqlite3")
    if direct:
        record_direct_sample(store, sys.stdin.readline())
    if SOCKET.exists():
        if not SOCKET.is_socket():
            raise RuntimeError("The dashboard socket path is occupied.")
        SOCKET.unlink()
    with ThreadingUnixStreamServer(str(SOCKET), Dashboard) as server:
        server.store = store
        SOCKET.chmod(0o600)
        reader = consume_direct_samples if direct else collect_periodically
        Thread(target=reader, args=(store,), daemon=True).start()
        server.serve_forever()


if __name__ == "__main__":
    if sys.argv[1:] == ["health"]:
        sys.exit(health())
    if sys.argv[1:] == ["sample-status"]:
        store = Store(DATA / "smart.sqlite3")
        print(json.dumps({"drives_with_samples": sum(bool(store.history(disk)) for disk in store.disks())}))
        sys.exit(0)
    serve(direct=sys.argv[1:] == ["stdin-samples"])
