# Documentation index

**[Материалы ВКР и воспроизведение результатов](diploma/README.md)** ·
[Квалификация сборки](diploma/qualification.md) ·
[Матрица приёмки по §19](diploma/acceptance.md)

**[POLYGON-MONITOR v1.0.0 technical and research specification](SPECIFICATION.md)**
— requirements, milestones, acceptance criteria and [VPS/laptop/CI handoff](SPECIFICATION.md#appendix-a-development-split-headless-vps-laptop-and-ci).

Start with the repository [README](../README.md) (Russian: [README.ru](../README.ru.md)).
Root documents cover the project as a whole:
[ARCHITECTURE](../ARCHITECTURE.md), [DEVELOPMENT](../DEVELOPMENT.md),
[BUILD-WINDOWS](../BUILD-WINDOWS.md), [BUILD-LINUX](../BUILD-LINUX.md), [CI](../CI.md), [RELEASE](../RELEASE.md),
[RESOURCE-BUDGET](../RESOURCE-BUDGET.md), [SECURITY](../SECURITY.md),
[CONTRIBUTING](../CONTRIBUTING.md), and [CHANGELOG](../CHANGELOG.md).

| Topic | Document |
|---|---|
| Topology YAML, validation, laboratory address ranges | [TOPOLOGY.md](TOPOLOGY.md) |
| Lifecycle states, backends, ownership | [ORCHESTRATION.md](ORCHESTRATION.md) |
| L0 synthetic engine and protocols | [L0-ENGINE.md](L0-ENGINE.md), [L0-NETWORKING.md](L0-NETWORKING.md) |
| L1 namespaces and services | [L1-NETWORKING.md](L1-NETWORKING.md) |
| Hybrid L0/L1 TAP boundary | [HYBRID-NETWORKING.md](HYBRID-NETWORKING.md) |
| Scenario format and execution | [SCENARIOS.md](SCENARIOS.md) |
| Topology Studio authoring | [TOPOLOGY-STUDIO.md](TOPOLOGY-STUDIO.md) |
| SSH and VNC console access | [CONSOLE.md](CONSOLE.md), [VNC.md](VNC.md) |
| Detailed structured logs | [LOGS.md](LOGS.md) |
| Telemetry, PCAP capture | [TELEMETRY.md](TELEMETRY.md) |
| Reports, reset, interrupted-execution recovery | [REPORTING-RECOVERY.md](REPORTING-RECOVERY.md) |
| Admission control, limits, cancellation | [RESOURCE-MANAGEMENT.md](RESOURCE-MANAGEMENT.md) |
| HTTP API v1 | [API.md](API.md) |
| Benchmarks: method, limits, fidelity classes | [BENCHMARKS.md](BENCHMARKS.md) |
| Phase I MVP demonstration | [DEMO.md](DEMO.md) |
| Operating a laboratory host, client connection, recovery | [OPERATIONS.md](OPERATIONS.md) |
| Desktop client: install, pages, shortcuts, troubleshooting | [CLIENT.md](CLIENT.md) |
| Qt desktop client: design, threading, packaging and CI plan | [UI-PLAN.md](UI-PLAN.md) |
| Desktop client screenshots and live end-to-end runs | [ui/SCREENSHOTS.md](ui/SCREENSHOTS.md), [ui/e2e/](ui/e2e/) |
| Milestone reports | [milestones/](milestones/) |

Evidence retained in the repository: raw benchmark results and generated summaries in
[`../benchmarks/results/`](../benchmarks/results/) and recorded demonstration runs in
[`demo/`](demo/).
