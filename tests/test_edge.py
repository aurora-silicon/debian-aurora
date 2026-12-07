"""Debian Edge producer with local packages and throwaway archive signatures."""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import test_sign_repository as apt
from edge import FEED, KERNEL, MESA_DSOS, RECORD, REQUIRED, ROOT, adoption, mesa_dso, sha256

TAG = 'edge-20261126.1'
KERNEL_NAME = 'linux-image-7.3.0-4-aurora'
KERNEL_FILE = 'boot/vmlinuz-7.3.0-4-aurora'
MESA_FILE = 'usr/lib/aarch64-linux-gnu/libvulkan_aurora.so'
FILES = {KERNEL_NAME: KERNEL_FILE, 'mesa-vulkan-drivers': MESA_FILE}


def pair():
    pins = json.loads((ROOT / 'sources.json').read_text())
    return {
        'linux': {'repository': 'aurora-silicon/linux', 'branch': 'main',
                  'revision': pins['kernel-aurora']['commit'], 'tree': '1' * 40},
        'mesa': {'repository': 'aurora-silicon/mesa', 'branch': 'aurora-wip',
                 'revision': pins['mesa-aurora']['commit'], 'tree': '2' * 40},
    }


def command(script, *args, check=True):
    return subprocess.run(['python3', str(ROOT / 'scripts' / script), *map(str, args)],
                          check=check, capture_output=True, text=True)


class Adoption(unittest.TestCase):
    def test_only_v3_can_select_a_debian_snapshot(self):
        entry = {'repository': 'aurora-silicon/debian-aurora', 'snapshot': TAG}
        train = {'schema_version': 3, 'distributions': {'debian': entry}, 'pair': pair()}
        self.assertEqual(adoption(train), (TAG, pair()))
        with self.assertRaisesRegex(ValueError, 'adopted Debian'):
            adoption(dict(train, schema_version=2))
        self.assertIsNone(adoption(dict(train, schema_version=2, distributions={})))


class MesaDso(unittest.TestCase):
    def test_proof_takes_the_new_or_the_old_vulkan_driver_name(self):
        new, old = MESA_DSOS
        for present, expected in (((new,), new), ((old,), old), ((new, old), new)):
            with self.subTest(present=present), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                for member in present:
                    (root / member).parent.mkdir(parents=True, exist_ok=True)
                    (root / member).write_bytes(b'mesa')
                self.assertEqual(mesa_dso(root), expected)


@unittest.skipUnless(all(shutil.which(tool) for tool in ('apt-ftparchive', 'dpkg-deb', 'gpg', 'gpgv', 'xz')),
                     'needs Debian packaging tools and GnuPG')
class Producer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        apt.setUpModule()
        cls.addClassCleanup(apt.tearDownModule)
        work = tempfile.TemporaryDirectory(prefix='debian-edge-test-')
        cls.addClassCleanup(work.cleanup)
        cls.work = Path(work.name)
        cls.debs = cls.work / 'debs'
        cls.debs.mkdir()
        cls.root = cls.work / 'root'
        cls.root.mkdir()
        cls.source_pair = pair()
        status = []
        for name, source in dict(REQUIRED, **{KERNEL_NAME: 'linux-aurora'}).items():
            arch = 'all' if name == 'mesa-aurora-fex-guest' else 'arm64'
            control = (f'Package: {name}\nSource: {source}\nVersion: 1\nArchitecture: {arch}\n'
                       'Maintainer: Aurora Silicon <noreply@aurorasilicon.org>\nDescription: test fixture\n')
            with tempfile.TemporaryDirectory(dir=cls.work) as build:
                package = Path(build)
                (package / 'DEBIAN').mkdir()
                (package / 'DEBIAN/control').write_text(control)
                if name in FILES:
                    for root in (package, cls.root):
                        member = root / FILES[name]
                        member.parent.mkdir(parents=True, exist_ok=True)
                        member.write_text(name + '\n')
                subprocess.run(['dpkg-deb', '--root-owner-group', '--build', build, str(cls.debs)], check=True,
                               capture_output=True)
            status.append(control + 'Status: install ok installed\n\n')
        db = cls.root / 'var/lib/dpkg'
        db.mkdir(parents=True)
        (db / 'status').write_text(''.join(status))
        (cls.root / 'usr/lib/modules' / KERNEL.fullmatch(KERNEL_NAME)[1]).mkdir(parents=True)
        apt_sources = cls.root / 'etc/apt/sources.list.d'
        apt_sources.mkdir(parents=True)
        (apt_sources / 'aurora.sources').write_text(
            f'Types: deb\nURIs: {FEED}\nSuites: aurora-edge\nComponents: main\n'
            'Signed-By: /usr/share/keyrings/aurora-archive-keyring.gpg\n')
        pair_file = cls.work / 'pair.json'
        pair_file.write_text(json.dumps(cls.source_pair))
        cls.repository = cls.work / 'repository'
        record = cls.work / RECORD
        command('edge.py', 'record', cls.debs, TAG, pair_file, '123/1', '3' * 64, '4' * 40, record)
        command('sign-repository.py', '--packages', cls.debs, '--output', cls.repository,
                '--channel', 'edge', '--edge-record', record)

    def check(self, tag=TAG, check=True):
        return command('check-repository.py', '--repository', self.repository, '--image', 'edge',
                       '--edge-tag', tag, '--keyring', apt.KEYS['keyring'], check=check)

    def test_signed_snapshot_and_proof_entry_points(self):
        self.assertEqual(json.loads(self.check().stdout)['distribution'], 'aurora-edge')
        args = command('edge.py', 'install', self.repository).stdout.splitlines()
        self.assertIn(f'{KERNEL_NAME} /run/aurora-edge-packages/{KERNEL_NAME}_1_arm64.deb', args)
        for profile in ('debian-minimal', 'debian-kde', 'debian-gnome'):
            output = self.work / f'{profile}-proof.json'
            command('edge.py', 'proof', self.root, profile, self.repository, output)
            proof = json.loads(output.read_text())
            self.assertEqual((proof['schema'], proof['profile'], proof['snapshot']), (2, profile, TAG))
            self.assertEqual(proof['packaged_sources'], self.source_pair)
            self.assertEqual(proof['files'], {
                'kernelImageSHA256': 'sha256:' + sha256(self.root / KERNEL_FILE),
                'mesaDsoSHA256': 'sha256:' + sha256(self.root / MESA_FILE),
            })
            deb = self.debs / 'mesa-vulkan-drivers_1_arm64.deb'
            self.assertEqual(proof['packages']['mesa-vulkan-drivers']['sha256'], 'sha256:' + sha256(deb))

    def test_wrong_tag_tampered_receipt_package_and_installed_file_are_refused(self):
        failures = (
            (self.repository / RECORD, 'does not authenticate'),
            (self.repository / 'pool/main/mesa-vulkan-drivers_1_arm64.deb', 'signed Edge package digest'),
            (self.root / MESA_FILE, 'differs from its signed Edge package'),
        )
        self.assertIn('names another tag', self.check('edge-20261126.2', check=False).stderr)
        for path, message in failures:
            with self.subTest(path=path):
                original = path.read_bytes()
                path.write_bytes(original + b'tampered')
                try:
                    if path.is_relative_to(self.repository):
                        result = self.check(check=False)
                    else:
                        result = command('edge.py', 'proof', self.root, 'debian-minimal', self.repository,
                                         self.work / 'tampered-proof.json', check=False)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(message, result.stderr)
                finally:
                    path.write_bytes(original)

    def test_pages_stages_only_the_adopted_tag_and_pair(self):
        with tempfile.TemporaryDirectory(dir=self.work) as scratch:
            scratch = Path(scratch)
            stage = apt.StageChannels()
            stage.work = scratch
            stage.snapshots = {TAG: self.repository}
            stage.releases = [{'tag_name': tag, 'draft': False, 'assets': [{'name': apt.stager.edge.ASSET}]}
                              for tag in (TAG, 'edge-20261126.2')]
            self.assertEqual(stage.stage()['tags'], {})
            selected = stage.stage(adopted_edge=(TAG, self.source_pair))
            self.assertEqual((selected['tags'], selected['fatal']), ({'edge': TAG}, []))
            wrong_pair = pair()
            wrong_pair['linux']['tree'] = '0' * 40
            refused = stage.stage(adopted_edge=(TAG, wrong_pair))
            self.assertEqual(refused['fatal'], ['edge'])
            self.assertIn('names another source pair', refused['failed'][0])
            stage.releases[0]['assets'] = [{'name': apt.stager.ASSET}]
            self.assertEqual(stage.stage(adopted_edge=(TAG, self.source_pair))['failed'],
                             [f'edge: the adopted snapshot {TAG} is not published'])
