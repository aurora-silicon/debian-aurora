"""aurora-diag (with aurora-help) is packaged from its pin and reaches every installation."""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import recipe  # noqa: E402


class DiagPackageTests(unittest.TestCase):
    def test_recipe_uses_the_pin(self):
        loaded = recipe.load('aurora-diag', root=ROOT)
        pin = json.loads((ROOT / 'sources.json').read_text())['aurora-diag']
        self.assertEqual(loaded['upstream']['pin'], 'aurora-diag')
        self.assertEqual(loaded['version'].rsplit('-', 1)[0], pin['version'])
        self.assertEqual(pin['archive_root'], 'aurora-diag-' + pin['commit'])
        debian = ROOT / 'packages/aurora-diag/debian'
        control = (debian / 'control').read_text()
        self.assertIn('Depends: python3', control)
        self.assertNotIn('Recommends:', control)
        self.assertIn('aurora-help', control)
        rules = (debian / 'rules').read_text()
        self.assertIn('$(MAKE) check PYTHON=python3', rules)
        self.assertIn('$(MAKE) install DESTDIR=$(CURDIR)/debian/aurora-diag PREFIX=/usr', rules)

    def test_system_fixes_pulls_it_in(self):
        control = (ROOT / 'packages/aurora-system-fixes/debian/control').read_text()
        self.assertIn('aurora-diag', control)


if __name__ == '__main__':
    unittest.main()
