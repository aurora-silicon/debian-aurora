#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Fail an image build of Aurora's Debian testing images that lacks the basics every image must have.

Checked against the finished root (and, with --esp, the EFI and boot
filesystems the installer writes). These are alarm-aurora's checks, read
with Debian's file names:

  locale     a UTF-8 default (/etc/default/locale and /etc/locale.conf)
             that is actually generated
  GL         factory images leave Mesa driver selection automatic
  terminal   desktops ship their terminal and its launcher
  wallpaper  GNOME's backgrounds and default picture; Plasma's wallpapers
  logos      Aurora's icons and About logo are present and valid
  network    NetworkManager is enabled; desktops ship its settings UI
  printing   desktops with CUPS installed keep it enabled (cups.socket,
             cups.path) and Avahi on (printer and .local discovery), as
             Debian's packages enable them
  time       a network time service is installed and enabled
             (systemd-timesyncd, as Debian's systemd recommends, or chrony
             or ntpsec), so the clock is set over the network and GNOME's
             and Plasma's automatic date and time work
  lid        logind still suspends on lid close; sleep is not masked
  touchid    sudo (sudo and sudo-i), polkit and the lock screen offer a
             fingerprint, and sudo and polkit still reach the password; the
             login screen, the console login, su and ssh ask for the
             password; a short press of the power button suspends or is
             explicitly ignored
  ssh        no ssh unit is enabled; remote login is the owner's choice
  services   what Debian's packages enable and nothing can start on demand is
             on where it is installed: switcheroo-control, ModemManager and the
             text console's keyboard layout and font
  plymouth   the greeter and splash can start without a circular wait
  units      no unit file or drop-in is executable (systemd warns every boot)
  keys       no private key is in the image; each Mac makes its own
  privileges sudo, su, passwd, mount and the other set-user-ID programs keep
             their bit; polkit's agent helper is set-user-ID or its socket
             (polkit-agent-helper.socket) is enabled, so graphical
             authentication prompts work
  greeter    KDE signs in with Plasma Login, whose greeter runs on KWin
             Wayland at the display's scale (SDDM's Xorg greeter drew at 1x)
  boot       GRUB finds /boot by filesystem UUID on the startup disk only:
             no partition number in the core, no lookup without a hint

and three of Debian's own:

  accounts   accounts-daemon, which creates users for GNOME's first setup and
             for GNOME's and Plasma's settings, may write what adduser keeps
  setup      the choices made in GNOME's first setup reach the new account: the
             worker that copies them looks in the folder that GDM writes
  apt        the image follows an Aurora channel at that channel's
             distribution, with Aurora's key, and its Debian release, updates
             and security suites by code name, pins Aurora Silicon above
             APT::Default-Release (990) without forcing downgrades, and no
             apt configuration turns off the Valid-Until check
"""
import argparse
from graphlib import CycleError, TopologicalSorter
import importlib.util
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys

PREAMBLE = 'Aurora: look for this installation only on the disk GRUB started from.'
IMAGE_SUFFIXES = ('.jpg', '.jpeg', '.png', '.jxl', '.svg', '.webp', '.avif')
TERMINALS = {
    'gnome': [('kgx', 'org.gnome.Console.desktop'), ('gnome-terminal', 'org.gnome.Terminal.desktop'),
              ('ptyxis', 'org.gnome.Ptyxis.desktop')],
    'kde': [('konsole', 'org.kde.konsole.desktop')],
}
# Sessions read /etc/default/locale (pam_env); systemd reads /etc/locale.conf.
LOCALE_FILES = ('/etc/default/locale', '/etc/locale.conf')


class Root:
    """Paths inside an image root; absolute symbolic links stay inside it."""

    def __init__(self, root):
        self.root = Path(root)

    def path(self, name, depth=0):
        if depth > 40:
            raise RuntimeError(f'too many symbolic links: {name}')
        current = self.root
        parts = PurePosixPath(name).parts[1:]
        for index, part in enumerate(parts):
            candidate = current / part
            if candidate.is_symlink():
                target = os.readlink(candidate)
                rest = '/'.join(parts[index + 1:])
                if target.startswith('/'):
                    joined = target + ('/' + rest if rest else '')
                else:
                    inside = '/' + str(current.relative_to(self.root)) if current != self.root else ''
                    joined = os.path.normpath(f'{inside}/{target}') + ('/' + rest if rest else '')
                return self.path(joined, depth + 1)
            current = candidate
        return current

    def text(self, name):
        path = self.path(name)
        return path.read_text(errors='replace') if path.is_file() else None


def normalize_locale(name):
    language, _, codeset = name.partition('.')
    codeset, _, modifier = codeset.partition('@')
    codeset = re.sub(r'[^0-9a-z]', '', codeset.lower())
    return f'{language}.{codeset}' + (f'@{modifier}' if modifier else '')


def assignments(text):
    values = {}
    for line in (text or '').splitlines():
        line = line.strip()
        if line.startswith('export '):
            line = line[7:]
        if '=' in line and not line.startswith('#'):
            key, _, value = line.partition('=')
            values[key.strip()] = value.strip().strip('"\'')
    return values


def check_gl_selection(root):
    """Factory images leave GL selection to Mesa; fallback is per application."""
    files = ['/etc/environment']
    for directory in ('/etc/environment.d', '/usr/lib/environment.d'):
        path = root.path(directory)
        if path.is_dir():
            files.extend(f'{directory}/{p.name}' for p in sorted(path.glob('*.conf')))
    for file in files:
        for line in (root.text(file) or '').splitlines():
            values = assignments(line)
            for key in ('MESA_LOADER_DRIVER_OVERRIDE', 'GALLIUM_DRIVER'):
                if values.get(key):
                    return f'global {key} in {file}; leave factory GL selection automatic'
    return None


def locale_generated(root, lang):
    name = normalize_locale(lang)
    if name == 'C.utf8' or root.path(f'/usr/lib/locale/{name}/LC_CTYPE').is_file():
        return True
    # locale-gen compiles Debian's locales into the archive.
    archive = root.path('/usr/lib/locale/locale-archive')
    return archive.is_file() and (name.encode() + b'\0') in archive.read_bytes()


def check_locale(root):
    for file in LOCALE_FILES:
        lang = assignments(root.text(file)).get('LANG', '')
        if not re.search(r'\.(utf-?8)(@|$)', lang, re.IGNORECASE):
            return f'no UTF-8 default locale: {file} has LANG={lang or "(unset)"}'
        if not locale_generated(root, lang):
            return f'the default locale {lang} ({file}) is not generated'
    return None


def check_terminal(root, profile):
    for binary, launcher in TERMINALS[profile]:
        if (root.path(f'/usr/bin/{binary}').exists()
                and root.path(f'/usr/share/applications/{launcher}').is_file()):
            return None
    names = ', '.join(binary for binary, _ in TERMINALS[profile])
    return f'no terminal with a launcher ({names})'


def images(directory):
    if not directory.is_dir():
        return []
    return [path for path in directory.rglob('*') if path.suffix.lower() in IMAGE_SUFFIXES]


def gnome_default_picture(root):
    """The effective org.gnome.desktop.background picture-uri, if it can be read."""
    schemas = root.path('/usr/share/glib-2.0/schemas')
    if not schemas.is_dir():
        return None
    value = None
    schema = schemas / 'org.gnome.desktop.background.gschema.xml'
    if schema.is_file():
        found = re.search(r'<key name="picture-uri"[^>]*>.*?<default>\s*\'([^\']*)\'', schema.read_text(), re.S)
        value = found and found[1]
    # Vendor overrides (Debian's desktop-base has one) apply in file-name
    # order; later files win.
    for override in sorted(schemas.glob('*.gschema.override')):
        section = None
        for line in override.read_text(errors='replace').splitlines():
            line = line.strip()
            if line.startswith('['):
                section = line.strip('[]').strip()
            elif section == 'org.gnome.desktop.background' and line.startswith('picture-uri'):
                found = re.search(r"=\s*'([^']*)'", line)
                if found:
                    value = found[1]
    return value


def check_wallpaper(root, profile):
    if profile == 'gnome':
        if not images(root.path('/usr/share/backgrounds/gnome')):
            return "GNOME's backgrounds (gnome-backgrounds) are missing"
        uri = gnome_default_picture(root)
        if not uri:
            return 'the GNOME background schema has no default picture'
        if uri.startswith('file://') and not root.path(uri[7:]).is_file():
            return f'the default GNOME background {uri} does not exist'
    else:
        wallpapers = root.path('/usr/share/wallpapers')
        packages = [entry for entry in wallpapers.iterdir() if images(entry / 'contents/images')] \
            if wallpapers.is_dir() else []
        # plasma-workspace ships only its default (Next) and a couple more;
        # plasma-workspace-wallpapers adds two dozen.
        if len(packages) < 8:
            return "Plasma's wallpapers (plasma-workspace-wallpapers) are missing"
        # Without it Plasma falls back to KDE's own wallpaper and theme.
        if not root.path('/usr/share/plasma/look-and-feel/org.debian.desktop/contents/defaults').is_file():
            return "Debian's default Plasma look (desktop-base) is missing"
    return None


def check_dock(root):
    """GNOME silently leaves out dock entries whose desktop file is missing."""
    schemas = root.path('/usr/share/glib-2.0/schemas')
    docks = {}
    schema = schemas / 'org.gnome.shell.gschema.xml'
    if schema.is_file():
        found = re.search(r'<key name="favorite-apps"[^>]*>.*?<default>(.*?)</default>', schema.read_text(), re.S)
        if found:
            docks['org.gnome.shell'] = found[1]
    for override in sorted(schemas.glob('*.gschema.override')):
        section = ''
        for line in override.read_text(errors='replace').splitlines():
            line = line.strip()
            if line.startswith('['):
                section = line.strip('[]').strip()
            elif section.split(':')[0] == 'org.gnome.shell' and re.match(r'favorite-apps\s*=', line):
                docks[section] = line
    if not docks:
        return 'GNOME Shell has no default dock'
    for section, dock in docks.items():
        browsers = [name for name in re.findall(r"'([^']*)'", dock) if 'firefox' in name]
        if not any(root.path(f'/usr/share/applications/{name}').is_file() for name in browsers):
            return f'Firefox is missing from the default dock ({section}): {browsers or "not listed"}'
    return None


def check_hostname(root, profile):
    """GNOME's first setup doesn't ask for a name; the others need the file absent."""
    path = root.path('/etc/hostname')
    name = path.read_text(errors='replace').strip() if path.is_file() else ''
    if profile == 'gnome':
        if not re.fullmatch(r'[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?', name) or name == 'localhost':
            return f'the Mac would be called {name or "localhost"!r}: /etc/hostname names no computer'
    elif name:
        return f"/etc/hostname already says {name!r}; the first setup names the Mac"
    return None


def check_network(root, profile):
    unit = root.path('/etc/systemd/system/multi-user.target.wants') / 'NetworkManager.service'
    if not (unit.is_symlink() or unit.exists()):
        return 'NetworkManager.service is not enabled'
    if profile == 'gnome' and not root.path('/usr/bin/gnome-control-center').exists():
        return 'GNOME Settings (network and Wi-Fi) is missing'
    # plasma-nm: its System Settings module, and the panel applet (a plugin
    # since Plasma 6.8, a package directory before).
    if profile == 'kde' and not (
            root.path('/usr/share/applications/kcm_networkmanagement.desktop').is_file()
            or root.path('/usr/share/plasma/plasmoids/org.kde.plasma.networkmanagement').is_dir()):
        return "Plasma's network settings (plasma-nm) are missing"
    return None


# Network time services: systemd-timesyncd (which Debian's systemd recommends
# and a Debian install brings in as a standard-priority package) or another
# time-daemon provider. An image built without recommends otherwise has none:
# timedatectl reports "NTP service: n/a" and the desktops' automatic date and
# time switch cannot be turned on.
TIME_SERVICES = (('systemd-timesyncd.service', 'sysinit.target.wants'),
                 ('chrony.service', 'multi-user.target.wants'),
                 ('ntpsec.service', 'multi-user.target.wants'))


def check_time(root):
    installed = []
    for unit, target in TIME_SERVICES:
        if not root.path(f'/usr/lib/systemd/system/{unit}').is_file():
            continue
        installed.append(unit)
        wants = root.path(f'/etc/systemd/system/{target}') / unit
        if wants.is_symlink() or wants.exists():
            return None
    if installed:
        return f'{installed[0]} is installed but not enabled'
    return 'no network time service (systemd-timesyncd, chrony or ntpsec) is installed'


# Units Debian's packages enable on a desktop, which a full preset pass with
# 99-aurora-default.preset turns off unless 81-aurora-image-enable.preset
# names them: without them GNOME Settings shows "No Print Service".
PRINTING_UNITS = (('cups.socket', 'sockets.target.wants'),
                  ('cups.path', 'multi-user.target.wants'),
                  ('avahi-daemon.service', 'multi-user.target.wants'))


def first_unit_off(root, units):
    for unit, target in units:
        if not root.path(f'/usr/lib/systemd/system/{unit}').is_file():
            continue
        wants = root.path(f'/etc/systemd/system/{target}') / unit
        if not (wants.is_symlink() or wants.exists()):
            return f'{unit} is installed but not enabled'
    return None


def check_printing(root, profile):
    return None if profile == 'minimal' else first_unit_off(root, PRINTING_UNITS)


# The same for services that are of no use while they are off: no D-Bus call,
# socket or udev rule starts them.
SERVICES = (('switcheroo-control.service', 'graphical.target.wants'),
            ('ModemManager.service', 'multi-user.target.wants'),
            ('keyboard-setup.service', 'sysinit.target.wants'),
            ('console-setup.service', 'multi-user.target.wants'))


def check_services(root):
    return first_unit_off(root, SERVICES)


def logind_files(root):
    """logind.conf and its drop-ins in the order logind reads them; later settings win.

    The first main file found is the only one read (Debian ships
    /etc/systemd/logind.conf). Drop-ins sort by name across the directories;
    one in /etc replaces a vendor drop-in of the same name.
    """
    files = []
    for name in ('/etc/systemd/logind.conf', '/usr/local/lib/systemd/logind.conf', '/usr/lib/systemd/logind.conf'):
        if root.path(name).is_file():
            files.append(root.path(name))
            break
    dropins = {}
    for directory in ('/usr/lib/systemd/logind.conf.d', '/usr/local/lib/systemd/logind.conf.d',
                      '/etc/systemd/logind.conf.d'):
        path = root.path(directory)
        if path.is_dir():
            for item in path.glob('*.conf'):
                dropins[item.name] = item
    return files + [dropins[name] for name in sorted(dropins) if dropins[name].is_file()]


def check_lid(root):
    for path in logind_files(root):
        for line in path.read_text(errors='replace').splitlines():
            found = re.match(r'\s*HandleLidSwitch\s*=\s*(\S+)', line)
            if found and found[1] != 'suspend':
                return f'{path.name} sets HandleLidSwitch={found[1]}'
    units = root.path('/etc/systemd/system')
    for unit in ('sleep.target', 'suspend.target', 'systemd-suspend.service', 'systemd-logind.service'):
        path = units / unit
        if path.is_symlink() and os.readlink(path) == '/dev/null':
            return f'{unit} is masked'
    return None


# Debian's OpenSSH units are ssh.service and ssh.socket (sshd.service is an
# alias); the Arch names stay so a unit of either name is caught.
SSH_UNITS = ('ssh.service', 'ssh.socket', 'sshd.service', 'sshd.socket')


def check_ssh(root):
    units = root.path('/etc/systemd/system')
    if not units.is_dir():
        return None
    for wants in sorted(units.glob('*.wants')) + sorted(units.glob('*.requires')):
        for unit in SSH_UNITS:
            path = wants / unit
            if path.is_symlink() or path.exists():
                return f'{unit} is enabled ({wants.name})'
    return None


# Programs that only work set-user-ID root. A file system image keeps the bit,
# but a build or packing step that copies files can drop it, and then every
# password change, su, sudo and user mount fails.
SETUID_ROOT = ('/usr/bin/sudo', '/usr/bin/su', '/usr/bin/passwd', '/usr/bin/mount', '/usr/bin/umount')
SETUID_IF_PRESENT = ('/usr/bin/chfn', '/usr/bin/chsh', '/usr/bin/gpasswd', '/usr/bin/newgrp',
                     '/usr/bin/pkexec', '/usr/bin/fusermount3', '/usr/lib/openssh/ssh-keysign',
                     '/usr/lib/dbus-1.0/dbus-daemon-launch-helper')
POLKIT_HELPER = '/usr/lib/polkit-1/polkit-agent-helper-1'
POLKIT_SOCKET = 'polkit-agent-helper.socket'


def check_privileges(root):
    """Set-user-ID programs keep their bit; polkit's agent helper can run as root.

    Debian's polkitd (127 and later) installs polkit-agent-helper-1 without
    the set-user-ID bit on systemd systems: agents reach it through
    polkit-agent-helper.socket instead. With the socket off, libpolkit-agent
    runs the helper directly, which refuses ("needs to be setuid root"), and
    no graphical authentication prompt works.
    """
    for name in SETUID_ROOT + SETUID_IF_PRESENT:
        path = root.path(name)
        if not path.exists():
            if name in SETUID_ROOT:
                return f'{name} is missing'
            continue
        if not path.stat().st_mode & 0o4000:
            return f'{name} is not set-user-ID (mode {path.stat().st_mode & 0o7777:04o})'
    helper = root.path(POLKIT_HELPER)
    if helper.exists() and not helper.stat().st_mode & 0o4000:
        unit = root.path(f'/usr/lib/systemd/system/{POLKIT_SOCKET}')
        wants = root.path('/etc/systemd/system/sockets.target.wants') / POLKIT_SOCKET
        if not unit.is_file():
            return f'{POLKIT_HELPER} is not set-user-ID and {POLKIT_SOCKET} is not installed'
        if not wants.is_symlink():
            return f'{POLKIT_HELPER} is not set-user-ID and {POLKIT_SOCKET} is not enabled'
    return None


UNIT_SUFFIXES = ('.service', '.socket', '.target', '.path', '.timer', '.mount', '.automount',
                 '.swap', '.slice', '.scope', '.device')


def check_unit_modes(root):
    for directory in ('/usr/lib/systemd/system', '/usr/lib/systemd/user',
                      '/etc/systemd/system', '/etc/systemd/user'):
        base = root.path(directory)
        if not base.is_dir():
            continue
        for path in sorted(base.rglob('*')):
            drop_in = path.suffix == '.conf' and path.parent.name.endswith('.d')
            if path.is_symlink() or not path.is_file() or not (drop_in or path.suffix in UNIT_SUFFIXES):
                continue
            if path.stat().st_mode & 0o111:
                return f'{directory}/{path.relative_to(base)} is marked executable'
    return None


# Keys are made on each Mac, never in the image. Private keys in PEM form are
# found by content; these known ones have no such mark.
KEY_FILES = ('etc/brlapi.key', 'etc/ssh/ssh_host_*_key', 'etc/pacman.d/gnupg/private-keys-v1.d/*',
             'var/lib/NetworkManager/secret_key', 'var/lib/systemd/credential.secret',
             'var/lib/systemd/random-seed')
PRIVATE_KEY = re.compile(rb'-----BEGIN ([A-Z0-9]+ )*PRIVATE KEY')
# ImageMagick's file type table names the PEM header.
KEYS_ALLOWED = ('etc/ImageMagick-*/mime.xml',)
# Flatpak's content is the same downloaded files on every system.
KEYS_SKIPPED = ('var/lib/flatpak',)


def check_keys(root):
    """No private key made during the build is in the image."""
    base = root.root
    found = {str(path.relative_to(base)) for pattern in KEY_FILES for path in base.glob(pattern)}
    for top in ('etc', 'var', 'root', 'home'):
        for directory, directories, files in os.walk(base / top):
            here = Path(directory).relative_to(base)
            directories[:] = [name for name in directories if str(here / name) not in KEYS_SKIPPED]
            for name in files:
                path = Path(directory, name)
                if not stat.S_ISREG(path.lstat().st_mode):
                    continue
                with path.open('rb') as stream:
                    if PRIVATE_KEY.search(stream.read(1 << 20)):
                        found.add(str(here / name))
    found = sorted(name for name in found
                   if not any(PurePosixPath(name).match(pattern) for pattern in KEYS_ALLOWED))
    if found:
        return 'private keys made during the build: ' + ', '.join('/' + name for name in found)
    return None


def check_plymouth_order(root):
    """Check the active greeter's startup graph, including Plymouth's runtime wait."""
    alias = 'display-manager.service'
    manager = root.path('/etc/systemd/system/' + alias).name
    quit_unit, wait = 'plymouth-quit.service', 'plymouth-quit-wait.service'
    units = {manager, quit_unit, wait, 'aurora-gpu-ready.service', 'aurora-firstboot.service'}
    after = {unit: set() for unit in units}
    owner = quit_unit
    for unit in units:
        # systemd reads drop-ins under the real name and the enabled alias.
        names = [unit, alias] if unit == manager else [unit]
        fragments = {}
        for directory in ('/usr/lib/systemd/system', '/etc/systemd/system'):
            if root.path(f'{directory}/{unit}').is_file():
                fragments[''] = f'{directory}/{unit}'
            for name in names:
                folder = f'{directory}/{name}.d'
                for path in root.path(folder).glob('*.conf'):
                    fragments[name, path.name] = f'{folder}/{path.name}'
        for fragment in fragments.values():
            text = root.text(fragment) or ''
            for key, value in re.findall(r'^(After|Before|Conflicts)=(.*)$', text, re.M):
                for target in value.split():
                    if target == alias:
                        target = manager
                    if target not in units:
                        continue
                    if key == 'After':
                        after[unit].add(target)
                    elif key == 'Before':
                        after[target].add(unit)
                    elif {unit, target} == {manager, quit_unit}:
                        owner = manager

    # A conflicting greeter displaces the stock quit job. "plymouth --wait"
    # cannot return until the greeter runs, an edge systemd-analyze cannot see.
    if owner == manager:
        del after[quit_unit]
        for deps in after.values():
            deps.discard(quit_unit)
    after[wait].add(owner)
    try:
        TopologicalSorter(after).prepare()
    except CycleError as error:
        return 'Plymouth ordering cycle: ' + ' -> '.join(error.args[1])


def check_greeter(root, profile):
    if profile != 'kde':
        return None
    # systemctl enable links the display manager's Alias=, which resolves to
    # the unit file itself.
    unit = root.path('/etc/systemd/system/display-manager.service')
    if not unit.is_file():
        return 'no display manager is enabled (display-manager.service)'
    if unit.name != 'plasmalogin.service':
        return f'the display manager is {unit.name}, not Plasma Login (plasmalogin.service)'
    return None


def unit_text(root, unit, manager='system'):
    """A unit and its drop-ins in the order systemd reads them, continued lines joined."""
    fragments = {}
    for directory in (f'/usr/lib/systemd/{manager}', f'/etc/systemd/{manager}'):
        if root.path(f'{directory}/{unit}').is_file():
            fragments[''] = f'{directory}/{unit}'
        for path in root.path(f'{directory}/{unit}.d').glob('*.conf'):
            fragments[path.name] = f'{directory}/{unit}.d/{path.name}'
    return '\n'.join(root.text(fragments[name]) or '' for name in sorted(fragments)).replace('\\\n', ' ')


def unit_values(text, key):
    """Every value of a unit's setting. systemd ignores blanks around the = and at the end."""
    return re.findall(rf'^[ \t]*{key}[ \t]*=[ \t]*(.*?)[ \t]*$', text, re.M)


# A path that one of adduser's modules names, under the two trees where programs keep files.
ADDUSER_PATH = re.compile(r"""['"](/(?:run|var)/[^'"\s]+)['"]""")


def check_accounts(root):
    """accounts-daemon's sandbox lets adduser, which it runs to create a user, write its files.

    Otherwise adduser stops halfway: GNOME's first setup ends in "Setup
    Failed", and the only account is locked.
    """
    service, modules = 'accounts-daemon.service', '/usr/share/perl5/Debian'
    text = unit_text(root, service)
    if unit_values(text, 'ProtectSystem')[-1:] != ['strict']:
        return None
    kept = sorted({path for module in root.path(modules).glob('Adduser*.pm')
                   for path in ADDUSER_PATH.findall(module.read_text(errors='replace'))})
    # accountsservice depends on adduser, so one without such a path or module
    # has changed how it names its files, and this check has to follow.
    if not kept:
        return f'cannot tell whether {service} may write what adduser keeps: {modules}/Adduser*.pm name no path'
    writable = []
    for value in unit_values(text, 'ReadWritePaths'):
        # An empty setting clears the list.
        writable = writable + [path.lstrip('-+') for path in value.split()] if value else []
    closed = [path for path in kept if not any(PurePosixPath(path).is_relative_to(parent) for parent in writable)]
    if closed:
        return f'{service} may not write {" and ".join(closed)}, which adduser needs to create a user'
    return None


# GNOME's first setup runs as a temporary user. GDM then moves that user's home
# to gnome-initial-setup in GDM's run folder, and at the first login this
# worker copies the settings from there into the new account. Both programs
# carry the folder they were built with; the worker's --src overrides it.
SETUP_WORKER = 'gnome-initial-setup-copy-worker'
SETUP_FOLDER = re.compile(rb'/run/[\w./-]*gnome-initial-setup(?=\0)')


def built_in_setup_folder(root, program):
    path = root.path(program)
    found = SETUP_FOLDER.search(path.read_bytes()) if path.is_file() else None
    return found and found[0].decode()


def check_setup(root):
    """The worker reads the folder that GDM writes.

    A worker that finds no folder succeeds without a message, so nothing on
    the installed system shows that the choices were lost.
    """
    program = f'/usr/libexec/{SETUP_WORKER}'
    if not root.path(program).is_file():
        return f'{program} is missing'
    commands = unit_values(unit_text(root, f'{SETUP_WORKER}.service', 'user'), 'ExecStart')
    source = re.search(r'--src=(\S+)', commands[-1]) if commands else None
    read = source[1] if source else built_in_setup_folder(root, program)
    written = built_in_setup_folder(root, '/usr/sbin/gdm3')
    if not written or read != written:
        return f"{SETUP_WORKER} reads {read or '(no folder found)'}, but GDM writes {written or '(no folder found)'}"
    return None


# Touch ID: where PAM offers a fingerprint, and what the power button does.
# `sudo -i` authenticates as sudo-i on Debian.
FINGERPRINT_SERVICES = ('sudo', 'sudo-i', 'polkit-1')
PASSWORD_SERVICES = ('login', 'su', 'su-l', 'sshd')
LOCK_SCREENS = {'gnome': ('gdm-fingerprint',), 'kde': ('kde-fingerprint',)}
# The login screen and the lock screen's password prompt.
PASSWORD_PROMPTS = {'gnome': ('gdm-password',), 'kde': ('plasmalogin', 'kde')}
PAM_ACTIONS = {
    'required': {'success': 'ok', 'default': 'bad'},
    'requisite': {'success': 'ok', 'default': 'die'},
    'sufficient': {'success': 'done', 'default': 'ignore'},
    'optional': {'success': 'ok', 'default': 'ignore'},
}


def pam_auth_rows(text):
    rows = []
    for line in text.replace('\\\n', ' ').splitlines():
        line = line.split('#', 1)[0].strip()
        if line.startswith('@include'):
            rows.append(('include', line.split()[1], []))
            continue
        found = re.match(r'-?auth\s+(\[[^\]]*\]|\S+)\s+(\S+)\s*(.*)', line)
        if found:
            rows.append((found[1], found[2], found[3].split()))
    return rows


def pam_service(root, name):
    """The text of a PAM service as Linux-PAM finds it: /etc/pam.d, then the vendor directory."""
    if name.startswith('/'):
        return root.text(name)
    for directory in ('/etc/pam.d', '/usr/lib/pam.d'):
        text = root.text(f'{directory}/{name}')
        if text is not None:
            return text
    return None


def pam_entries(root, name, depth=0):
    text = pam_service(root, name)
    if text is None or depth > 20:
        return None
    entries = []
    for control, module, args in pam_auth_rows(text):
        if control == 'include':
            entries += pam_entries(root, module, depth + 1) or []
        elif control == 'substack':
            entries.append(('substack', pam_entries(root, module, depth + 1) or [], []))
        else:
            entries.append((control, module, args))
    return entries


def succeed_if_service(args, service):
    """pam_succeed_if's answer for a test of the service name, else None."""
    words = [arg for arg in args if arg not in ('quiet', 'quiet_fail', 'quiet_success', 'use_uid', 'debug', 'audit')]
    if len(words) != 3 or words[0] != 'service':
        return None
    op, value = words[1], words[2]
    return {'in': service in value.split(':'), 'notin': service not in value.split(':'),
            '=': service == value, '!=': service != value}.get(op)


def pam_paths(entries, service):
    """Every sequence of modules an authentication can run."""
    paths = []

    def run(index, seen):
        if index >= len(entries):
            paths.append(seen)
            return
        control, module, args = entries[index]
        if control == 'substack':
            for sub in pam_paths(module, service):
                run(index + 1, seen + sub)
            return
        name = os.path.basename(module)
        outcomes = [True, False]
        if name == 'pam_succeed_if.so' and succeed_if_service(args, service) is not None:
            outcomes = [succeed_if_service(args, service)]
        elif name == 'pam_permit.so':
            outcomes = [True]
        elif name in ('pam_deny.so', 'pam_debug.so'):
            outcomes = [False]
        actions = PAM_ACTIONS.get(control) or dict(item.split('=', 1) for item in control.strip('[]').split() if '=' in item)
        for ok in outcomes:
            action = actions.get('success' if ok else 'default', actions.get('default', 'ignore'))
            if action in ('done', 'die'):
                paths.append(seen + (name,))
            elif action.isdigit():
                run(index + 1 + int(action), seen + (name,))
            else:
                run(index + 1, seen + (name,))
    run(0, ())
    return paths


def pam_flat(entries):
    for control, module, args in entries:
        if control == 'substack':
            yield from pam_flat(module)
        else:
            yield control, module, args


def pam_fingerprint(root, service, file=None):
    """None when the service file is absent, else (fingerprint offered, password after it).

    The password only stays usable when a failed or absent fingerprint moves on:
    pam_fprintd must be sufficient (or a [...] control that ignores failure).
    """
    entries = pam_entries(root, file or service)
    if entries is None:
        return None
    paths = pam_paths(entries, service)
    offered = [path for path in paths if 'pam_fprintd.so' in path]
    controls = [control for control, module, _ in pam_flat(entries) if os.path.basename(module) == 'pam_fprintd.so']
    tolerant = all(control == 'sufficient' or (control.startswith('[') and
                   dict(item.split('=', 1) for item in control.strip('[]').split() if '=' in item).get('default') == 'ignore')
                   for control in controls)
    fallback = tolerant and any('pam_unix.so' in path[path.index('pam_fprintd.so'):] for path in offered)
    return bool(offered), fallback


def config_value(texts, section, key):
    value = None
    for text in texts:
        current = None
        for line in text.splitlines():
            line = line.strip()
            if line.startswith('['):
                current = line
            elif current == section and re.match(rf'{key}\s*=', line):
                value = line.split('=', 1)[1].strip()
    return value


def logind_texts(root):
    return [path.read_text(errors='replace') for path in logind_files(root)]


def check_touchid(root, profile):
    problems = []
    expect = [(name, True) for name in FINGERPRINT_SERVICES + LOCK_SCREENS.get(profile, ())]
    expect += [(name, False) for name in PASSWORD_SERVICES + PASSWORD_PROMPTS.get(profile, ())]
    for name, wanted in expect:
        required = wanted or name == 'login'
        result = pam_fingerprint(root, name)
        if result is None and not required:
            # Linux-PAM runs a service without a file as "other", which on
            # Debian includes common-auth.
            result = pam_fingerprint(root, name, 'other')
        if result is None:
            if required:
                problems.append(f'PAM service {name} is missing')
            continue
        offered, fallback = result
        if offered != wanted:
            problems.append(f'{name} {"does not offer" if wanted else "offers"} a fingerprint')
        elif wanted and name in FINGERPRINT_SERVICES and not fallback:
            problems.append(f'{name} has no password after the fingerprint')
    logind = logind_texts(root)
    # Ignore lets a compositor own the short press; an absent/empty setting
    # would fall back to logind's poweroff and must still fail image checks.
    for key, wanted in (('HandlePowerKey', ('suspend', 'ignore')),
                        ('HandlePowerKeyLongPress', ('poweroff',))):
        value = config_value(logind, '[Login]', key)
        if value not in wanted:
            problems.append(f'logind {key}={value or "(default)"}, not {" or ".join(wanted)}')
    if profile == 'kde':
        texts = [root.text('/etc/xdg/powerdevilrc') or '']
        for group in ('AC', 'Battery', 'LowBattery'):
            value = config_value(texts, f'[{group}][SuspendAndShutdown]', 'PowerButtonAction')
            if value != '1':
                problems.append(f'Plasma {group} power button action is {value or "the logout screen"}, not suspend')
    return '; '.join(problems) or None


def boot_reader(args):
    if args.boot_dir:
        base = Path(args.boot_dir)
        return lambda name: (base / name).read_bytes() if (base / name).is_file() else None

    def read(name):
        # debugfs exits 0 even on lookup/filesystem errors; stderr has a version banner plus errors.
        result = subprocess.run(['debugfs', '-R', f'cat /{name}', args.boot_image],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        errors = [line for line in result.stderr.decode(errors='replace').splitlines()
                  if line.strip() and not line.startswith('debugfs ')]
        if result.returncode != 0 or errors:
            return None
        return result.stdout
    return read


def unhinted_searches(text):
    return [line.strip() for line in text.splitlines()
            if re.match(r'\s*search\b', line) and ('--hint' not in line or '--no-floppy' not in line)]


def check_boot(args):
    # aurora-platform's harden-grub.py, arch flavour: Debian's GRUB has
    # Arch's layout (/boot/grub, EFI/BOOT/BOOTAA64.EFI).
    esp, uuid = Path(args.esp), args.boot_uuid.lower()
    if args.boot_image:
        fsck = subprocess.run(['e2fsck', '-fn', args.boot_image],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if fsck.returncode != 0:
            summary = next((line.strip() for line in fsck.stdout.splitlines() if line.strip()), f'exit {fsck.returncode}')
            return f'boot filesystem image failed e2fsck: {summary}'
    read = boot_reader(args)
    core = esp / 'EFI/BOOT/BOOTAA64.EFI'
    if not core.is_file():
        return 'EFI/BOOT/BOOTAA64.EFI is missing'
    data = core.read_bytes()
    # grub-install embeds either a partition number or an early
    # "search.fs_uuid <boot>" that falls back to every disk; Aurora's core
    # embeds neither and runs EFI/BOOT/grub.cfg instead.
    if re.search(rb'\((hd\d+)?,gpt\d+\)', data) or uuid.encode() in data.lower():
        return 'the GRUB core names /boot by partition number or by an all-disk search'
    if b'/EFI/BOOT' not in data:
        return 'the GRUB core does not load its configuration from EFI/BOOT'
    stub = esp / 'EFI/BOOT/grub.cfg'
    if not stub.is_file():
        return 'the EFI GRUB stub configuration is missing'
    text = stub.read_text()
    if PREAMBLE not in text or uuid not in text.lower():
        return f'{stub.relative_to(esp)} does not find /boot ({uuid}) by UUID on the startup disk'
    if unhinted_searches(text):
        return f'{stub.relative_to(esp)} has a lookup without a hint: {unhinted_searches(text)[0]}'
    main = read('grub/grub.cfg')
    if main is None:
        return '/boot/grub/grub.cfg is missing'
    if not main.strip():
        return '/boot/grub/grub.cfg is empty'
    if unhinted_searches(main.decode(errors='replace')):
        return f'/boot/grub/grub.cfg has a lookup without a hint: {unhinted_searches(main.decode())[0]}'
    return None


def check_logos(root):
    # Catch an absent or corrupt payload before publishing an image.
    for size in (16, 22, 24, 32, 48, 64, 96, 128, 256, 512):
        for directory, name in (('apps', 'aurora-logo-icon'), ('places', 'start-here')):
            path = root.path(f'/usr/share/icons/hicolor/{size}x{size}/{directory}/{name}.png')
            if not path.is_file() or path.read_bytes()[:8] != b'\x89PNG\r\n\x1a\n':
                return f'missing or invalid Aurora icon: {name} ({size}px)'
    path = root.path('/usr/share/pixmaps/system-logo-white.png')
    if not path.is_file() or path.read_bytes()[:8] != b'\x89PNG\r\n\x1a\n':
        return 'missing or invalid Aurora About logo'
    return None


APT_SOURCE = '/etc/apt/sources.list.d/aurora.sources'
DEBIAN_SOURCE = '/etc/apt/sources.list.d/debian.sources'
APT_KEYRING = '/usr/share/keyrings/aurora-archive-keyring.gpg'
APT_CHANNEL = re.compile(r'https://aurorasilicon\.org/debian-aurora/([a-z]+)')
APT_ORIGIN = 'Aurora Silicon'
APT_LABEL = '*based on Debian*'
APT_PREF_NAME = re.compile(r'^[A-Za-z0-9_.-]+$')
VALID_UNTIL_OFF = re.compile(r'Check-Valid-Until\s*"?(false|no|0|off)\b', re.IGNORECASE)


def apt_preference_files(root):
    """Preference files apt reads: /etc/apt/preferences and valid /etc/apt/preferences.d entries."""
    files = []
    if root.path('/etc/apt/preferences').is_file():
        files.append('/etc/apt/preferences')
    directory = root.path('/etc/apt/preferences.d')
    if directory.is_dir():
        for path in sorted(directory.iterdir()):
            if not path.is_file():
                continue
            name = path.name
            if APT_PREF_NAME.fullmatch(name) and ('.' not in name or name.endswith('.pref')):
                files.append(f'/etc/apt/preferences.d/{name}')
    return files


def aurora_origin_pin_priorities(text):
    """Priorities assigned to Package: * for Aurora's Debian packages in an apt preferences file.

    The pin names the origin, or the origin and a label pattern (aurora.pref).
    """
    priorities = []
    for stanza in re.split(r'\r?\n[ \t]*\r?\n', text.strip()):
        fields = {}
        for line in stanza.splitlines():
            name, separator, value = line.partition(':')
            if separator and line[:1] not in (' ', '\t', '#'):
                fields[name.strip().lower()] = value.strip()
        if fields.get('package') != '*':
            continue
        pin = fields.get('pin', '')
        kind, _, spec = pin.partition(' ')
        if kind.lower() != 'release':
            continue
        clauses = []
        for part in spec.split(','):
            part = part.strip()
            if not part:
                continue
            key, eq, val = part.partition('=')
            if not eq:
                clauses = None
                break
            clauses.append((key.strip(), val.strip().strip('"')))
        if clauses not in ([('o', APT_ORIGIN)], [('o', APT_ORIGIN), ('l', APT_LABEL)]):
            continue
        try:
            priorities.append(int(fields.get('pin-priority', '')))
        except ValueError:
            continue
    return priorities


def channel_distribution(channel):
    """The distribution scripts/sign-repository.py signs channel's Release files for, or None."""
    path = Path(__file__).resolve().parent / 'sign-repository.py'
    spec = importlib.util.spec_from_file_location('sign_repository', path)
    signer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(signer)
    return signer.distribution(channel) if channel in signer.CHANNELS else None


def followed_suites(text):
    """The suites of each enabled stanza in a .sources file.

    apt update reads a stanza for sources only (deb-src) too, but no package
    comes from it, so it is marked.
    """
    followed = []
    # As apt reads it: no comment lines, field names in any letter case, values that go on in the next line.
    for stanza in re.sub(r'^#.*\n', '', text, flags=re.M).split('\n\n'):
        pairs = re.findall(r'^(Enabled|Types|Suites)[ \t]*:(.*(?:\n[ \t].*)*)', stanza, re.M | re.I)
        fields = {name.title(): value for name, value in pairs}
        # Off as in apt's StringToBool(): the number 0, however it is written, or one of five words.
        off = re.fullmatch(r'[+-]?0([xb]?0+)?|no|false|without|off|disable', fields.get('Enabled', '').strip(), re.I)
        if 'Suites' in fields and not off:
            suites = ' '.join(sorted(fields['Suites'].split()))
            followed.append(suites if 'deb' in fields.get('Types', '').split() else f'{suites} (sources only)')
    return sorted(followed)


def check_apt(root):
    text = root.text(APT_SOURCE)
    if text is None:
        return f'{APT_SOURCE} is missing: the image follows no Aurora channel'
    fields = {}
    for line in text.splitlines():
        name, separator, value = line.partition(':')
        if separator and line[:1] not in (' ', '\t', '#'):
            fields[name.strip()] = value.strip()
    match = APT_CHANNEL.fullmatch(fields.get('URIs', ''))
    distribution = channel_distribution(match[1]) if match else None
    if distribution is None:
        return f'{APT_SOURCE} follows {fields.get("URIs")!r}, not an Aurora channel'
    if fields.get('Suites') != distribution:
        return f'{APT_SOURCE} asks the {match[1]} channel for {fields.get("Suites")!r}, not {distribution}'
    if fields.get('Signed-By') != APT_KEYRING:
        return f'{APT_SOURCE} is not checked with {APT_KEYRING}'
    # Exactly what scripts/build-image writes, so a suite added there has to be
    # added here too. apt says nothing when one is missing.
    release = assignments(root.text('/etc/os-release')).get('VERSION_CODENAME')
    expected = [f'{release} {release}-updates', f'{release}-security']
    followed = followed_suites(root.text(DEBIAN_SOURCE) or '')
    if followed != expected:
        return f'{DEBIAN_SOURCE} follows {" and ".join(followed) or "nothing"}, not {" and ".join(expected)}'
    priorities = []
    for name in apt_preference_files(root):
        priorities.extend(aurora_origin_pin_priorities(root.text(name) or ''))
    if not priorities:
        return f'no apt pin prefers {APT_ORIGIN} packages in /etc/apt/preferences(.d)'
    effective = max(priorities)
    if effective <= 990:
        return f'the {APT_ORIGIN} apt pin priority is {effective}, not above 990'
    if effective >= 1000:
        return f'the {APT_ORIGIN} apt pin priority is {effective}, which forces downgrades (must be below 1000)'
    configuration = root.path('/etc/apt/apt.conf.d')
    files = ['/etc/apt/apt.conf'] + [f'/etc/apt/apt.conf.d/{path.name}' for path in
                                      (sorted(configuration.iterdir()) if configuration.is_dir() else ())]
    for name in files:
        if VALID_UNTIL_OFF.search(root.text(name) or ''):
            return f'{name} turns off apt\'s Valid-Until check'
    for leftover in ('/etc/apt/sources.list.d/aurora-build.sources',
                     '/etc/apt/keyrings/aurora-build.gpg',
                     '/etc/apt/apt.conf.d/99mmdebstrap',
                     '/usr/sbin/policy-rc.d'):
        path = root.path(leftover)
        if path.is_symlink() or path.exists():
            return f'build-time file {leftover} was left in the image'
    archives = root.path('/var/cache/apt/archives')
    if archives.is_dir() and any(archives.glob('*.deb')):
        return 'cached .deb packages were left in /var/cache/apt/archives'
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--profile', required=True, choices=['kde', 'gnome', 'minimal'])
    parser.add_argument('--root', help='the finished image root')
    parser.add_argument('--esp', help='the EFI partition contents')
    parser.add_argument('--boot-dir', help='the /boot filesystem contents')
    parser.add_argument('--boot-image', help='the /boot filesystem image (ext4)')
    parser.add_argument('--boot-uuid', help='the /boot filesystem UUID')
    args = parser.parse_args()
    if not args.root and not args.esp:
        parser.error('nothing to check: give --root, --esp or both')
    if args.esp and not (args.boot_uuid and (args.boot_dir or args.boot_image)):
        parser.error('--esp needs --boot-uuid and --boot-dir or --boot-image')
    checks = []
    if args.root:
        root = Root(args.root)
        checks.append(('locale', check_locale(root)))
        checks.append(('gl-selection', check_gl_selection(root)))
        if args.profile != 'minimal':
            checks.append(('terminal', check_terminal(root, args.profile)))
            checks.append(('wallpaper', check_wallpaper(root, args.profile)))
            checks.append(('logos', check_logos(root)))
        if args.profile == 'gnome':
            checks.append(('dock', check_dock(root)))
            checks.append(('setup', check_setup(root)))
        checks.append(('hostname', check_hostname(root, args.profile)))
        checks.append(('network', check_network(root, args.profile)))
        checks.append(('time', check_time(root)))
        checks.append(('printing', check_printing(root, args.profile)))
        checks.append(('lid', check_lid(root)))
        checks.append(('touchid', check_touchid(root, args.profile)))
        checks.append(('ssh', check_ssh(root)))
        checks.append(('services', check_services(root)))
        checks.append(('units', check_unit_modes(root)))
        checks.append(('keys', check_keys(root)))
        checks.append(('privileges', check_privileges(root)))
        checks.append(('greeter', check_greeter(root, args.profile)))
        if args.profile != 'minimal':
            checks.append(('plymouth', check_plymouth_order(root)))
        checks.append(('accounts', check_accounts(root)))
        checks.append(('apt', check_apt(root)))
    if args.esp:
        checks.append(('boot', check_boot(args)))
    failures = [(name, problem) for name, problem in checks if problem]
    for name, problem in checks:
        print(f'aurora basics: {name}: {"FAIL: " + problem if problem else "ok"}')
    if failures:
        print('aurora basics: this image is missing basics every Aurora image must have', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
