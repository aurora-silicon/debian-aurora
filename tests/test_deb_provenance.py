import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import deb_provenance as provenance


class PackageProvenanceTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.download = self.root / 'unsigned'
        artifact = self.download / 'debian-package-aura'
        artifact.mkdir(parents=True)
        self.deb = artifact / 'aura_1_arm64.deb'
        self.deb.write_bytes(b'package bytes')
        self.manifest = artifact / f'{artifact.name}.sha256'
        self.manifest.write_text(f'{hashlib.sha256(self.deb.read_bytes()).hexdigest()}  {self.deb.name}\n')
        self.plan = {
            'allow-gcp': 'true',
            'level0': json.dumps([{'name': 'aura', 'runner': 'ubuntu-24.04-arm'}]),
            'level1': '[]',
            'level2': '[]',
            'level3': '[]',
        }
        self.job = {
            'name': 'level0 / build (aura)', 'run_id': 42, 'run_attempt': 2,
            'status': 'completed', 'conclusion': 'success',
            'runner_group_name': 'aurora-gcp-arm64', 'labels': ['aurora-gcp-arm64'],
        }
        self.certificate = {
            'runnerEnvironment': 'self-hosted',
            'runInvocationURI': f'https://github.com/{provenance.REPOSITORY}/actions/runs/42/attempts/2',
        }
        self.subject = {
            'name': self.manifest.name,
            'digest': {'sha256': hashlib.sha256(self.manifest.read_bytes()).hexdigest()},
        }

    def verify(self):
        result = {
            'signature': {'certificate': self.certificate},
            'statement': {'subject': [self.subject]},
        }
        with patch.object(provenance.subprocess, 'check_output',
                          return_value=json.dumps([{'verificationResult': result}])):
            provenance.verify_packages(self.download, self.root / 'candidate', self.plan, [self.job],
                                       42, 'a' * 40)

    def test_gcp_manifest_stages_verified_package(self):
        self.verify()
        self.assertEqual((self.root / 'candidate' / self.deb.name).read_bytes(), b'package bytes')

    def test_hosted_fallback_requires_hosted_provenance(self):
        self.plan['allow-gcp'] = 'false'
        self.job.update(runner_group_name='GitHub Actions', labels=['ubuntu-24.04-arm'])
        self.certificate['runnerEnvironment'] = 'github-hosted'
        self.verify()

    def test_rejects_gcp_label_in_wrong_group(self):
        self.job['runner_group_name'] = 'other'
        with self.assertRaisesRegex(ValueError, 'no successful build job'):
            self.verify()

    def test_rejects_attestation_from_wrong_attempt(self):
        self.job['run_attempt'] = 1
        with self.assertRaisesRegex(ValueError, 'no attestation'):
            self.verify()

    def test_rejects_attestation_for_another_recipe(self):
        self.subject['name'] = 'debian-package-mesa.sha256'
        with self.assertRaisesRegex(ValueError, 'no attestation'):
            self.verify()

    def test_rejects_tampered_package(self):
        self.deb.write_bytes(b'different bytes')
        with self.assertRaisesRegex(ValueError, 'do not match'):
            self.verify()
