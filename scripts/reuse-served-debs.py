#!/usr/bin/env python3
"""Reuse signed .deb packages a channel already serves when recipes are unchanged.

    reuse-served-debs.py --packages DIR --channel testing --keyring FILE --releases FILE [--stage-reused PLAN]
    reuse-served-debs.py --stage-reused PLAN --before-level N --packages DIR --channel testing --keyring FILE --releases FILE
    reuse-served-debs.py --plan PLAN --output FILE --channel testing --keyring FILE --releases FILE
    reuse-served-debs.py --verify-plan PLAN --channel CHANNEL

A packages build is not bit-for-bit reproducible, and check-repository.py
rightly refuses to serve two files under one version. For Testing, a recipe
whose packages/<recipe> tree, sources.json pin, transitive build dependencies,
and global build inputs are unchanged since the commit the served snapshot was
built from — and whose expected binaries are already served in the GPG-signed
Testing index — can be skipped during planning and staged directly from the
served channel after full signature, SHA-256 and Debian control verification.

When a recipe is rebuilt anyway (for example on rebuild-all, a new archive
snapshot, a build tooling edit that exercises TOOLING_SMOKE, or a downstream
dependency rebuild whose own version did not change), each rebuilt .deb whose recipe is unchanged is replaced with the
served file so the deployment check still passes. Every other .deb is left as
built, so a recipe changed without a new version is still refused by the
deployment check.

The served snapshot's commit is the target of the first channel release
published after the snapshot was signed (FILE: the repository's releases, as
the GitHub API lists them). Runs that sign a channel do not overlap, so that
release is the snapshot's.
"""
import argparse
import datetime
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
# A snapshot is published minutes after it is signed.
PUBLISH_WINDOW = datetime.timedelta(hours=6)
LEVELS = ('level0', 'level1', 'level2', 'level3', 'level4')
# The archive snapshot every recipe builds against: a move rebuilds them all.
GLOBAL_BUILD_PATHS = ('images/base.json',)
# Shared tooling. An unchanged recipe keeps its served .debs whatever built it
# last (see reuse()), so a full rebuild would be discarded: an edit builds only
# these recipes, one per kind (Architecture: all, native arm64, amd64 cross).
TOOLING_PATHS = ('scripts/build-package', 'scripts/recipe.py', '.github/workflows/package-level.yml')
TOOLING_SMOKE = ('aurora-logos', 'aurora-kbd-light', 'mesa-aurora-fex-guest')
# Build configuration only some recipes read.
RECIPE_BUILD_PATHS = {'fex-emu-rootfs-debian': ('images/base.json',)}


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check = load('check_repository', 'check-repository.py')
signer = check.signer


def served_package_records(release, fetch):
    """{(package, architecture, version): (sha256, Filename, source)} from the
    Packages indexes the signed Release lists, each checked against its digest."""
    found = {}
    sums = release.split('\nSHA256:\n', 1)[1] if '\nSHA256:\n' in release else ''
    for line in sums.splitlines():
        if not line.startswith(' '):
            break
        digest, size, name = line.split()
        if not re.fullmatch(r'main/binary-(arm64|all)/Packages', name):
            continue
        data = fetch(name)
        if data is None or len(data) != int(size) or hashlib.sha256(data).hexdigest() != digest:
            raise SystemExit(f'{name} missing or does not match the signed Release')
        for stanza in data.decode().strip().split('\n\n'):
            if not stanza.strip():
                continue
            fields = {}
            for row in stanza.splitlines():
                key, _, value = row.partition(':')
                if key in ('Package', 'Architecture', 'Version', 'SHA256', 'Filename', 'Source'):
                    fields[key] = value.strip()
            required = ('Package', 'Architecture', 'Version', 'SHA256', 'Filename')
            if any(key not in fields for key in required) or not re.fullmatch('[0-9a-f]{64}', fields['SHA256']):
                raise SystemExit(f'incomplete package record in {name}')
            if not re.fullmatch(r'pool/main/[A-Za-z0-9.+~_-]+\.deb', fields['Filename']):
                raise SystemExit(f'unexpected Filename in {name}: {fields["Filename"]}')
            source = fields.get('Source', fields['Package']).split(' ', 1)[0]
            key = (fields['Package'], fields['Architecture'], fields['Version'])
            record = (fields['SHA256'], fields['Filename'], source)
            if key in found and found[key] != record:
                raise SystemExit(f'conflicting records for {key} across signed Packages indexes')
            found[key] = record
    return found


def served_packages(release, fetch):
    """{(package, architecture, version): (sha256, Filename)} from the Packages
    indexes the signed Release lists, each checked against its digest."""
    return {key: (digest, filename) for key, (digest, filename, _) in served_package_records(release, fetch).items()}


def tag_commit(tag):
    """The commit a release tag points to in this checkout, or None."""
    shown = git('rev-parse', '--verify', '--quiet', f'refs/tags/{tag}^{{commit}}')
    return shown.stdout.strip() if shown.returncode == 0 else None


def snapshot_commit(releases, channel, signed_at, tag_commit=tag_commit):
    """The commit of the first channel release published after signed_at, or None.

    A release created with a branch as its target names that branch, not a
    commit; its tag still names the commit."""
    pattern = re.compile(rf'{re.escape(channel)}-[0-9]{{8}}\.[1-9][0-9]*')
    after = []
    for release in releases:
        if not pattern.fullmatch(release.get('tag_name') or '') or release.get('draft'):
            continue
        published = release.get('published_at')
        if not published:
            continue
        when = datetime.datetime.fromisoformat(published.replace('Z', '+00:00'))
        if signed_at <= when <= signed_at + PUBLISH_WINDOW:
            after.append((when, release['tag_name'], release.get('target_commitish') or ''))
    if not after:
        return None
    _, tag, commit = min(after)
    if not re.fullmatch('[0-9a-f]{40}', commit):
        commit = tag_commit(tag) or ''
    return commit if re.fullmatch('[0-9a-f]{40}', commit) else None


def git(*args):
    return subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True)


def recipe_metadata(root=ROOT):
    """{recipe directory: (Debian source name, sources.json key or None, version)} at HEAD.

    recipe.py reads sources.json under upstream 'pin' (an archive) or 'git' (a
    checkout); the whole record counts, extra sources included."""
    found = {}
    for path in sorted((root / 'packages').glob('*/recipe.json')):
        recipe = json.loads(path.read_text())
        upstream = recipe.get('upstream') or {}
        keys = {upstream[key] for key in ('pin', 'git') if key in upstream}
        if len(keys) > 1:
            raise SystemExit(f'{path}: more than one sources.json key')
        found[path.parent.name] = (recipe['source'], next(iter(keys), None), recipe.get('version'))
    return found


def recipes(root=ROOT):
    """{Debian source name: (recipe directory, sources.json key or None)} at HEAD."""
    return {source: (directory, pin) for directory, (source, pin, _) in recipe_metadata(root).items()}


def build_inputs_unchanged(commit, paths=GLOBAL_BUILD_PATHS):
    """Whether shared build-infrastructure files are identical at commit and HEAD."""
    return git('diff', '--quiet', commit, 'HEAD', '--', *paths).returncode == 0


def recipe_unchanged(commit, directory, pin):
    """Whether the recipe tree, pin and recipe-specific inputs are unchanged."""
    if directory in RECIPE_BUILD_PATHS and not build_inputs_unchanged(commit, RECIPE_BUILD_PATHS[directory]):
        return False
    trees = [git('rev-parse', '--verify', '--quiet', f'{rev}:packages/{directory}') for rev in (commit, 'HEAD')]
    if any(tree.returncode for tree in trees) or trees[0].stdout != trees[1].stdout:
        return False
    if pin is None:
        return True
    pins = []
    for rev in (commit, 'HEAD'):
        shown = git('show', f'{rev}:sources.json')
        if shown.returncode:
            return False
        pins.append(json.loads(shown.stdout).get(pin))
    return pins[0] is not None and pins[0] == pins[1]


def control(deb):
    fields = subprocess.check_output(['dpkg-deb', '-f', str(deb), 'Package', 'Architecture', 'Version', 'Source'],
                                     text=True)
    values = dict(line.split(': ', 1) for line in fields.splitlines() if ': ' in line)
    source = values.get('Source', values['Package']).split(' ', 1)[0]
    return values['Package'], values['Architecture'], values['Version'], source


def _group_served_by_source(served_records):
    by_source = {}
    for (package, arch, version), (digest, filename, source) in served_records.items():
        by_source.setdefault(source, []).append((package, arch, version, digest, filename))
    return by_source


def served_entries_for_recipe(recipe, source, served_by_source):
    """Reuse a source only if its complete planned binary set is served."""
    entries = served_by_source.get(source) or []
    if not entries:
        return None
    version = recipe['version']
    binaries = recipe['binaries']
    if {(package, arch) for package, arch, *_ in entries} != binaries.items():
        return None
    for package, arch, served_version, _, filename in entries:
        if served_version != version:
            return None
        expected_name = f'{package}_{version.split(":", 1)[-1]}_{arch}.deb'
        if Path(filename).name != expected_name:
            return None
    return sorted(entries)


def plan_reusable(levels, depends, served_records, commit, known=None, unchanged=recipe_unchanged,
                  global_unchanged=build_inputs_unchanged, paths_unchanged=build_inputs_unchanged):
    """Partition planned levels into (build_levels, reused_recipes).

    A recipe is reusable only when the archive snapshot is unchanged, its own
    recipe and pin are unchanged, all of its transitive build dependencies are
    also reusable, and its binaries are present in the GPG-signed served index
    at the exact planned version and architectures. A tooling edit also builds
    TOOLING_SMOKE; that does not rebuild the recipes depending on them."""
    if not global_unchanged(commit):
        return [list(members) for members in levels], []
    known = recipes() if known is None else known
    dir_to_meta = {directory: (source, pin) for source, (directory, pin) in known.items()}
    served_by_source = _group_served_by_source(served_records)
    direct_ok = {}
    for members in levels:
        for item in members:
            name = item['name']
            meta = dir_to_meta.get(name)
            if meta is None:
                direct_ok[name] = False
                continue
            source, pin = meta
            direct_ok[name] = (
                bool(unchanged(commit, name, pin))
                and (name not in RECIPE_BUILD_PATHS or paths_unchanged(commit, RECIPE_BUILD_PATHS[name]))
                and served_entries_for_recipe(item, source, served_by_source) is not None
            )

    def reachable(start):
        seen, stack = set(), [start]
        while stack:
            for dep in depends.get(stack.pop(), ()):
                if dep not in seen:
                    seen.add(dep)
                    stack.append(dep)
        return seen

    reusable = {
        name for name, ok in direct_ok.items()
        if ok and all(direct_ok.get(dep, False) for dep in reachable(name))
    }
    if not paths_unchanged(commit, TOOLING_PATHS):
        reusable -= set(TOOLING_SMOKE)
    build_levels = []
    reused_recipes = []
    for level_idx, members in enumerate(levels):
        keep = []
        for item in members:
            name = item['name']
            if name in reusable:
                reused_recipes.append({
                    'level': level_idx,
                    'name': name,
                    'source': dir_to_meta[name][0],
                    'version': item['version'],
                    'binaries': item['binaries'],
                })
            else:
                keep.append(item)
        build_levels.append(keep)
    return build_levels, reused_recipes


def _parse_plan_field(plan, key, default='[]'):
    raw = plan.get(key, default)
    return json.loads(raw) if isinstance(raw, str) else raw


def parse_reused(plan, before_level=None):
    reused = _parse_plan_field(plan, 'reused')
    if not isinstance(reused, list):
        raise SystemExit('plan reused field must be a list')
    if before_level is None:
        return reused
    return [entry for entry in reused if entry['level'] < before_level]


def verify_plan_coverage(plan, channel, root=ROOT):
    """Fail closed unless level0..level4 and reused form a disjoint, exact
    partition of every recipe in packages/*/recipe.json."""
    if channel not in signer.CHANNELS:
        raise SystemExit(f'unknown channel {channel}')
    built = []
    for level in LEVELS:
        entries = _parse_plan_field(plan, level)
        if not isinstance(entries, list):
            raise SystemExit(f'plan {level} field must be a list')
        built.extend(entry['name'] for entry in entries)
    reused = parse_reused(plan)
    if channel == 'edge' and reused:
        raise SystemExit('edge channel must not reuse served packages')
    if len(set(built)) != len(built):
        raise SystemExit('duplicate recipe in planned build levels')
    reused_names = [entry['name'] for entry in reused]
    if len(set(reused_names)) != len(reused_names):
        raise SystemExit('duplicate recipe in reused list')
    overlap = set(built) & set(reused_names)
    if overlap:
        raise SystemExit(f'recipes present in both build levels and reused list: {", ".join(sorted(overlap))}')
    meta = recipe_metadata(root)
    expected = set(meta)
    planned = set(built) | set(reused_names)
    missing = expected - planned
    extra = planned - expected
    if missing or extra:
        raise SystemExit(f'plan does not cover packages/ (missing={sorted(missing)}, extra={sorted(extra)})')
    for entry in reused:
        name = entry['name']
        level = entry.get('level')
        if not isinstance(level, int) or isinstance(level, bool) or not 0 <= level < len(LEVELS):
            raise SystemExit(f'reused recipe {name} has invalid level {level!r}')
        source, _, version = meta[name]
        if entry.get('source') != source or version is None or entry.get('version') != version:
            raise SystemExit(f'reused recipe {name} does not match packages/{name}/recipe.json')
        binaries = entry.get('binaries')
        if not isinstance(binaries, dict) or not binaries:
            raise SystemExit(f'reused recipe {name} has no declared binaries')
    return built, reused


def stage_reused(packages, reused_recipes, served_records, commit, fetch_deb, known=None,
                 unchanged=recipe_unchanged, global_unchanged=build_inputs_unchanged, read=control,
                 metadata=None):
    """Download, verify and atomically stage reused .deb files into packages."""
    if not reused_recipes:
        return []
    if not global_unchanged(commit):
        raise SystemExit('the archive snapshot changed since the served snapshot; cannot reuse recipes')
    if metadata is None and known is None:
        metadata = recipe_metadata()
    if known is None:
        known = {source: (directory, pin) for directory, (source, pin, _) in metadata.items()}
    dir_to_meta = {directory: (source, pin) for source, (directory, pin) in known.items()}
    served_by_source = _group_served_by_source(served_records)
    with tempfile.TemporaryDirectory() as temporary:
        staging = Path(temporary)
        staged = {}
        for entry in reused_recipes:
            name = entry['name']
            meta = dir_to_meta.get(name)
            if meta is None:
                raise SystemExit(f'unknown reused recipe {name}')
            source, pin = meta
            if entry.get('source') != source:
                raise SystemExit(f'reused recipe {name}: source {entry.get("source")!r} != {source!r}')
            if metadata is not None and (metadata[name][2] is None or entry.get('version') != metadata[name][2]):
                raise SystemExit(f'reused recipe {name}: version {entry.get("version")!r} != {metadata[name][2]!r}')
            if not unchanged(commit, name, pin):
                raise SystemExit(f'reused recipe {name} changed since {commit}; cannot reuse')
            entries = served_entries_for_recipe(entry, source, served_by_source)
            if entries is None:
                raise SystemExit(f'reused recipe {name} is missing or mismatched in the signed served index')
            for package, arch, version, digest, filename in entries:
                deb_name = Path(filename).name
                if deb_name in staged or (packages / deb_name).exists():
                    raise SystemExit(f'reused {deb_name} collides with an existing package')
                data = fetch_deb(filename)
                if data is None or hashlib.sha256(data).hexdigest() != digest:
                    raise SystemExit(f'the served {filename} does not match its signed index')
                target = staging / deb_name
                target.write_bytes(data)
                actual = read(target)
                if actual != (package, arch, version, source):
                    raise SystemExit(f'the served {filename} control {actual} does not match index {(package, arch, version, source)}')
                staged[deb_name] = target
        packages.mkdir(parents=True, exist_ok=True)
        for deb_name, target in sorted(staged.items()):
            shutil.move(str(target), str(packages / deb_name))
        return sorted(staged)


def reuse(packages, served, commit, fetch_deb, known=None, unchanged=recipe_unchanged, read=control):
    """Replace each rebuilt .deb of an unchanged recipe with the served file. Returns the names replaced."""
    known = recipes() if known is None else known
    replaced = []
    decided = {}
    for deb in sorted(packages.glob('*.deb')):
        package, arch, version, source = read(deb)
        entry = served.get((package, arch, version))
        if entry is None:
            continue
        digest, filename = entry
        if hashlib.sha256(deb.read_bytes()).hexdigest() == digest:
            continue
        if source not in decided:
            recipe = known.get(source)
            decided[source] = recipe is not None and unchanged(commit, *recipe)
        if not decided[source]:
            continue
        data = fetch_deb(filename)
        if data is None or hashlib.sha256(data).hexdigest() != digest:
            raise SystemExit(f'the served {filename} does not match its signed index')
        deb.write_bytes(data)
        replaced.append(deb.name)
    return replaced


def _resolve_served(args):
    floor = args.floor or check.live_floor(args.channel)
    served = check.served_snapshot(floor, args.keyring, args.channel)
    if served is None:
        return None
    _, signed_at, release, _ = served

    def fetch(name):
        return check.read_floor(urllib.parse.urljoin(floor, name), args.channel)

    commit = snapshot_commit(json.loads(args.releases.read_text()), args.channel, signed_at)
    if commit is None or git('cat-file', '-e', f'{commit}^{{commit}}').returncode:
        return None
    base = floor.rsplit('/dists/', 1)[0] + '/'
    records = served_package_records(release, fetch)

    def fetch_deb(filename):
        return check.read_floor(urllib.parse.urljoin(base, filename), args.channel)

    return commit, records, fetch_deb


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--packages', type=Path)
    parser.add_argument('--channel', required=True)
    parser.add_argument('--keyring', type=Path)
    parser.add_argument('--releases', type=Path)
    parser.add_argument('--floor', help="the channel's served InRelease (default: the live one)")
    parser.add_argument('--plan', type=Path, help='partition a planned build graph into build levels and reused recipes')
    parser.add_argument('--output', type=Path, help='output JSON path for --plan')
    parser.add_argument('--stage-reused', type=Path, help='plan JSON containing reused recipes to verify and stage')
    parser.add_argument('--before-level', type=int, choices=range(1, len(LEVELS) + 1),
                        help='with --stage-reused, stage only reused dependencies strictly before this level')
    parser.add_argument('--verify-plan', type=Path, help='verify a plan covers every recipe without overlap')
    args = parser.parse_args()

    if args.verify_plan:
        built, reused = verify_plan_coverage(json.loads(args.verify_plan.read_text()), args.channel)
        print(f'Plan covers {len(built)} built and {len(reused)} reused recipes for {args.channel}.')
        return

    if args.plan:
        if not args.output or not args.keyring or not args.releases:
            parser.error('--plan requires --output, --keyring and --releases')
        plan_data = json.loads(args.plan.read_text())
        levels = plan_data['levels']
        depends = plan_data.get('depends') or {}
        resolved = _resolve_served(args)
        if resolved is None:
            build_levels, reused_recipes = levels, []
            print(f'No usable served {args.channel} snapshot found; building all recipes.')
        else:
            commit, records, _ = resolved
            build_levels, reused_recipes = plan_reusable(levels, depends, records, commit)
            built_names = [item['name'] for members in build_levels for item in members]
            reused_names = [item['name'] for item in reused_recipes]
            print(f'Served {args.channel} snapshot built from {commit}: '
                  f'building {len(built_names)}, reusing {len(reused_names)}.')
            if built_names:
                print('Building: ' + ', '.join(built_names))
            if reused_names:
                print('Reusing: ' + ', '.join(reused_names))
        args.output.write_text(json.dumps({'levels': build_levels, 'reused': reused_recipes}) + '\n')
        return

    if not args.packages or not args.keyring or not args.releases:
        parser.error('--packages, --keyring and --releases are required')

    reused_recipes = []
    if args.stage_reused:
        reused_recipes = parse_reused(json.loads(args.stage_reused.read_text()), before_level=args.before_level)

    resolved = _resolve_served(args)
    if resolved is None:
        if reused_recipes:
            raise SystemExit(f'Cannot verify served {args.channel} snapshot to stage {len(reused_recipes)} reused recipes')
        print(f'Cannot use served {args.channel} snapshot; every .deb stays as built.')
        return

    commit, records, fetch_deb = resolved
    staged = stage_reused(args.packages, reused_recipes, records, commit, fetch_deb)
    if args.before_level is not None:
        print(f'Served snapshot built from {commit}. Staged {len(staged)} reused dependency .deb(s) '
              f'before level {args.before_level}.')
        return

    served = {key: (digest, filename) for key, (digest, filename, _) in records.items()}
    replaced = reuse(args.packages, served, commit, fetch_deb)
    print(f'Served snapshot built from {commit}. Staged {len(staged)} reused .deb(s); '
          'rebuilt unchanged .deb(s) kept from served: ' + (', '.join(replaced) or 'none'))


if __name__ == '__main__':
    sys.exit(main())
