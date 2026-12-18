# uSS installer for Red Hat Enterprise Linux 10.3

This is a self-contained RHEL variant of `installer_docker`. Run the main
installer as root:

```bash
sudo ./installer.sh
```

For the complete procedure for a new RHEL 10.3 host, including storage,
firewall and verification steps, read
[README/INSTALL_RHEL_10_3.md](README/INSTALL_RHEL_10_3.md).

The installer installs Docker Engine, Buildx and Docker Compose v2 from
Docker's RHEL RPM repository when Docker is absent. It also enables and starts
the Docker service.

Persistent recording, snapshot and storage bind mounts use `selinux: Z` so
they work with SELinux enforcing. Each configured data directory must be
dedicated to its container; do not share it with another container or host
service. Open the required application ports with `firewalld` according to the
deployment's network policy.

Agent K is installed by default. This RHEL variant does not enforce the
`com.arteco.storage-guard-client=1` image label, so validate Agent K behaviour
for protected recording and snapshot services in the target release.

The scripts download updates and compose files from
`installer_docker_for_RHEL`, keeping this variant separate from the Ubuntu
installer.
