import http.client
import json
import logging
import socket
import time
from pathlib import Path
from threading import Event
from urllib.parse import urlencode


SOCKET = Path("/run/tower-smart/smart.sock")


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=20)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(self.path))


def fetch(path, route):
    client = UnixHTTPConnection(path)
    try:
        client.request("GET", route)
        response = client.getresponse()
        if response.status != 200:
            raise OSError(f"SMART bridge returned HTTP {response.status}")
        return json.loads(response.read(2 * 1024 * 1024))
    finally:
        client.close()


def collect_once(store, path=SOCKET, request=fetch):
    disks = request(path, "/v1/drives")
    total = 0
    for serial in disks:
        try:
            report = request(path, "/v1/report?" + urlencode({"serial": serial}))
            if report.get("serial_number") != serial:
                raise ValueError("SMART report serial did not match.")
            store.record(serial, report, time.time())
            total += 1
        except (OSError, ValueError, http.client.HTTPException):
            logging.warning("A SMART report was unavailable.")
            store.log_activity("read_failed", f"SMART report unavailable for {serial} through the host bridge.")
    return total


def collect_periodically(store, path=SOCKET, changed=None):
    changed = Event() if changed is None else changed
    last_attempt = None
    bridge_failed = False
    while True:
        changed.clear()
        if last_attempt is not None:
            delay = last_attempt + 60 * store.interval_minutes() - time.monotonic()
            if delay > 0:
                changed.wait(delay)
                continue
        try:
            if path.is_socket():
                last_attempt = time.monotonic()
                collect_once(store, path)
                bridge_failed = False
                continue
        except (OSError, ValueError, http.client.HTTPException):
            logging.warning("SMART bridge was unavailable.")
            if not bridge_failed:
                store.log_activity("read_failed", "The host SMART bridge did not respond.")
                bridge_failed = True
        last_attempt = None
        time.sleep(60)
