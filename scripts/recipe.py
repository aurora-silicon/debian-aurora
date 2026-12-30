#!/usr/bin/env python3
"""Turn a packages/<name> recipe into a Debian source package (.dsc).

Three kinds of recipe exist (docs/packaging.md):

  upstream  a pinned upstream source plus this repository's debian/ directory
  native    every file of the recipe directory is the source (3.0 native)
  rebuild   a pinned Debian testing source package plus Aurora patches
"""
import argparse
import datetime
import email.utils
import fcntl
import functools
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import textwrap
import urllib.request
import gzip
import zipfile

ROOT = Path(__file__).resolve().parents[1]
MAINTAINER = 'Aurora Silicon <noreply@aurorasilicon.org>'
DISTRIBUTION = 'aurora'
VERSION = re.compile(r'(?:(?P<epoch>[0-9]+):)?(?P<upstream>[0-9][A-Za-z0-9.+~-]*?)(?:-(?P<revision>[A-Za-z0-9.+~]+))?')
SOURCE = re.compile(r'[a-z0-9][a-z0-9.+-]+')
KINDS = ('upstream', 'native', 'rebuild')
IMMUTABLE_SNAPSHOT_MIRROR = re.compile(r'^https://snapshot\.debian\.org/archive/[^/]+/[0-9]{8}T[0-9]{6}Z/?$')


class RecipeError(Exception):
    pass


def load(name, root=ROOT):
    directory = root / 'packages' / name
    if not SOURCE.fullmatch(name) or not (directory / 'recipe.json').is_file():
        raise RecipeError(f'{name}: no recipe')
    recipe = json.loads((directory / 'recipe.json').read_text())
    unknown = set(recipe) - {'source', 'version', 'kind', 'upstream', 'debian', 'network', 'changes', 'alarm',
                             'cross', 'build_on', 'notes', 'patch_bundle'}
    if unknown:
        raise RecipeError(f'{name}: unknown recipe keys {sorted(unknown)}')
    if recipe.get('kind') not in KINDS:
        raise RecipeError(f'{name}: kind must be one of {KINDS}')
    if not SOURCE.fullmatch(recipe.get('source', '')):
        raise RecipeError(f'{name}: invalid source package name')
    match = VERSION.fullmatch(recipe.get('version', ''))
    if not match:
        raise RecipeError(f'{name}: invalid Debian version')
    if recipe['kind'] == 'native' and match['revision']:
        raise RecipeError(f'{name}: a native package version has no Debian revision')
    if recipe['kind'] != 'native' and not match['revision']:
        raise RecipeError(f'{name}: a non-native package version needs a Debian revision')
    if recipe['kind'] == 'upstream' and not isinstance(recipe.get('upstream'), dict):
        raise RecipeError(f'{name}: an upstream recipe names its pinned source')
    if recipe['kind'] == 'rebuild':
        debian = recipe.get('debian') or {}
        if not {'source', 'version'} <= set(debian) <= {'source', 'version', 'suite', 'snapshot'} \
                or not VERSION.fullmatch(debian['version']):
            raise RecipeError(f'{name}: a rebuild names the Debian source and version it starts from')
        if debian.get('suite', 'unstable') != 'unstable':
            raise RecipeError(f'{name}: a rebuild starts from testing (the default) or "suite": "unstable"')
        if 'snapshot' in debian and not re.fullmatch(r'[0-9]{8}T[0-9]{6}Z', str(debian['snapshot'])):
            raise RecipeError(f'{name}: a rebuild snapshot must be YYYYMMDDTHHMMSSZ')
        if debian['source'] != recipe['source']:
            raise RecipeError(f'{name}: a rebuild keeps the Debian source name, so its binaries replace Debian\'s')
        if not re.fullmatch(re.escape(debian['version']) + r'(?:\+b[0-9]+)?\+aurora[0-9A-Za-z.+~]*',
                            recipe['version']):
            raise RecipeError(
                f'{name}: a rebuild version is the Debian version (with optional +bN) plus +auroraN')
    if 'patch_bundle' in recipe:
        bundle = recipe['patch_bundle']
        if (recipe['kind'] != 'rebuild' or not isinstance(bundle, dict)
                or set(bundle) != {'url', 'sha256', 'directory'}
                or not all(isinstance(v, str) for v in bundle.values())
                or not bundle['url'].startswith('https://')
                or not re.fullmatch(r'[0-9a-f]{64}', bundle['sha256'])
                or not re.fullmatch(r'[a-z0-9-]+(?:/[a-z0-9-]+)*', bundle['directory'])):
            raise RecipeError(f'{name}: invalid rebuild patch bundle')
    if not isinstance(recipe.get('changes'), str) or not recipe['changes'].strip():
        raise RecipeError(f'{name}: say what this build changes in "changes"')
    if recipe.get('build_on', 'arm64') not in ('arm64', 'amd64'):
        raise RecipeError(f'{name}: build_on is arm64 (the default) or amd64')
    if not isinstance(recipe.get('network', False), bool):
        raise RecipeError(f'{name}: network is true or false')
    recipe['name'] = name
    recipe['directory'] = directory
    return recipe


def upstream_version(version):
    match = VERSION.fullmatch(version)
    return match['upstream']


def sha256(path):
    with open(path, 'rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


@functools.lru_cache(maxsize=None)
def _arch_matches(target, pattern):
    return subprocess.run(['dpkg-architecture', f'-a{target}', f'-i{pattern}'], check=False).returncode == 0


def dsc_binary_architectures(package_list, target='arm64'):
    """Return the .deb names and concrete architectures from a prepared .dsc."""
    binaries = {}
    for record in package_list.strip().splitlines():
        name, package_type, _, _, *attributes = record.split()
        if package_type != 'deb':
            continue
        architecture = dict(attribute.split('=', 1) for attribute in attributes)['arch']
        if architecture == 'all':
            binaries[name] = 'all'
        elif any(_arch_matches(target, pattern) for pattern in architecture.split(',')):
            binaries[name] = target
    return binaries


def parse_deb822_stanzas(text, *, strip_comments=False):
    """Parse RFC-822/deb822 stanzas into a list of field dicts."""
    stanzas = []
    current = {}
    key = None
    for line in text.splitlines():
        if strip_comments and line.startswith('#'):
            continue
        if not line.strip():
            if current:
                stanzas.append(current)
                current = {}
                key = None
            continue
        if line[:1] in (' ', '\t') and key is not None:
            current[key] += '\n' + line.strip()
        elif ':' in line:
            key, _, value = line.partition(':')
            key = key.strip()
            current[key] = value.strip()
    if current:
        stanzas.append(current)
    return stanzas


def _field(stanza, name, default=''):
    target = name.lower()
    for key, value in stanza.items():
        if key.lower() == target:
            return value
    return default


_CONTROL_PATCH_HEADER = re.compile(r'^(?:---|\+\+\+)\s+(?:a/|b/)?debian/control(?:\s|$)', re.M)


def packaging_patch_touches_control(directory):
    """Return True if packages/<name>/packaging.patch edits debian/control."""
    packaging = directory / 'packaging.patch'
    return packaging.is_file() and bool(_CONTROL_PATCH_HEADER.search(packaging.read_text(errors='ignore')))


def metadata_from_control(control_path, version):
    """Build .dsc-equivalent planning fields directly from debian/control."""
    stanzas = parse_deb822_stanzas(control_path.read_text(), strip_comments=True)
    if len(stanzas) < 2:
        raise RecipeError(f'{control_path}: expected source and binary stanzas')
    source, binaries = stanzas[0], stanzas[1:]
    default_section = _field(source, 'Section', 'misc') or 'misc'
    default_priority = _field(source, 'Priority', 'optional') or 'optional'
    names = []
    package_list = []
    for stanza in binaries:
        pkg = _field(stanza, 'Package')
        arch = _field(stanza, 'Architecture')
        if not pkg or not arch:
            raise RecipeError(f'{control_path}: binary stanza missing Package or Architecture')
        names.append(pkg)
        pkg_type = _field(stanza, 'Package-Type') or _field(stanza, 'XC-Package-Type') or 'deb'
        section = _field(stanza, 'Section', default_section) or default_section
        priority = _field(stanza, 'Priority', default_priority) or default_priority
        package_list.append(f'{pkg} {pkg_type} {section} {priority} arch={",".join(arch.split())}')
    result = {
        'Version': version,
        'Binary': ', '.join(names),
        'Package-List': '\n'.join(package_list),
    }
    for key in ('Build-Depends', 'Build-Depends-Arch', 'Build-Depends-Indep'):
        value = _field(source, key)
        if value:
            result[key] = value
    return result


def download(url, digest, cache):
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / (digest + '-' + url.rstrip('/').rsplit('/', 1)[-1].split('?')[0])
    if target.is_file() and sha256(target) == digest:
        return target
    # Concurrent builds may fetch the same archive; each writes its own file.
    descriptor, name = tempfile.mkstemp(prefix=target.name + '.', suffix='.part',
                                        dir=os.environ.get('AURORA_SOURCE_DOWNLOAD_TMP') or cache)
    partial = Path(name)
    try:
        with os.fdopen(descriptor, 'wb') as output:
            request = urllib.request.Request(url, headers={'User-Agent': 'debian-aurora-builder'})
            with urllib.request.urlopen(request, timeout=300) as response:
                shutil.copyfileobj(response, output)
        observed = sha256(partial)
        if observed != digest:
            raise RecipeError(f'{url}: sha256 {observed}, expected {digest}')
        partial.chmod(0o644)
        partial.rename(target)
    finally:
        partial.unlink(missing_ok=True)
    return target


def pinned(upstream, sources):
    """The URL and digest of an upstream source: a sources.json pin or an explicit URL."""
    if 'pin' in upstream:
        record = sources.get(upstream['pin'])
        if not record or not re.fullmatch(r'[0-9a-f]{40}', record.get('commit', '')):
            raise RecipeError(f'unknown or unpinned source {upstream["pin"]}')
        if upstream.get('payload'):
            # What the pinned commit's shared build produced, instead of its source.
            if not re.fullmatch(r'[0-9a-f]{64}', record.get('payload_sha256', '')):
                raise RecipeError(f'{upstream["pin"]}: no shared build is pinned')
            return record['payload_url'], record['payload_sha256']
        slug = record['repository'].removeprefix('https://github.com/').removesuffix('.git')
        if slug == record['repository']:
            raise RecipeError(f'{upstream["pin"]}: only GitHub pins have a codeload archive')
        return f'https://codeload.github.com/{slug}/tar.gz/{record["commit"]}', record['sha256']
    if set(upstream) - {'url', 'sha256', 'strip'} or not re.fullmatch(r'[0-9a-f]{64}', upstream.get('sha256', '')):
        raise RecipeError('an upstream URL needs its sha256')
    return upstream['url'], upstream['sha256']


def git_checkout(upstream, sources, destination):
    """A pinned commit with its submodules, for sources whose archive lacks them."""
    record = sources.get(upstream['git'])
    if not record or not re.fullmatch(r'[0-9a-f]{40}', record.get('commit', '')):
        raise RecipeError(f'unknown or unpinned source {upstream["git"]}')
    subprocess.run(['git', 'init', '-q', str(destination)], check=True)
    subprocess.run(['git', '-C', str(destination), 'fetch', '-q', '--depth', '1', record['repository'],
                    record['commit']], check=True)
    subprocess.run(['git', '-C', str(destination), 'checkout', '-q', 'FETCH_HEAD'], check=True)
    head = subprocess.check_output(['git', '-C', str(destination), 'rev-parse', 'HEAD'], text=True).strip()
    if head != record['commit']:
        raise RecipeError(f'{upstream["git"]}: fetched {head}, expected {record["commit"]}')
    if upstream.get('submodules'):
        subprocess.run(['git', '-C', str(destination), 'submodule', 'update', '-q', '--init', '--recursive',
                        '--depth', '1'], check=True)
    for path in destination.rglob('.git'):
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()


def compression(path):
    """The orig tarball suffix dpkg-source expects for this archive's compression."""
    magic = Path(path).read_bytes()[:6]
    for prefix, suffix in ((b'\x1f\x8b', '.tar.gz'), (b'\xfd7zXZ\x00', '.tar.xz'), (b'BZh', '.tar.bz2'),
                           (b'\x28\xb5\x2f\xfd', '.tar.zst')):
        if magic.startswith(prefix):
            return suffix
    raise RecipeError(f'{path}: not a compressed tar archive')


def unpack_zip_component(archive, destination, tarball, component_name):
    """Safely extract a verified ZIP archive into destination and pack a deterministic orig-<component>.tar.gz."""
    destination.mkdir(parents=True)
    with zipfile.ZipFile(archive) as stream:
        for info in stream.infolist():
            member_path = Path(info.filename)
            if member_path.is_absolute() or '..' in member_path.parts:
                raise RecipeError(f'{archive}: unsafe zip member {info.filename!r}')
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise RecipeError(f'{archive}: refusing symlink zip member {info.filename!r}')
            target = destination / member_path
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with stream.open(info, 'r') as src, open(target, 'wb') as dst:
                shutil.copyfileobj(src, dst)
    with open(tarball, 'wb') as output, \
            gzip.GzipFile(filename='', mode='wb', fileobj=output, mtime=0) as gz, \
            tarfile.open(fileobj=gz, mode='w') as out:
        out.add(destination, arcname=component_name,
                filter=lambda info: info.replace(uid=0, gid=0, uname='', gname='', mtime=0, deep=False))


def unpack(archive, destination, strip=1):
    """Extract an archive, dropping its leading directory, refusing escaping members."""
    destination.mkdir(parents=True)
    with tarfile.open(archive) as stream:
        members = []
        for member in stream.getmembers():
            parts = Path(member.name).parts[strip:]
            if not parts:
                continue
            member.name = str(Path(*parts))
            members.append(member)
        stream.extractall(destination, members=members, filter='tar')


def bundle_patches(bundle, work, cache):
    """Select the numbered patches from a verified archive for the quilt series."""
    archive = download(bundle['url'], bundle['sha256'], cache / 'sources')
    unpack(archive, work / 'bundle')
    patches = sorted((work / 'bundle' / bundle['directory']).glob('[0-9]*.patch'))
    if not patches or any(not p.is_file() or p.is_symlink() for p in patches):
        raise RecipeError('missing or invalid shared patches')
    return patches


def changelog_entry(recipe, epoch):
    stamp = email.utils.format_datetime(datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc))
    lines = [f'{recipe["source"]} ({recipe["version"]}) {DISTRIBUTION}; urgency=medium', '']
    for paragraph in recipe['changes'].strip().split('\n'):
        lines += textwrap.wrap(paragraph.strip(), 78, initial_indent='  * ', subsequent_indent='    ')
    lines += ['', f' -- {MAINTAINER}  {stamp}', '']
    return '\n'.join(lines) + '\n'


def source_date_epoch(recipe):
    if os.environ.get('SOURCE_DATE_EPOCH'):
        return int(os.environ['SOURCE_DATE_EPOCH'])
    result = subprocess.run(['git', '-C', str(ROOT), 'log', '-1', '--format=%ct', '--', str(recipe['directory'])],
                            capture_output=True, text=True)
    return int(result.stdout.strip() or 0) or int(datetime.datetime(2026, 11, 20,
                                                                    tzinfo=datetime.timezone.utc).timestamp())


def copy_tree(source, destination, skip=()):
    for path in sorted(source.rglob('*')):
        relative = path.relative_to(source)
        # Bytecode from running a recipe's tests in place is never source.
        if relative.parts[0] in skip or '__pycache__' in relative.parts:
            continue
        target = destination / relative
        if path.is_symlink():
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() or target.is_symlink():
                target.unlink()
            target.symlink_to(os.readlink(path))
        elif path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)


def _apt_sources_options(recipe, base, work, cache):
    """Configure an isolated deb-src apt state, reusing verified lists for immutable snapshots."""
    work = Path(work).resolve()
    cache = Path(cache).resolve()
    apt = work / 'apt'
    for directory in ('archives/partial', 'etc/preferences.d', 'etc/apt.conf.d'):
        (apt / directory).mkdir(parents=True, exist_ok=True)
    snapshot = recipe['debian'].get('snapshot')
    mirror = f'https://snapshot.debian.org/archive/debian/{snapshot}' if snapshot else base['mirror']
    sources_list = (
        f'deb-src [signed-by={base["keyring"]} check-valid-until=no] {mirror} '
        f'{recipe["debian"].get("suite", base["suite"])} '
        + ' '.join(base['components']) + '\n'
    )
    (apt / 'etc/sources.list').write_text(sources_list)
    # Reuse verified apt lists across recipes sharing the exact same immutable
    # snapshot sources.list, locking outside Dir::State::Lists so parallel
    # recipe.py calls run apt-get update at most once per snapshot/suite.
    # Moving mirrors stay private per work dir so cached indexes never go stale.
    use_shared_lists = bool(IMMUTABLE_SNAPSHOT_MIRROR.fullmatch(mirror))
    if use_shared_lists:
        lists_key = hashlib.sha256(sources_list.encode()).hexdigest()[:16]
        lists_entry = cache / 'apt-lists' / lists_key
        lists_dir = lists_entry / 'lists'
    else:
        lists_dir = apt / 'lists'
    (lists_dir / 'partial').mkdir(parents=True, exist_ok=True)
    options = ['-o', f'Dir::Etc={apt / "etc"}', '-o', f'Dir::State::Lists={lists_dir}',
               '-o', 'Dir::State::status=/dev/null',
               '-o', f'Dir::Cache={apt}', '-o', 'Dir::Etc::SourceParts=-', '-o', 'APT::Sandbox::User=root',
               '-o', 'Acquire::Check-Valid-Until=false', '-o', 'Debug::NoLocking=1']
    if use_shared_lists:
        # Keep .lock and .ready outside Dir::State::Lists: apt-get update's
        # default List-Cleanup unlinks unrecognized files inside lists_dir.
        ready = lists_entry / '.ready'
        with open(lists_entry / '.lock', 'a') as lock_file:
            fcntl.flock(lock_file, fcntl.LOCK_EX)
            if not ready.is_file():
                subprocess.run(['apt-get', *options, '-qq', 'update'], check=True)
                ready.touch()
    else:
        subprocess.run(['apt-get', *options, '-qq', 'update'], check=True)
    return options


def debian_source(recipe, base, work, cache):
    """Download and unpack the pinned Debian source package with apt, which checks the archive signature."""
    options = _apt_sources_options(recipe, base, work, cache)
    download_dir = cache / 'debian' / recipe['debian']['source']
    download_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(['apt-get', *options, '-qq', 'source', '--only-source', '--download-only',
                    f'{recipe["debian"]["source"]}={recipe["debian"]["version"]}'], cwd=download_dir, check=True)
    upstream = upstream_version(recipe['debian']['version'])
    dsc = download_dir / f'{recipe["debian"]["source"]}_{recipe["debian"]["version"].split(":")[-1]}.dsc'
    tree = work / f'{recipe["source"]}-{upstream}'
    subprocess.run(['dpkg-source', '--no-check', '-x', str(dsc), str(tree)], check=True,
                   stdout=subprocess.DEVNULL)
    for path in download_dir.glob(f'{recipe["source"]}_{upstream}.orig*'):
        shutil.copy2(path, work / path.name)
    return tree


def _debian_tar_from_stanza(stanza):
    """Return (filename, sha256) for a 3.0 (quilt) .debian.tar.* entry in a Sources stanza."""
    for line in _field(stanza, 'Checksums-Sha256').splitlines():
        parts = line.split()
        if len(parts) == 3 and '.debian.tar.' in parts[2]:
            return parts[2], parts[0]
    return None, None


def _patched_debian_control_metadata(recipe, base, stanza, work, cache):
    """Download only the verified .debian.tar.*, apply packaging.patch, and parse debian/control."""
    directory_field = _field(stanza, 'Directory').strip('/')
    filename, digest = _debian_tar_from_stanza(stanza)
    if not directory_field or not filename or not re.fullmatch(r'[0-9a-f]{64}', digest):
        return None
    snapshot = recipe['debian'].get('snapshot')
    mirror = (f'https://snapshot.debian.org/archive/debian/{snapshot}' if snapshot else base['mirror']).rstrip('/')
    archive = download(f'{mirror}/{directory_field}/{filename}', digest, cache / 'debian-meta')
    meta_tree = work / 'debian-meta'
    if meta_tree.exists():
        shutil.rmtree(meta_tree)
    unpack(archive, meta_tree, strip=0)
    control = meta_tree / 'debian/control'
    if not control.is_file():
        return None
    packaging = recipe['directory'] / 'packaging.patch'
    result = subprocess.run(['patch', '-p1', '--no-backup-if-mismatch', '-i', str(packaging)],
                            cwd=meta_tree, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    if result.returncode != 0:
        return None
    return metadata_from_control(control, recipe['version'])


def rebuild_metadata(recipe, base, work, cache, *, apply_packaging_patch=False):
    """Read planning fields for a rebuild recipe from apt's verified Sources index without downloading orig tarballs."""
    options = _apt_sources_options(recipe, base, work, cache)
    result = subprocess.run(['apt-cache', *options, 'showsrc', recipe['debian']['source']],
                            stdout=subprocess.PIPE, text=True, check=False)
    if result.returncode != 0:
        return None
    wanted = recipe['debian']['version']
    for stanza in parse_deb822_stanzas(result.stdout):
        if _field(stanza, 'Version') != wanted:
            continue
        if apply_packaging_patch:
            return _patched_debian_control_metadata(recipe, base, stanza, work, cache)
        binary = _field(stanza, 'Binary')
        package_list = _field(stanza, 'Package-List')
        if not binary or not package_list:
            continue
        out = {
            'Version': recipe['version'],
            'Binary': binary,
            'Package-List': package_list,
        }
        for key in ('Build-Depends', 'Build-Depends-Arch', 'Build-Depends-Indep'):
            value = _field(stanza, key)
            if value:
                out[key] = value
        return out
    return None


def metadata(name, work, root=ROOT, cache=None):
    """Return .dsc planning fields for a recipe without downloading or packing source tarballs when possible."""
    recipe = load(name, root)
    work = Path(work).resolve()
    cache = (cache or root / 'cache').resolve()
    directory = recipe['directory']
    if recipe['kind'] in ('native', 'upstream'):
        control = directory / 'debian/control'
        if control.is_file():
            return metadata_from_control(control, recipe['version'])
    elif recipe['kind'] == 'rebuild':
        base = json.loads((root / 'images/base.json').read_text())
        work.mkdir(parents=True, exist_ok=True)
        found = rebuild_metadata(recipe, base, work, cache,
                                 apply_packaging_patch=packaging_patch_touches_control(directory))
        if found is not None:
            return found
    dsc = prepare(name, work, root=root, cache=cache)
    stanzas = parse_deb822_stanzas(dsc.read_text())
    if not stanzas:
        raise RecipeError(f'{dsc}: empty .dsc')
    stanza = stanzas[0]
    out = {
        'Version': _field(stanza, 'Version'),
        'Binary': _field(stanza, 'Binary'),
        'Package-List': _field(stanza, 'Package-List'),
    }
    for key in ('Build-Depends', 'Build-Depends-Arch', 'Build-Depends-Indep'):
        value = _field(stanza, key)
        if value:
            out[key] = value
    return out


def prepare(name, work, root=ROOT, cache=None, components=(), prebuilt=()):
    recipe = load(name, root)
    cache = cache or root / 'cache'
    sources = json.loads((root / 'sources.json').read_text())
    base = json.loads((root / 'images/base.json').read_text())
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    upstream = upstream_version(recipe['version'])
    tree = work / f'{recipe["source"]}-{upstream}'
    directory = recipe['directory']
    if prebuilt and recipe['kind'] != 'native':
        raise RecipeError(f'{name}: --prebuilt is only supported for native recipes')
    if recipe['kind'] == 'native':
        tree.mkdir()
        copy_tree(directory, tree, skip=('recipe.json',))
        (tree / 'recipe.json').unlink(missing_ok=True)
        for key, prebuilt_dir in prebuilt:
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9-]*', key):
                raise RecipeError(f'{name}: prebuilt {key} is not a valid directory name')
            src_dir = Path(prebuilt_dir).resolve()
            if not src_dir.is_dir():
                raise RecipeError(f'{name}: prebuilt directory {src_dir} does not exist')
            copy_tree(src_dir, tree / key)
        fmt = '3.0 (native)'
    elif recipe['kind'] == 'upstream':
        spec = recipe['upstream']
        orig = work / f'{recipe["source"]}_{upstream}.orig.tar.gz'
        if 'git' in spec:
            checkout = work / 'checkout'
            git_checkout(spec, sources, checkout)
            with tarfile.open(orig, 'w:gz') as archive:
                archive.add(checkout, arcname=f'{recipe["source"]}-{upstream}',
                            filter=lambda info: info.replace(uid=0, gid=0, uname='', gname='', mtime=0, deep=False))
            checkout.rename(tree)
        else:
            url, digest = pinned(spec, sources)
            archive = download(url, digest, cache / 'sources')
            orig = work / f'{recipe["source"]}_{upstream}.orig{compression(archive)}'
            shutil.copy2(archive, orig)
            unpack(orig, tree, spec.get('strip', 1))
            # A pin's extra sources become Debian component tarballs
            # (orig-<key>), which dpkg-source unpacks in <key>/.
            for key, extra in (sources[spec['pin']].get('extra_sources') or {}).items() \
                    if 'pin' in spec and not spec.get('payload') else ():
                if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9-]*', key):
                    raise RecipeError(f'{name}: extra source {key} is not a valid component name')
                component = download(extra['source_url'], extra['sha256'], cache / 'sources')
                if component.read_bytes()[:4] == b'PK\x03\x04':
                    target = work / f'{recipe["source"]}_{upstream}.orig-{key}.tar.gz'
                    unpack_zip_component(component, tree / key, target, key)
                else:
                    target = work / f'{recipe["source"]}_{upstream}.orig-{key}{compression(component)}'
                    shutil.copy2(component, target)
                    unpack(target, tree / key)
            for key, component in components:
                if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9-]*', key):
                    raise RecipeError(f'{name}: component {key} is not a valid component name')
                comp_path = Path(component).resolve()
                target = work / f'{recipe["source"]}_{upstream}.orig-{key}{compression(comp_path)}'
                shutil.copy2(comp_path, target)
                unpack(target, tree / key)
        if (tree / 'debian').exists():
            shutil.rmtree(tree / 'debian')
        copy_tree(directory / 'debian', tree / 'debian')
        key = spec.get('pin') or spec.get('git')
        if key:
            # debian/rules reads the pinned identity instead of repeating it.
            record = sources[key]
            (tree / 'debian/aurora-pin').write_text(
                f'repository={record["repository"]}\ncommit={record["commit"]}\nversion={record.get("version", "")}\n')
        fmt = '3.0 (quilt)'
    else:
        tree = debian_source(recipe, base, work, cache)
        packaging = directory / 'packaging.patch'
        if packaging.is_file():
            # stdout is the .dsc path build-package reads; patch reports on stderr.
            subprocess.run(['patch', '-p1', '--no-backup-if-mismatch', '-i', str(packaging)], cwd=tree, check=True,
                           stdout=sys.stderr)
        patches = sorted((directory / 'patches').glob('*.patch')) if (directory / 'patches').is_dir() else []
        if 'patch_bundle' in recipe:
            patches = bundle_patches(recipe['patch_bundle'], work, cache) + patches
            if len({p.name for p in patches}) != len(patches):
                raise RecipeError(f'{name}: duplicate patch name')
        if patches:
            series = tree / 'debian/patches/series'
            series.parent.mkdir(parents=True, exist_ok=True)
            existing = series.read_text() if series.exists() else ''
            names = []
            for patch in patches:
                target = 'aurora-' + patch.name
                if (series.parent / target).exists():
                    raise RecipeError(f'{name}: patch {target} already exists in Debian source')
                shutil.copy2(patch, series.parent / target)
                names.append(target)
            series.write_text(existing + ('' if not existing or existing.endswith('\n') else '\n')
                              + '\n'.join(names) + '\n')
        fmt = (tree / 'debian/source/format').read_text().strip()
    (tree / 'debian/source').mkdir(parents=True, exist_ok=True)
    (tree / 'debian/source/format').write_text(fmt + '\n')
    entry = changelog_entry(recipe, source_date_epoch(recipe))
    changelog = tree / 'debian/changelog'
    previous = changelog.read_text() if recipe['kind'] == 'rebuild' and changelog.exists() else ''
    changelog.write_text(entry + previous if previous else entry.rstrip('\n') + '\n')
    environment = dict(os.environ, SOURCE_DATE_EPOCH=str(source_date_epoch(recipe)))
    subprocess.run(['dpkg-source', '-b', tree.name], cwd=work, check=True, env=environment,
                   stdout=subprocess.DEVNULL)
    dsc = work / f'{recipe["source"]}_{recipe["version"].split(":")[-1]}.dsc'
    if not dsc.is_file():
        raise RecipeError(f'{name}: dpkg-source did not produce {dsc.name}')
    return dsc


def fetch_upstream(name, root=ROOT, cache=None):
    """Download and verify a recipe's pinned upstream archive; return (commit, path, suffix)."""
    recipe = load(name, root)
    if recipe['kind'] != 'upstream' or 'pin' not in recipe.get('upstream', {}):
        raise RecipeError(f'{name}: fetch requires a pinned upstream recipe')
    cache = cache or root / 'cache'
    sources = json.loads((root / 'sources.json').read_text())
    url, digest = pinned(recipe['upstream'], sources)
    archive = download(url, digest, cache / 'sources').resolve()
    commit = sources[recipe['upstream']['pin']]['commit']
    return commit, archive, compression(archive)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    command = commands.add_parser('prepare', help='write the source package and print its .dsc path')
    command.add_argument('name')
    command.add_argument('work', type=Path)
    command.add_argument('--component', action='append', default=[], metavar='NAME=ARCHIVE',
                         help='attach an additional 3.0 (quilt) component tarball (orig-NAME)')
    command.add_argument('--prebuilt', action='append', default=[], metavar='NAME=DIR',
                         help='copy a prebuilt directory into a 3.0 (native) source tree under NAME/')
    command = commands.add_parser('metadata', help='print .dsc planning fields as JSON without unpacking sources')
    command.add_argument('name')
    command.add_argument('work', type=Path)
    command = commands.add_parser('fetch', help='download the pinned upstream archive and print COMMIT PATH')
    command.add_argument('name')
    command = commands.add_parser('field', help='print one recipe field (for build-package)')
    command.add_argument('name')
    command.add_argument('field')
    command = commands.add_parser('check', help='validate every recipe')
    args = parser.parse_args()
    try:
        if args.command == 'prepare':
            components = []
            for item in args.component:
                if '=' not in item:
                    raise RecipeError(f'--component expects NAME=ARCHIVE, got {item!r}')
                components.append(tuple(item.split('=', 1)))
            prebuilt = []
            for item in args.prebuilt:
                if '=' not in item:
                    raise RecipeError(f'--prebuilt expects NAME=DIR, got {item!r}')
                prebuilt.append(tuple(item.split('=', 1)))
            print(prepare(args.name, args.work.resolve(), components=components, prebuilt=prebuilt))
        elif args.command == 'metadata':
            print(json.dumps(metadata(args.name, args.work.resolve())))
        elif args.command == 'fetch':
            commit, archive, suffix = fetch_upstream(args.name)
            print(f'{commit} {archive} {suffix}')
        elif args.command == 'field':
            value = load(args.name).get(args.field)
            print(json.dumps(value) if isinstance(value, (dict, list, bool)) or value is None else value)
        else:
            names = sorted(path.parent.name for path in (ROOT / 'packages').glob('*/recipe.json'))
            for name in names:
                load(name)
            print(f'{len(names)} recipes valid')
    except RecipeError as error:
        sys.exit(f'recipe: {error}')


if __name__ == '__main__':
    main()
