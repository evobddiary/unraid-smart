import unittest

from tools.dashboard_proxy import choose_command


class DashboardProxyTest(unittest.TestCase):
    def test_only_dashboard_and_history_routes_are_forwarded(self):
        self.assertEqual(choose_command("/"), ("dashboard-page", "text/html; charset=utf-8"))
        self.assertEqual(choose_command("/api/history"), ("dashboard-history", "application/json"))
        self.assertEqual(choose_command("/api/history?serial="), ("dashboard-history", "application/json"))
        self.assertEqual(choose_command("/api/history?serial=WD-a"), ("dashboard-history WD-a", "application/json"))
        for route in ("/health", "/api/test", "/?target=logs", "/api/history?serial=a&serial=b",
                      "/api/history?serial=a%3Bls", "/api/history?serial=%2Fdev%2Fsdc",
                      "http://example.test/api/history", "/api/history?sort=desc"):
            with self.subTest(route=route):
                self.assertIsNone(choose_command(route))
