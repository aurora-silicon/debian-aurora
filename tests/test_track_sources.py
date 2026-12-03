import datetime
import importlib.util
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('track_sources', ROOT / 'scripts/track-sources.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
tl = module.tl
NEW = 'c' * 40
TODAY = datetime.date(2099, 10, 23)


def make_archive(path, root_dir, files):
    with tarfile.open(path, 'w:gz') as tar:
        for name, content in files.items():
            data = content.encode()
            info = tarfile.TarInfo(f'{root_dir}/{name}')
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))


class DebianTrackerConfigTests(unittest.TestCase):
    def test_tracking_json_matches_sources_and_recipes(self):
        tracking = tl.load_tracking(ROOT)
        pins = tl.load_pins(ROOT)
        self.assertEqual(set(tracking['sources']), set(module.RECIPES))
        for key, entry in tracking['sources'].items():
            self.assertIn(key, pins)
            self.assertEqual(module.lib.repository_slug(pins[key]['repository']).lower(),
                             entry['repository'].lower())
            recipe_dir = ROOT / 'packages' / module.RECIPES[key]
            self.assertTrue((recipe_dir / 'recipe.json').is_file(), f'missing {recipe_dir}/recipe.json')

    def test_patch_paths_allow_every_tracked_recipe_and_refuse_workflows(self):
        allowed = module.PATCH_PATHS
        expected = [
            'sources.json',
            'packages/linux-aurora/recipe.json',
            'packages/linux-aurora/debian/control',
            'packages/linux-aurora/debian/rules',
            'packages/aura/recipe.json',
            'packages/aura/debian/build-qualification.json',
            'packages/mesa/recipe.json',
            'packages/mesa-aurora-fex-guest/recipe.json',
            'packages/aurora-flatpak-gl/recipe.json',
            'packages/aurora-platform/recipe.json',
            'packages/fex-emu/recipe.json',
            'packages/aurora-steam-native/recipe.json',
            'packages/uboot-aurora/recipe.json',
            *(f'packages/{name}/recipe.json' for name in module.SIMPLE_RECIPES),
        ]
        for path in expected:
            self.assertTrue(any(re.fullmatch(pattern, path) for pattern in allowed),
                            f'{path} not allowed by PATCH_PATHS')
        for forbidden in ('.github/workflows/packages.yml', 'scripts/track-sources.py',
                          'packages/linux-aurora/debian/config', 'packages/upower/recipe.json'):
            self.assertFalse(any(re.fullmatch(pattern, forbidden) for pattern in allowed),
                             f'{forbidden} must not be allowed by PATCH_PATHS')


class DebianRecipeAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name in set(module.RECIPES.values()) | set(module.MESA_CONSUMERS):
            shutil.copytree(ROOT / 'packages' / name, self.root / 'packages' / name)
        shutil.copy2(ROOT / 'sources.json', self.root / 'sources.json')
        self.pins = tl.load_pins(self.root)

    def prepare_item(self, key, **extra):
        item = {'key': key, 'old': self.pins[key]['commit'], 'new': NEW,
                'new_date': '2099-10-23T02:20:18Z', **extra}
        pins = tl.load_pins(self.root)
        info = {
            'source_url': f'https://codeload.github.com/aurora-silicon/{key}/tar.gz/{NEW}',
            'archive_root': f'{key}-{NEW}',
            'sha256': 'd' * 64,
            'nix_hash': 'sha256-test',
        }
        tl.update_pin(pins, key, item, info, version=item.get('version'))
        tl.write_pins(self.root, pins)
        return item

    def recipe_version(self, name):
        return json.loads((self.root / 'packages' / name / 'recipe.json').read_text())['version']

    def test_kernel_same_version_bumps_abi_in_recipe_rules_and_control(self):
        old_ver = self.recipe_version('linux-aurora')
        upstream, old_abi = module.split_deb_version(old_ver)
        new_abi = str(int(old_abi) + 1)
        item = self.prepare_item('kernel-aurora', version=upstream, upstream_version=upstream)
        notes = module.update_recipe(self.root, item, TODAY)
        self.assertEqual(notes, [])
        self.assertEqual(self.recipe_version('linux-aurora'), f'{upstream}-{new_abi}')
        rules = (self.root / 'packages/linux-aurora/debian/rules').read_text()
        self.assertRegex(rules, rf'(?m)^ABINUM := {new_abi}$')
        control = (self.root / 'packages/linux-aurora/debian/control').read_text()
        self.assertNotIn(f'{upstream}-{old_abi}-aurora', control)
        self.assertIn(f'Package: linux-image-{upstream}-{new_abi}-aurora', control)
        self.assertIn(f'Package: linux-headers-{upstream}-{new_abi}-aurora', control)
        self.assertIn(f'Depends: linux-image-{upstream}-{new_abi}-aurora', control)

    def test_kernel_upstream_bump_resets_abi_and_adds_config_review_note(self):
        item = self.prepare_item('kernel-aurora', version='7.4.0-rc1', upstream_version='7.4.0-rc1')
        notes = module.update_recipe(self.root, item, TODAY)
        self.assertTrue(any('debian/config' in note for note in notes))
        self.assertEqual(self.recipe_version('linux-aurora'), '7.4.0~rc1-1')
        rules = (self.root / 'packages/linux-aurora/debian/rules').read_text()
        self.assertRegex(rules, r'(?m)^ABINUM := 1$')
        control = (self.root / 'packages/linux-aurora/debian/control').read_text()
        self.assertIn('Package: linux-image-7.4.0~rc1-1-aurora', control)
        self.assertIn('Description: Linux 7.4.0~rc1 for Apple Silicon Macs', control)

    def test_mesa_syncs_guest_and_flatpak_and_preserves_extra_sources(self):
        item = self.prepare_item('mesa-aurora', version='26.3.0', upstream_version='26.3.0-devel')
        module.update_recipe(self.root, item, TODAY)
        expected = f'26.3.0~devel.209910230220.{NEW[:11]}-1'
        for pkg in ('mesa', 'mesa-aurora-fex-guest', 'aurora-flatpak-gl'):
            self.assertEqual(self.recipe_version(pkg), expected)
        pins = tl.load_pins(self.root)
        self.assertEqual(pins['mesa-aurora']['commit'], NEW)
        self.assertIn('extra_sources', pins['mesa-aurora'])
        self.assertEqual(pins['mesa-aurora-fex-guest']['commit'], NEW)
        self.assertEqual(pins['mesa-aurora-fex-guest']['sha256'], 'd' * 64)
        self.assertNotIn('extra_sources', pins['mesa-aurora-fex-guest'])
        self.assertIn(NEW[:11], (self.root / 'packages/mesa/recipe.json').read_text())

    def test_aura_updates_qualification_record_and_reads_upstream_version(self):
        qual_path = self.root / 'packages/aura/debian/build-qualification.json'
        seeded = json.loads(qual_path.read_text())
        seeded['hardware_tested'] = True
        seeded['evidence'] = {'native_build': {'passed': True, 'report': 'old'}}
        qual_path.write_text(json.dumps(seeded, indent=2) + '\n')

        archive = self.root / 'aura.tar.gz'
        make_archive(archive, f'aura-{NEW}', {'VERSION': '1.0.0b20\n'})
        item = self.prepare_item('aura', archive_path=str(archive))
        module.update_recipe(self.root, item, TODAY)
        self.assertEqual(self.recipe_version('aura'), '1.0.0~b20-1')
        self.assertEqual(tl.load_pins(self.root)['aura']['version'], '1.0.0b20')
        record = json.loads(qual_path.read_text())
        self.assertEqual(record['source_commit'], NEW)
        self.assertFalse(record['hardware_tested'])
        self.assertNotIn('evidence', record)
        subprocess.run([sys.executable, str(ROOT / 'packages/aura/debian/validate-qualification.py'),
                        '--build-only', str(qual_path), NEW], check=True)

    def test_aura_same_upstream_version_bumps_debian_revision(self):
        old_ver = self.recipe_version('aura')
        upstream, old_rev = module.split_deb_version(old_ver)
        item = self.prepare_item('aura')
        module.update_recipe(self.root, item, TODAY)
        self.assertEqual(self.recipe_version('aura'), f'{upstream}-{int(old_rev) + 1}')

    def test_uboot_fex_steam_and_simple_recipes(self):
        uboot_old = self.recipe_version('uboot-aurora')
        old_num = int(re.search(r'\.aurora(\d+)-', uboot_old)[1])
        module.update_recipe(self.root, self.prepare_item('uboot-aurora'), TODAY)
        self.assertEqual(self.recipe_version('uboot-aurora'),
                         re.sub(r'\.aurora\d+-.*$', f'.aurora{old_num + 1}-1', uboot_old))

        module.update_recipe(self.root, self.prepare_item('fex-emu'), TODAY)
        self.assertTrue(self.recipe_version('fex-emu').endswith(f'+git209910230220.{NEW[:11]}-1'))
        self.assertIn('extra_sources', tl.load_pins(self.root)['fex-emu'])

        module.update_recipe(self.root, self.prepare_item('aurora-steam-native'), TODAY)
        self.assertEqual(self.recipe_version('aurora-steam-native'),
                         f'1:0+git209910230220.{NEW[:11]}-1')

        for key in (*module.SIMPLE_RECIPES, 'aurora-firstboot'):
            pkg = module.RECIPES[key]
            before = self.recipe_version(pkg)
            up, rev = module.split_deb_version(before)
            module.update_recipe(self.root, self.prepare_item(key), TODAY)
            self.assertEqual(self.recipe_version(pkg), f'{up}-{int(rev) + 1}')


if __name__ == '__main__':
    unittest.main()
