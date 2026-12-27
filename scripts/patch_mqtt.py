"""Small, fail-closed build patch for upstream genmqtt.py (GPL-2.0).

No configuration, broker credentials, topics or generator commands are changed.
The polling thread owns its cache; the network thread requests a refresh via
an event. A failed publish is not recorded as delivered.
"""
import ast
import sys
from pathlib import Path


def replace_once(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f"Unexpected upstream MQTT source; anchor not unique: {old!r}")
    return source.replace(old, new, 1)


def patch(source):
    # Older revisions must not acquire automatic reconnect without upstream's
    # retained-command protection. Pin a supported revision or disable patch.
    if "if message.retain:" not in source:
        raise ValueError("Upstream retained-command protection is missing")
    changes = [
        ("self.LastChange = {}\n", "self.LastChange = {}\n        self.Republish = threading.Event()\n"),
        ("    def MainPollingThread(self):\n\n        while True:\n            try:\n",
         "    def MainPollingThread(self):\n\n        while True:\n            try:\n"
         "                if self.Republish.is_set():\n"
         "                    self.Republish.clear()\n"
         "                    self.LastValues.clear()\n"
         "                    self.LastChange.clear()\n"),
        ("                self.LastValues[str(Path)] = Value\n"
         "                self.LastChange[str(Path)] = time.time()\n"
         "                if self.Callback != None:\n"
         "                    self.Callback(str(Path), Value)",
         "                if self.Callback is not None and self.Callback(str(Path), Value) is False:\n"
         "                    return\n"
         "                self.LastValues[str(Path)] = Value\n"
         "                self.LastChange[str(Path)] = time.time()"),
        ("self.MQTTclient.connect(self.MQTTAddress, self.MQTTPort, 60)",
         "self.MQTTclient.connect_async(self.MQTTAddress, self.MQTTPort, 60)"),
        ('            result = self.MQTTclient.publish(FullPath, value, retain=self.Retain)',
         '            if not self.MQTTclient.is_connected():\n'
         '                return False\n'
         '            result = self.MQTTclient.publish(FullPath, value, retain=self.Retain)'),
        ('                self.LogDebug("ERROR: MQTT publish failed in PublishCallback")\n\n'
         '        except Exception as e1:\n'
         '            self.LogErrorLine("Error in MyMQTT:PublishCallback: " + str(e1))',
         '                self.LogDebug("ERROR: MQTT publish failed in PublishCallback")\n'
         '                return False\n'
         '            return True\n\n'
         '        except Exception as e1:\n'
         '            self.LogErrorLine("Error in MyMQTT:PublishCallback: " + str(e1))\n'
         '            return False'),
        ('                    "Error connecting to MQTT server: return code: " + str(rc)\n'
         '                )\n            self.LogInfo(',
         '                    "Error connecting to MQTT server: return code: " + str(rc)\n'
         '                )\n                return\n            self.LogInfo('),
        ('            # Setup Last Will value\n',
         '            # Refresh all telemetry on every successful connection.\n'
         '            self.Push.Republish.set()\n'
         '            # Setup Last Will value\n'),
    ]
    for old, new in changes:
        source = replace_once(source, old, new)
    ast.parse(source)
    return source


if __name__ == "__main__":
    target = Path(sys.argv[1])
    target.write_text(patch(target.read_text(encoding="utf-8")), encoding="utf-8")
