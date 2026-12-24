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
    def _make_env(self, temporary, kernels, planned=None, headers=()):
        (temporary / 'kernels').write_text('\n'.join(kernels) + '\n')
        stub = {'dpkg-query': f"""case "$*" in *linux-headers-*) for h in {' '.join(headers) or "''"}; do
                case "$*" in *"$h") [ -z "$h" ] || printf 'ii ';; esac; done;; *) cat {temporary}/kernels;; esac""",
                'apt-get': f"""case "$1" in -s) {planned or 'shift 2; for p; do echo "Purg $p [1]"; done'};;
                *) echo "$*" >> {temporary}/purged;; esac"""}
        for name, body in stub.items():
            (temporary / name).write_text('#!/bin/sh\n' + body + '\n')
            (temporary / name).chmod(0o755)
        return dict(
            os.environ,
            PATH=f'{temporary}:{os.environ["PATH"]}',
            AURORA_BOOTED_KERNELS=str(temporary / 'booted-kernels'),
        )

    def _run(self, temporary, env, running, *args):
        return subprocess.run(
            ['sh', str(BOOT / 'aurora-old-kernels'), *args],
            capture_output=True, text=True,
            env=dict(env, AURORA_RUNNING_KERNEL=running),
        )

    def clean(self, kernels, running, planned=None, headers=(), boot_history=None):
        with tempfile.TemporaryDirectory() as temporary:
            temporary = Path(temporary)
            env = self._make_env(temporary, kernels, planned=planned, headers=headers)
            if boot_history is not None:
                (temporary / 'booted-kernels').write_text('\n'.join(boot_history) + '\n')
            result = self._run(temporary, env, running)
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

    def test_previous_booted_kernel_stays_across_skipped_updates(self):
        installed = [
            'ii  7.3.0-39 linux-image-7.3.0-10-aurora',
            'ii  7.3.0-41 linux-image-7.3.0-11-aurora',
            'ii  7.4.0-18 linux-image-7.4.0-aurora18',
        ]
        with tempfile.TemporaryDirectory() as temporary:
            temporary = Path(temporary)
            env = self._make_env(temporary, installed, headers=['linux-headers-7.3.0-10-aurora'])
            # Boot 7.3.0-10, install 7.3.0-11 and 7.4.0-aurora18 without booting 7.3.0-11, then boot 7.4.0-aurora18 twice.
            self.assertEqual(self._run(temporary, env, '7.3.0-10-aurora', '--record').returncode, 0)
            self.assertEqual(self._run(temporary, env, '7.4.0-aurora18', '--record').returncode, 0)
            self.assertEqual(self._run(temporary, env, '7.4.0-aurora18', '--record').returncode, 0)
            self.assertEqual((temporary / 'booted-kernels').read_text().splitlines(),
                             ['7.4.0-aurora18', '7.3.0-10-aurora'])
            # 7.3.0-10 (previous boot) stays alongside 7.4.0-aurora18 and 7.3.0-11.
            self.assertEqual(self._run(temporary, env, '7.4.0-aurora18').returncode, 0)
            self.assertFalse((temporary / 'purged').exists())

            # Adding an even older never-previous kernel purges only that older one.
            installed_four = ['ii  7.3.0-37 linux-image-7.3.0-9-aurora', *installed]
            (temporary / 'kernels').write_text('\n'.join(installed_four) + '\n')
            self.assertEqual(self._run(temporary, env, '7.4.0-aurora18').returncode, 0)
            purged = (temporary / 'purged').read_text().split(' purge ')[1].split()
            self.assertEqual(purged, ['linux-image-7.3.0-9-aurora'])

            # After upgrading to aurora19 and booting it, previous becomes aurora18; 7.3.0-11 and 7.3.0-10 are purged.
            (temporary / 'purged').unlink()
            installed_next = [*installed, 'ii  7.4.0-19 linux-image-7.4.0-aurora19']
            (temporary / 'kernels').write_text('\n'.join(installed_next) + '\n')
            self.assertEqual(self._run(temporary, env, '7.4.0-aurora19', '--record').returncode, 0)
            self.assertEqual((temporary / 'booted-kernels').read_text().splitlines(),
                             ['7.4.0-aurora19', '7.4.0-aurora18'])
            self.assertEqual(self._run(temporary, env, '7.4.0-aurora19').returncode, 0)
            purged = (temporary / 'purged').read_text().split(' purge ')[1].split()
            self.assertEqual(purged, ['linux-image-7.3.0-11-aurora', 'linux-image-7.3.0-10-aurora',
                                      'linux-headers-7.3.0-10-aurora'])

    def test_clean_records_boot_when_boot_service_did_not_run(self):
        # State file seeded while running 7.3.0-10 (e.g. from postinst on upgrade).
        self.assertEqual(
            self.clean(KERNELS, '7.4.0-aurora16', boot_history=['7.3.0-10-aurora']),
            (0, ['linux-image-7.4.0-aurora9']),
        )

    def test_rollback_then_upgrade_keeps_known_good_kernel(self):
        installed = [
            'ii  7.3.0-39 linux-image-7.3.0-10-aurora',
            'ii  7.3.0-41 linux-image-7.3.0-11-aurora',
            'ii  7.4.0-18 linux-image-7.4.0-aurora18',
            'ii  7.4.0-19 linux-image-7.4.0-aurora19',
        ]
        with tempfile.TemporaryDirectory() as temporary:
            temporary = Path(temporary)
            env = self._make_env(temporary, installed)
            # Boot 7.3.0-10 -> aurora18 -> roll back to 7.3.0-10 -> upgrade & boot aurora19.
            for rel in ('7.3.0-10-aurora', '7.4.0-aurora18', '7.3.0-10-aurora', '7.4.0-aurora19'):
                self.assertEqual(self._run(temporary, env, rel, '--record').returncode, 0)
            self.assertEqual((temporary / 'booted-kernels').read_text().splitlines(),
                             ['7.4.0-aurora19', '7.3.0-10-aurora'])
            self.assertEqual(self._run(temporary, env, '7.4.0-aurora19').returncode, 0)
            purged = (temporary / 'purged').read_text().split(' purge ')[1].split()
            self.assertEqual(purged, ['linux-image-7.3.0-11-aurora'])

    def test_non_aurora_kernel_does_not_overwrite_boot_record(self):
        with tempfile.TemporaryDirectory() as temporary:
            temporary = Path(temporary)
            env = self._make_env(temporary, KERNELS)
            self.assertEqual(self._run(temporary, env, '7.3.0-10-aurora', '--record').returncode, 0)
            self.assertEqual(self._run(temporary, env, '6.12.0-generic', '--record').returncode, 0)
            self.assertEqual((temporary / 'booted-kernels').read_text().splitlines(), ['7.3.0-10-aurora'])

    def test_other_packages_stop_it(self):
        status, purged = self.clean(KERNELS, '7.4.0-aurora16', planned='echo "Purg linux-image-7.4.0-aurora9 [1]"; echo "Remv aura [1]"')
        self.assertEqual((status, purged), (1, []))

    def test_the_package_ships_and_starts_it(self):
        rules = (BOOT / 'rules').read_text()
        self.assertIn('$(PKG)/usr/libexec/aurora-old-kernels', rules)
        self.assertIn('timers.target.wants/aurora-old-kernels.timer', rules)
        self.assertIn('multi-user.target.wants/aurora-boot-kernel.service', rules)
        unit = (BOOT / 'aurora-boot-kernel.service').read_text()
        self.assertIn('ExecStart=/usr/libexec/aurora-old-kernels --record', unit)
        self.assertIn('ConditionPathExists=/etc/aurora/image-layout', unit)
        self.assertNotIn('[Install]', unit)
        postinst = (BOOT / 'aurora-boot.postinst').read_text()
        self.assertIn('/usr/libexec/aurora-old-kernels --record', postinst)


if __name__ == '__main__':
    unittest.main()
