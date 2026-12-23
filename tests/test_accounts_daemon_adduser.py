"""accounts-daemon must be able to write adduser's lock and state (debian-aurora#385)."""
from pathlib import Path
import unittest

PKG = Path(__file__).resolve().parents[1] / 'packages' / 'aurora-system-fixes'


class AccountsDaemonAdduserTests(unittest.TestCase):
    def test_service_may_write_an_existing_directory(self):
        dropin = (PKG / 'accounts-daemon-adduser.conf').read_text(encoding='utf-8')
        self.assertIn('\n[Service]\nReadWritePaths=-/var/lib/adduser\n', dropin)
        # The drop-in only takes a directory that exists when the service
        # starts, and adduser's package does not ship it.
        tmpfiles = (PKG / 'aurora-adduser.conf').read_text(encoding='utf-8')
        self.assertIn('\nd /var/lib/adduser 0755 root root -\n', tmpfiles)

    def test_both_are_installed(self):
        rules = (PKG / 'debian' / 'rules').read_text(encoding='utf-8')
        self.assertIn('install -Dm644 accounts-daemon-adduser.conf '
                      '$(SYSTEMD)/system/accounts-daemon.service.d/50-aurora-adduser.conf', rules)
        self.assertIn('install -Dm644 aurora-adduser.conf $(PKG)/usr/lib/tmpfiles.d/aurora-adduser.conf', rules)


if __name__ == '__main__':
    unittest.main()
