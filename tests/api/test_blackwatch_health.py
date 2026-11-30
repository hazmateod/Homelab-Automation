import hashlib
import json
import sqlite3
import subprocess
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from psycopg import OperationalError

from himp.api import blackwatch_health, server
from himp.health.attempts import HealthAttempts
from himp.health.repository import HealthRepository
from himp.health.technitium_alerts import DNS_PROBES
from himp.services import blackwatch_health as evidence

PATH = "/api/v1/integrations/blackwatch/health"
TOKEN = "a" * 64
NEW_TOKEN = "b" * 64


def authorization(token=TOKEN):
    return {"Authorization": f"Bearer {token}"}


def enroll(path, *tokens):
    replacement = path.with_suffix(".new")
    replacement.write_text("".join(hashlib.sha256(token.encode()).hexdigest() + "\n" for token in tokens))
    replacement.chmod(0o600)
    replacement.replace(path)


@pytest.fixture
def snapshot(tmp_path, monkeypatch):
    db = tmp_path / "fleet.db"
    with sqlite3.connect(db) as connection:
        connection.executescript("""
            CREATE TABLE inventory_hosts (id INTEGER, hostname TEXT, group_name TEXT, active INTEGER);
            CREATE TABLE host_identities (inventory_id INTEGER, host_id TEXT, current_incarnation INTEGER);
            CREATE TABLE inventory_endpoint_reviews (inventory_id INTEGER);
            CREATE TABLE host_automation_policies (hostname TEXT, enabled INTEGER);
            INSERT INTO inventory_hosts VALUES (1, 'resolver-secret', 'technitium', 1);
            INSERT INTO host_identities VALUES (1, 'identity-secret', 2);
        """)
    monkeypatch.setenv("HIMP_DATABASE_PATH", str(db))
    monkeypatch.setattr(HealthRepository, "REPORT_DIR", tmp_path)
    credential = tmp_path / "tokens"
    enroll(credential, TOKEN)
    monkeypatch.setenv("HIMP_BLACKWATCH_TOKEN_FILE", str(credential))
    monkeypatch.setattr(blackwatch_health, "_REQUEST_INTERVAL", 0)
    journal = HealthAttempts(tmp_path)
    journal.start("technitium", "abc")
    now = datetime.now(UTC)
    document = {
        "plugin": "technitium", "inventory_group": "technitium", "attempt_id": "abc",
        "hosts": [{
            "hostname": "resolver-secret",
            "host_identity": {"host_id": "identity-secret", "incarnation": 2},
            "health": {"status": "HEALTHY", "possible": 10, "earned": 10},
            "report": {
                "observed_at": now.isoformat(), "status": "active",
                "dns": dict.fromkeys(DNS_PROBES, "ok"),
                "capacity": {
                    "root": {"used_percent": 52, "block_severity": "healthy",
                             "inode_severity": "healthy", "severity": "healthy"},
                    "pbs_backup": {
                        "status": "HEALTHY", "reason": "snapshot_age", "collected_at": now.isoformat(),
                        "snapshot": (now - timedelta(hours=2)).isoformat(),
                        "scope": {key: "scope-secret" for key in evidence.SCOPE_FIELDS},
                    },
                },
            },
        }],
    }
    artifact = tmp_path / "technitium.json"

    def publish():
        artifact.write_text(json.dumps(document))

    publish()
    journal.finish("technitium", "abc", None)
    return TestClient(server.app), credential, db, document, publish, journal


def test_read_only_success_and_scope(snapshot, monkeypatch):
    client, _, db, _, _, journal = snapshot
    before = db.read_bytes(), journal.path.read_bytes()

    def forbidden(*args, **kwargs):
        pytest.fail("A read attempted to execute a remote command or initialize a journal")

    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(HealthAttempts, "_connect", forbidden)
    response = client.get(PATH, headers=authorization())
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert len(response.content) < 1024
    assert not any(secret in response.text for secret in ("secret", TOKEN))
    data = response.json()
    assert data["overall_health"] == data["pbs_health"] == "HEALTHY"
    assert data["dns_healthy"] == data["dns_expected"] == 1
    assert data["dns_probes_successful"] == data["dns_probes_expected"] == 4
    assert data["disk_highest_percent"] == 52
    assert data["active_critical"] == data["active_warning"] == 0
    assert before == (db.read_bytes(), journal.path.read_bytes())
    for endpoint in ("/api/users", "/api/inventory/hosts", "/api/workflows"):
        assert client.post(endpoint, json={}, headers=authorization()).status_code == 401
    assert client.post(PATH, headers=authorization()).status_code == 405


def test_credentials_rotation_revocation_and_permissions(snapshot, monkeypatch):
    client, file, *_ = snapshot
    assert client.get(PATH).status_code == 401
    client.cookies.set("himp_session", TOKEN)
    assert client.get(PATH).status_code == 401
    client.cookies.clear()
    assert client.get(PATH, headers=authorization(NEW_TOKEN)).status_code == 401
    enroll(file, TOKEN, NEW_TOKEN)
    assert client.get(PATH, headers=authorization()).status_code == 200
    assert client.get(PATH, headers=authorization(NEW_TOKEN)).status_code == 200
    enroll(file, NEW_TOKEN)
    assert client.get(PATH, headers=authorization()).status_code == 401
    file.chmod(0o644)
    assert client.get(PATH, headers=authorization(NEW_TOKEN)).status_code == 503
    monkeypatch.delenv("HIMP_BLACKWATCH_TOKEN_FILE")
    assert client.get(PATH, headers=authorization()).status_code == 404


def test_authenticated_rate_limit(snapshot, monkeypatch):
    client, *_ = snapshot
    monkeypatch.setattr(blackwatch_health, "_REQUEST_INTERVAL", 1)
    monkeypatch.setattr(blackwatch_health, "_last_request", float("-inf"))
    assert client.get(PATH, headers=authorization()).status_code == 200
    assert client.get(PATH, headers=authorization()).status_code == 429


@pytest.mark.parametrize("issue", ["missing", "stale", "identity", "pending", "no_identity", "probe", "pbs", "duplicate"])
def test_uncertain_evidence_recovers(snapshot, issue):
    client, _, db, document, publish, journal = snapshot
    host = document["hosts"][0]

    def request():
        response = client.get(PATH, headers=authorization())
        assert response.status_code == 200
        return response.json()

    if issue == "missing":
        (journal.root / "technitium.json").unlink()
        restore = publish
    elif issue == "stale":
        journal.start("technitium", "new")
        journal.finish("technitium", "new", "failed")
        def restore():
            journal.start("technitium", "abc")
            collected = datetime.now(UTC).isoformat()
            host["report"]["observed_at"] = collected
            host["report"]["capacity"]["pbs_backup"]["collected_at"] = collected
            publish()
            journal.finish("technitium", "abc", None)
    elif issue == "identity":
        host["host_identity"]["incarnation"] = 1
        publish()
        restore = lambda: (host["host_identity"].update(incarnation=2), publish())
    elif issue in {"pending", "no_identity"}:
        with sqlite3.connect(db) as connection:
            connection.execute("INSERT INTO inventory_endpoint_reviews VALUES (1)" if issue == "pending"
                               else "DELETE FROM host_identities")

        def restore():
            with sqlite3.connect(db) as connection:
                connection.execute("DELETE FROM inventory_endpoint_reviews" if issue == "pending"
                                   else "INSERT INTO host_identities VALUES (1, 'identity-secret', 2)")
    elif issue == "duplicate":
        document["hosts"].append(host)
        publish()
        restore = lambda: (document["hosts"].pop(), publish())
    else:
        target, key, value = (
            (host["report"]["dns"], "remote_tcp", "unknown") if issue == "probe"
            else (host["report"]["capacity"]["pbs_backup"], "status", "UNKNOWN")
        )
        previous = target[key]
        target[key] = value
        publish()
        restore = lambda: (target.update({key: previous}), publish())

    data = request()
    assert data["overall_health"] == "UNKNOWN"
    assert data["dns_expected"] == 1
    restore()
    assert request()["overall_health"] == "HEALTHY"


def test_ttl_and_confirmed_critical(snapshot):
    client, _, _, document, publish, journal = snapshot
    document["hosts"][0]["report"]["dns"]["remote_udp"] = "timeout"
    publish()
    data = client.get(PATH, headers=authorization()).json()
    assert data["overall_health"] == "CRITICAL"
    assert data["active_critical"] == 1
    assert data["dns_probes_successful"] == 3
    data = evidence.read_blackwatch_health(journal.root, datetime.now(UTC) + timedelta(seconds=900))
    assert data["freshness"] == "stale"
    assert data["overall_health"] == "UNKNOWN"
    assert data["last_successful_collection"]
    assert data["dns_healthy"] is None


def test_database_unavailable_and_recovers(snapshot, monkeypatch, caplog):
    client, *_ = snapshot
    def unavailable():
        raise OperationalError("connection secret")

    with monkeypatch.context() as isolated:
        isolated.setattr(evidence, "fleet_members", unavailable)
        response = client.get(PATH, headers=authorization())
    assert response.status_code == 503
    assert response.json()["overall_health"] == "UNAVAILABLE"
    assert "secret" not in response.text + caplog.text
    assert client.get(PATH, headers=authorization()).status_code == 200
