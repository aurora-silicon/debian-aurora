"""The image build turns units off by name, so services installed later start.

Runs scripts/image-presets on a small root with systemctl --root.
"""
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
BOOT = ROOT / 'packages/aurora-boot'


@unittest.skipUnless(shutil.which('systemctl'), 'needs systemctl')
class ImagePresetsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        self.units = self.root / 'usr/lib/systemd/system'
        self.units.mkdir(parents=True)
        for unit in ('cups.service', 'saned.service', 'ssh.service'):
            self.unit(unit)
        # As dracut ships its units: static to systemctl, but a preset links them.
        elsewhere = self.root / 'usr/lib/dracut'
        elsewhere.mkdir(parents=True)
        (elsewhere / 'dracut-x.service').write_text('[Service]\nExecStart=/bin/true\n')
        (self.units / 'dracut-x.service').symlink_to('../../dracut/dracut-x.service')
        shutil.copytree(BOOT / 'preset', self.root / 'usr/lib/systemd/system-preset',
                        ignore=shutil.ignore_patterns('user'))
        self.presets('start')
        self.systemctl('preset-all', '--preset-mode=full')
        self.presets('finish')

    def unit(self, name):
        (self.units / name).write_text('[Service]\nExecStart=/bin/true\n[Install]\nWantedBy=multi-user.target\n')

    def presets(self, action):
        subprocess.run([str(ROOT / 'scripts/image-presets'), action, str(self.root)], check=True,
                       env={**os.environ, 'AURORA_PRESET_TEST': '1'})

    def systemctl(self, *args):
        return subprocess.run(['systemctl', f'--root={self.root}', *args], capture_output=True, text=True)

    def state(self, unit):
        return self.systemctl('is-enabled', unit).stdout.strip()

    def test_build_applies_the_presets(self):
        self.assertEqual([self.state(unit) for unit in ('cups.service', 'saned.service', 'ssh.service')],
                         ['enabled', 'disabled', 'disabled'])

    def test_first_boot_changes_nothing(self):
        result = self.systemctl('preset-all', '--preset-mode=enable-only')
        self.assertNotRegex(result.stdout + result.stderr, r'(?m)^(Created symlink|Removed) ')
        self.assertEqual(self.state('saned.service'), 'disabled')

    def test_service_installed_later_is_on(self):
        self.unit('nginx.service')
        # deb-systemd-helper does this on a first installation.
        self.systemctl('preset', '--preset-mode=enable-only', 'nginx.service')
        self.assertEqual(self.state('nginx.service'), 'enabled')

    def test_no_preset_turns_units_off_by_wildcard(self):
        for path in self.root.rglob('*.preset'):
            self.assertNotIn('disable *', path.read_text().splitlines(), path.name)


if __name__ == '__main__':
    unittest.main()
