"""Check the optional encrypted swap package and its boot policy."""
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / 'packages/aurora-memory-pager'


class MemoryPagerTests(unittest.TestCase):
    def test_source_and_dependencies(self):
        recipe = json.loads((PACKAGE / 'recipe.json').read_text())
        key = recipe['upstream']['pin']
        pin = json.loads((ROOT / 'sources.json').read_text())[key]
        self.assertEqual(key, 'aurora-memory-pager')
        self.assertEqual(pin['repository'], 'https://github.com/aurora-silicon/aurora-platform')
        self.assertEqual(recipe['version'].split('-')[0], pin['version'])
        control = (PACKAGE / 'debian/control').read_text()
        self.assertIn('Architecture: arm64', control)
        for dependency in ('cryptsetup-bin', 'btrfs-progs', 'kmod', 'systemd', '${shlibs:Depends}'):
            self.assertIn(dependency, control)
        self.assertNotIn(key, (ROOT / 'packages/aurora-boot/debian/control').read_text())

    def test_cross_build_runs_tests_with_native_flags(self):
        rules = (PACKAGE / 'debian/rules').read_text()
        check = rules.split('override_dh_auto_test:', 1)[1].split('endif', 1)[0]
        self.assertIn('CC=$(DEB_BUILD_GNU_TYPE)-gcc', check)
        for flag in ('CPPFLAGS', 'CFLAGS', 'LDFLAGS'):
            self.assertIn(f'{flag}="$({flag}_FOR_BUILD)"', check)

    def test_enable_only_on_boot(self):
        rules = (PACKAGE / 'debian/rules').read_text()
        self.assertIn('install-memory-pager', rules)
        self.assertIn('dh_installsystemd --no-start --no-stop-on-upgrade aurora-pagerd.service', rules)
        self.assertIn('encrypt_unencrypted = require', rules)
        self.assertIn('zram-size = 0', rules)
        self.assertIn('modprobe@apple_wkdm.service', rules)
