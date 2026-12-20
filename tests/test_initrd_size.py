# SPDX-License-Identifier: MIT
"""The generic image initrd leaves the PCIe eGPU DRM drivers and their firmware out."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
CONF = ROOT / 'packages/aurora-boot/dracut/90-aurora.conf'
CONFIG = ROOT / 'packages/linux-aurora/debian/config'
EARLY_KMS = ROOT / 'packages/aurora-boot/dracut/91aurora-early-kms/module-setup.sh'

# Kconfig symbol -> module of a PCIe GPU driver (an eGPU on Apple Silicon).
PCIE_GPU_DRIVERS = {
    'DRM_AMDGPU': 'amdgpu',
    'DRM_RADEON': 'radeon',
    'DRM_NOUVEAU': 'nouveau',
    'DRM_NOVA': 'nova_drm',
    'DRM_XE': 'xe',
    'DRM_I915': 'i915',
    'DRM_AST': 'ast',
}


def omitted():
    words = []
    for value in re.findall(r'^omit_drivers\+="([^"]*)"', CONF.read_text(), re.M):
        words += value.split()
    return set(words)


class InitrdSize(unittest.TestCase):
    def test_every_pcie_gpu_driver_the_kernel_builds_is_omitted(self):
        config = CONFIG.read_text()
        built = {module for symbol, module in PCIE_GPU_DRIVERS.items()
                 if re.search(rf'^CONFIG_{symbol}=[ym]$', config, re.M)}
        self.assertTrue(built, 'the kernel builds no PCIe GPU driver; update this test')
        self.assertLessEqual(built, omitted())

    def test_the_apple_display_chain_stays(self):
        early = EARLY_KMS.read_text()
        for module in omitted():
            self.assertNotIn(module, early)
        self.assertFalse({'appledrm', 'apple_drm', 'adpdrm', 'simpledrm'} & omitted())


if __name__ == '__main__':
    unittest.main()
