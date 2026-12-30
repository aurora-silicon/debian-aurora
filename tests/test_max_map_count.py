"""Verify vm.max_map_count sysctl drop-in in aurora-system-fixes."""
import json
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / 'packages' / 'aurora-system-fixes'


class MaxMapCountTests(unittest.TestCase):
    def test_sysctl_dropin_and_rules(self):
        recipe = json.loads((PKG / 'recipe.json').read_text())
        self.assertGreaterEqual(
            tuple(int(part) for part in recipe['version'].split('.')),
            (1, 39),
        )
        lines = [
            line for line in (PKG / '90-aurora-max-map-count.conf').read_text().splitlines()
            if line and not line.startswith('#')
        ]
        self.assertEqual(lines, ['vm.max_map_count = 1048576'])
        rules = (PKG / 'debian' / 'rules').read_text()
        self.assertIn(
            "grep -qx 'vm.max_map_count = 1048576' 90-aurora-max-map-count.conf",
            rules,
        )
        self.assertIn(
            'install -Dm644 90-aurora-max-map-count.conf '
            '$(PKG)/usr/lib/sysctl.d/90-aurora-max-map-count.conf',
            rules,
        )

    def test_postinst_applies_max_map_count_safely(self):
        postinst_path = PKG / 'debian' / 'aurora-system-fixes.postinst'
        subprocess.run(['sh', '-n', str(postinst_path)], check=True)
        postinst = postinst_path.read_text()
        after_debhelper = postinst.split('#DEBHELPER#', 1)[1]
        self.assertIn('/usr/lib/systemd/systemd-sysctl --prefix=vm.max_map_count', after_debhelper)


if __name__ == '__main__':
    unittest.main()
