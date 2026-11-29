from datetime import UTC, datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy

import pytest

from himp.health.technitium_pbs import EvidenceUnavailable, attach_pbs, private_config
from playbooks.filter_plugins.technitium_health import technitium_retention_state


NOW = "2026-11-29T00:00:00+00:00"
DIGEST = "a" * 64


def execution(time, code, digest=DIGEST):
    return {"started_at": time, "completed_at": time, "exit_code": code,
            "status": "success" if code == 0 else "failed", "program_sha256": digest}


@pytest.mark.parametrize(("scenario", "expected"), [
    ("success", "SUCCESS"), ("failure", "FAILED"), ("missing", "UNKNOWN"),
    ("empty", "NEVER_RUN"), ("stale", "STALE"), ("corrupt", "UNKNOWN"),
    ("disabled", "STALE"), ("changed", "FAILED"), ("truncated", "UNKNOWN"),
    ("future", "UNKNOWN"), ("unfinished", "UNKNOWN"),
])
def test_retention_states(scenario, expected):
    success = execution("2026-11-28T12:00:00+00:00", 0)
    record = {"version": 1, "attempts": [success], "last_success": success,
              "current_program_sha256": DIGEST}
    if scenario == "failure":
        record["attempts"].append(execution(NOW, 1))
    if scenario == "empty":
        record.update(attempts=[], last_success=None)
    if scenario in {"stale", "future"}:
        latest = execution("2026-11-27T12:00:00+00:00" if scenario == "stale"
                           else "2026-11-30T12:00:00+00:00", 0)
        record.update(attempts=[latest], last_success=latest)
    if scenario == "changed":
        record["current_program_sha256"] = "b" * 64
    if scenario == "unfinished":
        record["attempts"].append(dict(execution(NOW, 1), status="running", completed_at=None))
    if scenario == "truncated":
        record.pop("last_success")
    result = {"rc": 1 if scenario == "missing" else 0,
              "stdout": "{" if scenario == "corrupt" else json.dumps(record)}
    state = technitium_retention_state(result, DIGEST, NOW, scenario != "disabled")
    assert state["retention_execution"] == expected
    if scenario == "failure":
        assert state["last_successful_retention"] == success["completed_at"]
        assert state["retention_attempt"]["exit_code"] == 1


def test_retention_writer_preserves_success_and_rejects_unpinned_program(tmp_path, monkeypatch):
    tool = Path(__file__).resolve().parents[1] / "tools" / "technitium-retention-evidence.py"
    run = runpy.run_path(str(tool))["run"]
    original_trusted = run.__globals__["trusted"]
    if os.geteuid() != 0:
        # Temporary isolated fixture files are owned by the test account.
        monkeypatch.setitem(run.__globals__, "trusted", lambda info, kind: original_trusted(
            type("FixtureStat", (), {"st_mode": info.st_mode, "st_uid": 0})(), kind,
        ))
    fd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        program = b"exit 0\n"
        assert run(fd, program, sha256(program).hexdigest()) == 0
        for _ in range(16):
            assert run(fd, b"exit 0\n", DIGEST) == 126
    finally:
        os.close(fd)
    state = json.loads((tmp_path / "status.json").read_text())
    assert len(state["attempts"]) == 15
    assert state["last_success"]["exit_code"] == 0
    assert state["attempts"][-1]["status"] == "failed"
    assert (tmp_path / "status.json").stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize(("scenario", "status", "reason"), [
    ("fresh", "HEALTHY", "snapshot_age"), ("stale", "CRITICAL", "snapshot_age"),
    ("warning", "WARNING", "snapshot_age"),
    ("missing", "UNKNOWN", "no_completed_snapshot_evidence"),
    ("unreachable", "UNKNOWN", "transport_unavailable"),
    ("auth", "UNKNOWN", "authentication_or_permission"),
    ("ambiguous", "UNKNOWN", "ambiguous_binding"),
    ("namespace", "UNKNOWN", "invalid_evidence"),
    ("incarnation", "UNKNOWN", "missing_binding"),
    ("endpoint", "UNKNOWN", "endpoint_binding_mismatch"),
    ("no_policy", "NOT_CONFIGURED", "verified_policy_absence"),
    ("malformed", "UNKNOWN", "invalid_evidence"),
    ("unfinished", "UNKNOWN", "no_completed_snapshot_evidence"),
    ("verification_failed", "HEALTHY", "snapshot_age"),
])
def test_scoped_pbs_evidence(scenario, status, reason):
    now = datetime.fromisoformat(NOW)
    binding = dict(
        hostname="resolver", host_id="himp-dev-id", incarnation=1, ip="192.0.2.1",
        scope="standalone-prox", node="prox", server="pbs.example", datastore="primary",
        namespace="standalone", backup_type="ct", backup_id="600", owner="backup@pbs!one",
        not_before="2026-11-01T00:00:00+00:00", warning_hours=26, critical_hours=50,
    )
    snapshot = {
        "backup-type": "ct", "backup-id": "600", "ns": "standalone",
        "owner": binding["owner"],
        "backup-time": int(now.timestamp() - {"stale": 52, "warning": 28}.get(scenario, 2) * 3600),
        "files": [{"filename": "root.pxar.didx"}], "size": 100,
    }
    if scenario == "unfinished":
        snapshot.pop("size")
    if scenario == "namespace":
        snapshot["ns"] = "blackwatch"
    if scenario == "malformed":
        snapshot["files"] = "bad"
    if scenario == "verification_failed":
        snapshot["verification"] = {"state": "failed"}
    configured = [binding, dict(binding, hostname="unrelated", host_id="other",
                                scope="blackwatch", namespace="blackwatch")]
    if scenario == "ambiguous":
        configured[1]["namespace"] = "standalone"
    if scenario == "no_policy":
        binding["policy"] = "not_configured"
    if scenario == "incarnation":
        binding["incarnation"] = 2
    if scenario == "endpoint":
        binding["ip"] = "192.0.2.2"

    def fetch(scope, *args):
        assert scope["scope"] == "standalone-prox"
        if scenario == "unreachable":
            raise OSError("secret must not appear")
        if scenario == "auth":
            raise EvidenceUnavailable("authentication_or_permission")
        return [] if scenario == "missing" else [snapshot]

    capacity = {}
    identity = {"host_id": "himp-dev-id", "incarnation": 1}
    attach_pbs(
        {"hosts": [{"hostname": "resolver", "host_identity": identity,
                    "report": {"capacity": capacity}}]},
        {"resolver": {**identity, "ip": "192.0.2.1"}},
        {"bindings": configured, "servers": {"pbs.example": {}}}, fetch=fetch, now=now,
    )
    evidence = capacity["pbs_backup"]
    assert (evidence["status"], evidence["reason"]) == (status, reason)
    assert evidence["restore_verification"] == "UNKNOWN"
    assert "secret" not in json.dumps(evidence)
    if scenario == "verification_failed":
        assert evidence["verification"] == "FAIL"


def test_private_pbs_config_rejects_symlinks_and_public_permissions(tmp_path):
    config = tmp_path / "pbs.json"
    config.write_text("{}")
    config.chmod(0o644)
    with pytest.raises(ValueError):
        private_config(config)
    config.chmod(0o600)
    link = tmp_path / "link"
    link.symlink_to(config)
    with pytest.raises(OSError):
        private_config(link)
    assert private_config(config) == {}


def test_retention_atomic_publication_preserves_prior_file_on_failed_rename(tmp_path, monkeypatch):
    tool = Path(__file__).resolve().parents[1] / "tools" / "technitium-retention-evidence.py"
    write_status = runpy.run_path(str(tool))["write_status"]
    status = tmp_path / "status.json"
    status.write_text('{"prior": true}')
    fd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)

    def fail_rename(source, destination, **kwargs):
        assert status.read_text() == '{"prior": true}'
        assert json.loads((tmp_path / source).read_text()) == {"new": True}
        assert destination == "status.json"
        raise OSError("injected rename failure")

    monkeypatch.setattr(os, "rename", fail_rename)
    try:
        with pytest.raises(OSError):
            write_status(fd, {"new": True})
    finally:
        os.close(fd)
    assert status.read_text() == '{"prior": true}'
    assert list(tmp_path.iterdir()) == [status]


def test_pbs_total_deadline_keeps_dns_report_and_clears_old_backup_success(tmp_path, monkeypatch):
    from time import monotonic
    from himp.health.technitium_pbs import collect_pbs

    # Delay DNS in the actual worker process, before socket timeouts take effect.
    (tmp_path / "sitecustomize.py").write_text(
        "import socket, time\n"
        "def stalled(*args, **kwargs):\n"
        "    time.sleep(30)\n"
        "socket.getaddrinfo = stalled\n"
    )
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    identity = {"host_id": "resolver-id", "incarnation": 1}
    config = tmp_path / "pbs.json"
    config.write_text(json.dumps({
        "bindings": [dict(identity, hostname="resolver", ip="192.0.2.1",
                          scope="standalone", node="pve", server="pbs.example",
                          namespace="standalone", datastore="primary",
                          backup_type="ct", backup_id="600", owner="test")],
        "servers": {"pbs.example": {"token_id": "test", "secret": "unused"}},
    }))
    config.chmod(0o600)
    document = {"hosts": [dict(
        hostname="resolver", host_identity=identity, health={"status": "HEALTHY"},
        report={"capacity": {"pbs_backup": {"status": "HEALTHY"}}},
    )]}
    start = monotonic()
    observed = collect_pbs(document, {"resolver": dict(identity, ip="192.0.2.1")}, str(config), 1)
    assert monotonic() - start < 5
    host, = observed["hosts"]
    assert host["health"]["status"] == "HEALTHY"
    backup = host["report"]["capacity"]["pbs_backup"]
    assert backup["status"] == "UNKNOWN"
    assert backup["reason"] == "collection_deadline"


@pytest.mark.parametrize(("backup_status", "initial", "expected"), [
    ("WARNING", "HEALTHY", "WARNING"),
    ("CRITICAL", "WARNING", "CRITICAL"),
    ("UNKNOWN", "HEALTHY", "WARNING"),
    ("UNKNOWN", "CRITICAL", "CRITICAL"),
    ("HEALTHY", "HEALTHY", "HEALTHY"),
    ("NOT_CONFIGURED", "HEALTHY", "HEALTHY"),
])
def test_backup_findings_are_visible_in_host_health(backup_status, initial, expected):
    from himp.health.technitium_pbs import surface_backup_findings

    health = {"status": initial, "earned": 10 if initial == "HEALTHY" else 0}
    document = {"hosts": [{
        "health": health,
        "report": {"dns": {"local_tcp": "ok"},
                   "capacity": {"pbs_backup": {"status": backup_status}}},
    }]}
    surface_backup_findings(document)
    assert health["status"] == expected
    assert health["earned"] == (10 if expected == "HEALTHY" else 0)
    assert bool(health.get("issues")) is (backup_status in {"WARNING", "CRITICAL", "UNKNOWN"})
    assert document["hosts"][0]["report"]["dns"] == {"local_tcp": "ok"}
