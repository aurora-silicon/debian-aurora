"""Verify steam-devices dependency and immediate uinput rule activation for steam."""
from email.parser import Parser
import json
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / 'packages' / 'aurora-steam-native'


class SteamDevicesTests(unittest.TestCase):
    def test_steam_depends_on_steam_devices_with_compatible_version(self):
        control = (PKG / 'debian' / 'control').read_text()
        packages = [Parser().parsestr(p) for p in control.split('\n\n')]
        steam = next(p for p in packages if p['Package'] == 'steam')
        depends = [dep.strip() for dep in steam['Depends'].split(',')]
        self.assertIn('steam-devices', depends)

        recipe = json.loads((PKG / 'recipe.json').read_text())
        self.assertTrue(recipe['version'].startswith('1:'))
        if shutil.which('dpkg'):
            res = subprocess.run(
                ['dpkg', '--compare-versions', recipe['version'], 'ge', '1.0.0.51-1~'],
                check=False,
            )
            self.assertEqual(res.returncode, 0)

    def test_steam_postinst_activates_uinput_under_udev_rules(self):
        postinst_path = PKG / 'debian' / 'steam.postinst'
        subprocess.run(['sh', '-n', str(postinst_path)], check=True)
        postinst = postinst_path.read_text()
        self.assertIn('#DEBHELPER#', postinst)
        self.assertIn('[ -z "${DPKG_ROOT:-}" ]', postinst)
        self.assertIn('[ -S /run/udev/control ]', postinst)
        self.assertIn('systemd-detect-virt -q --chroot', postinst)
        self.assertLess(
            postinst.index('udevadm control --reload'),
            postinst.index('modprobe -q uinput'),
        )
        self.assertLess(
            postinst.index('modprobe -q uinput'),
            postinst.index('udevadm trigger --sysname-match=uinput'),
        )

        rules = (PKG / 'debian' / 'rules').read_text()
        self.assertIn('sh -n debian/steam.postinst', rules)


if __name__ == '__main__':
    unittest.main()
