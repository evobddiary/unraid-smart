import json
import subprocess
import unittest

from smart_dashboard.direct import DirectReadError, read_report


class DirectReaderTest(unittest.TestCase):
    def test_smartctl_calls_are_fixed_and_preserve_warning_bits(self):
        calls = []

        def run(args, **options):
            calls.append(args)
            self.assertEqual(options["timeout"], 30)
            health = {} if "-i" in args else {"smart_status": {"passed": False}}
            code = 0 if "-i" in args else 8
            return subprocess.CompletedProcess(args, code, json.dumps({"serial_number": "DISK-1", **health}))

        self.assertEqual(read_report("DISK-1", run=run)["smart_status"], {"passed": False})
        self.assertEqual(calls, [
            ["/usr/sbin/smartctl", "-j", "-d", "sat", "-i", "/dev/smart-disk"],
            ["/usr/sbin/smartctl", "-j", "-d", "sat", "-x", "/dev/smart-disk"],
        ])

    def test_serial_mismatch_denies_report(self):
        def run(args, **_):
            self.assertIn("-i", args)
            return subprocess.CompletedProcess(args, 0, '{"serial_number":"UNEXPECTED"}')

        with self.assertRaisesRegex(DirectReadError, "serial"):
            read_report("DISK-1", run=run)

    def test_read_permission_failure_is_not_reported_as_healthy(self):
        def run(args, **_):
            return subprocess.CompletedProcess(args, 2, '{"serial_number":"DISK-1"}')

        with self.assertRaisesRegex(DirectReadError, "exit status 2"):
            read_report("DISK-1", run=run)
