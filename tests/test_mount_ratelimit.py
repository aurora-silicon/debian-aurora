"""Verify systemd mount-monitor ratelimit burst drop-in in aurora-system-fixes."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / 'packages' / 'aurora-system-fixes'


class MountRatelimitTests(unittest.TestCase):
    def test_mount_ratelimit_dropin_and_rules(self):
        conf = (PKG / '90-aurora-mount-ratelimit.conf').read_text()
        self.assertIn('[Manager]', conf.splitlines())
        self.assertIn(
            'ManagerEnvironment=SYSTEMD_DEFAULT_MOUNT_RATE_LIMIT_BURST=50',
            conf.splitlines(),
        )
        rules = (PKG / 'debian' / 'rules').read_text()
        self.assertIn(
            'install -Dm644 90-aurora-mount-ratelimit.conf '
            '$(SYSTEMD)/system.conf.d/90-aurora-mount-ratelimit.conf',
            rules,
        )


if __name__ == '__main__':
    unittest.main()
