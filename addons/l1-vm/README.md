# Experimental L2 virtual machines

L2 nodes use independent QEMU/KVM guests. L1 nodes share the host kernel through
Linux network namespaces. Standard deployment refuses L2; use VM jobs instead. The addon is
a separate package (`polmon-l1-vm`) and the core backend never imports it: it runs
the addon's CLI as a subprocess job (see [docs/API.md](../../docs/API.md), `/v1/vm`).

## Import a compatible local image

On Linux with `qemu-img`, use an independently reviewed manifest following
`examples/vm/alpine-3.24.1-manifest.json` for each Alpine x86-64 BIOS cloud-init
QCOW2 image. From the repository root:

```bash
.venv/bin/python scripts/import-vm-image.py /path/to/image.qcow2 /path/to/manifest.json ~/polmon-images
```

The importer reads the local file, checks the digest and QCOW2 metadata, and
publishes a read-only copy and manifest under `~/polmon-images/<sha256>/`.
Use that directory's `base.qcow2` and `manifest.json` as `--image` and
`--manifest` for the addon's `plan` and `run` commands. Existing entries are
refused. Passing import does not verify boot or cloud-init compatibility.
Desktop jobs still select the bundled image.

## Implemented scope (experimental)

- Two Alpine guests on an isolated network, no route out, no NAT, no host shares.
- Per-guest QCOW2 overlays over a verified read-only base; the base is never written.
- Unprivileged QEMU with `-sandbox`, KVM only, bounded CPU, memory, logs and time.
- Service probes against both guests, then measurements: host CPU time, RSS, I/O,
  TAP bytes and packets, overlay allocation, boot time.
- Teardown paths for success, failure and cancellation; identity-checked recovery refuses
  ambiguous ownership and preserves failed cleanup journals. Legacy journals require inspection.
- Use `class: l2` for guests, as in [the mixed example](../../examples/topologies/three-classes.yml).
  In the desktop VM page, select a saved topology and choose **Plan** to see class counts
  and guest resource estimates without an image or KVM. Legacy `--vm-node ID` selection
  is only for documents without L2. L0 peers use isolated TAP responders.
  All links stay inside the owned lab; ordinary core L1 dispatch remains namespace-backed.
- Two lab modes:
  - `userns` — rootless, no sudo.
  - `netns` — named network namespace through passwordless `sudo -n`; QEMU drops to the
    owner uid. Needs authorized passwordless sudo and
    `POLMON_VM_TEST_IMAGE=<image> scripts/vm-tests.sh netns`.

The original two-guest lifecycle gate passed in both modes; retained evidence is under
[`docs/evidence/vm-gate-20261107-pr4/`](../../docs/evidence/vm-gate-20261107-pr4/).
Real fault tests also cover crashes, partial startup, probe timeout, API cancel/timeout,
command SIGKILL and backend death/successor recovery. `scripts/vm-tests.sh` now runs lifecycle,
fault and mixed suites; `scripts/vm-gate.py --mode both --image PATH` retains their evidence.
Current qualification requires all twelve cases per mode, with no skips, named
cleanup records, guest RSS, mixed peer attribution, positive checkpoint timings,
the guest counter rollback witness and display dimensions. No serial text or
frame pixels are included in checkpoint evidence. The archived earlier gate
predates these requirements.
Specific passing tests do not establish comprehensive VM/security acceptance:
`integration_verified` remains **false**. Published historical release acceptance is unchanged.

The expanded hosted gate at source `baae249` passed **11 tests per mode with zero skips**,
including mixed communication, rollback and owner recovery. Clean-checkout logs, JUnit,
measurements and provenance are retained in
[`docs/evidence/vm-gate-20261107-pr4-expanded/`](../../docs/evidence/vm-gate-20261107-pr4-expanded/).

## Image

The pinned Alpine 3.24.1 cloud image (`examples/vm/alpine-3.24.1-manifest.json`) ships
with the program. In a checkout it lives in `packaging/vm-image/` (git-ignored, about
175 MB); `scripts/fetch-vm-image.py` puts it there and checks the SHA-256. The frozen Linux
client includes it and the addon; Windows and Python wheels do not. If the bundled file is
absent the addon falls back to a copy in the
backend data directory.

## Host requirements

Linux x86-64 with accessible `/dev/kvm`, `qemu-system-x86_64`, `qemu-img` and an ISO
tool (`genisoimage`). Nothing is installed for you; `readiness` reports what is missing.
The backend refuses VM jobs when it runs as root (`vm.running_as_root`).

## CLI

For source use set `PYTHONPATH=addons/l1-vm/src` and run
`.venv/bin/python -m polmon_l1_vm.cli <command>`:

| Command | Purpose |
|---|---|
| `readiness` | JSON host report: modes available, missing prerequisites |
| `plan` | Print the clone and network plan; changes nothing |
| `run` | Boot two guests, probe, sample, destroy; prints one JSON document |
| `verify-image` / `acquire-image` | Check, or download, the pinned image |
| `recover` | Remove leftovers of an interrupted run |
| `inspect` | Describe a run directory |
| `display` | Read-only guest frame and serial/QEMU log tail from a live held run |

Errors print `{"error_code": "vm.…"}` to stderr and exit 2.

For a mixed lab, pass `--topology examples/topologies/l1-vm-mixed.yml --vm-node guest`
with the usual `--manifest`, `--image` and `--directory` arguments. `--hold-seconds` keeps
the ready lab alive for a bounded interval (up to 600 seconds), then destroys it. Namespace
peers expose only declared static HTTP services; L0 supports ARP/ICMP, not TCP emulation.

### Hold and view a guest

From the repository root, with the verified image available:

```bash
PYTHONPATH=addons/l1-vm/src .venv/bin/python -m polmon_l1_vm.cli run \
  --topology examples/topologies/l2-guests.yml \
  --manifest examples/vm/alpine-3.24.1-manifest.json \
  --image packaging/vm-image/generic_alpine-3.24.1-x86_64-bios-cloudinit-r0.qcow2 \
  --directory /tmp/opencode/polmon-view --mode userns --hold-seconds 60
```

Use a fresh run directory. In another terminal, before the run finishes:

```bash
PYTHONPATH=addons/l1-vm/src .venv/bin/python -m polmon_l1_vm.cli display \
  --directory /tmp/opencode/polmon-view
```

Hold enables virtual VGA and waits **after** readiness, optional checkpoint save,
probes and the first sample. The run prints its result only after the hold,
optional restore and teardown. `display` returns `guests`, keyed by guest ID:
`serial` is up to 16 KiB of sanitized serial/QEMU log output; an optional `frame`
is `null` or `{width,height,rgb}` with base64 RGB888 pixels, at most 800×600.
Empty output can mean startup or teardown; a missing frame alone does not mean
boot failure. This is read-only snapshot inspection, not interactive VNC/SSH or
a preinstalled graphical desktop. The desktop VM page offers the same workflow:
set **View time (s)** before **Start lab**, then open **Guest display**. Closing that
window does not stop the lab. Completion/cancellation ends viewing; no display
history is saved. The HTTP wrapper's display statuses are documented in
[API.md](../../docs/API.md#guest-viewing-and-checkpoint-evidence).

### Checkpoint and guest-state witness

For a checkpoint demonstration, prepare a copy of the topology containing just
one L2 guest with a declared `static_http` service. Run the command above with
that topology, a fresh directory, and `--checkpoint --disk-mb 1536`. Use the same
options with `plan` first (omit `--mode` and `--hold-seconds` for `plan`).
The pinned image must fit the requested capacity; shrinking is refused.
Checkpoint reservation is twice virtual disk capacity plus RAM and 64 MiB per
guest, within a default 4096 MiB aggregate disk budget. Two 1536 MiB guests
exceed it; this is a real admission failure, not a successful skipped restore.

The CLI saves after readiness, probes/samples, optionally holds, restores, checks
readiness and destroys the lab. Successful JSON includes `checkpoint.scope:
l2_guests_only`, `save_seconds`, `restore_seconds`, `guest_state`, and a separate
`restored_sample`. The first declared HTTP service hosts an in-memory witness at
`/polmon-checkpoint`. Its random instance identifier and incrementing counter must match
on the first request after save and after restore: normally `status: verified`,
`first_after_save: 1`, `first_after_restore: 1`, `same_instance: true`.
This distinguishes rollback from reboot or a no-op restore; mismatch fails with
`vm.checkpoint_failed`. Do not manually query that path during the demonstration:
extra requests consume the witness counter.

No HTTP service means `status: unavailable`, `reason: no_http`, not verified.
The witness proves rollback of this process, not all guest applications. Mixed
L0/L1 peers are outside the checkpoint. There is no persistent/resumable lab,
whole-lab atomic snapshot, or arbitrary monitor interface; teardown deletes the
checkpoint overlays. `integration_verified` remains false, and historical gate
results above do not establish acceptance of these new workflows.

## Limits

Two guests, one vCPU and 256 MiB each, an estimated 64 MiB emulator allowance per guest,
a 768 MiB aggregate budget and a 256 MiB host reserve. Admission is rechecked at launch.
Disk needs the full overlay capacity plus a 512 MiB reserve.

## Not done

Guest scenarios, interactive SSH/VNC to guests, guest-side metrics and a persistent VM
time series. Read-only screen/serial inspection does not provide these capabilities.
