"""Verify bounded systemd shutdown timeouts in aurora-system-fixes."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / 'packages' / 'aurora-system-fixes'


class ShutdownTimeoutsTests(unittest.TestCase):
    def test_shutdown_timeouts_dropins_and_rules(self):
        sys_conf = (PKG / '90-aurora-shutdown-timeouts.conf').read_text()
        user_conf = (PKG / '90-aurora-user-shutdown-timeouts.conf').read_text()
        self.assertIn('[Manager]', sys_conf.splitlines())
        self.assertIn('[Manager]', user_conf.splitlines())
        self.assertEqual(dict(re.findall(r'(?m)^(Default\w+Sec)=(\S+)$', sys_conf)), {
            'DefaultTimeoutStopSec': '15s',
            'DefaultTimeoutAbortSec': '10s',
        })
        # Device waits only bound boot; a short one fails slow disks and VMs.
        self.assertNotIn('DefaultDeviceTimeoutSec=', re.sub(r'(?m)^#.*$', '', sys_conf))
        self.assertEqual(dict(re.findall(r'(?m)^(Default\w+Sec)=(\S+)$', user_conf)), {
            'DefaultTimeoutStopSec': '10s',
            'DefaultTimeoutAbortSec': '5s',
        })
        rules = (PKG / 'debian' / 'rules').read_text()
        self.assertIn(
            'install -Dm644 90-aurora-shutdown-timeouts.conf '
            '$(SYSTEMD)/system.conf.d/90-aurora-shutdown-timeouts.conf',
            rules,
        )
        self.assertIn(
            'install -Dm644 90-aurora-user-shutdown-timeouts.conf '
            '$(SYSTEMD)/user.conf.d/90-aurora-shutdown-timeouts.conf',
            rules,
        )


if __name__ == '__main__':
    unittest.main()
