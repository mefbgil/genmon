"""Fail-closed MQTT retry/republish patch for upstream genhomeassistant.py.

Generator commands, discovery payloads, authentication and TLS are unchanged.
The polling thread owns its state cache. The network callback requests a fresh
snapshot after each successful CONNACK; it never mutates the cache directly.
"""
import ast
import sys
from pathlib import Path

from patch_mqtt import replace_once


def patch_homeassistant(source):
    # Auto-reconnect must never replay retained generator-control commands.
    # Require the reviewed upstream guard before enabling the patch.
    retained_guard = (
        '                if message.retain:\n'
        '                    if payload.strip():\n'
        '                        self.LogError(f"Ignoring retained command, clearing it: {topic} = {payload}")\n'
        '                        self.MQTTclient.publish(topic, payload="", retain=True)\n'
        '                    return\n'
    )
    if source.count(retained_guard) != 1:
        raise ValueError("Upstream Home Assistant retained-command protection changed or is missing")
    changes = [
        ("        self.LastValues = {}\n",
         "        self.LastValues = {}\n"
         "        self.MQTTReady = threading.Event()\n"
         "        self.Republish = threading.Event()\n"),
        ("        if self.Username and self.Password:\n",
         "        self.MQTTclient.reconnect_delay_set(min_delay=1, max_delay=120)\n"
         "        self.MQTTclient.on_connect_fail = self._on_connect_fail\n\n"
         "        if self.Username and self.Password:\n"),
        ("        self.MQTTclient.connect(self.MQTTAddress, self.MQTTPort, 60)\n",
         "        self.MQTTclient.connect_async(self.MQTTAddress, self.MQTTPort, 60)\n\n"
         "    def _on_connect_fail(self, client, userdata):\n"
         "        self.LogInfo(\"MQTT broker connection failed; retrying with backoff\")\n"),
        ('        """MQTT connection callback"""\n\n        if rc != 0:',
         '        """MQTT connection callback"""\n\n'
         '        self.MQTTReady.clear()\n'
         '        if rc != 0:'),
        ('        # Publish discovery messages (cleanup happens after publishing)\n'
         '        self._publish_discovery()\n',
         '        # Publish discovery messages (cleanup happens after publishing)\n'
         '        self._publish_discovery()\n'
         '        # Only the polling thread clears its cache, after discovery.\n'
         '        self.Republish.set()\n'
         '        self.MQTTReady.set()\n'),
        ('        self.LogInfo(f"Disconnected from MQTT broker, return code: {rc}")\n'
         '        self.EntitiesPublished = False\n',
         '        self.LogInfo(f"Disconnected from MQTT broker, return code: {rc}")\n'
         '        self.MQTTReady.clear()\n'
         '        self.EntitiesPublished = False\n'),
        ('                    # Process and publish states\n'
         '                    self._process_data(genmon_data)\n',
         '                    # Do not mutate telemetry/discovery state before MQTT is ready.\n'
         '                    if not self.MQTTReady.is_set() or not self.MQTTclient.is_connected():\n'
         '                        continue\n'
         '                    if self.Republish.is_set():\n'
         '                        self.Republish.clear()\n'
         '                        self.LastValues.clear()\n'
         '                    # Process and publish states\n'
         '                    self._process_data(genmon_data)\n'),
        ('                if self.EntitiesPublished:\n'
         '                    self.LogDebug("Republishing discovery messages (periodic)")',
         '                if self.MQTTReady.is_set() and self.MQTTclient.is_connected():\n'
         '                    self.LogDebug("Republishing discovery messages (periodic)")'),
        ('            self.LastValues[state_key] = value\n'
         '            state_topic = f"{self.BaseTopic}/{entity_type}/{entity_id}/state"\n'
         '            self.MQTTclient.publish(state_topic, value, retain=True)\n'
         '            return True',
         '            if not self.MQTTReady.is_set() or not self.MQTTclient.is_connected():\n'
         '                return False\n'
         '            state_topic = f"{self.BaseTopic}/{entity_type}/{entity_id}/state"\n'
         '            result = self.MQTTclient.publish(state_topic, value, retain=True)\n'
         '            if result.rc != mqtt.MQTT_ERR_SUCCESS:\n'
         '                self.LogDebug(f"MQTT state publish not accepted: {state_key}, rc={result.rc}")\n'
         '                return False\n'
         '            self.LastValues[state_key] = value\n'
         '            return True'),
    ]
    for old, new in changes:
        source = replace_once(source, old, new)
    ast.parse(source)
    return source


if __name__ == "__main__":
    target = Path(sys.argv[1])
    target.write_text(patch_homeassistant(target.read_text(encoding="utf-8")), encoding="utf-8")
