"""aurora-sep-ready names the identity mirror, not re-enrolment, when the
enclave refuses the stored enrolment (diag/restore=refused)."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

READY = Path(__file__).resolve().parents[1] / 'packages' / 'aurora-sep' / 'aurora-sep-ready'


class ReadyRestoreTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.bin, self.run = self.root / 'bin', self.root / 'run'
        self.bin.mkdir()
        self.diag = self.root / 'devices' / '282600000.sep' / 'diag'
        self.diag.mkdir(parents=True)
        self.calls = self.root / 'calls'
        for tool in ('journalctl', 'systemctl', 'authselect'):
            (self.bin / tool).write_text(f'#!/bin/sh\necho "{tool} $*" >>"{self.calls}"\n')
            (self.bin / tool).chmod(0o755)

    def ready(self, restore):
        for name, value in {'touchid': 'ready', 'sensor_attach': 'attached', 'restore': restore,
                            'matching': 'usable', 'sensor': 'online'}.items():
            (self.diag / name).write_text(value + '\n')
        done = subprocess.run(['sh', str(READY)], capture_output=True, text=True, env={
            **os.environ, 'PATH': f'{self.bin}:{os.environ["PATH"]}',
            'AURORA_SEP_DEV': '/dev/null', 'AURORA_SEP_SYSFS': str(self.root / 'devices'),
            'AURORA_SEP_READY_WAIT': '0', 'AURORA_SEP_RUN': str(self.run)})
        calls = self.calls.read_text() if self.calls.exists() else ''
        return done.returncode, calls, done.stderr

    def test_refused_names_the_identity_mirror_not_re_enrolment(self):
        status, calls, err = self.ready('refused')
        self.assertEqual(status, 1)
        self.assertIn('refused the stored enrolment', err)
        self.assertIn('aurora-sep-identity-mirror.service', err)
        self.assertIn('do NOT re-enrol', err)
        self.assertNotIn('did not run', err)
        self.assertNotIn('systemctl', calls)

    def test_restored_is_ready(self):
        status, _, err = self.ready('restored')
        self.assertEqual(status, 0, err)


if __name__ == '__main__':
    unittest.main()
