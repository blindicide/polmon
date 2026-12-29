# 5ИС001 POLYGON-MONITOR
## Technical and Research Specification — v1.0.0

**Project:** POLYGON-MONITOR (POLMON)\
**Repository:** `blindicide/polmon`\
**Baseline:** v0.7.2\
**Target:** v1.0.0\
**Project type:** Applied research and software engineering

**Associated ВКР topic:** «Разработка программно-аппаратного стенда для моделирования атак на локальную вычислительную сеть».

---

## 1. Purpose

POLMON is an integrated software platform for constructing isolated virtual local area networks, modelling network security incidents, conducting controlled experiments, monitoring network interaction and evaluating network protection mechanisms.

The principal engineering objective is to reduce the computational cost of network security experiments through the simultaneous application of different levels of network emulation fidelity.

The principal research objective is to develop and experimentally evaluate methods for selecting, combining and assessing these levels of fidelity under limited computational resources.

The v1.0.0 release shall constitute a completed, demonstrable system suitable for academic evaluation and preparation of the associated ВКР.

## 2. General requirements

- Fully functional desktop application for Windows and Linux.
- Local and client-server operating modes.
- Russian and English interfaces, with Russian as the default.
- Self-contained distribution packages.
- The complete diploma demonstration, including L0/L1/L2, must run on one
  KVM-capable Linux PC without a second computer or a remote server. Remote
  operation remains optional. Resource predictions are evaluated on the
  tested PC; transfer of calibration coefficients across hosts is out of scope.
- Reproducible experiments within isolated laboratory environments.
- Extensible, documented architecture.
- Persistent storage of configurations and experimental results.
- Comprehensive technical, mathematical, operational and research documentation.
- No mandatory cloud services, paid dependencies or dedicated proprietary hardware.
- Explicit differentiation between supported, experimental and unavailable functionality.

## 3. Network modelling architecture

### 3.1. Emulation fidelity classes

The platform shall implement a hierarchical network modelling architecture.

| Class | Implementation | Purpose |
|---|---|---|
| L0 | Shared-process synthetic network endpoints | Large-scale, low-cost network modelling |
| L1 | Linux network namespaces | Native protocol and service interaction |
| L2 | Independent virtual machines | Full operating-system-level modelling |

Each class shall have formally documented capabilities, restrictions, resource requirements and applicability criteria.

### 3.2. L0 — Synthetic modelling

- Ethernet frame representation.
- MAC and IPv4 addressing.
- ARP and ICMP modelling.
- Configurable endpoint behavior.
- Network traffic statistics.
- Deterministic execution where applicable.
- Support for large populations of lightweight endpoints.

### 3.3. L1 — Native network modelling

- Independent network namespaces.
- Native Linux network stack.
- Configurable network interfaces.
- Controlled laboratory services.
- Interactive console access.
- Per-node resource monitoring.
- Support for isolated communication with L0 and L2 nodes.

### 3.4. L2 — Full virtualization

- QEMU/KVM-based virtual machines.
- Independent guest kernels and operating systems.
- Configurable processor, memory and storage allocations.
- Verified read-only base images.
- Independent copy-on-write disks.
- Guest lifecycle management.
- Console and graphical display integration.
- Resource monitoring.
- Snapshot and restoration functionality.

The existing experimental VM-backed L1 addon shall be reconciled with the formal three-class architecture. Namespace-backed endpoints and independent guest kernels must not be presented as equivalent execution environments.

### 3.5. Standard virtual appliance

POLMON shall include a minimal Linux virtual appliance.

Proposed configuration:

| Parameter | Default |
|---|---|
| Operating system | Alpine Linux |
| Architecture | x86-64 |
| Virtual CPUs | 1 |
| RAM | 256 MiB |
| Virtual disk | 1536 MiB |
| Storage | Expandable, copy-on-write |
| Desktop environment | None |

The appliance shall have reproducible image construction, versioning, integrity verification and documented installed components.

Users shall be able to import additional supported guest images.

### 3.6. Hybrid network integration

Different fidelity classes shall participate in a common laboratory topology.

The implementation shall preserve meaningful network-level interoperability while explicitly identifying operations and observations that cannot be reproduced by lower-fidelity models.

No unsupported operation shall silently produce a simulated success.

## 4. Topology Studio

The platform shall provide a graphical environment for network construction.

Supported elements:

- Synthetic endpoints.
- Namespace-backed endpoints.
- Virtual machines.
- Ethernet hubs and logical switches.
- Logical routers and filtering boundaries.
- Network segments.
- Monitoring points.

Functional requirements:

- Visual node placement and connection.
- Configurable addressing and interfaces.
- Manual and automatic address allocation.
- Persistent machine identities.
- Network and node grouping.
- Configurable link properties.
- Duplicate address and configuration detection.
- Resource estimation before deployment.
- Undo/redo, copy/paste and topology templates.
- YAML import/export.
- Topology diagram export in SVG and PNG.
- Explicit distinction between conceptual network elements and implemented network behavior.

The same topology definition shall be usable through the desktop application, API and command-line interfaces.

## 5. Experimental environment

### 5.1. Laboratory lifecycle

The platform shall implement a complete experimental lifecycle:

1. Construct or import topology.
2. Validate topology.
3. Estimate resource requirements.
4. Select appropriate modelling fidelity.
5. Deploy laboratory.
6. Establish initial conditions.
7. Conduct controlled experiment.
8. Collect observations and measurements.
9. Evaluate results.
10. Generate report.
11. Restore initial state or destroy laboratory.

Deployment and teardown shall be transactional where practical.

### 5.2. Scenario Studio

Experiments shall be represented using declarative scenario definitions containing:

- Experimental purpose.
- Required topology and capabilities.
- Initial conditions.
- Controlled test events.
- Expected observations.
- Measurement parameters.
- Evaluation criteria.
- Execution limits.
- Restoration and cleanup policies.

Experiments shall be repeatable without manually reconstructing their initial conditions.

The scenario engine shall remain bounded and restricted to managed laboratory resources.

### 5.3. Reference experiment library

The distribution shall contain at least twelve documented reference experiments covering:

- Normal network operation.
- Address resolution and connectivity.
- Network segmentation.
- Service availability.
- Synthetic anomalous traffic.
- Address identity inconsistencies represented through controlled test data.
- Network congestion and packet loss.
- Latency and jitter.
- Service degradation.
- Network filtering effectiveness.
- Detection of anomalous network behavior.
- Experimental recovery and restoration.

Security incident characteristics may be represented through bounded simulations, synthetic traffic and reference trace replay within the isolated environment.

Each reference experiment shall include a theoretical description, topology diagram, initial conditions, expected results, evaluation methodology and retained execution evidence.

## 6. Network monitoring and analytics

POLMON shall provide integrated monitoring at network, node, service, experiment and host levels.

Required measurements:

- Transmitted and received packets.
- Traffic volume and throughput.
- Packet loss.
- Latency and jitter.
- Service availability.
- Processor utilization.
- Memory utilization.
- Disk consumption.
- Experiment duration.
- Deployment and restoration time.

Measurements shall be timestamped and attributable to their corresponding nodes, deployments and experiments.

The system shall distinguish direct measurements, estimates, shared-process attribution and unavailable metrics.

Historical measurements shall be retained in persistent storage.

### 6.1. Traffic inspection

- Bounded packet capture.
- Standard PCAP export.
- Protocol identification.
- Packet and flow summaries.
- Filtering by node, protocol and time interval.
- Integration with external analysis software through standard file formats.
- Visual representation of network interaction.

### 6.2. Visualization

The application shall provide:

- Time-series graphs.
- Per-node statistics.
- Network traffic summaries.
- Experiment comparisons.
- Resource utilization graphs.
- Fidelity comparison graphs.
- Expected-versus-observed results.

Figures shall support export in formats suitable for academic publications and reports.

---

## 7. Original research and engineering methods

The following methods constitute the proposed intellectual contribution of the project. Their originality relative to existing research must be assessed through a literature review rather than assumed.

### 7.1. Method of heterogeneous network modelling

Develop a formal representation of a network consisting of endpoints with different execution and fidelity characteristics.

Represent the topology as a graph:

G = (V, E),

where V is the set of network nodes and E is the set of communication links.

Each node shall possess:

- A fidelity class.
- A required capability set.
- A resource consumption vector.
- A set of measurable characteristics.
- A set of supported experimental operations.

Define compatibility conditions for communication between different fidelity classes.

Document the abstraction boundaries, supported observations and limitations of each class.

### 7.2. Resource-aware adaptive fidelity selection

Develop a method for automatically recommending an emulation class for each node based on:

- Experimental requirements.
- Required node capabilities.
- Available memory.
- Available processor resources.
- Available storage.
- Required observation fidelity.

The selection problem shall be formulated as constrained optimization:

Minimize the total computational cost of the topology while ensuring that every node satisfies its required experimental capabilities.

The implementation shall provide:

- Manual fidelity selection.
- A deterministic heuristic selection method.
- An exact optimization reference for sufficiently small topologies.
- Explanation of the proposed allocation.
- Explicit rejection of infeasible configurations.

The exact method and heuristic shall be experimentally compared.

Automatic fidelity selection shall occur before deployment. Transparent live migration between fidelity classes is not required for v1.0.0.

### 7.3. Experimental fidelity assessment

Develop a methodology for comparing observations obtained from different modelling classes under equivalent experimental conditions.

L2 or an independently validated native Linux configuration shall serve as the reference where appropriate.

Comparison characteristics shall include:

- Protocol-level behavior.
- Connectivity results.
- Service-level observations.
- Packet counts and loss.
- Timing characteristics where meaningful.

Define normalized discrepancies, acceptable error thresholds and categorical compatibility criteria.

Numerical fidelity scores may be calculated for individual observation sets, but unsupported capabilities shall be identified explicitly rather than concealed by an aggregate score.

The applicability of every fidelity metric shall be justified.

### 7.4. Efficiency–fidelity optimization

Develop a methodology for evaluating the relationship between:

- Computational resource consumption.
- Number of modelled endpoints.
- Supported experimental capabilities.
- Accuracy of observations.
- Deployment and execution time.

Construct efficiency–fidelity trade-off curves and identify Pareto-efficient configurations.

A more resource-intensive configuration shall not automatically be considered superior unless it provides experimentally relevant additional capabilities or fidelity.

### 7.5. Empirical resource prediction

Develop a predictive model for laboratory resource consumption.

The model shall account for:

- Fixed application overhead.
- Per-class endpoint overhead.
- Network infrastructure overhead.
- Enabled laboratory services.
- Virtual machine configuration.
- Monitoring and capture overhead.

Compare predicted resource consumption with measured consumption.

Evaluate prediction errors, including systematic underestimation and overestimation.

Use conservative estimates for deployment admission.

### 7.6. Experimental reproducibility

Develop a formalized experimental record containing:

- Software and dependency versions.
- Topology definition.
- Scenario definition.
- Initial state.
- Host configuration.
- Fidelity allocation.
- Random seeds, where applicable.
- Measurement configuration.
- Observed results.
- Evaluation outcomes.

Provide a mechanism for recreating the documented conditions of a previous experiment.

Distinguish deterministic reproducibility from statistical reproducibility.

---

## 8. Scientific and engineering evaluation

### 8.1. Research questions

1. How does resource consumption vary between L0, L1 and L2 modelling?
2. Can heterogeneous modelling preserve relevant experimental observations while reducing computational cost?
3. Can automatic fidelity allocation outperform fixed-class configurations?
4. How accurately can laboratory resource consumption be predicted?
5. What are the practical limitations of lower-fidelity models?

### 8.2. Comparative configurations

Experiments shall compare equivalent supported workloads across:

- Homogeneous L0 configurations.
- Homogeneous L1 configurations.
- Homogeneous L2 configurations.
- Manually constructed hybrid configurations.
- Automatically optimized hybrid configurations.

Where a workload cannot be represented by a particular class, the result shall be marked unsupported rather than treated as a failed performance measurement.

### 8.3. Benchmark matrix

Include representative topology sizes:

- 10 endpoints.
- 25 endpoints.
- 50 endpoints.
- 100 endpoints.
- 250 endpoints, where supported.

Independent virtualization shall additionally be evaluated at 1, 2, 4, 8 and approximately 12 guests, subject to measured host capacity.

### 8.4. Statistical methodology

- Repeated independent measurements.
- Documented warm-up conditions.
- Median, mean and dispersion.
- Relevant percentiles.
- Confidence intervals where statistically appropriate.
- Effect-size evaluation.
- Explicit treatment of outliers and failed executions.
- Preservation of negative results.
- Documented threats to experimental validity.

### 8.5. Comparative analysis of existing systems

Prepare a documented comparison with relevant existing solutions, including GNS3, Mininet, Cisco Packet Tracer, CORE, EVE-NG and ns-3.

Compare architectural approaches, fidelity, supported functionality, resource overhead, reproducibility and usability.

Run direct comparative benchmarks against selected accessible alternatives where equivalent experimental conditions can be established.

Do not claim performance superiority based solely on feature tables or incomparable workloads.

### 8.6. Experimental deliverables

- Raw measurements in CSV or JSON.
- Automatically generated statistical summaries.
- Reproducible analysis scripts.
- Publication-ready graphs.
- Experimental configuration files.
- Environment and version manifests.
- Written interpretation of results.
- Documented limitations and unsuccessful tests.

---

## 9. Resource management

Retain and extend the existing admission control architecture.

Requirements:

- CPU, memory and storage estimation.
- Real-time resource monitoring.
- Resource reservation.
- Configurable deployment limits.
- Per-node resource attribution.
- Cooperative experiment cancellation.
- Protection against uncontrolled data accumulation.
- Graceful rejection of unsupported or oversized configurations.
- Recovery after abnormal termination.

The historical target of 50 L0 and two L1 endpoints within approximately 1 GiB of incremental memory shall remain a regression benchmark.

Requirements for larger and VM-intensive laboratories shall be established empirically rather than imposed as a universal minimum configuration.

## 10. Isolation and platform security

The platform shall provide:

- Laboratory network isolation from production networks.
- Local-only access by default.
- Authenticated remote backend access.
- Explicit privilege boundaries.
- Validation of imported configurations.
- Bounded laboratory operations.
- Protection of credentials and sensitive configuration data.
- Ownership-aware cleanup.
- Recovery after interrupted execution.
- Audit logging.

Isolation tests shall verify that laboratory activity does not modify unrelated host networking or reach unintended external systems.

No arbitrary remote execution service or unrestricted external targeting capability shall be included in the standard release.

## 11. Desktop application

Required functional modules:

1. Dashboard.
2. Topology Studio.
3. Deployment Manager.
4. Virtual Machine Manager.
5. Scenario Studio.
6. Interactive Console.
7. Network Traffic Inspector.
8. Telemetry and Monitoring.
9. Resource Analytics.
10. Fidelity Optimizer.
11. Experiment Comparison.
12. Reports.
13. Benchmark Manager.
14. Logs and Diagnostics.
15. Application Settings.

The interface shall support asynchronous application operations, cancellation, progress indicators, persistent user settings, error descriptions and contextual documentation.

Experimental modules must not be represented as production-ready functionality.

## 12. Reporting

The platform shall generate experiment reports containing:

- Experimental purpose.
- Topology diagram and configuration.
- Initial conditions.
- Emulation classes and selection rationale.
- Experimental procedure.
- Expected and observed results.
- Resource measurements.
- Statistical analysis.
- Graphs and tables.
- Evaluation outcomes.
- Errors and limitations.
- Reproducibility information.

Supported export formats shall include JSON, CSV, Markdown and HTML.

PDF export is desirable but not mandatory if equivalent printable reports are provided.

## 13. Software architecture

Retain the existing Python 3.12, FastAPI, Qt/PySide6 and SQLite technology stack unless a documented architectural justification requires modification.

Maintain separation between:

- User interface.
- HTTP API.
- Experiment orchestration.
- Network modelling.
- Virtualization.
- Resource management.
- Optimization algorithms.
- Telemetry.
- Analytics.
- Reporting.

The optimization and analysis modules shall be independently testable and callable without the desktop interface.

Provide documented extension interfaces for additional modelling backends and experimental observation mechanisms.

## 14. Documentation requirements

Documentation is a mandatory release deliverable.

The repository shall contain sufficient material for independent installation, operation, reproduction of experiments, technical evaluation and preparation of the ВКР.

Required documentation:

| Document | Contents |
|---|---|
| System overview | Purpose, scope and application areas |
| Problem statement | Existing problem and engineering objectives |
| Literature review | Existing research and modelling approaches |
| Comparative review | Existing products and architectural alternatives |
| Mathematical model | Formal topology, resource and fidelity models |
| Algorithms | Optimization, estimation and evaluation methods |
| Architecture | Components, interfaces and design decisions |
| Network modelling | L0/L1/L2 implementation and abstraction boundaries |
| Data model | Database schema and persistent formats |
| Security model | Threat model, isolation and privilege boundaries |
| Experimental methodology | Research questions, hypotheses and procedures |
| Experimental results | Measurements, graphs and interpretations |
| Limitations | Known deficiencies and applicability boundaries |
| Installation guide | Supported systems and deployment procedures |
| Operator manual | Complete application workflows |
| Developer guide | Source structure, extension and testing procedures |
| API reference | Documented interfaces and data contracts |
| Hardware requirements | Measured minimum and recommended configurations |
| Test report | Executed tests, results and unresolved problems |
| Bibliography | Verified academic and technical references |
| Demonstration guide | Reproducible project defense demonstration |

Russian-language documentation shall cover all material essential to the diploma.

Source references shall include authors, titles, publication details, DOI or stable URL where available. Bibliographic metadata must be verified.

## 15. Engineering diagrams

Retain editable source files and exported diagrams for:

- Overall system architecture.
- Component interaction.
- Network modelling hierarchy.
- Hybrid topology architecture.
- Database entity relationships.
- Deployment lifecycle.
- Experiment lifecycle.
- Fidelity selection algorithm.
- Resource admission algorithm.
- Measurement collection.
- Report generation.
- Laboratory isolation boundaries.

Diagrams shall correspond to the actual implemented architecture.

## 16. Testing and quality assurance

Mandatory testing categories:

- Unit testing.
- Integration testing.
- Cross-platform interface testing.
- Network interoperability testing.
- Virtual machine lifecycle testing.
- Isolation verification.
- Resource admission testing.
- Optimization correctness testing.
- Statistical analysis validation.
- Persistence testing.
- Failure and recovery testing.
- Installation and removal testing.
- Extended-duration operation testing.
- Complete end-to-end experimental workflows.

Tests that cannot be executed shall be marked as NOT RUN with an explanation.

Passing mock-based tests shall not substitute for real integration evidence.

## 17. Distribution

Provide self-contained release packages:

- Windows x64 standalone executable.
- Windows x64 portable archive.
- Linux x86-64 tarball.
- Debian package.
- RPM package.

Provide a documented Linux laboratory backend deployment.

Windows shall support local synthetic modelling and remote Linux laboratory operation. Native Linux namespace and KVM functionality shall not be falsely represented as locally available on Windows.

All release artifacts shall include version information and integrity checksums.

---

## 18. Development milestones

### v0.8.0 — Complete modelling architecture

- Resolve L1/L2 classification.
- Complete virtual machine lifecycle.
- Integrate heterogeneous topology execution.
- Complete monitoring and resource attribution.
- Validate supported network modelling capabilities.

### v0.9.0 — Research methods

- Formal mathematical models.
- Fidelity selection algorithms.
- Resource prediction.
- Observation equivalence methodology.
- Efficiency–fidelity analysis.
- Experimental scenario library.
- Research analytics modules.

### v0.10.0 — Experimental evaluation

- Execute benchmark matrix.
- Collect reproducible measurements.
- Compare modelling configurations.
- Evaluate proposed methods.
- Prepare diagrams, tables and statistical analysis.
- Complete literature and comparative reviews.

### v1.0.0-rc — Qualification

- Complete documentation.
- Resolve blocking defects.
- Verify installation packages.
- Conduct end-to-end demonstrations.
- Complete the diploma evidence archive.
- Audit correspondence between theoretical methods and source code.

### v1.0.0 — Final release

Publish only after satisfying the acceptance requirements below.

## 19. Final acceptance criteria

POLMON v1.0.0 shall be considered complete when:

1. All required modelling classes are functional and independently verified.
2. A heterogeneous laboratory can be created, deployed, monitored and restored through the graphical interface.
3. All mandatory reference experiments can be reproduced.
4. The proposed fidelity selection method is implemented and evaluated.
5. The resource prediction method is implemented and evaluated.
6. The fidelity assessment methodology is implemented and supported by measured evidence.
7. The principal research questions are addressed by documented experimental results.
8. Installation and operational workflows are verified.
9. The application can be demonstrated without modifying source code.
10. All essential architecture, mathematical models and algorithms are documented.
11. Raw measurements, analysis scripts and generated figures are retained.
12. Known limitations and negative results are documented.
13. No essential diploma material requires fabricated measurements or unsupported scientific claims.
14. A third party can reproduce the principal experiments using the release documentation.

The ultimate release criterion is the availability of sufficient verified software and research material to independently prepare a complete, defensible ВКР on the associated topic.

---

## Appendix A. Development split: headless VPS, laptop and CI

This appendix describes where work can be done. Sections 1–19 define acceptance.
The VPS is optional development infrastructure, not a runtime dependency.

### A.1. Assign work by the evidence it requires

| Environment | Work to assign | Evidence to collect elsewhere |
|---|---|---|
| Headless Linux VPS, no KVM/QEMU or graphical desktop | Mathematical models, optimizer and exact reference, resource prediction, discrepancy and Pareto analysis, statistics, literature and product reviews, Russian ВКР material, diagrams, reproducibility manifests and experiment definitions | Real guest execution and physical desktop usability |
| Same VPS | Python backend, FastAPI, SQLite, reporting, visualization, L0 development and benchmarks, Qt pages, Topology and Scenario Studios, headless GUI regression tests, Linux build preparation and VM planning/unit tests | Native Windows behavior, package installation on clean target systems and hardware qualification |
| VPS with explicitly permitted isolation features | L1 and L0/L1 integration only if the host supports the required namespaces, tools, privileges and TAP where applicable | Move unavailable tests to a dedicated Linux lab host; record `NOT RUN` with the missing prerequisite |
| KVM-capable Linux laptop or equivalent lab host | Real L2 boot, guest lifecycle, snapshot/restore, mixed L0/L1/L2 interoperability, resource measurements, isolation and cleanup, recovery and endurance runs | Repeat on an independent capable runner where possible |
| Physical Windows and Linux desktops | Human acceptance of controls, layout, display scaling and console workflows; final defense demonstration | Headless tests complement this review |
| CI | Native Windows and Linux tests and builds, translation checks, screenshots, package installation/upgrade/removal, integrity checks, fresh-runner verification and real KVM tests where available | Record real guest counts, skips and measurements separately from workflow status |

The planning estimate is that **80–85% of remaining development** could run on
the VPS, including most of v0.9.0 and much of v0.10.0. This is a scheduling
estimate, not a completion percentage or a measured performance result.

### A.2. VPS sizing and headless checks

| Resource | Starting configuration | Recommended for concurrent work |
|---|---|---|
| CPU | 2 vCPU | 4–8 vCPU |
| RAM | 2 GiB | 8 GiB |
| Free storage | 15 GiB | 40 GiB |
| OS and Python | Ubuntu 24.04 x86-64, Python 3.12 | Same |
| GPU, desktop, nested virtualization | Not required | Not required |

These are development estimates, not measured minimum hardware requirements
for the final product. Allow extra space for builds and retained measurements.
Install Git, Python 3.12, `uv` and the [Linux Qt runtime libraries](../BUILD-LINUX.md).
Qt's offscreen platform uses real widgets without a desktop session. Xvfb with
the xcb platform is useful for reproducing Linux CI rendering and font behavior.

```bash
git clone --branch feat/polmon-v1 https://github.com/blindicide/polmon.git polmon-v1
cd polmon-v1
git rev-parse HEAD
uv sync --frozen --extra dev --extra gui --python /usr/bin/python3.12
export QT_QPA_PLATFORM=offscreen
.venv/bin/ruff check .
.venv/bin/python scripts/i18n-lint.py
.venv/bin/python scripts/i18n-completeness.py
.venv/bin/python -m pytest -m "not privileged and not performance and not gui" -ra
.venv/bin/python -m pytest -m gui -ra
.venv/bin/python scripts/evaluate-research.py /tmp/polmon-research
```

The last command evaluates synthetic allocation cases and reanalyzes archived
L0 measurements. It does not start a laboratory. Compare the output with
[the research baseline](evidence/research-baseline/summary.json).

During development on 2026-12-12, pytest collected 675 tests: 568 ordinary
non-GUI tests, 72 GUI tests and 35 outside the ordinary selection. Thus 640/675
(94.8%) were selected by `not privileged and not performance`. These are
collection counts, not passes. Recount at each handoff; tests and prerequisites
change. Retain skip reasons and distinguish unavailable dependencies from failures.

### A.3. Parallel work and handoff

Use `feat/polmon-v1` as the integration branch. Start topic branches from the
same reviewed commit. Suggested VPS branches: `feat/research`, `feat/analytics`,
`feat/reporting`, `feat/desktop`, `docs/diploma`. Suggested laptop branches:
`feat/l2-runtime`, `feat/vm-integration`, `feat/hardware-tests`. Agree on API,
schema and ownership changes before editing shared files. Integrate and test
the combined revision before qualification.

For each handoff, record the commit, environment, commands, test counts, raw
evidence paths and unresolved issues. Recreate the environment from the lockfile;
do not transfer a virtual environment or running lab state. Follow
[development](../DEVELOPMENT.md), [CI](../CI.md) and [release](../RELEASE.md)
procedures for the corresponding checks.

Keep VPS, laptop and hosted-runner measurements in distinct series. Record CPU
sharing or contention, host limits, software versions, workload, warm-up, sample
counts and failed runs. Compare only equivalent workloads under documented
conditions. A simulated allocation, offscreen render or successful build cannot
establish real VM performance, isolation or human usability.
