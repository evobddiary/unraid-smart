import json
import os
import selectors
import signal
import subprocess
import sys
import time

from .store import DEFAULT_INTERVAL, valid_interval


DEVICE = "/dev/smart-disk"
COMMAND = ["/usr/sbin/smartctl", "-j", "-d", "sat"]
DASHBOARD_ID = 10001


class DirectReadError(RuntimeError):
    pass


def read_report(expected_serial, run=subprocess.run):
    for mode in ("-i", "-x"):
        result = run(COMMAND + [mode, DEVICE], capture_output=True, text=True, timeout=30)
        if result.returncode & 7:
            raise DirectReadError(f"smartctl exited with low-level error (exit status {result.returncode}).")
        try:
            report = json.loads(result.stdout)
        except ValueError as error:
            raise DirectReadError("smartctl did not return a JSON report.") from error
        if not isinstance(report, dict) or report.get("serial_number") != expected_serial:
            raise DirectReadError("The reported disk serial does not match the approved serial.")
    return report


def write_sample(pipe, report):
    sample = json.dumps({"collected": int(time.time()), "report": report})
    pipe.write(sample + "\n")
    pipe.flush()


def collect(child, expected_serial, last_attempt):
    minutes = DEFAULT_INTERVAL
    pending = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(child.stdout, selectors.EVENT_READ)
        while True:
            delay = max(0, last_attempt + minutes * 60 - time.monotonic())
            if selector.select(delay):
                chunk = os.read(child.stdout.fileno(), 4096)
                if not chunk:
                    return child.wait()
                pending.extend(chunk)
                complete = len(pending) // 2 * 2
                for offset in range(0, complete, 2):
                    requested = int.from_bytes(pending[offset:offset + 2], "big")
                    if valid_interval(requested):
                        minutes = requested
                del pending[:complete]
                continue
            last_attempt = time.monotonic()
            try:
                report = read_report(expected_serial)
            except (DirectReadError, subprocess.TimeoutExpired, OSError) as error:
                print(f"SMART sample unavailable: {error}", file=sys.stderr)
                continue
            write_sample(child.stdin, report)


def supervise(expected_serial):
    last_attempt = time.monotonic()
    first_report = read_report(expected_serial)
    child_env = dict(os.environ)
    child_env.pop("SMART_DIRECT_SERIAL", None)
    with subprocess.Popen(
        [sys.executable, "-m", "smart_dashboard", "stdin-samples"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        user=DASHBOARD_ID, group=DASHBOARD_ID, extra_groups=[],
        env=child_env,
    ) as child:
        def terminate(_signal, _frame):
            child.terminate()

        signal.signal(signal.SIGTERM, terminate)
        signal.signal(signal.SIGINT, terminate)
        write_sample(child.stdin, first_report)
        return collect(child, expected_serial, last_attempt)


if __name__ == "__main__":
    expected_serial = os.environ.get("SMART_DIRECT_SERIAL")
    if expected_serial:
        try:
            sys.exit(supervise(expected_serial))
        except (DirectReadError, subprocess.TimeoutExpired, OSError) as error:
            sys.exit(str(error))
    os.execv(sys.executable, [sys.executable, "-m", "smart_dashboard"])
