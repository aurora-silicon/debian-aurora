"""Checks for the build-root cache, nproc defaults and the shared kernel."""
from pathlib import Path
import subprocess
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]


class KernelBuildCacheTests(unittest.TestCase):
    def test_build_package_defaults_to_nproc_logs_parallelism_and_supports_sbuildrc(self):
        script = (ROOT / 'scripts/build-package').read_text()
        self.assertIn('jobs=${AURORA_BUILD_JOBS:-$(nproc)}', script)
        self.assertNotIn('jobs=${AURORA_BUILD_JOBS:-10}', script)
        self.assertIn('echo "Build parallelism: $jobs jobs (nproc=$(nproc))"', script)
        self.assertIn('AURORA_SBUILDRC', script)
        self.assertIn('export SBUILD_CONFIG="$AURORA_SBUILDRC"', script)

        syntax = subprocess.run(['bash', '-n', str(ROOT / 'scripts/build-package')],
                                capture_output=True, text=True)
        self.assertEqual(syntax.returncode, 0, syntax.stderr)

    def test_package_level_workflow_caches_the_buildroot(self):
        workflow_path = ROOT / '.github/workflows/package-level.yml'
        workflow = yaml.safe_load(workflow_path.read_text())
        steps = workflow['jobs']['build']['steps']

        buildroot_steps = [
            s for s in steps
            if s.get('uses', '').startswith('actions/cache@')
            and s.get('with', {}).get('path') == 'cache/build-root-*'
        ]
        self.assertEqual(len(buildroot_steps), 1)
        self.assertEqual(
            buildroot_steps[0]['with']['key'],
            "deb-buildroot-v1-${{ matrix.package.runner }}-${{ hashFiles('images/base.json') }}",
        )

        build = next(s for s in steps if s.get('name') == 'Build natively in a Debian testing container')
        self.assertIn('AURORA_BUILD_JOBS="$(nproc)"', build['run'])

    def test_the_kernel_package_has_no_debconf_script(self):
        rules = (ROOT / 'packages/linux-aurora/debian/rules').read_text()
        self.assertIn('\noverride_dh_installdebconf:\n\n', rules)

    def test_the_shared_kernel_is_verified_before_it_is_packaged(self):
        workflow = yaml.safe_load((ROOT / '.github/workflows/package-level.yml').read_text())
        steps = workflow['jobs']['build']['steps']
        names = [s.get('name') for s in steps]
        self.assertLess(names.index('Verify the shared kernel build'),
                        names.index('Build natively in a Debian testing container'))
        run = steps[names.index('Verify the shared kernel build')]['run']
        for argument in ('--source-ref refs/heads/main', 'kernel-dist.yml', '--deny-self-hosted-runners'):
            self.assertIn(argument, run)

    def test_only_main_saves_the_upstream_inputs(self):
        workflow = yaml.safe_load((ROOT / '.github/workflows/package-level.yml').read_text())
        steps = [s for s in workflow['jobs']['build']['steps']
                 if 'cache/sources' == s.get('with', {}).get('path')]
        self.assertEqual([s['uses'].split('@')[0] for s in steps], ['actions/cache/restore', 'actions/cache/save'])
        restore, save = steps
        self.assertEqual(restore['id'], 'sources')
        self.assertEqual(save['with']['key'], '${{ steps.sources.outputs.cache-primary-key }}')
        for condition in ("github.ref == 'refs/heads/main'", "github.event_name != 'pull_request'",
                          "steps.sources.outputs.cache-hit != 'true'", "steps.source.outputs.key != ''"):
            self.assertIn(condition, save['if'])


if __name__ == '__main__':
    unittest.main()
