"""Plasma Setup suppresses Plasma Welcome's update window during first boot."""
from pathlib import Path
import unittest

PACKAGE = Path(__file__).resolve().parents[1] / 'packages/plasma-setup/debian'
PATCH = PACKAGE / 'patches/0004-suppress-plasma-welcome-update-page.patch'


class PlasmaSetupWelcomeTests(unittest.TestCase):
    def test_tmpfiles_suppresses_plasma_welcome_update_page(self):
        series = (PACKAGE / 'patches/series').read_text().splitlines()
        self.assertIn(PATCH.name, series)
        patch = PATCH.read_text()
        self.assertIn('files/plasma-setup-tmpfiles.conf.in', patch)
        self.assertIn(
            '+f /run/plasma-setup/.config/plasma-welcomerc - - - - '
            '[General]\\nLastSeenVersion=6.4.2\\nShowUpdatePage=false\n',
            patch,
        )


if __name__ == '__main__':
    unittest.main()
