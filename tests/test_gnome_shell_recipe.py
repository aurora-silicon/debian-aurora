import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / 'packages' / 'gnome-shell'


class GnomeShellRecipeTests(unittest.TestCase):
    def test_recipe_and_patches(self):
        recipe = json.loads((PKG / 'recipe.json').read_text(encoding='utf-8'))
        self.assertEqual(recipe['source'], 'gnome-shell')
        self.assertEqual(recipe['kind'], 'rebuild')
        self.assertEqual(recipe['debian'], {'source': 'gnome-shell', 'version': '51.0-3'})
        self.assertEqual(recipe['alarm'], ['gnome-shell-aurora'])

        patches = sorted(p.name for p in (PKG / 'patches').glob('*.patch'))
        self.assertEqual(
            patches,
            [
                '0001-brightnessManager-Keep-built-in-panel-at-system-brightness.patch',
                '0002-screenShield-Keep-greeter-login-dialog-visible-on-deactivate.patch',
                '0003-userVerifier-Dont-let-a-superseded-begin-keep-calling-itself.patch',
                '0004-userVerifier-Dont-run-onMechanismsChanged-twice-at-once.patch',
                '0005-screencastService-Add-V4L2-H.264-hardware-encoder-pi.patch',
                '0006-status-Leave-capture-icons-to-the-kernel-s-indicator.patch',
            ],
        )

        privacy = (PKG / 'patches' / patches[-1]).read_text(encoding='utf-8')
        self.assertIn('capture_privacy_indicator', privacy)
        self.assertIn('js/misc/capturePrivacy.js', privacy)
        self.assertIn('src/shell-camera-monitor.c', privacy)


if __name__ == '__main__':
    unittest.main()
