"""Check the GPU headers compared by the source tracker."""
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import updatelib as lib  # noqa: E402


@unittest.skipUnless(shutil.which('clang'), 'clang is required for the UAPI comparison')
class UapiTests(unittest.TestCase):
    HEADER = '''#include "drm.h"
#define DRM_ASAHI_GET_PARAMS 0x00
#define DRM_ASAHI_MAX {max}
enum drm_asahi_kind {{ DRM_ASAHI_KIND_A = 1, DRM_ASAHI_KIND_B = {kind_b}, }};
struct drm_asahi_cmd {{ __u32 flags; __u32 {name}; __u64 base;{extra} }};
struct drm_asahi_get_params {{ __u32 param_group; __u32 pad; __u64 pointer; __u64 size; }};
#define DRM_IOCTL_ASAHI_GET_PARAMS DRM_IOWR(DRM_COMMAND_BASE + DRM_ASAHI_GET_PARAMS, struct drm_asahi_get_params)
'''

    def write(self, directory, **values):
        directory.mkdir()
        (directory / 'drm.h').write_text('#include <linux/types.h>\n#include <asm/ioctl.h>\n'
                                         '#define DRM_COMMAND_BASE 0x40\n#define DRM_IOWR(nr,type) _IOWR(\'d\', nr, type)\n')
        params = {'max': 64, 'kind_b': 2, 'name': 'count', 'extra': ''}
        params.update(values)
        (directory / 'asahi_drm.h').write_text(self.HEADER.format(**params))
        return directory

    def report(self, kernel, mesa):
        with tempfile.TemporaryDirectory() as temporary:
            k = self.write(Path(temporary) / 'k', **kernel)
            m = self.write(Path(temporary) / 'm', **mesa)
            return lib.uapi_report(k, m)

    FLAT = """struct prefix { __u64 x; __u64 y; __u64 z; };
struct packet { struct prefix base; __u64 resources; };"""
    WRAPPED = """struct prefix { __u64 x; };
struct middle { struct prefix legacy; __u64 y; };
struct full { struct middle previous; __u64 z; };
struct packet { struct full base; __u64 resources; };"""

    def packets(self, left, right):
        with tempfile.TemporaryDirectory() as temporary:
            dirs = [self.write(Path(temporary) / side) for side in ('k', 'm')]
            for path, text in zip(dirs, (left, right)):
                with (path / 'asahi_drm.h').open('a') as out:
                    out.write(text)
            return lib.uapi_report(*dirs)

    def test_nested_prefix_has_the_same_wire_layout(self):
        for left, right in ((self.FLAT, self.WRAPPED), (self.WRAPPED, self.FLAT)):
            report = self.packets(left, right)
            self.assertTrue(report['compatible'], report)
            self.assertTrue(any('struct packet:' in note for note in report['notes']))

    def test_prefix_comparison_preserves_layout_checks(self):
        for old, new in [('__u64 y', '__s64 y'), ('__u64 z', '__u32 z'),
                         ('__u64 resources', '__s64 resources'),
                         ('__u64 y', '__u64 changed'), ('struct middle previous', '__u64 previous[2]'),
                         ('struct full {', 'struct __attribute__((packed)) full {')]:
            with self.subTest(change=new):
                report = self.packets(self.FLAT, self.WRAPPED.replace(old, new))
                self.assertTrue(any('struct packet:' in c for c in report['conflicts']), report)

    def test_identical_and_extended_layouts_are_compatible(self):
        self.assertTrue(self.report({}, {})['compatible'])
        extended = self.report({'extra': ' __u64 added;'}, {})
        self.assertTrue(extended['compatible'])
        self.assertTrue(any('appends 1 field' in note for note in extended['notes']))
        renamed = self.report({'name': 'flags2'}, {})
        self.assertTrue(renamed['compatible'] and renamed['notes'])

    def test_value_and_layout_changes_conflict(self):
        self.assertFalse(self.report({'max': 32}, {})['compatible'])
        self.assertFalse(self.report({'kind_b': 3}, {})['compatible'])
        moved = self.report({'name': 'count; __u32 inserted'}, {})
        self.assertFalse(moved['compatible'])
