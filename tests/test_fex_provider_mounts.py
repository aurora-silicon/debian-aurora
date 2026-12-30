"""The FEX guest graphics provider and its bind are read-only, nosuid and nodev.

alarm-aurora's and fedora-aurora's tests of aurora-fex-rootfs use the same
mount doubles: a stack of "path device busy flags" lines, newest last, so the
overlay and its binds are modelled without mounting anything. A bind takes its
source's flags and adds its own options, as util-linux applies them to the new
bind; a bind remount sets the flags of the newest mount at a path.
"""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
UNIT = ROOT / 'packages/mesa-aurora-fex-guest/debian/mesa-aurora-fex-guest.aurora-fex-mesa.service'
SCRIPT = ROOT / 'packages/fex-emu/debian/aurora-fex-rootfs'
PROVIDER = '/usr/share/guestos/aurora-fex-mesa'

MOUNT_DOUBLES = {
    'mountpoint': '''#!/bin/bash
[[ $1 == -q ]] && shift
grep -q "^$1 " "$TEST_ROOT/mounts"
''',
    'umount': '''#!/bin/bash
printf 'umount %s\\n' "$*" >> "$TEST_ROOT/log"
line=$(grep -n "^$1 " "$TEST_ROOT/mounts" | tail -n1) || exit 32
[[ $(cut -d' ' -f3 <<<"${line#*:}") == 0 ]] || exit 32
sed -i "${line%%:*}d" "$TEST_ROOT/mounts"
''',
    'mount': '''#!/bin/bash
printf 'mount %s\\n' "$*" >> "$TEST_ROOT/log"
if [[ $1 == -o && $2 == remount,bind,* && $# == 3 ]]; then
  [[ ${REMOUNT_FAILS:-no} == no ]] || exit 1
  line=$(grep -n "^$3 " "$TEST_ROOT/mounts" | tail -n1) || exit 32
  read -r path dev busy _ <<<"${line#*:}"
  sed -i "${line%%:*}s|.*|$path $dev $busy ${2#remount,bind,}|" "$TEST_ROOT/mounts"
  exit 0
fi
[[ $1 == --bind && $2 == -o && $# == 5 ]] || exit 2
read -r _ dev _ flags <<<"$(grep "^$4 " "$TEST_ROOT/mounts" | tail -n1)"
flags=$(printf '%s\\n' ${flags//,/ } ${3//,/ } | sort -u | paste -sd,)
echo "$5 ${dev:?} 0 $flags" >> "$TEST_ROOT/mounts"
''',
    'stat': '''#!/bin/bash
[[ $1 == -c && $2 == %d ]] || exit 2
dev=$(grep "^$3 " "$TEST_ROOT/mounts" | tail -n1 | cut -d' ' -f2)
echo "${dev:-root}"
''',
}

# A Debian guest: the x86-64 loader and the layer's x86-64 driver side by side.
X86_64 = b'\x7fELF\x02\x01\x01' + bytes(9) + b'\x03\x00\x3e\x00'
TREE = {'.aurora-mesa-commit': b'', 'usr/lib/x86_64-linux-gnu/ld-linux-x86-64.so.2': X86_64,
        'usr/lib/x86_64-linux-gnu/libvulkan_asahi.so': X86_64}


class OverlayUnitTests(unittest.TestCase):
    def test_guest_vulkan_manifest(self):
        unit = UNIT.read_text().splitlines()
        pre = next(line for line in unit if line.startswith('ExecStartPre=')).split('=', 1)[1]
        helper, top, base, run = pre.split()
        self.assertIn('RuntimeDirectory=' + Path(run).name, unit)
        self.assertIn(f'lowerdir={top}:{run}:{base} {PROVIDER}', UNIT.read_text())
        with tempfile.TemporaryDirectory() as tmp:
            layer, guest, runtime = [Path(tmp) / name for name in ('layer', 'base', 'run')]
            icds = Path('usr/share/vulkan/icd.d')
            stock = guest / icds / 'asahi_icd.json'
            replacement = layer / icds / 'aurora_icd.x86_64.json'
            library = layer / 'usr/lib/x86_64-linux-gnu/libvulkan_aurora.so'
            output = runtime / icds / stock.name
            cmd = [UNIT.parent / Path(helper).name, layer, guest, runtime]
            for path in (stock, replacement, library):
                path.parent.mkdir(parents=True, exist_ok=True)
            runtime.mkdir()
            data = {'file_format_version': '1.0.1',
                    'ICD': {'library_path': 'libvulkan_asahi.so', 'api_version': '1.4.354'}}
            stock.write_text(json.dumps(data))
            replacement.write_text('{}')
            subprocess.run(cmd, check=True)
            self.assertFalse(output.exists())
            library.write_bytes(X86_64)
            subprocess.run(cmd, check=True)
            self.assertEqual(json.loads(stock.read_text()), data)
            self.assertEqual(json.loads(output.read_text()),
                             dict(data, ICD=dict(data['ICD'], library_arch='32')))
            for text in ('{', '{}', json.dumps(dict(data, ICD=dict(data['ICD'], library_arch='64'))),
                         json.dumps(dict(data, ICD=dict(data['ICD'], library_path='other.so')))):
                stock.write_text(text)
                subprocess.run(cmd, check=True)
                self.assertFalse(output.exists())
            stock.unlink()
            subprocess.run(cmd, check=True)
            self.assertFalse(output.exists())

    def test_overlay_is_read_only_nosuid_nodev(self):
        starts = [line for line in UNIT.read_text().splitlines() if line.startswith('ExecStart=')]
        self.assertEqual(len(starts), 1)
        args = starts[0].split()
        self.assertEqual(args[1:4], ['-t', 'overlay', 'overlay'])
        options = args[args.index('-o') + 1].split(',')
        self.assertTrue({'ro', 'nosuid', 'nodev'} <= set(options), options)


class RootfsBindTests(unittest.TestCase):
    def run_select(self, mounts, remount_fails=False, tree=TREE):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        provider, run = root / 'provider', root / 'run/fex-emu'
        for name, data in tree.items():
            (provider / name).parent.mkdir(parents=True, exist_ok=True)
            (provider / name).write_bytes(data)
        names = {'provider': str(provider), 'rootfs': str(run / 'rootfs')}
        (root / 'mounts').write_text(''.join(f'{names[p]} {d} {b} {f}\n' for p, d, b, f in mounts))
        (root / 'log').touch()
        bin_dir = root / 'bin'
        bin_dir.mkdir()
        for name, text in MOUNT_DOUBLES.items():
            (bin_dir / name).write_text(text)
            (bin_dir / name).chmod(0o755)
        script = SCRIPT.read_text()
        self.assertIn(f'provider={PROVIDER}\n', script)
        self.assertIn('dir=/run/fex-emu\n', script)
        script = script.replace(f'provider={PROVIDER}\n', f'provider={provider}\n')
        script = script.replace('dir=/run/fex-emu\n', f'dir={run}\n')
        env = dict(os.environ, PATH=f'{bin_dir}:{os.environ["PATH"]}', TEST_ROOT=str(root),
                   REMOUNT_FAILS='yes' if remount_fails else 'no')
        result = subprocess.run(['sh', '-c', script], env=env, stderr=subprocess.PIPE, text=True)
        reverse = {v: k for k, v in names.items()}
        stack = [line.split() for line in (root / 'mounts').read_text().splitlines()]
        flags = {reverse[p]: set(f.split(',')) for p, _, _, f in stack}
        config = run / 'Config.json'
        selected = json.loads(config.read_text()) if config.exists() else None
        return result, [(reverse[p], d, b) for p, d, b, _ in stack], flags, selected, str(run / 'rootfs')

    def test_new_bind_is_read_only_nosuid_nodev(self):
        # Also over a provider mounted read-only only, as before.
        for provider_flags in ('ro', 'ro,nosuid,nodev'):
            with self.subTest(provider=provider_flags):
                result, stack, flags, selected, rootfs = self.run_select([('provider', 'ovl1', 0, provider_flags)])
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(stack, [('provider', 'ovl1', '0'), ('rootfs', 'ovl1', '0')])
                self.assertEqual(flags['rootfs'], {'ro', 'nosuid', 'nodev'})
                self.assertEqual(selected, {'Config': {'RootFS': rootfs}})

    def test_layer_driver_under_the_new_or_the_old_name(self):
        # Mesa renames libvulkan_asahi.so to libvulkan_aurora.so.
        lib = 'usr/lib/x86_64-linux-gnu/'
        base = {k: v for k, v in TREE.items() if not k.endswith('libvulkan_asahi.so')}
        for driver in ('libvulkan_aurora.so', 'libvulkan_asahi.so'):
            with self.subTest(driver=driver):
                result, _, _, selected, rootfs = self.run_select(
                    [('provider', 'ovl1', 0, 'ro')], tree=dict(base, **{lib + driver: X86_64}))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(selected, {'Config': {'RootFS': rootfs}})
        result, stack, _, selected, _ = self.run_select([('provider', 'ovl1', 0, 'ro')], tree=base)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(stack, [('provider', 'ovl1', '0')])
        self.assertIsNone(selected)

    def test_kept_bind_gets_nosuid_nodev(self):
        # A bind made read-only only, before this, that a program still uses.
        result, stack, flags, selected, rootfs = self.run_select(
            [('provider', 'ovl1', 0, 'ro'), ('rootfs', 'ovl1', 1, 'ro')])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(stack, [('provider', 'ovl1', '0'), ('rootfs', 'ovl1', '1')])
        self.assertEqual(flags['rootfs'], {'ro', 'nosuid', 'nodev'})
        self.assertEqual(selected, {'Config': {'RootFS': rootfs}})

    def test_failed_remount_leaves_no_runtime_rootfs(self):
        result, _, _, selected, _ = self.run_select([('provider', 'ovl1', 0, 'ro')], remount_fails=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIsNone(selected)
        self.assertIn('nosuid and nodev', result.stderr)


if __name__ == '__main__':
    unittest.main()
