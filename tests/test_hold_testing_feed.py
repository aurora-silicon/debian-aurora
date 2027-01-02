import re
from pathlib import Path
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
JOBS = yaml.safe_load((ROOT / '.github/workflows/packages.yml').read_text())['jobs']


def signs(event, setting, ref='refs/heads/main', level0='success'):
    """Evaluate the sign job's condition for one run."""
    values = {'github.event_name': event, 'vars.AUTO_DEPLOY_TESTING': setting, 'github.ref': ref,
              'github.repository': 'aurora-silicon/debian-aurora', 'needs.plan.result': 'success'}
    values.update({f'needs.level{n}.result': level0 if n == 0 else 'skipped' for n in range(5)})
    text = JOBS['sign']['if'].strip().removeprefix('${{').removesuffix('}}').replace('!cancelled()', 'True')
    text = re.sub(r'\b(?:github|vars|needs)\.[\w.]+', lambda name: repr(values[name[0]]), text)
    return eval(text.replace('&&', ' and ').replace('||', ' or ').strip(), {'__builtins__': {}})


class HoldTestingFeedTests(unittest.TestCase):
    def test_a_push_publishes_unless_the_feed_is_held(self):
        self.assertTrue(signs('push', ''))
        self.assertTrue(signs('push', 'true'))
        self.assertFalse(signs('push', 'false'))

    def test_a_manual_run_publishes_a_held_feed(self):
        self.assertTrue(signs('workflow_dispatch', 'false'))

    def test_the_other_conditions_still_hold(self):
        self.assertFalse(signs('workflow_dispatch', '', ref='refs/heads/topic'))
        self.assertFalse(signs('push', '', level0='failure'))

    def test_nothing_is_published_without_signing(self):
        self.assertIn('sign', JOBS['publish']['needs'])
        self.assertIn("needs.sign.result == 'success'", JOBS['publish']['if'])
        self.assertEqual(JOBS['deploy']['needs'], 'publish')
        self.assertIn("needs.publish.result == 'success'", JOBS['deploy']['if'])


if __name__ == '__main__':
    unittest.main()
