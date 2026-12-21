import argparse
import re
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


def choose_command(target):
    route = urlsplit(target)
    if route.scheme or route.netloc or route.fragment:
        return None
    if route.path == "/" and not route.query:
        return "dashboard-page", "text/html; charset=utf-8"
    if route.path != "/api/history":
        return None
    if not route.query:
        return "dashboard-history", "application/json"
    query = parse_qs(route.query, keep_blank_values=True)
    serials = query.get("serial", [])
    if set(query) == {"serial"} and serials == [""]:
        return "dashboard-history", "application/json"
    if set(query) == {"serial"} and len(serials) == 1 and re.fullmatch(r"[a-zA-Z0-9._:+-]{1,128}", serials[0]):
        return "dashboard-history " + serials[0], "application/json"
    return None


class DashboardProxy(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
            self.send_error(403)
            return
        route = choose_command(self.path)
        if route is None:
            self.send_error(404)
            return
        command, content_type = route
        try:
            result = subprocess.run(self.server.ssh + [command], capture_output=True, timeout=15)
        except (OSError, subprocess.TimeoutExpired):
            self.send_error(502, "Cannot reach the Tower dashboard")
            return
        if result.returncode:
            self.send_error(502, "Tower did not return dashboard data")
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(result.stdout)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; connect-src 'self'; script-src 'unsafe-inline'; "
                         "style-src 'unsafe-inline'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(result.stdout)


def main():
    parser = argparse.ArgumentParser(description="Open the read-only Unraid SMART dashboard on localhost.")
    parser.add_argument("--host", required=True)
    parser.add_argument("--identity", type=Path, required=True)
    parser.add_argument("--known-hosts", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]*", args.host):
        parser.error("Use a hostname or IPv4 address.")
    for path in (args.identity, args.known_hosts):
        if not path.is_file():
            parser.error(f"Required SSH file is unavailable: {path}")
    ssh = [
        "/usr/bin/ssh", "-F", "/dev/null", "-T", "-i", str(args.identity),
        "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
        "-o", "StrictHostKeyChecking=yes", "-o", f"UserKnownHostsFile={args.known_hosts}",
        "-o", "GlobalKnownHostsFile=/dev/null", "root@" + args.host,
    ]
    with ThreadingHTTPServer(("127.0.0.1", args.port), DashboardProxy) as server:
        server.ssh = ssh
        print(f"SMART dashboard: http://127.0.0.1:{server.server_port}/", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
