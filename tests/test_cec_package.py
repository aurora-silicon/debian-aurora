"""aurora-cec packages HDMI-CEC control and is pulled in by aurora-boot."""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import recipe  # noqa: E402


class CecPackageTests(unittest.TestCase):
    def test_aurora_cec_recipe_and_debian_files(self):
        loaded = recipe.load('aurora-cec', root=ROOT)
        self.assertEqual(loaded['kind'], 'upstream')
        self.assertEqual(loaded['upstream']['pin'], 'aurora-cec')
        pins = json.loads((ROOT / 'sources.json').read_text())
        self.assertIn('aurora-cec', pins)
        pkg = ROOT / 'packages/aurora-cec/debian'
        control = (pkg / 'control').read_text()
        rules = (pkg / 'rules').read_text()
        preset = (pkg / '90-aurora-cec.preset').read_text()
        self.assertIn('v4l-utils', control)
        self.assertIn('install-cec', rules)
        self.assertIn('python3 -m unittest tests.test_cec', rules)
        self.assertIn('dh_installsystemd -paurora-cec --no-start aurora-cec-sleep.service', rules)
        self.assertEqual(preset.strip(), 'enable aurora-cec-sleep.service')
        series = (pkg / 'patches/series').read_text().splitlines()
        self.assertIn('0001-cec-mixed-adapters.patch', series)
        patch = (pkg / 'patches/0001-cec-mixed-adapters.patch').read_text()
        self.assertIn('test_mixed_apple_then_usb_selects_builtin', patch)

    def test_aurora_boot_depends_on_aurora_cec(self):
        loaded = recipe.load('aurora-boot', root=ROOT)
        self.assertGreaterEqual(tuple(int(x) for x in loaded['version'].split('.')), (20261018, 7))
        control = (ROOT / 'packages/aurora-boot/debian/control').read_text()
        self.assertIn('aurora-cec', control)


if __name__ == '__main__':
    unittest.main()
