"""libfprint-2-2 must guard unpatched fprintd via Breaks, not a circular Depends."""
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


def parse_stanzas(path):
    stanzas = []
    for block in path.read_text().strip().split('\n\n'):
        fields = {}
        key = None
        for line in block.splitlines():
            if line[:1] in (' ', '\t') and key:
                fields[key] += '\n' + line.strip()
            elif ':' in line:
                key, _, value = line.partition(':')
                fields[key] = value.strip()
        stanzas.append(fields)
    return stanzas


class LibfprintFprintdDependencyTests(unittest.TestCase):
    def test_libfprint_uses_breaks_not_circular_fprintd_depends(self):
        stanzas = parse_stanzas(ROOT / 'packages/libfprint/debian/control')
        lib = next(s for s in stanzas if s.get('Package') == 'libfprint-2-2')
        depends = lib.get('Depends', '')
        breaks = lib.get('Breaks', '')
        self.assertNotIn('fprintd', depends)
        self.assertIn('fprintd (<< 1.94.5-4+aurora2)', breaks)

    @unittest.skipUnless(shutil.which('dpkg'), 'requires dpkg')
    def test_breaks_version_rejects_unpatched_and_accepts_aurora2(self):
        for old in ('1.94.5-4', '1.94.5-4+aurora1'):
            self.assertEqual(
                subprocess.run(['dpkg', '--compare-versions', old, 'lt', '1.94.5-4+aurora2']).returncode,
                0,
                old,
            )
        self.assertEqual(
            subprocess.run(['dpkg', '--compare-versions', '1.94.5-4+aurora2', 'ge', '1.94.5-4+aurora2']).returncode,
            0,
        )


if __name__ == '__main__':
    unittest.main()
