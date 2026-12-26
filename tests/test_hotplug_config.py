"""Verify the Debian kernel config keeps agreed hot-pluggable peripheral drivers."""
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
DEBIAN = ROOT / "packages/linux-aurora/debian"


class HotplugKernelConfigTests(unittest.TestCase):
    def test_hotplug_peripheral_gate_is_wired_and_passes(self):
        rules = (DEBIAN / "rules").read_text()
        self.assertIn("debian/hotplug.config", rules)
        self.assertIn("python3 debian/check-hotplug-config.py debian/hotplug.config $(O)/.config", rules)
        result = subprocess.run(
            [sys.executable, str(DEBIAN / "check-hotplug-config.py"),
             str(DEBIAN / "hotplug.config"), str(DEBIAN / "config")],
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
