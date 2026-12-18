# Protected recording and snapshot storage (RHEL 10/systemd)

Recording and snapshot are the services classified as `storage` by the installer.
The host guard validates their filesystem UUID before Docker starts a container.
Other Docker volumes (databases, configuration, sockets) are not enrolled.

## Release prerequisites

Publish the updated agent-k image **before** distributing these deployment scripts.
Its Dockerfile carries `com.arteco.storage-guard-client=1`; the installer refuses to
start an older image. Migration stops the old watchdog and disables its automatic
restart until the compatible image is deployed. Publish guard.py/bootstrap.sh in
the same deployment branch as the scripts. No application image changes are needed.

Requires root, Python 3, util-linux (`findmnt`, `findfs`, `blkid`, `mount`, `flock`
via Python), systemd, and Docker Compose v2 with JSON config, profiles and
`bind.create_host_path`. Compose v2.39.4 was used for local schema verification;
run the Linux acceptance matrix on every supported product version before release.
Unsupported platform/installers fail closed for media services.

## Configuration and enrollment

Existing `.hypernode-install-*-env.log` files remain the installation inputs.
`RECORDING_PATH` and `SNAPSHOT_PATH` always refer to the original user paths.
For an explicit selection, add the following to the appropriate env file:

```sh
RECORDING_FILESYSTEM_UUID=<filesystem-uuid>
SNAPSHOT_FILESYSTEM_UUID=<filesystem-uuid>
```

Only set the applicable fields. Use `findmnt -T <path> -o TARGET,SOURCE,UUID` and
compare with the configured mount, not just the filesystem visible while a disk
is absent. The guard can enroll secondary filesystems from the most specific
fstab entry. Existing system-disk installations can enroll automatically when all of the
following agree: the path is the installer's direct root-child layout
(`/<compose service>`), `.hypebundle` matches the exact service instance and
`MACHINE` and contains a valid service GUID, fstab identifies the root UUID, and
the actual mount is that same root filesystem. A more-specific fstab mount always
wins, even when absent. A marker under `/data1/recording` cannot authorize root.
Unconfigured overmounts, missing/invalid/foreign markers, custom paths and absent
root mount configuration still require an explicit identity. No UUID is learned
solely from whichever filesystem happens to be visible.
Missing/ambiguous identity blocks only the affected media instance. Rerun the
explicit updater after supplying its identity. An enrolled UUID is retained;
replacing a disk requires an intentional registry change while the instance is
stopped, not automatic relearning of the currently visible filesystem.

Registry and resolved Compose files live in `/etc/.hypernode/storage-guard`.
Files containing application settings have mode 0600. Dependency-only manifests
under `graphs/` contain no application environment values and are mounted read-only
into agent-k. Runtime bind mounts and the root-only control socket live under
`/run/hypernode-storage`.

## Lifecycle and isolation

Each registered media container has a `hypernode-storage@<escaped-name>.service`.
The unit supervises that instance only. Docker restart policy is `no`; ordinary
suite startup excludes the protected-storage profile. The host command explicitly
starts a media service only after validating its storage. The Docker daemon has
no dependency on secondary disks.

Validation retries every 5 seconds for 120 seconds. Failed attempts are logged
and retried after 60 seconds. Dependencies that are not ready also defer startup.
A private host bind pins the checked filesystem; the backing mount is read-only
so a missing bind cannot expose writable root storage. The bind is rechecked
before Compose runs. Recreates use `--pull never` and local resolved settings.
The original mount can disappear without redirecting the pinned bind to root.
Activation pins media images to the installed image ID, so another instance
updating a shared tag cannot silently change the image used at the next reboot.

Every explicit update suspends the instance, disables the legacy restart policy,
stops its container and installs its configuration. Activation follows image
preparation/core startup. An interrupted update leaves the instance suspended.
Rerunning the update resumes migration. Existing recordings are never deleted by
the guard. Existing explicit destructive uninstall options retain their behavior.

Only installation/update procedures download scripts, Compose and images.
Startup/restart/recovery never download or pull. Compose downloads are validated
before replacing their source cache; unavailable downloads use the cached source.
Invalid downloaded Compose fails the operation. Missing local images prevent
startup. A failed explicit image pull may reuse an already installed image and
prints a warning. A first installation without cached prerequisites cannot run
offline.

## Operations

```sh
sudo python3 /etc/.hypernode/storage-guard/guard.py check
sudo python3 /etc/.hypernode/storage-guard/guard.py control recording disable
sudo python3 /etc/.hypernode/storage-guard/guard.py control recording enable
sudo python3 /etc/.hypernode/storage-guard/guard.py control snapshot restart
sudo journalctl -u 'hypernode-storage@*' -u hypernode-storage-api.service
```

Use the actual container name for additional instances. `disable` persists an
intentional stop across reboot; `enable` repeats validation before starting.
A plain `docker stop` is not a persistent disable: the unit supervises crashes.
Agent-k uses the restricted local socket for protected restart and atomic log
flush. If that interface is unavailable, no direct Docker fallback is allowed.
Dependencies come from installed local manifests, reloaded between monitoring
cycles. Failures are reported as blocked, not successful restart events.

Native updates wait up to 180 seconds for their enabled media services and return
an error listing blocked instances without stopping healthy core services.
The independent units continue controlled recovery afterwards. `uss_healthcheck.sh`
reports original path identity, pinned bind identity and container running state.

## Tests and release acceptance

Run the following development commands from the repository root, not from the
host's flattened `hypernode_deploy` installation directory. Here
`installer_docker_for_RHEL/` refers to the source repository and is intentional.

```sh
python3 -m unittest discover -s installer_docker_for_RHEL/storage_guard/tests -v
python3 installer_docker_for_RHEL/storage_guard/tests/compose_render_check.py
```

`tests/linux_mount_check.py` must run as root in an isolated Linux mount namespace.
It creates a temporary ext4 loop image, starts both guarded binds with mocked
Docker calls, removes the original mount, and checks pinning and read-only backing.
Do not run it on a production host. This is a real mount test, not a full systemd
or nested Docker test.

Before release, run a disposable RHEL 10 VM with Docker/systemd and test:

- install/update/reboot online and offline; no network/image changes on reboot;
- delayed mount at 30 seconds, absent mount, wrong UUID and recovery after 120s;
- existing root directories, explicit system-disk storage, multiple disks and instances;
- mount replacement between initial validation and bind acquisition;
- restart of Docker, crash recovery, intentional disable and interrupted migration;
- agent-k direct/cascade/log-flush requests and concurrent native update;
- both original paths and container mount namespaces, checking no recording/snapshot
  writes appear on the underlying root filesystem;
- retained env/config values, credentials containing dollar signs, and repeat updates;
- service deletion and full uninstall with no orphan supervision.

The protection covers product-controlled paths, not arbitrary privileged Docker
commands. Symlink recording paths are rejected. Non-UUID storage needs an explicit
future identity strategy; there is no silent fallback to path/device-name matching.

## Existing .hypebundle evidence

The installer does not create this file. `recording-service` and `snapshot-service`
write it at every application startup (`syncHypebundle` in their `src/main.ts`),
creating the data directory and replacing old or malformed marker content. The
installer reads markers in immediate child directories of each mounted volume
to avoid conflicting service allocations. `StoragePlanner` constructs the path
as `<selected mount>/<compose service>`. `buildStorageEnvVars` retains only path
and quota; it does not persist the selected volume ID or UUID.

Migration reads `.hypebundle` without modifying it. Matching marker fields are
retained in the host registry as audit evidence when observed on the expected
filesystem. Subsequent startups and updates continue using the enrolled UUID;
they never relearn a filesystem from a rewritten marker. Symlink markers,
malformed JSON, invalid GUIDs and mismatched machine/instance values cannot be
used for automatic root enrollment. Additional instances use `SRV_INST_NAME`,
not just the generic service type.

Automatic root migration relies on the supported installer path convention and
an authoritative mount configuration. A manually altered installation that has
lost its mount configuration cannot be reconstructed from a runtime-written
marker alone; explicitly configure its intended filesystem instead. The guard
does not scan unrelated disks or move recordings to a different directory.

### Persistent bind mounts

Enrollment follows `bind`/`rbind` entries in fstab recursively, preserving path
suffixes and selecting the most-specific configured mount at each step. For
example, `/recording -> /mnt/hypernode-data/recording` resolves the UUID configured
for `/mnt/hypernode-data`; `/snapshot` can resolve the same disk independently.
The disk need not be present during identity resolution. Runtime validation still
blocks startup until the bind exposes that UUID. Duplicate targets and cyclic
bind chains are rejected. `/dev/disk/by-uuid/...` sources are resolved from their
persistent identifier without probing an absent device. No mount entries are
modified and `nofail` is retained.

## Local desktop installations (including Windows)

The shared server/recording/snapshot Compose templates use ordinary startup:
no protected profile or guard label, `restart: unless-stopped`, and the selected
local data paths. They are not the runtime configuration for guarded Linux hosts.
Linux install/update runs `guard.py prepare` before starting the suite; this
adds the protected profile and label, sets `restart: no`, and replaces data binds
with private guarded mounts in the cached project. Boot/recovery uses that cache.
Do not start the unprepared shared template manually on a guarded Linux host.

The local Electron installer requires Docker Compose v2 with JSON config output.
During explicit install/update it saves dependency-only manifests under
`<agent-k home>/graphs`, preserving separate projects and excluding credentials.
It uses `agent-k/compose.local.yml`, with `HYPERNODE_STORAGE_MODE=local` and
`HYPERNODE_COMPOSE_PATH=/agent-k-home/graphs`; no systemd or storage socket is used.
Agent-k restarts ordinary media containers directly. Explicitly guard-labelled
containers always require the guard, even in local mode. The server Compose for
agent-k remains `agent-k/compose.yml`, with guarded mode (also the code default).
Neither agent-k mode downloads configuration during startup or remediation.

Publish the compatible agent-k image and both Compose variants before using the
updated installer. Validate install, update and Docker Desktop restart on Windows;
tests on other platforms do not replace that end-to-end check.
