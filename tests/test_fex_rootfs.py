"""Validate fex-emu-rootfs-debian packaging, validator, and build integration."""
import importlib.util
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / 'packages/fex-emu-rootfs-debian'
sys.path.insert(0, str(ROOT / 'scripts'))
import recipe as recipe_mod  # noqa: E402


def load_validator():
    spec = importlib.util.spec_from_file_location('validate_rootfs', PKG / 'debian/validate-rootfs.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_elf64(machine=62, *, dynamic=False):
    header = bytearray(64)
    header[0:4] = b'\x7fELF'
    header[4] = 2  # ELFCLASS64
    header[5] = 1  # ELFDATA2LSB
    struct.pack_into('<H', header, 18, machine)
    if dynamic:
        struct.pack_into('<Q', header, 32, 64)   # e_phoff
        struct.pack_into('<HH', header, 54, 56, 1)  # e_phentsize, e_phnum
        phdr = bytearray(56)
        struct.pack_into('<I', phdr, 0, 3)  # PT_INTERP
        return bytes(header + phdr)
    return bytes(header)


def make_elf32(machine=3):
    header = bytearray(64)
    header[0:4] = b'\x7fELF'
    header[4] = 1  # ELFCLASS32
    header[5] = 1  # ELFDATA2LSB
    struct.pack_into('<H', header, 18, machine)
    return bytes(header)


def build_synthetic_rootfs(root: Path, validator):
    (root / 'graphics_provider.json').write_text(
        (PKG / 'debian/graphics_provider.json').read_text(encoding='utf-8'),
        encoding='utf-8',
    )
    for spec in validator.EXPECTED_PROVIDER.values():
        (root / spec['dri'].lstrip('/')).mkdir(parents=True, exist_ok=True)
        (root / spec['gconv'].lstrip('/')).mkdir(parents=True, exist_ok=True)
        for libdir in spec['fallback_library_paths']:
            (root / libdir.lstrip('/')).mkdir(parents=True, exist_ok=True)
    ldconfig = root / 'usr/sbin/ldconfig'
    ldconfig.parent.mkdir(parents=True, exist_ok=True)
    ldconfig.write_bytes(make_elf64(62, dynamic=False))
    ldconfig.chmod(0o755)
    for rel, elf_class, machine in validator.REQUIRED_ELF:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(make_elf64(machine) if elf_class == 2 else make_elf32(machine))
    icd = root / 'usr/share/vulkan/icd.d/asahi_icd.json'
    icd.parent.mkdir(parents=True, exist_ok=True)
    icd.write_text('{"file_format_version":"1.0.1","ICD":{"library_path":"libvulkan_asahi.so"}}\n')
    status = root / 'var/lib/dpkg/status'
    status.parent.mkdir(parents=True, exist_ok=True)
    status.write_text('Package: libc6\nSection: libs\n\nPackage: libxcb-keysyms1\nSection: libs\n')


class FexRootfsRecipeTests(unittest.TestCase):
    def test_recipe_and_control_metadata(self):
        rec = recipe_mod.load('fex-emu-rootfs-debian', ROOT)
        self.assertEqual(rec['source'], 'fex-emu-rootfs-debian')
        self.assertEqual(rec['kind'], 'native')
        self.assertEqual(rec['build_on'], 'amd64')
        self.assertTrue(rec['network'])
        meta = recipe_mod.metadata('fex-emu-rootfs-debian', Path('/nonexistent'), root=ROOT)
        self.assertEqual(meta['Binary'], 'fex-emu-rootfs-debian')
        self.assertEqual(recipe_mod.dsc_binary_architectures(meta['Package-List']),
                         {'fex-emu-rootfs-debian': 'all'})
        control = (PKG / 'debian/control').read_text(encoding='utf-8')
        self.assertIn('Provides: fex-emu-rootfs', control)
        self.assertIn('Enhances: fex-emu', control)

    def test_recipe_version_tracks_full_snapshot(self):
        rec = recipe_mod.load('fex-emu-rootfs-debian', ROOT)
        snapshot = json.loads((ROOT / 'images/base.json').read_text())['snapshot']
        self.assertRegex(snapshot, r'^\d{8}T\d{6}Z$')
        stamp = snapshot.replace('T', '').removesuffix('Z')
        self.assertRegex(rec['version'], rf'^{stamp}\+aurora[1-9]\d*$')

    def test_graphics_provider_and_packages_list(self):
        provider = json.loads((PKG / 'debian/graphics_provider.json').read_text(encoding='utf-8'))
        v0 = provider['graphics_provider_v0']
        self.assertEqual(v0['root'], './')
        self.assertEqual(v0['architectures']['x86_64-linux-gnu']['dri'], '/usr/lib/x86_64-linux-gnu/dri')
        self.assertEqual(v0['architectures']['i386-linux-gnu']['dri'], '/usr/lib/i386-linux-gnu/dri')
        pkgs = [line.strip() for line in (PKG / 'debian/packages.txt').read_text(encoding='utf-8').splitlines()
                if line.strip() and not line.strip().startswith('#')]
        self.assertEqual(len(pkgs), len(set(pkgs)), 'duplicate entries in packages.txt')
        for required in ('libc-bin', 'libc6:amd64', 'libc6:i386',
                         'libxcb-keysyms1:amd64', 'libxcb-keysyms1:i386',
                         'mesa-vulkan-drivers:amd64', 'mesa-vulkan-drivers:i386',
                         'libgl1-mesa-dri:amd64', 'libgl1-mesa-dri:i386'):
            self.assertIn(required, pkgs)

    def test_build_script_and_workflow_wiring(self):
        script = PKG / 'debian/build-rootfs.sh'
        subprocess.run(['bash', '-n', str(script)], check=True)
        text = script.read_text(encoding='utf-8')
        self.assertIn('mkfs.erofs', text)
        self.assertIn('fsck.erofs', text)
        self.assertIn('validate-rootfs.py', text)
        code = '\n'.join(line for line in text.splitlines() if not line.lstrip().startswith('#'))
        self.assertIn('deb [arch=amd64,i386 signed-by=$keyring] $mirror $suite main', code)
        self.assertNotIn('non-free', code)
        self.assertNotIn('contrib', code)
        workflow = (ROOT / '.github/workflows/package-level.yml').read_text(encoding='utf-8')
        self.assertIn('fex-emu-rootfs-debian', workflow)
        self.assertIn('erofs-utils', workflow)
        rules = (PKG / 'debian/rules').read_text(encoding='utf-8')
        self.assertIn('/usr/share/fex-emu/RootFS/default.erofs', rules)

    def test_recipe_prepare_accepts_prebuilt_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            prebuilt = tmp_path / 'rootfs'
            prebuilt.mkdir()
            (prebuilt / 'default.erofs').write_bytes(b'\x00' * 1024 + struct.pack('<I', 0xE0F5E1E2))
            (prebuilt / 'packages.manifest').write_text('libc6:amd64\t2.43-1\tlibs\n')
            dsc = recipe_mod.prepare('fex-emu-rootfs-debian', tmp_path / 'work', root=ROOT,
                                     prebuilt=[('rootfs', str(prebuilt))])
            self.assertTrue(dsc.is_file())
            unpacked = tmp_path / 'unpacked'
            subprocess.run(['dpkg-source', '--no-check', '-x', str(dsc), str(unpacked)],
                           check=True, stdout=subprocess.DEVNULL)
            self.assertTrue((unpacked / 'rootfs/default.erofs').is_file())
            self.assertTrue((unpacked / 'rootfs/packages.manifest').is_file())


class RootfsMigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = '/usr/share/fex-emu/RootFS/default.erofs'
        self.image = self.root / self.path.lstrip('/')
        self.image.parent.mkdir(parents=True)
        self.backup = self.image.with_name(self.image.name + '.aurora-user-image')
        self.saved = self.backup / 'default.erofs'
        self.db = self.root / 'var/lib/dpkg'
        (self.db / 'info').mkdir(parents=True)
        (self.db / 'status').write_text('')
        self.env = dict(os.environ, DPKG_ROOT=str(self.root), DPKG_ADMINDIR=str(self.db))

    def run_script(self, script, action, *, ok=True):
        result = subprocess.run(['sh', str(PKG / 'debian' / script), action],
                                env=self.env, capture_output=True, text=True)
        if ok:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stderr)

    def mark_owned(self, name):
        (self.db / 'status').write_text(
            f'Package: {name}\nStatus: install ok installed\nPriority: optional\n'
            'Section: otherosfs\nArchitecture: all\nVersion: 1\nDescription: fixture\n')
        (self.db / 'info' / f'{name}.list').write_text(self.path + '\n')

    def test_fresh_no_existing_image(self):
        self.run_script('preinst', 'install')
        self.assertFalse(self.backup.exists())
        self.run_script('postrm', 'remove')
        self.assertFalse(self.image.exists())

    def test_unowned_backup_retry_upgrade_and_remove(self):
        self.image.write_bytes(b'user image')
        inode = self.image.stat().st_ino
        self.run_script('preinst', 'install')
        self.assertFalse(self.image.exists())
        self.assertEqual(self.saved.read_bytes(), b'user image')
        self.assertEqual(self.saved.stat().st_ino, inode)
        self.run_script('preinst', 'install') # retry before unpack
        self.image.write_bytes(b'packaged image')
        self.mark_owned('fex-emu-rootfs-debian')
        self.run_script('preinst', 'upgrade')
        self.assertEqual(self.image.read_bytes(), b'packaged image')
        self.assertEqual(self.saved.read_bytes(), b'user image')
        self.image.unlink() # simulate completed dpkg file removal
        self.run_script('postrm', 'remove')
        self.assertEqual(self.image.read_bytes(), b'user image')
        self.assertEqual(self.image.stat().st_ino, inode)
        self.assertFalse(self.backup.exists())
        self.run_script('postrm', 'purge')
        self.assertEqual(self.image.read_bytes(), b'user image')

    def test_other_package_owned_image_is_not_moved(self):
        self.image.write_bytes(b'provider image')
        self.mark_owned('other-rootfs-provider')
        self.run_script('preinst', 'install')
        self.assertEqual(self.image.read_bytes(), b'provider image')
        self.assertFalse(self.backup.exists())

    def test_missing_ownership_database_fails_closed(self):
        self.image.write_bytes(b'user image')
        (self.db / 'status').unlink()
        self.run_script('preinst', 'install', ok=False)
        self.assertEqual(self.image.read_bytes(), b'user image')
        self.assertFalse(self.backup.exists())

    def test_collision_fails_closed(self):
        self.backup.mkdir()
        self.saved.write_bytes(b'old backup')
        self.image.write_bytes(b'new user image')
        self.run_script('preinst', 'install', ok=False)
        self.assertEqual(self.image.read_bytes(), b'new user image')
        self.assertEqual(self.saved.read_bytes(), b'old backup')

    def test_abort_and_remove_never_overwrite_live_image(self):
        self.image.write_bytes(b'user image')
        self.run_script('preinst', 'install')
        self.image.write_bytes(b'current image')
        self.run_script('postrm', 'abort-install')
        self.assertEqual(self.image.read_bytes(), b'current image')
        self.assertEqual(self.saved.read_bytes(), b'user image')
        self.image.unlink()
        self.run_script('postrm', 'abort-install')
        self.assertEqual(self.image.read_bytes(), b'user image')

    def test_dangling_symlink_and_nonfile(self):
        self.image.symlink_to('relative-user-image')
        self.run_script('preinst', 'install')
        self.assertTrue(self.saved.is_symlink())
        self.run_script('postrm', 'remove')
        self.assertEqual(os.readlink(self.image), 'relative-user-image')
        self.image.unlink()
        self.image.mkdir()
        self.run_script('preinst', 'install', ok=False)
        self.assertTrue(self.image.is_dir())

class RootfsValidatorTests(unittest.TestCase):
    def setUp(self):
        self.validator = load_validator()

    def test_valid_synthetic_rootfs_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            build_synthetic_rootfs(root, self.validator)
            self.assertEqual(self.validator.validate_rootfs(root), [])

    def test_rejects_dynamic_ldconfig_and_wrong_arch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            build_synthetic_rootfs(root, self.validator)
            (root / 'usr/sbin/ldconfig').write_bytes(make_elf64(62, dynamic=True))
            errors = self.validator.validate_rootfs(root)
            self.assertTrue(any('statically linked' in e for e in errors), errors)

            (root / 'usr/sbin/ldconfig').write_bytes(make_elf64(183, dynamic=False))  # EM_AARCH64
            errors = self.validator.validate_rootfs(root)
            self.assertTrue(any('ELF machine 183' in e for e in errors), errors)

    def test_rejects_missing_keysyms_host_leaks_setuid_and_nonfree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            build_synthetic_rootfs(root, self.validator)
            (root / 'usr/lib/x86_64-linux-gnu/libxcb-keysyms.so.1').unlink()
            (root / 'etc').mkdir(exist_ok=True)
            (root / 'etc/hosts').write_text('127.0.0.1 localhost\n')
            suid = root / 'usr/bin/su'
            suid.parent.mkdir(parents=True, exist_ok=True)
            suid.write_bytes(b'x')
            suid.chmod(0o4755)
            (root / 'var/lib/dpkg/status').write_text('Package: foo\nSection: non-free/libs\n')
            errors = self.validator.validate_rootfs(root)
            self.assertTrue(any('libxcb-keysyms.so.1' in e for e in errors), errors)
            self.assertTrue(any('etc/hosts' in e for e in errors), errors)
            self.assertTrue(any('setuid/setgid' in e for e in errors), errors)
            self.assertTrue(any('non-free package' in e for e in errors), errors)


if __name__ == '__main__':
    unittest.main()
