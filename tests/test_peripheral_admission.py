# SPDX-License-Identifier: MIT
"""aurora-firmware: the Neo's AOP driver with and without the light sensor calibration."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / 'packages/aurora-firmware/aurora-peripheral-firmware.sh'
NEO = 'apple,j700\0apple,t8140\0'
CALIBRATION = 'apple/j700-aop-als-cal.bin'


class PeripheralAdmissionTests(unittest.TestCase):
    def admit(self, root, compatible, runtime):
        (root / 'compatible').write_text(compatible)
        (root / 'pci/devices').mkdir(parents=True, exist_ok=True)
        modprobe = root / 'modprobe'
        modprobe.write_text('#!/bin/sh\nprintf "%s\\n" "$1" >> "$AURORA_TEST_CALLS"\n')
        modprobe.chmod(0o755)
        calls = root / 'module-calls'
        calls.unlink(missing_ok=True)
        env = dict(
            os.environ,
            AURORA_DT_COMPATIBLE=str(root / 'compatible'),
            AURORA_FIRMWARE_ROOT=str(root / 'firmware'),
            AURORA_PCI_ROOT=str(root / 'pci'),
            AURORA_MODPROBE=str(modprobe),
            AURORA_TEST_CALLS=str(calls),
            AURORA_ADMIT_BLUETOOTH='1' if runtime else '0',
        )
        result = subprocess.run(['sh', str(SCRIPT)], check=True, env=env, capture_output=True)
        return calls.read_text().splitlines(), result.stderr

    def test_neo_without_als_calibration_gets_aop_after_root_extraction(self):
        # The speakers, headphone jack and microphone need aop too, so a
        # missing light sensor file holds it back in the initramfs only.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            calls, stderr = self.admit(root, NEO, runtime=False)
            self.assertEqual(calls, ['dockchannel-hid'])
            self.assertIn(b'AOP probe deferred', stderr)
            calls, stderr = self.admit(root, NEO, runtime=True)
            self.assertEqual(calls, ['aop', 'dockchannel-hid'])
            self.assertIn(b'the ambient light sensor stays off', stderr)

    def test_neo_with_als_calibration_gets_aop_at_once(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / 'firmware' / CALIBRATION
            path.parent.mkdir(parents=True)
            path.write_bytes(b'fixture')
            for runtime in (False, True):
                calls, stderr = self.admit(root, NEO, runtime)
                self.assertEqual(calls, ['aop', 'dockchannel-hid'])
                self.assertNotIn(b'ALS calibration', stderr)

    def test_other_macs_get_aop_at_once(self):
        with tempfile.TemporaryDirectory() as temporary:
            calls, _ = self.admit(Path(temporary), 'apple,j713\0apple,t8132\0', runtime=False)
            self.assertEqual(calls, ['dockchannel-hid', 'aop'])


if __name__ == '__main__':
    unittest.main()
