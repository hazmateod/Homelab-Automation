"""Fixture coverage for the Technitium health filter contract."""

import pytest

from playbooks.filter_plugins.technitium_health import (
    technitium_dns_result,
    technitium_units,
)


def unit(name, *, canonical=None, enabled=True, active=True, directory="/etc/dns"):
    return {
        "item": name,
        "rc": 0,
        "stdout": "\n".join([
            f"Id={canonical or name}",
            "LoadState=loaded",
            f"ActiveState={'active' if active else 'inactive'}",
            f"UnitFileState={'enabled' if enabled else 'disabled'}",
            f"ExecStart={{ path=/usr/bin/dotnet ; argv[]=/usr/bin/dotnet /opt/technitium/dns/DnsServerApp.dll {directory} ; }}",
            "NRestarts=226000",
            "MainPID=77",
            "DynamicUser=no",
        ]),
    }


@pytest.mark.parametrize("primary", ["dns.service", "technitium.service"])
def test_supported_primary_units(primary):
    other = "dns.service" if primary == "technitium.service" else "technitium.service"
    report = technitium_units([unit(primary), unit(other, enabled=False, active=False)])
    assert report["units"][primary]["active"]
    assert report["units"][primary]["restarts"] == 226000
    assert not report["duplicate_enabled"]


def test_equivalence_requires_distinct_enabled_units_and_matching_arguments():
    primary = unit("dns.service")
    assert technitium_units([primary, unit("technitium.service")])["duplicate_enabled"]
    assert not technitium_units([
        primary, unit("technitium.service", canonical="dns.service")
    ])["duplicate_enabled"]
    assert not technitium_units([
        primary, unit("technitium.service", directory="/etc/other")
    ])["duplicate_enabled"]


def test_permission_denial_and_missing_unit_have_distinct_evidence():
    report = technitium_units([
        {"item": "dns.service", "rc": 1, "stderr": "Access denied"},
        {"item": "technitium.service", "rc": 1, "stdout": "LoadState=not-found"},
    ])
    assert report["errors"] == {"dns.service": "no_permission"}
    assert report["units"] == {}


@pytest.mark.parametrize(("status", "expected"), [
    ("SERVFAIL", "servfail"), ("REFUSED", "refused"), ("NXDOMAIN", "nxdomain"),
    ("NOERROR", "ok"),
])
def test_dns_response_status(status, expected):
    result = {
        "rc": 0,
        "stdout": f";; ->>HEADER<<- opcode: QUERY, status: {status}, id: 1\n"
                  "probe.example. 10 IN A 192.0.2.1",
    }
    assert technitium_dns_result(result, "probe.example", "192.0.2.1") == expected


@pytest.mark.parametrize(("result", "outcome"), [
    ({"rc": 9, "stdout": "connection timed out"}, "timeout"),
    ({"rc": 124}, "timeout"),
    ({"rc": 2}, "unknown"),
    ({"skipped": True}, "unknown"),
    ({"rc": 0, "stdout": "status: NOERROR,"}, "unknown"),
    ({"rc": 0, "stdout": ";; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 1"}, "unexpected_answer"),
])
def test_dns_timeout_missing_tool_and_missing_expected_answer(result, outcome):
    assert technitium_dns_result(result, "probe.example", "192.0.2.1") == outcome


@pytest.mark.parametrize(("flags", "record", "outcome"), [
    ("qr rd ra", "other.example. 10 IN A 192.0.2.1", "unexpected_answer"),
    ("qr rd ra", "probe.example. 10 IN A 192.0.2.2", "unexpected_answer"),
    ("qr tc rd ra", "probe.example. 10 IN A 192.0.2.1", "truncated"),
    ("qr rd ra", "PROBE.example. 10 IN A 192.0.2.1", "ok"),
])
def test_dns_requires_the_canary_owner_and_untruncated_answer(flags, record, outcome):
    output = (
        ";; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 1\n"
        f";; flags: {flags}; QUERY: 1, ANSWER: 1\n{record}"
    )
    assert technitium_dns_result(
        {"rc": 0, "stdout": output}, "probe.example.", "192.0.2.1"
    ) == outcome


def test_restart_trend_rejects_replaced_and_stale_hosts():
    import json

    from playbooks.filter_plugins.technitium_health import technitium_restart_trend

    identity = {"host_id": 1, "incarnation": 2}
    binding = {**identity, "ip": "192.0.2.1", "user": "observer"}
    sample = {
        "boot_id": "boot",
        "observed_at": "2026-11-23T01:03:00Z",
        "service_state": {"units": {"dns.service": {"restarts": 226000, "definition_id": "original"}}},
    }
    old = {
        **sample,
        "observed_at": "2026-11-23T01:00:00Z",
        "service_state": {"units": {"dns.service": {"restarts": 225997, "definition_id": "original"}}},
    }
    previous = json.dumps({"hosts": [{"host_identity": identity, "report": old}]})
    assert technitium_restart_trend(sample, previous, binding, binding["ip"], "observer") == {
        "dns.service": {"delta": 3, "seconds": 180}
    }
    for change in ({"incarnation": 3}, {"host_id": 2}, {"ip": "192.0.2.2"}):
        assert not technitium_restart_trend(
            sample, previous, {**binding, **change}, binding["ip"], "observer"
        )
    for change in ({"observed_at": "2026-11-25T01:00:00Z"}, {"boot_id": "replacement"}):
        assert not technitium_restart_trend(
            {**sample, **change}, previous, binding, binding["ip"], "observer"
        )


@pytest.mark.parametrize(("count", "definition", "minutes", "expected"), [
    (10, "original", 15, 0),
    (11, "original", 15, 1),
    (12, "original", 15, 2),
    (13, "original", 15, 3),
    (14, "original", 15, 4),
    (14, "original", 16, None),
    (1, "original", 1, None),
    (14, "replacement", 1, None),
    (14, None, 1, None),
    (None, "original", 1, None),
])
def test_restart_evidence_boundaries(count, definition, minutes, expected):
    import json

    from playbooks.filter_plugins.technitium_health import technitium_restart_trend

    identity = {"host_id": 41, "incarnation": 3}
    binding = {**identity, "ip": "192.0.2.1", "user": "observer"}
    current = {
        "boot_id": "boot",
        "observed_at": f"2026-11-23T01:{minutes:02d}:00Z",
        "service_state": {"units": {"dns.service": {
            "restarts": count, "definition_id": definition,
        }}},
    }
    old = {
        **current, "observed_at": "2026-11-23T01:00:00Z",
        "service_state": {"units": {"dns.service": {
            "restarts": 10, "definition_id": "original",
        }}},
    }
    previous = json.dumps({"hosts": [
        {"host_identity": {"host_id": 42, "incarnation": 3}, "report": current},
        {"host_identity": identity, "report": old},
    ]})
    from playbooks.filter_plugins.technitium_health import technitium_restart_warning

    result = technitium_restart_trend(current, previous, binding, binding["ip"], "observer")
    assert result == (
        {} if expected is None else {"dns.service": {"delta": expected, "seconds": minutes * 60}}
    )
    assert technitium_restart_warning(result) is (expected is not None and expected >= 3)


@pytest.mark.parametrize("targets", ["local", "mixed", "unreachable", "midrun", "uid", "dns", "boot", "filesystem", "backup", "retention", "blocked", "dns_tier", "capacity_tier"])
def test_health_playbook_records_current_host_outcomes(tmp_path, targets):
    import json
    import os
    from pathlib import Path
    import shutil
    import subprocess

    ansible = shutil.which("ansible-playbook")
    if ansible is None:
        pytest.skip("ansible-playbook is required for the local integration test")

    repo = Path(__file__).resolve().parents[2]
    playbooks = tmp_path / "playbooks"
    shutil.copytree(repo / "playbooks" / "filter_plugins", playbooks / "filter_plugins")
    shutil.copy(repo / "playbooks" / "run_health.yml", playbooks)
    shutil.copytree(repo / "plugins" / "technitium", tmp_path / "plugins" / "technitium")
    commands = tmp_path / "bin"
    commands.mkdir()
    fake_systemctl = commands / "systemctl"
    fake_systemctl.write_text(
        "#!/bin/sh\n"
        "for name do :; done\n"
        "if [ \"$name\" != dns.service ]; then echo LoadState=not-found; exit 1; fi\n"
        "cat <<'UNIT'\n" + unit("dns.service")["stdout"] + "\nUNIT\n"
    )
    fake_dig = commands / "dig"
    fake_dig.write_text(
        "#!/bin/sh\n"
        '[ "$1" = -r ] || exit 2\n'
        "printf '%s\\n' ';; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 1' "
        "'wrong.example. 10 IN A 192.0.2.1'\n"
    )
    for command in (fake_systemctl, fake_dig):
        command.chmod(0o755)

    inventory = tmp_path / "inventory"
    local_host = "fixture ansible_host=127.0.0.1 ansible_connection=local ansible_become=false"
    unreachable_host = (
        "offline ansible_host=127.0.0.1 ansible_connection=ssh "
        "ansible_port=1 ansible_user=test ansible_ssh_timeout=2"
    )
    transport = tmp_path / "connection_plugins"
    transport.mkdir()
    (transport / "disconnect.py").write_text(
        "from pathlib import Path\n"
        "from ansible.errors import AnsibleConnectionFailure\n"
        "from ansible.plugins.connection.local import Connection as LocalConnection\n"
        "DOCUMENTATION = 'name: disconnect\\nshort_description: Local test transport'\n"
        "class Connection(LocalConnection):\n"
        "    transport = 'disconnect'\n"
        "    def exec_command(self, cmd, *args, **kwargs):\n"
        "        if 'AnsiballZ_command.py' in cmd:\n"
        f"            counter = Path({str(tmp_path / 'commands')!r})\n"
        "            count = int(counter.read_text()) + 1 if counter.exists() else 1\n"
        "            counter.write_text(str(count))\n"
        f"            if count == {{'midrun': 1, 'uid': 3, 'dns': 4, 'boot': 6, 'filesystem': 7, 'backup': 9, 'retention': 10}}.get({targets!r}):\n"
        "                raise AnsibleConnectionFailure('simulated disconnect after setup')\n"
        "        return super().exec_command(cmd, *args, **kwargs)\n"
    )
    midrun_host = (
        "offline ansible_host=127.0.0.1 ansible_connection=disconnect "
        "ansible_user=test ansible_become=false"
    )
    hosts = {
        "local": [local_host],
        "dns_tier": [local_host],
        "capacity_tier": [local_host],
        "blocked": [local_host, unreachable_host],
        "mixed": [local_host, unreachable_host],
        "unreachable": [unreachable_host],
        **dict.fromkeys(("midrun", "uid", "dns", "boot", "filesystem", "backup", "retention"), [midrun_host]),
    }[targets]
    inventory.write_text("\n".join(["[technitium]", *hosts, ""]))
    artifact = tmp_path / "reports" / "health" / "technitium.json"
    artifact.parent.mkdir(parents=True)
    artifact.write_text(json.dumps({"hosts": [{"hostname": "retired", "health": {
        "status": "HEALTHY", "earned": 10, "possible": 10,
    }}]}))
    process = subprocess.run(
        [
            ansible, "-i", str(inventory), str(playbooks / "run_health.yml"),
            "-e", json.dumps({
                "plugin": "technitium",
                "himp_technitium_tier": targets.removesuffix("_tier") if targets.endswith("_tier") else "full",
                "inventory_group": "technitium",
                "technitium_probe_name": "probe.example",
                "technitium_probe_address": "192.0.2.1",
                "himp_require_technitium_ssh": targets == "blocked",
                "himp_health_disabled_hosts": ["offline"] if targets == "blocked" else [],
                "himp_host_bindings": {"offline": {
                    "host_id": 41, "incarnation": 3, "ip": "127.0.0.1", "user": "test",
                }},
            }),
        ],
        cwd=tmp_path,
        env={
            **os.environ,
            "PATH": f"{commands}:{os.environ['PATH']}",
            "ANSIBLE_CONNECTION_PLUGINS": str(transport),
            "ANSIBLE_KEEP_REMOTE_FILES": "1",
        },
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert process.returncode == 0, process.stdout + process.stderr
    rows = {row["hostname"]: row for row in json.loads(artifact.read_text())["hosts"]}
    assert set(rows) == {host.split()[0] for host in hosts}
    if targets.endswith("_tier"):
        document = json.loads(artifact.read_text())
        assert document["tier"] == targets.removesuffix("_tier")
        report = rows["fixture"]["report"]
        assert report["observed_at"]
        if targets == "dns_tier":
            assert set(report["dns"]) == {"local_udp", "local_tcp", "remote_udp", "remote_tcp"}
            assert "capacity" not in report
            assert "Read root filesystem" not in process.stdout
        else:
            assert "dns" not in report
            assert "used_inode_percent" in report["capacity"]["root"]
            assert report["capacity"]["query_log_bytes"] is None
        return
    if targets == "blocked":
        assert rows["fixture"]["report"]["collection_status"] == "unverified"
        assert rows["offline"]["report"]["collection_status"] == "disabled"
        assert all(row["health"]["status"] == "UNKNOWN" for row in rows.values())
        assert "Read candidate Technitium systemd units" not in process.stdout
        return
    if targets != "local":
        offline = rows["offline"]
        assert offline["host_identity"] == {"host_id": 41, "incarnation": 3}
        assert offline["health"]["status"] == "UNKNOWN"
        assert offline["report"] == {"collection_status": "unreachable"}
        if targets in {"midrun", "uid", "dns", "boot", "filesystem", "backup", "retention"}:
            assert offline["health"]["issues"] == ["Host health collection did not complete"]
    if targets not in {"local", "mixed"}:
        return
    host = rows["fixture"]
    assert host["report"]["service"] == "dns.service"
    assert host["report"]["dns"] == dict.fromkeys(
        ("local_udp", "local_tcp", "remote_udp", "remote_tcp"), "unexpected_answer"
    )
    assert host["health"]["status"] == "CRITICAL"
    assert "wrong.example" not in artifact.read_text()
@pytest.mark.parametrize(("percent", "severity"), [
    (79, "healthy"), (80, "warning"), (89, "warning"), (90, "critical"),
])
def test_capacity_boundaries_and_retention_evidence(percent, severity):
    from playbooks.filter_plugins.technitium_health import technitium_capacity_report

    report = technitium_capacity_report(
        {"rc": 0, "stdout": f"blocks free usage inodes free used\n5000 300 {percent}% 2000 500 75%"},
        [
            {"item": "/root/backups", "rc": 0, "stdout": "600\t/root/backups"},
            {"item": "/var/log/technitium/dns", "rc": 1, "stdout": "100\tpartial"},
        ],
        {"rc": 0, "stdout": "86400.000\n950400.000"},
        {"exists": True, "isreg": True, "executable": True},
        "1970-04-02T00:00:00Z",
    )
    assert report["root"]["severity"] == severity
    assert report["root"]["available_bytes"] == 307200
    assert report["local_backup_bytes"] == 600
    assert report["query_log_bytes"] is None
    assert report["eligible_logs"] == 1
    assert report["last_successful_retention"] is None
    assert report["pbs_backup"] == "unknown"
    assert report["restore_verification"] == "unknown"


@pytest.mark.parametrize(("sample", "severity"), [
    ("1000 500 44% 1000 0 100%", "critical"),
    ("1000 0 44% 1000 950 5%", "critical"),
    ("1000 -1 44% 1000 950 5%", "unknown"),
    ("1000 500 44% 1000 -1 5%", "unknown"),
    ("1000 500 44% 1000 0 5%", "unknown"),
    ("1000 1001 44% 1000 950 5%", "unknown"),
    ("1000 - 44% 1000 0 100%", "critical"),
    ("1000 150 85% 1000 150 85%", "warning"),
    ("1000 500 44% 1000 950 5%", "healthy"),
    ("malformed", "unknown"),
    ("", "unknown"),
])
def test_capacity_reconciles_block_and_inode_evidence(sample, severity):
    from playbooks.filter_plugins.technitium_health import technitium_capacity_report

    result = technitium_capacity_report(
        {"rc": 0, "stdout": "header\n" + sample}, [], {}, {}, "2026-11-29T00:00:00Z",
    )
    assert result["root"].get("severity", "unknown") == severity


class InventoryInt(int):
    """Represent the integer subclass returned by the Ansible inventory loader."""


@pytest.mark.parametrize(("percent", "expected"), [(80, "warning"), (90, "critical")])
def test_capacity_policy_accepts_inventory_integer_subclasses(percent, expected):
    from playbooks.filter_plugins.technitium_health import (
        technitium_capacity_report, technitium_capacity_trend,
    )

    observed_at = "2026-11-29T00:00:00Z"
    capacity = technitium_capacity_report(
        {"rc": 0, "stdout": f"header\n1000 {1000 - 10 * percent} {percent}% 1000 950 5%"},
        [], {}, {}, observed_at,
    )
    policy = {
        "warning_percent": InventoryInt(80),
        "critical_percent": InventoryInt(90),
        "hysteresis_points": InventoryInt(2),
        "low_free_bytes": InventoryInt(1024),
        "rapid_growth_bytes_per_hour": InventoryInt(1024),
    }

    result = technitium_capacity_trend(capacity, "", None, observed_at, policy)
    assert result["root"]["severity"] == expected


@pytest.mark.parametrize("value", [True, False, "80", 80.0, 0, -1, InventoryInt(-1)])
def test_capacity_policy_rejects_invalid_integer_values(value):
    from playbooks.filter_plugins.technitium_health import technitium_capacity_trend

    capacity = {"root": {}, "query_log_bytes": None, "local_backup_bytes": None}
    with pytest.raises(ValueError, match="Invalid Technitium capacity policy: warning_percent"):
        technitium_capacity_trend(
            capacity, "", None, "2026-11-29T00:00:00Z", {"warning_percent": value},
        )


def test_capacity_growth_hysteresis_and_deduplication():
    import json
    from playbooks.filter_plugins.technitium_health import (
        technitium_capacity_report, technitium_capacity_trend,
    )

    binding = {"host_id": "server", "incarnation": 1}
    policy = {"low_free_bytes": 200_000, "rapid_growth_bytes_per_hour": 30_000}

    def collect(used, free, time, previous=""):
        report = technitium_capacity_report(
            {"rc": 0, "stdout": f"header\n1000 {free} {used}% 1000 950 5%"},
            [], {}, {}, time,
        )
        return technitium_capacity_trend(report, previous, binding, time, policy)

    start = "2026-11-29T00:00:00Z"
    original = collect(90, 100, start)
    assert original["root"]["severity"] == "critical"
    assert original["new_alerts"] == ["block_capacity_critical", "low_free_space"]

    def artifact(capacity, time, identity=binding):
        return json.dumps({"hosts": [{
            "host_identity": identity, "report": {"observed_at": time, "capacity": capacity},
        }]})

    previous = artifact(original, start)
    retained = collect(88, 120, "2026-11-29T01:00:00Z", previous)
    assert retained["root"]["severity"] == "critical"
    assert retained["new_alerts"] == []
    growth = collect(94, 60, "2026-11-29T01:00:00Z", previous)
    assert growth["growth"]["root_used_bytes"] == 40960
    assert growth["new_alerts"] == ["rapid_growth_root_used_bytes"]
    recovered = collect(76, 240, "2026-11-29T01:00:00Z", previous)
    assert recovered["root"]["severity"] == "healthy"
    assert recovered["alerts"] == []
    stale = collect(88, 120, "2026-11-30T01:00:00Z", previous)
    assert stale["root"]["severity"] == "warning"
    assert stale["growth"]["root_used_bytes"] is None
    replaced = collect(88, 120, "2026-11-29T01:00:00Z",
                       artifact(original, start, {"host_id": "server", "incarnation": 2}))
    assert replaced["root"]["severity"] == "warning"
    assert replaced["growth"]["root_used_bytes"] is None


def test_retention_drift_and_daily_backup_eligibility_are_independent_of_success():
    from playbooks.filter_plugins.technitium_health import (
        technitium_capacity_report, technitium_capacity_trend,
    )

    observed_at = "2026-11-29T00:00:00Z"
    report = technitium_capacity_report(
        {"rc": 0, "stdout": "header\n1000 500 44% 1000 950 5%"},
        [], {}, {"exists": True, "isreg": True, "executable": True}, observed_at,
    )
    report.update(oldest_log_age_days=92, retention_daily_eligible=False,
                  local_backup_daily_eligible=True)
    result = technitium_capacity_trend(report, "", None, observed_at, {})
    assert result["root"]["severity"] == "warning"
    assert result["alerts"] == [
        "retention_over_grace_period", "retention_job_not_daily_eligible",
        "local_backup_job_daily_eligible",
    ]
    assert result["last_successful_retention"] is None
    assert result["pbs_backup"] == "unknown"
