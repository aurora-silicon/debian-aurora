"""aurora-kbd-light ships the dracut unlock backlight module and refreshes the initramfs."""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import recipe  # noqa: E402


class KbdLightPackageTests(unittest.TestCase):
    def test_aurora_kbd_light_ships_dracut_module_and_trigger(self):
        loaded = recipe.load('aurora-kbd-light', root=ROOT)
        self.assertEqual(loaded['kind'], 'upstream')
        self.assertEqual(loaded['upstream']['pin'], 'aurora-kbd-light')
        pins = json.loads((ROOT / 'sources.json').read_text())
        self.assertIn('aurora-kbd-light', pins)
        pkg = ROOT / 'packages/aurora-kbd-light/debian'
        rules = (pkg / 'rules').read_text()
        self.assertIn('install-core install-dracut', rules)
        triggers = (pkg / 'aurora-kbd-light.triggers').read_text().splitlines()
        self.assertIn('activate-noawait update-initramfs', triggers)


if __name__ == '__main__':
    unittest.main()
