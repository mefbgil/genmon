"""Image smoke test. Do not start Genmon, its loader, or a real broker."""
import compileall
import importlib
import os
from pathlib import Path
import subprocess
import sys
import unittest

root = Path("/app/genmon")
print("Upstream ref:", Path("/app/upstream-ref").read_text().strip(), flush=True)
print("Upstream SHA:", Path("/app/upstream-revision").read_text().strip(), flush=True)
print("MQTT patch:", Path("/app/mqtt-patch-enabled").read_text().strip(), flush=True)
print("MQTT patch targets:", ", ".join(Path("/app/mqtt-patch-targets").read_text().splitlines()), flush=True)
for path in [root / "genmon.py", root / "genserv.py", root / "genloader.py", root / "addon", root / "genmonlib"]:
    ok = (compileall.compile_dir(str(path), quiet=1) if path.is_dir()
          else compileall.compile_file(str(path), quiet=1))
    if not ok:
        raise SystemExit(f"Compilation failed: {path}")
for module in ("flask", "cheroot", "serial", "crcmod", "pyowm", "OpenSSL", "psutil", "paho.mqtt.client", "ldap3"):
    importlib.import_module(module)
subprocess.run([sys.executable, "-m", "pip", "check"], check=True)
loader = unittest.TestLoader()
test_dir = str(Path(__file__).parent)
suite = unittest.TestSuite()
if Path("/app/mqtt-patch-enabled").read_text().strip() == "1":
    suite.addTests(loader.discover(test_dir, pattern="test_mqtt_patch.py"))
    suite.addTests(loader.discover(test_dir, pattern="test_homeassistant_patch.py"))
suite.addTests(loader.discover(test_dir, pattern="test_paho_reconnect.py"))
result = unittest.TextTestRunner(verbosity=2).run(suite)
sys.exit(not result.wasSuccessful())
