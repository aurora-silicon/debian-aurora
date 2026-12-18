import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import recipe  # noqa: E402


class AuraStage1Tests(unittest.TestCase):
    def test_canonical_stage1_release_is_vendored_and_verified(self):
        release = json.loads((ROOT / 'sources.json').read_text())['aura']['extra_sources']['aura-stage1-release']
        self.assertEqual(release['release_tag'], 'v1.0.0b21')
        self.assertEqual(release['archive_file'], 'aura-1.0.0b21-stage1.zip')
        rules = (ROOT / 'packages/aura/debian/rules').read_text()
        for member, name, var in (
            ('aura.bin', 'aura-raw.bin', 'STAGE1_RAW_SHA256'),
            ('aura.macho', 'aura.macho', 'STAGE1_MACHO_SHA256'),
            ('aura-boot.macho', 'aura-boot.macho', 'STAGE1_BOOT_MACHO_SHA256'),
        ):
            expected = release['files'][name]
            self.assertEqual(expected['member'], member)
            with self.subTest(name=name):
                self.assertIn(f'{var} := {expected["sha256"]}\n', rules)
                self.assertIn(f'install -Dm644 aura-stage1-release/{member} $(CURDIR)/$(STAGE1)/{name}', rules)
                self.assertNotIn(f'install -Dm644 build/{member} $(CURDIR)/$(STAGE1)/{name}', rules)
                self.assertIn(f"'$({var})' 'debian/aura/usr/share/aura/stage1/{name}'", rules)
        self.assertIn('sha256sum -c -', rules)
        self.assertIn('SECBOOT=audit SECBOOT_FLAVOUR=secure', rules)
        self.assertNotIn('ESP_STAGE2', rules)

    def test_canonical_stage2_release_is_vendored_and_verified(self):
        pin = json.loads((ROOT / 'sources.json').read_text())['aura']
        release = pin['extra_sources']['aura-stage2-release']
        # The Stage 2 release and the source pin name one commit, so a pin bump
        # without a matching release fails here.
        self.assertEqual(release['commit'], pin['commit'])
        self.assertEqual(release['source_url'], 'https://github.com/aurora-silicon/aura/releases/download/'
                         f"{release['release_tag']}/{release['archive_file']}")
        expected = release['files']['aura.bin']
        self.assertEqual(expected['member'], 'aura.bin')
        rules = (ROOT / 'packages/aura/debian/rules').read_text()
        self.assertIn(f'STAGE2_SHA256 := {expected["sha256"]}\n', rules)
        self.assertIn('install -Dm644 aura-stage2-release/aura.bin debian/aura/usr/lib/aurora-boot/aura.bin\n', rules)
        self.assertIn("'$(STAGE2_SHA256)' 'debian/aura/usr/lib/aurora-boot/aura.bin'", rules)
        self.assertNotIn('install -Dm644 build/aura.bin debian/aura/usr/lib/aurora-boot', rules)
        self.assertNotIn('AURA_VERSION_TAG="$(subst', rules)
        qualification = json.loads((ROOT / 'packages/aura/debian/build-qualification.json').read_text())
        self.assertEqual(qualification['source_commit'], pin['commit'])

    def test_zip_extra_source_repacks_deterministically_and_refuses_escape(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            good_zip = root / 'stage1.zip'
            with zipfile.ZipFile(good_zip, 'w') as zf:
                zf.writestr('aura.bin', b'raw-bytes')
                zf.writestr('aura.macho', b'macho-bytes')
                zf.writestr('aura-boot.macho', b'boot-bytes')
            dest = root / 'tree/aura-stage1-release'
            tarball = root / 'aura_1.0.0~b21.orig-aura-stage1-release.tar.gz'
            recipe.unpack_zip_component(good_zip, dest, tarball, 'aura-stage1-release')
            self.assertEqual((dest / 'aura.bin').read_bytes(), b'raw-bytes')
            with tarfile.open(tarball) as tf:
                names = set(tf.getnames())
            self.assertIn('aura-stage1-release/aura.bin', names)
            self.assertIn('aura-stage1-release/aura-boot.macho', names)
            tarball2 = root / 'aura_1.0.0~b21.orig-aura-stage1-release-second.tar.gz'
            recipe.unpack_zip_component(good_zip, root / 'tree2/aura-stage1-release', tarball2, 'aura-stage1-release')
            self.assertEqual(tarball.read_bytes(), tarball2.read_bytes())

            bad_zip = root / 'escape.zip'
            with zipfile.ZipFile(bad_zip, 'w') as zf:
                zf.writestr('../evil', b'nope')
            with self.assertRaises(recipe.RecipeError):
                recipe.unpack_zip_component(bad_zip, root / 'bad', root / 'bad.tar.gz', 'bad')

    def test_stage1_hash_check_rejects_mismatch_and_accepts_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage1_dir = Path(tmp) / 'usr/share/aura/stage1'
            stage1_dir.mkdir(parents=True)
            manifest_lines = []
            for name, payload in (('aura-raw.bin', b'raw'), ('aura.macho', b'macho'), ('aura-boot.macho', b'boot')):
                p = stage1_dir / name
                p.write_bytes(payload)
                manifest_lines.append(f'{hashlib.sha256(payload).hexdigest()}  {p}\n')
            manifest = ''.join(manifest_lines)
            ok = subprocess.run(['sha256sum', '-c', '-'], input=manifest, text=True, capture_output=True)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            (stage1_dir / 'aura-boot.macho').write_bytes(b'tampered')
            bad = subprocess.run(['sha256sum', '-c', '-'], input=manifest, text=True, capture_output=True)
            self.assertNotEqual(bad.returncode, 0)


if __name__ == '__main__':
    unittest.main()
