"""Checks for the patched GameMode rebuild recipe."""
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCH_NAME = '0001-do-not-limit-games-to-cores-with-l3.patch'


class GameModePackageTests(unittest.TestCase):
    def test_recipe_carries_signed_l3_core_detection_patch(self):
        directory = ROOT / 'packages' / 'gamemode'
        recipe = json.loads((directory / 'recipe.json').read_text())
        self.assertEqual(recipe['source'], 'gamemode')
        self.assertEqual(recipe['kind'], 'rebuild')
        self.assertTrue(recipe['version'].startswith(recipe['debian']['version'] + '+'))
        self.assertIn('+aurora', recipe['version'])
        patch = directory / 'patches' / PATCH_NAME
        text = patch.read_text()
        self.assertIn('daemon/gamemode-cpu.c', text)
        self.assertIn('all_have_l3', text)
        self.assertIn('Signed-off-by: ', text)


if __name__ == '__main__':
    unittest.main()
