import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from smart_dashboard.bridge import collect_once
from smart_dashboard.store import ACTIVITY_LIMIT, Store, metrics


class SmartDashboardTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "smart.sqlite3"
        self.store = Store(self.path)

    def test_extracts_supported_metrics_without_inventing_zeros(self):
        report = {"temperature": {"current": 31}, "ata_smart_attributes": {"table": [
            {"id": 5, "raw": {"value": 0}}, {"id": 199, "raw": {"value": 12}}
        ]}}
        self.assertEqual(metrics(report), {"temperature": 31, "reallocated": 0, "crc_errors": 12})
        self.assertEqual(metrics({}), {})

    def test_history_and_schedule_persist_after_restart(self):
        self.store.record("serial-1", {"temperature": {"current": 29}}, 100)
        self.store.record("serial-1", {"temperature": {"current": 32}}, 200)
        self.store.configure("serial-1", "short", 7, "04:30", "Europe/Sofia")
        restored = Store(self.path)
        self.assertEqual([point["metrics"]["temperature"] for point in restored.history("serial-1")], [29, 32])
        self.assertEqual(restored.schedules()[0]["interval_days"], 7)

    def test_activity_retention_preserves_existing_smart_history(self):
        self.store.record("serial-1", {"temperature": {"current": 29}}, 100)
        for at in range(ACTIVITY_LIMIT + 1):
            self.store.log_activity("startup", "Dashboard process started.", at=at)
        restored = Store(self.path)
        self.assertEqual([entry["at"] for entry in restored.activity()], list(range(ACTIVITY_LIMIT, 0, -1)))
        self.assertEqual(restored.history("serial-1")[0]["metrics"]["temperature"], 29)

    def test_schedule_claim_is_not_replayed_after_restart(self):
        self.store.configure("serial-1", "long", 7, "04:30", "Europe/Sofia")
        now = datetime(2026, 12, 21, 2, 31, tzinfo=timezone.utc)
        jobs = self.store.claim_due(now)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["kind"], "long")
        self.assertEqual(Store(self.path).claim_due(now), [])

    def test_no_test_before_configured_time_or_for_unconfigured_disk(self):
        self.store.record("other-disk", {}, 100)
        self.store.configure("serial-1", "short", 1, "04:30", "Europe/Sofia")
        before = datetime(2026, 12, 21, 2, 29, tzinfo=timezone.utc)
        after = datetime(2026, 12, 21, 2, 31, tzinfo=timezone.utc)
        self.assertEqual(self.store.claim_due(before), [])
        self.assertEqual([job["serial"] for job in self.store.claim_due(after)], ["serial-1"])

    def test_result_is_visible_in_history(self):
        self.store.configure("serial-1", "short", 1, "04:30", "Europe/Sofia")
        now = datetime(2026, 12, 21, 2, 31, tzinfo=timezone.utc)
        job = self.store.claim_due(now)[0]
        self.store.finish(job["id"], "passed", now.timestamp())
        self.assertEqual(self.store.results("serial-1")[0]["state"], "passed")

    def test_collection_saves_data_only_for_its_returned_serial(self):
        replies = {
            "/v1/drives": ["serial-1", "serial-2"],
            "/v1/report?serial=serial-1": {
                "serial_number": "serial-1", "temperature": {"current": 31},
            },
            "/v1/report?serial=serial-2": {
                "serial_number": "unexpected", "temperature": {"current": 34},
            },
        }
        with self.assertLogs(level="WARNING"):
            count = collect_once(self.store, request=lambda _path, route: replies[route])
        self.assertEqual(count, 1)
        self.assertEqual(self.store.history("serial-1")[0]["metrics"]["temperature"], 31)
        self.assertEqual(self.store.history("serial-2"), [])
        self.assertEqual([event["kind"] for event in self.store.activity()], ["read_failed", "read"])


if __name__ == "__main__":
    unittest.main()
