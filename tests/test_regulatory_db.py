"""Upstream wireless-regdb alternative selection in aurora-system-fixes."""
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / 'packages/aurora-system-fixes'
POSTINST = PKG / 'debian/aurora-system-fixes.postinst'
TRIGGERS = PKG / 'debian/aurora-system-fixes.triggers'


def run_postinst(action, query_output, env_extra=None):
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        log = tmp_path / 'calls.log'
        stub = tmp_path / 'update-alternatives'
        stub.write_text(
            '#!/bin/sh\n'
            'if [ "$1" = "--query" ]; then\n'
            f'  cat "{tmp_path / "query.txt"}"\n'
            '  exit 0\n'
            'fi\n'
            f'printf "%s\\n" "$*" >> "{log}"\n'
        )
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
        (tmp_path / 'query.txt').write_text(query_output)

        env = {'PATH': f'{tmp_path}:/usr/bin:/bin'}
        if env_extra:
            env.update(env_extra)
        subprocess.run(['sh', str(POSTINST), action], check=True, env=env)
        return log.read_text().splitlines() if log.exists() else []


AUTO_QUERY = (
    'Name: regulatory.db\n'
    'Status: auto\n'
    'Value: /lib/firmware/regulatory.db-debian\n'
    'Alternative: /lib/firmware/regulatory.db-debian\n'
    'Alternative: /lib/firmware/regulatory.db-upstream\n'
)


class RegulatoryDbAlternativeTests(unittest.TestCase):
    def test_recipe_triggers_and_postinst_syntax(self):
        recipe = json.loads((PKG / 'recipe.json').read_text())
        self.assertGreaterEqual(
            tuple(int(part) for part in recipe['version'].split('.')),
            (1, 18),
        )
        subprocess.run(['sh', '-n', str(POSTINST)], check=True)
        triggers = TRIGGERS.read_text().splitlines()
        self.assertIn('interest-noawait /usr/lib/firmware/regulatory.db-upstream', triggers)
        self.assertIn('interest-noawait /lib/firmware/regulatory.db-upstream', triggers)

    def test_configure_and_triggered_select_upstream_when_auto(self):
        for action in ('configure', 'triggered'):
            calls = run_postinst(action, AUTO_QUERY)
            self.assertEqual(
                calls,
                ['--set regulatory.db /lib/firmware/regulatory.db-upstream'],
                f'unexpected calls for action={action}',
            )

    def test_preserves_manual_choice_and_respects_guards(self):
        manual_query = AUTO_QUERY.replace('Status: auto', 'Status: manual')
        self.assertEqual(run_postinst('configure', manual_query), [])
        self.assertEqual(run_postinst('triggered', manual_query), [])
        self.assertEqual(run_postinst('configure', AUTO_QUERY, {'DPKG_ROOT': '/mnt'}), [])
        self.assertEqual(run_postinst('abort-upgrade', AUTO_QUERY), [])
        missing_upstream = AUTO_QUERY.replace(
            'Alternative: /lib/firmware/regulatory.db-upstream\n', ''
        )
        self.assertEqual(run_postinst('configure', missing_upstream), [])


if __name__ == '__main__':
    unittest.main()
