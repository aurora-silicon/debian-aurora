#!/usr/bin/env python3
"""Keep the .deb a channel already serves when an unchanged recipe is rebuilt.

    reuse-served-debs.py --packages DIR --channel testing --keyring FILE --releases FILE

A packages run rebuilds every recipe, and the builds are not bit-for-bit
reproducible. A rebuilt .deb at a version the channel already serves has other
bytes, and check-repository.py rightly refuses to serve two files under one
version. That stopped Testing even when no recipe had changed.

For each .deb in DIR whose package, architecture and version the channel serves
with other bytes, this puts the served file in its place when the recipe that
builds it is unchanged: its packages/<recipe> tree and its sources.json pin are
the same at HEAD as at the commit the served snapshot was built from. The
served file is read from the channel and must match the SHA256 in its signed
index. Every other .deb is left as built, so a recipe changed without a new
version is still refused by the deployment check.

The served snapshot's commit is the target of the first channel release
published after the snapshot was signed (FILE: the repository's releases, as
the GitHub API lists them). Runs that sign a channel do not overlap, so that
release is the snapshot's. When it cannot be found, nothing is replaced.
"""
import argparse
import datetime
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
import urllib.parse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
# A snapshot is published minutes after it is signed.
PUBLISH_WINDOW = datetime.timedelta(hours=6)


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check = load('check_repository', 'check-repository.py')
signer = check.signer


def served_packages(release, fetch):
    """{(package, architecture, version): (sha256, Filename)} from the Packages
    indexes the signed Release lists, each checked against its digest."""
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
            fields = {}
            for row in stanza.splitlines():
                key, _, value = row.partition(':')
                if key in ('Package', 'Architecture', 'Version', 'SHA256', 'Filename'):
                    fields[key] = value.strip()
            if len(fields) != 5 or not re.fullmatch('[0-9a-f]{64}', fields['SHA256']):
                raise SystemExit(f'incomplete package record in {name}')
            if not re.fullmatch(r'pool/main/[A-Za-z0-9.+~_-]+\.deb', fields['Filename']):
                raise SystemExit(f'unexpected Filename in {name}: {fields["Filename"]}')
            found[fields['Package'], fields['Architecture'], fields['Version']] = (
                fields['SHA256'], fields['Filename'])
    return found


def snapshot_commit(releases, channel, signed_at):
    """The commit of the first channel release published after signed_at, or None."""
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
            after.append((when, release.get('target_commitish') or ''))
    if not after:
        return None
    commit = min(after)[1]
    return commit if re.fullmatch('[0-9a-f]{40}', commit) else None


def git(*args):
    return subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True)


def recipes(root=ROOT):
    """{Debian source name: (recipe directory, sources.json key or None)} at HEAD.

    recipe.py reads sources.json under upstream 'pin' (an archive) or 'git' (a
    checkout); the whole record counts, extra sources included."""
    found = {}
    for path in sorted((root / 'packages').glob('*/recipe.json')):
        recipe = json.loads(path.read_text())
        upstream = recipe.get('upstream') or {}
        keys = {upstream[key] for key in ('pin', 'git') if key in upstream}
        if len(keys) > 1:
            raise SystemExit(f'{path}: more than one sources.json key')
        found[recipe['source']] = (path.parent.name, next(iter(keys), None))
    return found


def recipe_unchanged(commit, directory, pin):
    """Whether packages/directory and its sources.json pin are the same at commit and HEAD."""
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


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--packages', type=Path, required=True)
    parser.add_argument('--channel', required=True)
    parser.add_argument('--keyring', type=Path, required=True)
    parser.add_argument('--releases', type=Path, required=True)
    parser.add_argument('--floor', help="the channel's served InRelease (default: the live one)")
    args = parser.parse_args()
    floor = args.floor or check.live_floor(args.channel)
    served = check.served_snapshot(floor, args.keyring, args.channel)
    if served is None:
        print(f'The {args.channel} channel serves nothing yet; every .deb stays as built.')
        return
    _, signed_at, release, _ = served

    def fetch(name):
        return check.read_floor(urllib.parse.urljoin(floor, name), args.channel)

    commit = snapshot_commit(json.loads(args.releases.read_text()), args.channel, signed_at)
    if commit is None or git('cat-file', '-e', f'{commit}^{{commit}}').returncode:
        print(f'Cannot tell which commit built the served {args.channel} snapshot; every .deb stays as built.')
        return
    base = floor.rsplit('/dists/', 1)[0] + '/'
    replaced = reuse(args.packages, served_packages(release, fetch), commit,
                     lambda filename: check.read_floor(urllib.parse.urljoin(base, filename), args.channel))
    print(f'Served snapshot built from {commit}. Recipe unchanged, served .deb kept: '
          + (', '.join(replaced) or 'none'))


if __name__ == '__main__':
    sys.exit(main())
