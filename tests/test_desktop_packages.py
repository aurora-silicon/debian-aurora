"""Verify desktop profile package selections in scripts/build-image."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
BUILD_IMAGE = (ROOT / 'scripts/build-image').read_text()


def desktop_packages(desktop):
    match = re.search(
        r'(?ms)^  ' + re.escape(desktop) + r'\).*?packages\+=\((.*?)\);;$',
        BUILD_IMAGE,
    )
    assert match, desktop
    return match.group(1).split()


class DesktopPackageTests(unittest.TestCase):
    def test_gnome_ships_extensions_app(self):
        gnome = desktop_packages('gnome')
        kde = desktop_packages('kde')
        base = re.search(r'(?ms)^packages=\((.*?)\)\n', BUILD_IMAGE).group(1).split()
        self.assertIn('gnome-extensions-app', gnome)
        self.assertNotIn('gnome-extensions-app', kde)
        self.assertNotIn('gnome-extensions-app', base)

    def test_desktops_ship_flatpak_store_backends_and_notify_send(self):
        gnome = desktop_packages('gnome')
        kde = desktop_packages('kde')
        self.assertIn('gnome-software-plugin-flatpak', gnome)
        self.assertIn('plasma-discover-backend-flatpak', kde)
        self.assertIn('libnotify-bin', gnome)
        self.assertIn('libnotify-bin', kde)


if __name__ == '__main__':
    unittest.main()
