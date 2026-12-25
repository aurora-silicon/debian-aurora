"""A power loss during an update must not leave Stage 2 behind the kernel."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

DEBIAN = Path(__file__).resolve().parents[1] / 'packages/update-aura/debian'
LIBEXEC = '/usr/libexec/aurora/aurora-stage2-due'
STATE = '/var/lib/update-aura/stage2-due'


class Stage2DueTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.due = self.root / 'state/stage2-due'
        self.calls = self.root / 'calls'
        self.tools = self.root / 'bin'
        self.tools.mkdir()
        # The stubs note whether Stage 2 was due when they were called.
        note = 'if [ -e "$AURORA_STAGE2_DUE" ]; then d=due; else d=-; fi; echo "${0##*/} $d" >> "$CALLS"\n'
        self.tool('uname', 'echo "${ARCH:-aarch64}"\n')
        self.tool('dpkg-trigger', note + 'exit "${TRIGGER_RC:-0}"\n')
        self.tool('update-aura', note + '[ -z "${POWER_LOSS:-}" ] || kill -9 "$PPID"\nexit "${UPDATE_RC:-0}"\n')
        self.script('aurora-stage2-due', self.root / 'aurora-stage2-due')
        for name in ('postinst.d', 'postrm.d'):
            (self.root / name).mkdir()
            self.script('zz-aurora-update-aura', self.root / name / 'hook')
        self.script('update-aura.postinst', self.root / 'postinst')

    def tool(self, name, body):
        path = self.tools / name
        path.write_text('#!/bin/sh\n' + body)
        path.chmod(0o755)

    def script(self, name, path):
        text = (DEBIAN / name).read_text()
        for old, new in ((LIBEXEC, self.root / 'aurora-stage2-due'), (STATE, self.due),
                         ('/usr/bin/update-aura', self.tools / 'update-aura'),
                         ('/boot/grub/grub.cfg', self.root / 'no-grub.cfg'),
                         ('/etc/', f'{self.root}/etc/')):
            text = text.replace(str(old), str(new))
        path.write_text(text)
        path.chmod(0o755)

    def run_script(self, name, *args, **env):
        self.calls.write_text('')
        result = subprocess.run(
            [self.root / name, *args], capture_output=True, text=True, check=False,
            env=dict(os.environ, PATH=f'{self.tools}:{os.environ["PATH"]}', CALLS=str(self.calls),
                     AURORA_STAGE2_DUE=str(self.due), **env))
        return result.returncode, self.calls.read_text().splitlines()

    def kernel_postinst(self, **env):
        return self.run_script('postinst.d/hook', DPKG_MAINTSCRIPT_PACKAGE='linux-image-7.4.0',
                               DPKG_MAINTSCRIPT_NAME='postinst', **env)

    def test_normal_update_leaves_nothing_due(self):
        self.assertEqual(self.kernel_postinst(), (0, ['dpkg-trigger due']))
        self.assertTrue(self.due.exists())
        self.assertEqual(self.run_script('postinst', 'triggered', '/usr/lib/aurora-boot'), (0, ['update-aura due']))
        self.assertFalse(self.due.exists())

    def test_power_loss_in_the_trigger_is_finished_at_boot(self):
        self.kernel_postinst()
        status, calls = self.run_script('postinst', 'triggered', '/usr/lib/aurora-boot', POWER_LOSS='1')
        self.assertEqual((status, calls), (-9, ['update-aura due']))
        self.assertTrue(self.due.exists())
        # Power goes again during the repair, then the repair is refused, then it works.
        self.assertEqual(self.run_script('aurora-stage2-due', POWER_LOSS='1')[0], -9)
        self.assertTrue(self.due.exists())
        self.assertEqual(self.run_script('aurora-stage2-due', UPDATE_RC='1'), (1, ['update-aura due']))
        self.assertTrue(self.due.exists())
        self.assertEqual(self.run_script('aurora-stage2-due'), (0, ['update-aura due']))
        self.assertFalse(self.due.exists())

    def test_dpkg_configure_asks_for_the_lost_trigger_again(self):
        self.assertEqual(self.run_script('postinst', 'configure', '20261023-22'), (0, []))
        self.kernel_postinst()
        self.assertEqual(self.run_script('postinst', 'configure', '20261023-22', ARCH='x86_64'), (0, []))
        self.assertEqual(self.run_script('postinst', 'configure', '20261023-22'), (0, ['dpkg-trigger due']))
        self.assertTrue(self.due.exists())

    def test_refusal_in_the_transaction_is_not_repeated_at_every_boot(self):
        self.kernel_postinst()
        self.assertEqual(self.run_script('postinst', 'triggered', 'x', UPDATE_RC='1'), (0, ['update-aura due']))
        self.assertFalse(self.due.exists())

    def test_direct_runs_are_covered_too(self):
        self.assertEqual(self.kernel_postinst(TRIGGER_RC='1'), (0, ['dpkg-trigger due', 'update-aura due']))
        self.assertFalse(self.due.exists())
        self.assertEqual(self.run_script('postrm.d/hook'), (0, ['update-aura due']))
        self.assertFalse(self.due.exists())
        self.run_script('postrm.d/hook', POWER_LOSS='1')
        self.assertTrue(self.due.exists())

    def test_an_unwritable_state_directory_does_not_stop_the_update(self):
        (self.root / 'state').write_text('a file, so mkdir fails for root too')
        self.assertEqual(self.kernel_postinst(), (0, ['dpkg-trigger -']))

    def test_mark_precedes_the_boot_menu_and_the_unit_runs_only_when_due(self):
        self.assertLess('zz-aurora-update-aura', 'zz-update-grub')
        unit = (DEBIAN / 'aurora-stage2-due.service').read_text()
        self.assertIn(f'ConditionPathExists={STATE}\n', unit)
        self.assertIn(f'ExecStart={LIBEXEC}\n', unit)
        self.assertRegex(unit, r'After=.*multi-user\.target aurora-stage2-commit\.service')
        self.assertIn('enable aurora-stage2-due.service\n', (DEBIAN / '90-aurora-stage2.preset').read_text())


if __name__ == '__main__':
    unittest.main()
