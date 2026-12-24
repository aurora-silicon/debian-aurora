# SPDX-License-Identifier: MIT
"""Opt-in aurora-attestation-client and aurora-attestation-verifier Debian packages."""
from pathlib import Path
import json
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
CONTROL = (ROOT / 'packages/aurora-platform/debian/control').read_text()
RULES = (ROOT / 'packages/aurora-platform/debian/rules').read_text()
RECIPE = json.loads((ROOT / 'packages/aurora-platform/recipe.json').read_text())


class AttestationPackageTests(unittest.TestCase):
    def stanza(self, name):
        match = re.search(rf'(?ms)^Package:\s+{re.escape(name)}\n.*?(?=\nPackage:|\Z)', CONTROL)
        self.assertIsNotNone(match, f'Package: {name} missing from debian/control')
        return match.group(0)

    def test_client_stanza_and_install(self):
        stanza = self.stanza('aurora-attestation-client')
        self.assertIn('python3', stanza)
        self.assertIn('Suggests: tpm2-tools', stanza)
        self.assertIn('$(call INSTALL,aurora-attestation-client) install-attestation-client', RULES)

    def test_verifier_stanza_and_install(self):
        stanza = self.stanza('aurora-attestation-verifier')
        for dep in ('python3', 'python3-cbor2', 'python3-cryptography', 'openssl'):
            self.assertIn(dep, stanza)
        self.assertIn('$(call INSTALL,aurora-attestation-verifier) install-attestation-stage1', RULES)

    def test_recipe_tracks_alarm_parity(self):
        self.assertIn('aurora-attestation-client', RECIPE['alarm'])
        self.assertIn('aurora-attestation-verifier', RECIPE['alarm'])

    def test_no_systemd_units_enabled(self):
        self.assertNotIn('aurora-attestation', RULES.split('override_dh_installsystemd:', 1)[1])


if __name__ == '__main__':
    unittest.main()
