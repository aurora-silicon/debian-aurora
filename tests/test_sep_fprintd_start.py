#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""fprintd answers on every Mac, and stays resident only with a reader."""
import pathlib
import re
import shlex
import subprocess
import tempfile
import unittest


PACKAGE = pathlib.Path(__file__).resolve().parents[1] / 'packages/aurora-sep'


def settings(name):
    lines = (PACKAGE / name).read_text().splitlines()
    return [line.split('=', 1) for line in lines if '=' in line and not line.startswith('#')]


class FprintdStart(unittest.TestCase):
    def test_nothing_keeps_fprintd_from_starting(self):
        # dbus-daemon makes the caller wait 25 s for a unit that was skipped or failed.
        for name in ('fprintd-aurora.conf', 'fprintd-no-timeout.conf.in'):
            for key, _ in settings(name):
                self.assertNotRegex(key, '^(ExecCondition|ExecStartPre|Requires|Requisite|BindsTo|Condition.*|Assert.*)$')

    def test_resident_only_with_a_reader(self):
        # Fill in fprintd's path the way debian/rules does.
        fill = re.search(r"sed '(.*@FPRINTD@.*)' fprintd-no-timeout", (PACKAGE / 'debian/rules').read_text())[1]
        dropin = subprocess.run(['sed', fill, PACKAGE / 'fprintd-no-timeout.conf.in'],
                                check=True, capture_output=True, text=True).stdout
        command = re.findall('^ExecStart=(.+)$', dropin, re.M)[-1]
        with tempfile.TemporaryDirectory() as tmp:
            sensor, fprintd = pathlib.Path(tmp, 'sensor'), pathlib.Path(tmp, 'fprintd')
            fprintd.write_text('#!/bin/sh\necho "started $*"\n')
            fprintd.chmod(0o755)
            command = command.replace('/usr/libexec/aurora-sep-sensor-present', str(sensor))
            command = command.replace('/usr/libexec/fprintd', str(fprintd))
            for status, expected in ((0, 'started --no-timeout'), (1, 'started')):
                with self.subTest(status=status):
                    sensor.write_text(f'#!/bin/sh\nexit {status}\n')
                    sensor.chmod(0o755)
                    proc = subprocess.run(shlex.split(command), check=True, capture_output=True, text=True)
                    self.assertEqual(proc.stdout.strip(), expected)


if __name__ == '__main__':
    unittest.main()
