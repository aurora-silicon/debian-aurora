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

    def test_small_mac_generator_and_vm_defaults_share_conditions(self):
        files = ROOT / 'packages/aurora-platform/debian'
        unit = (files / 'aurora-zram-8gb.service').read_text().splitlines()
        self.assertIn('ConditionMemory=<=9G', unit)
        for root in ('/run', '/etc', '/usr/local/lib'):
            self.assertIn(f'ConditionPathExists=!{root}/systemd/zram-generator.conf', unit)
        generator = (files / 'zram-8gb.conf').read_text().splitlines()
        self.assertIn('zram-size = ram * 1.5', generator)
        self.assertIn('compression-algorithm = zstd', generator)
        vm = (files / 'zram-8gb-sysctl.conf').read_text().splitlines()
        self.assertEqual([line for line in vm if line and not line.startswith('#')],
                         ['vm.page-cluster = 0', 'vm.swappiness = 180', 'vm.watermark_boost_factor = 0'])
        self.assertIn('ExecStart=/usr/bin/install -Dm644 /usr/lib/aurora/zram-8gb-sysctl.conf '
                      '/run/sysctl.d/60-aurora-zram-8gb.conf', unit)
        self.assertIn('ExecStart=/usr/lib/systemd/systemd-sysctl --prefix=/vm/page-cluster '
                      '--prefix=/vm/swappiness --prefix=/vm/watermark_boost_factor', unit)
        self.assertIn('debian/aurora-firstboot/usr/lib/aurora/zram-8gb-sysctl.conf',
                      (files / 'rules').read_text())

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
