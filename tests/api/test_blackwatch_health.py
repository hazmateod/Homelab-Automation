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


def test_tiered_mixed_age_invalidation_and_recovery(snapshot, monkeypatch):
    from integrations.home_assistant.custom_components.blackwatch_health.client import validate

    client, _, db, document, _, full = snapshot
    monkeypatch.setenv("HIMP_TIERED_MONITORING", "1")

    def publish_tier(tier, failure=None):
        journal = HealthAttempts(full.root / tier)
        journal.start("technitium", tier)
        document["attempt_id"] = tier
        document["tier"] = tier
        document["hosts"][0]["report"]["observed_at"] = datetime.now(UTC).isoformat()
        artifact = journal.root / "candidate"
        artifact.write_text(json.dumps(document))
        journal.finish("technitium", tier, failure, artifact if not failure else None,
                       journal.root / "technitium.json")

    def read():
        response = client.get(PATH, headers=authorization())
        assert response.status_code == 200, response.text
        return validate(response.content)

    publish_tier("dns")
    publish_tier("capacity")
    assert read()["overall_health"] == "HEALTHY"
    publish_tier("dns", "timeout")
    data = read()
    assert data["overall_health"] == "UNKNOWN"
    assert data["components"]["dns"]["state"] == "stale"
    assert data["components"]["capacity"]["state"] == "current"
    assert data["disk_highest_percent"] == 52
    assert data["dns_probes_successful"] is None
    publish_tier("dns")
    assert read()["overall_health"] == "HEALTHY"
    aged = evidence.read_blackwatch_health(full.root, datetime.now(UTC) + timedelta(minutes=11))
    assert aged["components"]["dns"]["state"] == "stale"
    assert aged["components"]["capacity"]["state"] == "current"
    with sqlite3.connect(db) as connection:
        connection.execute("UPDATE host_identities SET current_incarnation=3")
    assert read()["overall_health"] == "UNKNOWN"


def test_tier_runner_excludes_full_and_partial_launches(tmp_path, monkeypatch):
    from fcntl import LOCK_EX, flock
    from himp.sdk.health import PluginHealthRunner

    runner = PluginHealthRunner()
    monkeypatch.setattr(runner, "REPORT_DIR", tmp_path)
    with (tmp_path / ".technitium-fleet.lock").open("a") as lock:
        flock(lock, LOCK_EX)
        for tier in ("full", "dns", "capacity"):
            result = runner.health("technitium", timeout=1, tier=tier)
            assert not result.success
            assert "already running" in result.warnings[0]
    assert not (tmp_path / ".attempts.sqlite3").exists()


def test_attempt_journal_replaces_samples_and_preserves_grade_after_failure(tmp_path):
    journal = HealthAttempts(tmp_path)
    destination = tmp_path / "technitium.json"
    for i in range(15):
        journal.start("technitium", str(i))
        candidate = tmp_path / "candidate"
        candidate.write_text(str(i))
        assert journal.finish("technitium", str(i), None, candidate, destination) is None
    journal.start("technitium", "failed")
    assert journal.finish("technitium", "failed", "timeout") == "timeout"
    assert destination.read_text() == "14"
    assert len(journal.all()) == 1
    assert journal.read("technitium")["completed_at"]


@pytest.mark.parametrize("tier", ["dns", "capacity"])
def test_tiered_critical_survives_unrelated_staleness_until_expiry_or_recovery(
    snapshot, monkeypatch, tier,
):
    from integrations.home_assistant.custom_components.blackwatch_health.client import validate

    client, _, db, document, _, full = snapshot
    monkeypatch.setenv("HIMP_TIERED_MONITORING", "1")
    full.start("technitium", "later")
    full.finish("technitium", "later", "timeout")
    journal = HealthAttempts(full.root / tier)
    report = document["hosts"][0]["report"]
    root_usage = report["capacity"]["root"]

    def publish(critical):
        journal.start("technitium", "critical" if critical else "recovered")
        observed = datetime.now(UTC)
        report["observed_at"] = observed.isoformat()
        document.update(tier=tier, attempt_id="critical" if critical else "recovered")
        if tier == "dns":
            report["dns"]["remote_tcp"] = "servfail" if critical else "ok"
        else:
            root_usage["severity"] = "critical" if critical else "healthy"
        candidate = journal.root / "candidate"
        candidate.write_text(json.dumps(document))
        journal.finish("technitium", document["attempt_id"], None, candidate,
                       journal.root / "technitium.json")
        return observed

    observed = publish(True)
    response = client.get(PATH, headers=authorization())
    assert response.status_code == 200
    assert response.json()["overall_health"] == "CRITICAL"
    summary = validate(response.content)
    assert summary["overall_health"] == "CRITICAL"
    assert summary["components"][tier]["state"] == "current"
    assert summary["components"]["full"]["state"] == "stale"
    assert validate(response.content, observed + timedelta(
        seconds=summary["components"][tier]["ttl_seconds"],
    ))["overall_health"] == "UNKNOWN"

    publish(False)
    assert validate(client.get(PATH, headers=authorization()).content)["overall_health"] == "UNKNOWN"
    publish(True)
    with sqlite3.connect(db) as connection:
        connection.execute("UPDATE host_identities SET current_incarnation=3")
    response = client.get(PATH, headers=authorization())
    assert validate(response.content)["overall_health"] == "UNKNOWN"
    assert response.json()["components"][tier]["critical_until"] is None
