"""
Plugin Health Engine.
"""

from fcntl import LOCK_EX, LOCK_NB, flock
import json
import logging
import os
from pathlib import Path
import subprocess
import time
from tempfile import TemporaryDirectory
from uuid import uuid4

from himp.config import config
from himp.database.host_identity import HostIdentityRepository
from himp.health.attempts import HealthAttempts
from himp.health.parser import HealthArtifactParser
from himp.models.execution import Execution
from himp.plugins.loader import PluginLoader


TECHNITIUM_SSH_OPTIONS = (
    "-o StrictHostKeyChecking=yes -o UpdateHostKeys=no "
    "-o ControlMaster=no -o ControlPath=none -o BatchMode=yes"
)


class PluginHealthRunner:

    REPORT_DIR = Path("reports/health")

    def __init__(self):

        self.loader = PluginLoader()

    def health(self, name, timeout=None, *, tier="full"):
        if tier not in {"full", "dns", "capacity"} or (tier != "full" and name != "technitium"):
            raise ValueError("Invalid health collection tier")
        if name != "technitium":
            return self._health(name, timeout, tier)
        self.REPORT_DIR.mkdir(parents=True, exist_ok=True)
        with (self.REPORT_DIR / ".technitium-fleet.lock").open("a") as lock:
            try:
                flock(lock, LOCK_EX | LOCK_NB)
            except BlockingIOError:
                result = Execution(plugin=name)
                result.success = False
                result.return_code = 1
                result.add_warning("Technitium fleet collection already running.")
                return result
            return self._health(name, timeout, tier, lock.fileno())

    def _health(self, name, timeout, tier, lock_fd=None):
        plugin = self.loader.find(name)

        if plugin is None:

            result = Execution(plugin=name)
            result.success = False
            result.return_code = 1
            result.add_warning("Plugin not found.")

            return result

        result = Execution(plugin=plugin.id)

        result.health_attempt_id = uuid4().hex
        start = time.perf_counter()
        identity_repository = HostIdentityRepository()
        bindings = identity_repository.execution_bindings()
        if plugin.id == "technitium":
            fleet = {
                row["hostname"] for row in identity_repository.current()
                if row["group_name"] == plugin.inventory_group
            }
            bindings = {name: binding for name, binding in bindings.items() if name in fleet}
        identity_options = (
            ["--extra-vars", json.dumps({"himp_host_bindings": bindings})]
            if bindings or plugin.id == "technitium" else []
        )

        from himp.database.host_automation_policies import (
            HostAutomationPolicyRepository,
        )
        import re

        disabled = HostAutomationPolicyRepository().disabled_hosts()

        command = [
            "ansible-playbook",
            "-i",
            config.inventory,
            "playbooks/run_health.yml",
            "-e",
            f"plugin={plugin.id}",
            "-e",
            f"inventory_group={plugin.inventory_group}",
            "-e",
            f"himp_health_attempt_id={result.health_attempt_id}",
            *identity_options,
        ]

        if disabled and plugin.id != "technitium":
            for hostname in disabled:
                if not re.fullmatch(r"[A-Za-z0-9_.-]+", hostname):
                    raise ValueError(
                        "Invalid hostname in automation exclusion policy"
                    )

            exclusions = "all" + "".join(
                f":!{hostname}"
                for hostname in sorted(disabled)
            )

            command.extend(["--limit", exclusions])

        report_root = self.REPORT_DIR if tier == "full" else self.REPORT_DIR / tier
        attempts = HealthAttempts(report_root)
        attempts.start(plugin.id, result.health_attempt_id)
        destination = report_root / f"{plugin.id}.json"
        with TemporaryDirectory(dir=report_root) as directory:
            artifact = Path(directory).resolve() / destination.name
            command.extend(["-e", json.dumps({"himp_health_output": str(artifact)})])
            failure = None
            try:
                options = {}
                if plugin.id == "technitium":
                    command.extend(["-e", json.dumps({
                        "ansible_host_key_checking": True,
                        "ansible_ssh_host_key_checking": True,
                        "ansible_ssh_args": TECHNITIUM_SSH_OPTIONS,
                        "himp_require_technitium_ssh": True,
                        "himp_health_disabled_hosts": sorted(disabled),
                        "himp_technitium_tier": tier,
                    })])
                    options["env"] = {**os.environ, "LC_ALL": "C.UTF-8"}
                    options["pass_fds"] = (lock_fd,)
                if tier != "full":
                    options.update(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                process = subprocess.run(command, check=False, timeout=timeout, **options)
                result.return_code = process.returncode
                if process.returncode:
                    failure = "execution_failed"
            except subprocess.TimeoutExpired:
                result.return_code = 124
                failure = "timeout"
            except OSError:
                failure = "runner_unavailable"

            if failure is None:
                if not artifact.is_file():
                    failure = "artifact_missing"
                elif tier != "full" and artifact.stat().st_size > 2 * 1024 * 1024:
                    failure = "artifact_oversized"
                else:
                    try:
                        report = HealthArtifactParser().parse(artifact)
                        if (
                            report is None or report.summary.plugin != plugin.id
                            or report.metadata.data.get("attempt_id") != result.health_attempt_id
                        ):
                            failure = "artifact_invalid"
                    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
                        failure = "artifact_invalid"

            pbs_config = os.environ.get("HIMP_TECHNITIUM_PBS_CONFIG")
            if failure is None and plugin.id == "technitium" and tier == "full" and pbs_config:
                from himp.health.technitium_pbs import collect_pbs, surface_backup_findings

                try:
                    remaining = 20 if timeout is None else timeout - (time.perf_counter() - start)
                    document = collect_pbs(report.metadata.data, bindings, pbs_config, min(20, remaining))
                    surface_backup_findings(document)
                    artifact.write_text(json.dumps(document), encoding="utf-8")
                except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
                    result.add_warning("PBS-enriched health evidence could not be published.")
                    failure = "pbs_evidence_unavailable"

            failure = attempts.finish(
                plugin.id, result.health_attempt_id, failure,
                None if failure else artifact, destination,
            )
        if (
            failure is None and plugin.id == "technitium"
            and os.environ.get("HIMP_TECHNITIUM_DISCORD_ALERTS") == "1"
            and (tier != "full" or os.getenv("HIMP_TIERED_MONITORING") != "1")
        ):
            from himp.health.technitium_alerts import publish_technitium_alerts

            try:
                if not os.environ.get("HIMP_DISCORD_WEBHOOK_URL", "").strip():
                    raise ValueError("Discord webhook is not configured")
                current_bindings = identity_repository.execution_bindings()
                publish_technitium_alerts(
                    attempts,
                    report.metadata.data,
                    {name: binding for name, binding in bindings.items()
                     if current_bindings.get(name) == binding},
                    HostAutomationPolicyRepository().disabled_hosts(),
                )
            except Exception:
                # Alert errors must not invalidate a successfully published health report.
                result.add_warning("Technitium notification processing failed. Check notification history.")
        if tier != "full" and failure:
            logging.getLogger("himp.health").warning(
                "Technitium collection failed tier=%s category=%s", tier, failure,
            )
        result.elapsed = round(time.perf_counter() - start, 3)
        result.success = failure is None
        if result.success:
            result.add_artifact(str(destination))
        else:
            result.return_code = result.return_code or 1
            result.add_warning(f"Health collection failed: {failure}.")

        return result

    def health_all(
        self,
        timeout=None,
    ):

        return [
            self.health(
                plugin.id,
                timeout=timeout,
            )
            for plugin in self.loader.plugins()
            if plugin.supports_health()
        ]
