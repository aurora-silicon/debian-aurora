"""Exercise the real userpages postinst with a private boot directory."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'packages/linux-aurora/debian/aurora-userpages.postinst'


class UserpagesRefresh(unittest.TestCase):
    def test_refresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'grub').mkdir()
            (root / 'vmlinuz-7.3.0-10-aurora').touch()
            (root / 'vmlinuz-7.4.0-aurora18').touch()
            for name, body in {
                'update-grub': 'echo refreshed',
                'dpkg-query': '''case "$3" in
                    linux-image-7.3.0-10-aurora) echo installed ;;
                    linux-image-7.4.0-aurora18) echo "$STATE" ;;
                    *) exit 1 ;;
                esac''',
            }.items():
                path = root / name
                path.write_text('#!/bin/sh\n' + body + '\n')
                path.chmod(0o755)

            script = SCRIPT.read_text().replace('/boot/', tmp + '/')

            def run(state, action='configure'):
                return subprocess.run(
                    ['/bin/sh', '-c', script, 'postinst', action],
                    env=dict(os.environ, PATH=tmp, STATE=state),
                    capture_output=True, check=True, text=True,
                )

            self.assertEqual(run('installed').stdout, '')
            (root / 'grub/grub.cfg').touch()
            self.assertEqual(run('installed', 'abort-upgrade').stdout, '')
            self.assertEqual(run('installed').stdout, 'refreshed\n')
            for state in ('unpacked', 'half-configured', 'half-installed'):
                with self.subTest(state=state):
                    result = run(state)
                    self.assertEqual(result.stdout, '')
                    self.assertIn('linux-image-7.4.0-aurora18', result.stderr)
            # Until dpkg finishes, even a partial output can exist.
            (root / 'initrd.img-7.4.0-aurora18').write_bytes(b'partial')
            self.assertEqual(run('half-configured').stdout, '')
            (root / 'vmlinuz-7.4.0-aurora18').unlink()
            self.assertEqual(run('unpacked').stdout, 'refreshed\n')


if __name__ == '__main__':
    unittest.main()
