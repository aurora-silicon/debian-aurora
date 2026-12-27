"""Keep KDE's reminder service on demand for an empty profile only."""

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

PACKAGE = Path(__file__).resolve().parents[1] / 'packages/aurora-system-fixes'
SERVICE = 'app-org.kde.kalendarac@autostart.service'
WATCH = 'aurora-first-calendar.path'


class CalendarReminders(unittest.TestCase):
    def test_watches_only_during_the_session(self):
        unit = (PACKAGE / 'calendar-reminders.conf').read_text().splitlines()
        path = (PACKAGE / WATCH).read_text().splitlines()
        self.assertIn(f'Wants={WATCH}', unit)
        self.assertIn('PartOf=graphical-session.target', path)
        self.assertIn(f'Unit={SERVICE}', path)
        self.assertNotIn('[Service]', unit)
        for directory in ('%E/akonadi', '%D/akonadi'):
            self.assertIn(f'ConditionPathExists=|{directory}', unit)
            self.assertIn(f'ConditionPathExists=!{directory}', path)
        self.assertEqual([x for x in path if x.startswith('PathChanged=')],
                         ['PathChanged=%E/akonadi/akonadiserverrc'])
        self.assertIn('ConditionPathExists=!%E/kalendaracrc', path)
        self.assertFalse(any(line.startswith('PathExists=') for line in path))

    @unittest.skipUnless(shutil.which('systemd-analyze'), 'requires systemd-analyze')
    def test_login_with_and_without_existing_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            unit = (PACKAGE / 'calendar-reminders.conf').read_text()
            conditions = [line.replace('%E', tmp + '/config').replace('%D', tmp + '/data')
                          .replace('/etc/xdg/', tmp + '/system/')
                          for line in unit.splitlines() if line.startswith('Condition')]

            def eligible():
                result = subprocess.run(['systemd-analyze', 'condition', *conditions],
                                        capture_output=True, text=True)
                self.assertIn(result.returncode, (0, 1), result.stderr)
                return result.returncode == 0

            self.assertFalse(eligible())
            for name in ('config/akonadi', 'data/akonadi', 'config/kalendaracrc',
                         'config/korganizerrc', 'config/kmail2rc',
                         'config/autostart/org.kde.kalendarac.desktop',
                         'system/kalendaracrc', 'system/akonadi/agentsrc'):
                with self.subTest(name=name):
                    item = home / name
                    item.parent.mkdir(parents=True, exist_ok=True)
                    item.touch()
                    self.assertTrue(eligible())
                    item.unlink()
