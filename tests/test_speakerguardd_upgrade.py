# SPDX-License-Identifier: MIT
"""speakerguardd-v2 and aurora-speaker-upgrade must not stop running units on upgrade."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]


def dh_installsystemd_invocations(rules_path: Path) -> list[str]:
    text = rules_path.read_text()
    # Join Makefile line continuations before inspecting recipe commands.
    joined = re.sub(r'\\\n\s*', ' ', text)
    return [
        line.strip()
        for line in joined.splitlines()
        if re.match(r'^\s+dh_installsystemd(?:\s|$)', line)
    ]


class SpeakerguarddUpgradeTests(unittest.TestCase):
    def test_speakerguardd_v2_does_not_stop_units_on_upgrade(self):
        rules = ROOT / 'packages/speakerguardd-v2/debian/rules'
        calls = dh_installsystemd_invocations(rules)
        self.assertEqual(len(calls), 2)
        for call in calls:
            self.assertIn('--no-start', call)
            self.assertIn('--no-stop-on-upgrade', call)
        joined = ' '.join(calls)
        for unit in (
            'speakerguardd-v2.service',
            'speakerguardd-v2-mic.service',
            'speakerguardd-v2-seat.path',
            'speakerguardd-v2-sleep.service',
            'speakerguardd-v2-provision.service',
            'speakerguardd-v2-selfcheck.service',
            'speakerguardd-v2-switchtest.service',
            'speakerguardd-v2-seat.service',
        ):
            self.assertIn(unit, joined)

    def test_aurora_speaker_upgrade_does_not_stop_unit_on_upgrade(self):
        rules = ROOT / 'packages/aurora-speaker-upgrade/debian/rules'
        calls = dh_installsystemd_invocations(rules)
        self.assertEqual(len(calls), 1)
        self.assertIn('--no-start', calls[0])
        self.assertIn('--no-stop-on-upgrade', calls[0])
        self.assertIn('aurora-speaker-upgrade.service', calls[0])

    def test_audio_packages_depend_on_spa_lv2_modules_extra(self):
        for pkg in ('aurora-audio', 'speakerguardd-v2'):
            control = (ROOT / 'packages' / pkg / 'debian' / 'control').read_text()
            self.assertIn('libspa-0.2-modules-extra', control)

    def test_speakerguardd_v2_postinst_restarts_synchronously(self):
        postinst = (ROOT / 'packages/speakerguardd-v2/debian/postinst').read_text()
        self.assertNotIn('--no-block', postinst)
        self.assertIn('systemctl try-restart speakerguardd-v2.service', postinst)
        self.assertIn('lt-nl "1.0.0~alpha.2-19"', postinst)
        self.assertIn('systemctl restart speakerguardd-v2.service', postinst)


if __name__ == '__main__':
    unittest.main()
