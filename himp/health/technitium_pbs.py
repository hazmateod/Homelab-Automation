"""Read-only PBS snapshot observations for explicitly bound Technitium targets."""

from collections import Counter
from datetime import UTC, datetime
from http.client import HTTPException, HTTPSConnection
import json
import os
import re
import stat
import subprocess
import sys
from time import monotonic
from urllib.parse import quote, urlencode


MAX_BYTES = 1024 * 1024
SCOPE_FIELDS = ("scope", "node", "server", "datastore", "namespace", "backup_type", "backup_id")


class EvidenceUnavailable(Exception):
    """A public, allowlisted failure category."""


def private_config(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid not in {0, os.geteuid()} or info.st_mode & 0o077:
            raise ValueError("unsafe PBS configuration")
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("oversized PBS configuration")
    return json.loads(data)


def snapshots(binding, credentials, deadline):
    server = binding["server"]
    if not isinstance(server, str) or not re.fullmatch(r"[A-Za-z0-9.-]{1,253}", server):
        raise ValueError("invalid PBS server")
    if not all(isinstance(binding[key], str) for key in SCOPE_FIELDS):
        raise ValueError("invalid PBS scope")
    if binding["backup_type"] != "ct" or not re.fullmatch(r"[1-9][0-9]{2,8}", binding["backup_id"]):
        raise ValueError("invalid PBS group")
    query = urlencode({
        "ns": binding["namespace"],
        "backup-type": binding["backup_type"],
        "backup-id": binding["backup_id"],
    })
    path = "/api2/json/admin/datastore/" + quote(binding["datastore"], safe="") + "/snapshots?" + query
    timeout = min(4, deadline - monotonic())
    if timeout <= 0:
        raise EvidenceUnavailable("collection_deadline")
    connection = HTTPSConnection(server, 8007, timeout=timeout)
    try:
        connection.request("GET", path, headers={
            "Authorization": "PBSAPIToken " + credentials["token_id"] + ":" + credentials["secret"],
            "Accept-Encoding": "identity",
        })
        response = connection.getresponse()
        if response.status in {401, 403}:
            raise EvidenceUnavailable("authentication_or_permission")
        if response.status != 200:
            raise EvidenceUnavailable("unexpected_response")
        data = bytearray()
        while True:
            if monotonic() >= deadline or len(data) > MAX_BYTES:
                raise EvidenceUnavailable("collection_limit")
            chunk = response.read1(min(65536, MAX_BYTES + 1 - len(data)))
            if not chunk:
                break
            data.extend(chunk)
        return json.loads(data)["data"]
    finally:
        connection.close()


def classify(binding, rows, now):
    warning, critical = (binding[name] for name in ("warning_hours", "critical_hours"))
    if type(warning) is not int or type(critical) is not int or not 0 < warning < critical:
        raise ValueError("invalid PBS thresholds")
    cutoff = datetime.fromisoformat(binding["not_before"])
    if cutoff.utcoffset() is None or cutoff > now:
        raise ValueError("invalid PBS enrollment timestamp")
    earliest = cutoff.timestamp()
    owner = binding["owner"]
    if not isinstance(owner, str) or not owner:
        raise ValueError("missing PBS group owner")
    if not isinstance(rows, list) or len(rows) > 10000:
        raise ValueError("invalid PBS snapshot list")
    valid = {}
    for row in rows:
        if (row.get("backup-type"), row.get("backup-id")) != (binding["backup_type"], binding["backup_id"]):
            raise ValueError("unexpected PBS backup group")
        # The request is already scoped to one namespace. Validate an echoed namespace if present.
        if row.get("ns", binding["namespace"]) != binding["namespace"]:
            raise ValueError("unexpected PBS namespace")
        if row.get("owner") != owner:
            raise ValueError("unexpected PBS group owner")
        timestamp = row["backup-time"]
        files = row["files"]
        if type(timestamp) is not int or timestamp > now.timestamp() or not isinstance(files, list):
            raise ValueError("invalid PBS snapshot metadata")
        if not all(isinstance(file, dict) and isinstance(file.get("filename"), str) for file in files):
            raise ValueError("invalid PBS file metadata")
        # PBS leaves size unset when loading the snapshot manifest failed.
        size = row.get("size")
        if timestamp >= earliest and files and type(size) is int and size > 0:
            if timestamp in valid:
                raise ValueError("ambiguous PBS snapshot")
            valid[timestamp] = row
    if not valid:
        return {"status": "UNKNOWN", "reason": "no_completed_snapshot_evidence"}
    timestamp = max(valid)
    age = now.timestamp() - timestamp
    status = "CRITICAL" if age >= critical * 3600 else "WARNING" if age >= warning * 3600 else "HEALTHY"
    verification = valid[timestamp].get("verification") or {}
    verification = {"ok": "PASS", "failed": "FAIL"}.get(verification.get("state"), "UNKNOWN")
    return {
        "status": status, "reason": "snapshot_age",
        "snapshot": datetime.fromtimestamp(timestamp, UTC).isoformat(),
        "age_seconds": int(age), "verification": verification,
        "missed_freshness_window": status in {"WARNING", "CRITICAL"},
    }


def attach_pbs(document, current_bindings, config, *, fetch=snapshots, now=None):
    """Publish opted-in snapshot evidence only for current, unique, approved bindings."""
    now = now or datetime.now(UTC)
    deadline = monotonic() + 20
    definitions = config.get("bindings", [])
    scope_counts = Counter(tuple(row.get(key) for key in SCOPE_FIELDS[2:]) for row in definitions
                           if row.get("policy") != "not_configured")
    for row in document["hosts"]:
        report = row.get("report", {})
        capacity = report.get("capacity")
        if not isinstance(capacity, dict):
            continue
        evidence = {"status": "UNKNOWN", "reason": "missing_binding",
                    "collected_at": now.isoformat(), "restore_verification": "UNKNOWN",
                    "backup_job": "UNKNOWN"}
        capacity["pbs_backup"] = evidence
        name = row.get("hostname")
        candidate = current_bindings.get(name, {})
        identity = {key: candidate.get(key) for key in ("host_id", "incarnation")}
        if not candidate or row.get("host_identity") != identity:
            continue
        matches = [entry for entry in definitions if entry.get("hostname") == name
                   and entry.get("host_id") == identity["host_id"]
                   and entry.get("incarnation") == identity["incarnation"]]
        if len(matches) != 1:
            if matches:
                evidence["reason"] = "ambiguous_binding"
            continue
        binding = matches[0]
        if binding.get("ip") != candidate.get("ip") or not candidate.get("ip"):
            evidence["reason"] = "endpoint_binding_mismatch"
            continue
        if binding.get("policy") == "not_configured":
            evidence.update(status="NOT_CONFIGURED", reason="verified_policy_absence")
            continue
        try:
            if not all(binding.get(key) for key in ("scope", "node", "server", "datastore", "backup_id")):
                raise ValueError("incomplete scoped binding")
            if scope_counts[tuple(binding[key] for key in SCOPE_FIELDS[2:])] != 1:
                evidence["reason"] = "ambiguous_binding"
                continue
            evidence.update(classify(binding, fetch(binding, config["servers"][binding["server"]], deadline), now))
            evidence.update(warning_hours=binding["warning_hours"], critical_hours=binding["critical_hours"])
            evidence["scope"] = {key: binding[key] for key in SCOPE_FIELDS}
        except EvidenceUnavailable as error:
            evidence["reason"] = str(error)
        except (OSError, HTTPException):
            evidence["reason"] = "transport_unavailable"
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
            evidence["reason"] = "invalid_evidence"

def collect_pbs(document, bindings, config_path, timeout):
    """Keep DNS evidence publishable even when the PBS worker is unavailable."""
    if timeout <= 0:
        reason = "collection_deadline"
    else:
        try:
            worker = subprocess.run(
                [sys.executable, "-m", "himp.health.technitium_pbs"],
                input=json.dumps([document, bindings, config_path]),
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                timeout=timeout, check=False,
            )
            if worker.returncode == 0:
                return json.loads(worker.stdout)
            reason = "invalid_configuration_or_worker_failure"
        except subprocess.TimeoutExpired:
            reason = "collection_deadline"
        except (OSError, ValueError, RecursionError):
            reason = "worker_unavailable"
    for row in document["hosts"]:
        capacity = row.get("report", {}).get("capacity")
        if isinstance(capacity, dict):
            capacity["pbs_backup"] = {
                "status": "UNKNOWN", "reason": reason,
                "collected_at": datetime.now(UTC).isoformat(),
                "restore_verification": "UNKNOWN", "backup_job": "UNKNOWN",
            }
    return document


def surface_backup_findings(document):
    """Expose backup problems through existing host health issues."""
    for row in document["hosts"]:
        backup = row.get("report", {}).get("capacity", {}).get("pbs_backup")
        if not isinstance(backup, dict):
            continue
        health = row["health"]
        status = backup.get("status")
        if status in {"WARNING", "CRITICAL"}:
            message = (
                f"PBS snapshot age exceeds the {status.lower()} threshold. "
                "Check the backup schedule and the latest snapshot in the enrolled namespace."
            )
        elif status == "UNKNOWN":
            message = (
                "PBS snapshot freshness is unknown. Check the scoped snapshot listing, "
                "collector access and the host enrollment."
            )
        else:
            continue
        health.setdefault("issues", []).append(message)
        health["earned"] = 0
        if status == "CRITICAL" or health.get("status") != "CRITICAL":
            health["status"] = "CRITICAL" if status == "CRITICAL" else "WARNING"


def main():
    try:
        document, bindings, path = json.load(sys.stdin)
        attach_pbs(document, bindings, private_config(path))
        json.dump(document, sys.stdout)
        return 0
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
