# Technitium fleet monitoring design

Issue #10 extends the existing Technitium health plugin on the current HIMP integration branch. Scheduled and on-demand health runs use the existing inventory selection, host binding, report ingestion and history. The probe uses the inventory SSH transport and records fixed diagnostic fields only. It does not require a Technitium API token.

| Proxmox scope | Node | CTIDs | Incident unit |
| --- | --- | --- | --- |
| BlackWatch cluster | pve01 | 310, 311 | dns.service |
| BlackWatch cluster | pve02 | 312, 313 | dns.service |
| Standalone | pve | 800, 801 | technitium.service |
| Standalone | prox | 600, 601 | technitium.service |

Inventory contains eight Technitium targets. The incident provides hypervisor and CT pairs but does not prove the mapping of each pair to an inventory hostname or establish current reachability. Confirm those mappings with authoritative Proxmox evidence before correlating backups. Use the HIMP host ID and incarnation for monitoring history and a verified Proxmox scope ID, node and CTID for backup joins.

## Phase contracts

- Health collection reads fixed systemd properties and uses bounded targeted DNS queries. A controlled record and expected address configure answer verification. Missing configuration or tools produce explicit unknown results. Collect effective UID, process ID, restart counter and boot ID. Compare counters only on the same host incarnation and boot, and record resets and stale samples distinctly.
- Evaluate equivalent enabled units using their full executable arguments and deduplicate systemd aliases by canonical ID. Collect only the resulting comparison and allowlisted service metadata. Do not persist command lines, environment variables or resolver answer text.
- Capacity samples use filesystem blocks and inodes, directory sizes, and strict dated log-file metadata. Use 80% warning and 90% critical with hysteresis, plus free-space and growth rules. Report successful retention execution only from positive evidence. PBS freshness and restore verification require independent authoritative evidence.
- Read views inherit HIMP authentication and show observation age, failure reason and recommended diagnostic. Alert events must deduplicate by host incarnation and condition, respect maintenance suppression and preserve operator acknowledgment.
- Guided maintenance is read-only. Before any future authorized mutation, require exact identity, healthy alternate resolver, validated preconditions, backup evidence where applicable, rollback and individual admin approval.
- Validate locally with fixtures and simulated command failures. Release acceptance additionally requires all eight authoritative bindings, isolated restore and non-root migration testing, and a monitored soak. Use unreachable for transport failure, no_permission for explicit denial, not_installed for confirmed absence, and unknown for insufficient evidence.

## Attempt status and SSH trust

The health API and dashboard distinguish the newest collection attempt from the last admitted report. A failed or running attempt makes earlier evidence stale. The last report stays available for historical analysis. Direct API execution requires an administrator session, consistent with the existing automation and workflow execution routes. The server chooses the configured plugin inventory group. API query parameters cannot expand it.

The repository currently sets `host_key_checking = False`. Production deployment requires verified host keys in the controller service account's known-hosts file and strict checking enabled in the effective SSH configuration. Obtain fingerprints through an authenticated management channel and verify the effective settings for both deployment types in staging. Treat unknown or changed keys as a collection failure pending operator review. Verify Proxmox scope, node and CTID before associating backup evidence. A CTID or inventory hostname alone does not authenticate a host.

The HIMP Technitium runner applies strict OpenSSH verification even when the shared Ansible default is permissive. It disables multiplexing and automatic host-key updates for health collection. Enroll the verified endpoint key in the controller account's operator-managed known-hosts file before enabling the schedule. A replacement or reassigned IP requires an independently verified replacement fingerprint and inventory incarnation review before updating the trust entry. Never use automatic acceptance for enrollment. The runner reports initial host-key verification failures as `ssh_identity_failed` with UNKNOWN health. Direct standalone playbook invocation is a development interface and must use independently configured SSH trust.

## Read-only acceptance checklist

Use approved exports from Proxmox and HIMP and a controlled DNS record. The expected maintenance mappings are BlackWatch pve01 CT 310/311 and pve02 CT 312/313 with dns.service, standalone pve CT 800/801 and standalone prox CT 600/601 with technitium.service. Treat these as expected values until verified.

1. Record each management endpoint's independently authenticated environment identity. Join node and CTID inside that scope, then verify the container hostname and management IP against the current HIMP host ID and incarnation. Reject missing or ambiguous joins.
2. Verify controller SSH trust against the authenticated endpoint fingerprint. Validate the intended primary unit and document any inactive alternate. Confirm the canary's owner and expected A record are authorized for the test.
3. Run the read-only health check in the approved environment. Record the current attempt ID and status, each host identity, active unit, DNS UDP/TCP outcomes, and observation time. Require all expected rows and current evidence before sign-off.

The restart warning currently uses a proposed default of three or more additional restarts within 900 seconds between comparable observations. Treat counter decreases and changes to boot identity or host incarnation as a new baseline.

Restart comparisons also require matching canonical unit names and executable-argument fingerprints. Legacy reports and changed definitions establish a new baseline. An empty restart delta means there is no comparable evidence, while a delta of zero means the comparable counter did not increase. Replacement with an identical unit definition and no visible counter reset cannot be distinguished from continuity by these samples.

Managed monitoring records unverified and disabled configured targets without opening a remote connection. Current fleet scoring uses ten possible points per distinct hostname in the union of managed Technitium inventory and the current report. Only verified healthy evidence earns ten points. Missing, unhealthy, unverified, disabled and retired rows earn zero. A retired row remains in the denominator while it remains in the report or configured fleet. Removing it from both explicitly reduces the fleet scope. Earlier raw observations remain available for historical analysis.

### Offline acceptance validator

Run `python tools/validate-technitium-fleet.py approved.json evidence.json --json`. Omit `--json` for an operator summary. Exit status 1 means acceptance failed or remains incomplete. This command reads local exports and opens no connections. It checks the consistency and freshness of supplied evidence. It does not authenticate its input files. An operator must approve the manifest and obtain evidence from independently authenticated Proxmox and SSH sessions and the current HIMP execution before running it.

The manifest contains `approved: true` and a `targets` list. Each row supplies `scope`, `node`, `ctid`, `hostname`, `host_id`, `incarnation`, `ssh_fingerprint`, `executable`, `service`, `canary`, and `answer`. Use scope labels `blackwatch`, `standalone-pve`, and `standalone-prox`. Evidence contains the latest `attempt_id`, `attempt_status`, and observed `targets`. Each observed row records the same fields plus `proxmox_authenticated`, `ssh_verified`, `active_inventory`, `active_service`, `attempt_id`, UTC `observed_at`, and the four `dns` outcomes. Use `collection_status` for an unreachable or SSH identity failure. Collect the evidence in a single controlled run and validate within 15 minutes. The validator rejects missing evidence and emits only scoped identifiers and reason codes.

### Phase 2 capacity policy

Root capacity uses the worst confirmed block or inode severity. Exhaustion is critical. Missing or contradictory evidence prevents a healthy result. The default warning and critical utilization thresholds are 80% and 90%, with a two-point recovery margin. Configure these thresholds through `technitium_capacity_policy.warning_percent`, `critical_percent` and `hysteresis_points`.

The previous published report supplies a baseline only when it contains one row for the matching HIMP host ID and incarnation and is no more than 24 hours old. Root growth requires the same filesystem size. The report exposes raw query-log and backup-directory growth plus the elapsed interval. Active alerts remain visible, while `new_alerts` lists conditions absent from the fresh baseline. These fields support deduplication in successive reports. They do not send notifications.

Absolute free-space and growth alerts are opt-in. Proposed trial values are `low_free_bytes: 536870912` (512 MiB) and `rapid_growth_bytes_per_hour: 268435456` (256 MiB/hour). Both are disabled when omitted. Review the observed rates and filesystem sizes before enabling either in an operational inventory.

Daily retention and local backup job eligibility are checked with `run-parts --test`. Eligibility establishes selection only. Successful retention remains unknown without durable script-level evidence. The retention drift warning starts when the oldest dated log reaches 92 complete days, giving the nominal 90-day policy a two-day grace period. A growing local backup footprint and renewed daily backup eligibility are reported independently. Review job ownership and verify off-host coverage before changing the local backup policy. These checks never delete logs, disable jobs or claim a successful backup. PBS freshness and restore verification require authoritative evidence scoped by PBS server, datastore, namespace and verified Proxmox identity.

### Retention execution instrumentation

The collector reports UNKNOWN by default. For an approved rollout, review and hash the existing retention program, stage the exact reviewed bytes at `/usr/local/libexec/technitium-log-retention`, and install `tools/technitium-retention-evidence.py` as a root-owned executable under `/usr/local/libexec`. Use root-owned directories with no group or world write permissions. Provision `/var/lib/himp-retention` with mode 0700. Preserve the original cron script in the deployment rollback bundle outside `/etc/cron.daily`.

Replace the existing cron entry with a wrapper that invokes the installed evidence tool in `run` mode with `--sha256 REVIEWED_DIGEST`. The wrapper must retain the existing cron filename. Never run the writer from the monitoring playbook. Test in an isolated container with disposable logs, verify that an intentionally failed fixture leaves the last success intact, then let the first normal scheduled run establish live evidence. An optional initialized state file contains `{"version":1,"attempts":[],"last_success":null}` and must be root-owned with mode 0600. Set `technitium_retention_program_sha256` in approved inventory only after validating instrumentation. Optionally pin the reviewed cron wrapper with `technitium_retention_wrapper_sha256` to detect wrapper drift immediately. The collector compares the current program bytes and recorded execution against that digest, checks daily job eligibility, and flags completed evidence at or beyond 36 hours as stale. An interrupted execution does not count as success. The writer retains 15 attempts and the last success separately.

To roll back, restore the saved cron entry, remove the inventory digest opt-in, and retain the last evidence directory for audit. No rollout or deletion is part of this PR.

### Scoped PBS snapshot evidence

PBS collection is opt-in via `HIMP_TECHNITIUM_PBS_CONFIG` pointing at a controller-owned mode-0600 regular JSON file. Use OS-trusted TLS certificates, protected controller configuration directories, and a dedicated API token granted datastore audit access only in the intended namespaces. No token belongs in Git or a health artifact. The collector uses sequential scoped GET requests with a shared collection deadline, I/O timeouts and a 1 MiB response limit. It does not follow redirects.

The file has `servers` keyed by configured PBS DNS name, with `token_id` and `secret` for each server. Each entry in `bindings` is an operator-approved enrollment with `hostname`, `ip`, HIMP `host_id` and `incarnation`, Proxmox `scope` and `node`, plus `server`, `datastore`, `namespace` (empty string for root), `backup_type` (currently ct), string `backup_id`, PBS group `owner`, UTC `not_before`, and integer `warning_hours` and `critical_hours`. Establish `not_before` from authenticated ownership or enrollment evidence to prevent attributing snapshots from a reused group to a replacement container. Duplicate storage groups are ambiguous even across different Proxmox environments. Set `policy: not_configured` only for independently verified absence of backup policy. Thresholds must reflect each fleet's approved schedule and grace period. No fleet-wide freshness SLA is assumed.

The snapshot endpoint returns the snapshot timestamp, not a separate job completion timestamp. The collector uses manifest-backed snapshot listings with a matching group owner. Failed snapshot verification is emitted independently. Proxmox backup-job history and test-restore results remain UNKNOWN until independently scoped sources are integrated. An old snapshot can warn or become critical by age, but snapshot listings alone cannot prove a failed scheduled job or a successful restore.

The isolated rollout test uses a Linux user and mount namespace, a chroot with a read-only system-tool mount, and disposable logs:

```sh
sandbox=$(mktemp -d)
unshare -Urm bash tests/technitium-retention-rollout.sh \
  "$sandbox" "$PWD/tools/technitium-retention-evidence.py"
```

A malformed retention history stops the writer before the reviewed retention program runs. Preserve the invalid file for investigation and restore a verified record or initialize an empty record during approved recovery.

The controller runs optional PBS collection in a separate worker with a 20-second subprocess deadline, capped by the remaining health execution budget when supplied. Startup, DNS, TLS, headers, and body reads all consume that budget. A timeout or worker failure leaves PBS evidence UNKNOWN and preserves the current DNS and capacity report.

### Minimal monitoring rollout and rollback

Use the existing HIMP health report and scheduler for the initial rollout. The report lists current conditions and next actions. The optional Discord integration below routes confirmed DNS and root filesystem critical transitions and recoveries.

1. Record the deployed HIMP commit, inventory and environment settings. Keep the last known-good release and verify the existing rollback procedure before rollout.
2. After approval, run one manual Technitium fleet probe from the candidate release using trusted SSH keys and the approved canary. Verify disk and inode readings, configured growth thresholds, and actionable health messages. Retention eligibility and log age work immediately. Execution evidence requires the optional validated wrapper rollout above.
3. Enroll only verified PBS groups with a read-only token and per-schedule thresholds. Check one manual run and confirm missing or stale evidence is visible in host health. Keep ownership, namespace and host-incarnation checks enabled. Resume scheduled collection only after the manual check passes.
4. To roll back, disable the new schedule or restore its previous state, remove the PBS opt-in from the controller environment, restore previous inventory settings, and return HIMP to the recorded release. If retention instrumentation was separately approved and installed, restore the saved cron entry and remove its digest settings. Keep existing evidence for audit.

Backup-job analytics and automated restore testing are outside the operational scope. Snapshot freshness relies on the scoped PBS listing. Restore testing remains operator-owned.

### Optional critical Discord alerts

Both the HIMP application and scheduler load `/etc/himp/notifications.env`.
After approval, configure the existing Discord webhook and add:

```ini
HIMP_TECHNITIUM_DISCORD_ALERTS=1
HIMP_DISCORD_WEBHOOK_URL=<existing approved Discord webhook URL>
```

Keep this file root-owned with mode 0600. Preserve existing entries and any
existing webhook value. The application reads the file at its next approved
restart. The scheduler reads it on its next service invocation. An environment
file value change alone requires no unit reload. Verify that the existing
`health_check` schedule and `himp-scheduler.timer` are enabled if scheduled
delivery is required. The first verified critical sample for each condition
can deliver an alert.

DNS failure, critical root block usage and critical root inode usage are
tracked independently per verified host incarnation. Missing evidence leaves
any open alerts active. Confirmed recovery closes the notification and routes
a recovery event. HIMP notification history and delivery records distinguish
recorded events from successful Discord delivery. Delivery follows the existing
transport behavior, with no automatic replay of failed deliveries for unchanged
conditions. Validate routing using a development webhook and isolated fixtures
before authorizing the production channel. To stop Technitium alert generation,
remove the opt-in or set it to 0 and apply the same process reload timing.


## Issue #16 tiered monitoring architecture review

This section records the design review against PR #15 head `4e8fa81`. The proposed tiers and policies below require implementation and validation.

### Current evidence and scheduling

- `himp-scheduler.timer` wakes the existing scheduler once per minute and is persistent across downtime. `SchedulerService.due` evaluates persisted task schedules and last-run state. The current calendar frequencies include hourly and daily. The existing seed supplies a combined, daily health task. Independent sub-hourly tasks need an interval option across schedule validation, persistence and dispatch. Keep the minute timer.
- `PluginHealthRunner` admits a Technitium run, invokes the existing Ansible play, matches the attempt ID, attaches the scoped PBS observations, and atomically promotes the report. The attempt journal tracks the newest attempt per plugin. Its supersession guard prevents an old attempt from publishing after a new one. It still takes shared admission to prevent two executions from overlapping.
- The existing SSH and inventory binding path gates local probes, capacity measurements and endpoint identity. Only a direct controller UDP/TCP canary could avoid SSH. It demonstrates controller-path response and cannot verify local UDP/TCP, service state, or SSH-bound target identity. Keep the existing collector authoritative and measure its DNS-only cost before considering a direct canary.
- PostgreSQL-backed health history saves execution summaries and serialized metadata. Host health has a separate repository. BlackWatch reads the published Technitium artifact, a read-only attempt row and a bounded current inventory projection. The existing client uses one poll for seven entities. Its global 900-second TTL is inherited unchanged on this architecture branch.
- Scoped PBS collection verifies the enrolled stable identity, incarnation, Proxmox scope, PBS server, namespace, datastore, owner and backup group. Snapshot classification and restore verification are separate. Discord transitions use condition-level deduplication keyed by stable host ID and incarnation. An unknown condition leaves the incident open.
- Application logging uses a stderr stream handler. The systemd execution path can write into the journal. Scheduler output and process output are separate volume sources from the database health histories and persistent notification and delivery records. Changing journal size alone cannot bound database growth.

### Proposed task and evidence boundaries

| Work | Interval | Freshness or authority |
| --- | --- | --- |
| Home Assistant cached read | 60 seconds | API contact expires at 2 minutes. Component freshness is independent. |
| Technitium DNS | 5 minutes | 10 minutes. Require verified local and controller UDP/TCP outcomes. |
| Root block and inode capacity | 30 minutes | 5 hours. Reuse 80/90 percent, exhaustion, growth and hysteresis. |
| Full infrastructure | 4 hours | 5 hours. Preserve full-run history and audit. |
| Scoped PBS snapshots | 4 hours | Snapshot age 36h warning and 48h critical. Treat a missing, failed or over-5h collection as unknown. |
| Technitium DNS log cleanup | Daily | Existing approximately 90-day operator policy. |
| Historical sample review | Daily | Count and estimate eligible rows until an explicit retention policy is approved. |

```mermaid
flowchart TD
    T[Existing minute timer] --> S[Persisted scheduler]
    S --> D[DNS every five minutes]
    S --> C[Capacity every thirty minutes]
    S --> F[Full and PBS every four hours]
    D --> G[Common fleet admission]
    C --> G
    F --> G
    G --> J[Component attempts and latest evidence]
    J --> A[Read-only API and HA]
    J --> N[Verified incident transitions]
```

Keep a single fleet resource key across scheduled and manual paths. Establish lock ownership before collection and release it on both success and failure. Collapse missed periods into one run and record failures sufficiently to prevent retrying on every minute tick. Recover an abandoned attempt as indeterminate after process loss. Preserve independent attempt ID, collection finish time and per-host observation time by component. Store only the latest valid component report plus bounded attempt state. When a superseding attempt fails, keep the previous artifact for diagnosis and mark that component unknown for HA.

Reuse condition ownership for DNS and block/inode notifications. A partial collector may update only its own conditions. A full run must pass through the same condition authority or skip publication for those conditions. UNKNOWN and newer but incomplete evidence cannot confirm recovery. Revalidate identity both for reads and when publishing transitions. The HA API never invokes notification delivery. Use existing incident and security records for audit.

### Storage budget to validate in development

| Activity | Daily | 30 days |
| --- | ---: | ---: |
| HA cached HTTP reads | 1,440 | 43,200 |
| DNS fleet passes | 288 | 8,640 |
| Capacity fleet passes | 48 | 1,440 |
| Full fleet passes and PBS checks at shared cadence | 6 | 180 |
| DNS probe results at four outcomes per eight hosts | 9,216 | 276,480 |

These are scheduled upper counts before coalescing, skips or retries. At one 150-byte access-log record per successful HA poll, access logging alone would add about 216 KB/day or 6.48 MB per 30 days. At 10 KiB per serialized fleet result, logging or archiving 288 DNS passes would add about 2.81 MiB/day or 84.4 MiB per 30 days before indexes or compression. The original daily integrated run at the same assumed payload would be about 0.29 MiB per 30 days. These are sizing assumptions rather than production measurements. A latest-only artifact layout avoids that DNS sample accumulation. Six daily full-history rows at an assumed 10 KiB each budget about 1.76 MiB per 30 days before PostgreSQL overhead. Compare measured artifact size, journal bytes, row counts and table/index bytes in development.

Log transition identifiers, severity, duration and bounded failure categories. Keep successful repetitive output at debug level and preserve existing audit records. Inventory current journald use and limits before considering service-specific limits or host policies. Prefer approved, dry-run-first retention scoped to high-volume monitoring records only. Preserve security, incident, audit and delivery evidence. Keep Technitium cleanup and backup lifecycle under their existing operators.

### Rollout, rollback, and stack

Issue #16 depends on #10 and #14. The review order is PR #12, PR #15, then Issue #16's branch. Preserve the two existing draft PRs and their acceptance evidence. Exercise the proposed intervals, overlap prevention, stale and replacement cases, PBS association and fixture-only Discord delivery in an isolated environment. Measure poll overhead and verify successful polling does not produce database writes or collector runs. Rollback should disable tier schedules and restore prior integrated collection and HA configuration from the release checkpoint. Keep any previous evidence and audit history. No schedule, cleanup or rollout was applied by this review.

## Issue #16 runtime and isolated operation

Set `HIMP_TIERED_MONITORING=1` in the isolated HIMP API and scheduler environments. Restart those isolated services only after the operator records a rollback checkpoint. The existing minute timer dispatches `technitium_dns` every five minutes, `technitium_capacity` every 30 minutes and `health_check` every four hours. Intervals run from the last recorded attempt and coalesce missed periods. Legacy operation leaves the daily full-health cadence in place. Repository initialization reconciles these seeded schedule definitions. The interval editor accepts the three interval values without a clock time.

The DNS tier uses the existing SSH identity gate, two unit reads and four canaries. The capacity tier uses the same gate and collects root block and inode use with the existing trend filter. It skips DNS, directory walks and retention inspection. The full run continues to check service, capacity, retention and PBS. PBS uses the full attempt's admission record and its own collection timestamp. A failed full run invalidates both outputs. The HA API refuses evidence past its component deadline even when it can still serve requests. Fast and full runs publish verified DNS and block/inode conditions through the same incident lifecycle. Full runs provide fallback coverage when a fast tier is disabled or fails. The controller-wide alert lock serializes deduplication across tiers. An unknown result leaves the incident open until a collector confirms recovery.

The scheduler evaluation lock covers dispatch and last-run recording. Technitium's separate fleet lock covers scheduled and manual collection across all tiers on the HIMP controller. A running Ansible process inherits the fleet lock. These filesystem locks assume one controller filesystem. A second controller independently collecting the same fleet is outside the validated topology.

Each fast tier retains one latest artifact and a single mutable attempt row. Successful and failed scheduled fast attempts skip append-only automation execution history. Manual and workflow audit remain enabled. Routine Ansible output for those two tiers is discarded, failures emit a bounded category, and the idle scheduler tick is quiet when the tiered mode is enabled. Existing Discord transitions and full-health histories remain durable. Normal fast-tier artifact storage is bounded to 4 MiB total plus two small SQLite journals and at most one active staging directory. An unclean process termination can leave a staging directory for operator inspection. No automatic historical deletion was added. Host journal quotas and legacy/full-history expiry remain operator policies. Full-history sizing must multiply by the number of enabled full-health plugins and include the existing automation execution record.

For isolated acceptance, verify the persisted task intervals and actual eight-host SSH/DNS evidence, capacity growth and hysteresis after a second observation, PBS 36/48-hour boundaries with scoped fixtures, and HA transitions for missing access and mixed-age records. Verify notifications using fixtures and the existing delivery history without enabling a live webhook for this development run. Capture CPU, runtime, SSH sessions, journal bytes and PostgreSQL table growth under the actual dev workload.

To roll back, clear the opt-in setting from both isolated services and restart them under the normal change procedure. The API resumes the legacy schema, the two fast schedules reconcile to manual, and full health returns to its daily schedule. Leave persisted reports, incident records and attempt journals in place. If reverting the release entirely, coordinate the HA custom component rollback with the existing integration guide.

### Development validation

The unchanged PR #15 baseline `4e8fa81f6e318f53e530f3c8a22a3673ba59386f` passed 1,807 tests with 27 failures. The final implementation passed 1,817 tests with the exact same 27 failing test IDs. Both full runs used Ansible Core 2.19.15, the same Python environment, isolated databases, and a minimal dashboard fixture. The targeted integration run passed 128 tests. The targeted notification and Technitium run passed 72 tests, including overlapping cases. The two new local Ansible fixtures exercised the actual tier playbooks with synthetic resolver commands. Playbook syntax, Python compilation, and whitespace checks passed. The earlier 2.21 run encountered an executor-local RPC startup failure. No live fleet, production, or external Discord validation was performed.
