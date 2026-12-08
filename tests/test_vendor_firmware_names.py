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

    def test_update_aura_packaging_and_trigger(self):
        rules = (SCRIPTS / 'rules').read_text()
        self.assertIn('install -Dm755 debian/update-m1n1 $(PKG)/usr/bin/update-aura', rules)
        self.assertIn('ln -s update-aura $(PKG)/usr/bin/update-m1n1', rules)
        triggers = (SCRIPTS / 'asahi-scripts.triggers').read_text()
        self.assertIn('interest-noawait /usr/lib/aurora-boot\n', triggers)
        self.assertIn('interest-noawait /usr/lib/asahi-boot\n', triggers)
        self.assertIn('exec /usr/bin/update-aura "$@"', (SCRIPTS / 'aurora-stage2-commit').read_text())
        self.assertIn('/usr/bin/update-aura', (SCRIPTS / 'zz-aurora-update-m1n1').read_text())
        self.assertIn('update-aura', (SCRIPTS / 'asahi-scripts.postinst').read_text())

    def test_update_aura_prefers_aurora_paths_with_legacy_fallback(self):
        script = (SCRIPTS / 'update-m1n1').read_text()
        body = script[:script.index('# Unset means the newest installed kernel')]

        def eval_cfg(setup, env=None):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                setup(root)
                rewritten = (body
                             .replace('/etc/default/', f'{root}/etc/default/')
                             .replace('/etc/aura.conf', f'{root}/etc/aura.conf')
                             .replace('/etc/m1n1.conf', f'{root}/etc/m1n1.conf')
                             .replace('/usr/lib/aurora-boot/', f'{root}/usr/lib/aurora-boot/')
                             .replace('/usr/lib/asahi-boot/', f'{root}/usr/lib/asahi-boot/'))
                probe = rewritten + '\nprintf "%s\\n%s\\n%s\\n" "$M1N1" "$U_BOOT" "$CONFIG"\n'
                clean_env = {'PATH': os.environ.get('PATH', '/usr/bin:/bin')}
                if env:
                    clean_env.update(env)
                res = subprocess.run(['bash', '-c', probe], capture_output=True, text=True, env=clean_env)
                return res, root

        def setup_both(root):
            for rel, data in (
                ('usr/lib/aurora-boot/aura.bin', b'AURA-NEW'),
                ('usr/lib/aurora-boot/u-boot-nodtb.bin', b'UBOOT-NEW'),
                ('usr/lib/asahi-boot/m1n1.bin', b'AURA-OLD'),
                ('usr/lib/asahi-boot/u-boot-nodtb.bin', b'UBOOT-OLD'),
                ('etc/aura.conf', b'new=1\n'),
                ('etc/m1n1.conf', b'old=1\n'),
            ):
                dst = root / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(data)

        res, root = eval_cfg(setup_both)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.splitlines(), [
            f'{root}/usr/lib/aurora-boot/aura.bin',
            f'{root}/usr/lib/aurora-boot/u-boot-nodtb.bin',
            f'{root}/etc/aura.conf',
        ])

        def setup_legacy_and_degenerate(root):
            (root / 'usr/lib/aurora-boot').mkdir(parents=True)
            (root / 'usr/lib/aurora-boot/aura.bin').write_bytes(b'')
            (root / 'usr/lib/aurora-boot/u-boot-nodtb.bin').mkdir()
            (root / 'usr/lib/asahi-boot').mkdir(parents=True)
            (root / 'usr/lib/asahi-boot/m1n1.bin').write_bytes(b'AURA-OLD')
            (root / 'usr/lib/asahi-boot/u-boot-nodtb.bin').write_bytes(b'UBOOT-OLD')
            (root / 'etc').mkdir(parents=True)
            (root / 'etc/m1n1.conf').write_bytes(b'old=1\n')

        res, root = eval_cfg(setup_legacy_and_degenerate)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.splitlines(), [
            f'{root}/usr/lib/asahi-boot/m1n1.bin',
            f'{root}/usr/lib/asahi-boot/u-boot-nodtb.bin',
            f'{root}/etc/m1n1.conf',
        ])

        def setup_override(root):
            (root / 'etc/default').mkdir(parents=True)
            (root / 'etc/default/update-m1n1').write_text('M1N1=/old.bin\nM1N1_UPDATE_DISABLED=1\n')
            (root / 'etc/default/update-aura').write_text('AURA=/new.bin\nAURA_UPDATE_DISABLED=\n')

        res, _ = eval_cfg(setup_override)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(res.stdout.splitlines()[0], '/new.bin')


if __name__ == '__main__':
    unittest.main()
