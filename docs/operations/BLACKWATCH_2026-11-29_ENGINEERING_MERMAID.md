# BlackWatch — 2026-11-29 Engineering Record and Mermaid Diagrams

**Scope:** Sunday Nov 29, 2026 EST, with backups and report files dated Nov 30 UTC.  
**Evidence:** production terminal logs, two uploaded full Technitium Ansible transcripts, HIMP Issue #10 / PR #12, ESP32 YAML/crash/log files, and owner-confirmed v0.4.8 feature completion.  
**Safeguards:** commands with secrets are intentionally redacted; some diagrams describe the procedure rather than asserting a step not witnessed. No remote DNS services were modified during the read-only monitoring checks.

## Executive outcomes

- HIMP production CT 600 upgraded **`895a62173944bf700aa5ffa0139496d1a5a832c4` → `9e4084d41b2b4f3e49f4e9ba87239cb015235248`** with pre-upgrade backup and rollback archive.
- Post-cutover web service active; HTTP 303 login redirect, protected health API returned “Authentication required”; no application journal errors in sampled window.
- PostgreSQL-backed schedules confirmed (**six rows**). `himp-scheduler.timer` resumed and service executed successfully (`ExecMainStatus=0`, `Due tasks: 0`).
- Technitium Discord feature flag enabled in root-owned mode-0600 environment file. **No real production alert delivery confirmed**; six synthetic critical/recovery messages previously passed through the actual Discord transport in development.
- First eight-host production health attempt `ac44d13eda71443eb7ef9225e019c6a8`: runner PASS but DNS probes skipped due to absent canary vars.
- Existing `inventory/group_vars/technitium.yml` preserved; backup `technitium.yml.pre-dns-probe` made; canary variables added and verified with `ansible-inventory`.
- Second production attempt `061c433d09f941bf8fba81ac6eefb647`: **8/8 reachable, 32/32 DNS probes `ok`, exit 0**; capacity/inode/log collection executed. PBS freshness and durable retention evidence **not established**.
- ESP32 dashboard: UPS data, memory optimization, five-minute display sleep/release-to-wake, and active navigation/highlighting **completed per owner**. Earlier crashes and low memory headroom recorded; 72-hour stability observation not demonstrated.
- Architecture decision: HIMP performs monitoring, HA ingests curated summaries, ESP32 renders HA entities; no direct ESP32 admin/database/PBS credentials.

## Diagram 1 — Today's end-to-end timeline

```mermaid
flowchart TD
  A["Backups and pinned PR #12 staged"] --> B["Pause HIMP scheduler and web service"]
  B --> C["Install pinned release 9e4084d4"]
  C --> D{"Web service healthy?"}
  D -- No --> E["Restore previous archive; restart services"]
  D -- Yes --> F["HTTP 303, protected API 401; clean sampled error journal"]
  F --> G["Read six PostgreSQL schedules"]
  G --> H["Resume scheduler: service exit 0"]
  H --> I["Enable Technitium Discord feature flag"]
  I --> J["First production eight-host check"]
  J --> K["8 reachable; DNS probes UNKNOWN / skipped"]
  K --> L["Inspect existing Technitium group vars"]
  L --> M["Backup + append DNS canary vars"]
  M --> N["Verify effective Ansible host vars"]
  N --> O["Second eight-host production check"]
  O --> P["32/32 DNS probes OK, report published"]
  P --> Q["Plan PBS / retention / production alert closeout"]
```

## Diagram 2 — Production topology and trust boundaries

```mermaid
flowchart LR
  subgraph PVE["Proxmox"]
    A["pve01 / CT 600\nHIMP + scheduler\n/opt/himp"]
    B["pve02 / CT 610\nPostgreSQL 18"]
  end
  subgraph DNS["Eight managed Technitium targets"]
    C["dns1009 / dns1011\ndns1012 / dns1013"]
    D["dns1070 / dns1071\ndns3748 / dns3749"]
  end
  E["PBS PrimaryBackup\n10.10.37.52"]
  F["Discord production route"]
  A <-->|"application DB"| B
  A -->|"Pinned SSH and Ansible\nread-only collection"| C
  A -->|"Pinned SSH and Ansible\nread-only collection"| D
  A -.->|"Scoped token / binding\nNOT enrolled yet"| E
  A -->|"Feature flag enabled\nactual production delivery unverified"| F
```

## Diagram 3 — Controlled release and rollback decision

```mermaid
flowchart TD
  A["Confirm old release SHA and staged new SHA"] --> B["Validate app archive and backups"]
  B --> C["Stop scheduler timer / oneshot / HIMP"]
  C --> D["Overlay himp/, playbooks/, plugins/"]
  D --> E["Start himp.service"]
  E --> F{"HTTP 2xx/3xx and active service?"}
  F -- "PASS: HTTP 303" --> G["Stamp release 9e4084d4"]
  G --> H["Post-cutover API and journal inspection"]
  F -- FAIL --> I["Rollback trap: extract old archive"]
  I --> J["Remove new-only health modules"]
  J --> K["Restart prior HIMP and timer"]
```

**Actual result:** succeeded, rollback not triggered. The health-check `/api/health` returned authentication-required JSON as expected for an unauthenticated request; this alone does not measure internal application data health.

## Diagram 4 — Scheduler diagnostics: wrong tool invocation vs working DB

```mermaid
flowchart TD
  A["Scheduler appeared paused after cutover"] --> B["systemd-run --wait --pipe diagnostic"]
  B --> C["status 208/STDIN; Python never executed"]
  C --> D["Use runuser with /etc/himp/database.env"]
  D --> E["Backend PostgreSQL; six schedule rows"]
  E --> F["Standalone psycopg worker shutdown warning"]
  F --> G["Start himp-scheduler.timer"]
  G --> H["Journal: HIMP initialized; Due tasks 0; exit 0"]
  H --> I["Scheduler operational"]
```

Verified daily schedules: `inventory_refresh 03:00`, `host_health_check 03:30`, `health_check 04:00`, `storage_capacity_check 04:15`; `scheduled_updates` weekly Sunday 03:15; `generate_reports` manual.

## Diagram 5 — Why the first DNS probe check reported UNKNOWN

```mermaid
flowchart TD
  A["First eight-host health run: all SSH targets reached"] --> B["Canary gate checks group variables"]
  B --> C{"probe_name AND probe_address valid?"}
  C -- "No: neither configured" --> D["Ansible skips 4 probes per host"]
  D --> E["32 results UNKNOWN; run exit 0"]
  E --> F["Inspect existing group_vars/technitium.yml"]
  F --> G["Do NOT overwrite file; backup existing metadata"]
  G --> H["Append unbound108.server.arpa / 10.10.37.8"]
  H --> I["ansible-inventory host dns1009 verifies effective values"]
  I --> J["Second production check: execute all 32"]
  J --> K["32 OK; 8/8 reachable; exit 0"]
```

Command / configuration facts:

```yaml
# Appended to /opt/himp/inventory/group_vars/technitium.yml (existing file retained)
technitium_probe_name: "unbound108.server.arpa"
technitium_probe_address: "10.10.37.8"
```

- Existing group file: service metadata, `plugin: technitium`, `technitium_port: 5380`.
- First attempted `test ! -e` safely stopped because the file existed. After inspection, `cp -a` made `technitium.yml.pre-dns-probe`.
- New file mode and owner after append: `0644 himp:himp`.
- First attempt: `ac44d13eda71443eb7ef9225e019c6a8` (23.434s).
- Second attempt: `061c433d09f941bf8fba81ac6eefb647` (success, 32/32).

## Diagram 6 — Technitium collection and evidence semantics

```mermaid
flowchart TD
  A["Pinned identity + host-key verification"] --> B["SSH service and process discovery"]
  B --> C["Four canary dig probes / host"]
  C --> D["Read root filesystem blocks and inodes"]
  D --> E["Measure logs and retention-job eligibility"]
  E --> F["Evaluate restart counters and growth policy"]
  F --> G["Publish current per-host artifact"]
  G --> H{"Scoped PBS bindings configured?"}
  H -- "No" --> I["PBS UNKNOWN / not yet enrolled"]
  H -- "Yes + verified evidence" --> J["PBS freshness classification"]
  G --> K{"Durable retention execution evidence?"}
  K -- "No / skipped" --> L["Retention execution UNKNOWN"]
  K -- "Yes" --> M["Retention classified from evidence"]
  I --> N["UI must never show false green"]
  L --> N
```

**Acceptance:** local UDP 8/8 OK; local TCP 8/8 OK; remote UDP 8/8 OK; remote TCP 8/8 OK. DNS canary tests resolve `unbound108.server.arpa` to `10.10.37.8`.

## Diagram 7 — Production notification lifecycle and verification gap

```mermaid
stateDiagram-v2
  [*] --> Healthy
  Healthy --> Critical: Verified critical evidence
  Critical --> Critical: Same condition / suppress duplicate
  Critical --> Critical: UNKNOWN / preserve incident
  Critical --> Recovered: Verified recovery
  Recovered --> Healthy
```

```mermaid
flowchart LR
  A["Verified Technitium health report"] --> B["HIMP alert incident logic"]
  B --> C["Notification route and delivery service"]
  C --> D["Discord webhook"]
  E["Production opt-in = 1"] --> B
  F["Dev: three CRITICAL + three RECOVERY HTTP 204"] -.-> C
  D --> G["Production delivery verification: OPEN"]
```

No live critical event is required merely because a healthy collection occurred. Do not synthesize fake failures in production to test alerts.

## Diagram 8 — ESP32 firmware progression and root cause / recovery

```mermaid
flowchart TD
  A["ESPHome ESP32-S3 / 7-inch 800x480\nLVGL + GT911 + HA API"] --> B["v0.4.5 session freshness and equipment warnings"]
  B --> C["v0.4.6 UPS telemetry and gauges"]
  C --> D["Stack-overflow crash: FreeRTOS vApplicationStackOverflowHook"]
  D --> E["Crash report + memory diagnostics"]
  E --> F["Raise loopTask stack to 10240 B; memory optimization"]
  F --> G["v0.4.8: five-minute LVGL idle pause"]
  G --> H["Touch release resumes, redraws, enables backlight"]
  H --> I["Active page navigation/highlighting"]
  I --> J["Owner confirms Phase 1 complete"]
  J --> K["Phase 5 later: long-run observation"]
```

**ESP32 facts from supplied files:** ESP32-S3, 16 MB flash, octal PSRAM; ESPHome 2026.10.2. Earlier diagnostic samples recorded `loopTask stack_min=2790 B` after stack increase, `internal_min=684 B` in one run, and `psram_free≈7.57 MB`. A 74ms interval warning exceeded a 70ms guidance threshold. Non-numeric HA sensor `unknown`/`unavailable` values and transient ESPHome API connection failures occurred; do not convert these into stable sensor values. The verified v0.4.8 application includes `on_idle: timeout: 5min` and touch release wake logic; the owner confirmed the remaining visual features.

## Diagram 9 — HA freshness / no-stale-green logic

```mermaid
flowchart TD
  A["HIMP persisted evidence"] --> B["Restricted, authenticated read-only metrics API"]
  B --> C{"Auth, schema and TTL valid?"}
  C -- Yes --> D["Home Assistant summary entities"]
  C -- No --> E["UNKNOWN / UNAVAILABLE"]
  D --> F{"Evidence current, identity-verified?"}
  F -- Yes --> G["Show current HEALTHY / WARNING / CRITICAL"]
  F -- No --> E
  G --> H["ESP32 BlackWatch page"]
  E --> H
  D --> I["HA automations with cooldown"]
  J["HIMP Discord"] --> K["Independent alert path"]
```

## Diagram 10 — UI and cross-project responsibility boundary

```mermaid
flowchart LR
  A["Eight Technitium nodes"] --> H["HIMP\nidentity + health + capacity"]
  B["PBS"] -.->|"approval/bindings pending"| H
  H --> S["Read-only metrics adapter\nNEW Phase 2"]
  S --> HA["Home Assistant"]
  P["Proxmox HA integration"] --> HA
  U["NUT UPS entities"] --> HA
  HA --> E["Digital Homestead ESP32\nBlackWatch + POWER tabs"]
  HA --> N["HA notifications"]
  H --> D["Independent Discord alerts"]
  E --> UI["HIMP health / DNS / PBS / storage / alerts"]
```

**BlackWatch image observed:** `BLACKWATCH INFRASTRUCTURE`, `DATA LINK`, “Infrastructure health feeds not configured yet,” `DNS/Proxmox/PBS/HIMP`, and `Internet Outage Indicator` with a note **lamp state only—not a connectivity test**. Future UI should replace placeholders with measured HA entities but preserve that distinction.

## Diagram 11 — Rollout dependencies / completion gates

```mermaid
flowchart TD
  A["Phase 0: production core PASS"] --> B["Validate production Discord delivery"]
  A --> C["Enroll identity-bound PBS freshness"]
  A --> D["Retention execution and growth evidence"]
  B --> E["Close Issue #10 after security review"]
  C --> E
  D --> E
  F["Phase 1 ESP32 firmware: complete"] --> G["Phase 3 live BlackWatch UI"]
  E --> H["Phase 2 restricted HIMP→HA integration"]
  H --> G
  G --> I["Phase 4 HA alerts"]
  I --> J["Phase 5: 72h acceptance, recovery package"]
```

## Recovery checkpoints

| Component | Verified path or key |
|---|---|
| HIMP application | CT 600 on `pve01`; `/opt/himp`; `.himp-release=9e4084d4…` |
| Old release archive | `/var/backups/himp/pre-pr12-895a62173944bf700aa5ffa0139496d1a5a832c4.tar.gz` |
| PBS CT 600 backup | `backup/ct/600/2026-11-30T01:50:26Z` |
| PostgreSQL backup | CT 610: `/var/backups/himp/himp-pre-pr12-20261130T014929Z.dump` |
| DNS canary group vars | `/opt/himp/inventory/group_vars/technitium.yml` |
| DNS canary backup | `/opt/himp/inventory/group_vars/technitium.yml.pre-dns-probe` |
| Secure alert environment | `/etc/himp/notifications.env` mode 0600 root:root |
| Generated DNS report | `/opt/himp/reports/health/technitium.json` |
| ESP32 known-good reference | Owner's verified v0.4.8 application YAML and ESPHome build |
| Documentation | [Issue #10](https://github.com/hazmateod/Homelab-Automation/issues/10) · [PR #12](https://github.com/hazmateod/Homelab-Automation/pull/12) |

### Read-only operator commands (execute on pve01)

```bash
# Release, web, timer (no secrets)
pct exec 600 -- bash -c 'cat /opt/himp/.himp-release; systemctl is-active himp.service himp-scheduler.timer'
# Scheduler completion and recent jobs
pct exec 600 -- bash -c 'systemctl show himp-scheduler.service -p Result -p ExecMainStatus; journalctl -u himp-scheduler.service -n 30 --no-pager'
# Canary variables without dumping other inventory data
pct exec 600 -- bash -c "grep -E '^technitium_probe_(name|address):' /opt/himp/inventory/group_vars/technitium.yml"
# Current per-host canary observations
pct exec 600 -- python3 -c 'import json; d=json.load(open("/opt/himp/reports/health/technitium.json")); print({x["hostname"]:x.get("report",{}).get("dns",{}) for x in d.get("hosts",[])})'
```

**Next work:** verify production alert delivery, enroll scoped PBS policy, document retention/growth evidence, finish Issue #10/PR #12; develop HA bridge in a separate issue with dedicated tests and fail-closed freshness. No new production service changes are implied by this document.
