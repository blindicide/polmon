# Continuous integration

All workflows pin third-party actions to reviewed commit SHAs (Node 24 releases), declare
`permissions: contents: read` at the top level (release write access exists only in the release
job), use concurrency groups, cache pip downloads keyed on `pyproject.toml`, and set an explicit
`timeout-minutes` on every job. Checkouts do not persist credentials, and pull-request jobs receive
no repository secrets.

The Linux CI leg also runs `python scripts/check-research.py`: it checks the
retained raw tables, recalculates statistics and figures in temporary storage,
runs the isolated L0 demonstration, checks the recorded ns-3 observations and
verifies the L2 planning matrix separately from real guest execution. The
screenshots job includes `scripts/ui-research.py` for bilingual comparisons,
traffic inspection and the optimizer → deployment → VM-plan workflow.

Both `build-linux.yml` and the Windows portable build run
`scripts/check-packaged-restart.py` against an extracted application. The test
interrupts an active synthetic wait, checks recovery on the next launch, repeats
an earlier successful experiment, closes the server by EOF and verifies persisted
comparisons on a third launch. Results are `linux-restart.json` and
`windows-portable-restart.json` in the respective evidence artifacts.

| Workflow | Trigger | What it proves |
|---|---|---|
| `ci.yml` | push to `main`, pull requests, manual | Current test matrix: `ubuntu-latest` and `windows-latest`: Ruff; every entry point prints `polmon <version>`; `polmon-client --self-test`; rootless unit + integration tests; the `pytest-qt` GUI suite (Linux: `xvfb-run`, platform `xcb`; Windows: `QT_QPA_PLATFORM=offscreen`); the client on the native platform (`--smoke-start`); the small rootless benchmark (Linux). JUnit and combined coverage XML are uploaded per OS (`test-results-<os>`) and summarised in the run; on Linux the combined line coverage of the rootless and GUI runs must stay at or above 80 % (`--cov-fail-under=80`; 84 % at v0.2.1). A `UI screenshots` job renders every page from the running client against a real backend and runs the live end-to-end demonstration (artifact `ui-screenshots`). `dependency-audit` runs `pip-audit` over the pinned `dev`, `gui` and `build` sets. |
| `vm-gate.yml` | VM-related pull requests, manual | Runs real-KVM lifecycle, fault-injection and mixed VM/L0/namespace suites in each of userns and netns modes: guest identities/HTTP, isolation, measurements, overlays, crashes, cancellation, timeouts, successor recovery and cleanup. Uploads `vm-gate-evidence` with raw logs, JUnit and `summary.json`. An unavailable environment is NOT_RUN with a workflow warning, not passing guest evidence or comprehensive security acceptance. |
| `build-windows.yml` | manual, called by `release.yml` | See [BUILD-WINDOWS.md](BUILD-WINDOWS.md): Qt client with Qt-free embedded backend mode, backend graph self-test, owned L0 workflow and L1 refusal from both packaged client forms, normal/killed/crashed cleanup proofs, native Qt smoke, measurements, hashes, then fresh-runner re-verification. Inputs `ref` and `pytest-deselect`. |
| `build-linux.yml` | manual, called by `release.yml` | See [BUILD-LINUX.md](BUILD-LINUX.md): one client bundle with embedded L0/SQLite, Linux addon and pinned read-only image; tarball, core/addon wheels, Debian/RPM packages; rootless tests, `env -i` backend/L0/Qt checks, addon/image bundle verification, container install/reinstall/removal, then fresh-runner verification. No standalone backend or systemd unit is released. Input `ref`. |
| `release.yml` | `v*` tag push, manual repair | Candidate metadata, both native builds and their fresh-runner checks, both Windows client forms, Linux tarball/native packages, core/addon wheels and `SHA256SUMS.txt`, then published assets are downloaded and smoke-tested on Windows and Linux. Release notes state the fidelity boundary. See [RELEASE.md](RELEASE.md). |
| `benchmark.yml` | manual | Bounded L0 benchmark (default 10 and 25 endpoints, 1 repeat; counts above 50 need the explicit `large` input), raw results as the `benchmark-results` artifact. Hosted-runner numbers characterise the runner, not the development host. |

On Windows the GUI suite runs with `--no-qt-log`: with both pytest's output capture and pytest-qt's
capture of Qt log messages active, the test interpreter aborts natively on the hosted Windows
runner, while either capture alone passes all GUI tests (isolated in diagnostic run 36260679968; the
client is unaffected). Qt messages are then printed instead of attached to test reports.

Download artifacts from a run page (**Artifacts**) or with `gh run download <run-id> -n <name>`.
CI test XML is uploaded even when a test step fails, so failures stay inspectable.
The Linux release build verifies the frozen addon graph and image digest/read-only mode;
it does not boot a VM. Real guest acceptance is NOT RUN without an authorized KVM-capable
lab. The full privileged suite and large benchmarks remain explicit lab-host work
(`scripts/privileged-tests.sh`,
`scripts/run-benchmarks.sh`).
