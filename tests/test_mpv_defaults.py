"""Guardrails for aurora-system-fixes SDR-safe mpv defaults."""
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / 'packages/aurora-system-fixes'


def parse_mpv_conf(text):
    """Split an mpv.conf into (top_level_options, {profile: options}) dictionaries."""
    top = {}
    profiles = {}
    current = top
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('[') and line.endswith(']'):
            name = line[1:-1]
            current = profiles.setdefault(name, {})
            continue
        key, sep, value = line.partition('=')
        assert sep == '=', f'unexpected mpv.conf line: {raw!r}'
        current[key.strip()] = value.strip()
    return top, profiles


class MpvDefaultsTests(unittest.TestCase):
    def test_mpv_conf_avoids_sdr_rgba16f_and_async_queues_while_preserving_hdr(self):
        conf = PKG / 'mpv.conf'
        top, profiles = parse_mpv_conf(conf.read_text())

        # Top-level options: keep hwdec=auto-safe and disable redundant Vulkan
        # async queues (UPDATE_VO options that cannot toggle safely per-file).
        self.assertEqual(top.get('hwdec'), 'auto-safe')
        self.assertEqual(top.get('vulkan-async-compute'), 'no')
        self.assertEqual(top.get('vulkan-async-transfer'), 'no')
        # Do not disable target-colorspace-hint unconditionally at top level so
        # HDR playback keeps mpv's default passthrough and honors CLI flags.
        self.assertNotIn('target-colorspace-hint', top)

        self.assertIn('aurora-sdr', profiles)
        sdr = profiles['aurora-sdr']
        self.assertEqual(sdr.get('target-colorspace-hint'), 'no')
        self.assertEqual(sdr.get('profile-restore'), 'copy')
        cond = sdr.get('profile-cond', '')
        self.assertIn('get("video-params/gamma") ~= nil', cond)
        for trc in ('pq', 'hlg', 'scrgb', 'v-log', 's-log1', 's-log2'):
            self.assertIn(f'get("video-params/gamma") ~= "{trc}"', cond)
        self.assertIn('get("video-params/colormatrix") ~= "dolbyvision"', cond)
        self.assertIn('get("video-params/sig-peak", 1) <= 1', cond)
        # Never reference target-colorspace-hint in its own profile-cond.
        self.assertNotIn('target-colorspace-hint', cond)

    def test_rules_checks_and_installs_mpv_conf(self):
        rules = (PKG / 'debian/rules').read_text()
        self.assertIn('install -Dm644 mpv.conf $(PKG)/etc/mpv/mpv.conf', rules)
        for expected in (
            "grep -qx 'hwdec=auto-safe' mpv.conf",
            "grep -qx 'vulkan-async-compute=no' mpv.conf",
            "grep -qx 'vulkan-async-transfer=no' mpv.conf",
            "grep -Fqx '[aurora-sdr]' mpv.conf",
            "grep -qx 'profile-restore=copy' mpv.conf",
            "grep -qx 'target-colorspace-hint=no' mpv.conf",
        ):
            self.assertIn(expected, rules)

    def test_mpv_parses_config_without_warnings(self):
        mpv = shutil.which('mpv')
        if not mpv:
            self.skipTest('mpv not installed')
        res = subprocess.run(
            [mpv, '--no-config', f'--include={PKG / "mpv.conf"}', '--show-profile=aurora-sdr'],
            capture_output=True, text=True, check=True,
        )
        self.assertEqual(res.stderr, '')
        self.assertIn('Profile aurora-sdr:', res.stdout)
        self.assertIn('target-colorspace-hint=no', res.stdout)


if __name__ == '__main__':
    unittest.main()
