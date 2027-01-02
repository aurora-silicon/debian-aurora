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
    def _make_env(self, temporary, kernels, planned=None, headers=(), manual=(), apt_mark_fail=False):
        (temporary / 'kernels').write_text('\n'.join(kernels) + '\n')
        (temporary / 'manual').write_text('\n'.join(manual) + ('\n' if manual else ''))
        if apt_mark_fail:
            apt_mark_body = 'echo "apt-mark error" >&2; exit 100'
        else:
            apt_mark_body = f"""if [ "$1" = showmanual ]; then
                shift
                while IFS= read -r pkg; do
                    [ -n "$pkg" ] || continue
                    if [ "$#" -eq 0 ]; then
                        printf '%s\\n' "$pkg"
                    else
                        for pat in "$@"; do
                            case "$pkg" in $pat) printf '%s\\n' "$pkg"; break ;; esac
                        done
                    fi
                done < {temporary}/manual
            elif [ "$1" = auto ]; then
                shift
                for pkg in "$@"; do grep -vxF "$pkg" {temporary}/manual > {temporary}/m || :; mv {temporary}/m {temporary}/manual; done
            fi"""
        stub = {'dpkg-query': f"""case "$*" in *linux-headers-*) for h in {' '.join(headers) or "''"}; do
                case "$*" in *"$h") [ -z "$h" ] || printf 'ii ';; esac; done;; *) cat {temporary}/kernels;; esac""",
                'dpkg': 'test "$1" = --print-architecture && echo arm64',
                'apt-mark': apt_mark_body,
                'apt-get': f"""case "$1" in -s) {planned or 'shift 2; for p; do echo "Purg $p [1]"; done'};;
                *) echo "$*" >> {temporary}/purged;; esac"""}
        for name, body in stub.items():
            (temporary / name).write_text('#!/bin/sh\n' + body + '\n')
            (temporary / name).chmod(0o755)
        root = temporary / 'root'
        root.mkdir(exist_ok=True)
        return dict(
            os.environ,
            PATH=f'{temporary}:{os.environ["PATH"]}',
            AURORA_BOOTED_KERNELS=str(temporary / 'booted-kernels'),
            AURORA_SEEN_KERNELS=str(temporary / 'seen-kernels'),
            AURORA_ROOT=str(root),
        )

    def _put(self, temporary, relpath, content):
        path = temporary / 'root' / relpath.lstrip('/')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        return path

    def _run(self, temporary, env, running, *args):
        return subprocess.run(
            ['sh', str(BOOT / 'aurora-old-kernels'), *args],
            capture_output=True, text=True,
            env=dict(env, AURORA_RUNNING_KERNEL=running),
        )

    def clean(self, kernels, running, planned=None, headers=(), boot_history=None,
              manual=(), apt_mark_fail=False, files=None):
        with tempfile.TemporaryDirectory() as temporary:
            temporary = Path(temporary)
            env = self._make_env(
                temporary, kernels, planned=planned, headers=headers,
                manual=manual, apt_mark_fail=apt_mark_fail,
            )
            if boot_history is not None:
                (temporary / 'booted-kernels').write_text('\n'.join(boot_history) + '\n')
            for relpath, content in (files or {}).items():
                self._put(temporary, relpath, content)
            result = self._run(temporary, env, running)
            log = temporary / 'purged'
            purged = log.read_text().split(' purge ')[1].split() if log.exists() else []
            return result.returncode, purged

    def test_a_mark_from_an_update_does_not_count_and_the_owners_does(self):
        with tempfile.TemporaryDirectory() as temporary:
            temporary = Path(temporary)
            names = [line.split()[2] for line in KERNELS]
            manual = lambda: (temporary / 'manual').read_text().split()
            # First run: what is installed is noted, no mark is touched.
            env = self._make_env(temporary, KERNELS[:2], manual=names[:2])
            self._run(temporary, env, '7.4.0-aurora9', '--record')
            self.assertEqual(manual(), names[:2])
            # An update brings two more, both marked. Not while dpkg runs, but at the next start.
            env = self._make_env(temporary, KERNELS, manual=names)
            self._run(temporary, dict(env, DPKG_MAINTSCRIPT_NAME='postinst'), '7.4.0-aurora9', '--record')
            self.assertEqual(manual(), names)
            self._run(temporary, env, '7.4.0-aurora16', '--record')
            self.assertEqual(manual(), names[:2])
            # The owner marks one of them now: that stays.
            env = self._make_env(temporary, KERNELS, manual=names[:3])
            self._run(temporary, env, '7.4.0-aurora16', '--record')
            self.assertEqual(manual(), names[:3])
            # An empty list, after a crash for example, counts as a first run.
            (temporary / 'seen-kernels').write_text('')
            self._run(temporary, env, '7.4.0-aurora16', '--record')
            self.assertEqual(manual(), names[:3])
            self.assertEqual(sorted(names), (temporary / 'seen-kernels').read_text().split())
            # An older kernel put back by hand keeps its mark.
            older = 'ii  7.3.0-38 linux-image-7.3.0-9-aurora'
            env = self._make_env(temporary, [older] + KERNELS, manual=['linux-image-7.3.0-9-aurora'])
            self._run(temporary, env, '7.4.0-aurora16', '--record')
            self.assertEqual(manual(), ['linux-image-7.3.0-9-aurora'])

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

    def test_stay73_grub_top_level_keeps_chosen_kernel(self):
        # Exact CX-UPGRADE-ADV scenario: running aurora20, previous aurora18,
        # 7.3.0-10 chosen via /etc/default/grub.d/99-stay-on-7.3.cfg.
        shipped_49 = (ROOT / 'packages/update-aura/debian/49-aurora-kernel-first.cfg').read_text()
        installed = [
            'ii  7.3.0-39 linux-image-7.3.0-10-aurora',
            'ii  7.4.0-18 linux-image-7.4.0-aurora18',
            'ii  7.4.0-20 linux-image-7.4.0-aurora20',
        ]
        for path, line in (
            ('/etc/default/grub.d/99-stay-on-7.3.cfg', 'GRUB_TOP_LEVEL=/boot/vmlinuz-7.3.0-10-aurora\n'),
            ('/etc/default/grub.d/99-stay-on-7.3.cfg', 'export GRUB_TOP_LEVEL="/boot/vmlinuz-7.3.0-10-aurora" # stay\n'),
            ('/etc/default/grub', "GRUB_TOP_LEVEL='/vmlinuz-7.3.0-10-aurora'\n"),
        ):
            with self.subTest(path=path, line=line.strip()):
                files = {
                    '/etc/default/grub.d/49-aurora-kernel-first.cfg': shipped_49,
                    path: line,
                }
                self.assertEqual(
                    self.clean(installed, '7.4.0-aurora20',
                               headers=['linux-headers-7.3.0-10-aurora'],
                               boot_history=['7.4.0-aurora20', '7.4.0-aurora18'],
                               files=files),
                    (0, []),
                )

        # Shipped 49-aurora-kernel-first.cfg alone does not block normal cleanup,
        # nor does a cleared override (GRUB_TOP_LEVEL="" in a later drop-in).
        self.assertEqual(
            self.clean(installed, '7.4.0-aurora20',
                       boot_history=['7.4.0-aurora20', '7.4.0-aurora18'],
                       files={
                           '/etc/default/grub.d/49-aurora-kernel-first.cfg': shipped_49,
                           '/etc/default/grub.d/80-old.cfg': 'GRUB_TOP_LEVEL=/boot/vmlinuz-7.3.0-10-aurora\n',
                           '/etc/default/grub.d/99-clear.cfg': 'GRUB_TOP_LEVEL=""\n',
                       }),
            (0, ['linux-image-7.3.0-10-aurora']),
        )

        # Unrecognized dynamic GRUB_TOP_LEVEL fails closed rather than guessing.
        status, purged = self.clean(
            installed, '7.4.0-aurora20',
            boot_history=['7.4.0-aurora20', '7.4.0-aurora18'],
            files={'/etc/default/grub.d/99-custom.cfg': 'GRUB_TOP_LEVEL=$(ls /boot/vmlinuz-* | head -n1)\n'},
        )
        self.assertNotEqual(status, 0)
        self.assertEqual(purged, [])

    def test_grub_default_grubenv_grubcfg_and_custom_cfg_keep_chosen_kernel(self):
        # GRUB_DEFAULT by title/ID protects only the named kernel.
        self.assertEqual(
            self.clean(KERNELS, '7.4.0-aurora16',
                       files={'/etc/default/grub': 'GRUB_DEFAULT="Advanced options for Ubuntu>Ubuntu, with Linux 7.3.0-10-aurora"\n'}),
            (0, ['linux-image-7.4.0-aurora9']),
        )

        # GRUB_DEFAULT by numeric submenu index resolves through grub.cfg.
        grub_cfg = """
menuentry 'Ubuntu' $menuentry_id_option 'gnulinux-simple' {
    linux /boot/vmlinuz-7.4.0-aurora16 root=UUID=1
}
submenu 'Advanced options for Ubuntu' $menuentry_id_option 'gnulinux-advanced' {
    menuentry 'Ubuntu, with Linux 7.4.0-aurora16' $menuentry_id_option 'gnulinux-16' {
        linux /boot/vmlinuz-7.4.0-aurora16 root=UUID=1
    }
    menuentry 'Ubuntu, with Linux 7.3.0-10-aurora' $menuentry_id_option 'gnulinux-73' {
        linux /boot/vmlinuz-7.3.0-10-aurora root=UUID=1
    }
}
"""
        self.assertEqual(
            self.clean(KERNELS, '7.4.0-aurora16',
                       files={
                           '/etc/default/grub': 'GRUB_DEFAULT="1>1"\n',
                           '/boot/grub/grub.cfg': grub_cfg,
                       }),
            (0, ['linux-image-7.4.0-aurora9']),
        )

        # grubenv next_entry always protects the chosen kernel; saved_entry protects when GRUB_DEFAULT=saved (or unset).
        self.assertEqual(
            self.clean(KERNELS, '7.4.0-aurora16',
                       files={
                           '/etc/default/grub': 'GRUB_DEFAULT=0\n',
                           '/boot/grub/grubenv': '# GRUB Environment Block\nnext_entry=gnulinux-7.3.0-10-aurora-advanced-abc\n',
                       }),
            (0, ['linux-image-7.4.0-aurora9']),
        )
        self.assertEqual(
            self.clean(KERNELS, '7.4.0-aurora16',
                       files={
                           '/etc/default/grub': 'GRUB_DEFAULT=saved\n',
                           '/boot/grub/grubenv': '# GRUB Environment Block\nsaved_entry=Ubuntu, with Linux 7.3.0-10-aurora\n',
                       }),
            (0, ['linux-image-7.4.0-aurora9']),
        )
        self.assertEqual(
            self.clean(KERNELS, '7.4.0-aurora16',
                       files={
                           '/etc/default/grub': 'GRUB_DEFAULT=0\n',
                           '/boot/grub/grubenv': '# GRUB Environment Block\nsaved_entry=Ubuntu, with Linux 7.3.0-10-aurora\n',
                       }),
            (0, ['linux-image-7.4.0-aurora9', 'linux-image-7.3.0-10-aurora']),
        )

        # /boot/grub/custom.cfg referencing a kernel keeps it.
        self.assertEqual(
            self.clean(KERNELS, '7.4.0-aurora16',
                       files={'/boot/grub/custom.cfg': 'menuentry "Fallback 7.3" {\n  linux /boot/vmlinuz-7.3.0-10-aurora\n}\n'}),
            (0, ['linux-image-7.4.0-aurora9']),
        )

        # If grub.cfg still boots 7.3.0-10 at default index 0 (e.g. drop-in removed
        # before update-grub ran), keep 7.3.0-10 until grub.cfg is regenerated.
        stale_grub_cfg = """
menuentry 'Ubuntu' $menuentry_id_option 'gnulinux-simple' {
    linux /boot/vmlinuz-7.3.0-10-aurora root=UUID=1
}
"""
        self.assertEqual(
            self.clean(KERNELS, '7.4.0-aurora16',
                       files={'/boot/grub/grub.cfg': stale_grub_cfg}),
            (0, ['linux-image-7.4.0-aurora9']),
        )

    def test_update_aura_dtbs_keeps_referenced_kernel(self):
        # /etc/default/update-aura DTBS=/usr/lib/modules/<rel>/dtb keeps <rel>.
        self.assertEqual(
            self.clean(KERNELS, '7.4.0-aurora16',
                       files={'/etc/default/update-aura': 'DTBS=/usr/lib/modules/7.3.0-10-aurora/dtb\n'}),
            (0, ['linux-image-7.4.0-aurora9']),
        )
        # Legacy /etc/default/update-m1n1 is respected unless overridden by /etc/default/update-aura.
        self.assertEqual(
            self.clean(KERNELS, '7.4.0-aurora16',
                       files={'/etc/default/update-m1n1': 'DTBS="/usr/lib/modules/7.3.0-10-aurora/dtb/apple/*.dtb"\n'}),
            (0, ['linux-image-7.4.0-aurora9']),
        )
        self.assertEqual(
            self.clean(KERNELS, '7.4.0-aurora16',
                       files={
                           '/etc/default/update-m1n1': 'DTBS=/usr/lib/modules/7.3.0-10-aurora/dtb\n',
                           '/etc/default/update-aura': 'unset DTBS\n',
                       }),
            (0, ['linux-image-7.4.0-aurora9', 'linux-image-7.3.0-10-aurora']),
        )
        # Dynamic DTBS fails closed.
        status, purged = self.clean(
            KERNELS, '7.4.0-aurora16',
            files={'/etc/default/update-aura': 'DTBS="$CUSTOM_DTBS"\n'},
        )
        self.assertNotEqual(status, 0)
        self.assertEqual(purged, [])

    def test_manually_installed_kernel_stays_and_apt_mark_failure_stops(self):
        # Manually installed image (apt-mark manual) stays along with its headers.
        self.assertEqual(
            self.clean(KERNELS, '7.4.0-aurora16',
                       headers=['linux-headers-7.3.0-10-aurora', 'linux-headers-7.4.0-aurora9'],
                       manual=['linux-image-7.3.0-10-aurora']),
            (0, ['linux-image-7.4.0-aurora9', 'linux-headers-7.4.0-aurora9']),
        )
        # Manually installed headers alone stay even when the auto image is purged.
        self.assertEqual(
            self.clean(KERNELS, '7.4.0-aurora16',
                       headers=['linux-headers-7.4.0-aurora9'],
                       manual=['linux-headers-7.4.0-aurora9']),
            (0, ['linux-image-7.4.0-aurora9', 'linux-image-7.3.0-10-aurora']),
        )
        # If apt-mark fails, refuse to purge anything.
        status, purged = self.clean(KERNELS, '7.4.0-aurora16', apt_mark_fail=True)
        self.assertNotEqual(status, 0)
        self.assertEqual(purged, [])

    def test_apt_preferences_pin_keeps_kernel_while_blanket_pin_does_not(self):
        aurora_pref = (ROOT / 'packages/aurora-archive-keyring/aurora.pref').read_text()
        # Aurora's own blanket Package: * pin does not block normal cleanup.
        self.assertEqual(
            self.clean(KERNELS, '7.4.0-aurora16',
                       files={'/etc/apt/preferences.d/aurora.pref': aurora_pref}),
            (0, ['linux-image-7.4.0-aurora9', 'linux-image-7.3.0-10-aurora']),
        )
        # Exact, glob, and regex positive pins protect the matching kernel.
        for pkg_line in (
            'Package: linux-image-7.3.0-10-aurora',
            'Package: linux-image-7.3.*',
            'Package: linux-image-7.3.0-10-aurora:arm64',
            'Package: linux-image-7.3.0-10-aurora:any',
            'Package: linux-image-7.3.*:arm64',
            'Package: linux-image-dummy\n linux-image-7.3.0-10-aurora',
            r'Package: /linux-image-7\.3\..*/',
        ):
            with self.subTest(pkg_line):
                pref = f'{pkg_line}\nPin: release *\nPin-Priority: 1001\n'
                self.assertEqual(
                    self.clean(KERNELS, '7.4.0-aurora16',
                               files={
                                   '/etc/apt/preferences.d/aurora.pref': aurora_pref,
                                   '/etc/apt/preferences.d/stay-73.pref': pref,
                               }),
                    (0, ['linux-image-7.4.0-aurora9']),
                )
        pref = 'Package: linux-image-7.3.*:amd64\nPin: release *\nPin-Priority: 1001\n'
        self.assertEqual(
            self.clean(KERNELS, '7.4.0-aurora16', files={'/etc/apt/preferences.d/foreign.pref': pref}),
            (0, ['linux-image-7.4.0-aurora9', 'linux-image-7.3.0-10-aurora']),
        )
        # Negative pin and invalid preferences.d filename (e.g. .dpkg-old) do not protect.
        self.assertEqual(
            self.clean(KERNELS, '7.4.0-aurora16',
                       files={
                           '/etc/apt/preferences.d/forbid.pref': 'Package: linux-image-7.3.0-10-aurora\nPin: release *\nPin-Priority: -1\n',
                           '/etc/apt/preferences.d/stay-73.pref.dpkg-old': 'Package: linux-image-7.3.0-10-aurora\nPin: release *\nPin-Priority: 1001\n',
                       }),
            (0, ['linux-image-7.4.0-aurora9', 'linux-image-7.3.0-10-aurora']),
        )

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
        self.assertIn('multi-user.target.wants/aurora-boot-kernel.service', rules)
        unit = (BOOT / 'aurora-boot-kernel.service').read_text()
        self.assertIn('ExecStart=/usr/libexec/aurora-old-kernels --record', unit)
        self.assertIn('ConditionPathExists=/etc/aurora/image-layout', unit)
        self.assertNotIn('[Install]', unit)
        postinst = (BOOT / 'aurora-boot.postinst').read_text()
        self.assertIn('/usr/libexec/aurora-old-kernels --record', postinst)


if __name__ == '__main__':
    unittest.main()
