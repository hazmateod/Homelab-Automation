# BlackWatch Home Assistant health integration

## Architecture findings at 9e4084d

- Browser routes use the HIMP session cookie and administrator dependencies. Machine authentication belongs on a dedicated GET route with no session creation.
- Technitium publishes an atomic report and tracks latest attempt state in the local SQLite attempt journal. PostgreSQL holds inventory membership, host identity and incarnation, endpoint reviews, and automation exclusions. General host health and history rows do not provide the Technitium probe, root capacity and scoped PBS observations.
- Repository constructors on the browser path can initialize tables, and the attempt journal's existing list method opens a writable connection. The integration uses a read-only lookup and a bounded inventory projection. It reuses attempt freshness and the fleet identity projector.
- PBS snapshot classification already occurs in the collector using approved scope. The consumer reads that classification and its age. Discord notifications retain their independent delivery and recovery lifecycle.
- The release baseline is the head of draft PR #12. The dedicated Issue #14 branch stacks on that evidence producer.

## Data flow

```mermaid
flowchart LR
    A[Existing HIMP collector] --> B[Technitium artifact and attempt journal]
    A --> N[Existing Discord delivery]
    B --> H[Versioned HIMP GET]
    I[Inventory and host identity] --> H
    H -->|Local HTTPS and Bearer| C[Home Assistant coordinator]
    C --> S[Seven BlackWatch entities]
```

```mermaid
flowchart TD
    G[GET health] --> K{Valid machine credential?}
    K -->|No| U[Reject request]
    K -->|Yes| E{Evidence readable?}
    E -->|No| A[503 unavailable]
    E -->|Yes| F{Current and complete?}
    F -->|No| I[Unknown or confirmed critical]
    F -->|Yes| S[Return verified aggregates]
```

## API behavior

`GET /api/v1/integrations/blackwatch/health` returns the monitored Technitium fleet's aggregate infrastructure health. The expected fleet includes active Technitium inventory members outside automation holds, including entries waiting for identity verification. Each expects four canary results. DNS healthy means the service was active and all four canaries succeeded. The disk metric is the maximum verified root block utilization. Critical and warning counts are distinct current host findings, one highest-severity finding per host. Discord incident lifecycle and delivery history remain in HIMP.

The PBS metric is the worst scoped snapshot freshness classification at collection. Its observation is constrained by the same report lifetime. All explicitly exempt hosts yield `NOT_CONFIGURED` when the collector verified each exemption. An unbound host yields incomplete evidence. Snapshot freshness and restore verification have separate meanings.

The API publishes the newest verified observation timestamp and expires the summary 900 seconds after the oldest included observation. A newer failed or in-progress attempt invalidates the cached metrics immediately. Missing, stale and partial evidence cannot return `HEALTHY`. Fresh confirmed critical evidence can still surface during partial coverage. A database error or invalid artifact returns a sanitized 503. Unknown values are null or explicitly marked `UNKNOWN`.

A machine credential has one route scope and never creates a session or user. The GET reads at most 257 inventory rows and a 2 MiB artifact. It returns fixed aggregate fields. Each worker admits at most one authorized request per second and allows one evidence read at a time. Responses use `Cache-Control: no-store`. Keep the route on the private HIMP HTTPS listener and restrict ingress to the HA source if the listener serves other networks.

## Isolated setup

1. Prepare an isolated HIMP checkout and database using a release containing the Issue #14 changes. Confirm existing Technitium collection publishes scoped evidence there. Use a collection cadence below the 15-minute TTL, with time for HA's 60-second poll and a five-second request timeout. Confirm HA and HIMP clocks are synchronized.
2. On a trusted administrator workstation, generate one 256-bit random token and its SHA-256 digest into private files. The commands below write both using mode 0600 in a newly created directory. Use the plaintext only in the HA secret store.

   ```bash
   umask 077
   workdir=$(mktemp -d)
   openssl rand -hex 32 > "$workdir/token"
   tr -d '\n' < "$workdir/token" | sha256sum | cut -d' ' -f1 > "$workdir/digest"
   ```

3. Install the digest at `/etc/himp/blackwatch.tokens`, owned by the HIMP service user with mode 0600. Keep the parent directory administrator-controlled. Configure an isolated `himp.service` drop-in with `Environment=HIMP_BLACKWATCH_TOKEN_FILE=/etc/himp/blackwatch.tokens` under `[Service]`. Reload systemd and restart the isolated HIMP service. The route is disabled when the variable is unset.
4. Copy `integrations/home_assistant/custom_components/blackwatch_health` into the isolated HA configuration's `custom_components` directory. Merge `configuration.example.yaml` into the existing `sensor:` section. Set `himp_blackwatch_token` in HA's `secrets.yaml` to the 64-character token, without a scheme prefix. Use the correct local HIMP HTTPS origin with a certificate trusted by HA, validate the YAML and restart isolated HA.
5. Confirm the seven entities in Developer Tools. Verify a live observation, then use isolated fixtures to exercise a stopped collector, invalid credentials and an unreachable HIMP. Confirm recovery after restoring each dependency. Browser access and Discord delivery continue through their existing paths.

| Entity | State |
| --- | --- |
| `sensor.blackwatch_overall_health` | Fleet severity and freshness attributes |
| `sensor.blackwatch_dns_healthy` | Verified healthy servers with expected count |
| `sensor.blackwatch_dns_probes` | Successful probes with expected count |
| `sensor.blackwatch_disk_highest` | Highest verified root block use in percent |
| `sensor.blackwatch_pbs_health` | Scoped snapshot freshness |
| `sensor.blackwatch_active_alerts` | Total findings with critical and warning attributes |
| `sensor.blackwatch_last_update` | UTC timestamp of the newest verified collection |

HA polls once per minute, verifies TLS, refuses redirects and bounds decoded responses to 4 KiB. HTTP authentication or network failures and invalid responses make the entities unavailable. A valid stale response yields unknown health and clears the metrics. The HA client retires a sample up to 65 seconds before expiry so a normal poll interval cannot leave expired data healthy.

## Rotation and revocation

1. Generate a second independent token. Use a private temporary file in the same directory as the installed digest file. Place the old and new digests on separate lines, assign the service user and mode 0600, and atomically rename the temporary file over the active file.
2. Replace the HA secret with the new token. Restart isolated HA and verify it receives current data.
3. Atomically replace the server digest file with only the new digest. The old token gets HTTP 401 on the next request without restarting HIMP. For immediate revocation without a replacement, remove the digest file. The endpoint fails closed with HTTP 503 until a valid file is installed.
4. Store the new secret in the approved secret store and clean up the temporary credential files. Do not place plaintext tokens in URLs, command arguments, issue comments, or example configuration.

## Rollback

1. Revoke the machine credential by removing or replacing the digest file. Remove the environment setting and restart the isolated HIMP service to disable the route.
2. Remove the sensor YAML block and its secret from HA, then restart HA. Remove the custom component files after the platform is disabled.
3. Return HIMP to the prior release using its normal rollback procedure if required. The integration adds no database tables, data migrations, or scheduler changes.

The HA platform uses the Home Assistant [shared polling coordinator](https://developers.home-assistant.io/docs/integration_fetching_data/).

## Development validation

| Check | Result |
| --- | --- |
| Targeted integration, browser security, health contract and identity tests | 51 passed |
| Full suite at `9e4084d` | 1,765 passed, 41 failed |
| Full suite with integration | 1,793 passed, 41 failed |
| Baseline comparison | All 41 failing test IDs matched exactly |
| Technitium playbook syntax and Python compilation | Passed |
| PostgreSQL 16.2 with HIMP over verified TLS and synthetic evidence | Passed, including database stop and recovery |
| Home Assistant Core 2026.10.4 with the real HIMP API | Seven entities registered. Credential revocation made the entities unavailable and restoration recovered them. |

Both fresh checkouts used an isolated SQLite runtime and a minimal dashboard JSON fixture required by existing test collection. The new tests cover the mounted HIMP application and a real loopback HTTP connection for the HA client. The failure set spans existing deployment, Ansible, report, application health and systemd tests. Owner acceptance still requires the isolated HIMP collector to publish actual fleet observations and the target HA instance to show each entity and its outage and recovery transitions. Production rollout is outside this handoff.

The isolated TLS smoke test used synthetic Technitium and PBS records and an actual PostgreSQL instance. It verified healthy evidence, a failed collection, fresh collection recovery, a real database outage and reconnection. The HA smoke test used Core 2026.10.4, its sensor platform, coordinator, and shared HTTPS session. The executor blocked interface enumeration and multicast, so the harness substituted loopback-only network discovery and used a locally trusted test certificate. Native discovery, the production CA chain and the live fleet remain operator acceptance items.

## Tiered evidence contract

With the opt-in described in the [Technitium architecture guide](../architecture/technitium-fleet.md), the same token-scoped endpoint returns schema version 2. The HA client also accepts version 1 for rollout and rollback. All seven entity IDs and the shared 60-second poll remain in place. Auth or connectivity failure makes the entities unavailable on the failed poll. The API and HA perform no collection on request.

The overall-health entity exposes a `components` attribute keyed by `dns`, `capacity`, `full` and `pbs`. Each value contains a freshness state, TTL, last collection completion, last observation and expiry. DNS uses a 10-minute TTL. Capacity, full and PBS collection evidence use five hours. PBS snapshot age separately retains the enrolled 36/48-hour warning and critical boundaries. A stale DNS tier clears DNS counts even if capacity is current. When any component is incomplete, HA reports UNKNOWN unless a verified critical observation is still within its component deadline. Schema version 2 includes each component’s `critical_until` when identity-verified evidence confirms a critical condition. HA applies its existing poll safety margin to that deadline. An older schema-2 response without critical attribution still fails closed during partial freshness. An overall critical classification derived from full health can persist until that full collection is refreshed. Use the component states to distinguish current readings from the full result.
