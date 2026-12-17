# SPDX-License-Identifier: MIT
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class AuroraBootPayloadPathsTests(unittest.TestCase):
    def test_aura_installs_under_aurora_boot_with_legacy_symlinks(self):
        rules = (ROOT / 'packages/aura/debian/rules').read_text()
        self.assertIn('install -Dm644 aura-stage2-release/aura.bin debian/aura/usr/lib/aurora-boot/aura.bin\n', rules)
        self.assertIn('ln -s ../aurora-boot/aura.bin debian/aura/usr/lib/asahi-boot/m1n1.bin\n', rules)
        self.assertIn('ln -s ../aurora-boot/aura.bin debian/aura/usr/lib/m1n1-neo/m1n1.bin\n', rules)

    def test_uboot_installs_under_aurora_boot_with_legacy_symlinks(self):
        rules = (ROOT / 'packages/uboot-aurora/debian/rules').read_text()
        self.assertIn('install -Dm644 build-aurora/u-boot-nodtb.bin '
                      'debian/uboot-aurora/usr/lib/aurora-boot/u-boot-nodtb.bin\n', rules)
        self.assertIn('ln -s ../aurora-boot/u-boot-nodtb.bin '
                      'debian/uboot-aurora/usr/lib/asahi-boot/u-boot-nodtb.bin\n', rules)
        self.assertIn('ln -s ../aurora-boot/u-boot-nodtb.bin '
                      'debian/uboot-aurora/usr/lib/asahi-boot-j700/u-boot-nodtb.bin\n', rules)


if __name__ == '__main__':
    unittest.main()
