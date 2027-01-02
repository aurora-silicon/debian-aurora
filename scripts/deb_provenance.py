#!/usr/bin/env python3
"""Resolve and verify package artifacts from this workflow run before staging DEBs."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess

from recipe import SOURCE, sha256

NAMESPACE_LABEL = 'namespace-profile-linux-arm64-8x16'
# The long builds use the 32-core size. The 8-core label stays valid for them:
# older builds have it.
NAMESPACE_LARGE_LABEL = 'nscloud-ubuntu-24.04-arm64-32x64'
NAMESPACE_LARGE_PACKAGES = frozenset({'linux-aurora', 'mesa'})
NAMESPACE_AMD64_LABEL = 'namespace-profile-linux-amd64-build'
# Ubicloud registers single-use repository-level runners in the Default group,
# named by their Ubicloud id. Only arm64 recipes go there.
UBICLOUD_LABELS = frozenset({'ubicloud-standard-16-arm', 'ubicloud-standard-30-arm'})
UBICLOUD_RUNNER_NAME = re.compile(r'gr[0-9a-z]{24}')
RECEIPT_TITLE = 'Debian package provenance'
LEVELS = ('level0', 'level1', 'level2', 'level3', 'level4')


def _execution_identity(job):
    started = job.get('started_at')
    completed = job.get('completed_at')
    if not (isinstance(started, str) and started and isinstance(completed, str) and completed):
        return None
    return (started, completed, job.get('runner_id'), job.get('runner_name'),
            job.get('runner_group_name'), tuple(job.get('labels') or ()),
            job.get('status'), job.get('conclusion'))


def effective_job(jobs, run, level, package, runner, allow_namespace, allow_ubicloud=False):
    name = f'{level} / build ({package})'
    matching = [job for job in jobs if job['name'] == name and job['run_id'] == run]
    attempt = max((job['run_attempt'] for job in matching), default=0)
    latest = [job for job in matching if job['run_attempt'] == attempt]
    if len(latest) == 1:
        job = latest[0]
        labels = job['labels'] or ()
        if job['status'] == 'completed' and job['conclusion'] == 'success':
            environment = None
            if job['runner_group_name'] == 'GitHub Actions' and runner in labels:
                environment = 'github-hosted'
            elif (allow_namespace
                  and job['runner_group_name'] == 'Default' and job.get('runner_group_id') == 1
                  and (job.get('runner_name') or '').startswith('nsc-runner-')
                  and ((runner == 'ubuntu-24.04-arm' and labels == [NAMESPACE_LABEL])
                       or (runner == 'ubuntu-24.04-arm' and package in NAMESPACE_LARGE_PACKAGES
                           and labels == [NAMESPACE_LARGE_LABEL])
                       or (runner == 'ubuntu-24.04' and labels == [NAMESPACE_AMD64_LABEL]))):
                environment = 'self-hosted'
            elif (allow_ubicloud and runner == 'ubuntu-24.04-arm'
                  and job['runner_group_name'] == 'Default' and job.get('runner_group_id') == 1
                  and UBICLOUD_RUNNER_NAME.fullmatch(job.get('runner_name') or '')
                  and len(labels) == 1 and labels[0] in UBICLOUD_LABELS):
                environment = 'self-hosted'
            if environment is not None:
                # On a partial rerun GitHub copies untouched successful matrix
                # jobs into the new attempt with a fresh check-run ID but the
                # original execution timestamps and runner identity. Resolve
                # back to the original producing attempt and check run.
                identity = _execution_identity(job)
                if identity is not None:
                    same_exec = [item for item in matching if _execution_identity(item) == identity]
                    origin_attempt = min(item['run_attempt'] for item in same_exec)
                    origins = [item for item in same_exec if item['run_attempt'] == origin_attempt]
                    if len(origins) != 1:
                        raise ValueError(f'{name}: ambiguous original check run for effective execution')
                    job = origins[0]
                return job, environment
    raise ValueError(f'{name}: effective build job did not succeed on an eligible runner')


def planned_recipes(plan, before_level):
    for level in LEVELS[:before_level]:
        for recipe in json.loads(plan[level]):
            if not SOURCE.fullmatch(recipe['name']):
                raise ValueError(f'{level}: invalid recipe name')
            yield level, recipe


def planned_reused(plan, before_level):
    reused = json.loads(plan.get('reused') or '[]')
    selected = []
    for recipe in reused:
        if not SOURCE.fullmatch(recipe['name']):
            raise ValueError('reused: invalid recipe name')
        level = recipe.get('level')
        if not isinstance(level, int) or isinstance(level, bool) or not 0 <= level < len(LEVELS):
            raise ValueError(f'reused {recipe["name"]}: invalid level')
        if level < before_level:
            selected.append(recipe)
    return selected


def gh_pages(endpoint):
    return json.loads(subprocess.check_output(['gh', 'api', '--paginate', '--slurp', endpoint], text=True))


def resolve_artifacts(plan, before_level, repository, run):
    recipes = list(planned_recipes(plan, before_level))
    if not recipes:
        return []
    endpoint = f'repos/{repository}/actions/runs/{run}'
    jobs = [job for page in gh_pages(f'{endpoint}/jobs?filter=all&per_page=100') for job in page['jobs']]
    artifacts = {artifact['id']: artifact for page in gh_pages(f'{endpoint}/artifacts?per_page=100')
                 for artifact in page['artifacts']}
    selected = []
    for level, recipe in recipes:
        package = recipe['name']
        job, environment = effective_job(jobs, run, level, package, recipe['runner'], plan['allow-namespace'] == 'true',
                                         plan.get('allow-ubicloud') == 'true')
        # GitHub records this receipt on the producing check run. The Sigstore
        # certificate's run-attempt URI alone is shared by all matrix siblings.
        receipts = [annotation['message'] for page in gh_pages(
            f'repos/{repository}/check-runs/{job["id"]}/annotations?per_page=100') for annotation in page
            if annotation['annotation_level'] == 'notice' and annotation['title'] == RECEIPT_TITLE]
        receipt = re.fullmatch(r'([1-9][0-9]*) ([0-9a-f]{64})', receipts[0]) if len(receipts) == 1 else None
        if not receipt:
            raise ValueError(f'{package}: check run {job["id"]} has no unique artifact receipt')
        artifact_id, bundle_digest = int(receipt[1]), receipt[2]
        attempt = job['run_attempt']
        name = f'debian-package-{package}-attempt-{attempt}'
        artifact = artifacts.get(artifact_id)
        if not artifact or artifact['expired'] or artifact['name'] != name:
            raise ValueError(f'{package}: check run {job["id"]} did not identify an available {name} artifact')
        selected.append({
            'recipe': recipe, 'name': name, 'id': artifact_id, 'bundle_digest': bundle_digest,
            'runner_environment': environment,
            'invocation': f'https://github.com/{repository}/actions/runs/{run}/attempts/{attempt}',
        })
    return selected


def verify_manifest(manifest, bundle, producer, repository, commit, ref):
    for path in (manifest, bundle):
        if path.is_symlink() or not path.is_file():
            raise ValueError(f'{path}: missing or invalid provenance file')
    if sha256(bundle) != producer['bundle_digest']:
        raise ValueError(f'{bundle}: attestation bundle does not match the producing check run')
    digest = sha256(manifest)
    verified = subprocess.check_output([
        'gh', 'attestation', 'verify', str(manifest), '--bundle', str(bundle), '--repo', repository,
        '--signer-workflow', f'{repository}/.github/workflows/package-level.yml', '--signer-digest', commit,
        '--source-digest', commit, '--source-ref', ref, '--format', 'json',
    ], text=True)
    for entry in json.loads(verified):
        result = entry['verificationResult']
        certificate = result['signature']['certificate']
        if (certificate.get('runnerEnvironment') == producer['runner_environment']
                and certificate.get('runInvocationURI') == producer['invocation'] and any(
                    subject.get('name') == manifest.name and subject.get('digest', {}).get('sha256') == digest
                    for subject in result['statement']['subject'])):
            return
    raise ValueError(f'{manifest.name}: no attestation from the expected runner and run attempt')


def package_checksums(packages):
    # Recreate sha256sum's output on the downloaded filenames instead of giving
    # paths from the artifact to sha256sum --check.
    records = []
    for package in packages:
        if package.is_symlink() or not package.is_file() or any(c in package.name for c in '\\\n\r'):
            raise ValueError(f'{package}: invalid package file')
        records.append(f'{sha256(package)}  {package.name}\n')
    return ''.join(records).encode()


def verify_binary(deb, recipe):
    control = subprocess.check_output([
        'dpkg-deb', '--field', str(deb), 'Package', 'Version', 'Architecture', 'Auto-Built-Package',
    ], text=True)
    fields = dict(line.split(': ', 1) for line in control.splitlines())
    package, version, arch = (fields.get(field, '') for field in ('Package', 'Version', 'Architecture'))
    binaries = recipe['binaries']
    expected_arch = binaries.get(package)
    if expected_arch is None and package in recipe['debug'] and fields.get('Auto-Built-Package') == 'debug-symbols':
        expected_arch = binaries[package.removesuffix('-dbgsym')]
    if expected_arch != arch or version != recipe['version']:
        raise ValueError(f'{deb.name}: {package} {version} {arch} is not declared by {recipe["name"]}')
    if deb.name != f'{package}_{version.split(":", 1)[-1]}_{arch}.deb':
        raise ValueError(f'{deb.name}: filename does not match its Debian binary identity')


def verify_packages(download, output, producers, repository, commit, ref):
    staged = {}
    for producer in producers:
        recipe = producer['recipe']
        directory = download / producer['name']
        if directory.is_symlink():
            raise ValueError(f'{directory}: invalid artifact directory')
        manifest = directory / f'debian-package-{recipe["name"]}.sha256'
        verify_manifest(manifest, directory / 'provenance.jsonl', producer, repository, commit, ref)
        debs = sorted(directory.glob('*.deb'))
        if not debs or manifest.read_bytes() != package_checksums(debs):
            raise ValueError(f'{directory.name}: binary packages do not match the attested manifest')
        for deb in debs:
            verify_binary(deb, recipe)
            if deb.name in staged:
                raise ValueError(f'{deb.name}: multiple producers for the same Debian binary')
            staged[deb.name] = deb
    # Expose only verified DEBs, after every input has passed all checks.
    output.mkdir(parents=True)
    for deb in staged.values():
        (output / deb.name).hardlink_to(deb)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    resolve = commands.add_parser('resolve', help='select the effective producer and artifact for each planned recipe')
    resolve.add_argument('--before-level', type=int, choices=range(1, len(LEVELS) + 1), default=len(LEVELS))
    verify = commands.add_parser('verify', help='stage only binaries from the selected and verified artifacts')
    verify.add_argument('download', type=Path)
    verify.add_argument('output', type=Path)
    args = parser.parse_args()
    repository = os.environ['GITHUB_REPOSITORY']
    if args.command == 'resolve':
        plan = json.loads(os.environ['PACKAGE_PLAN'])
        producers = resolve_artifacts(plan, args.before_level, repository, int(os.environ['GITHUB_RUN_ID']))
        reused = planned_reused(plan, args.before_level)
        if not producers and not reused:
            raise ValueError('no planned package artifacts')
        with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
            print('artifact-ids=' + ','.join(str(producer['id']) for producer in producers), file=output)
            print('producers=' + json.dumps(producers, separators=(',', ':')), file=output)
            print('has-reused=' + ('true' if reused else 'false'), file=output)
    else:
        verify_packages(args.download, args.output, json.loads(os.environ['PACKAGE_PRODUCERS']),
                        repository, os.environ['GITHUB_SHA'], os.environ['GITHUB_REF'])


if __name__ == '__main__':
    main()
