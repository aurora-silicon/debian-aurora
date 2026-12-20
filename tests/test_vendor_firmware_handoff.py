# SPDX-License-Identifier: MIT
"""Source the two dracut hooks with a temporary initrd and fake mounts."""
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


HOOKS = Path(__file__).resolve().parents[1] / 'packages/update-aura/debian'


class VendorFirmwareHandoffTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.target = self.root / 'sysroot/lib/firmware/vendor'
        self.target.mkdir(parents=True)
        (self.root / 'proc/device-tree/chosen').mkdir(parents=True)
        (self.root / 'proc/device-tree/chosen/aurora,efi-system-partition').touch()
        (self.root / 'sys/bus/platform/drivers/nvme-apple/a.nvme/nvme/nvme0/nvme0n1').mkdir(parents=True)
        esp = self.root / 'run/.system-efi/vendorfw'
        esp.mkdir(parents=True)
        (esp / 'firmware.cpio').write_bytes(b'fixture')
        (self.root / 'functions.sh').write_text('mount_sys_esp() { :; }\n')

    def hook(self, name, status=0):
        script = (HOOKS / f'{name}-aurora-firmware.sh').read_text()
        script = script.replace('/usr/share/aurora-vendor-firmware/functions.sh', './functions.sh')
        script = script.replace('cd /', 'cd .')
        script = re.sub(r'(?<![\w.-])/(sysroot|proc|sys|run|vendorfw)\b', r'./\1', script)
        (self.root / 'hook.sh').write_text(script)
        return subprocess.run(['sh', '-c', '''
            getarg() { :; }
            info() { echo "$*"; }
            warn() { echo "$*" >&2; }
            modprobe() { :; }
            rm() { [ "$2" = ./vendorfw ] && command rm "$@"; }
            mount() { echo mount >> calls; return "$status"; }
            umount() { echo umount >> calls; }
            cpio() {
                mkdir -p vendorfw
                echo device.bin > vendorfw/.vendorfw.manifest
                cat > vendorfw/device.bin
                return "$status"
            }
            status=$1
            . ./hook.sh
        ''', 'sh', str(status)], cwd=self.root, capture_output=True, text=True)

    def test_failed_mount_preserves_underlying_files(self):
        self.assertEqual(self.hook('load').returncode, 0)
        device = self.target / 'device.bin'
        device.write_bytes(b'original')
        result = self.hook('install', 32)
        self.assertEqual(device.read_bytes(), b'original')
        self.assertFalse((self.target / '.vendorfw.manifest').exists())
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('tmpfs', result.stderr)

    def test_failed_extraction_is_not_admitted_or_handed_off(self):
        result = self.hook('load', 2)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('unpacked successfully', result.stdout)
        self.assertFalse((self.root / 'vendorfw').exists())
        self.hook('install')
        self.assertEqual((self.root / 'calls').read_text().splitlines(), ['umount'])
        self.assertEqual(list(self.target.iterdir()), [])

    def test_success_hands_off_device_and_manifest(self):
        self.assertEqual(self.hook('load').returncode, 0)
        self.assertEqual(self.hook('install').returncode, 0)
        self.assertEqual((self.target / 'device.bin').read_bytes(), b'fixture')
        self.assertEqual((self.target / '.vendorfw.manifest').read_text(), 'device.bin\n')
        self.assertEqual((self.root / 'calls').read_text().splitlines(), ['umount', 'mount'])
