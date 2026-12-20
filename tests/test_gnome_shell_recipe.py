import json
from pathlib import Path
import subprocess
import unittest

from scripts import recipe as recipe_mod

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / 'packages' / 'gnome-shell'


class GnomeShellRecipeTests(unittest.TestCase):
    def test_recipe_and_patches(self):
        loaded = recipe_mod.load('gnome-shell', ROOT)
        self.assertEqual(loaded['source'], 'gnome-shell')
        self.assertEqual(loaded['kind'], 'rebuild')
        self.assertEqual(
            loaded['debian'],
            {'source': 'gnome-shell', 'version': '51.0-4', 'snapshot': '20261219T022952Z'},
        )
        self.assertEqual(loaded['alarm'], ['gnome-shell-aurora'])
        self.assertEqual(
            subprocess.run(['dpkg', '--compare-versions', loaded['version'], 'gt', '51.0-4+b1']).returncode,
            0,
            f"{loaded['version']} must sort above Debian testing binNMU 51.0-4+b1",
        )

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

    def test_packaging_skips_only_the_headless_shell_suite(self):
        packaging = (PKG / 'packaging.patch').read_text(encoding='utf-8')
        self.assertIn("favorite-apps=[ 'firefox.desktop'", packaging)
        self.assertIn('+++ b/debian/rules', packaging)
        added = [line[1:] for line in packaging.splitlines()
                 if line.startswith('+') and not line.startswith('+++')]
        # The unit suite keeps running (Debian's override_dh_auto_test still
        # honours nocheck); only upstream's whole-Shell suite is left out.
        self.assertIn('meson_test_options += --no-suite shell', added)
        self.assertFalse(any('override_dh_auto_test' in line for line in added))
        self.assertFalse(any('--no-suite unit' in line for line in added))


if __name__ == '__main__':
    unittest.main()
