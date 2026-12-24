"""zram swap sized as on Fedora in aurora-system-fixes."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / 'packages' / 'aurora-system-fixes'
CONF = '/usr/lib/systemd/zram-generator.conf'


class ZramSwapTests(unittest.TestCase):
    def test_size_and_dependency(self):
        lines = (PKG / 'zram-generator.conf').read_text().splitlines()
        self.assertEqual([line for line in lines if line and not line.startswith('#')],
                         ['[zram0]', 'zram-size = min(ram, 8192)'])
        # Another zram tool the user already has satisfies the dependency.
        self.assertIn('\n systemd-zram-generator | zram-tools,\n', (PKG / 'debian/control').read_text())

    def test_administrator_config_wins(self):
        # A zram-generator.conf.d drop-in would override
        # /etc/systemd/zram-generator.conf, so divert the vendor file.
        rules = (PKG / 'debian/rules').read_text()
        self.assertIn('install -Dm644 zram-generator.conf $(SYSTEMD)/zram-generator.conf\n', rules)
        self.assertNotIn('zram-generator.conf.d', rules)
        for script, action in (('preinst', '--add'), ('postrm', '--remove')):
            text = (PKG / f'debian/aurora-system-fixes.{script}').read_text()
            self.assertIn(f'dpkg-divert --package aurora-system-fixes {action} --rename', text)
            self.assertIn(f'--divert {CONF}.distrib {CONF}', text)


if __name__ == '__main__':
    unittest.main()
