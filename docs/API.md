# Backend API v1

All endpoints use JSON and live under `/v1`. `GET /v1/health` returns name, version, and status.
Topology YAML is validated with `POST /v1/topologies/validate` and loaded with
`POST /v1/topologies`, both using `{"yaml":"..."}`. Deployment creation/status/removal use
`POST`, `GET`, and `DELETE /v1/deployments/{topology_id}`.

From v0.3.0, health and resources include `capabilities`: `fidelity` is `l0_only` or `linux_lab`,
with booleans for L0, L1, L2 and the hybrid TAP path. The Windows/local policy refuses deployment
of any non-L0 topology with HTTP 422 `configuration_error` and the message “Local backend supports
L0 synthetic nodes only; L1/L2 requires a polmon backend on a Linux host with network namespace
privileges.” L1/hybrid deployment on Linux first runs read-only host readiness checks and returns
an actionable 422 when tools or privileges are missing.

From v0.8.0 `capabilities` also carries `vm`: true on Linux when the optional `polmon-l1-vm` add-on
is importable. It is independent of `fidelity`, so a `--local-l0-only` backend (the one the desktop
client starts) can serve the VM endpoints below without changing any L0-only refusal.

Run an experiment with `POST /v1/experiments` and fields `experiment_id`, `topology_id`, and
`scenario_yaml`. Read its result at `GET /v1/experiments/{experiment_id}` and ordered telemetry at
`GET /v1/experiments/{experiment_id}/telemetry`. The durable machine-readable report is returned by
`GET /v1/experiments/{experiment_id}/report`; the backend also writes atomic JSON and Markdown
artifacts beneath its data directory. `POST /v1/reset` tears down every owned deployment while
preserving loaded topology definitions so they can be redeployed. Application errors use
`{"error":{"code":"...","message":"...","message_code":"...","params":{...},"details":{...}}}`
and an appropriate HTTP status. `code` is the error class (`configuration_error`,
`resource_limit`, …); `message` is safe English text for logs and API consumers;
`message_code` is a stable identifier of the specific message (for example `fidelity.l0_only`,
`topology.not_deployed`, `admission.topology_limits`) and `params` holds its JSON-scalar
parameters, so clients can render the message in their own language (the desktop client renders
`backend.<message_code>` from its catalogs). Validation failures list one item per problem in
`details.errors[]`, each with `location`, `message`, `message_code` and `params` (Pydantic's own
checks appear as `pydantic.<type>`, e.g. `pydantic.missing`). Invalid YAML is
`<document>.yaml_invalid` with `params.line`/`params.column` and `details.problem_code`
(`mapping_values_not_allowed`, `bad_indentation`, `duplicate_key`, …). Experiment records and
reports add `error_details[]` (`message_code`, `params`, `message`) beside the English `errors[]`,
and benchmark jobs report `message_code`/`message_params` beside `message`.
Request documents are capped at 2 MB, and any request body above 5 MiB (declared or chunked)
is refused with HTTP 413 `request_too_large` before it is parsed; client connection/ordinary calls default to 5 seconds,
deployment/reset to 30 seconds, and experiment execution to 120 seconds.

`GET /v1/resources` returns effective admission limits, active counts, and a resource sample.
`POST /v1/experiments/{experiment_id}/cancel` requests cooperative cancellation of an active
experiment. Limit rejections return HTTP 429 and the `resource_limit` error code.

### Recovering and comparing experiments

`GET /v1/experiments/{experiment_id}/inputs` validates the stored definitions,
checks the configuration digest when present and returns `topology_yaml`,
`scenario_yaml`, `measurement`, `checksum_verified` and `dependency_changes`.
Import the returned documents normally. The endpoint never starts a deployment.

`GET /v1/experiments/{experiment_id}/compare/{candidate}` pairs logical workloads.
Different library IDs, annotations, placement and resource reservations are allowed;
node IDs, address plans, service definitions, ordered actions, conditions and limits
must agree. `incomparable` means the workloads differ. `partial` suppresses
performance deltas when runs did not both succeed or recorded environments or
measurement settings differ. Timing is elapsed executor time, **not** link RTT.
`observations` records both paths and each action's categorical result. Unsupported
operations are distinct from negative connectivity and missing observations.
For matching capture methods and allocations, complete captures expose per-protocol
counts in `protocols`, signed candidate-minus-reference differences and absolute
differences divided by `max(1, reference)` with zero tolerance. Dropped, truncated
or inspection-limited captures cannot establish protocol counts. No capture is
available for namespace-only runs. `compared` is a descriptive result, not a
claim that the baseline is independently validated.

The Qt desktop client performs every HTTP call on a bounded worker-thread pool and applies results
on the GUI thread (see [UI-PLAN.md](UI-PLAN.md)). It never imports Linux networking code and does
not require a backend to launch or to run its headless self-test.

## Isolated packet workbench (Phase VI, v0.6.0)

`POST /v1/deployments/{topology_id}/nodes/{node_id}/packets` accepts
`{"interface_id":"eth0","frame_hex":"02000088000202000088000188b5414200ff"}`. The
normal bearer-token rule applies. The topology must be deployed as a hostless pair of two L1
nodes, each with one interface on the same managed network. This currently excludes ordinary
bridge-backed, hybrid and L0 deployments; a remote Linux backend with namespace privileges is
required. The client Packets page lists eligible deployments. No scenario is required.

The hex string is a complete Ethernet frame: destination MAC, source MAC, EtherType and payload.
The backend sends its exact decoded bytes once; it does not fill fields, pad, recalculate checksums
or rewrite malformed payloads. Length is 14–1514 bytes; the per-deployment burst limit is 20 sends
per second. Whitespace between hex bytes is accepted. IPv4 and ARP destinations must be in the
topology's subnet, the limited broadcast address, or IPv4 multicast; unassigned in-subnet targets
are allowed. IPv6 is refused because this lab does not configure it. Other EtherTypes are opaque
and may carry deliberately malformed data. The physical pair has no host bridge or uplink; the
backend checks the owned namespace and interface, the two-link topology and absence of default
routes before each send. This endpoint provides no host-interface or Internet transmission path.

Every response has a stable `operation_id`, `topology_id`, `node_id` and `state` (`sent`, `refused`
or `error`). A successful response includes the actual `interface` and `byte_count`; a refusal or
error includes `message_code` and a safe message. Bounded `packet.send` structured records include
the operation ID, selected identifiers, state and byte count, never the frame payload.

## Experimental L2 virtual machines

Optional, Linux-only and driven by the `polmon-l1-vm` add-on. The backend never imports the add-on:
every job runs `python -m polmon_l1_vm.cli` in its own process group, like benchmarks. The guest
image (Alpine cloud qcow2, pinned SHA-256) is stored under `<data>/vm/`, never overwritten, and
fetched only over HTTPS from the URL reported by `GET /v1/vm/status`.

| Route | Purpose |
|---|---|
| `GET /v1/vm/status` | `{available, as_root, image, running}`; `image` is `{present, name, size_bytes, sha256, source_url, distribution, license_notice}`; `running` is the active job id or `null`. |
| `GET /v1/vm/readiness` | Add-on host readiness: `{ready, modes: {userns, netns}, missing, version, integration_verified}`. `missing` holds `vm.*` codes. |
| `POST /v1/vm/jobs` | Starts one job (HTTP 202). Body: `action` (`acquire`, `verify`, `plan`, `run`) and `mode` (`userns`, default, or `netns`). `plan` and `run` default to two L2 guests or accept a custom `topology`. Only `run` probes services, samples resources, optionally holds the lab for `hold_seconds` (0–600), then destroys it. |
| `GET /v1/vm/jobs`, `GET /v1/vm/jobs/{job_id}` | Job state `running`, `succeeded`, `failed` or `cancelled`, with `elapsed_seconds`, `limit_seconds`, `result`, `message_code` + `message_params`, `exit_code` and `stderr_tail`. The newest 20 jobs are kept. |
| `GET /v1/vm/jobs/{job_id}/display` | Read-only live guest screen and serial/QEMU log tail for a running `run` job with nonzero `hold_seconds`; response has `Cache-Control: no-store`. See below. |
| `GET /v1/vm/jobs/{job_id}/recreate` | Check the successful run's configuration digest and pinned image, then return a validated `run` request. No job is started. |
| `POST /v1/vm/jobs/{job_id}/cancel` | SIGTERM to the job's process group; the add-on cleans up, then the backend removes the run directory before the job is reported `cancelled`. |
| `POST /v1/vm/recover` | Releases and removes run directories left by a dead backend; HTTP 422 while a job runs. Also done at startup. |

`{"action":"plan"}` checks the topology using the real add-on without an image, KVM or a boot.
The result contains `topology_id`, `l0_nodes`, `namespace_nodes`, `vm_nodes`, `guest_vcpus`
and `estimated_memory_mb` (guest RAM plus 64 MiB per guest, excluding other classes and
host reserve). `planning_only: true` does not establish host readiness or reserve capacity.
Run samples include `sampled_at` (Unix seconds) and `topology_id`. `sample.nodes` contains
L2 guest processes; `sample.mixed.peers` contains L0 and L1 peers when applicable. Each
entry identifies the node UUID, effective `fidelity` and `attribution`. Guest counters
use `interface_perspective: host_tap`: TAP RX is guest TX. L1 counters are endpoint-side.
Shared CPU/RSS and unavailable counters are `null`; zero means measured zero.

Custom definitions are limited to 32 nodes and
four networks; the addon applies its stricter VM/mixed limits before creating resources.
Use `class: l2` for guests. For legacy custom topologies without L2, explicitly list
the L1 guest IDs in `vm_nodes` (at most four unique IDs); other L1 nodes remain namespaces.
Omitting the selection on such documents now returns HTTP 422. Cancellation and timeout trigger owned
recovery, and a PID/start-time-pinned parent guard stops the command when its backend dies.

Only one job runs at a time (`vm.job_running`). Each job has a time limit (acquire 1000 s, verify
300 s, plan 30 s, run 900 s) and fails with `vm.timeout` beyond it. Jobs are refused with `vm.running_as_root`
when the backend runs as root, so QEMU never inherits root. `userns` mode needs no privileges;
`netns` needs passwordless `sudo -n` and is only accepted when readiness reports it
(`vm.mode_unavailable` otherwise).

### Guest viewing and checkpoint evidence

`plan` and `run` accept `memory_mb` (128–512, default 256), `vcpus` (1–2,
default 1), `disk_mb` (256–4096, omitted to retain base capacity) and
`checkpoint` (boolean, default false). These are per-guest requests, not permission
to exceed the add-on's aggregate limits. Image jobs reject these lab options.
Checkpoint admission reserves twice each guest's virtual disk capacity plus guest
RAM and 64 MiB per guest, within the default 4096 MiB aggregate disk budget,
with a separate host free-space reserve. Thus a default two-guest checkpoint can
be refused with `vm.disk_limit`; a one-L2 topology with `disk_mb: 1536` is a
bounded example for the pinned image. Plan first; planning cannot verify image
capacity or actual free space.

For viewing, start `POST /v1/vm/jobs` with
`{"action":"run","mode":"userns","hold_seconds":60}`, retain its `job_id`, and
poll both the job and `/v1/vm/jobs/{job_id}/display` (the desktop polls display
every four seconds while its viewer is open). Nonzero hold enables a virtual VGA
device. The hold interval starts after readiness, checkpoint save if requested,
service probes and the initial resource sample; it does not extend the 900 s job
deadline. With zero hold there is no guest display workflow.

Display responses are `{"status":"…","guests":{…}}`. Status is `waiting`
(no guest output yet), `available` (at least one guest entry, not necessarily a
frame), `busy` (another display inspection is active), `unavailable` (inspection
failed), or `inactive` (job finished, not a run, or no hold). Each guest entry
contains `serial` (up to 16 KiB of sanitized serial/QEMU log tail); when ready,
`frame` is either `null` or `{width,height,rgb}`. `rgb` is base64-encoded,
row-major RGB888, exactly `3*width*height` decoded bytes, at most 800×600 pixels.
A missing/null frame is not proof of guest failure: check job state, serial
output and probes. This is snapshot viewing, not VNC, SSH, keyboard input or a
guest desktop installation. No monitor socket or arbitrary QMP command is exposed.
Viewing ends on completion/cancellation; frames and serial output are not retained
in the job result.

With `checkpoint: true`, the run saves a fixed internal QCOW2 guest checkpoint
after readiness, then restores it after probes/sample/hold. No separate save or
restore API exists. Successful `result.checkpoint` contains
`scope: "l2_guests_only"`, `save_seconds`, `restore_seconds`, and `guest_state`;
`result.restored_sample` is a new host-side sample after restore. For each guest
with HTTP, an in-memory witness on its first declared service serves
`/polmon-checkpoint`: a random process-instance identifier and incrementing counter.
The first request after save and first after restore must match. Evidence is
`{"status":"verified","first_after_save":1,"first_after_restore":1,"same_instance":true}`
in the normal case; reboot changes the identifier and a no-op restore advances
the counter. Mismatch/malformed reply fails with `vm.checkpoint_failed`.
Guests without HTTP report `{"status":"unavailable","reason":"no_http"}`,
not verified state. Mixed L0/L1 peers are not checkpointed. This witness checks
one guest process's rollback, not arbitrary applications or full-lab consistency;
`integration_verified` remains false. Cancellation tears down rather than
returning a completed restore result. Neither checkpoint nor display is durable
VM storage: overlays and run resources are removed at teardown.

Run results include `configuration` (resolved topology with UUIDs, mode, limits,
legacy selection, hold interval and base digest), its `configuration_sha256`
(sorted compact JSON), `polmon_version`, `duration_before_cleanup_seconds` and
`observations` (up to 12 additional timestamped resource samples during a hold).
`sample` is the initial reading. Samples from a single job are correlated.
`archived: true` on the terminal job indicates a successful write to
`vm/run-history.sqlite3`. This retains up to 20 run records, including failed
and cancelled jobs, with a 2 MiB limit per record and no stderr tail. The
recent-job list also includes transient planning and image jobs and is capped
at 20. Archival failure does not invalidate a run; export its JSON before
restarting the backend.

## Detailed logs (v0.5.0)

`GET /v1/logs` returns bounded structured JSON records for lab operations. Optional filters are
`level` (minimum `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL`), `source`, `deployment`,
`topology`, `node` (id/name/UUID substring), `session`, `experiment`, `search`, `since` (cursor),
and `limit` (1–500). The response is `{records, next_cursor, has_more}`. `GET /v1/logs/stream`
uses the same `since` cursor and a limit of 1–100 to return a bounded Server-Sent Events stream;
each `log` event has an SSE `id` equal to the record cursor and JSON record data, with heartbeat
comments while idle. `GET /v1/logs/files` returns the log directory, rotation cap and paths/sizes
for structured, service and console files. It does not return file contents. See
[LOGS.md](LOGS.md) for the record schema, retention and diagnostics command.

## Inspection, live progress and benchmarks (v0.2.0)

These routes back the desktop client; all are additive and existing clients are unaffected.

| Route | Purpose |
|---|---|
| `POST /v1/topologies/validate`, `POST /v1/topologies` | Responses also carry `topology`: the structured, normalized definition (nodes with `class`, interfaces with `network`, `mac`, `ipv4`; networks; services). |
| `GET /v1/topologies` | Loaded definitions with `deployed`, `node_count`, `network_count` and the resource estimate. |
| `GET /v1/topologies/{topology_id}` | One loaded definition (`normalized_yaml`, `topology`, `resources`, `deployed`). |
| `DELETE /v1/topologies/{topology_id}` | Forget a loaded definition; HTTP 422 while it is deployed (v0.2.4). |
| `POST /v1/scenarios/validate` | `{"yaml": ...}` → the structured scenario (`permitted_actions` sorted) and `topology_check` (`loaded`, `deployed`, `compatible`, `problems`) against the loaded required topology. |
| `POST /v1/scenarios`, `POST /v1/scenarios/import` | Validate and persist a scenario YAML document in the restart-safe scenario library. |
| `GET /v1/scenarios`, `GET /v1/scenarios/{scenario_id}` | List library entries or fetch normalized YAML and the parsed scenario. |
| `PUT /v1/scenarios/{scenario_id}`, `DELETE /v1/scenarios/{scenario_id}` | Replace or remove a persisted scenario; IDs must match the YAML document. |
| `POST /v1/experiments` with `"wait": false` | Validation, deployment checks and admission run first (errors are returned directly); the experiment then runs on a backend thread and the call returns HTTP 202 with `status: running`. |
| `GET /v1/experiments/{experiment_id}` | While active: `status` `running`/`cancelling` and `progress` (`total_actions`, `completed_actions`, `current_action`, `elapsed_seconds`, `timeout_seconds`). When finished: the full record plus final `progress`; a background failure is `status: error` with an `error` document. Experiments run by an earlier backend process are returned from SQLite with `persisted: true` (a run that never finished reads `interrupted`). |
| `GET /v1/experiments?limit=N` | Persisted experiments, newest first (default 200, maximum 1000), with capture summary and `report_available`. |
| `GET /v1/experiments/{experiment_id}/telemetry?after=S&limit=N` | Events with `sequence > S`, at most `N` (≤ 5000) per page, for incremental live polling. Network observations are recorded as each action finishes. |
| `GET /v1/experiments/{experiment_id}/report/markdown` | `{"experiment_id", "markdown"}`: the human-readable report. |
| `GET /v1/experiments/{experiment_id}/capture` | The finished experiment's bounded PCAP (`application/vnd.tcpdump.pcap`, at most `--max-capture-bytes` plus headers); HTTP 422 while running or when absent (v0.2.3). |
| `POST /v1/benchmarks` | Starts one bounded benchmark job (HTTP 202). Body: `kind` (`l0`, `l1`, `target`), workload fields (`counts`/`large`, `namespaces`, `l0`/`l1`, `repeats`, `idle_seconds`, `settle_seconds`) and a **required** `limits` object (`max_endpoints`, `max_namespaces`, `max_run_seconds`, `max_incremental_mb`, `memory_reserve_mb`). Limits above the backend's own admission limits, a reserve below its reserve, a second concurrent job, or an active experiment are refused with HTTP 429 `resource_limit` naming each violation; L0 counts above 50 need `large: true`. |
| `GET /v1/benchmarks/jobs`, `GET /v1/benchmarks/jobs/{job_id}` | Job state (`running`, `succeeded`, `not_run`, `aborted`, `failed`, `cancelled`), `progress` (`completed_steps`, `total_steps`, `percent`, `eta_seconds`, `detail`, and for localized clients `detail_code` — `starting`, `run`, `cancelling` or `other` — with `detail_params`, e.g. `{"endpoints": 10, "repeat": 1}` for `detail: "endpoints=10 repeat=1"`), `result_name`, `message`, stderr tail. |
| `POST /v1/benchmarks/jobs/{job_id}/cancel` | SIGTERM to the job's process group (workers tear down), SIGKILL after a 20 s grace. |
| `GET /v1/benchmarks/results`, `GET /v1/benchmarks/results/{name}` | Retained raw result files in `<data>/benchmarks/`, and one document with its Markdown summary. |

Jobs run the unchanged `polmon-benchmark` command in a subprocess, so every run keeps its fresh
worker process and limit checks. An experiment is refused while a job runs, and vice versa.
Experiment identifiers are unique across backend restarts (the SQLite record is checked). On
shutdown the backend cancels and joins active experiments and terminates a running job before its
final reset.

Identifiers are validated before any work: `topology_id` path and body values must match
`^[a-z][a-z0-9-]{0,31}$` and `experiment_id` values `^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$`; anything else
(for example a path-like `../x`) is rejected with HTTP 422 before files or telemetry are touched.

Experiments run on L0, L1, and hybrid deployments. On a hybrid deployment each action uses the path
its endpoint classes support: L0→L0 ICMP in the synthetic engine, L0→L1 ICMP across the shared
TAP, L1→L0 ICMP from the kernel answered by the TAP responder, and L1→L1 ICMP/TCP in the kernel.
TCP to or from an L0 endpoint returns an observation with `detail: "unsupported"`.
An unsupported step terminates the sequence with status `unsupported` and still
runs cleanup. It cannot satisfy a condition expecting `success: false`.
Observations carry a `path` such as `l0->l1`. The experiment capture contains the
synthetic and TAP boundary frames.

When the backend stops (SIGINT or SIGTERM through uvicorn's graceful shutdown) it tears down every
owned deployment before exiting and logs `shutdown_cleanup` (or `shutdown_cleanup_failed` with the
failures). A backend killed with SIGKILL cannot clean up itself; the next backend started on the
same data directory reclaims what its ownership journal records (`lab_recovery` in
`GET /v1/resources`, `lab_reclaimed` in the `POST /v1/reset` response). A deployment whose names
another running backend has journaled is refused with `lab.ownership_conflict`.

Authentication: when the backend has an API token (`POLMON_API_TOKEN`, or `--api-token-file` for
a file readable only by its owner; at least 24 characters), every path except `GET /` and
`GET /v1/health` requires `Authorization: Bearer <token>` and otherwise returns HTTP 401
`unauthorized`. The check runs before the request body is read and compares in constant time. The
backend refuses to listen on a non-loopback address without a token. Clients pass the token with
`ApiClient(url, token=...)`; the desktop client has a *Token* field whose value is kept in memory
only, and `polmon-demo --url` reads `POLMON_API_TOKEN` or `--token-file`.

### Resource history

`GET /v1/resources/history?limit=120` returns bounded timestamped node/deployment
host observations and retention metadata. It samples on demand, at most once per
configured interval. See [RESOURCE-ANALYTICS.md](RESOURCE-ANALYTICS.md) for units,
missing-counter semantics, limits, shared-process attribution and JSON export.
