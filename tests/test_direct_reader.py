import json
import os
import subprocess
import unittest
from unittest.mock import Mock, patch

from smart_dashboard.direct import DirectReadError, collect, report_failure, read_report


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

    def test_interval_changes_next_attempt_and_ignores_out_of_range_value(self):
        child = Mock()
        selector = Mock()
        selector.select.side_effect = [[True], [], [True]]
        child.wait.return_value = 0
        with patch("smart_dashboard.direct.selectors.DefaultSelector") as factory, \
                patch("smart_dashboard.direct.time.monotonic", side_effect=[100, 120, 400, 400]), \
                patch.object(os, "read", side_effect=[b"\x00\x05\x00\x01", b""]), \
                patch("smart_dashboard.direct.read_report", return_value={"serial_number": "DISK-1"}) as read, \
                patch("smart_dashboard.direct.write_sample") as write:
            factory.return_value.__enter__.return_value = selector
            self.assertEqual(collect(child, "DISK-1", last_attempt=100), 0)
        self.assertEqual([call.args[0] for call in selector.select.call_args_list], [3600, 280, 300])
        read.assert_called_once_with("DISK-1")
        write.assert_called_once_with(child.stdin, {"serial_number": "DISK-1"})

    def test_failure_notification_records_safe_reason_without_a_sample(self):
        pipe = Mock()
        with patch("smart_dashboard.direct.time.time", return_value=124), \
                patch("smart_dashboard.direct.print"):
            report_failure(pipe, "DISK-1", OSError("private operating system detail"))
        message = json.loads(pipe.write.call_args.args[0])
        self.assertEqual(message, {"collected": 124, "serial": "DISK-1", "error": "The SMART reader could not access the drive."})
        pipe.flush.assert_called_once()
