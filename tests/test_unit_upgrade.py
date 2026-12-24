"""aurora-boot's postinst turns services back on once, and only where the image had them off.

Runs the real script on a small root with systemctl --root. The parts that need a running
systemd (starts, policy-rc.d, the journal) are in tests/unit-upgrade-container.sh.
"""
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
BOOT = ROOT / 'packages/aurora-boot'
TARGETS = {'cups.socket': 'sockets', 'cups.path': 'multi-user', 'cups.service': 'multi-user',
           'cups-browsed.service': 'multi-user', 'avahi-daemon.socket': 'sockets',
           'avahi-daemon.service': 'multi-user', 'man-db.timer': 'timers', 'fwupd-refresh.timer': 'timers'}
# Since 20261018.17.
LATER = {'switcheroo-control.service': 'graphical', 'ModemManager.service': 'multi-user',
         'keyboard-setup.service': 'sysinit', 'console-setup.service': 'multi-user'}


@unittest.skipUnless(shutil.which('systemctl') and shutil.which('dpkg'), 'needs systemctl and dpkg')
class UnitUpgradeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        units = self.root / 'usr/lib/systemd/system'
        units.mkdir(parents=True)
        for unit, target in (TARGETS | LATER).items():
            kind = unit.rpartition('.')[2]
            body = {'service': '[Service]\nExecStart=/bin/true\n', 'socket': '[Socket]\nListenStream=/run/x\n',
                    'path': '[Path]\nPathExists=/x\n', 'timer': '[Timer]\nOnCalendar=daily\n'}[kind]
            (units / unit).write_text(f'[Unit]\nDescription=x\n{body}[Install]\nWantedBy={target}.target\n')
        presets = self.root / 'usr/lib/systemd/system-preset'
        shutil.copytree(BOOT / 'preset', presets, ignore=shutil.ignore_patterns('user'))
        self.marker = self.root / 'etc/systemd/system/ssh.service.d/10-aurora-host-keys.conf'
        self.marker.parent.mkdir(parents=True)
        self.marker.write_text('[Service]\n')

    def systemctl(self, *args):
        return subprocess.run(['systemctl', f'--root={self.root}', *args], capture_output=True, text=True)

    def upgrade(self, version='20261018.13', units=TARGETS):
        subprocess.run(['sh', str(BOOT / 'debian/aurora-boot.postinst'), 'configure', version], check=True,
                       env={**os.environ, 'DPKG_ROOT': str(self.root)}, capture_output=True, text=True)
        return {unit for unit in units if self.systemctl('is-enabled', unit).stdout.strip() == 'enabled'}

    def test_all_come_back_on_an_image(self):
        self.assertEqual(self.upgrade(), set(TARGETS))

    def test_masked_service_stays_off(self):
        self.systemctl('mask', 'cups.service')
        self.assertEqual(self.upgrade(), {'avahi-daemon.socket', 'avahi-daemon.service',
                                          'man-db.timer', 'fwupd-refresh.timer'})

    def test_partly_enabled_service_is_left_alone(self):
        self.systemctl('enable', 'avahi-daemon.service')
        self.assertNotIn('avahi-daemon.socket', self.upgrade())

    def test_administrators_preset_wins(self):
        preset = self.root / 'etc/systemd/system-preset/10-local.preset'
        preset.parent.mkdir(parents=True)
        preset.write_text('disable avahi-daemon.*\n')
        enabled = self.upgrade()
        self.assertFalse({unit for unit in enabled if 'avahi' in unit or 'browsed' in unit})
        self.assertIn('cups.service', enabled)

    def test_system_not_installed_from_an_image_is_left_alone(self):
        self.marker.unlink()
        self.assertEqual(self.upgrade(), set())

    def test_runs_once_and_not_on_a_new_installation(self):
        self.assertEqual(self.upgrade('20261018.14'), set())
        self.assertEqual(self.upgrade(''), set())

    def test_later_services_come_on_from_every_earlier_version(self):
        for version in ('20261018.13', '20261018.14'):
            with self.subTest(version=version):
                self.assertEqual(self.upgrade(version, LATER), set(LATER))

    def test_later_services_run_once_and_not_on_a_new_installation(self):
        self.assertEqual(self.upgrade('20261018.17', LATER), set())
        self.assertEqual(self.upgrade('', LATER), set())

    def test_masked_or_unwanted_later_service_stays_off(self):
        self.systemctl('mask', 'ModemManager.service')
        preset = self.root / 'etc/systemd/system-preset/10-local.preset'
        preset.parent.mkdir(parents=True)
        preset.write_text('disable switcheroo-control.service\n')
        self.assertEqual(self.upgrade('20261018.14', LATER), {'keyboard-setup.service', 'console-setup.service'})


if __name__ == '__main__':
    unittest.main()
