"""2 MiB contpte mTHP tmpfiles drop-in in aurora-system-fixes."""
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / 'packages/aurora-system-fixes'


class Mthp2mTmpfilesTests(unittest.TestCase):
    def test_mthp_2m_tmpfiles_dropin(self):
        # 16 KiB Apple Silicon kernels: demote 32 MiB PMD THP to madvise,
        # enable 2 MiB contpte mTHP unconditionally, and cap khugepaged
        # empty-PTE collapse at 256 without touching global THP or 64 KiB mTHP.
        recipe = json.loads((PKG / 'recipe.json').read_text())
        self.assertGreaterEqual(
            tuple(int(part) for part in recipe['version'].split('.')),
            (1, 19),
        )
        lines = [
            line for line in (PKG / '99-aurora-mthp-2m.conf').read_text().splitlines()
            if line and not line.startswith('#')
        ]
        self.assertEqual(lines, [
            'w- /sys/kernel/mm/transparent_hugepage/hugepages-32768kB/enabled - - - - madvise',
            'w- /sys/kernel/mm/transparent_hugepage/hugepages-2048kB/enabled - - - - always',
            'w- /sys/kernel/mm/transparent_hugepage/khugepaged/max_ptes_none - - - - 256',
        ])
        rules = (PKG / 'debian/rules').read_text()
        self.assertIn(
            'install -Dm644 99-aurora-mthp-2m.conf $(PKG)/usr/lib/tmpfiles.d/99-aurora-mthp-2m.conf',
            rules,
        )


if __name__ == '__main__':
    unittest.main()
