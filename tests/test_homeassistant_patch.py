"""Test actual upstream Home Assistant MQTT methods without any generator I/O."""
import ast
import json
import os
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from patch_homeassistant import patch_homeassistant

SOURCE = Path(os.environ.get("GENMON_HA_TEST_SOURCE", "/app/genmon/addon/genhomeassistant.py"))


def homeassistant_class(source):
    tree = ast.parse(source)
    cls = next(node for node in tree.body
               if isinstance(node, ast.ClassDef) and node.name == "MyHomeAssistant")
    namespace = {
        "MySupport": object,
        "ProgramDefaults": SimpleNamespace(LocalHost="localhost", ServerPort=9082,
                                           LogPath="/tmp", ConfPath="/tmp"),
        "mqtt": SimpleNamespace(Client=Mock(), MQTT_ERR_SUCCESS=0),
        "threading": threading, "time": SimpleNamespace(sleep=Mock()),
        "json": json, "os": os,
    }
    exec(compile(ast.Module(body=[cls], type_ignores=[]), "<upstream HA class>", "exec"), namespace)
    return namespace["MyHomeAssistant"], namespace


class TestHomeAssistantPatch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original = SOURCE.read_text()
        cls.patched = cls.original if "self.MQTTclient.connect_async(self.MQTTAddress" in cls.original else patch_homeassistant(cls.original)
        cls.HA, cls.namespace = homeassistant_class(cls.patched)

    def setUp(self):
        self.ha = self.HA.__new__(self.HA)
        self.ha.MQTTclient = Mock()
        self.ha.MQTTclient.is_connected.return_value = True
        self.ha.MQTTclient.publish.return_value.rc = 0
        self.ha.MQTTReady = threading.Event()
        self.ha.Republish = threading.Event()
        self.ha.LastValues = {}
        self.ha.MQTTAddress = "localhost"
        self.ha.MQTTPort = 1883
        self.ha.ClientID = "isolated-test"
        self.ha.Username = self.ha.Password = None
        self.ha.CertificateAuthorityPath = ""
        self.ha.BaseTopic = "isolated"
        self.ha.DiscoveryPrefix = "homeassistant"
        self.ha.DeviceId = "diagnostic"
        self.ha.ExistingEntities = {"sensor/a"}
        self.ha.PublishedEntities = {"sensor/b"}
        self.ha.CleanupComplete = True
        self.ha.DiscoverySubscribed = False
        self.ha.EntitiesPublished = False
        self.ha.UseNumeric = True
        self.ha.PollTime = 3
        self.ha.DiscoveryInterval = 300
        self.ha._publish_discovery = Mock()
        self.ha._send_command = Mock(return_value="{}")
        self.ha._process_data = Mock()
        self.ha._handle_button_press = Mock()
        self.ha._handle_update_install = Mock()
        for name in ("LogDebug", "LogInfo", "LogError", "LogErrorLine"):
            setattr(self.ha, name, Mock())

    def test_setup_uses_async_with_backoff(self):
        self.namespace["mqtt"].Client.reset_mock()
        self.namespace["mqtt"].Client.return_value = self.ha.MQTTclient
        self.ha._setup_mqtt()
        self.ha.MQTTclient.connect.assert_not_called()
        self.ha.MQTTclient.connect_async.assert_called_once_with("localhost", 1883, 60)
        self.ha.MQTTclient.reconnect_delay_set.assert_called_once_with(min_delay=1, max_delay=120)
        self.assertEqual(self.ha.MQTTclient.on_connect_fail, self.ha._on_connect_fail)
        self.ha._on_connect_fail(None, None)
        self.ha.LogInfo.assert_called_once()

    def test_connection_preserves_discovery_and_requests_refresh(self):
        self.ha.LastValues["sensor/a"] = "old"
        self.ha._publish_discovery.side_effect = lambda: self.assertFalse(self.ha.MQTTReady.is_set())
        self.ha._on_connect(None, None, {}, 0)
        self.ha._publish_discovery.assert_called_once()
        self.assertTrue(self.ha.Republish.is_set())
        self.assertTrue(self.ha.MQTTReady.is_set())
        self.assertEqual(self.ha.LastValues, {"sensor/a": "old"})
        self.ha.MQTTclient.publish.assert_called_once_with("isolated/status", payload="online", qos=1, retain=True)
        self.assertEqual(self.ha.MQTTclient.subscribe.call_count, 4)

    def test_rejected_connection_not_ready(self):
        self.ha._on_connect(None, None, {}, 5)
        self.assertFalse(self.ha.MQTTReady.is_set())
        self.assertFalse(self.ha.Republish.is_set())
        self.ha.MQTTclient.publish.assert_not_called()
        self.ha.MQTTclient.subscribe.assert_not_called()

    def test_disconnect_clears_ready(self):
        self.ha.MQTTReady.set()
        self.ha.EntitiesPublished = self.ha.DiscoverySubscribed = True
        self.ha._on_disconnect(None, None, 7)
        self.assertFalse(self.ha.MQTTReady.is_set())
        self.assertFalse(self.ha.EntitiesPublished)
        self.assertFalse(self.ha.DiscoverySubscribed)

    def test_polling_offline_does_not_process_telemetry(self):
        self.ha.WaitForExit = Mock(side_effect=[False, True])
        self.ha.LastValues["sensor/a"] = "old"
        self.ha._polling_thread()
        self.ha._process_data.assert_not_called()
        self.assertEqual(self.ha.LastValues, {"sensor/a": "old"})

    def test_reconnect_cache_reset_on_polling_thread(self):
        self.ha._on_connect(None, None, {}, 0)
        self.ha.LastValues["sensor/a"] = "old"
        self.ha.WaitForExit = Mock(side_effect=[False, True])
        self.ha._process_data.side_effect = lambda _: self.assertEqual(self.ha.LastValues, {})
        self.ha._polling_thread()
        self.ha._process_data.assert_called_once()
        self.assertFalse(self.ha.Republish.is_set())

    def test_failed_publish_not_cached_then_retry(self):
        self.ha.MQTTReady.set()
        self.ha.MQTTclient.publish.return_value.rc = 4
        self.assertFalse(self.ha._publish_state("sensor", "a", "1"))
        self.assertEqual(self.ha.LastValues, {})
        self.ha.MQTTclient.publish.return_value.rc = 0
        self.assertTrue(self.ha._publish_state("sensor", "a", "1"))
        self.assertFalse(self.ha._publish_state("sensor", "a", "1"))
        self.assertEqual(self.ha.MQTTclient.publish.call_count, 2)
        self.assertEqual(self.ha.LastValues, {"sensor/a": "1"})

    def test_publish_disconnected_not_cached(self):
        self.ha.MQTTReady.set()
        self.ha.MQTTclient.is_connected.return_value = False
        self.assertFalse(self.ha._publish_state("sensor", "a", "1"))
        self.ha.MQTTclient.publish.assert_not_called()
        self.assertEqual(self.ha.LastValues, {})

    def test_retained_controls_never_dispatched(self):
        for topic, payload in [("isolated/button/start/command", b"PRESS"),
                               ("isolated/update/genmon_software/command", b"INSTALL")]:
            self.ha._on_message(None, None, SimpleNamespace(topic=topic, payload=payload, retain=True))
        self.ha._handle_button_press.assert_not_called()
        self.ha._handle_update_install.assert_not_called()
        self.assertEqual(self.ha.MQTTclient.publish.call_count, 2)

    def test_periodic_discovery_retries_after_initial_failure(self):
        self.ha.MQTTReady.set()
        self.ha.EntitiesPublished = False
        self.ha.WaitForExit = Mock(side_effect=[False, True])
        self.ha._discovery_thread()
        self.ha._publish_discovery.assert_called_once()

    def test_periodic_discovery_skipped_offline(self):
        self.ha.WaitForExit = Mock(side_effect=[False, True])
        self.ha._discovery_thread()
        self.ha._publish_discovery.assert_not_called()

    def test_real_paho_homeassistant_callbacks_recover(self):
        # Run the patched add-on's actual callbacks with the actual Paho client
        # and a loopback-only fake broker. Generator and discovery I/O mocked.
        try:
            import paho.mqtt.client as real_mqtt
        except ImportError:
            self.skipTest("Paho not installed; image diagnostic runs this test")
        import socket
        from test_paho_reconnect import accept_mqtt

        failed = threading.Event()
        disconnected = threading.Event()
        original_mqtt = self.namespace["mqtt"]
        self.namespace["mqtt"] = real_mqtt
        original_disconnect = self.ha._on_disconnect
        def on_disconnect(*args):
            original_disconnect(*args)
            disconnected.set()
        self.ha._on_disconnect = on_disconnect
        self.ha.LogInfo.side_effect = lambda message: failed.set() if "failed; retrying" in message else None
        try:
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                self.ha.MQTTAddress, self.ha.MQTTPort = listener.getsockname()
                self.ha._setup_mqtt()
                client = self.ha.MQTTclient
                client.loop_start()
                try:
                    self.assertTrue(failed.wait(10), "startup failure not observed")
                    self.assertFalse(self.ha.MQTTReady.is_set())
                    listener.listen(1)
                    with accept_mqtt(listener):
                        self.assertTrue(self.ha.MQTTReady.wait(12), "initial retry failed")
                        self.assertTrue(self.ha.Republish.is_set())
                        self.ha.Republish.clear()
                    self.assertTrue(disconnected.wait(10), "disconnect not observed")
                    self.assertFalse(self.ha.MQTTReady.is_set())
                    with accept_mqtt(listener):
                        self.assertTrue(self.ha.MQTTReady.wait(12), "runtime reconnection failed")
                        self.assertTrue(self.ha.Republish.is_set())
                    self.assertEqual(self.ha._publish_discovery.call_count, 2)
                finally:
                    client.disconnect()
                    client.loop_stop()
        finally:
            self.namespace["mqtt"] = original_mqtt

    def test_patch_fails_closed_on_unknown_or_already_patched_source(self):
        for source in ("class MyHomeAssistant: pass", self.patched):
            with self.assertRaises(ValueError):
                patch_homeassistant(source)


if __name__ == "__main__":
    unittest.main()
