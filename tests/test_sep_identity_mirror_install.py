#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the SEP package hook with synthetic sysfs and a stub systemctl."""
import pathlib
import subprocess
import tempfile
import unittest


PACKAGE = pathlib.Path(__file__).resolve().parents[1] / 'packages/aurora-sep'


class Install(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = pathlib.Path(tmp.name)
        self.systemd = root / 'systemd'
        self.diag = root / 'devices/fake.sep/diag/os_identity'
        script = (PACKAGE / 'debian/postinst').read_text()
        self.policy = root / 'policy-rc.d'
        script = script.replace('/usr/sbin/policy-rc.d', str(self.policy))
        self.script = script.replace('/run/systemd/system', str(self.systemd))
        self.script = self.script.replace('/sys/bus/platform/devices/', str(root / 'devices') + '/')

    def check_calls(self, expected, fail='', action='configure', root=''):
        stub = 'systemctl() { echo "$*" >&3; [ "$2" != "$FAIL" ]; }\nexec 3>&1\n'
        for previous in ('', '1.29'):
            with self.subTest(previous=previous, fail=fail):
                proc = subprocess.run(['sh', '-c', stub + self.script, 'postinst', action, previous],
                                      env={'FAIL': fail, 'DPKG_ROOT': root}, capture_output=True, text=True)
                self.assertEqual(proc.returncode, int(bool(fail)), proc.stderr)
                self.assertEqual(proc.stdout.splitlines(), expected)

    def test_offline_and_no_driver(self):
        self.systemd.mkdir()
        self.check_calls(['--system daemon-reload'])
        self.systemd.rmdir()
        self.diag.parent.mkdir(parents=True)
        self.diag.touch()
        self.check_calls([])
        self.systemd.mkdir()
        self.check_calls([], root='/mnt')
        self.check_calls([], action='abort-upgrade')

    def test_refresh_before_reboot_without_existing_mirror(self):
        self.systemd.mkdir()
        self.diag.parent.mkdir(parents=True)
        self.diag.touch()
        expected = ['--system daemon-reload', '--system start aurora-sep-identity-mirror.service']
        self.check_calls(expected)
        self.check_calls(expected[:1], 'daemon-reload')
        self.check_calls(expected, 'start')

    def test_policy_can_decline_start(self):
        self.systemd.mkdir()
        self.diag.parent.mkdir(parents=True)
        self.diag.touch()
        self.policy.write_text('#!/bin/sh\nexit 101\n')
        self.policy.chmod(0o755)
        self.check_calls(['--system daemon-reload'])
