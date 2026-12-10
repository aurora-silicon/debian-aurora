"""firefox 162.0 rebuild recipe and per-recipe Debian snapshot validation."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import recipe  # noqa: E402


class FirefoxRecipeTests(unittest.TestCase):
    def test_firefox_recipe_and_patches(self):
        loaded = recipe.load('firefox', root=ROOT)
        self.assertEqual(loaded['kind'], 'rebuild')
        self.assertEqual(loaded['version'], '162.0-1+aurora1')
        self.assertEqual(loaded['debian']['source'], 'firefox')
        self.assertEqual(loaded['debian']['version'], '162.0-1')
        self.assertEqual(loaded['debian']['suite'], 'unstable')
        self.assertRegex(loaded['debian']['snapshot'], r'^[0-9]{8}T[0-9]{6}Z$')
        pkg = ROOT / 'packages/firefox'
        packaging = (pkg / 'packaging.patch').read_text()
        self.assertIn('--disable-debug-symbols', packaging)
        self.assertIn('bullseye bookworm trixie unknown', packaging)
        self.assertIn('-               libnss3-dev (>= 2:3.134~),', packaging)
        patches = sorted(p.name for p in (pkg / 'patches').glob('*.patch'))
        self.assertEqual(patches, [
            '0001-Bug-2080696-Allow-V4L2-stateless-decoders-in-the-RDD-sandbox.patch',
            '0002-Allow-sysinfo-in-the-RDD-sandbox-for-Mesa-s-zink-driver.patch',
        ])

    def test_invalid_debian_snapshot_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = root / 'packages/firefox'
            pkg.mkdir(parents=True)
            data = {
                'source': 'firefox',
                'version': '162.0-1+aurora1',
                'kind': 'rebuild',
                'debian': {
                    'source': 'firefox',
                    'version': '162.0-1',
                    'suite': 'unstable',
                    'snapshot': '2026-12-09',
                },
                'changes': 'Test invalid snapshot format.',
            }
            (pkg / 'recipe.json').write_text(json.dumps(data))
            with self.assertRaises(recipe.RecipeError):
                recipe.load('firefox', root=root)


if __name__ == '__main__':
    unittest.main()
