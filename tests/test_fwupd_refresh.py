"""Verify fwupd-refresh.service time-sync ordering and retry drop-in in aurora-system-fixes."""
import configparser
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / 'packages' / 'aurora-system-fixes'


class FwupdRefreshDropinTests(unittest.TestCase):
    def test_fwupd_refresh_dropin_and_rules(self):
        recipe = json.loads((PKG / 'recipe.json').read_text(encoding='utf-8'))
        self.assertGreaterEqual(
            tuple(int(part) for part in recipe['version'].split('.')),
            (1, 29),
        )

        dropin = PKG / 'fwupd-refresh-time-sync.conf'
        parser = configparser.ConfigParser(interpolation=None)
        parser.optionxform = str
        parser.read(dropin, encoding='utf-8')

        self.assertEqual(parser.get('Unit', 'After'), 'time-sync.target')
        self.assertEqual(parser.get('Unit', 'StartLimitIntervalSec'), '600')
        self.assertEqual(parser.get('Unit', 'StartLimitBurst'), '3')
        self.assertFalse(parser.has_option('Unit', 'Wants'))
        self.assertEqual(parser.get('Service', 'Restart'), 'on-failure')
        self.assertEqual(parser.get('Service', 'RestartSec'), '15s')

        rules = (PKG / 'debian' / 'rules').read_text(encoding='utf-8')
        self.assertIn(
            'install -Dm644 fwupd-refresh-time-sync.conf '
            '$(SYSTEMD)/system/fwupd-refresh.service.d/50-aurora-time-sync.conf',
            rules,
        )
        self.assertIn("grep -qx 'After=time-sync.target' fwupd-refresh-time-sync.conf", rules)
        self.assertIn("grep -qx 'Restart=on-failure' fwupd-refresh-time-sync.conf", rules)

    def test_systemd_analyze_accepts_dropin_with_oneshot_unit(self):
        if shutil.which('systemd-analyze') is None:
            self.skipTest('systemd-analyze not installed')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            unit = root / 'fwupd-refresh.service'
            unit.write_text(
                '[Unit]\n'
                'Description=Refresh fwupd metadata\n'
                'Wants=network-online.target\n'
                'After=network-online.target\n'
                '\n'
                '[Service]\n'
                'Type=oneshot\n'
                'TimeoutStartSec=300\n'
                'SuccessExitStatus=2 101\n'
                'ExecStart=/bin/true\n',
                encoding='utf-8',
            )
            dropin_dir = root / 'fwupd-refresh.service.d'
            dropin_dir.mkdir()
            (dropin_dir / '50-aurora-time-sync.conf').write_text(
                (PKG / 'fwupd-refresh-time-sync.conf').read_text(encoding='utf-8'),
                encoding='utf-8',
            )
            res = subprocess.run(
                ['systemd-analyze', 'verify', str(unit)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr + res.stdout)


if __name__ == '__main__':
    unittest.main()
