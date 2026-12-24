"""Old kernels are removed only once the newest one runs, and never the one before."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BOOT = ROOT / 'packages/aurora-boot/debian'
KERNELS = ['ii  7.3.0-39 linux-image-7.3.0-10-aurora'] + [f'ii  7.4.0-{n} linux-image-7.4.0-aurora{n}' for n in (9, 10, 16)]


class OldKernelTests(unittest.TestCase):
    def clean(self, kernels, running, planned=None, headers=()):
        with tempfile.TemporaryDirectory() as temporary:
            temporary = Path(temporary)
            (temporary / 'kernels').write_text('\n'.join(kernels) + '\n')
            stub = {'dpkg-query': f"""case "$*" in *linux-headers-*) for h in {' '.join(headers) or "''"}; do
                    case "$*" in *"$h") [ -z "$h" ] || printf 'ii ';; esac; done;; *) cat {temporary}/kernels;; esac""",
                    'apt-get': f"""case "$1" in -s) {planned or 'shift 2; for p; do echo "Purg $p [1]"; done'};;
                    *) echo "$*" >> {temporary}/purged;; esac"""}
            for name, body in stub.items():
                (temporary / name).write_text('#!/bin/sh\n' + body + '\n')
                (temporary / name).chmod(0o755)
            result = subprocess.run(['sh', str(BOOT / 'aurora-old-kernels')], capture_output=True, text=True,
                                    env=dict(os.environ, PATH=f'{temporary}:{os.environ["PATH"]}', AURORA_RUNNING_KERNEL=running))
            log = temporary / 'purged'
            purged = log.read_text().split(' purge ')[1].split() if log.exists() else []
            return result.returncode, purged

    def test_the_two_newest_stay(self):
        self.assertEqual(self.clean(KERNELS, '7.4.0-aurora16'), (0, ['linux-image-7.4.0-aurora9', 'linux-image-7.3.0-10-aurora']))
        self.assertEqual(self.clean(KERNELS, '7.4.0-aurora16', headers=['linux-headers-7.4.0-aurora9'])[1],
                         ['linux-image-7.4.0-aurora9', 'linux-headers-7.4.0-aurora9', 'linux-image-7.3.0-10-aurora'])

    def test_nothing_goes_before_the_newest_runs(self):
        for running in ('7.4.0-aurora10', '7.3.0-10-aurora', '7.3.9-something'):
            with self.subTest(running):
                self.assertEqual(self.clean(KERNELS, running), (0, []))

    def test_two_kernels_and_kernels_on_hold_stay(self):
        self.assertEqual(self.clean(KERNELS[2:], '7.4.0-aurora16'), (0, []))
        held = [k.replace('ii ', 'hi ') if 'aurora9' in k else k for k in KERNELS]
        self.assertEqual(self.clean(held, '7.4.0-aurora16'), (0, ['linux-image-7.3.0-10-aurora']))

    def test_other_packages_stop_it(self):
        status, purged = self.clean(KERNELS, '7.4.0-aurora16', planned='echo "Purg linux-image-7.4.0-aurora9 [1]"; echo "Remv aura [1]"')
        self.assertEqual((status, purged), (1, []))

    def test_failed_or_empty_simulation_stops_it(self):
        for planned in ('exit 100', 'true'):
            with self.subTest(planned):
                status, purged = self.clean(KERNELS, '7.4.0-aurora16', planned=planned)
                self.assertNotEqual(status, 0)
                self.assertEqual(purged, [])

    def test_the_package_ships_and_starts_it(self):
        rules = (BOOT / 'rules').read_text()
        self.assertIn('$(PKG)/usr/libexec/aurora-old-kernels', rules)
        self.assertIn('timers.target.wants/aurora-old-kernels.timer', rules)


if __name__ == '__main__':
    unittest.main()
