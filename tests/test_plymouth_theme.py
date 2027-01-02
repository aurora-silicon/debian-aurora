"""Packaging and theme-asset checks for plymouth-theme-aurora."""
from pathlib import Path
import re
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / 'packages/plymouth-theme-aurora'


class PlymouthThemeAuroraTests(unittest.TestCase):
    def test_geometry_and_prompt_asset_suite_passes(self):
        result = subprocess.run(
            [sys.executable, str(PKG / 'test_geometry.py'), str(PKG)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_debian_rules_installs_all_theme_pngs(self):
        rules = (PKG / 'debian/rules').read_text(encoding='utf-8')
        expected_pngs = sorted(p.name for p in PKG.glob('aurora-*.png'))
        self.assertIn('aurora-entry-1x.png', expected_pngs)
        self.assertIn('aurora-entry-2x.png', expected_pngs)
        self.assertIn('aurora-lock-1x.png', expected_pngs)
        self.assertIn('aurora-lock-2x.png', expected_pngs)
        self.assertIn('aurora-bullet-1x.png', expected_pngs)
        self.assertIn('aurora-bullet-2x.png', expected_pngs)
        for name in expected_pngs:
            self.assertRegex(
                rules,
                rf'install\s+-Dm644\s+{re.escape(name)}\s+\$\(THEME\)/{re.escape(name)}',
                f'debian/rules must install {name} into $(THEME)/',
            )

    def test_script_keeps_spinner_fallback_for_missing_prompt_assets(self):
        script = (PKG / 'aurora.script').read_text(encoding='utf-8')
        for kind in ('entry', 'lock', 'bullet'):
            self.assertRegex(
                script,
                rf'if\s*\(!{kind}_image\[s\]\)\s*{kind}_image\[s\]\s*=\s*scaled\(Image\("{kind}\.png"\),\s*s\);',
            )


if __name__ == '__main__':
    unittest.main()
