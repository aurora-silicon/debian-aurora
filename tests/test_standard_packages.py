"""Debian's standard system in the images."""
import pathlib
import re
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / 'scripts/standard-packages'


def run(index):
    return subprocess.run([str(SCRIPT)], input=index, capture_output=True, text=True)


def stanza(name, priority):
    return f'Package: {name}\nVersion: 1\nPriority: {priority}\nDescription: about Priority: standard\n'


class StandardPackagesTests(unittest.TestCase):
    def test_takes_only_priority_standard(self):
        index = '\n'.join([stanza(f'std{i}', 'standard') for i in range(20)] +
                          [stanza('bash', 'required'), stanza('gimp', 'optional')])
        self.assertEqual(run(index).stdout.split(), sorted(f'std{i}' for i in range(20)))

    def test_refuses_a_broken_index(self):
        result = run(stanza('wget', 'standard'))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('only 1 packages', result.stderr)

    def test_build_installs_them_and_keeps_their_units_on(self):
        build = (ROOT / 'scripts/build-image').read_text()
        self.assertLess(build.index('scripts/standard-packages'), build.index('"$recommends" "${packages[@]}"'))
        preset = (ROOT / 'packages/aurora-boot/preset/81-aurora-image-enable.preset').read_text()
        enabled = re.findall(r'(?m)^enable (\S+)$', preset)
        for unit in ('anacron.timer', 'anacron.service', 'apt-listchanges.timer', 'wtmpdb-update-boot.service', 'man-db.timer'):
            self.assertIn(unit, enabled)


if __name__ == '__main__':
    unittest.main()
