#!/usr/bin/env python3
"""Verify package manifests from this workflow run before staging DEBs for signing."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

REPOSITORY = 'aurora-silicon/debian-aurora'
SIGNER = f'{REPOSITORY}/.github/workflows/package-level.yml'
GCP_LABEL = 'aurora-gcp-arm64'
GCP_PACKAGES = {'linux-aurora', 'mesa', 'aura'}


def build_invocations(jobs, run, level, package, runner, allow_gcp):
    gcp = allow_gcp and runner == 'ubuntu-24.04-arm' and package in GCP_PACKAGES
    label = GCP_LABEL if gcp else runner
    group = GCP_LABEL if gcp else 'GitHub Actions'
    environment = 'self-hosted' if gcp else 'github-hosted'
    name = f'{level} / build ({package})'
    return {
        (environment, f'https://github.com/{REPOSITORY}/actions/runs/{run}/attempts/{job["run_attempt"]}')
        for job in jobs
        if job['name'] == name and job['run_id'] == run and job['conclusion'] == 'success'
        and job['status'] == 'completed' and job['runner_group_name'] == group
        and label in (job['labels'] or ())
    }


def verify_manifest(manifest, commit, invocations):
    if not invocations:
        raise ValueError(f'{manifest.name}: no successful build job on the expected runner')
    if manifest.is_symlink() or not manifest.is_file():
        raise ValueError(f'{manifest}: missing or invalid package manifest')
    digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    verified = subprocess.check_output([
        'gh', 'attestation', 'verify', str(manifest), '--repo', REPOSITORY,
        '--signer-workflow', SIGNER, '--signer-digest', commit,
        '--source-digest', commit, '--source-ref', 'refs/heads/main', '--format', 'json',
    ], text=True)
    for entry in json.loads(verified):
        result = entry['verificationResult']
        certificate = result['signature']['certificate']
        invocation = certificate.get('runnerEnvironment'), certificate.get('runInvocationURI')
        if invocation in invocations and any(
            subject.get('name') == manifest.name and subject.get('digest', {}).get('sha256') == digest
            for subject in result['statement']['subject']
        ):
            return
    raise ValueError(f'{manifest.name}: no attestation from the expected runner and run attempt')


def package_checksums(packages):
    # Recreate sha256sum's output on the downloaded filenames instead of giving
    # paths from the artifact to sha256sum --check.
    records = []
    for package in packages:
        if package.is_symlink() or not package.is_file() or any(c in package.name for c in '\\\n\r'):
            raise ValueError(f'{package}: invalid package file')
        with package.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        records.append(f'{digest}  {package.name}\n')
    return ''.join(records).encode()


def verify_packages(download, output, plan, jobs, run, commit):
    allow_gcp = plan['allow-gcp'] == 'true'
    output.mkdir()
    for level in ('level0', 'level1', 'level2', 'level3'):
        for recipe in json.loads(plan[level]):
            package, runner = recipe['name'], recipe['runner']
            artifact = f'debian-package-{package}'
            directory = download / artifact
            if directory.is_symlink():
                raise ValueError(f'{directory}: invalid artifact directory')
            manifest = directory / f'{artifact}.sha256'
            verify_manifest(manifest, commit, build_invocations(jobs, run, level, package, runner, allow_gcp))
            debs = sorted(directory.glob('*.deb'))
            if not debs or manifest.read_bytes() != package_checksums(debs):
                raise ValueError(f'{artifact}: binary packages do not match the attested manifest')
            for deb in debs:
                (output / deb.name).hardlink_to(deb)


def main():
    download, output = map(Path, sys.argv[1:])
    run = int(os.environ['GITHUB_RUN_ID'])
    commit = os.environ['GITHUB_SHA']
    plan = json.loads(os.environ['PACKAGE_PLAN'])
    pages = subprocess.check_output([
        'gh', 'api', '--paginate', '--slurp',
        f'repos/{REPOSITORY}/actions/runs/{run}/jobs?filter=all&per_page=100',
    ], text=True)
    jobs = [job for page in json.loads(pages) for job in page['jobs']]
    verify_packages(download, output, plan, jobs, run, commit)


if __name__ == '__main__':
    main()
