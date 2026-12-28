# SPDX-License-Identifier: MIT
"""The early-KMS initrd module list, the image build's initrd gate, and the kernel agree."""
from pathlib import Path
import re
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / 'packages/aurora-boot/dracut/91aurora-early-kms'
CONFIG = ROOT / 'packages/linux-aurora/debian/required-config'

# Kernel module file -> the Kconfig symbol that builds it (aurora-silicon/linux).
SYMBOLS = {
    'appledrm': 'DRM_APPLE',
    'mux-apple-display-crossbar': 'MUX_APPLE_DPXBAR',
    'i2c-pasemi-platform': 'I2C_APPLE',
    'tps6598x': 'TYPEC_TPS6598X',
    'sn201202x': 'TYPEC_SN201202X',
    'phy-apple-atc': 'PHY_APPLE_ATC',
    'phy-apple-t6040-usb2': 'PHY_APPLE_T6040_USB2',
    'atc-t6050-dp': 'PHY_APPLE_T6050_DP',
    'phy-apple-dptx': 'PHY_APPLE_DPTX',
}


def continued(text, start):
    """The words of a shell command from `start`, across backslash continuations."""
    words = []
    for line in text[text.index(start) + len(start):].splitlines():
        words += line.rstrip('\\').split()
        if not line.rstrip().endswith('\\'):
            return words
    return words


def instmods():
    return continued((MODULE / 'module-setup.sh').read_text(), "hostonly='' instmods")


def gated():
    text = (ROOT / 'scripts/build-image').read_text()
    words = continued(text, 'for module in ')
    return [word.rstrip(';') for word in words[:words.index('do')]]


class EarlyKmsModulesTests(unittest.TestCase):
    def test_t6050_dp_phy_and_sn201202x_are_in_the_initrd(self):
        for name in ('atc-t6050-dp', 'sn201202x', 'phy-apple-t6040-usb2', 'phy-apple-dptx'):
            self.assertIn(name, instmods())

    def test_build_image_fails_an_initrd_without_each_module(self):
        self.assertEqual(sorted(gated()), sorted(SYMBOLS))
        self.assertLessEqual(set(gated()), set(instmods()))

    def test_the_kernel_package_requires_every_gated_module(self):
        # A built-in driver has no .ko in the initrd: drop it from the gate.
        config = CONFIG.read_text()
        for name, symbol in SYMBOLS.items():
            with self.subTest(name):
                self.assertRegex(config, rf'(?m)^CONFIG_{symbol}=m$')

    def test_the_trigger_queues_dp_and_combo_phys_and_spmi_ahead(self):
        hook = (MODULE / 'aurora-early-kms.sh').read_text()
        for pattern in ('*Capple,*-dp-phy|', '*Capple,*-combo-phy|', '*Capple,*spmi|'):
            self.assertIn(pattern, hook)
        self.assertIn('--subsystem-match=spmi --subsystem-match=i2c --subsystem-match=typec', hook)

    @unittest.skipUnless(shutil.which('sh'), 'needs sh')
    def test_hooks_parse(self):
        for name in ('aurora-early-kms.sh', 'aurora-early-kms-wait.sh', 'module-setup.sh'):
            with self.subTest(name):
                subprocess.run(['sh', '-n', str(MODULE / name)], check=True)


if __name__ == '__main__':
    unittest.main()
