from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts import recipe


class IdevicerestoreTests(unittest.TestCase):
    def run_check(self, version, status, options=''):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            program = root / 'src/idevicerestore'
            program.parent.mkdir()
            program.write_text('#!/bin/sh\n'
                               'echo "$@" >> calls\n'
                               f'echo "idevicerestore {version} (libirecovery 1.4.0)"\n'
                               f'exit {status}\n')
            program.chmod(0o755)
            rules = recipe.ROOT / 'packages/idevicerestore/debian/rules'
            result = subprocess.run([rules, 'override_dh_auto_test', 'DEB_VERSION_UPSTREAM=1.2.3',
                                     'SOURCE_DATE_EPOCH=0', f'DEB_BUILD_OPTIONS={options}'],
                                    cwd=root, capture_output=True, text=True)
            calls = root / 'calls'
            self.assertEqual(calls.read_text() if calls.exists() else '',
                             '' if 'nocheck' in options.split() else '--version\n')
            return result

    def test_failure_after_printing_version(self):
        self.assertNotEqual(self.run_check('1.2.3', 1).returncode, 0)

    def test_matching_version(self):
        result = self.run_check('1.2.3', 0)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_wrong_version(self):
        self.assertNotEqual(self.run_check('1.2.30', 0).returncode, 0)

    def test_nocheck(self):
        result = self.run_check('1.2.3', 1, 'parallel=2 nocheck')
        self.assertEqual(result.returncode, 0, result.stderr)
