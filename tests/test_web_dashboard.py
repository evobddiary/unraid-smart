import http.client
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock, Thread
import unittest

from smart_dashboard.__main__ import Dashboard, ThreadingHTTPServer, record_direct_message
from smart_dashboard.store import Store


class WebDashboardTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = Path(directory.name) / "smart.sqlite3"
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Dashboard)
        self.addCleanup(self.server.server_close)
        self.server.store = Store(self.database)
        self.server.network_host = "tower.local:8780"
        self.server.settings_lock = Lock()
        self.server.interval_changed = lambda minutes: self.notifications.append(minutes)
        self.notifications = []
        worker = Thread(target=self.server.serve_forever)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, body=None, host="tower.local:8780", origin="http://tower.local:8780"):
        headers = {"Host": host}
        if origin is not None:
            headers["Origin"] = origin
        if body is not None:
            headers["Content-Type"] = "application/json"
        connection = http.client.HTTPConnection(*self.server.server_address, timeout=2)
        try:
            connection.request(method, path, body, headers)
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def test_saves_and_persists_interval_and_notifies_collector(self):
        status, body = self.request("GET", "/api/settings")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"interval_minutes": 60, "editable": True})
        status, _ = self.request("POST", "/api/settings", '{"interval_minutes":15}')
        self.assertEqual(status, 200)
        self.assertEqual(Store(self.database).interval_minutes(), 15)
        self.assertEqual(self.notifications, [15])

    def test_rejects_out_of_range_values_and_untrusted_origins(self):
        for value in (4, 1441, True, "60", 5.5):
            body = json.dumps({"interval_minutes": value})
            self.assertEqual(self.request("POST", "/api/settings", body)[0], 400)
        for origin in (None, "http://other.local"):
            self.assertEqual(self.request("POST", "/api/settings", '{"interval_minutes":15}', origin=origin)[0], 403)
        self.assertEqual(self.request("GET", "/api/settings", host="other.local")[0], 403)
        self.assertEqual(self.notifications, [])
        self.assertEqual(Store(self.database).interval_minutes(), 60)

    def test_shows_existing_history_and_both_charts(self):
        self.server.store.record("DISK-1", {"temperature": {"current": 35}}, 123)
        status, body = self.request("GET", "/api/history?serial=DISK-1")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["history"], [{"collected": 123, "metrics": {"temperature": 35}}])
        status, body = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b'id="temperature-chart"', body)
        self.assertIn(b'id="reallocated-chart"', body)

    def test_activity_includes_reads_failures_and_interval_changes(self):
        store = self.server.store
        store.log_activity("startup", "Dashboard process started.", at=120)
        store.record("DISK-1", {"temperature": {"current": 35}}, 123)
        record_direct_message(store, '{"collected":124,"serial":"DISK-1","error":"SMART read timed out."}')
        self.assertEqual(self.request("POST", "/api/settings", '{"interval_minutes":15}')[0], 200)
        self.assertEqual(self.request("POST", "/api/settings", '{"interval_minutes":15}')[0], 200)
        status, body = self.request("GET", "/api/history?serial=DISK-1")
        self.assertEqual(status, 200)
        result = json.loads(body)
        self.assertEqual(result["activity"], Store(self.database).activity())
        self.assertEqual([entry["kind"] for entry in result["activity"]], [
            "interval_changed", "read_failed", "read", "startup",
        ])
        self.assertIn("60", result["activity"][0]["detail"])
        self.assertIn("15", result["activity"][0]["detail"])
        self.assertIn("DISK-1", result["activity"][1]["detail"])
        self.assertEqual([sample["collected"] for sample in result["history"]], [123])
        self.assertIn(b'id="activity"', self.request("GET", "/")[1])
