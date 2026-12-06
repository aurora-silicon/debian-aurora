"""The AVD VA-API driver builds from Aurora's fork of libva-v4l2_request."""
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
FORK = 'https://github.com/aurora-silicon/libva-v4l2_request'


class LibvaPinTests(unittest.TestCase):
    def test_avd_vaapi_driver_builds_from_the_aurora_fork(self):
        # alarm-aurora#568: fixes merged in aurora-silicon/libva-v4l2_request
        # only reach users when the package builds from that fork.
        pin = json.loads((ROOT / 'sources.json').read_text())['libva-v4l2-request-avd']
        self.assertEqual(pin['repository'], FORK)
        self.assertTrue(pin['source_url'].startswith('https://codeload.github.com/aurora-silicon/libva-v4l2_request/'))
        recipe = json.loads((ROOT / 'packages/libva-v4l2-request/recipe.json').read_text())
        self.assertEqual(recipe['upstream'], {'pin': 'libva-v4l2-request-avd'})
        self.assertIn(f".g{pin['commit'][:7]}-", recipe['version'])
        for name in ('control', 'copyright'):
            text = (ROOT / 'packages/libva-v4l2-request/debian' / name).read_text()
            self.assertIn(FORK, text)
            self.assertNotIn('github.com/omacom/', text)


if __name__ == '__main__':
    unittest.main()
