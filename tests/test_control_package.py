"""aurora-control is packaged from its pin and reaches every installation."""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import recipe  # noqa: E402


class ControlPackageTests(unittest.TestCase):
    def test_recipe_uses_the_pin(self):
        loaded = recipe.load('aurora-control', root=ROOT)
        pin = json.loads((ROOT / 'sources.json').read_text())['aurora-control']
        self.assertEqual(loaded['upstream']['pin'], 'aurora-control')
        self.assertEqual(loaded['version'].rsplit('-', 1)[0], pin['version'])
        debian = ROOT / 'packages/aurora-control/debian'
        self.assertIn('pkexec', (debian / 'control').read_text())
        rules = (debian / 'rules').read_text()
        self.assertIn('install-control', rules)
        self.assertIn('python3 -m unittest tests.test_control', rules)

    def test_system_fixes_pulls_it_in(self):
        control = (ROOT / 'packages/aurora-system-fixes/debian/control').read_text()
        self.assertIn('aurora-control', control)


if __name__ == '__main__':
    unittest.main()
