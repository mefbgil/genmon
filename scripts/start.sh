#!/bin/sh
set -eu
PY=/app/genmon/genenv/bin/python
LOADER=/app/genmon/genloader.py
CONF=/etc/genmon

# This wrapper is for an existing installation. Refuse to initialize an empty
# mount or use a template pointing at an unintended generator.
for f in genmon.conf genloader.conf; do
    if [ ! -s "$CONF/$f" ]; then
        echo "Missing $CONF/$f; verify the persistent configuration mount." >&2
        exit 1
    fi
done
# The previous image ran as root; PUID/PGID were not implemented. Do not
# recursively chown NFS data or change the effective runtime identity here.
echo "Genmon upstream revision: $(cat /app/upstream-revision)"
echo "Native MQTT retry patch: $(cat /app/mqtt-patch-enabled)"
echo "Native MQTT patch targets: $(paste -sd, /app/mqtt-patch-targets)"
stop() {
    trap '' TERM INT
    "$PY" "$LOADER" -x -c "$CONF" || true
    exit 0
}
trap stop TERM INT
"$PY" "$LOADER" -s -c "$CONF" &
loader_pid=$!
wait "$loader_pid"
# Unlike tail-only startup, a missing core process causes Docker to restart.
# Allow the launcher time to finish bringing up the monitor and web service.
attempt=0
until "$PY" /app/wrapper/core_health.py; do
    attempt=$((attempt + 1))
    if [ "$attempt" -ge 15 ]; then
        echo "Genmon core startup failed; check persistent Genmon logs." >&2
        "$PY" "$LOADER" -x -c "$CONF" || true
        exit 1
    fi
    sleep 2 & wait $!
done
echo "Genmon monitor and web processes are running."
while :; do
    sleep 15 & wait $!
    if ! "$PY" /app/wrapper/core_health.py; then
        echo "Genmon core process exited; restarting via Docker policy." >&2
        "$PY" "$LOADER" -x -c "$CONF" || true
        exit 1
    fi
done
