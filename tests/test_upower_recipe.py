import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
UPOWER = ROOT / 'packages/upower'


class UpowerRecipeTests(unittest.TestCase):
    def test_recipe_bumps_past_libplist_4_build(self):
        recipe = json.loads((UPOWER / 'recipe.json').read_text())
        self.assertEqual(recipe['source'], 'upower')
        self.assertEqual(recipe['kind'], 'rebuild')
        self.assertEqual(
            recipe['debian'],
            {'source': 'upower', 'version': '1.91.6-1', 'snapshot': '20261219T022952Z'},
        )
        suffix = recipe['version'].removeprefix('1.91.6-1+aurora')
        self.assertNotEqual(suffix, recipe['version'])
        self.assertGreaterEqual(int(suffix), 1)

    def test_packaging_patch_disables_idevice_and_keeps_charge_limit_migration(self):
        patch = (UPOWER / 'packaging.patch').read_text()
        self.assertIn('--- a/debian/control\n+++ b/debian/control', patch)
        self.assertIn('-               libimobiledevice-dev (>= 0.9.7) [linux-any],', patch)
        self.assertIn('--- a/debian/rules\n+++ b/debian/rules', patch)
        self.assertIn('+\t\t-Didevice=disabled \\', patch)
        self.assertIn('+++ b/debian/aurora/upower-charge-limit-migrate', patch)
        self.assertIn('upower.service.wants/upower-charge-limit-migrate.service', patch)

    def test_patches_drop_upstreamed_1_91_6_kbd_backlight_commits(self):
        patches = sorted(p.name for p in (UPOWER / 'patches').glob('*.patch'))
        self.assertEqual(patches, [
            '0001-linux-Report-valid-macsmc-battery-time-estimates.patch',
            '0002-tests-cover-charge-based-macsmc-reporting-on-1.91.5.patch',
            '0006-rules-60-upower-battery-hwdb-match-batteries-without-dmi.patch',
            '0007-linux-battery-compute-health-capacity-from-charge-full-nominal.patch',
        ])


if __name__ == '__main__':
    unittest.main()
