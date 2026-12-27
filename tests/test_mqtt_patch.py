"""Exercise actual upstream methods with mocked dependencies; no I/O."""
import ast
import os
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from patch_mqtt import patch

DEFAULT_SOURCE = "/app/genmon/addon/genmqtt.py"
SOURCE = Path(os.environ.get("GENMON_TEST_SOURCE", DEFAULT_SOURCE))


def classes(source):
    tree = ast.parse(source)
    selected = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name in {"MyGenPush", "MyMQTT"}]
    namespace = {
        "MySupport": object, "MyCommon": object,
        "ProgramDefaults": SimpleNamespace(LocalHost="localhost", ServerPort=9082,
                                           LogPath="/tmp", ConfPath="/tmp"),
        "mqtt": SimpleNamespace(MQTT_ERR_SUCCESS=0),
        "threading": threading, "time": time,
    }
    exec(compile(ast.Module(body=selected, type_ignores=[]), "<upstream classes>", "exec"), namespace)
    return namespace["MyGenPush"], namespace["MyMQTT"]


class TestPatch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original = SOURCE.read_text()
        cls.patched = cls.original if ".connect_async(self.MQTTAddress" in cls.original else patch(cls.original)
        cls.Push, cls.MQTT = classes(cls.patched)

    def setUp(self):
        self.push = self.Push.__new__(self.Push)
        self.push.BlackList = None
        self.push.LastValues = {}
        self.push.LastChange = {}
        self.push.FlushInterval = float("inf")
        self.push.Republish = threading.Event()
        self.push.LogErrorLine = Mock()
        self.push.Callback = Mock(return_value=False)
        self.mqtt = self.MQTT.__new__(self.MQTT)
        self.mqtt.MQTTclient = Mock()
        self.mqtt.MQTTclient.publish.return_value.rc = 0
        self.mqtt.MQTTclient.is_connected.return_value = True
        self.mqtt.MQTTAddress = "localhost"
        self.mqtt.TopicRoot = None
        self.mqtt.debug = False
        self.mqtt.RemoveSpaces = False
        self.mqtt.Retain = False
        self.mqtt.LastWillTopic = "generator/client_status"
        self.mqtt.Push = self.push
        for name in ("LogDebug", "LogInfo", "LogError", "LogErrorLine"):
            setattr(self.mqtt, name, Mock())

    def test_initial_connection_is_async_and_loop_starts_after_push(self):
        tree = ast.parse(self.patched)
        cls = next(x for x in tree.body if isinstance(x, ast.ClassDef) and x.name == "MyMQTT")
        init = next(x for x in cls.body if isinstance(x, ast.FunctionDef) and x.name == "__init__")
        self.assertIn("self.MQTTclient.connect_async", ast.unparse(init))
        self.assertNotIn("self.MQTTclient.connect(", ast.unparse(init))
        self.assertLess(ast.unparse(init).index("self.Push ="), ast.unparse(init).index("self.MQTTclient.loop_start()"))

    def test_publish_failure_not_cached(self):
        self.push.CheckForChanges("generator/test", 7)
        self.assertEqual(self.push.LastValues, {})
        self.push.Callback.return_value = True
        self.push.CheckForChanges("generator/test", 7)
        self.assertEqual(self.push.LastValues, {"generator/test": 7})
        self.push.CheckForChanges("generator/test", 7)
        self.assertEqual(self.push.Callback.call_count, 2)

    def test_disconnected_publish_not_sent(self):
        self.mqtt.MQTTclient.is_connected.return_value = False
        self.assertFalse(self.mqtt.PublishCallback("generator/test", 1))
        self.mqtt.MQTTclient.publish.assert_not_called()

    def test_publish_return_code(self):
        self.assertTrue(self.mqtt.PublishCallback("generator/test", 1))
        self.mqtt.MQTTclient.publish.return_value.rc = 4
        self.assertFalse(self.mqtt.PublishCallback("generator/test", 1))

    def test_reconnect_refreshes_and_subscribes(self):
        self.mqtt.on_connect(None, None, {}, 0)
        self.assertTrue(self.push.Republish.is_set())
        self.mqtt.MQTTclient.subscribe.assert_called_once_with("generator/command")
        self.mqtt.MQTTclient.publish.assert_called_once_with("generator/client_status", payload="Online", retain=True)

    def test_rejected_connection_does_not_publish_online(self):
        self.mqtt.on_connect(None, None, {}, 5)
        self.assertFalse(self.push.Republish.is_set())
        self.mqtt.MQTTclient.subscribe.assert_not_called()
        self.mqtt.MQTTclient.publish.assert_not_called()

    def test_refresh_consumed_in_polling_thread(self):
        self.push.Republish.set()
        self.push.LastValues = {"generator/test": 1}
        self.push.LastChange = {"generator/test": 1}
        self.push.UseNumeric = self.push.UseNumericObject = False
        self.push.PollTime = 2
        self.push.SendCommand = Mock(side_effect=RuntimeError("stop test"))
        self.push.WaitForExit = Mock(return_value=True)
        self.push.MainPollingThread()
        self.assertFalse(self.push.Republish.is_set())
        self.assertEqual(self.push.LastValues, {})
        self.assertEqual(self.push.LastChange, {})

    def test_retained_command_not_sent_to_generator(self):
        self.push.SendCommand = Mock()
        message = SimpleNamespace(topic="generator/command", payload=b"start", retain=True)
        self.mqtt.on_message(None, None, message)
        self.push.SendCommand.assert_not_called()

    def test_unknown_source_fails_closed(self):
        with self.assertRaises(ValueError):
            patch("class MyMQTT: pass")
        with self.assertRaises(ValueError):
            patch(self.patched)


if __name__ == "__main__":
    unittest.main()
