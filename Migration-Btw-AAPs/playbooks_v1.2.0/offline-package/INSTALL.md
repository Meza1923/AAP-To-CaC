# Offline dependency bundle

Everything the playbooks need, without internet or a registry. Details and checksums are in
`bundle/MANIFEST.json` and `bundle/SHA256SUMS`.

| File | Contents |
| --- | --- |
| `ee-supported-rhel9-2.7.oci.tar.gz` | Red Hat `ee-supported-rhel9` (AAP 2.7) image, RHEL 9.8: ansible-core 2.16.19, Python 3.12, `ansible.controller` 4.8.4, `ansible.platform` 2.7.20260630, awxkit 4.8.4, `ansible-vault`, `ssh`, `oc`. Source digest `sha256:35caea9f…4549`. |
| `ansible-controller-4.8.4.tar.gz` | The same collection, for an installation without the image |
| `ansible-platform-2.7.20260630.tar.gz` | The same collection, for an installation without the image |
| `automation-controller-cli-4.8.14-1.el9ap.noarch.rpm` | Red Hat awxkit 4.8.14 (Python 3.12), for an installation without the image |

Neither collection has dependencies.

> Already have `ee-supported-rhel9` in the air-gapped AAP? [CHECK-IMAGE.md](CHECK-IMAGE.md) checks whether it is enough.

## Install (recommended: the image)

```sh
cd bundle
sha256sum -c SHA256SUMS                                   # 4 lines, all OK
gunzip -c ee-supported-rhel9-2.7.oci.tar.gz | podman load # Loaded image: localhost/aap-migration-ee:2.7
podman run --rm --network none localhost/aap-migration-ee:2.7 bash -c \
  'ansible --version | head -1; ansible-galaxy collection list | grep -E "^ansible\.(controller|platform) "'
```
Expected: `ansible [core 2.16.19]`, `ansible.controller 4.8.4`, `ansible.platform 2.7.20260630`.
Then use `../scripts/ee-run.sh` for every command (see `../RUNBOOK.md`).

## Without the image (not verified end to end)

You need ansible-core 2.16+ on Python 3.12 and `python3.12-requests` / `python3.12-pyyaml` from
your RHEL 9 media, then:
```sh
ansible-galaxy collection install --offline -p ~/.ansible/collections bundle/ansible-controller-4.8.4.tar.gz bundle/ansible-platform-2.7.20260630.tar.gz
mkdir -p ~/rh-awxkit && cd ~/rh-awxkit && rpm2cpio /path/to/bundle/automation-controller-cli-4.8.14-1.el9ap.noarch.rpm | cpio -idm
export PYTHONPATH=~/rh-awxkit/usr/lib/python3.12/site-packages   # awxkit without changing the system Python
```

## Verified here (with networking disabled)

- **Checksums:** `sha256sum -c` passes for all 4 files.
- **Image:** loads into an empty, separate image store, giving the same image ID as the one used for the migration (`51d9faca8196`).
- **Container without network** (`--network none`, only `lo`, no internet):
  - ansible-core 2.16.19, `ansible.controller` 4.8.4 and `ansible.platform` 2.7.20260630 present;
  - awxkit 4.8.4 imports, without `applications` in its export list;
  - `--syntax-check` passes for `preflight.yml`, `export.yml`, `import.yml`, `teams.yml` and `cleanup.yml`;
  - both collection tarballs install with `--offline` into an empty path, and `ansible-galaxy collection verify --offline` passes for both.
- **Preflight against both AAPs:** `preflight.yml` passed through `scripts/ee-run.sh` using `localhost/aap-migration-ee:2.7`. It reached only A and B: no registry, Automation Hub or internet.
