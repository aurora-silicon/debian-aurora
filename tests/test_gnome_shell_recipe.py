"""Verify Debian gnome-shell 51.0 rebuild recipe carries upstream MR !4502 fixes."""
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
RECIPE_DIR = ROOT / 'packages/gnome-shell'
PATCHES = (
    '0001-userVerifier-Dont-let-a-superseded-begin-keep-calling-itself.patch',
    '0002-userVerifier-Dont-run-onMechanismsChanged-twice-at-once.patch',
)


class GnomeShellRecipeTests(unittest.TestCase):
    def test_recipe_rebuilds_gnome_shell_with_mr4502_patches(self):
        recipe = json.loads((RECIPE_DIR / 'recipe.json').read_text())
        self.assertEqual(recipe['source'], 'gnome-shell')
        self.assertEqual(recipe['kind'], 'rebuild')
        self.assertEqual(recipe['debian'], {'source': 'gnome-shell', 'version': '51.0-4'})
        self.assertIn('+b1+aurora', recipe['version'])
        self.assertFalse(recipe.get('cross', True))
        patch_dir = RECIPE_DIR / 'patches'
        self.assertEqual(sorted(p.name for p in patch_dir.glob('*.patch')), list(PATCHES))
        p1 = (patch_dir / PATCHES[0]).read_text()
        p2 = (patch_dir / PATCHES[1]).read_text()
        self.assertIn('const previousBegin = this._beginPromise;', p1)
        self.assertIn('async _waitForCurrentBegin()', p1)
        self.assertIn('this._updatingMechanisms = true;', p2)
        self.assertIn('this._updatingMechanisms = false;', p2)

    def test_packaging_skips_only_the_headless_shell_suite(self):
        packaging = (RECIPE_DIR / 'packaging.patch').read_text()
        added = [line[1:] for line in packaging.splitlines()
                 if line.startswith('+') and not line.startswith('+++')]
        self.assertEqual([line for line in added if line and not line.startswith('#')],
                         ['meson_test_options += --no-suite shell'])


if __name__ == '__main__':
    unittest.main()
