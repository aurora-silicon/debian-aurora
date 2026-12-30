"""Verify powerdevil 4:6.7.4-2 rebuild recipe carries the external DRM connector backlight fix."""
import hashlib
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
RECIPE_DIR = ROOT / 'packages/powerdevil'
PATCH_NAME = '0001-external-drm-connector-backlight.patch'
PATCH_SHA256 = 'c67dae35acc67cbf16399af08876a8100e96346ecf6ed23c71e1c345d7fc4e66'


class PowerdevilRecipeTests(unittest.TestCase):
    def test_recipe_carries_external_drm_connector_backlight_patch(self):
        recipe = json.loads((RECIPE_DIR / 'recipe.json').read_text())
        self.assertEqual(recipe['source'], 'powerdevil')
        self.assertEqual(recipe['kind'], 'rebuild')
        self.assertEqual(recipe['debian'], {'source': 'powerdevil', 'version': '4:6.7.4-2'})
        suffix = recipe['version'].removeprefix('4:6.7.4-2+aurora')
        self.assertNotEqual(suffix, recipe['version'])
        self.assertGreaterEqual(int(suffix), 1)
        self.assertEqual(recipe.get('alarm'), ['powerdevil'])

        patch_dir = RECIPE_DIR / 'patches'
        self.assertEqual(sorted(p.name for p in patch_dir.glob('*.patch')), [PATCH_NAME])

        patch_path = patch_dir / PATCH_NAME
        self.assertEqual(hashlib.sha256(patch_path.read_bytes()).hexdigest(), PATCH_SHA256)
        patch_text = patch_path.read_text()
        self.assertIn('+++ b/daemon/controllers/backlightsysfs_linux.cpp', patch_text)
        self.assertIn('+++ b/daemon/controllers/backlightsysfs_linux.h', patch_text)
        self.assertIn('+++ b/autotests/backlightexternaltest.cpp', patch_text)
        self.assertIn('O_WRONLY | O_TRUNC | O_NOFOLLOW | O_CLOEXEC', patch_text)
        self.assertIn('isExternalConnectorBacklight', patch_text)
        self.assertIn('if (BUILD_TESTING AND CMAKE_SYSTEM_NAME STREQUAL Linux)', patch_text)


if __name__ == '__main__':
    unittest.main()
