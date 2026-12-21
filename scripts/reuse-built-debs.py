#!/usr/bin/env python3
"""Reuse the packages an earlier main run already built from the same inputs.

    reuse-built-debs.py RECIPE --output DIR   (PACKAGE_PLAN holds the plan)

reuse-served-debs.py skips recipes the published channel already serves. When a
run fails or is cancelled nothing is published, and every recipe that did
finish would build again. Its artifact is still there, attested by
package-level.yml on main. This stages those packages when

- the recipe, its sources.json pin, every recipe it build-depends on, the
  archive snapshot and the build tooling are the same at that run's commit and
  at HEAD, and
- the attestation names that run, that commit and main, the packages match the
  attested checksums, and each is one the plan expects at this version.

Anything else means a normal build. The calling job hashes and attests the
staged packages again, so later levels and the signing job check this run as
they always do. Prints hit=true or hit=false for GITHUB_OUTPUT.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import deb_provenance as provenance  # noqa: E402
from recipe import sha256  # noqa: E402

WORKFLOW = '.github/workflows/packages.yml'
MAX_CANDIDATES = 5
MAX_BYTES = 4 * 1024**3


def load_reuse():
    spec = importlib.util.spec_from_file_location('reuse_served_debs', ROOT / 'scripts/reuse-served-debs.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


served = load_reuse()


def log(message):
    print(message, file=sys.stderr)


def gh_json(endpoint):
    return json.loads(subprocess.check_output(['gh', 'api', endpoint], text=True))


def planned(plan, name):
    for level in provenance.LEVELS:
        for item in json.loads(plan.get(level) or '[]'):
            if item['name'] == name:
                return item
    raise SystemExit(f'{name} is not in the plan')


def build_inputs(name, depends):
    """name and every recipe it build-depends on, directly or not."""
    seen, stack = {name}, [name]
    while stack:
        for other in depends[stack.pop()]:
            if other not in seen:
                seen.add(other)
                stack.append(other)
    return sorted(seen)


def same_inputs(commit, names, metadata):
    # These packages were never published, so unlike a served .deb they must
    # also come from the current tooling and build configuration.
    paths = [*served.GLOBAL_BUILD_PATHS, *served.TOOLING_PATHS]
    for name in names:
        paths += served.RECIPE_BUILD_PATHS.get(name, ())
    return (served.build_inputs_unchanged(commit, tuple(paths))
            and all(served.recipe_unchanged(commit, name, metadata[name][1]) for name in names))


def trusted_run(run, repository):
    """Whether run is a packages.yml run of this repository's own main."""
    commit = run.get('head_sha') or ''
    return (run.get('path') == WORKFLOW
            and run.get('event') in ('push', 'workflow_dispatch')
            and run.get('head_branch') == 'main'
            and (run.get('head_repository') or {}).get('full_name') == repository
            and re.fullmatch('[0-9a-f]{40}', commit) is not None
            and served.git('merge-base', '--is-ancestor', commit, 'HEAD').returncode == 0)


def artifacts(repository, name):
    """This recipe's unexpired main artifacts, newest first."""
    found = []
    for attempt in (1, 2, 3):
        listing = gh_json(f'repos/{repository}/actions/artifacts'
                          f'?name=debian-package-{name}-attempt-{attempt}&per_page=30')
        for artifact in listing['artifacts']:
            run = artifact.get('workflow_run') or {}
            if (artifact['name'] == f'debian-package-{name}-attempt-{attempt}' and not artifact['expired']
                    and run.get('head_branch') == 'main' and artifact['size_in_bytes'] <= MAX_BYTES):
                found.append((artifact['id'], attempt, run['id']))
    return sorted(found, reverse=True)


def download(repository, artifact, directory):
    """Extract the flat files of an artifact; reject anything else."""
    archive = directory / 'artifact.zip'
    with archive.open('wb') as stream:
        subprocess.run(['gh', 'api', f'repos/{repository}/actions/artifacts/{artifact}/zip'],
                       stdout=stream, check=True)
    target = directory / 'files'
    target.mkdir()
    with zipfile.ZipFile(archive) as package:
        entries = package.infolist()
        if sum(item.file_size for item in entries) > MAX_BYTES:
            raise ValueError('artifact exceeds its size budget')
        for item in entries:
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.+~_-]*', item.filename):
                raise ValueError(f'unexpected artifact entry {item.filename!r}')
        package.extractall(target)
    archive.unlink()
    return target


def verify(directory, item, repository, commit, run, attempt):
    """The .deb files of an extracted artifact, after every check."""
    manifest = directory / f'debian-package-{item["name"]}.sha256'
    bundle = directory / 'provenance.jsonl'
    if not manifest.is_file() or not bundle.is_file():
        raise ValueError('no attested manifest')
    producer = {'bundle_digest': sha256(bundle),
                'invocation': f'https://github.com/{repository}/actions/runs/{run}/attempts/{attempt}'}
    for environment in ('github-hosted', 'self-hosted'):
        try:
            provenance.verify_manifest(manifest, bundle, {**producer, 'runner_environment': environment},
                                       repository, commit, 'refs/heads/main')
            break
        except ValueError:
            continue
    else:
        raise ValueError('no attestation from that run')
    debs = sorted(directory.glob('*.deb'))
    if not debs or manifest.read_bytes() != provenance.package_checksums(debs):
        raise ValueError('packages do not match the attested manifest')
    names = set()
    for deb in debs:
        provenance.verify_binary(deb, item)
        names.add(deb.name.split('_', 1)[0])
    if not set(item['binaries']) <= names:
        raise ValueError('the earlier build lacks a declared package')
    return debs


def reuse(name, plan, repository, output):
    """Stage an earlier build of name into output. Returns the run used, or None."""
    item = planned(plan, name)
    metadata = served.recipe_metadata()
    names = build_inputs(name, json.loads(plan['depends']))
    if not set(names) <= metadata.keys():
        raise SystemExit('the plan names an unknown recipe')
    runs, tried = {}, 0
    for artifact, attempt, run_id in artifacts(repository, name):
        if run_id not in runs:
            run = gh_json(f'repos/{repository}/actions/runs/{run_id}')
            commit = run.get('head_sha')
            runs[run_id] = commit if trusted_run(run, repository) and same_inputs(commit, names, metadata) else None
        commit = runs[run_id]
        if commit is None:
            continue
        tried += 1
        if tried > MAX_CANDIDATES:
            break
        with tempfile.TemporaryDirectory() as temporary:
            try:
                debs = verify(download(repository, artifact, Path(temporary)), item, repository, commit, run_id, attempt)
            except (ValueError, OSError, zipfile.BadZipFile, subprocess.CalledProcessError) as error:
                log(f'{name}: not reusing run {run_id}: {error}')
                continue
            output.mkdir(parents=True, exist_ok=True)
            for deb in debs:
                shutil.move(str(deb), str(output / deb.name))
        return run_id
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('recipe')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    plan = json.loads(os.environ['PACKAGE_PLAN'])
    run = reuse(args.recipe, plan, os.environ['GITHUB_REPOSITORY'], args.output)
    if run is None:
        log(f'{args.recipe}: no reusable build; building')
    else:
        log(f'{args.recipe}: reusing the attested build of run {run}')
    print(f'hit={"true" if run else "false"}')


if __name__ == '__main__':
    main()
