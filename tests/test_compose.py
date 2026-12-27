"""Static contract checks; no Docker or external service access."""
from pathlib import Path
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]


class TestCompose(unittest.TestCase):
    def test_diagnostics_isolated(self):
        doc = yaml.safe_load((ROOT / "compose.yaml").read_text())
        service = doc["services"]["genmon-diagnostic"]
        self.assertEqual(service["network_mode"], "none")
        self.assertEqual(service["restart"], "no")
        self.assertNotIn("ports", service)
        self.assertNotIn("volumes", service)
        self.assertNotIn("volumes", doc)
        self.assertNotIn("container_name", service)
        self.assertEqual(service["command"][-1], "/app/wrapper/tests/diagnostic.py")
        self.assertEqual(service["image"], "genmon:diagnostic")

    def test_production_contract(self):
        doc = yaml.safe_load((ROOT / "compose.production.yaml").read_text())
        s = doc["services"]["genmon"]
        self.assertEqual(s["container_name"], "genmon")
        self.assertEqual(s["hostname"], "genmon")
        self.assertEqual(s["image"], "genmon:local")
        self.assertEqual(s["network_mode"], "bridge")
        self.assertEqual(s["environment"], {"PUID": "1024", "PGID": "100", "TZ": "America/New_York"})
        self.assertEqual(s["ports"], ["38443:443", "38000:8000", "39083:9083"])
        self.assertEqual(s["restart"], "unless-stopped")
        self.assertEqual(s["pull_policy"], "build")
        self.assertTrue(s["build"]["no_cache"])
        self.assertEqual(s["build"]["args"]["GENMON_REF"], "${GENMON_REF:-master}")
        self.assertEqual([(v["source"], v["target"], v["volume"]["subpath"]) for v in s["volumes"]],
                         [("nas_docker", "/var/log", "genmon/log"),
                          ("nas_docker", "/etc/genmon", "genmon/genmon")])
        opts = doc["volumes"]["nas_docker"]["driver_opts"]
        self.assertEqual(opts["device"], ":/volume1/docker")
        self.assertIn("GENMON_NFS_HOST", opts["o"])
        self.assertTrue(opts["o"].endswith("nfsvers=4.1,rw,hard,noatime,rsize=1048576,wsize=1048576,timeo=600,retrans=2,proto=tcp"))


if __name__ == "__main__":
    unittest.main()
