# Genmon — Portainer build-on-demand wrapper

Build a local image directly from [jgyates/genmon](https://github.com/jgyates/genmon), without waiting for a weekly third-party image publication. Inspired by the HA-Puppet Git-backed Portainer pattern and [m0ngr31/genmon](https://github.com/m0ngr31/genmon), designed for an existing TCP/ESP32 Genmon install. No registry publication or fork of the upstream source is required.

**Deployment status:** candidate, not production-validated. Run the isolated diagnostic stack first. This repo does not deploy or manage any existing container automatically.

## Build controls

| Portainer stack variable | Default | Purpose |
|---|---|---|
| `GENMON_REF` | `master` | Upstream branch, tag, or full commit SHA. |
| `GENMON_MQTT_PATCH` | `1` | Native startup/reconnect patches for both MQTT publishers; set `0` only to build an unpatched revision explicitly. |
| `GENMON_NFS_HOST` | Required in production only | Existing NFS server hostname, supplied privately in Portainer. |

The build fetches the requested upstream Git ref, checks out its resolved commit and records the reference/SHA at `/app/upstream-ref` and `/app/upstream-revision`. Every Compose deploy requests a local build using `pull_policy: build` and `no_cache: true`. Updating on demand means **Pull and redeploy** the Git-backed stack; inspect the build logs and resolved SHA. Merely restarting the old container does not rebuild. To pin a known source use a full commit SHA; the inspected baseline was upstream 2.0.7, `32edc32060b54eef0e25c610cdb90286a103597f` (2026-12-27). Source pinning alone does not pin the base image or transitive pip packages; this is not bit-for-bit reproducibility. Save the exact tested image locally before updating.

## 1. Isolated diagnostic stack (default)

In Portainer, create a **new** standalone Docker stack, e.g. `genmon-diagnostic`, using the Git repository option:

- Repository: `https://github.com/mefbgil/genmon`
- Reference: `refs/heads/main`
- Compose path: `compose.yaml`
- Optional stack variables: `GENMON_REF`, `GENMON_MQTT_PATCH`

Deploy. The distinct image is `genmon:diagnostic`. The test exits normally on success; inspect its logs and exit code (0). The container exposes no published ports, mounts no volumes, has **network_mode: none**, and deliberately never starts Genmon, its loader or a generator connection. A temporary loopback-only fake MQTT broker tests Paho's initial-failure retry and subsequent reconnect. The build itself needs Internet access for upstream source and dependencies; the running diagnostic does not.

Equivalent CLI from a checkout:

```sh
docker compose -f compose.yaml up --build --abort-on-container-exit --exit-code-from genmon-diagnostic
```

This checks source syntax, required imports, pip consistency, native MQTT patch semantics, and real Paho retry. It does not verify a real controller, broker, NFS permissions, HTTPS, active add-ons or version migration. A successful diagnostic is necessary, not sufficient, for production.

## 2. Production migration (manual, after validation)

**Do not run both Genmon instances against the same generator or persistent files.** The production stack intentionally has the exact container name, host ports and NFS paths of the previous deployment.

1. Record the exact current image ID/tag, current Compose and actual effective UID/GID. Save the previous image locally (e.g. `docker image tag <current-image-id> genmon:rollback`). Back up the existing config directory and log data; retain a pre-upgrade snapshot because upstream may migrate configuration. Record enabled add-ons, MQTT topic prefix, TLS, generator bridge IP/port and configuration paths without exposing secrets.
2. Verify the diagnostic on the target Docker host. If desired, tag the tested image `genmon:validated`. Check the source SHA and use that same SHA as `GENMON_REF` for the first production build. Pin future upgrades after diagnostic validation.
3. Ensure the modern Compose implementation in Portainer supports `volume.subpath`, `build.no_cache` and `pull_policy: build`. Preserve the current NFS mount and never delete NFS data. In Portainer supply `GENMON_NFS_HOST` privately, using your existing host value.
4. During an agreed maintenance window stop/remove the old container (do **not** remove its volume/data). Create or migrate to the Git-backed production stack with Compose path `compose.production.yaml`. No simultaneous service on the same ports or generator. Disable Portainer automatic Git polling/webhooks unless you explicitly want automatic builds.
5. Inspect initial logs, confirm monitor and web processes, then check the HTTP/HTTPS endpoints as configured, port 9083 if used, generator status read-only, existing add-ons and fresh MQTT telemetry in Home Assistant. Avoid issuing generator control commands during validation. To test broker failure/recovery later, plan a separate maintenance window; do not disrupt infrastructure unnecessarily.
6. Rollback: stop the candidate, restore the old Compose using the retained image (`genmon:rollback`) and, if the new upstream migrated files, the pre-upgrade config backup. Restore only after confirming the candidate is stopped. Retain logs and any new operational data separately before restoring.

### Compatibility contract

- Container/hostname `genmon`; bridge networking; `unless-stopped`; ports `38443:443`, `38000:8000`, `39083:9083`.
- `PUID=1024`, `PGID=100`, `TZ=America/New_York`. The previous Dockerfile and startup script did **not** use PUID or PGID. This wrapper preserves those environment variables and root execution; it does not claim to enforce those IDs or recursively chown the NFS data.
- NFSv4.1 volume `nas_docker`: `:/volume1/docker`, same existing mount options, `genmon/log` → `/var/log`, `genmon/genmon` → `/etc/genmon`. The NFS hostname is not in version control. Stack-prefixed Docker volume names may differ; the NFS data path remains the same.
- Starts upstream `genloader.py -s` with the existing configuration path and stops via `-x`. Uses a virtual environment under the upstream directory. Fails closed if required persisted config files are missing. The start wrapper monitors core process existence instead of keeping a dead service alive via tail-only startup; this is **not** generator or MQTT health verification.
- Fresh-source templates preserve the weekly image's TCP port 6638, JSON list, flush interval and blacklist defaults; existing configuration files are not replaced by the wrapper. Upstream may migrate its own configuration as part of startup.
- The two legacy wait-for-MQTT files are no longer mounted or invoked; their NAS copies are untouched. The old commented entrypoint was not active.
- This is a TCP/ESP32-oriented build. It installs upstream Python requirements but bypasses Raspberry Pi GPIO, serial hardware, cron/systemd and LTE rpirtscts host-install steps. GPIO/LTE/hardware-dependent optional add-ons have not been validated. Check the actual enabled add-ons before cutover.
- Keep application updates controlled by Compose. Do not use the Genmon UI to upgrade the application in place.

## MQTT investigation

The upstream `addon/genmqtt.py` on the inspected revision calls synchronous `connect()` inside initialization and exits on failure, before starting Paho's network loop. Paho 1.6.1 (upstream requirements) already retries established connection loss with exponential backoff. Its threaded loop also retries the **first** connection if initialized with `connect_async()`.

The Home Assistant discovery add-on, `addon/genhomeassistant.py`, has the same synchronous initial connection failure and also records cached values before checking whether MQTT accepted them. Rather than gate the whole monitoring container on TCP reachability, the wrapper applies narrow, build-time patches to **both** `genmqtt.py` and `genhomeassistant.py`:

- Switch to `connect_async()`; use a 1–120 second reconnect backoff and keep the network loop startup after polling initialization. The HA add-on logs failed attempts while retrying.
- Do not mark failed/disconnected publishes as sent; retry values during subsequent normal polls.
- On successful CONNACK, trigger full telemetry refresh in the polling thread and preserve upstream subscriptions/status behavior. Reject unsuccessful CONNACK without claiming Online. The HA add-on waits for its normal discovery attempt before permitting telemetry processing, then clears its cache in the polling thread; periodic discovery retries when enabled and MQTT is ready.
- Preserve existing broker credentials, TLS, topic configuration and upstream retained-command protection. Never change the command handler or send a generator command.
- Fail the build if exact patch anchors or retained-command protection are absent. This avoids silently building an incompatible patch when master evolves. Pin the reviewed SHA, review/update the patch, or explicitly build with patch disabled. No retry guarantee for incorrect credentials or permanent misconfiguration. Both publishers must patch successfully; other MQTT add-ons (e.g. genmqttin) are not modified. The image records the patched filenames in `/app/mqtt-patch-targets` and displays them on startup.

MQTT is still asynchronous, QoS/retain choices remain upstream/user-controlled and no claim of lossless delivery is made. A full refresh repopulates values after reconnect, including when normal periodic flush is disabled.

## Development / testing

With Python 3 and PyYAML, run `python -m unittest discover -s tests -p test_compose.py -v`. For source-level patch tests, download/checkout the inspected upstream revision into a separate directory and set `GENMON_TEST_SOURCE` to its `addon/genmqtt.py` path. Then run `python -m unittest discover -s tests -p test_mqtt_patch.py -v`. For the HA patch, set `GENMON_HA_TEST_SOURCE` to upstream `addon/genhomeassistant.py` and run `python -m unittest discover -s tests -p test_homeassistant_patch.py -v`. With Paho 1.6.1 installed, the HA suite also tests actual patched callbacks and real Paho against a loopback broker, with all generator/discovery I/O mocked. With Paho 1.6.1 installed, run `python -m unittest discover -s tests -p test_paho_reconnect.py -v`. No test requires production data or a generator.

## License and attribution

Wrapper code is GPL-2.0-only; see LICENSE. Genmon is maintained by jgyates and licensed GPL-2.0. Design decisions draw on m0ngr31's GPL-2.0 Docker wrapper; upstream sources are fetched at build time, not vendored. If distributing a built image, preserve upstream notices and provide corresponding source as required by the GPL; this deployment is for local builds.
