# SPDX-License-Identifier: MIT
"""The generic image initrd leaves the PCIe eGPU DRM drivers and their firmware out."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
CONF = ROOT / 'packages/aurora-boot/dracut/90-aurora.conf'
EARLY_KMS = ROOT / 'packages/aurora-boot/dracut/91aurora-early-kms/module-setup.sh'

# The PCIe GPU drivers (an eGPU on Apple Silicon) in the shared kernel.
PCIE_GPU_DRIVERS = {'amdgpu', 'radeon', 'nouveau'}


def omitted():
    words = []
    for value in re.findall(r'^omit_drivers\+="([^"]*)"', CONF.read_text(), re.M):
        words += value.split()
    return set(words)


class InitrdSize(unittest.TestCase):
    def test_every_pcie_gpu_driver_the_kernel_builds_is_omitted(self):
        self.assertLessEqual(PCIE_GPU_DRIVERS, omitted())
        # The package build refuses a kernel that adds another one.
        required = (ROOT / 'packages/linux-aurora/debian/required-config').read_text().splitlines()
        for symbol in ('DRM_AST', 'DRM_NOVA', 'DRM_XE'):
            self.assertIn(f'# CONFIG_{symbol} is not set', required)

    def test_the_apple_display_chain_stays(self):
        early = EARLY_KMS.read_text()
        for module in omitted():
            self.assertNotIn(module, early)
        self.assertFalse({'appledrm', 'apple_drm', 'adpdrm', 'simpledrm'} & omitted())


if __name__ == '__main__':
    unittest.main()
