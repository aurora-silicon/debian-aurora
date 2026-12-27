import importlib.machinery
import importlib.util
import json
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / 'packages' / 'aurora-gnome-topbar'


def load_script(path: Path, name: str):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class AuroraGnomeTopbarTests(unittest.TestCase):
    def test_recipe_and_files_present(self):
        recipe = json.loads((PKG / 'recipe.json').read_text(encoding='utf-8'))
        self.assertEqual(recipe['source'], 'aurora-gnome-topbar')
        self.assertEqual(recipe['kind'], 'native')
        self.assertEqual(recipe['alarm'], ['aurora-gnome-topbar'])

        for name in (
            'aurora-topbar-extension.js',
            'aurora-topbar-geometry.js',
            'aurora-topbar-stylesheet.css',
            'aurora-topbar-metadata.json',
            'aurora-topbar-prefs.js',
            '60_aurora-topbar.gschema.override',
            'org.gnome.shell.extensions.aurora-topbar.gschema.xml',
            'aurora-gnome-topbar-enable',
            'aurora-gnome-topbar-enable.service',
            '60-aurora-topbar-gdm.dconf',
            '60-aurora-topbar-gdm.locks',
            'aurora-gdm-monitors-sync',
            '60-aurora-gdm-monitors-sync-gdm.conf',
            '60-aurora-gdm-monitors-sync-user.conf',
            'aurora-gdm-monitors-sync-logout@.service',
            'debian/control',
            'debian/copyright',
            'debian/rules',
            'debian/aurora-gnome-topbar.postinst',
            'debian/aurora-gnome-topbar.postrm',
        ):
            self.assertTrue((PKG / name).is_file(), f'missing {name}')

        meta = json.loads((PKG / 'aurora-topbar-metadata.json').read_text(encoding='utf-8'))
        self.assertEqual(meta['uuid'], 'aurora-topbar@aurorasilicon.org')
        self.assertEqual(meta['settings-schema'], 'org.gnome.shell.extensions.aurora-topbar')
        self.assertIn('50', meta['shell-version'])
        self.assertIn('51', meta['shell-version'])
        for mode in ('user', 'gdm', 'unlock-dialog', 'initial-setup'):
            self.assertIn(mode, meta['session-modes'])

        schema_root = ET.parse(PKG / 'org.gnome.shell.extensions.aurora-topbar.gschema.xml').getroot()
        schema = schema_root.find("./schema[@id='org.gnome.shell.extensions.aurora-topbar']")
        self.assertIsNotNone(schema)

    def test_debian_gdm_dconf_and_image_inclusion(self):
        rules = (PKG / 'debian' / 'rules').read_text(encoding='utf-8')
        self.assertIn('/usr/share/gdm/dconf/60-aurora-topbar', rules)
        self.assertIn('/usr/share/gdm/dconf/locks/60-aurora-topbar', rules)
        self.assertIn('/usr/libexec/aurora-gnome-topbar-enable', rules)
        self.assertIn('/usr/libexec/aurora-gdm-monitors-sync', rules)
        self.assertIn('gdm.service.d/60-aurora-gdm-monitors-sync.conf', rules)
        self.assertIn('user@.service.d/60-aurora-gdm-monitors-sync.conf', rules)
        self.assertIn('system/aurora-gdm-monitors-sync-logout@.service', rules)
        self.assertIn('graphical-session-pre.target.wants/aurora-gnome-topbar-enable.service', rules)

        postinst = (PKG / 'debian' / 'aurora-gnome-topbar.postinst').read_text(encoding='utf-8')
        self.assertIn('/usr/share/gdm/generate-config', postinst)

        build_image = (ROOT / 'scripts' / 'build-image').read_text(encoding='utf-8')
        gnome_block = build_image.split('  gnome) recommends=--install-recommends', 1)[1].split('esac', 1)[0]
        self.assertIn('aurora-gnome-topbar', gnome_block)

    def test_gdm_monitors_sync_debian_paths(self):
        mod = load_script(PKG / 'aurora-gdm-monitors-sync', 'aurora_gdm_monitors_sync')
        self.assertEqual(mod.GDM_ROOT, Path('/var/lib/gdm3'))

        with tempfile.TemporaryDirectory() as tmp:
            gdm_root = Path(tmp) / 'gdm3'
            seat_cfg = gdm_root / 'seat0' / 'config'
            legacy_cfg = gdm_root / '.config'
            seat_cfg.mkdir(parents=True)
            legacy_cfg.mkdir(parents=True)

            dirs = mod.gdm_config_dirs(gdm_root)
            self.assertEqual(dirs, [seat_cfg, legacy_cfg])

            sample = b'<monitors version="2"><configuration></configuration></monitors>\n'
            self.assertTrue(mod.sync_to_dir(seat_cfg, sample))
            self.assertEqual((seat_cfg / 'monitors.xml').read_bytes(), sample)
            # Second sync with identical content is a no-op.
            self.assertFalse(mod.sync_to_dir(seat_cfg, sample))

        # Check Debian-gdm recognition without touching host /etc/passwd.
        fake_pw = pwd.struct_passwd(('Debian-gdm', 'x', 120, 120, 'GDM', '/var/lib/gdm3', '/bin/false'))
        orig_getpwuid = pwd.getpwuid
        try:
            pwd.getpwuid = lambda uid: fake_pw if uid == 120 else orig_getpwuid(uid)
            self.assertTrue(mod.is_gdm_uid(120, Path('/nonexistent')))
        finally:
            pwd.getpwuid = orig_getpwuid

    def test_monitors_sync_uses_only_the_systems_python(self):
        self.assertEqual((PKG / 'aurora-gdm-monitors-sync').read_text().splitlines()[0], '#!/usr/bin/python3 -I')

    def test_named_pipes_do_not_block(self):
        # GDM waits for this script, so a pipe left by a user must not hang it.
        script = f'''
import importlib.machinery, importlib.util, os, stat, sys
from pathlib import Path
loader = importlib.machinery.SourceFileLoader('sync', {str(PKG / 'aurora-gdm-monitors-sync')!r})
mod = importlib.util.module_from_spec(importlib.util.spec_from_loader('sync', loader))
loader.exec_module(mod)
pipe = Path(sys.argv[1]) / 'monitors.xml'
os.mkfifo(pipe)
assert mod.read_valid_monitors_xml(pipe, os.getuid()) is None
assert mod.sync_to_dir(pipe.parent, b'data')
assert stat.S_ISREG(os.lstat(pipe).st_mode) and pipe.read_bytes() == b'data'
'''
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([sys.executable, '-B', '-c', script, tmp], check=True, timeout=20)

    def test_enable_script_strv_helpers(self):
        mod = load_script(PKG / 'aurora-gnome-topbar-enable', 'aurora_gnome_topbar_enable')
        self.assertEqual(mod.parse_gsettings_strv('@as []'), [])
        self.assertEqual(
            mod.parse_gsettings_strv("['foo@bar', 'aurora-topbar@aurorasilicon.org']"),
            ['foo@bar', 'aurora-topbar@aurorasilicon.org'],
        )
        self.assertEqual(
            mod.format_gsettings_strv(['a', 'b']),
            "['a', 'b']",
        )

    def test_deb_scripts_shell_syntax(self):
        for script in ('aurora-gnome-topbar.postinst', 'aurora-gnome-topbar.postrm'):
            res = subprocess.run(['sh', '-n', str(PKG / 'debian' / script)], check=False)
            self.assertEqual(res.returncode, 0, f'{script} failed sh -n')

    def test_logout_sync_template_unit(self):
        user_drop = (PKG / '60-aurora-gdm-monitors-sync-user.conf').read_text(encoding='utf-8')
        user_lines = user_drop.splitlines()
        self.assertIn('Wants=aurora-gdm-monitors-sync-logout@%i.service', user_lines)
        self.assertIn('ExecStartPre=+-/usr/libexec/aurora-gdm-monitors-sync --uid %i', user_lines)
        self.assertFalse(any(line.startswith('ExecStopPost=') for line in user_lines))

        logout_unit = (PKG / 'aurora-gdm-monitors-sync-logout@.service').read_text(encoding='utf-8')
        logout_lines = logout_unit.splitlines()
        self.assertIn('BindsTo=user@%i.service', logout_lines)
        self.assertIn('After=user@%i.service', logout_lines)
        self.assertIn('Type=oneshot', logout_lines)
        self.assertIn('RemainAfterExit=yes', logout_lines)
        self.assertIn('ExecStart=/usr/bin/true', logout_lines)
        self.assertIn('ExecStop=-/usr/libexec/aurora-gdm-monitors-sync --from-uid %i', logout_lines)
        self.assertFalse(any(line.startswith('User=') for line in logout_lines))

        if shutil.which('systemd-analyze'):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                sysdir = root / 'usr/lib/systemd/system'
                (sysdir / 'user@.service.d').mkdir(parents=True)
                (root / 'usr/bin').mkdir(parents=True)
                (root / 'usr/libexec').mkdir(parents=True)
                (sysdir / 'user@.service').write_text(
                    '[Unit]\nDescription=User Manager for UID %i\n\n'
                    '[Service]\nUser=%i\nExecStart=/usr/bin/true\n',
                    encoding='utf-8',
                )
                for stub in ('sysinit.target', 'basic.target', 'shutdown.target', 'system.slice', '-.slice'):
                    (sysdir / stub).write_text('[Unit]\nDefaultDependencies=no\n', encoding='utf-8')
                (sysdir / 'user@.service.d/60-aurora-gdm-monitors-sync.conf').write_text(user_drop, encoding='utf-8')
                (sysdir / 'aurora-gdm-monitors-sync-logout@.service').write_text(logout_unit, encoding='utf-8')
                for exe in (root / 'usr/bin/true', root / 'usr/libexec/aurora-gdm-monitors-sync'):
                    exe.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
                    exe.chmod(0o755)
                res = subprocess.run(
                    ['systemd-analyze', f'--root={root}', '--man=no', 'verify',
                     'aurora-gdm-monitors-sync-logout@1000.service', 'user@1000.service'],
                    capture_output=True, text=True, check=False,
                )
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


if __name__ == '__main__':
    unittest.main()
