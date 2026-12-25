"""Steam brings the udev rules that give the logged-in user the controllers."""
import json
from pathlib import Path
import re
import socket
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
STEAM = ROOT / 'packages/aurora-steam-native/debian'


class SteamControllerTests(unittest.TestCase):
    def test_steam_depends_on_the_rules(self):
        control = (STEAM / 'control').read_text()
        steam = control.split('\nPackage: steam\n', 1)[1]
        depends = re.search(r'(?m)^Depends:\n((?: .*\n)+)', steam)[1].replace(',', '').split()
        self.assertIn('steam-devices', depends)
        self.assertIn('kmod', depends)

    def test_the_rules_come_from_debian_main(self):
        self.assertIn('main', json.loads((ROOT / 'images/base.json').read_text())['components'])

    def test_install_loads_uinput_under_the_new_rules(self):
        with tempfile.TemporaryDirectory() as directory:
            tools = Path(directory)
            for name, status in (('modprobe', 1), ('udevadm', 1), ('systemd-detect-virt', '$CHROOT')):
                (tools / name).write_text(f'#!/bin/sh\necho "{name} $*"\nexit {status}\n')
                (tools / name).chmod(0o755)
            postinst = tools / 'postinst'
            postinst.write_text((STEAM / 'steam.postinst').read_text().replace('/run/udev/control', str(tools / 'control')))

            def run(action, chroot=1):
                return subprocess.run(['sh', str(postinst), action], check=True, text=True, stdout=subprocess.PIPE,
                                      env={'PATH': f'{tools}:/usr/bin:/bin', 'CHROOT': str(chroot)}).stdout.splitlines()
            # Without a running udevd, and in an image build, the host is left alone.
            self.assertEqual(run('configure'), [])
            with socket.socket(socket.AF_UNIX) as control:
                control.bind(str(tools / 'control'))
                self.assertEqual(run('configure', chroot=0), ['systemd-detect-virt -q --chroot'])
                self.assertEqual(run('abort-upgrade'), [])
                self.assertEqual(run('configure'), ['systemd-detect-virt -q --chroot', 'modprobe -q uinput',
                                                    'udevadm trigger --sysname-match=uinput'])


if __name__ == '__main__':
    unittest.main()
