"""Verify render-only Apple GPU udev rule in aurora-system-fixes."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / 'packages' / 'aurora-system-fixes'


class GpuRenderOnlyUdevTests(unittest.TestCase):
    def test_mutter_leaves_the_render_only_gpu_card_alone(self):
        rules = [
            line for line in (PKG / '62-aurora-gpu-render-only.rules').read_text().splitlines()
            if line and not line.startswith('#')
        ]
        self.assertEqual(rules, [
            'SUBSYSTEM=="drm", KERNEL=="card[0-9]*", '
            'DRIVERS=="aurora|aurora-g15|aurora-g16|aurora-g18|drm_aurora", '
            'TAG+="mutter-device-ignore"',
        ])
        debian_rules = (PKG / 'debian' / 'rules').read_text()
        self.assertIn(
            'install -Dm644 62-aurora-gpu-render-only.rules $(UDEV)/rules.d/62-aurora-gpu-render-only.rules',
            debian_rules,
        )


if __name__ == '__main__':
    unittest.main()
