# Resource management

The backend performs admission before creating any operating-system resources. It projects the
requested topology together with active deployments and rejects endpoint or Linux-namespace totals
above policy. It also compares estimated topology memory plus a configurable host-memory reserve to
currently available memory. Rejections use HTTP 429 with the stable `resource_limit` error code and
per-limit projected/allowed values.

Default limits are 250 endpoints, 16 active namespaces, one concurrent experiment, a 1 MiB capture,
300 seconds per experiment, and a 256 MiB available-memory reserve. They can be changed through
`ControlPlane(limits=ResourceLimits(...))` or backend flags `--max-endpoints`, `--max-namespaces`,
`--max-concurrent-experiments`, `--max-capture-bytes`, `--max-experiment-seconds`, and
`--memory-reserve-mb`. `GET /v1/resources` returns active counts, the effective policy, and a current
resource sample.

CPU and disk reservations are additive across active deployments. The defaults are
1,000 millicores per logical CPU and 8,192 MiB total deployment disk; override with
`--max-cpu-millicores` and `--max-deployment-disk-mb`. Free disk is checked separately.

`--memory-profile PATH` accepts a local JSON object (at most 16 KiB) with
`metric: "incremental_memory_bytes"`, a nonnegative `fixed` intercept in bytes,
`coefficients` mapping feature names to bytes per unit, and optional nonnegative
`margin` in bytes. A fitted profile includes `ranges` mapping each coefficient
name to an inclusive `[minimum, maximum]` pair of integer counts. Recognized
features are `l0`, `l1`, `l2`, `guest_ram_mb`, `networks`, `interfaces`, `services`,
`monitor` and `capture_bytes` (configured limit, not actual bytes retained).
The ordinary deployment path budgets for monitoring and the configured capture cap.
Separate VM jobs use their own admission checks.

Topology descriptions return `memory_prediction` and `reserved_memory_mb`. With
no profile (`uncalibrated`) or a missing active feature (`unsupported`), the
static estimate applies. Both `estimated` and `extrapolated` predictions can
increase the reserve but never reduce it. The latter lists `outside_ranges`;
being within every individual range does not imply the combination was tested.
Legacy profiles without ranges cannot identify extrapolation. Do not treat
training margins as statistical guarantees; see the [held-out study](evidence/l0-factorial/README.md).

Use [the calibration workflow](evidence/idle-memory/README.md) to fit a scoped
profile from independent runs. `constants` records unchanged inputs,
`single_interface` bundles one interface per endpoint, and `ram_per_guest`
bundles a fixed MiB allocation per guest. Violations return `unsupported` with
`outside_scope`; admission falls back to the static budget. The recorded idle
study measures deployment only. Its profile is not a production workload default.

During execution a daemon monitor samples resources at a bounded interval. If available memory
falls below the reserve, it records a resource-limit event and cooperatively cancels the scenario.
`POST /v1/experiments/{experiment_id}/cancel` uses the same cooperative cancellation signal. The
scenario engine checks cancellation between declared actions, so an in-flight bounded probe is
allowed to return before teardown. Capture writers enforce the configured byte cap and account for
dropped frames.

Interactive console stacks started after deployment are admitted too. A VNC display (`Xvfb`,
`x11vnc`, `xclock`; measured at 90 MiB RSS on the development host) starts only when 96 MiB plus the
reserve is available, otherwise `POST .../console/vnc` returns HTTP 429 `console.vnc_memory`;
joining a display that already runs is not charged again. Console and relay counts are capped as
described in [VNC.md](VNC.md) and [CONSOLE.md](CONSOLE.md).

Admission failure occurs before backend validation or resource creation. Deployment failures invoke
orchestrator rollback. Reset continues across independent deployments and retains any teardown that
failed so an operator can correct the cause and retry.

Storage is bounded the same way. Experiment artefacts (telemetry database, captures, reports) are
never deleted automatically; instead a new experiment is refused with HTTP 429 when its capture
ceiling would push the data directory above `--max-data-mb` (default 1024) or leave less free disk
than `--disk-reserve-mb` (default 512). `GET /v1/resources` reports `data_directory_bytes`. Archive
or remove old artefacts deliberately to make room.
