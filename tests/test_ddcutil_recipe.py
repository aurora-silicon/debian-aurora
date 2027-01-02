"""Verify ddcutil 3.0.2 rebuild recipe carries the Apple Silicon SMBus and DP ddc symlink fixes."""
import hashlib
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
RECIPE_DIR = ROOT / 'packages/ddcutil'
PATCHES = (
    '0001-ignore-pasemi-smbus.patch',
    '0002-dp-ddc-symlink-busno.patch',
)
DP_PATCH_SHA256 = 'e89b0631101455a46ed3c51d52bb36ae9a35df01a27ebf14c4cf2ee5874a2715'


class DdcutilRecipeTests(unittest.TestCase):
    def test_recipe_carries_pasemi_smbus_and_dp_ddc_symlink_patches(self):
        recipe = json.loads((RECIPE_DIR / 'recipe.json').read_text())
        self.assertEqual(recipe['source'], 'ddcutil')
        self.assertEqual(recipe['kind'], 'rebuild')
        self.assertEqual(recipe['debian'], {'source': 'ddcutil', 'version': '3.0.2-2'})
        suffix = recipe['version'].removeprefix('3.0.2-2+aurora')
        self.assertNotEqual(suffix, recipe['version'])
        self.assertGreaterEqual(int(suffix), 2)

        patch_dir = RECIPE_DIR / 'patches'
        self.assertEqual(sorted(p.name for p in patch_dir.glob('*.patch')), list(PATCHES))

        p1 = (patch_dir / PATCHES[0]).read_text()
        self.assertIn('"PA Semi SMBus"', p1)

        p2_path = patch_dir / PATCHES[1]
        self.assertEqual(hashlib.sha256(p2_path.read_bytes()).hexdigest(), DP_PATCH_SHA256)
        p2 = p2_path.read_text()
        self.assertIn('--- a/src/sysfs/sysfs_simple.c\n+++ b/src/sysfs/sysfs_simple.c', p2)
        self.assertIn('+               if (cbn->i2c_busno < 0 && !has_drm_dp_aux_dir)', p2)
        self.assertIn('+                  cbn->i2c_busno = cbn->base_busno;', p2)


if __name__ == '__main__':
    unittest.main()
