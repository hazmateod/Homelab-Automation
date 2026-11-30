"""Reduce Technitium probe output to allowlisted report fields."""

from datetime import datetime
from hashlib import sha256
from ipaddress import IPv4Address
import json
import re


def technitium_units(results):
    units = {}
    commands = {}
    errors = {}
    for result in results:
        unit = result["item"]
        values = dict(
            line.split("=", 1) for line in result.get("stdout", "").splitlines()
            if "=" in line
        )
        if values.get("LoadState") == "not-found":
            continue
        if result.get("rc") != 0 or values.get("LoadState") != "loaded":
            errors[unit] = (
                "no_permission" if re.search(
                    r"permission denied|access denied", result.get("stderr", ""), re.I
                ) else "unknown"
            )
            continue
        command = re.search(r"argv\[\]=([^;]+?)\s*;", values.get("ExecStart", ""))
        if not command or not re.search(r"(?:^|[ /])DnsServerApp\.dll(?:\s|$)", command[1]):
            errors[unit] = "unknown"
            continue
        canonical = values.get("Id")
        if canonical not in {"dns.service", "technitium.service"}:
            errors[unit] = "unknown"
            continue
        commands[canonical] = command[1].strip()
        units[canonical] = {
            "definition_id": sha256(commands[canonical].encode()).hexdigest(),
            "active": values.get("ActiveState") == "active",
            "enabled": values.get("UnitFileState") in {"enabled", "enabled-runtime"},
            "restarts": _count(values.get("NRestarts")),
            "pid": _count(values.get("MainPID")),
            "dynamic_user": values.get("DynamicUser") == "yes",
        }
    enabled_commands = [commands[name] for name, unit in units.items() if unit["enabled"]]
    return {
        "units": units,
        "errors": errors,
        "duplicate_enabled": len(enabled_commands) > len(set(enabled_commands)),
    }


def _count(value):
    return int(value) if value and re.fullmatch(r"[0-9]{1,20}", value) else None


def technitium_dns_result(result, name, expected):
    """Verify a direct A answer for the configured canary."""
    if result.get("skipped"):
        return "unknown"
    try:
        expected = str(IPv4Address(expected))
    except ValueError:
        return "unknown"

    output = result.get("stdout", "")
    if result.get("rc") == 124 or (
        result.get("rc") != 0
        and re.search(r"timed out|no servers could be reached", output, re.I)
    ):
        return "timeout"
    if result.get("rc") != 0:
        return "unknown"

    status = re.findall(
        r"^;; ->>HEADER<<- opcode: QUERY, status: ([A-Z]+),", output, re.M
    )
    if len(status) != 1:
        return "unknown"
    if status[0] in {"SERVFAIL", "REFUSED", "NXDOMAIN"}:
        return status[0].lower()
    if status[0] != "NOERROR":
        return "unknown"
    if any("tc" in flags.split() for flags in re.findall(r"^;; flags: ([^;]*);", output, re.M)):
        return "truncated"

    owner = name.rstrip(".").lower() + "."
    return "ok" if any(
        len(fields) == 5
        and fields[0].lower() == owner
        and fields[1].isdigit()
        and fields[2:4] == ["IN", "A"]
        and fields[4] == expected
        for fields in (line.split() for line in output.splitlines())
    ) else "unexpected_answer"


def technitium_restart_trend(evidence, previous_json, binding, address, user):
    """Compare a recent sample only when both executions bind the same host."""
    if not binding or binding.get("ip") != address or binding.get("user") != user:
        return {}
    identity = {key: binding.get(key) for key in ("host_id", "incarnation")}
    if any(value is None for value in identity.values()) or not evidence.get("boot_id"):
        return {}
    try:
        previous = json.loads(previous_json)
        matching = [
            row["report"] for row in previous["hosts"]
            if row.get("host_identity") == identity
        ]
        if len(matching) != 1:
            return {}
        old = matching[0]
        if old["boot_id"] != evidence["boot_id"]:
            return {}
        elapsed = (
            datetime.fromisoformat(evidence["observed_at"])
            - datetime.fromisoformat(old["observed_at"])
        ).total_seconds()
        if not 0 < elapsed <= 900:
            return {}
        old_units = old["service_state"]["units"]
        deltas = {}
        for name, unit in evidence["service_state"]["units"].items():
            current = unit["restarts"]
            old_unit = old_units.get(name, {})
            definition = unit.get("definition_id")
            if not definition or definition != old_unit.get("definition_id"):
                continue
            prior = old_unit.get("restarts")
            if type(current) is int and type(prior) is int and current >= prior:
                deltas[name] = {"delta": current - prior, "seconds": elapsed}
        return deltas
    except (TypeError, AttributeError, KeyError, ValueError, RecursionError):
        return {}


def technitium_capacity_report(disk, directories, ages, job, observed_at):
    """Keep capacity and eligibility facts without filenames or log contents."""
    report = {
        "root": {},
        "query_log_bytes": None,
        "local_backup_bytes": None,
        "oldest_log_age_days": None,
        "eligible_logs": None,
        "retention_job_executable": None,
        "last_successful_retention": None,
        "pbs_backup": "unknown",
        "restore_verification": "unknown",
    }
    if disk.get("rc") == 0:
        rows = disk.get("stdout", "").splitlines()
        fields = rows[-1].split() if len(rows) == 2 else []
        if len(fields) == 6:
            size, available, percent, inodes, free_inodes, inode_percent = (
                _count(value.removesuffix("%")) for value in fields
            )
            block_status = _resource_severity(size, available, percent)
            inode_status = _resource_severity(inodes, free_inodes, inode_percent, exact=True)
            report["root"] = {
                "total_bytes": size * 1024 if size is not None else None,
                "available_bytes": available * 1024 if available is not None else None,
                "used_percent": percent,
                "total_inodes": inodes,
                "available_inodes": free_inodes,
                "used_inode_percent": inode_percent,
                "block_severity": block_status,
                "inode_severity": inode_status,
                "severity": max(
                    (block_status, inode_status),
                    key=("healthy", "unknown", "warning", "critical").index,
                ),
            }
    labels = {
        "/var/log/technitium/dns": "query_log_bytes",
        "/root/backups": "local_backup_bytes",
    }
    for directory in directories:
        label = labels.get(directory.get("item"))
        size, separator, _ = directory.get("stdout", "").partition("\t")
        if label and directory.get("rc") == 0 and separator:
            report[label] = _count(size)
    if ages.get("rc") == 0:
        timestamps = ages.get("stdout", "").splitlines()
        if all(re.fullmatch(r"[0-9]{1,20}(?:\.[0-9]{1,20})?", value) for value in timestamps):
            observation = datetime.fromisoformat(observed_at).timestamp()
            oldest_days = [
                max(0, int((observation - float(value)) // 86400))
                for value in timestamps
            ]
            report["oldest_log_age_days"] = max(oldest_days, default=None)
            report["eligible_logs"] = sum(days >= 90 for days in oldest_days)
    if "exists" in job:
        report["retention_job_executable"] = bool(job.get("isreg") and job.get("executable"))
    return report


def _resource_severity(total, available, percent, *, exact=False):
    if (
        not total or available is None or available > total or percent is None
        or (exact and percent != (100 * (total - available) + total - 1) // total)
    ):
        return "unknown"
    if available == 0:
        return "critical"
    if percent >= 90:
        return "critical"
    if percent >= 80:
        return "warning"
    return "healthy"


def technitium_retention_state(result, expected, observed_at, eligible, wrapper=None):
    state = {"retention_execution": "UNKNOWN", "last_successful_retention": None,
             "retention_attempt": None, "retention_config_drift": None}
    if result.get("rc") != 0 or not expected or len(result.get("stdout", "")) > 16384:
        return state
    try:
        record = json.loads(result["stdout"])
        rows = record["attempts"]
        if record["version"] != 1 or not isinstance(rows, list) or len(rows) > 15:
            return state
        now = datetime.fromisoformat(observed_at)
        success = record["last_success"]
        if not rows:
            if success is None:
                state["retention_execution"] = "NEVER_RUN"
            return state

        def completed(row):
            finished = datetime.fromisoformat(row["completed_at"])
            started = datetime.fromisoformat(row["started_at"])
            code = row["exit_code"]
            if not started <= finished <= now or type(code) is not int:
                raise ValueError("invalid retention execution")
            if row["status"] != ("success" if code == 0 else "failed"):
                raise ValueError("incoherent retention execution")
            return finished

        latest = rows[-1]
        finished = completed(latest)
        if success is not None:
            successful_at = completed(success)
            if success["exit_code"] != 0 or successful_at > finished:
                return state
        if latest["exit_code"] == 0 and success != latest:
            return state
        drift = (
            latest.get("program_sha256") != expected
            or record.get("current_program_sha256") != expected
            or (wrapper is not None and record.get("current_wrapper_sha256") != wrapper)
        )
        state["retention_config_drift"] = drift
        if success and success.get("program_sha256") == expected:
            state["last_successful_retention"] = success["completed_at"]
        state["retention_attempt"] = {
            "completed_at": latest["completed_at"], "exit_code": latest["exit_code"],
        }
        if drift or latest["exit_code"]:
            state["retention_execution"] = "FAILED"
        elif eligible is False or (now - finished).total_seconds() >= 36 * 3600:
            state["retention_execution"] = "STALE"
        elif eligible is True:
            state["retention_execution"] = "SUCCESS"
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        pass
    return state


def technitium_capacity_trend(capacity, previous_json, identity, observed_at, policy):
    """Compare only fresh capacity observations for the same bound host."""
    root = dict(capacity["root"])
    baseline = None
    elapsed = None
    if identity:
        try:
            matching = [
                row["report"] for row in json.loads(previous_json)["hosts"]
                if row.get("host_identity") == identity
            ]
            if len(matching) == 1:
                old = matching[0]
                elapsed = (
                    datetime.fromisoformat(observed_at) - datetime.fromisoformat(old["observed_at"])
                ).total_seconds()
                if 0 < elapsed <= 86400:
                    candidate = old.get("capacity")
                    if isinstance(candidate, dict) and isinstance(candidate.get("root"), dict):
                        baseline = candidate
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            pass

    old_root = (baseline or {}).get("root", {})
    elapsed = elapsed if baseline else None
    grows = {}
    for field in ("query_log_bytes", "local_backup_bytes"):
        current, prior = capacity[field], (baseline or {}).get(field)
        grows[field] = current - prior if type(current) is int and type(prior) is int else None
    free = root.get("available_bytes")
    if root.get("total_bytes") == old_root.get("total_bytes"):
        prior = old_root.get("available_bytes")
        grows["root_used_bytes"] = prior - free if type(prior) is int and type(free) is int else None
    else:
        grows["root_used_bytes"] = None

    def configured(name, default=None):
        value = policy.get(name, default)
        if value is None:
            return None
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise ValueError(f"Invalid Technitium capacity policy: {name}")
        return value

    warning = configured("warning_percent", 80)
    critical = configured("critical_percent", 90)
    hysteresis = configured("hysteresis_points", 2)
    low_free = configured("low_free_bytes")
    rapid_growth = configured("rapid_growth_bytes_per_hour")
    if None in (hysteresis, warning, critical) or not 0 < hysteresis < warning < critical <= 100:
        raise ValueError("Invalid Technitium capacity threshold ordering")

    severities = []
    for prefix, percent in (("block", "used_percent"), ("inode", "used_inode_percent")):
        status = root.get(f"{prefix}_severity", "unknown")
        if status == "unknown":
            severities.append(status)
            continue
        used = root[percent]
        prior = old_root.get(f"{prefix}_policy_severity")
        available = root["available_bytes" if prefix == "block" else "available_inodes"]
        if available == 0 or used >= critical or (prior == "critical" and used >= critical - hysteresis):
            status = "critical"
        elif used >= warning or (prior in {"critical", "warning"} and used >= warning - hysteresis):
            status = "warning"
        else:
            status = "healthy"
        root[f"{prefix}_policy_severity"] = status
        severities.append(status)

    alerts = [
        f"{prefix}_capacity_{status}"
        for prefix, status in zip(("block", "inode"), severities)
        if status in {"warning", "critical"}
    ]
    if low_free is not None and type(free) is int and free < low_free:
        alerts.append("low_free_space")
    if rapid_growth is not None and elapsed:
        for field, delta in grows.items():
            if delta is not None and delta * 3600 >= rapid_growth * elapsed:
                alerts.append(f"rapid_growth_{field}")
    if capacity.get("retention_execution") in {"FAILED", "STALE", "NEVER_RUN"}:
        alerts.append("retention_execution_" + capacity["retention_execution"].lower())
    oldest = capacity.get("oldest_log_age_days")
    if type(oldest) is int and oldest >= 92:
        alerts.append("retention_over_grace_period")
    if capacity.get("retention_daily_eligible") is False:
        alerts.append("retention_job_not_daily_eligible")
    if capacity.get("local_backup_daily_eligible") is True:
        alerts.append("local_backup_job_daily_eligible")
    if (grows["local_backup_bytes"] or 0) > 0:
        alerts.append("local_backup_footprint_growing")
    previous_alerts = (baseline or {}).get("alerts")
    if not isinstance(previous_alerts, list):
        previous_alerts = []
    severity = max(
        (*severities, "warning" if alerts else "healthy"),
        key=("healthy", "unknown", "warning", "critical").index,
    )
    return {
        **capacity,
        "root": dict(root, severity=severity),
        "growth": {"elapsed_seconds": elapsed, **grows},
        "alerts": alerts,
        "new_alerts": [alert for alert in alerts if alert not in previous_alerts],
    }


def technitium_restart_warning(deltas):
    """Warn on three additional restarts during a comparable sample window."""
    return any(sample["delta"] >= 3 for sample in deltas.values())


class FilterModule:
    def filters(self):
        return {
            "technitium_units": technitium_units,
            "technitium_restart_warning": technitium_restart_warning,
            "technitium_restart_trend": technitium_restart_trend,
            "technitium_retention_state": technitium_retention_state,
            "technitium_capacity_report": technitium_capacity_report,
            "technitium_capacity_trend": technitium_capacity_trend,
            "technitium_dns_result": technitium_dns_result,
        }
