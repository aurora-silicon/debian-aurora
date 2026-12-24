#!/usr/bin/env python3
"""Propose Debian Aurora recipe updates for tracked upstream branches.

`plan` is read-only with respect to GitHub: it writes a patch and a result
record under --output. `open-pr` and `merge` act on GitHub with the workflow
token. Shares scripts/trackerlib.py with alarm-aurora, fedora-aurora and
nixos-aurora.
"""
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import trackerlib as tl  # noqa: E402
import updatelib as lib  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SIMPLE_RECIPES = (
    'alsa-ucm-conf-aurora', 'aurora-bless', 'aurora-camera-denoise', 'aurora-diag',
    'aurora-kbd-light', 'aurora-neo-platform-config', 'aurora-speaker-upgrade',
    'aurora-xart', 'speakerguardd-v2',
)
MESA_CONSUMERS = ('mesa-aurora-fex-guest', 'aurora-flatpak-gl')
RECIPES = {
    'kernel-aurora': 'linux-aurora',
    'aura': 'aura',
    'mesa-aurora': 'mesa',
    'aurora-firstboot': 'aurora-platform',
    'fex-emu': 'fex-emu',
    'aurora-steam-native': 'aurora-steam-native',
    'uboot-aurora': 'uboot-aurora',
    **{name: name for name in SIMPLE_RECIPES},
}
KINDS = {'kernel-aurora': 'kernel', 'mesa-aurora': 'mesa'}
CI_WORKFLOWS = ['packages.yml', 'checks.yml']
# The only files a tracker proposal may change.
PATCH_PATHS = [
    r'sources\.json',
    r'packages/linux-aurora/(recipe\.json|debian/control|debian/rules)',
    r'packages/aura/(recipe\.json|debian/build-qualification\.json)',
    r'packages/(mesa|mesa-aurora-fex-guest|aurora-flatpak-gl)/recipe\.json',
    r'packages/(aurora-platform|fex-emu|aurora-steam-native|uboot-aurora)/recipe\.json',
    rf"packages/({'|'.join(SIMPLE_RECIPES)})/recipe\.json",
]
# fex-emu tracks by hand (merge: manual): the fork's submodules are pinned at
# its gitlinks in sources.json extra_sources, and a reviewer moves them with it.
# upower is a Debian rebuild recipe carrying a patch stack in packages/upower/patches/
# rather than a direct upstream pin, so it is intentionally omitted from tracking.json.


def split_deb_version(version):
    """Split a Debian version into (epoch_and_upstream, revision)."""
    if '-' not in version:
        raise ValueError(f'Debian version has no revision: {version}')
    return version.rsplit('-', 1)


def bump_deb_revision(revision):
    """Increment the trailing integer of a Debian revision (6 -> 7, 1+aurora1 -> 1+aurora2)."""
    match = re.fullmatch(r'(.*?)(\d+)', revision)
    if not match:
        raise ValueError(f'Debian revision does not end with a number: {revision}')
    return f'{match[1]}{int(match[2]) + 1}'


def deb_prerelease(raw):
    """Turn upstream prerelease tokens into Debian-sorting versions (1.0.0b19 -> 1.0.0~b19)."""
    raw = raw.strip()
    if '-' in raw:
        base, _, extra = raw.partition('-')
        return f'{base}~{extra}'
    return re.sub(r'^([0-9]+(?:\.[0-9]+)*)(a|b|rc)([0-9]+(?:\.[0-9]+)*)$', r'\1~\2\3', raw)


def _deb_char_order(ch):
    if not ch:
        return 0
    if ch == '~':
        return -1
    if ch.isalpha():
        return ord(ch)
    return ord(ch) + 256


def _deb_compare_part(left, right):
    ia = ib = 0
    la, lb = len(left), len(right)
    while ia < la or ib < lb:
        while (ia < la and not left[ia].isdigit()) or (ib < lb and not right[ib].isdigit()):
            ca = left[ia] if (ia < la and not left[ia].isdigit()) else ''
            cb = right[ib] if (ib < lb and not right[ib].isdigit()) else ''
            oa, ob = _deb_char_order(ca), _deb_char_order(cb)
            if oa != ob:
                return -1 if oa < ob else 1
            if ca:
                ia += 1
            if cb:
                ib += 1
        sa = ia
        while ia < la and left[ia].isdigit():
            ia += 1
        sb = ib
        while ib < lb and right[ib].isdigit():
            ib += 1
        na = int(left[sa:ia]) if ia > sa else 0
        nb = int(right[sb:ib]) if ib > sb else 0
        if na != nb:
            return -1 if na < nb else 1
    return 0


def deb_version_gt(new_version, old_version):
    """Return True iff new_version strictly sorts above old_version under dpkg's ordering."""
    if shutil.which('dpkg'):
        return subprocess.run(
            ['dpkg', '--compare-versions', new_version, 'gt', old_version], check=False,
        ).returncode == 0

    def split_full(version):
        epoch, sep, rest = version.partition(':')
        epoch_num = int(epoch) if sep else 0
        body = rest if sep else version
        upstream, sep, revision = body.rpartition('-')
        return (epoch_num, upstream, revision) if sep else (epoch_num, body, '')

    ea, ua, ra = split_full(new_version)
    eb, ub, rb = split_full(old_version)
    if ea != eb:
        return ea > eb
    cmp_up = _deb_compare_part(ua, ub)
    if cmp_up != 0:
        return cmp_up > 0
    return _deb_compare_part(ra, rb) > 0


def assert_upgrades(key, new_version, old_version):
    """Verify new_version strictly upgrades old_version under dpkg's ordering."""
    if new_version == old_version:
        raise ValueError(f'{key}: version did not advance ({new_version})')
    if not deb_version_gt(new_version, old_version):
        raise ValueError(f'{key}: {new_version} would not upgrade {old_version}')


def edit_recipe_json(path, old_version, new_version, old_commit, new_commit):
    """Rewrite version and pinned commit mentions in recipe.json while keeping its layout."""
    text = path.read_text()
    pattern = re.compile(r'("version"\s*:\s*)' + re.escape(json.dumps(old_version)))
    if len(pattern.findall(text)) != 1:
        raise ValueError(f'{path}: expected one "version": {json.dumps(old_version)}')
    updated = pattern.sub(lambda m: m[1] + json.dumps(new_version), text, count=1)
    updated = tl.replace_commit(updated, old_commit, new_commit)
    # Validate JSON integrity and verify the requested version landed.
    parsed = json.loads(updated)
    if parsed.get('version') != new_version:
        raise ValueError(f'{path}: version update did not produce {new_version}')
    path.write_text(updated)


def sync_mesa_consumers(root, item, new_version):
    """The host, x86 guest and Flatpak drivers are one source/version unit."""
    pins = tl.load_pins(root)
    host_pin = pins['mesa-aurora']
    if host_pin['commit'] != item['new']:
        raise ValueError('Mesa source pin must move before its recipes')
    guest_pin = dict(pins['mesa-aurora-fex-guest'])
    for field in ('commit', 'version', 'source_url', 'archive_root', 'sha256'):
        if field in host_pin:
            guest_pin[field] = host_pin[field]
    pins['mesa-aurora-fex-guest'] = guest_pin
    tl.write_pins(root, pins)
    for name in MESA_CONSUMERS:
        recipe_path = root / 'packages' / name / 'recipe.json'
        old_version = json.loads(recipe_path.read_text())['version']
        edit_recipe_json(recipe_path, old_version, new_version, item['old'], item['new'])


def update_kernel(root, item):
    directory = root / 'packages/linux-aurora'
    recipe_path = directory / 'recipe.json'
    previous = json.loads(recipe_path.read_text())['version']
    old_upstream, old_rev = split_deb_version(previous)
    new_upstream = tl.rpm_version(item['version'])
    notes = []
    if new_upstream != old_upstream:
        new_rev = '1'
        notes.append(f'kernel version {old_upstream} -> {new_upstream}: review debian/config')
    else:
        new_rev = str(int(old_rev) + 1)
    new_version = f'{new_upstream}-{new_rev}'
    edit_recipe_json(recipe_path, previous, new_version, item['old'], item['new'])

    rules_path = directory / 'debian/rules'
    rules = rules_path.read_text()
    abi_match = re.search(r'^ABINUM\s*:=\s*(\d+)\s*$', rules, flags=re.M)
    if not abi_match:
        raise ValueError('kernel-aurora: expected one ABINUM := <int> in debian/rules')
    old_abi = abi_match.group(1)

    control_path = directory / 'debian/control'
    control = control_path.read_text()
    old_release = f'{old_upstream}-{old_abi}-aurora'
    if control.count(old_release) < 4:
        raise ValueError(f'kernel-aurora: expected {old_release} in debian/control')

    # Every kernel gets a name of its own, so the one before stays installed.
    new_abi = 1 if new_upstream != old_upstream else int(old_abi) + 1
    rules, count = re.subn(r'^(ABINUM\s*:=\s*)\d+\s*$', rf'\g<1>{new_abi}\n', rules, flags=re.M)
    if count != 1:
        raise ValueError('kernel-aurora: expected one ABINUM := <int> in debian/rules')
    rules_path.write_text(rules)
    control = control.replace(old_release, f'{new_upstream}-{new_abi}-aurora')
    control = control.replace(f'Linux {old_upstream}', f'Linux {new_upstream}')
    control_path.write_text(control)
    return previous, new_version, notes


def update_aura(root, item):
    directory = root / 'packages/aura'
    recipe_path = directory / 'recipe.json'
    previous = json.loads(recipe_path.read_text())['version']
    old_upstream, old_rev = split_deb_version(previous)
    new_upstream = old_upstream
    archive = item.get('archive_path')
    if archive and Path(archive).is_file():
        found = lib.read_members(archive, ['VERSION'])
        if 'VERSION' in found:
            raw_ver = found['VERSION'].decode().strip()
            if raw_ver:
                candidate = deb_prerelease(raw_ver)
                if deb_version_gt(candidate, old_upstream):
                    pins = tl.load_pins(root)
                    pins['aura']['version'] = raw_ver
                    tl.write_pins(root, pins)
                    new_upstream = candidate
    new_rev = '1' if new_upstream != old_upstream else bump_deb_revision(old_rev)
    new_version = f'{new_upstream}-{new_rev}'
    edit_recipe_json(recipe_path, previous, new_version, item['old'], item['new'])

    qual_path = directory / 'debian/build-qualification.json'
    record = json.loads(qual_path.read_text())
    record['source_commit'] = item['new']
    record['hardware_tested'] = False
    record.pop('evidence', None)
    qual_path.write_text(json.dumps(record, indent=2) + '\n')
    return previous, new_version, []


def update_recipe(root, item, today):
    """Apply one source update to its Debian recipe. Returns review notes."""
    del today  # Debian versions use upstream commit timestamps or revision bumps.
    key = item['key']
    recipe_name = RECIPES[key]
    recipe_path = root / 'packages' / recipe_name / 'recipe.json'
    notes = []

    if key == 'kernel-aurora':
        previous, new_version, notes = update_kernel(root, item)
    elif key == 'aura':
        previous, new_version, notes = update_aura(root, item)
    elif key == 'mesa-aurora':
        previous = json.loads(recipe_path.read_text())['version']
        old_upstream, old_rev = split_deb_version(previous)
        upstream = item['upstream_version'].replace('-', '~')
        stamp = ''.join(ch for ch in item['new_date'] if ch.isdigit())[:12]
        new_upstream = f'{upstream}.{stamp}.{item["new"][:11]}'
        new_rev = '1' if new_upstream != old_upstream else bump_deb_revision(old_rev)
        new_version = f'{new_upstream}-{new_rev}'
        edit_recipe_json(recipe_path, previous, new_version, item['old'], item['new'])
        sync_mesa_consumers(root, item, new_version)
    elif key == 'uboot-aurora':
        previous = json.loads(recipe_path.read_text())['version']
        old_upstream, _ = split_deb_version(previous)
        match = re.fullmatch(r'(.+\.aurora)(\d+)', old_upstream)
        if not match:
            raise ValueError(f'uboot-aurora: unexpected version format {previous}')
        new_version = f'{match[1]}{int(match[2]) + 1}-1'
        edit_recipe_json(recipe_path, previous, new_version, item['old'], item['new'])
    elif key in ('fex-emu', 'aurora-steam-native'):
        previous = json.loads(recipe_path.read_text())['version']
        old_upstream, old_rev = split_deb_version(previous)
        base = old_upstream.split('+git', 1)[0]
        stamp = ''.join(ch for ch in item['new_date'] if ch.isdigit())[:12]
        new_upstream = f'{base}+git{stamp}.{item["new"][:11]}'
        new_rev = '1' if new_upstream != old_upstream else bump_deb_revision(old_rev)
        new_version = f'{new_upstream}-{new_rev}'
        edit_recipe_json(recipe_path, previous, new_version, item['old'], item['new'])
    elif key in SIMPLE_RECIPES or key == 'aurora-firstboot':
        previous = json.loads(recipe_path.read_text())['version']
        old_upstream, old_rev = split_deb_version(previous)
        new_version = f'{old_upstream}-{bump_deb_revision(old_rev)}'
        edit_recipe_json(recipe_path, previous, new_version, item['old'], item['new'])
    else:
        raise ValueError(f'no recipe adapter for {key}')

    assert_upgrades(key, new_version, previous)
    item['package_version'] = new_version
    return notes


def run_checks(root):
    subprocess.run([sys.executable, 'scripts/recipe.py', 'check'], cwd=root, check=True)
    subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests',
                    '-p', 'test_exact_version_relations.py'], cwd=root, check=True)
    subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests',
                    '-p', 'test_track_sources.py'], cwd=root, check=True)
    aura_commit = tl.load_pins(root)['aura']['commit']
    subprocess.run([sys.executable, 'packages/aura/debian/validate-qualification.py',
                    '--build-only', 'packages/aura/debian/build-qualification.json',
                    aura_commit], cwd=root, check=True)


def ci_inputs(packages):
    del packages  # packages.yml plans and builds dependency levels from the checkout.
    return {}


if __name__ == '__main__':
    tl.main(sys.modules[__name__])
