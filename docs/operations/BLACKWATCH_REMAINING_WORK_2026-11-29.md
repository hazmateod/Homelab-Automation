# BlackWatch / HIMP — Remaining Work and Integration Roadmap

**Baseline:** 2026-11-29 EST (commands and backup records cross into 2026-11-30 UTC)  
**Tracking:** [Issue #10](https://github.com/hazmateod/Homelab-Automation/issues/10) · [Draft PR #12](https://github.com/hazmateod/Homelab-Automation/pull/12)  
**Deployed HIMP release:** `9e4084d41b2b4f3e49f4e9ba87239cb015235248` (CT 600, `pve01`)  
**Latest production DNS attempt:** `061c433d09f941bf8fba81ac6eefb647` — runner success, eight reachable, **32/32** successful canary DNS results.

> This is a status and execution plan, not permission to change production systems. Preserve the distinction between a successful collection and verified findings. No passwords, cookies, API secrets, or private keys belong in this document.

## Current state / scope boundaries

| Phase | Status | Scope |
|---|---|---|
| 0 — Technitium HIMP rollout | Operational core **PASS**; closeout **OPEN** | production alerts, scoped PBS freshness, retention execution, growth comparison, PR closeout |
| 1 — ESP32 firmware | **COMPLETE — owner confirmed** | UPS telemetry, memory optimization, five-minute sleep/wake, active navigation/highlighting |
| 2 — HIMP → Home Assistant | **NOT IMPLEMENTED** | limited machine-readable health summaries, HA read-only ingest, stale data |
| 3 — ESP32 BlackWatch page | **PLACEHOLDER** | replace with HA-provided metrics, fail-closed rendering |
| 4 — HA notifications | **PLANNED** | transitions, cooldown, fallback channel independence |
| 5 — integrated acceptance | **PLANNED** | 72-hour observation, failure tests, recovery and documentation |

**Hard boundaries:** Issue #10 remains limited to the six agreed operational needs: disk blocks, inodes/growth, DNS service, log retention, PBS freshness, actionable alerting. Independent PBS backup-job analytics, restore-test databases, automated restore orchestration and automatic remediation are out of scope. Home Assistant integration belongs to a separate issue and PR. Keep HIMP→Discord independent of Home Assistant.

## Phase 0 — Close Issue #10 (priority P0)

### Already verified

- [x] Controlled production rollout of pinned PR #12 candidate `9e4084d4` on HIMP CT 600; baseline `895a6217`.
- [x] PBS snapshot of CT 600, pre-upgrade PostgreSQL logical backup on CT 610, prior HIMP application tar archive.
- [x] HIMP web process active; HTTP 303 expected authentication redirect; zero application journal errors in post-cutover smoke check.
- [x] PostgreSQL-backed scheduler six records accessible; timer enabled and repeated service runs exit 0.
- [x] Technitium inventory present; actual all-eight-server collection returns 0 unreachable/failed.
- [x] Existing `inventory/group_vars/technitium.yml` preserved and backed up before adding a canary.
- [x] Canary `unbound108.server.arpa` → `10.10.37.8`; **32/32** local/remote UDP/TCP `ok` in second production run.
- [x] Root block/inode, log-size, dated log metadata, restart-counter and retention-eligibility tasks executed across eight.
- [x] `HIMP_TECHNITIUM_DISCORD_ALERTS=1` set in root-owned mode-0600 `/etc/himp/notifications.env`.
- [x] Isolated dev Discord acceptance: three CRITICAL plus three RECOVERY via actual webhook transport, all HTTP 204, incident persistence and deduplication PASS. **Do not confuse with production delivery.**

### P0-A — Prove production notification delivery

- [ ] Confirm the current DEFAULT route and Discord destination are intended for infrastructure alerts; avoid printing the webhook.
- [ ] Read HIMP notification/event/delivery history for Technitium events and explain if no event was expected because all eight hosts were healthy.
- [ ] Execute an explicitly owner-approved, non-disruptive live transport test using the production delivery route, without falsifying production DNS failure or changing incident identity.
- [ ] Verify Discord message arrival **and** HIMP delivery status/HTTP response; retain event ID and timestamp.
- [ ] Record duplicate suppression, UNKNOWN preservation and recovery behavior using existing isolated fixtures. State that failed deliveries do **not** automatically retry while the same critical incident remains active.
- [ ] Document disable procedure: set `HIMP_TECHNITIUM_DISCORD_ALERTS=0` and respect per-service reload semantics; do not remove webhook settings shared by other notifications.

**Accept:** traceable production notification delivery plus correct incident lifecycle; secrets remain protected.

### P0-B — Enroll existing PBS freshness (largest remaining item)

- [ ] Read-only inventory for **all eight** expected DNS LXCs, including `pve01`, `pve02`, and two standalone hypervisors. CT IDs differ from HIMP DNS hostnames.
- [ ] For each hostname, record **current** HIMP `host_id`, incarnation, endpoint IP, approved source Proxmox node, PBS hostname, datastore, namespace, backup type `ct`, backup ID, PBS group owner and backup cadence.
- [ ] Prove latest expected snapshot exists in the proper namespace; distinguish `Blackwatch` from other scopes.
- [ ] Approve warning/critical freshness windows consistent with actual backup cadence and `not_before` enrollment cutover; no blanket assumptions.
- [ ] Store read-only PBS token and scoped binding JSON outside source control with restrictive permissions; configure `HIMP_TECHNITIUM_PBS_CONFIG` in approved service environment.
- [ ] Run one bounded production read-only probe, inspect `pbs_backup` per host, record snapshot timestamp/age/status and UNKNOWN reasons.
- [ ] Verify in isolated tests: stale snapshot, missing snapshot, wrong namespace/owner, expired token, duplicate binding, changed host identity, inaccessible PBS. Fail closed to UNKNOWN, WARNING or CRITICAL according to evidence.

**Accept:** all enrolled expected backups explicitly classified using verified identity and scoped snapshot evidence; missing evidence is never healthy.

### P0-C — Retention and growth

- [ ] Distinguish `/etc/cron.daily/technitium-log-retention` *exists/is executable* from *actually ran and succeeded*. Eligibility checks alone are not execution evidence.
- [ ] Validate approximately 90-day log retention against oldest/newest dated files and changes over time; collect last-run evidence where available.
- [ ] Decide whether to deploy reviewed optional durable retention instrumentation. If not, retain `retention_execution=UNKNOWN` and an operator-owned verification step. Never claim PASS from skipped digest tasks.
- [ ] Compare two or more current, identity-bound disk/inode/log samples at a sufficient time interval; review growth warnings before enabling any threshold.
- [ ] Preserve **80% WARNING / 90% CRITICAL** block-and-inode thresholds. No automated cleanup or service restarts.

**Accept:** evidence-backed capacity trends; honest retention status; no disruptive modifications.

### P0-D — Release documentation / PR lifecycle

- [ ] Record production cutover SHA, command outputs, first partial DNS probe run `ac44d13eda71443eb7ef9225e019c6a8`, final 32/32 run `061c433d09f941bf8fba81ac6eefb647`, notification/PBS results and rollback paths in Issue #10.
- [ ] Complete PR #12 final code/security review and review existing non-PR test baseline before merging. Deployed commit is **not** a substitute for merge readiness.
- [ ] Confirm the `himp` service and scheduler remain healthy across the next scheduled `health_check` (04:00 local).
- [ ] Do not merge or deploy additional code as part of this documentation change.

**Phase 0 exit gate:** all six Issue #10 requirements meet explicit evidenced acceptance or a clearly recorded approved UNKNOWN/out-of-scope exception; PR #12 reviewed and properly merged.

## Phase 1 — ESP32 Digital Homestead (COMPLETE per owner)

Owner confirmed UPS telemetry, memory optimization, five-minute idle screen sleep and release-to-wake, and active tab/nav highlighting are implemented. Source `digital-homestead-v0.4.8-application.yaml` describes `10240`-byte loop task stack and the generic flash driver. Preserve a known-good firmware and logs for recovery. Long-run stability is Phase 5 rather than reopening completed features.

## Phase 2 — HIMP → Home Assistant read-only bridge (P1, new issue)

**Rough planning effort:** 12–20 engineering hours for a production-quality first pass, not a measured commitment. Do not replace HIMP's architecture or grant Home Assistant administrative privileges.

1. **Contract:** create a small, versioned, read-only summary of persisted health (no live Ansible executions on API reads). Provide overall state, healthy/expected DNS counts, successful/expected canary checks, highest verified filesystem usage, active alert count, PBS freshness, evidence timestamp and TTL.
2. **Access:** dedicated least-privilege token (not HIMP browser admin cookie); local TLS, scope restricted to health summary, bounded response, rate controls and audit logs. No HIMP DB/PBS/SSH credentials in HA or ESP32.
3. **Fail-closed semantics:** absent/stale/duplicate/unverified identity and failed PBS reads are UNKNOWN/UNAVAILABLE; auth failure and service timeout must never leave a green state.
4. **HA side:** REST sensor / integration or supervised local bridge, with 30–60 second bounded polling **of persisted evidence only**. Normalize into stable entities; document names and diagnostic metadata.
5. **Verification:** unit/contract tests, HTTP 401/403, timeout, invalid JSON, stale data, token revocation/rotation and HIMP outage; verify HA state transitions and no remote execution triggered by a GET.
6. **Delivery:** separate PR; rollout/rollback instructions, snapshot of original HA config; no changes to current ESP32 features during first integration test.

Suggested entity IDs (names provisional):
`sensor.blackwatch_overall_health`, `sensor.blackwatch_dns_healthy`, `sensor.blackwatch_dns_probes`, `sensor.blackwatch_disk_highest`, `sensor.blackwatch_pbs_health`, `sensor.blackwatch_active_alerts`, `sensor.blackwatch_last_update`.

## Phase 3 — BlackWatch screen (P1)

- [ ] Bind existing BlackWatch page to HA entities, not direct HIMP/PostgreSQL/PBS connections.
- [ ] Display HIMP status, DNS healthy/expected, probe ratio, disk max, PBS freshness, active alerts, last-update age.
- [ ] Use amber WARNING, red CRITICAL, gray UNKNOWN/UNAVAILABLE; green only for current evidence.
- [ ] Preserve POWER UPS telemetry, touch responsiveness, 5-minute sleep/wake and active navigation; update labels on state changes to minimize LVGL/heap pressure.
- [ ] Separate `DATA LINK` from health state. The existing Internet Outage Indicator is a lamp-state indicator, **not** a verified connectivity test.

## Phase 4 — Home Assistant automations (P2)

- [ ] Alerts for DNS CRITICAL, critical disk/inode, stale expected PBS, and HIMP link down.
- [ ] Trigger on transitions, deduplicate and rate-limit; exercise CRITICAL → UNKNOWN → RECOVERY.
- [ ] Keep independent HIMP Discord delivery; HA outages must not silence it.
- [ ] Never automatically restart or remediate DNS from touchscreen taps.

## Phase 5 — Release acceptance (P1)

- [ ] Capture boot-time, free internal heap minimum, PSRAM, LVGL operation warnings, loop-stack watermark, API reconnection and MQTT/REST freshness if applicable.
- [ ] Observe 72 hours including idling, wake/release, HA reconnect, Wi-Fi outage/recovery, HIMP down/stale, PBS unavailable and active critical conditions.
- [ ] Keep ESPHome v0.4.8 known-good configuration and produce tagged v0.5 recovery bundle and nontechnical handoff.

## Delivery dependencies

```mermaid
flowchart TD
  A["Phase 0: Finish HIMP #10"] --> B["Production notifications + scoped PBS evidence"]
  C["Phase 1: ESP32 v0.4.8 completed"] --> D["Phase 3: BlackWatch page binding"]
  A --> E["Phase 2: read-only health bridge"]
  E --> F["HA verified metrics and freshness"]
  F --> D
  D --> G["Phase 4: user-facing alerts"]
  G --> H["Phase 5: 72-hour acceptance"]
```

## Rollback and recovery reference

- HIMP old release archive: `/var/backups/himp/pre-pr12-895a62173944bf700aa5ffa0139496d1a5a832c4.tar.gz` (CT 600).
- CT 600 PBS backup: `backup/ct/600/2026-11-30T01:50:26Z` in approved repository namespace.
- PostgreSQL pre-upgrade dump on CT 610: `/var/backups/himp/himp-pre-pr12-20261130T014929Z.dump`.
- Canary group-var backup: `/opt/himp/inventory/group_vars/technitium.yml.pre-dns-probe` (CT 600).
- Preserve original service timers and explicit manual operator approvals. Do not paste notification webhook, DB environment or PBS token into issues or logs.
