"""scripts/check-basics.py on synthetic Debian image roots.

alarm-aurora's tests for the same checks, with Debian's file layout, plus
cases for what Debian does differently: /etc/default/locale, common-auth,
the vendor PAM directory and "other", sudo-i, and logind's main file.
"""
from pathlib import Path
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/check-basics.py'
BOOT = '2025cecd-807c-5835-9ad4-e547cfdeb279'
PREAMBLE = '# Aurora: look for this installation only on the disk GRUB started from.\n'


def load_checker():
    spec = importlib.util.spec_from_file_location('check_basics', SCRIPT)
    checker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(checker)
    return checker


def write(path, text='', mode=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_text(text)
    if mode:
        path.chmod(mode)


def link(path, target):
    path.parent.mkdir(parents=True, exist_ok=True)
    os.symlink(target, path)


def logos(usr):
    for size in (16, 22, 24, 32, 48, 64, 96, 128, 256, 512):
        for directory, name in (('apps', 'aurora-logo-icon'), ('places', 'start-here')):
            write(usr / f'share/icons/hicolor/{size}x{size}/{directory}/{name}.png', b'\x89PNG\r\n\x1a\n')
    write(usr / 'share/pixmaps/system-logo-white.png', b'\x89PNG\r\n\x1a\n')


def aurora_source(channel, suite):
    return (f'Types: deb\nURIs: https://aurorasilicon.org/debian-aurora/{channel}\nSuites: {suite}\n'
            'Components: main\nSigned-By: /usr/share/keyrings/aurora-archive-keyring.gpg\n')


def debian_source(suites, security):
    return (f'Types: deb\nURIs: https://deb.debian.org/debian\nSuites: {suites}\n\n'
            f'Types: deb\nURIs: https://security.debian.org/debian-security\nSuites: {security}\n')


# Touch ID as the Debian image should have it: pam-auth-update's common-auth
# offers the fingerprint to sudo, sudo -i and polkit only, in front of the
# password; the lock screens use their packages' fingerprint stacks; a short
# power-button press suspends.
COMMON_AUTH_TOUCHID = (
    'auth\t[success=ignore default=1]\tpam_succeed_if.so service in sudo:sudo-i:polkit-1 quiet\n'
    'auth\t[success=2 default=ignore]\tpam_fprintd.so\n'
    'auth\t[success=1 default=ignore]\tpam_unix.so nullok\n'
    'auth\trequisite\t\t\tpam_deny.so\n'
    'auth\trequired\t\t\tpam_permit.so\n')
# Debian's own common-auth, before any fingerprint profile.
COMMON_AUTH = ('auth\t[success=1 default=ignore]\tpam_unix.so nullok\n'
               'auth\trequisite\t\t\tpam_deny.so\n'
               'auth\trequired\t\t\tpam_permit.so\n')
STACK = '@include common-auth\n@include common-account\n'
FPRINTD = 'auth sufficient pam_fprintd.so\n'
LOGIN = ('auth optional pam_faildelay.so delay=3000000\nauth requisite pam_nologin.so\n'
         '@include common-auth\nauth optional pam_group.so\n@include common-account\n')
SU = 'auth sufficient pam_rootok.so\n@include common-auth\n@include common-account\n'
# gdm-password, kde and plasmalogin as Debian ships them (auth lines).
GREETER = ('auth requisite pam_nologin.so\nauth required pam_succeed_if.so user != root quiet_success\n'
           '@include common-auth\n-auth optional pam_kwallet5.so\n')
# gdm-fingerprint and kde-fingerprint as Debian ships them (auth lines).
LOCK = ('auth requisite pam_nologin.so\nauth required pam_succeed_if.so user != root quiet_success\n'
        'auth required pam_fprintd.so\nauth optional pam_gnome_keyring.so\n')
LOGIND_DEFAULTS = '# See logind.conf(5).\n[Login]\n#HandlePowerKey=poweroff\n#HandleLidSwitch=suspend\n'
LOGIND = '[Login]\nHandlePowerKey=suspend\nHandlePowerKeyLongPress=poweroff\n'
SEP_DROP_IN = 'usr/lib/systemd/logind.conf.d/05-aurora-sep.conf'
# accounts-daemon.service as Debian ships it (its sandbox), and aurora-system-fixes' drop-in for it.
ACCOUNTS_DAEMON = ('[Service]\nExecStart=/usr/libexec/accounts-daemon\nStateDirectory=AccountsService\nProtectSystem=strict\n'
                   'ReadWritePaths=\\\n  -/etc/gdm3/daemon.conf \\\n  /etc/ \\\n  -/var/log/lastlog \\\n  -/var/mail/\n'
                   'ReadOnlyPaths=\\\n  /run/systemd/seats/\n')
ACCOUNTS_DROP_IN = 'accounts-daemon.service.d/50-aurora-adduser.conf'
FIXES = ROOT / 'packages/aurora-system-fixes'
# Its drop-in for GNOME's first setup.
SETUP_DROP_IN = 'user/gnome-initial-setup-copy-worker.service.d/50-aurora-gdm3-src.conf'
POWERDEVIL = ''.join(f'[{group}][SuspendAndShutdown]\nPowerButtonAction=1\n'
                     for group in ('AC', 'Battery', 'LowBattery'))


def touchid_files(root, profile):
    pam = root / 'etc/pam.d'
    write(pam / 'common-auth', COMMON_AUTH_TOUCHID)
    write(pam / 'common-account', 'account required pam_unix.so\n')
    write(pam / 'other', STACK + '@include common-password\n@include common-session\n')
    write(pam / 'sudo', 'session required pam_limits.so\n' + STACK)
    write(pam / 'sudo-i', 'session required pam_limits.so\n' + STACK)
    write(root / 'usr/lib/pam.d/polkit-1', STACK)
    write(pam / 'login', LOGIN)
    write(pam / 'su', SU)
    write(pam / 'su-l', SU)
    write(pam / 'sshd', STACK)
    if profile == 'gnome':
        write(pam / 'gdm-fingerprint', LOCK)
        write(pam / 'gdm-password', GREETER)
    if profile == 'kde':
        write(pam / 'kde-fingerprint', LOCK)
        write(pam / 'kde', GREETER)
        write(root / 'usr/lib/pam.d/plasmalogin', GREETER)
        write(root / 'etc/xdg/powerdevilrc', POWERDEVIL)
    write(root / 'etc/systemd/logind.conf', LOGIND_DEFAULTS)
    write(root / SEP_DROP_IN, LOGIND)


# What Debian's packages enable on a desktop and nothing can start on demand.
SERVICES = (('switcheroo-control.service', 'graphical.target.wants'), ('ModemManager.service', 'multi-user.target.wants'),
            ('keyboard-setup.service', 'sysinit.target.wants'), ('console-setup.service', 'multi-user.target.wants'))


class CheckBasicsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.base = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def fresh(self):
        self.temporary.cleanup()
        self.setUp()

    def check(self, *arguments):
        return subprocess.run([sys.executable, str(SCRIPT), *arguments], stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True)

    def desktop_root(self, profile):
        root = self.base / 'root'
        u, e = root / 'usr', root / 'etc'
        # Debian's merged /usr.
        link(root / 'bin', 'usr/bin')
        link(root / 'lib', 'usr/lib')
        write(e / 'default/locale', 'LANG=en_US.UTF-8\n')
        write(e / 'locale.conf', 'LANG=en_US.UTF-8\n')
        write(u / 'lib/locale/locale-archive', b'\0en_US.utf8\0')
        link(e / 'systemd/system/multi-user.target.wants/NetworkManager.service',
             '/usr/lib/systemd/system/NetworkManager.service')
        write(u / 'lib/systemd/system/systemd-timesyncd.service', '[Service]\nExecStart=/usr/lib/systemd/systemd-timesyncd\n')
        link(e / 'systemd/system/sysinit.target.wants/systemd-timesyncd.service',
             '/usr/lib/systemd/system/systemd-timesyncd.service')
        write(e / 'apt/sources.list.d/aurora.sources', aurora_source('testing', 'aurora'))
        write(e / 'apt/preferences.d/aurora.pref',
              (ROOT / 'packages/aurora-archive-keyring/aurora.pref').read_text())
        write(e / 'apt/apt.conf.d/20listchanges', 'APT::Periodic::Update-Package-Lists "1";\n')
        write(e / 'apt/sources.list.d/debian.sources', debian_source('forky forky-updates', 'forky-security'))
        write(u / 'lib/os-release', 'ID=debian\nVERSION_CODENAME=forky\n')
        link(e / 'os-release', '../usr/lib/os-release')
        touchid_files(root, profile)
        # Debian's set-user-ID programs; polkitd 127 and later leaves its agent
        # helper without the bit on systemd systems and enables its socket.
        for name in ('sudo', 'su', 'passwd', 'mount', 'umount', 'chsh', 'gpasswd'):
            write(u / 'bin' / name, mode=0o4755)
        write(u / 'lib/dbus-1.0/dbus-daemon-launch-helper', mode=0o4754)
        # adduser's own files, as its modules name them.
        write(u / 'share/perl5/Debian/AdduserCommon.pm', "my $lockfile;\nmy $lockfile_path = '/run/adduser';\n")
        write(u / 'share/perl5/Debian/AdduserStatefile.pm',
              "our $STATE_DIR = '/var/lib/adduser';\nour $LOCK_FILE = \"$STATE_DIR/state.lock\";\n")
        if profile != 'minimal':
            logos(u)
            write(u / 'lib/systemd/system/accounts-daemon.service', ACCOUNTS_DAEMON)
            write(u / 'lib/systemd/system' / ACCOUNTS_DROP_IN, (FIXES / 'accounts-daemon-adduser.conf').read_text())
            for unit, target in (('cups.socket', 'sockets.target.wants'), ('cups.path', 'multi-user.target.wants'),
                                 ('avahi-daemon.service', 'multi-user.target.wants'), *SERVICES):
                write(u / 'lib/systemd/system' / unit, '[Install]\nWantedBy=multi-user.target\n')
                link(e / 'systemd/system' / target / unit, f'/usr/lib/systemd/system/{unit}')
            write(u / 'lib/polkit-1/polkit-agent-helper-1', mode=0o755)
            write(u / 'lib/systemd/system/polkit-agent-helper.socket', '[Socket]\nListenStream=/run/polkit/agent-helper.socket\n')
            link(e / 'systemd/system/sockets.target.wants/polkit-agent-helper.socket',
                 '/usr/lib/systemd/system/polkit-agent-helper.socket')
        if profile == 'gnome':
            write(u / 'bin/gnome-terminal', mode=0o755)
            write(u / 'share/applications/org.gnome.Terminal.desktop')
            write(u / 'bin/gnome-control-center', mode=0o755)
            write(u / 'share/backgrounds/gnome/adwaita-l.jxl')
            write(u / 'share/glib-2.0/schemas/org.gnome.desktop.background.gschema.xml',
                  "<key name=\"picture-uri\" type=\"s\">\n<default>'file:///usr/share/backgrounds/gnome/adwaita-l.jxl'</default>")
            write(u / 'share/applications/firefox.desktop')
            write(root / 'etc/hostname', 'aurora\n')
            write(u / 'share/glib-2.0/schemas/org.gnome.shell.gschema.xml',
                  "<key name=\"favorite-apps\" type=\"as\">\n<default>\n[ 'firefox-esr.desktop', 'org.gnome.Nautilus.desktop' ]\n</default>")
            write(u / 'share/glib-2.0/schemas/95_aurora-dock.gschema.override',
                  "[org.gnome.shell]\nfavorite-apps=['firefox.desktop', 'org.gnome.Nautilus.desktop']\n")
            # Debian builds GDM and the setup's copy worker with different folders.
            write(u / 'sbin/gdm3', b'\0Moving %s to /run/gdm3/gnome-initial-setup\0')
            write(u / 'libexec/gnome-initial-setup-copy-worker', b'\0/run/gdm/gnome-initial-setup\0')
            write(u / 'lib/systemd/user/gnome-initial-setup-copy-worker.service',
                  '[Service]\nExecStart=/usr/libexec/gnome-initial-setup-copy-worker\n')
            write(u / 'lib/systemd' / SETUP_DROP_IN, (FIXES / 'gnome-initial-setup-copy-worker.conf').read_text())
        if profile == 'kde':
            write(u / 'bin/konsole', mode=0o755)
            write(u / 'share/applications/org.kde.konsole.desktop')
            write(u / 'share/applications/kcm_networkmanagement.desktop')
            for name in ('Next', 'Air', 'Horos', 'Altai', 'Kokkini', 'Canopee', 'Cluster', 'Flow', 'Mountain'):
                write(u / f'share/wallpapers/{name}/contents/images/1920x1080.png')
            write(u / 'share/plasma/look-and-feel/org.debian.desktop/contents/defaults')
            # systemctl enable plasmalogin.service links its Alias=.
            write(u / 'lib/systemd/system/plasmalogin.service', '[Service]\nExecStart=/usr/bin/plasmalogin\n')
            link(e / 'systemd/system/display-manager.service', '/usr/lib/systemd/system/plasmalogin.service')
        return root

    def boot(self):
        esp, boot = self.base / 'esp', self.base / 'boot'
        write(esp / 'EFI/BOOT/BOOTAA64.EFI', b'MZ\0/EFI/BOOT\0')
        write(esp / 'EFI/BOOT/grub.cfg', PREAMBLE + f'probe --set=aurora_uuid --fs-uuid "($aurora_disk,gpt$n)"\n'
              f'  search --no-floppy --fs-uuid --set=root --hint="$aurora_boot" {BOOT}\n')
        write(boot / 'grub/grub.cfg', f'search --no-floppy --fs-uuid --set=root --hint="${{aurora_disk}}," {BOOT}\n')
        return ['--esp', str(esp), '--boot-dir', str(boot), '--boot-uuid', BOOT]

    def assert_passes(self, profile, mutate=lambda root: None):
        root = self.desktop_root(profile)
        mutate(root)
        result = self.check('--profile', profile, '--root', str(root))
        self.assertEqual(result.returncode, 0, result.stdout)
        return result

    def assert_fails(self, profile, mutate, expected):
        root = self.desktop_root(profile)
        boot = self.boot()
        mutate(root)
        result = self.check('--profile', profile, '--root', str(root), *boot)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(expected, result.stdout)

    def test_complete_images_pass(self):
        for profile in ('gnome', 'kde', 'minimal'):
            with self.subTest(profile=profile):
                self.fresh()
                root = self.desktop_root(profile)
                result = self.check('--profile', profile, '--root', str(root), *self.boot())
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertNotIn('FAIL', result.stdout)

    def test_nothing_to_check_is_a_usage_error(self):
        self.assertEqual(self.check('--profile', 'minimal').returncode, 2)
        self.assertEqual(self.check('--profile', 'minimal', '--esp', str(self.base)).returncode, 2)

    # apt

    def test_each_channel_at_its_distribution_passes(self):
        for channel, suite in (('stable', 'aurora-stable'), ('edge', 'aurora-edge')):
            with self.subTest(channel=channel):
                self.fresh()
                self.assert_passes('minimal', lambda root: write(
                    root / 'etc/apt/sources.list.d/aurora.sources', aurora_source(channel, suite)))

    def test_channel_at_another_distribution_fails(self):
        self.assert_fails('minimal', lambda root: write(root / 'etc/apt/sources.list.d/aurora.sources',
                          aurora_source('stable', 'aurora')), "asks the stable channel for 'aurora', not aurora-stable")

    def test_no_aurora_source_fails(self):
        self.assert_fails('minimal', lambda root: (root / 'etc/apt/sources.list.d/aurora.sources').unlink(),
                          'the image follows no Aurora channel')

    def assert_debian_sources_fail(self, text, followed):
        self.fresh()
        self.assert_fails('minimal', lambda root: write(root / 'etc/apt/sources.list.d/debian.sources', text),
                          f'debian.sources follows {followed}, not forky forky-updates and forky-security')

    def test_debian_sources_without_the_code_name_fail(self):
        for text, followed in (
            (debian_source('testing testing-updates', 'testing-security'), 'testing testing-updates and testing-security'),
            (debian_source('forky forky-updates', 'testing-security'), 'forky forky-updates and testing-security'),
            (debian_source('duke duke-updates', 'duke-security'), 'duke duke-updates and duke-security'),
            ('', 'nothing'),
        ):
            with self.subTest(followed=followed):
                self.assert_debian_sources_fail(text, followed)

    def test_debian_sources_of_another_release_than_the_base_fail(self):
        self.assert_fails('minimal', lambda root: write(root / 'usr/lib/os-release', 'VERSION_CODENAME=duke\n'),
                          'follows forky forky-updates and forky-security, not duke duke-updates and duke-security')

    def test_debian_sources_without_the_updates_suite_fail(self):
        self.assert_debian_sources_fail(debian_source('forky', 'forky-security'), 'forky and forky-security')

    def test_debian_sources_without_the_security_suite_fail(self):
        release = 'forky forky-updates'
        main, security = debian_source(release, 'forky-security').split('\n\n')
        sources = security.replace('deb', 'deb-src', 1)
        for case, text, followed in (
            ('no stanza', main, release),
            ('sources only', f'{main}\n\n{sources}', f'{release} and forky-security (sources only)'),
            ('no suffix', debian_source(release, 'forky'), f'forky and {release}'),
            ('main stanza', f'{main} forky-security\n', 'forky forky-security forky-updates'),
        ):
            with self.subTest(case=case):
                self.assert_debian_sources_fail(text, followed)

    def test_debian_security_stanza_switched_off_fails(self):
        text = debian_source('forky forky-updates', 'forky-security')
        lines = [f'Enabled: {value}' for value in ('no', 'without', 'disable', 'OFF', '0', '00', '-0x0', '0b0')]
        # apt reads the field itself in these forms too.
        for line in lines + ['enabled: no', 'Enabled : no', 'Enabled:\n no']:
            with self.subTest(line=line):
                self.assert_debian_sources_fail(f'{text}{line}\n', 'forky forky-updates')
        # apt takes any other word as on.
        self.fresh()
        self.assert_passes('minimal', lambda root: write(
            root / 'etc/apt/sources.list.d/debian.sources', f'{text}Enabled: nope\n'))

    def test_debian_sources_with_another_suite_fail(self):
        # build-image and the check name the same suites; one more goes into both.
        self.assert_debian_sources_fail(debian_source('forky forky-updates forky-backports', 'forky-security'),
                                        'forky forky-backports forky-updates and forky-security')
        # A stanza for testing's sources alone makes apt update fail on the day
        # Debian 14 is released.
        self.assert_debian_sources_fail(debian_source('forky forky-updates', 'forky-security') +
                                        '\nTypes: deb-src\nURIs: https://deb.debian.org/debian\nSuites: testing\n',
                                        'forky forky-updates and forky-security and testing (sources only)')
        # A value goes on in the next line, past a comment line.
        self.assert_debian_sources_fail(debian_source('forky forky-updates\n# more\n\tsid', 'forky-security'),
                                        'forky forky-updates sid and forky-security')

    def test_debian_suites_in_capitals_and_on_two_lines_pass(self):
        text = debian_source('forky\n forky-updates', 'forky-security').replace('Suites', 'SUITES', 1)
        self.assert_passes('minimal', lambda root: write(root / 'etc/apt/sources.list.d/debian.sources', text))

    def test_debian_sources_with_a_mirror_comments_and_a_disabled_stanza_pass(self):
        self.assert_passes('minimal', lambda root: write(
            root / 'etc/apt/sources.list.d/debian.sources',
            'Types: deb\nURIs: https://deb.debian.org/debian-security\nSuites: forky-security\n# Suites: sid\n\n'
            'Types: deb deb-src\nURIs: http://mirror.example/debian\nSuites: forky-updates forky\n\n'
            'Enabled: False\nTypes: deb\nURIs: https://deb.debian.org/debian\nSuites: forky-backports\n'))

    def test_build_image_writes_the_code_name(self):
        """The statements of scripts/build-image that write debian.sources, run on an image root."""
        script = (ROOT / 'scripts/build-image').read_text()
        base = script[script.index('read -r suite '):script.index('\noutput=')]
        end = script.index('/etc/apt/sources.list.d/debian.sources"')
        source = script[script.rindex('\nprintf ', 0, end):script.index('\n', end)]

        def mutate(root):
            write(root / 'etc/apt/sources.list.d/debian.sources', debian_source('testing testing-updates', 'testing-security'))
            subprocess.run(['bash', '-euo', 'pipefail', '-c', base + source], check=True,
                           env=dict(os.environ, root=str(ROOT), mountroot=str(root)))
        self.assert_passes('minimal', mutate)

    def test_valid_until_check_turned_off_fails(self):
        self.assert_fails('gnome', lambda root: write(root / 'etc/apt/apt.conf.d/99mmdebstrap',
                          'Acquire::Check-Valid-Until "false";\nAcquire::Retries "5";\n'),
                          "/etc/apt/apt.conf.d/99mmdebstrap turns off apt's Valid-Until check")

    def test_build_time_apt_artifacts_and_policy_rc_fail(self):
        for path, text in (
            ('etc/apt/sources.list.d/aurora-build.sources', 'Types: deb\nURIs: http://127.0.0.1:47833\n'),
            ('etc/apt/keyrings/aurora-build.gpg', b'key'),
            ('etc/apt/apt.conf.d/99mmdebstrap', 'Acquire::Retries "5";\n'),
            ('usr/sbin/policy-rc.d', '#!/bin/sh\nexit 101\n'),
        ):
            with self.subTest(path=path):
                self.fresh()
                self.assert_fails('minimal', lambda root, p=path, t=text: write(root / p, t),
                                  f'build-time file /{path} was left in the image')
        self.fresh()
        self.assert_fails('minimal', lambda root: write(root / 'var/cache/apt/archives/foo_1.0_arm64.deb', b'deb'),
                          'cached .deb packages were left in /var/cache/apt/archives')

    def test_missing_aurora_pin_fails(self):
        self.assert_fails('minimal', lambda root: (root / 'etc/apt/preferences.d/aurora.pref').unlink(),
                          'no apt pin prefers Aurora Silicon packages')

    def test_ignored_preferences_filename_fails(self):
        def mutate(root):
            pref = root / 'etc/apt/preferences.d/aurora.pref'
            write(root / 'etc/apt/preferences.d/aurora.conf', pref.read_text())
            pref.unlink()
        self.assert_fails('minimal', mutate, 'no apt pin prefers Aurora Silicon packages')

    def test_aurora_pin_at_or_below_default_release_priority_fails(self):
        self.assert_fails('minimal', lambda root: write(
            root / 'etc/apt/preferences.d/aurora.pref',
            'Package: *\nPin: release o=Aurora Silicon\nPin-Priority: 990\n'),
            'apt pin priority is 990, not above 990')

    def test_aurora_pin_forcing_downgrades_fails(self):
        self.assert_fails('minimal', lambda root: write(
            root / 'etc/apt/preferences.d/aurora.pref',
            'Package: *\nPin: release o=Aurora Silicon\nPin-Priority: 1001\n'),
            'apt pin priority is 1001, which forces downgrades')

    def test_aurora_pin_in_preferences_or_quoted_origin_passes(self):
        def mutate(root):
            (root / 'etc/apt/preferences.d/aurora.pref').unlink()
            write(root / 'etc/apt/preferences',
                  'Package: *\nPin: release o="Aurora Silicon"\nPin-Priority: 995\n')
        self.assert_passes('minimal', mutate)

    # GL selection

    def test_global_gl_selector_fails(self):
        self.assert_fails('gnome', lambda root: write(root / 'etc/environment',
                          'MESA_LOADER_DRIVER_OVERRIDE="zink"\n'), 'global MESA_LOADER_DRIVER_OVERRIDE')

    def test_global_gallium_environment_d_fails(self):
        self.assert_fails('minimal', lambda root: write(root / 'usr/lib/environment.d/90-gl.conf',
                          "export GALLIUM_DRIVER='zink'\n"), 'global GALLIUM_DRIVER')

    def test_no_gl_selector_or_empty_value_passes(self):
        def mutate(root):
            write(root / 'etc/environment', '# MESA_LOADER_DRIVER_OVERRIDE=zink\nLANG=en_US.UTF-8\n')
            write(root / 'etc/environment.d/90-gl.conf', 'GALLIUM_DRIVER=""\n')
        self.assert_passes('gnome', mutate)

    # Locale

    def test_c_locale_fails(self):
        self.assert_fails('gnome', lambda root: write(root / 'etc/default/locale', 'LANG=C\n'),
                          'locale: FAIL: no UTF-8 default locale: /etc/default/locale has LANG=C')

    def test_locale_conf_must_also_be_utf8(self):
        self.assert_fails('minimal', lambda root: (root / 'etc/locale.conf').unlink(),
                          'no UTF-8 default locale: /etc/locale.conf has LANG=(unset)')

    def test_ungenerated_locale_fails(self):
        self.assert_fails('minimal', lambda root: write(root / 'usr/lib/locale/locale-archive', b'\0de_DE.utf8\0'),
                          'is not generated')

    def test_locale_directory_or_c_utf8_passes(self):
        def directory(root):
            (root / 'usr/lib/locale/locale-archive').unlink()
            write(root / 'usr/lib/locale/en_US.utf8/LC_CTYPE')
        self.assert_passes('minimal', directory)
        self.fresh()

        def c_utf8(root):
            (root / 'usr/lib/locale/locale-archive').unlink()
            for name in ('etc/default/locale', 'etc/locale.conf'):
                write(root / name, 'LANG="C.UTF-8"\n')
        self.assert_passes('minimal', c_utf8)

    # Logos, terminal, wallpaper

    def test_missing_launcher_icon_fails(self):
        self.assert_fails('kde', lambda root: (
            root / 'usr/share/icons/hicolor/32x32/places/start-here.png').unlink(), 'logos: FAIL')

    def test_corrupt_about_logo_fails(self):
        self.assert_fails('kde', lambda root: write(
            root / 'usr/share/pixmaps/system-logo-white.png', b'broken'), 'logos: FAIL')

    def test_missing_terminal_fails(self):
        self.assert_fails('kde', lambda root: (root / 'usr/bin/konsole').unlink(), 'terminal: FAIL')

    def test_gnome_console_is_a_terminal(self):
        def mutate(root):
            (root / 'usr/bin/gnome-terminal').unlink()
            write(root / 'usr/bin/kgx', mode=0o755)
            write(root / 'usr/share/applications/org.gnome.Console.desktop')
        self.assert_passes('gnome', mutate)

    def test_terminal_without_launcher_fails(self):
        self.assert_fails('gnome', lambda root: (root / 'usr/share/applications/org.gnome.Terminal.desktop').unlink(),
                          'no terminal with a launcher')

    def test_missing_gnome_backgrounds_fails(self):
        self.assert_fails('gnome', lambda root: (root / 'usr/share/backgrounds/gnome/adwaita-l.jxl').unlink(),
                          'gnome-backgrounds')

    def test_default_gnome_picture_must_exist(self):
        def mutate(root):
            write(root / 'usr/share/glib-2.0/schemas/10_vendor.gschema.override',
                  "[org.gnome.desktop.background]\npicture-uri='file:///usr/share/backgrounds/vendor/missing.png'\n")
        self.assert_fails('gnome', mutate, 'does not exist')

    def test_desktop_base_picture_through_its_alternative_passes(self):
        # Debian's desktop-base points the default at its active theme, an
        # alternatives symlink chain inside the image.
        def mutate(root):
            write(root / 'usr/share/glib-2.0/schemas/10_desktop-base.gschema.override',
                  "[org.gnome.desktop.background]\npicture-uri='file:///usr/share/desktop-base/active-theme/"
                  "wallpaper/contents/images/1920x1080.svg'\n")
            write(root / 'usr/share/desktop-base/ceratopsian-theme/wallpaper/contents/images/1920x1080.svg')
            link(root / 'usr/share/desktop-base/active-theme', '/etc/alternatives/desktop-theme')
            link(root / 'etc/alternatives/desktop-theme', '/usr/share/desktop-base/ceratopsian-theme')
        self.assert_passes('gnome', mutate)

    def test_dock_without_installed_firefox_fails(self):
        def mutate(root):
            (root / 'usr/share/glib-2.0/schemas/95_aurora-dock.gschema.override').unlink()
        self.assert_fails('gnome', mutate, 'firefox-esr.desktop')

    def test_session_dock_without_installed_firefox_fails(self):
        def mutate(root):
            write(root / 'usr/share/glib-2.0/schemas/10_session.gschema.override',
                  "[org.gnome.shell:ubuntu]\nfavorite-apps = [ 'firefox-esr.desktop' ]\n")
        self.assert_fails('gnome', mutate, 'org.gnome.shell:ubuntu')

    def test_gnome_image_without_a_computer_name_fails(self):
        for name in (None, 'localhost\n', 'build_host.example\n'):
            with self.subTest(name):
                def mutate(root):
                    (root / 'etc/hostname').unlink()
                    if name is not None:
                        write(root / 'etc/hostname', name)
                self.fresh()
                self.assert_fails('gnome', mutate, 'names no computer')

    def test_a_name_in_an_image_whose_setup_asks_fails(self):
        self.assert_fails('minimal', lambda root: write(root / 'etc/hostname', 'builder\n'), 'the first setup names the Mac')

    def test_missing_plasma_wallpapers_fails(self):
        def mutate(root):
            # What plasma-workspace alone ships: Next, Air and Horos.
            for name in ('Altai', 'Kokkini', 'Canopee', 'Cluster', 'Flow', 'Mountain'):
                (root / f'usr/share/wallpapers/{name}/contents/images/1920x1080.png').unlink()
        self.assert_fails('kde', mutate, 'plasma-workspace-wallpapers')

    def test_missing_distribution_plasma_look_fails(self):
        def mutate(root):
            (root / 'usr/share/plasma/look-and-feel/org.debian.desktop/contents/defaults').unlink()
        self.assert_fails('kde', mutate, 'desktop-base')

    # Network

    def test_disabled_networkmanager_fails(self):
        self.assert_fails('minimal', lambda root: (
            root / 'etc/systemd/system/multi-user.target.wants/NetworkManager.service').unlink(), 'network: FAIL')

    def test_desktop_network_settings_are_required(self):
        self.assert_fails('gnome', lambda root: (root / 'usr/bin/gnome-control-center').unlink(), 'GNOME Settings')
        self.fresh()
        self.assert_fails('kde', lambda root: (root / 'usr/share/applications/kcm_networkmanagement.desktop').unlink(),
                          'plasma-nm')

    # Lid

    def test_lid_policy_and_masked_sleep_fail(self):
        self.assert_fails('minimal', lambda root: write(root / 'etc/systemd/logind.conf.d/10-lid.conf',
                                                         '[Login]\nHandleLidSwitch=ignore\n'), 'HandleLidSwitch=ignore')
        self.fresh()
        self.assert_fails('minimal', lambda root: link(root / 'etc/systemd/system/suspend.target', '/dev/null'),
                          'suspend.target is masked')

    def test_lid_suspend_drop_in_passes(self):
        # aurora-m5-platform-config's drop-in.
        self.assert_passes('minimal', lambda root: write(
            root / 'etc/systemd/logind.conf.d/90-aurora-m5-lid.conf',
            '[Login]\nHandleLidSwitch=suspend\nHandleLidSwitchExternalPower=suspend\n'))

    # ssh

    def test_enabled_ssh_fails(self):
        for wants, unit in (('multi-user.target.wants', 'ssh.service'), ('sockets.target.wants', 'ssh.socket'),
                            ('multi-user.target.wants', 'sshd.service')):
            with self.subTest(unit=unit):
                self.fresh()
                self.assert_fails('kde', lambda root: link(root / f'etc/systemd/system/{wants}/{unit}',
                                                           f'/usr/lib/systemd/system/{unit}'), f'{unit} is enabled')

    def test_installed_but_disabled_ssh_passes(self):
        result = self.assert_passes('minimal', lambda root: write(
            root / 'usr/lib/systemd/system/ssh.service', '[Service]\nExecStart=/usr/sbin/sshd -D\n'))
        self.assertIn('ssh: ok', result.stdout)

    # Unit modes

    # Printing

    def test_cups_or_avahi_off_fails(self):
        # The 2026-12-20 Debian GNOME image: the full preset pass turned
        # CUPS and Avahi off; GNOME Settings showed "No Print Service".
        for unit, target in (('cups.socket', 'sockets.target.wants'), ('cups.path', 'multi-user.target.wants'),
                             ('avahi-daemon.service', 'multi-user.target.wants')):
            for profile in ('gnome', 'kde'):
                with self.subTest(unit=unit, profile=profile):
                    self.fresh()
                    self.assert_fails(profile, lambda root: (root / 'etc/systemd/system' / target / unit).unlink(),
                                      f'{unit} is installed but not enabled')

    def test_desktop_without_cups_passes(self):
        def mutate(root):
            for unit, target in (('cups.socket', 'sockets.target.wants'), ('cups.path', 'multi-user.target.wants')):
                (root / 'etc/systemd/system' / target / unit).unlink()
                (root / 'usr/lib/systemd/system' / unit).unlink()
        self.assert_passes('gnome', mutate)

    # Services that nothing starts on demand

    def test_service_that_nothing_starts_on_demand_must_be_on(self):
        for unit, target in SERVICES:
            with self.subTest(unit=unit):
                self.fresh()
                off = lambda root: (root / 'etc/systemd/system' / target / unit).rename(root / unit)
                self.assert_fails('gnome', off, f'services: FAIL: {unit} is installed but not enabled')

    def test_image_without_those_services_passes(self):
        def mutate(root):
            for unit, target in SERVICES:
                (root / 'etc/systemd/system' / target / unit).rename(root / f'{unit}.link')
                (root / 'usr/lib/systemd/system' / unit).rename(root / unit)
        self.assert_passes('gnome', mutate)

    # Network time

    def test_missing_time_service_fails(self):
        # The 2026-12-20 Debian images: built without recommends, they had no
        # systemd-timesyncd, so the clock was never set over the network.
        def mutate(root):
            (root / 'etc/systemd/system/sysinit.target.wants/systemd-timesyncd.service').unlink()
            (root / 'usr/lib/systemd/system/systemd-timesyncd.service').unlink()
        for profile in ('gnome', 'kde', 'minimal'):
            with self.subTest(profile=profile):
                self.fresh()
                self.assert_fails(profile, mutate, 'no network time service')

    def test_disabled_time_service_fails(self):
        self.assert_fails('gnome', lambda root: (
            root / 'etc/systemd/system/sysinit.target.wants/systemd-timesyncd.service').unlink(),
            'systemd-timesyncd.service is installed but not enabled')

    def test_chrony_instead_of_timesyncd_passes(self):
        def mutate(root):
            (root / 'etc/systemd/system/sysinit.target.wants/systemd-timesyncd.service').unlink()
            (root / 'usr/lib/systemd/system/systemd-timesyncd.service').unlink()
            write(root / 'usr/lib/systemd/system/chrony.service', '[Service]\nExecStart=/usr/sbin/chronyd\n')
            link(root / 'etc/systemd/system/multi-user.target.wants/chrony.service',
                 '/usr/lib/systemd/system/chrony.service')
        self.assert_passes('minimal', mutate)

    def test_stripped_setuid_bit_fails(self):
        for name in ('sudo', 'su', 'passwd', 'mount'):
            with self.subTest(name=name):
                self.fresh()
                self.assert_fails('gnome', lambda root: (root / 'usr/bin' / name).chmod(0o755),
                                  f'/usr/bin/{name} is not set-user-ID (mode 0755)')
        self.fresh()
        self.assert_fails('kde', lambda root: (root / 'usr/lib/dbus-1.0/dbus-daemon-launch-helper').chmod(0o754),
                          'dbus-daemon-launch-helper is not set-user-ID')

    def test_missing_sudo_fails(self):
        self.assert_fails('minimal', lambda root: (root / 'usr/bin/sudo').unlink(), '/usr/bin/sudo is missing')

    def test_polkit_helper_without_its_socket_fails(self):
        # The 2026-12-20 Debian GNOME image: presets applied in full turned
        # polkit-agent-helper.socket off, and GNOME Settings reported that
        # polkit-agent-helper-1 needs to be setuid root.
        for profile in ('gnome', 'kde'):
            with self.subTest(profile=profile):
                self.fresh()
                self.assert_fails(profile, lambda root: (
                    root / 'etc/systemd/system/sockets.target.wants/polkit-agent-helper.socket').unlink(),
                    'polkit-agent-helper.socket is not enabled')

    def test_setuid_polkit_helper_needs_no_socket(self):
        def mutate(root):
            (root / 'etc/systemd/system/sockets.target.wants/polkit-agent-helper.socket').unlink()
            (root / 'usr/lib/polkit-1/polkit-agent-helper-1').chmod(0o4755)
        self.assert_passes('gnome', mutate)

    def test_private_key_in_the_image_fails(self):
        pem = '-----BEGIN {}PRIVATE KEY-----\nAAAA\n-----END {}PRIVATE KEY-----\n'
        for name, text in (('etc/brlapi.key', '0123456789abcdef0123456789abcdef\n'),
                           ('etc/ssl/private/ssl-cert-snakeoil.key', pem.format('', '')),
                           ('etc/ssh/ssh_host_ed25519_key', pem.format('OPENSSH ', 'OPENSSH ')),
                           ('var/lib/example/server.pem', 'text first\n' + pem.format('RSA ', 'RSA ')),
                           ('root/key', pem.format('ENCRYPTED ', 'ENCRYPTED ')),
                           ('var/lib/NetworkManager/secret_key', b'nm-v2:\0\1')):
            with self.subTest(name=name):
                self.fresh()
                self.assert_fails('minimal', lambda root: write(root / name, text),
                                  f'private keys made during the build: /{name}')

    def test_public_files_and_the_magic_table_pass(self):
        def mutate(root):
            write(root / 'etc/ImageMagick-7/mime.xml', '<mime magic="-----BEGIN PRIVATE KEY-----" />\n')
            write(root / 'etc/ssl/certs/example.pem', '-----BEGIN CERTIFICATE-----\nAAAA\n')
            write(root / 'etc/ssh/ssh_host_ed25519_key.pub', 'ssh-ed25519 AAAA\n')
            write(root / 'var/lib/flatpak/runtime/x/test.pem', '-----BEGIN PRIVATE KEY-----\n')
            link(root / 'etc/example.key', '/usr/share/missing')
        self.assertIn('keys: ok', self.assert_passes('minimal', mutate).stdout)

    def test_executable_unit_or_drop_in_fails(self):
        for name in ('usr/lib/systemd/system/macsmc-battery-charge-control-end-threshold.path',
                     'usr/lib/systemd/user/drkonqi-sentry-postman.path.d/50-aurora-ordering.conf',
                     'etc/systemd/system/ssh.service.d/10-aurora-host-keys.conf'):
            with self.subTest(name=name):
                self.fresh()
                self.assert_fails('minimal', lambda root: write(root / name, '[Unit]\n', mode=0o755),
                                  f'/{name} is marked executable')

    def test_plain_units_and_drop_ins_pass(self):
        def mutate(root):
            write(root / 'usr/lib/systemd/system/example.service', '[Service]\n', mode=0o644)
            write(root / 'usr/lib/systemd/system/example.service.d/50-example.conf', '[Unit]\n', mode=0o644)
        self.assertIn('units: ok', self.assert_passes('minimal', mutate).stdout)

    # Greeter

    def test_kde_signs_in_with_plasma_login(self):
        self.assertIn('greeter: ok', self.assert_passes('kde').stdout)

    def test_kde_with_sddm_fails(self):
        def mutate(root):
            write(root / 'usr/lib/systemd/system/sddm.service', '[Service]\nExecStart=/usr/bin/sddm\n')
            (root / 'etc/systemd/system/display-manager.service').unlink()
            link(root / 'etc/systemd/system/display-manager.service', '/usr/lib/systemd/system/sddm.service')
        self.assert_fails('kde', mutate, 'the display manager is sddm.service, not Plasma Login')

    def test_kde_without_a_display_manager_fails(self):
        self.assert_fails('kde', lambda root: (root / 'etc/systemd/system/display-manager.service').unlink(),
                          'no display manager is enabled')

    def test_gnome_and_minimal_have_no_greeter_requirement(self):
        for profile in ('gnome', 'minimal'):
            with self.subTest(profile=profile):
                self.fresh()
                self.assertIn('greeter: ok', self.assert_passes(profile).stdout)

    # Creating users

    def test_accounts_daemon_may_write_what_adduser_keeps(self):
        rules = (FIXES / 'debian/rules').read_text()
        self.assertIn(f'install -Dm644 accounts-daemon-adduser.conf $(SYSTEMD)/system/{ACCOUNTS_DROP_IN}\n', rules)
        self.assertIn('install -Dm644 aurora-adduser.tmpfiles $(PKG)/usr/lib/tmpfiles.d/aurora-adduser.conf\n', rules)
        # systemd skips a path that is missing when the service starts.
        made = [line.split()[1] for line in (FIXES / 'aurora-adduser.tmpfiles').read_text().splitlines()
                if not line.startswith('#')]
        self.assertIn('\nReadWritePaths=' + ' '.join(f'-{path}' for path in made) + '\n',
                      (FIXES / 'accounts-daemon-adduser.conf').read_text())
        for profile in ('gnome', 'kde', 'minimal'):
            with self.subTest(profile=profile):
                self.fresh()
                self.assertIn('accounts: ok', self.assert_passes(profile).stdout)

    def test_accounts_daemon_that_may_not_write_what_adduser_keeps_fails(self):
        units = 'usr/lib/systemd/system'
        cases = (
            # Debian's own unit, as in the 2026-12-22 Debian GNOME image.
            (f'{units}/{ACCOUNTS_DROP_IN}', '', '/run/adduser and /var/lib/adduser'),
            # Later drop-ins win, an empty setting clears the list, and a blank after a value means nothing.
            (f'{units}/accounts-daemon.service.d/90-other.conf',
             '[Service]\nProtectSystem=strict \nReadWritePaths= \nReadWritePaths=/run\n', '/var/lib/adduser'),
            # An adduser that keeps its state elsewhere.
            ('usr/share/perl5/Debian/AdduserStatefile.pm', "our $STATE_DIR = '/var/lib/adduser2';\n", '/var/lib/adduser2'),
        )
        for profile in ('gnome', 'kde'):
            for path, text, closed in cases:
                with self.subTest(profile=profile, path=path):
                    self.fresh()
                    self.assert_fails(profile, lambda root: write(root / path, text),
                                      f'accounts: FAIL: accounts-daemon.service may not write {closed}, which')

    def test_adduser_that_names_no_path_fails(self):
        # A later adduser that writes its paths in another way, or whose modules have other names.
        def rewrite(modules):
            for module in modules.glob('*.pm'):
                write(module, "our $STATE_DIR = state_dir();\n")
        for case in (rewrite, lambda modules: modules.rename(modules.with_name('Other'))):
            for profile in ('gnome', 'kde'):
                with self.subTest(profile=profile):
                    self.fresh()
                    self.assert_fails(profile, lambda root: case(root / 'usr/share/perl5/Debian'),
                                      'accounts: FAIL: cannot tell whether accounts-daemon.service may write what adduser keeps')

    def test_accounts_daemon_that_debian_repaired_needs_no_drop_in(self):
        def mutate(root):
            units = root / 'usr/lib/systemd/system'
            write(units / ACCOUNTS_DROP_IN)
            write(units / 'accounts-daemon.service', ACCOUNTS_DAEMON.replace(
                '  -/var/mail/\n', '  -/var/mail/ \\\n  -/var/lib/adduser/ \\\n  -/run/adduser\n'))
        self.assertIn('accounts: ok', self.assert_passes('gnome', mutate).stdout)

    # GNOME's first setup

    def test_setup_worker_finds_the_choices_through_the_drop_in(self):
        self.assertIn(f'install -Dm644 gnome-initial-setup-copy-worker.conf $(SYSTEMD)/{SETUP_DROP_IN}\n',
                      (FIXES / 'debian/rules').read_text())
        self.assertIn('setup: ok', self.assert_passes('gnome').stdout)

    def test_setup_worker_that_looks_elsewhere_fails(self):
        # Debian's own command, as in the 2026-12-22 Debian GNOME image, and
        # the setup user's home, which GDM has moved away by then.
        for option, folder in (('', '/run/gdm'), (' --src=/run/gdm3/home/gnome-initial-setup', '/run/gdm3/home')):
            with self.subTest(folder=folder):
                self.fresh()
                self.assert_fails('gnome', lambda root: write(
                    root / 'usr/lib/systemd' / SETUP_DROP_IN,
                    f'[Service]\nExecStart=\nExecStart=/usr/libexec/gnome-initial-setup-copy-worker{option}\n'),
                    f'reads {folder}/gnome-initial-setup, but GDM writes /run/gdm3/gnome-initial-setup')

    def test_setup_folders_that_are_not_found_fail(self):
        # Later programs that carry the folder in another way, or a worker that has moved.
        def rebuilt(root):
            write(root / 'usr/lib/systemd' / SETUP_DROP_IN)
            write(root / 'usr/libexec/gnome-initial-setup-copy-worker', b'\0')
            write(root / 'usr/sbin/gdm3', b'\0')
        self.assert_fails('gnome', rebuilt, 'setup: FAIL: gnome-initial-setup-copy-worker reads (no folder found), but')
        self.fresh()
        self.assert_fails('gnome', lambda root: (root / 'usr/libexec').rename(root / 'usr/libexec-other'),
                          'setup: FAIL: /usr/libexec/gnome-initial-setup-copy-worker is missing')

    def test_setup_worker_built_with_gdms_folder_needs_no_drop_in(self):
        def mutate(root):
            write(root / 'usr/lib/systemd' / SETUP_DROP_IN)
            write(root / 'usr/libexec/gnome-initial-setup-copy-worker', b'\0/run/gdm3/gnome-initial-setup\0')
        self.assertIn('setup: ok', self.assert_passes('gnome', mutate).stdout)

    # Boot (the installer's EFI and /boot files)

    def test_core_with_an_early_uuid_search_fails(self):
        self.assert_fails('minimal', lambda root: write(self.base / 'esp/EFI/BOOT/BOOTAA64.EFI',
                                                         f'MZ\0/EFI/BOOT\0search.fs_uuid {BOOT} root\0'.encode()),
                          'all-disk search')

    def test_partition_numbered_core_fails(self):
        self.assert_fails('minimal', lambda root: write(self.base / 'esp/EFI/BOOT/BOOTAA64.EFI',
                                                         b'MZ\0(,gpt2)/grub\0'), 'partition number')

    def test_unhinted_search_fails(self):
        self.assert_fails('minimal', lambda root: write(self.base / 'boot/grub/grub.cfg',
                                                         f'search --no-floppy --fs-uuid --set=root {BOOT}\n'),
                          'without a hint')

    def test_stub_must_name_the_boot_uuid(self):
        self.assert_fails('minimal', lambda root: write(self.base / 'esp/EFI/BOOT/grub.cfg', PREAMBLE),
                          'by UUID on the startup disk')

    def test_empty_grub_cfg_fails(self):
        self.assert_fails('minimal', lambda root: write(self.base / 'boot/grub/grub.cfg', ''),
                          '/boot/grub/grub.cfg is empty')

    @unittest.skipUnless(shutil.which('mkfs.ext4') and shutil.which('debugfs') and shutil.which('e2fsck'),
                         'requires e2fsprogs')
    def test_boot_filesystem_image_is_read_with_debugfs(self):
        # build-image passes the installer's boot.img, not a directory.
        arguments = self.boot()
        image = self.base / 'boot.img'
        for expected, contents in ((0, self.base / 'boot'), (1, self.base / 'empty')):
            with self.subTest(expected=expected):
                contents.mkdir(exist_ok=True)
                image.unlink(missing_ok=True)
                subprocess.run(['mkfs.ext4', '-q', '-F', '-d', str(contents), str(image), '8M'], check=True,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                result = self.check('--profile', 'minimal', *arguments[:2], '--boot-image', str(image),
                                    '--boot-uuid', BOOT)
                self.assertEqual(result.returncode, expected, result.stdout)
                if expected:
                    self.assertIn('/boot/grub/grub.cfg is missing', result.stdout)

    @unittest.skipUnless(shutil.which('mkfs.ext4') and shutil.which('e2fsck'), 'requires e2fsprogs')
    def test_corrupted_boot_filesystem_image_fails(self):
        arguments = self.boot()
        image = self.base / 'boot.img'
        subprocess.run(['mkfs.ext4', '-q', '-F', '-d', str(self.base / 'boot'), str(image), '8M'], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        data = bytearray(image.read_bytes())
        # Corrupt the superblock magic so e2fsck -fn fails cleanly.
        data[1024 + 56:1024 + 58] = b'\x00\x00'
        image.write_bytes(data)
        result = self.check('--profile', 'minimal', *arguments[:2], '--boot-image', str(image),
                            '--boot-uuid', BOOT)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn('failed e2fsck', result.stdout)

    # Touch ID: PAM

    def test_fingerprint_for_every_common_auth_service_fails(self):
        # pam_fprintd in common-auth without the service test reaches every
        # service that includes it.
        ungated = COMMON_AUTH_TOUCHID.split('\n', 1)[1]
        expected = {'minimal': 'login offers a fingerprint; su offers a fingerprint; su-l offers a fingerprint; '
                               'sshd offers a fingerprint',
                    'gnome': 'sshd offers a fingerprint; gdm-password offers a fingerprint',
                    'kde': 'plasmalogin offers a fingerprint; kde offers a fingerprint'}
        for profile, message in expected.items():
            with self.subTest(profile=profile):
                self.fresh()
                self.assert_fails(profile, lambda root: write(root / 'etc/pam.d/common-auth', ungated), message)

    def test_fingerprint_in_front_of_sudo_and_polkit_passes(self):
        # The policy, not one implementation: alarm-aurora's sufficient line
        # in each service file satisfies it as well.
        def mutate(root):
            write(root / 'etc/pam.d/common-auth', COMMON_AUTH)
            for name in ('sudo', 'sudo-i', 'polkit-1'):
                write(root / 'etc/pam.d' / name, FPRINTD + STACK)
        for profile in ('minimal', 'kde'):
            with self.subTest(profile=profile):
                self.fresh()
                self.assert_passes(profile, mutate)

    def test_sudo_and_polkit_without_fingerprint_fail(self):
        self.assert_fails('gnome', lambda root: write(root / 'etc/pam.d/common-auth', COMMON_AUTH),
                          'sudo does not offer a fingerprint; sudo-i does not offer a fingerprint; '
                          'polkit-1 does not offer a fingerprint')

    def test_fingerprint_that_replaces_the_password_fails(self):
        self.assert_fails('minimal', lambda root: write(root / 'etc/pam.d/sudo', 'auth required pam_fprintd.so\n' + STACK),
                          'sudo has no password after the fingerprint')
        self.fresh()
        # A fingerprint whose failure ends authentication.
        self.assert_fails('minimal', lambda root: write(root / 'etc/pam.d/common-auth', COMMON_AUTH_TOUCHID.replace(
            '[success=2 default=ignore]', '[success=2 default=die]')), 'polkit-1 has no password after the fingerprint')

    def test_fingerprint_at_the_login_screen_fails(self):
        self.assert_fails('kde', lambda root: write(root / 'usr/lib/pam.d/plasmalogin', FPRINTD + GREETER),
                          'plasmalogin offers a fingerprint')

    def test_lock_screen_without_fingerprint_fails(self):
        self.assert_fails('kde', lambda root: write(root / 'etc/pam.d/kde-fingerprint', 'auth required pam_deny.so\n'),
                          'kde-fingerprint does not offer a fingerprint')
        self.fresh()
        self.assert_fails('gnome', lambda root: (root / 'etc/pam.d/gdm-fingerprint').unlink(),
                          'PAM service gdm-fingerprint is missing')

    def test_etc_pam_file_overrides_the_vendor_one(self):
        self.assert_fails('minimal', lambda root: write(root / 'etc/pam.d/polkit-1', 'auth required pam_unix.so\n'),
                          'polkit-1 does not offer a fingerprint')
        self.fresh()
        self.assert_fails('minimal', lambda root: (root / 'usr/lib/pam.d/polkit-1').unlink(),
                          'PAM service polkit-1 is missing')

    def test_service_without_a_file_runs_as_other(self):
        # Debian's "other" includes common-auth, whose service test keeps
        # the fingerprint to sudo and polkit.
        self.assert_passes('kde', lambda root: (root / 'etc/pam.d/kde').unlink())
        self.fresh()

        def mutate(root):
            (root / 'etc/pam.d/kde').unlink()
            write(root / 'etc/pam.d/other', FPRINTD + STACK)
        self.assert_fails('kde', mutate, 'kde offers a fingerprint')

    def test_missing_console_login_fails(self):
        self.assert_fails('minimal', lambda root: (root / 'etc/pam.d/login').unlink(), 'PAM service login is missing')

    # Touch ID: the power button

    def test_power_key_that_powers_off_fails(self):
        self.assert_fails('minimal', lambda root: (root / SEP_DROP_IN).unlink(),
                          'logind HandlePowerKey=(default), not suspend or ignore')
        self.fresh()
        self.assert_fails('gnome', lambda root: write(root / 'etc/systemd/logind.conf.d/90-local.conf',
                          '[Login]\nHandlePowerKey=poweroff\n'), 'logind HandlePowerKey=poweroff, not suspend or ignore')

    def test_explicit_power_key_suspend_or_ignore_passes(self):
        for profile in ('minimal', 'gnome', 'kde'):
            for value in ('suspend', 'ignore'):
                with self.subTest(profile=profile, value=value):
                    self.fresh()
                    self.assert_passes(profile, lambda root: write(
                        root / 'etc/systemd/logind.conf.d/10-ignore-power-button.conf',
                        f'[Login]\nHandlePowerKey={value}\n'))

    def test_empty_power_key_override_fails(self):
        self.assert_fails('minimal', lambda root: write(root / 'etc/systemd/logind.conf.d/90-local.conf',
                          '[Login]\nHandlePowerKey=\n'), 'logind HandlePowerKey=(default), not suspend or ignore')

    def test_long_press_must_still_power_off(self):
        for value in ('ignore', ''):
            with self.subTest(value=value):
                self.fresh()
                self.assert_fails('minimal', lambda root: write(root / 'etc/systemd/logind.conf.d/90-local.conf',
                                  f'[Login]\nHandlePowerKey=ignore\nHandlePowerKeyLongPress={value}\n'),
                                  f'logind HandlePowerKeyLongPress={value or "(default)"}, not poweroff')

    def test_etc_logind_conf_replaces_the_vendor_main_file(self):
        def vendor_main(root):
            (root / SEP_DROP_IN).unlink()
            write(root / 'usr/lib/systemd/logind.conf', LOGIND)
        # Debian ships /etc/systemd/logind.conf, so logind never reads the
        # vendor file.
        self.assert_fails('minimal', vendor_main, 'logind HandlePowerKey=(default)')
        self.fresh()
        self.assert_passes('minimal', lambda root: (vendor_main(root), (root / 'etc/systemd/logind.conf').unlink()))

    def test_same_name_etc_drop_in_replaces_the_vendor_one(self):
        self.assert_fails('minimal', lambda root: write(root / 'etc/systemd/logind.conf.d/05-aurora-sep.conf',
                                                         '[Login]\nHandlePowerKey=ignore\n'),
                          'logind HandlePowerKeyLongPress=(default), not poweroff')

    def test_plasma_power_button_must_suspend(self):
        self.assert_fails('kde', lambda root: (root / 'etc/xdg/powerdevilrc').unlink(),
                          'Plasma AC power button action is the logout screen, not suspend')


class LogindPrecedenceTests(unittest.TestCase):
    """check-basics reads logind's configuration as systemd does."""

    @unittest.skipUnless(shutil.which('systemd-analyze'), 'requires systemd-analyze')
    def test_matches_systemd(self):
        checker = load_checker()
        vendor, local, etc = ('usr/lib/systemd/logind.conf.d/', 'usr/local/lib/systemd/logind.conf.d/',
                              'etc/systemd/logind.conf.d/')
        ignore = '[Login]\nHandlePowerKey=ignore\n'
        cases = {
            'vendor-drop-in-alone': {vendor + '05-aurora-sep.conf': LOGIND},
            'later-etc-drop-in-wins': {vendor + '05-aurora-sep.conf': LOGIND, etc + '10-ignore.conf': ignore},
            'same-name-etc-wins': {vendor + '05-aurora-sep.conf': LOGIND, etc + '05-aurora-sep.conf': ignore},
            'same-name-local-wins': {vendor + '05-aurora-sep.conf': LOGIND, local + '05-aurora-sep.conf': ignore},
            'etc-main-file-wins': {'etc/systemd/logind.conf': ignore, 'usr/lib/systemd/logind.conf': LOGIND},
            'vendor-main-file': {'usr/lib/systemd/logind.conf': LOGIND, etc + '90-local.conf': ignore},
        }
        with tempfile.TemporaryDirectory() as temporary:
            for name, files in cases.items():
                with self.subTest(case=name):
                    root = Path(temporary) / name
                    for path, text in files.items():
                        write(root / path, text)
                    result = subprocess.run(['systemd-analyze', '--root=' + str(root), 'cat-config',
                                             'systemd/logind.conf'], capture_output=True, text=True, check=True)
                    values = {}
                    for line in result.stdout.splitlines():
                        if line.startswith(('HandlePowerKey=', 'HandlePowerKeyLongPress=')):
                            key, _, value = line.partition('=')
                            values[key] = value
                    texts = checker.logind_texts(checker.Root(root))
                    for key in ('HandlePowerKey', 'HandlePowerKeyLongPress'):
                        self.assertEqual(checker.config_value(texts, '[Login]', key), values.get(key), result.stdout)


if __name__ == '__main__':
    unittest.main()
