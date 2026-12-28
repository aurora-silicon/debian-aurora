"""scripts/check-boot-pins.py: an image must carry the pinned U-Boot and kernel.

On 20 Dec images were built from a snapshot that still served the previous
uboot-aurora (2026.07.aurora15-2, U-Boot g2b7cca5b) after the pin moved to
aurora16-1 (e03891d1); nothing failed. These cases pin that down.
"""
from pathlib import Path
import gzip
import importlib.util
import json
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/check-boot-pins.py'


def load():
    spec = importlib.util.spec_from_file_location('check_boot_pins', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


pins = load()
UBOOT = pins.recipe_version('uboot-aurora')
KERNEL = pins.recipe_version('linux-aurora')
COMMIT = pins.pinned_uboot_commit()


def status(packages):
    return '\n\n'.join(
        f'Package: {name}\nStatus: {state}\nArchitecture: arm64\nVersion: {version}\n'
        f'Description: test\n continuation: line\n'
        for name, version, state in packages) + '\n'


def stage2(*members, trees=2):
    """aura, then FDTs, then gzip members: the shape update-aura composes."""
    fdt = b'\xd0\x0d\xfe\xed' + (64).to_bytes(4, 'big') + bytes(56)
    return b'aura' + bytes(60) + fdt * trees + b''.join(gzip.compress(m) for m in members)


def banner(commit):
    return (b'\0junk\0U-Boot 2026.07-aurora-src.20261220101010-g' + commit[:12].encode() +
            b' (Dec 20 2026 - 10:10:10 +0000)\0more')


class Packages(unittest.TestCase):
    def root(self, packages):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / 'var/lib/dpkg'
        path.mkdir(parents=True)
        (path / 'status').write_text(status(packages))
        return tmp.name

    def test_pinned_versions_pass(self):
        root = self.root([('uboot-aurora', UBOOT, 'install ok installed'),
                          ('linux-image-aurora', KERNEL, 'install ok installed')])
        self.assertEqual(pins.check_packages(root),
                         {'uboot-aurora': UBOOT, 'linux-image-aurora': KERNEL})
        self.assertEqual(pins.main(['--root', root]), 0)

    def test_older_uboot_fails(self):
        root = self.root([('uboot-aurora', '2026.07.aurora15-2', 'install ok installed'),
                          ('linux-image-aurora', KERNEL, 'install ok installed')])
        with self.assertRaisesRegex(pins.Mismatch, 'uboot-aurora 2026.07.aurora15-2 is installed'):
            pins.check_packages(root)
        self.assertEqual(pins.main(['--root', root]), 1)

    def test_older_kernel_fails_except_on_edge(self):
        root = self.root([('uboot-aurora', UBOOT, 'install ok installed'),
                          ('linux-image-aurora', '7.3.0-1', 'install ok installed')])
        with self.assertRaisesRegex(pins.Mismatch, 'linux-image-aurora 7.3.0-1'):
            pins.check_packages(root)
        # Edge installs the kernel its signed record names; edge.py checks it.
        self.assertEqual(pins.check_packages(root, edge=True), {'uboot-aurora': UBOOT, 'linux-image-aurora': '7.3.0-1'})

    def test_missing_or_removed_package_fails(self):
        root = self.root([('uboot-aurora', UBOOT, 'deinstall ok config-files'),
                          ('linux-image-aurora', KERNEL, 'install ok installed')])
        with self.assertRaisesRegex(pins.Mismatch, 'uboot-aurora is not installed'):
            pins.check_packages(root)


class BootBin(unittest.TestCase):
    def path(self, data):
        tmp = tempfile.NamedTemporaryFile(delete=False)
        self.addCleanup(Path(tmp.name).unlink)
        tmp.write(data)
        tmp.close()
        return tmp.name

    def test_pinned_commit_passes(self):
        path = self.path(stage2(banner(COMMIT)))
        self.assertIn('-g' + COMMIT[:12], pins.check_boot_bin(path))
        self.assertEqual(pins.main(['--boot-bin', path]), 0)

    def test_banner_in_a_later_member(self):
        path = self.path(stage2(b'no banner here', banner(COMMIT)))
        self.assertIn(COMMIT[:12], pins.check_boot_bin(path))

    def test_old_uboot_fails(self):
        path = self.path(stage2(banner('2b7cca5b0000000000000000000000000000dead')))
        with self.assertRaisesRegex(pins.Mismatch, 'built from 2b7cca5b0000'):
            pins.check_boot_bin(path)
        self.assertEqual(pins.main(['--boot-bin', path]), 1)

    def test_no_uboot_fails(self):
        with self.assertRaisesRegex(pins.Mismatch, 'no U-Boot banner'):
            pins.check_boot_bin(self.path(stage2(b'not u-boot')))
        with self.assertRaisesRegex(pins.Mismatch, 'no U-Boot banner'):
            pins.check_boot_bin(self.path(b'aura without trees'))

    def test_banner_without_commit_fails(self):
        data = stage2(b'U-Boot 2026.07 (Dec 20 2026 - 10:10:10 +0000)')
        with self.assertRaisesRegex(pins.Mismatch, 'names no source commit'):
            pins.check_boot_bin(self.path(data))


class Wiring(unittest.TestCase):
    def test_build_image_runs_both_checks(self):
        text = (ROOT / 'scripts/build-image').read_text()
        self.assertIn('check-boot-pins.py" --root "$mountroot"', text)
        self.assertIn('check-boot-pins.py" --boot-bin "$mountroot/boot/efi/m1n1/boot.bin"', text)
        self.assertIn('check-boot-pins.py" --boot-bin "$root/out/$profile-installer/esp/m1n1/boot.bin"', text)

    def test_recipes_and_sources_agree(self):
        sources = json.loads((ROOT / 'sources.json').read_text())
        self.assertRegex(sources['uboot-aurora']['commit'], r'^[0-9a-f]{40}$')
        self.assertTrue(UBOOT and KERNEL)


if __name__ == '__main__':
    unittest.main()
