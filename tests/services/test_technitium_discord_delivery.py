import json
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from himp.database.config import DatabaseConfig
from himp.database.database import Database
from himp.database.notifications import NotificationRepository
from himp.database.notification_deliveries import NotificationDeliveryRepository
from himp.health.attempts import HealthAttempts
from himp.health import technitium_alerts
from himp.services.notifications import NotificationService
from himp.services.notification_delivery import NotificationDeliveryService
from himp.services.notification_transports import DiscordWebhookTransport


@pytest.mark.parametrize("condition", ["dns", "block", "inode"])
def test_delivery(tmp_path, monkeypatch, condition):
    posts = []

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            posts.append(body)
            try:
                datetime.fromisoformat(body["embeds"][0]["timestamp"])
            except ValueError:
                self.send_error(400, "Invalid timestamp")
                return
            self.send_response(204)
            self.end_headers()

    db_path = tmp_path / "notifications.sqlite3"

    def open_database():
        return Database(config=DatabaseConfig(backend="sqlite", sqlite_path=db_path))

    database = open_database()
    notifications = NotificationRepository(database=database)
    deliveries = NotificationDeliveryRepository(database=database)
    attempts = HealthAttempts(tmp_path)
    fast = HealthAttempts(tmp_path / "fast")
    identity = {"host_id": "synthetic-resolver", "incarnation": 1}

    with ThreadingHTTPServer(("127.0.0.1", 0), Receiver) as endpoint:
        thread = Thread(target=endpoint.serve_forever)
        thread.start()
        try:
            transport = DiscordWebhookTransport(webhook_url=f"http://127.0.0.1:{endpoint.server_port}/webhook")
            service = NotificationService(repository=notifications, delivery=NotificationDeliveryService(
                repository=deliveries, transports=[transport],
            ))
            monkeypatch.setattr(technitium_alerts, "NotificationService", lambda: service)

            def observe(report, attempt, journal=attempts):
                journal.start("technitium", attempt)
                journal.finish("technitium", attempt, None)
                technitium_alerts.publish_technitium_alerts(journal, {
                    "attempt_id": attempt, "hosts": [{"hostname": "fixture", "host_identity": identity, "report": report}],
                }, {"fixture": identity}, (), lock_root=tmp_path)

            if condition == "dns":
                critical = {"dns": {"remote_tcp": "servfail"}}
                recovered = {"status": "active", "dns": dict.fromkeys(technitium_alerts.DNS_PROBES, "ok")}
            else:
                available = "available_bytes" if condition == "block" else "available_inodes"
                critical = {"capacity": {"root": {f"{condition}_policy_severity": "critical", available: 0}}}
                recovered = {"capacity": {"root": {f"{condition}_policy_severity": "healthy", available: 100}}}

            key = f"TECHNITIUM_CRITICAL:synthetic-resolver:1:{condition}"
            observe(critical, "critical", fast)
            assert len(posts) == 1
            assert notifications.active_for_deduplication(key)
            observe(critical, "duplicate")
            assert len(posts) == 1
            observe({"collection_status": "unreachable"}, "unknown")
            assert len(posts) == 1
            assert notifications.active_for_deduplication(key)
            observe(recovered, "recovered")
            observe(recovered, "repeat-recovered", fast)
            assert len(posts) == 2
            assert notifications.active_for_deduplication(key) is None
            assert [post["embeds"][0]["fields"][0]["value"] for post in posts] == ["CRITICAL", "RECOVERY"]
            reopened = open_database()
            rows = NotificationRepository(database=reopened).list(limit=10)
            assert {row["severity"] for row in rows} == {"CRITICAL", "RECOVERY"}
            assert len(rows) == 2 and all(row["lifecycle_status"] == "RECOVERED" for row in rows)
            for row in rows:
                delivery, = NotificationDeliveryRepository(database=reopened).for_notification(row["id"])
                assert (delivery["status"], delivery["status_code"]) == ("SUCCESS", 204), delivery
            assert not (tmp_path / "technitium.json").exists()
        finally:
            endpoint.shutdown()
            thread.join()
