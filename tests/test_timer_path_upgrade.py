# SPDX-License-Identifier: MIT
"""aurora-sep and aurora-platform must not stop active timer/path units on upgrade."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]


def dh_installsystemd_invocations(rules_path: Path) -> list[str]:
    text = rules_path.read_text()
    joined = re.sub(r'\\\n\s*', ' ', text)
    return [
        line.strip()
        for line in joined.splitlines()
        if re.match(r'^\s+dh_installsystemd(?:\s|$)', line)
    ]


class TimerPathUpgradeTests(unittest.TestCase):
    def test_aurora_sep_does_not_stop_units_on_upgrade(self):
        rules = ROOT / 'packages/aurora-sep/debian/rules'
        calls = dh_installsystemd_invocations(rules)
        self.assertEqual(len(calls), 2)
        for call in calls:
            self.assertIn('--no-start', call)
            self.assertIn('--no-stop-on-upgrade', call)
        joined = ' '.join(calls)
        for unit in ('aurora-sep.timer', 'aurora-sep-greeter-fingerprint.service'):
            self.assertIn(unit, joined)

    def test_aurora_platform_does_not_stop_units_on_upgrade(self):
        rules = ROOT / 'packages/aurora-platform/debian/rules'
        calls = dh_installsystemd_invocations(rules)
        self.assertEqual(len(calls), 3)
        for call in calls:
            self.assertIn('--no-start', call)
            self.assertIn('--no-stop-on-upgrade', call)
        joined = ' '.join(calls)
        for unit in (
            'aurora-firstboot.service',
            'aurora-initrd-keymap.path',
            'aurora-power-budget.service',
            'aurora-power-modes.service',
            'aurora-secboot-adopt.service',
        ):
            self.assertIn(unit, joined)


if __name__ == '__main__':
    unittest.main()
