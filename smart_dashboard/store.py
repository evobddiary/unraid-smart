import json
import re
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime
from zoneinfo import ZoneInfo


ATA_METRICS = {5: "reallocated", 197: "pending", 198: "uncorrectable", 199: "crc_errors"}
DEFAULT_INTERVAL = 60
MIN_INTERVAL = 5
MAX_INTERVAL = 1440
ACTIVITY_LIMIT = 250


def valid_interval(minutes):
    return type(minutes) is int and MIN_INTERVAL <= minutes <= MAX_INTERVAL


def append_activity(db, kind, detail, at):
    db.execute("INSERT INTO activity (at, kind, detail) VALUES (?, ?, ?)", (int(at), kind, detail))
    db.execute(
        "DELETE FROM activity WHERE id <= (SELECT id FROM activity ORDER BY id DESC LIMIT 1 OFFSET ?)",
        (ACTIVITY_LIMIT,),
    )


def metrics(report):
    values = {"temperature": report.get("temperature", {}).get("current")}
    for attribute in report.get("ata_smart_attributes", {}).get("table", []):
        name = ATA_METRICS.get(attribute.get("id"))
        if name:
            values[name] = attribute.get("raw", {}).get("value")
    nvme = report.get("nvme_smart_health_information_log", {})
    for name in ("media_errors", "percentage_used", "power_on_hours"):
        values[name] = nvme.get(name)
    return {key: value for key, value in values.items() if type(value) is int}


class Store:
    def __init__(self, path):
        self.path = path
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS samples (
                    serial TEXT NOT NULL, collected INTEGER NOT NULL,
                    metrics TEXT NOT NULL, PRIMARY KEY (serial, collected)
                );
                CREATE TABLE IF NOT EXISTS schedules (
                    serial TEXT NOT NULL, kind TEXT NOT NULL,
                    interval_days INTEGER NOT NULL, wall_time TEXT NOT NULL, zone TEXT NOT NULL,
                    PRIMARY KEY (serial, kind)
                );
                CREATE TABLE IF NOT EXISTS tests (
                    id INTEGER PRIMARY KEY, serial TEXT NOT NULL, kind TEXT NOT NULL,
                    local_date TEXT NOT NULL, started INTEGER NOT NULL,
                    state TEXT NOT NULL, finished INTEGER,
                    UNIQUE (serial, kind, local_date)
                );
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY, value INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS activity (
                    id INTEGER PRIMARY KEY, at INTEGER NOT NULL,
                    kind TEXT NOT NULL, detail TEXT NOT NULL
                );
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def record(self, serial, report, collected):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO samples VALUES (?, ?, ?)",
                       (serial, int(collected), json.dumps(metrics(report))))
            append_activity(db, "read", f"SMART report saved for {serial}.", collected)

    def log_activity(self, kind, detail, at=None):
        with self.connect() as db:
            append_activity(db, kind, detail, time.time() if at is None else at)

    def activity(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute("SELECT at, kind, detail FROM activity ORDER BY id DESC")]

    def interval_minutes(self):
        with self.connect() as db:
            row = db.execute("SELECT value FROM settings WHERE key = 'interval_minutes'").fetchone()
        return row[0] if row and valid_interval(row[0]) else DEFAULT_INTERVAL

    def set_interval(self, minutes):
        if not valid_interval(minutes):
            raise ValueError("Invalid collection interval.")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT value FROM settings WHERE key = 'interval_minutes'").fetchone()
            previous = row[0] if row and valid_interval(row[0]) else DEFAULT_INTERVAL
            if previous == minutes:
                return
            db.execute("INSERT OR REPLACE INTO settings VALUES ('interval_minutes', ?)", (minutes,))
            append_activity(db, "interval_changed", f"Read interval changed from {previous} to {minutes} minutes.",
                            time.time())

    def history(self, serial):
        with self.connect() as db:
            rows = db.execute(
                "SELECT collected, metrics FROM samples WHERE serial = ? ORDER BY collected DESC LIMIT 1000",
                (serial,),
            ).fetchall()
        return [{"collected": row["collected"], "metrics": json.loads(row["metrics"])}
                for row in reversed(rows)]

    def disks(self):
        with self.connect() as db:
            return [row[0] for row in db.execute(
                "SELECT serial FROM samples UNION SELECT serial FROM schedules ORDER BY serial"
            )]

    def configure(self, serial, kind, interval_days, wall_time, zone):
        if (not serial or len(serial) > 128 or kind not in {"short", "long"}
                or type(interval_days) is not int or not 1 <= interval_days <= 365
                or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", wall_time)):
            raise ValueError("Invalid SMART schedule.")
        ZoneInfo(zone)
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO schedules VALUES (?, ?, ?, ?, ?)",
                       (serial, kind, interval_days, wall_time, zone))

    def schedules(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute("SELECT * FROM schedules ORDER BY serial, kind")]

    def claim_due(self, now):
        claimed = []
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for row in db.execute("SELECT * FROM schedules ORDER BY CASE kind WHEN 'long' THEN 0 ELSE 1 END"):
                serial, kind, interval, wall_time, zone = tuple(row)
                local = now.astimezone(ZoneInfo(zone))
                hour, minute = map(int, wall_time.split(":"))
                offset = local.hour * 60 + local.minute - (hour * 60 + minute)
                if not 0 <= offset < 5:
                    continue
                latest = db.execute(
                    "SELECT MAX(local_date) FROM tests WHERE serial = ? AND kind = ?", (serial, kind)
                ).fetchone()[0]
                if latest and (local.date() - datetime.fromisoformat(latest).date()).days < interval:
                    continue
                cursor = db.execute(
                    "INSERT OR IGNORE INTO tests (serial, kind, local_date, started, state) VALUES (?, ?, ?, ?, 'claimed')",
                    (serial, kind, local.date().isoformat(), int(now.timestamp())),
                )
                if cursor.rowcount:
                    claimed.append({"id": cursor.lastrowid, "serial": serial, "kind": kind})
        return claimed

    def finish(self, test_id, state, finished):
        if state not in {"passed", "failed", "deferred", "unsupported", "interrupted"}:
            raise ValueError("Invalid terminal SMART result.")
        with self.connect() as db:
            db.execute("UPDATE tests SET state = ?, finished = ? WHERE id = ? AND state = 'claimed'",
                       (state, int(finished), test_id))

    def results(self, serial):
        with self.connect() as db:
            return [dict(row) for row in db.execute(
                "SELECT kind, state, started, finished FROM tests WHERE serial = ? ORDER BY id DESC LIMIT 100",
                (serial,),
            )]
