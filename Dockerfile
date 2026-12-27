# Build locally from the canonical upstream source; no prebuilt Genmon image.
FROM python:3.11-slim-bookworm
ARG GENMON_REF=master
ARG GENMON_MQTT_PATCH=1
ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 TZ=America/New_York
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates tzdata git sudo tini build-essential libssl-dev libffi-dev \
    cargo swig cmake python3-dev python3-pip \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app/genmon
RUN git init && git remote add origin https://github.com/jgyates/genmon.git \
    && git fetch --depth=1 origin "$GENMON_REF" \
    && git checkout --detach FETCH_HEAD \
    && git rev-parse HEAD > /app/upstream-revision \
    && printf '%s\n' "$GENMON_REF" > /app/upstream-ref
COPY scripts/patch_mqtt.py scripts/patch_homeassistant.py /app/wrapper/
RUN case "$GENMON_MQTT_PATCH" in \
      1) python /app/wrapper/patch_mqtt.py /app/genmon/addon/genmqtt.py \
         && python /app/wrapper/patch_homeassistant.py /app/genmon/addon/genhomeassistant.py \
         && printf '%s\n' genmqtt.py genhomeassistant.py > /app/mqtt-patch-targets ;; \
      0) echo 'WARNING: native MQTT initial retry patches DISABLED' \
         && printf '%s\n' none > /app/mqtt-patch-targets ;; \
      *) echo 'GENMON_MQTT_PATCH must be 0 or 1' >&2; exit 1 ;; \
    esac \
    && printf '%s\n' "$GENMON_MQTT_PATCH" > /app/mqtt-patch-enabled
# TCP/ESP32 deployment: use upstream Python requirements directly, without
# running the Raspberry Pi hardware, cron or systemd setup on a Docker host.
RUN python -m venv /app/genmon/genenv \
    && /app/genmon/genenv/bin/pip install --no-cache-dir --upgrade setuptools \
    && /app/genmon/genenv/bin/pip install --no-cache-dir -r requirements.txt \
    && /app/genmon/genenv/bin/pip check \
    && mkdir -p /usr/lib/python3.11 \
    && touch /usr/lib/python3.11/EXTERNALLY-MANAGED \
    && chmod +x startgenmon.sh genmonmaint.sh
# Match the old image's defaults for *new* configuration files only.
RUN sed -i 's/^use_serial_tcp = False$/use_serial_tcp = True/; s/^serial_tcp_port = 8899$/serial_tcp_port = 6638/' conf/genmon.conf \
    && sed -i 's/^strlist_json = False$/strlist_json = True/; s/^flush_interval = 0$/flush_interval = 60/; s/^blacklist = Monitor,Run Time,Monitor Time,Generator Time,External Data$/blacklist = Run Time,Monitor Time,Generator Time,Platform Stats,Communication Stats/' conf/genmqtt.conf \
    && if ! grep -qi '^update_check[[:space:]]*=' conf/genmon.conf; then printf '\nupdate_check = false\n' >> conf/genmon.conf; fi
COPY scripts/start.sh scripts/core_health.py /app/wrapper/
COPY tests/ /app/wrapper/tests/
RUN chmod +x /app/wrapper/start.sh \
    && mkdir -p /etc/genmon /var/log/genmon \
    && apt-get purge -y git build-essential libssl-dev libffi-dev python3-dev cargo swig cmake \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*
ENV PATH="/app/genmon/genenv/bin:$PATH"
EXPOSE 443 8000 9083
LABEL org.opencontainers.image.title="Genmon local build wrapper" \
      org.opencontainers.image.source="https://github.com/mefbgil/genmon" \
      org.opencontainers.image.licenses="GPL-2.0-only"
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["/app/wrapper/start.sh"]
