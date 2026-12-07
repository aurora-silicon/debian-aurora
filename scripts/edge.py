#!/usr/bin/env python3
"""Bind a Debian Edge snapshot to the built source pair and record the installed image."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import urllib.error
import urllib.request

from recipe import ROOT, sha256

REPOSITORY = 'aurora-silicon/debian-aurora'
FEED = 'https://aurorasilicon.org/debian-aurora/edge'
SUITE = 'aurora-edge'
ASSET = 'debian-aurora-edge-repository.tar'
RECORD = 'edge-sources.json'
RELEASE_FIELD = 'Aurora-Edge-Sources-SHA256'
ADOPTED_TRAIN = ('https://raw.githubusercontent.com/aurora-silicon/aurora-distributions/'
                 'main/site/installer/edge-train.json')
TAG = re.compile(r'edge-[0-9]{8}\.[1-9][0-9]*')
REVISION = re.compile(r'[0-9a-f]{40}')
SHA256 = re.compile(r'[0-9a-f]{64}')
PROFILES = {'debian-kde', 'debian-gnome', 'debian-minimal'}
BRANCHES = {'linux': 'main', 'mesa': 'aurora-wip'}
RECIPES = {'linux-aurora': 'linux', 'mesa': 'mesa', 'mesa-aurora-fex-guest': 'mesa', 'aurora-flatpak-gl': 'mesa'}
REQUIRED = {
    'linux-image-aurora': 'linux-aurora', 'aurora-userpages': 'linux-aurora',
    'mesa-vulkan-drivers': 'mesa', 'libgl1-mesa-dri': 'mesa', 'libegl-mesa0': 'mesa',
    'mesa-aurora-fex-guest': 'mesa-aurora-fex-guest',
}
KERNEL = re.compile(r'linux-image-([a-z0-9.+-]+-aurora)')
VERSION = re.compile(r'[0-9][a-zA-Z0-9.+:~\-]*')


def valid_tag(tag):
    if not isinstance(tag, str) or not TAG.fullmatch(tag):
        raise ValueError(f'invalid Debian Edge snapshot tag: {tag!r}')
    return tag


def verify_pair(pair):
    if not isinstance(pair, dict) or set(pair) != set(BRANCHES):
        raise ValueError('expected the Linux and Mesa source pair')
    for name, branch in BRANCHES.items():
        entry = pair[name]
        if (set(entry) != {'repository', 'branch', 'revision', 'tree'}
                or entry['repository'] != f'aurora-silicon/{name}' or entry['branch'] != branch
                or any(not REVISION.fullmatch(entry[key]) for key in ('revision', 'tree'))):
            raise ValueError(f'invalid {name} Edge source')
    return pair


def verify_pins(revisions):
    """Check the upstream pins each real package recipe passes to recipe.py."""
    sources = json.loads((ROOT / 'sources.json').read_text())
    for recipe, name in RECIPES.items():
        packaging = json.loads((ROOT / 'packages' / recipe / 'recipe.json').read_text())
        source = sources[packaging['upstream']['pin']]
        revision = revisions[name]
        if (not REVISION.fullmatch(revision) or source['commit'] != revision
                or source['repository'] != f'https://github.com/aurora-silicon/{name}'
                or not SHA256.fullmatch(source['sha256'])):
            raise ValueError(f'{recipe} does not build from the selected {name} revision {revision}')


def package_names(packages):
    kernels = [name for name in packages if KERNEL.fullmatch(name)]
    if len(kernels) != 1 or not REQUIRED.keys() <= packages.keys():
        raise ValueError('Edge must carry one versioned kernel and the complete kernel/Mesa package selection')
    return kernels[0]


def write_record(directory, tag, pair, publication, source_digest, packaging_commit, output):
    valid_tag(tag)
    verify_pair(pair)
    verify_pins({name: entry['revision'] for name, entry in pair.items()})
    if (not re.fullmatch(r'[1-9][0-9]*/[1-9][0-9]*', publication)
            or not SHA256.fullmatch(source_digest) or not REVISION.fullmatch(packaging_commit)):
        raise ValueError('invalid Linux publication or packaging commit')
    packages = {}
    for deb in sorted(directory.glob('*.deb')):
        fields = subprocess.check_output([
            'dpkg-deb', '--field', str(deb), 'Package', 'Version', 'Architecture', 'Source',
        ], text=True)
        values = dict(line.split(': ', 1) for line in fields.splitlines())
        name = values['Package']
        expected = REQUIRED.get(name)
        if KERNEL.fullmatch(name):
            expected = 'linux-aurora'
        if name == 'aurora-flatpak-gl':
            expected = name
        if expected is None:
            continue
        source = values.get('Source', name).split()[0]
        if source != expected or name in packages:
            raise ValueError(f'unexpected Debian source or multiple builds of {name}')
        packages[name] = {'version': values['Version'], 'architecture': values['Architecture'],
                          'sha256': sha256(deb)}
    package_names(packages)
    record = {'schema': 1, 'channel': 'edge', 'snapshot': tag, 'packaged_sources': pair, 'packages': packages,
              'packaging_commit': packaging_commit, 'linux_publication': publication,
              'linux_source_sha256': source_digest}
    output.write_text(json.dumps(record, indent=2, sort_keys=True) + '\n')


def read_record(repository, fields, tag=None, pair=None):
    """Check the snapshot receipt against the authenticated apt Release fields."""
    path = repository / RECORD
    if not path.is_file() or path.is_symlink() or sha256(path) != fields.get(RELEASE_FIELD):
        raise ValueError('the signed apt Release does not authenticate edge-sources.json')
    record = json.loads(path.read_text())
    if type(record['schema']) is not int or record['schema'] != 1 or record['channel'] != 'edge':
        raise ValueError('invalid Debian Edge snapshot record')
    valid_tag(record['snapshot'])
    verify_pair(record['packaged_sources'])
    if tag is not None and record['snapshot'] != tag:
        raise ValueError('the signed Edge snapshot names another tag')
    if pair is not None and record['packaged_sources'] != pair:
        raise ValueError('the signed Edge snapshot names another source pair')
    package_names(record['packages'])
    return record


def package_paths(repository, packages):
    paths = {}
    for name, package in packages.items():
        version = package['version']
        architecture = 'all' if name == 'mesa-aurora-fex-guest' else 'arm64'
        if (name not in REQUIRED and name != 'aurora-flatpak-gl' and not KERNEL.fullmatch(name)
                or not VERSION.fullmatch(version) or package['architecture'] != architecture
                or not SHA256.fullmatch(package['sha256'])):
            raise ValueError(f'invalid Edge binary identity for {name}')
        path = repository / 'pool/main' / f'{name}_{version.split(":", 1)[-1]}_{architecture}.deb'
        if not path.is_file() or path.is_symlink() or sha256(path) != package['sha256']:
            raise ValueError(f'{path.name} does not match the signed Edge package digest')
        paths[name] = path
    return paths


def installed_package(root, name, package):
    arch = package['architecture']
    query = name if arch == 'all' else f'{name}:{arch}'
    installed = subprocess.check_output([
        'dpkg-query', f'--admindir={root / "var/lib/dpkg"}', '-W', '-f=${Status}\t${Version}\t${Architecture}', query,
    ], text=True).split('\t')
    if installed != ['install ok installed', package['version'], arch]:
        raise ValueError(f'{name} does not match the installed Edge package')


def packaged_file(deb, member):
    with subprocess.Popen(['dpkg-deb', '--fsys-tarfile', str(deb)], stdout=subprocess.PIPE) as proc:
        with tarfile.open(fileobj=proc.stdout, mode='r|*') as archive:
            found = None
            for item in archive:
                if item.name.removeprefix('./') == member and item.isfile():
                    if found is not None:
                        raise ValueError(f'{deb.name} repeats {member}')
                    with archive.extractfile(item) as stream:
                        found = hashlib.file_digest(stream, 'sha256').hexdigest()
        # Read past the tar end blocks before waiting for dpkg-deb.
        while proc.stdout.read(1024 * 1024):
            pass
        if proc.wait() or found is None:
            raise ValueError(f'{deb.name} does not contain {member}')
        return found


# Mesa renames libvulkan_asahi.so to libvulkan_aurora.so; the image has one.
MESA_DSOS = ('usr/lib/aarch64-linux-gnu/libvulkan_aurora.so', 'usr/lib/aarch64-linux-gnu/libvulkan_asahi.so')


def mesa_dso(root):
    """The Mesa Vulkan driver in the image: the new name first, else the old one."""
    return next((member for member in MESA_DSOS if (root / member).exists()), MESA_DSOS[0])


def image_proof(root, profile, repository, record):
    root = root.resolve(strict=True)
    if profile not in PROFILES:
        raise ValueError(f'invalid Debian Edge image profile: {profile}')
    expected = (f'Types: deb\nURIs: {FEED}\nSuites: {SUITE}\nComponents: main\n'
                'Signed-By: /usr/share/keyrings/aurora-archive-keyring.gpg\n')
    if (root / 'etc/apt/sources.list.d/aurora.sources').read_text() != expected:
        raise ValueError('the image does not follow the signed Debian Edge feed')
    packages = record['packages']
    paths = package_paths(repository, packages)
    for name, package in packages.items():
        installed_package(root, name, package)
    kernel = package_names(packages)
    release = KERNEL.fullmatch(kernel)[1]
    if [path.name for path in (root / 'usr/lib/modules').iterdir() if path.is_dir()] != [release]:
        raise ValueError('the image does not have exactly the selected Edge kernel')
    files = {}
    for field, name, member in (
        ('kernelImageSHA256', kernel, f'boot/vmlinuz-{release}'),
        ('mesaDsoSHA256', 'mesa-vulkan-drivers', mesa_dso(root)),
    ):
        path = root / member
        if not path.resolve(strict=True).is_relative_to(root) or not path.is_file():
            raise ValueError(f'invalid image member {member}')
        digest = sha256(path)
        if digest != packaged_file(paths[name], member):
            raise ValueError(f'installed {member} differs from its signed Edge package')
        files[field] = 'sha256:' + digest
    return {'schema': 2, 'distribution': 'debian', 'profile': profile, 'channel': 'edge',
            'snapshot': record['snapshot'], 'feed': FEED, 'packaged_sources': record['packaged_sources'],
            'files': files, 'packages': {name: dict(package, sha256='sha256:' + package['sha256'])
                                         for name, package in packages.items()}}


def adoption(train):
    """Only the adopted v3 train on aurora-distributions/main can select a Debian snapshot."""
    entry = train.get('distributions', {}).get('debian')
    if entry is None:
        return None
    if train['schema_version'] != 3 or entry['repository'] != REPOSITORY:
        raise ValueError('invalid adopted Debian Edge distribution')
    return valid_tag(entry['snapshot']), verify_pair(train['pair'])


def live_adoption():
    try:
        with urllib.request.urlopen(ADOPTED_TRAIN, timeout=30) as response:
            return adoption(json.load(response))
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('adoption')
    pins = commands.add_parser('pins')
    pins.add_argument('linux')
    pins.add_argument('mesa')
    record = commands.add_parser('record')
    record.add_argument('directory', type=Path)
    record.add_argument('tag')
    record.add_argument('pair', type=Path)
    record.add_argument('publication')
    record.add_argument('source_digest')
    record.add_argument('packaging_commit')
    record.add_argument('output', type=Path)
    install = commands.add_parser('install')
    install.add_argument('repository', type=Path)
    proof = commands.add_parser('proof')
    proof.add_argument('root', type=Path)
    proof.add_argument('profile')
    proof.add_argument('repository', type=Path)
    proof.add_argument('output', type=Path)
    args = parser.parse_args()
    if args.command == 'adoption':
        print(json.dumps(live_adoption(), sort_keys=True, separators=(',', ':')))
    elif args.command == 'pins':
        verify_pins({'linux': args.linux, 'mesa': args.mesa})
    elif args.command == 'record':
        write_record(args.directory, args.tag, json.loads(args.pair.read_text()), args.publication,
                     args.source_digest, args.packaging_commit, args.output)
    else:
        # Both callers have already verified the Release signatures and receipt digest.
        record = json.loads((args.repository / RECORD).read_text())
        if args.command == 'install':
            for name, path in package_paths(args.repository, record['packages']).items():
                print(name, '/run/aurora-edge-packages/' + path.name)
        else:
            proof = image_proof(args.root, args.profile, args.repository, record)
            args.output.write_text(json.dumps(proof, indent=2, sort_keys=True) + '\n')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, TypeError, KeyError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
