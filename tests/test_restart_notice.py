"""A kernel update that replaces the running kernel's modules asks for a restart."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BOOT = ROOT / 'packages/aurora-boot'
HOOK = BOOT / 'debian/zzz-aurora-restart'


class RestartNoticeTests(unittest.TestCase):
    def run_hook(self, run, release=None, parameters='configure 7.3.0-37'):
        return subprocess.run(['sh', str(HOOK), release or os.uname().release, '/boot/vmlinuz'], capture_output=True,
                              text=True, check=True, env=dict(os.environ, AURORA_RUN_DIR=str(run), DEB_MAINT_PARAMS=parameters,
                                                              DPKG_MAINTSCRIPT_PACKAGE='linux-image-test'))

    def test_an_update_of_the_running_kernel_asks_for_a_restart(self):
        with tempfile.TemporaryDirectory() as run:
            for _ in range(2):
                self.assertIn('please restart this Mac', self.run_hook(run).stderr)
            self.assertTrue((Path(run) / 'reboot-required').exists())
            self.assertEqual((Path(run) / 'reboot-required.pkgs').read_text(), 'linux-image-test\n')

    def test_nothing_else_does(self):
        # Another kernel, a first installation, and an image build in a chroot.
        for release, parameters in (('0-other', 'configure 7.3.0-37'), (None, 'configure'), (None, 'configure '), (None, '')):
            with self.subTest(release=release, parameters=parameters), tempfile.TemporaryDirectory() as run:
                self.assertEqual(self.run_hook(run, release, parameters).stderr, '')
                self.assertEqual(list(Path(run).iterdir()), [])

    def test_the_package_ships_it_after_the_other_hooks(self):
        self.assertIn('debian/zzz-aurora-restart $(PKG)/etc/kernel/postinst.d/zzz-aurora-restart',
                      (BOOT / 'debian/rules').read_text())
        self.assertGreater('zzz-aurora-restart', 'zz-update-grub')


if __name__ == '__main__':
    unittest.main()
