"""Plasma Setup's keyboard choice reaches /etc/default/keyboard on Debian."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

PACKAGE = Path(__file__).resolve().parents[1] / 'packages/plasma-setup/debian'
HELPER = PACKAGE / 'plasma-setup-set-debian-keyboard'
IMAGE = '# KEYBOARD CONFIGURATION FILE\n\nXKBMODEL="pc105"\nXKBLAYOUT="us"\nXKBVARIANT=""\nXKBOPTIONS=""\n\nBACKSPACE="guess"\n'


class KeyboardHelperTests(unittest.TestCase):
    def run_helper(self, text, *arguments):
        with tempfile.TemporaryDirectory() as temporary:
            file = Path(temporary) / 'keyboard'
            file.write_text(text)
            result = subprocess.run(['sh', str(HELPER), *arguments], capture_output=True, text=True,
                                    env=dict(os.environ, AURORA_DEBIAN_KEYBOARD=str(file)))
            self.assertEqual([p.name for p in Path(temporary).iterdir()], ['keyboard'])
            return result.returncode, file.read_text()

    def test_the_choice_replaces_the_images_keyboard(self):
        status, text = self.run_helper(IMAGE, 'de', 'nodeadkeys', '')
        self.assertEqual(status, 0)
        self.assertEqual(text, IMAGE.replace('"us"', '"de"').replace('VARIANT=""', 'VARIANT="nodeadkeys"'))

    def test_indented_duplicates_cannot_override_the_choice(self):
        comment = '  # XKBLAYOUT="fr"\n'
        stale = '   XKBLAYOUT="us"\n\tXKBVARIANT=""\n \tXKBOPTIONS=""\n'
        choice = ('de', 'nodeadkeys', 'compose:ralt')
        status, text = self.run_helper(IMAGE + comment + stale, *choice)
        self.assertEqual(status, 0)
        expected = IMAGE.replace('"us"', '"de"').replace('VARIANT=""', 'VARIANT="nodeadkeys"')
        expected = expected.replace('OPTIONS=""', 'OPTIONS="compose:ralt"') + comment
        self.assertEqual(text, expected)
        self.assertEqual(self.run_helper(text, *choice), (0, expected))

    def test_missing_settings_are_added(self):
        status, text = self.run_helper('XKBMODEL="pc105"\n', 'fr', '', 'compose:ralt')
        self.assertEqual(status, 0)
        self.assertEqual(sorted(text.split()), ['XKBLAYOUT="fr"', 'XKBMODEL="pc105"', 'XKBOPTIONS="compose:ralt"',
                                                'XKBVARIANT=""'])

    def test_anything_but_keyboard_names_is_refused(self):
        for arguments in (('de"; reboot #', '', ''), ('', '', ''), ('de', ''), ('de\nX=1', '', '')):
            with self.subTest(arguments):
                status, text = self.run_helper(IMAGE, *arguments)
                self.assertNotEqual(status, 0)
                self.assertEqual(text, IMAGE)

    def test_keyboard_rows_activate_on_return_and_keypad_enter(self):
        name = '0005-keyboard-activate-on-return.patch'
        self.assertIn(name, (PACKAGE / 'patches/series').read_text().splitlines())
        patch = (PACKAGE / 'patches' / name).read_text()
        self.assertIn('modules/keyboard/contents/ui/main.qml', patch)
        self.assertIn('component LayoutDelegate: ItemDelegate', patch)
        self.assertIn('event.key === Qt.Key_Return || event.key === Qt.Key_Enter', patch)
        self.assertIn('if (!event.isAutoRepeat)', patch)
        self.assertIn('delegate.click()', patch)

    def test_the_package_ships_and_calls_it(self):
        self.assertIn('usr/libexec', (PACKAGE / 'plasma-setup.install').read_text())
        patch = (PACKAGE / 'patches/0003-store-the-keyboard-in-etc-default-keyboard.patch').read_text()
        self.assertEqual(patch.count('/usr/libexec/plasma-setup-set-debian-keyboard'), 2)
        self.assertIn('0003-store-the-keyboard-in-etc-default-keyboard.patch',
                      (PACKAGE / 'patches/series').read_text())


if __name__ == '__main__':
    unittest.main()
