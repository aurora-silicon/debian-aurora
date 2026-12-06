# SPDX-License-Identifier: MIT
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'packages/asahi-scripts/debian'
FIRMWARE = ROOT / 'packages/aurora-firmware'


class VendorFirmwareNamesTests(unittest.TestCase):
    def test_dracut_modules_and_hooks_use_aurora_names(self):
        self.assertIn('depends() { echo aurora-firmware; }',
                      (FIRMWARE / 'module-setup.sh').read_text())
        self.assertIn('add_dracutmodules+=" aurora-firmware kernel-modules-aurora "',
                      (SCRIPTS / '10-aurora-vendor-firmware.conf').read_text())
        for name in ('load-aurora-firmware.sh', 'install-aurora-firmware.sh'):
            text = (SCRIPTS / name).read_text()
            self.assertNotIn(':: Asahi', text, name)
        loader = (SCRIPTS / 'load-aurora-firmware.sh').read_text()
        self.assertIn('aurora,efi-system-partition', loader)
        self.assertIn('asahi,efi-system-partition', loader)
        self.assertIn('. /usr/share/aurora-vendor-firmware/functions.sh', loader)

    def test_functions_esp_uuid_prefers_aurora_and_skips_degenerate(self):
        functions = SCRIPTS / 'functions.sh'
        good = '5a1e0001-0000-4000-8000-00000000e5b0'
        other = '6b2f0002-0000-4000-8000-00000000e5b1'
        for name, aurora_val, asahi_val in (
            ('aurora only', good.encode() + b'\0', None),
            ('asahi only', None, good.encode() + b'\0'),
            ('both valid aurora wins', good.encode() + b'\0', other.encode() + b'\0'),
            ('empty aurora', b'', good.encode() + b'\0'),
            ('nul aurora', b'\0', good.encode() + b'\0'),
            ('leading nul aurora', b'\0' + other.encode(), good.encode() + b'\0'),
            ('whitespace aurora', b' \t\n\0', good.encode() + b'\0'),
            ('malformed aurora', b'not-a-uuid\0', good.encode() + b'\0'),
        ):
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                chosen = root / 'proc/device-tree/chosen'
                chosen.mkdir(parents=True)
                if aurora_val is not None:
                    (chosen / 'aurora,efi-system-partition').write_bytes(aurora_val)
                if asahi_val is not None:
                    (chosen / 'asahi,efi-system-partition').write_bytes(asahi_val)
                res = subprocess.run(
                    ['sh', '-c', f'. "{functions}" && aurora_chosen_esp_uuid'],
                    env=dict(os.environ, AURORA_INITRD_ROOT=str(root)),
                    capture_output=True, text=True,
                )
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertEqual(res.stdout.strip(), good)


if __name__ == '__main__':
    unittest.main()
