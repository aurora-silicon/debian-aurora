"""Chromium VA-API and mpv hardware decode defaults in aurora-system-fixes."""
import json
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / 'packages/aurora-system-fixes'
EXPECTED_FLAG = (
    '--enable-features='
    'AcceleratedVideoEncoder,AcceleratedVideoDecodeLinuxGL,'
    'ChromeOSHWVBREncoding,VaapiIgnoreDriverChecks'
)


def source_chromium_dropin(env_extra=None):
    env = {'PATH': '/usr/bin:/bin'}
    if env_extra:
        env.update(env_extra)
    script = f'. "{PKG / "90-aurora-vaapi"}" && printf "%s" "${{CHROMIUM_FLAGS-}}"'
    proc = subprocess.run(
        ['sh', '-c', script],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    return proc.stdout


class MediaHwOffloadDefaultsTests(unittest.TestCase):
    def test_recipe_and_rules_install_chromium_and_mpv_defaults(self):
        recipe = json.loads((PKG / 'recipe.json').read_text())
        self.assertGreaterEqual(
            tuple(int(part) for part in recipe['version'].split('.')),
            (1, 17),
        )
        rules = (PKG / 'debian/rules').read_text()
        self.assertIn('install -Dm644 90-aurora-vaapi $(PKG)/etc/chromium.d/90-aurora-vaapi', rules)
        self.assertIn('install -Dm644 mpv.conf $(PKG)/etc/mpv/mpv.conf', rules)

    def test_mpv_conf_enables_auto_safe_hwdec(self):
        lines = [
            line.strip()
            for line in (PKG / 'mpv.conf').read_text().splitlines()
            if line.strip() and not line.strip().startswith('#')
        ]
        self.assertEqual(lines, ['hwdec=auto-safe'])

    def test_chromium_dropin_syntax_and_behavior(self):
        subprocess.run(['sh', '-n', str(PKG / '90-aurora-vaapi')], check=True)
        # Empty CHROMIUM_FLAGS -> sets the VA-API feature flag cleanly
        self.assertEqual(source_chromium_dropin(), EXPECTED_FLAG)
        # Appends to existing flags from earlier /etc/chromium.d/ files
        self.assertEqual(
            source_chromium_dropin({'CHROMIUM_FLAGS': '--enable-gpu-rasterization'}),
            f'--enable-gpu-rasterization {EXPECTED_FLAG}',
        )
        # Preserves explicit --enable-features=... instead of overriding it
        existing = '--enable-gpu-rasterization --enable-features=CustomFeature'
        self.assertEqual(
            source_chromium_dropin({'CHROMIUM_FLAGS': existing}),
            existing,
        )
        # Respects explicit opt-out
        self.assertEqual(
            source_chromium_dropin({
                'CHROMIUM_FLAGS': '--enable-gpu-rasterization',
                'AURORA_CHROMIUM_VAAPI': '0',
            }),
            '--enable-gpu-rasterization',
        )


if __name__ == '__main__':
    unittest.main()
