#!/usr/bin/env python3
"""Validate an unpacked Debian/Ubuntu FEX guest RootFS before packing EROFS."""
import json
import os
from pathlib import Path, PurePosixPath
import stat
import struct
import sys

ELF_MAGIC = b'\x7fELF'
ELFCLASS32 = 1
ELFCLASS64 = 2
ELFDATA2LSB = 1
EM_386 = 3
EM_X86_64 = 62
PT_INTERP = 3

EXPECTED_PROVIDER = {
    'x86_64-linux-gnu': {
        'dri': '/usr/lib/x86_64-linux-gnu/dri',
        'fallback_library_paths': ['/usr/lib/x86_64-linux-gnu'],
        'gconv': '/usr/lib/x86_64-linux-gnu/gconv',
    },
    'i386-linux-gnu': {
        'dri': '/usr/lib/i386-linux-gnu/dri',
        'fallback_library_paths': ['/usr/lib/i386-linux-gnu'],
        'gconv': '/usr/lib/i386-linux-gnu/gconv',
    },
}

REQUIRED_ELF = (
    ('usr/lib/x86_64-linux-gnu/ld-linux-x86-64.so.2', ELFCLASS64, EM_X86_64),
    ('usr/lib/x86_64-linux-gnu/libstdc++.so.6', ELFCLASS64, EM_X86_64),
    ('usr/lib/x86_64-linux-gnu/libGL.so.1', ELFCLASS64, EM_X86_64),
    ('usr/lib/x86_64-linux-gnu/libEGL.so.1', ELFCLASS64, EM_X86_64),
    ('usr/lib/x86_64-linux-gnu/libvulkan.so.1', ELFCLASS64, EM_X86_64),
    ('usr/lib/x86_64-linux-gnu/libxcb-keysyms.so.1', ELFCLASS64, EM_X86_64),
    ('usr/lib/i386-linux-gnu/ld-linux.so.2', ELFCLASS32, EM_386),
    ('usr/lib/i386-linux-gnu/libstdc++.so.6', ELFCLASS32, EM_386),
    ('usr/lib/i386-linux-gnu/libGL.so.1', ELFCLASS32, EM_386),
    ('usr/lib/i386-linux-gnu/libEGL.so.1', ELFCLASS32, EM_386),
    ('usr/lib/i386-linux-gnu/libvulkan.so.1', ELFCLASS32, EM_386),
    ('usr/lib/i386-linux-gnu/libxcb-keysyms.so.1', ELFCLASS32, EM_386),
)

FORBIDDEN_PATHS = (
    'etc/hosts',
    'etc/resolv.conf',
    'etc/hostname',
    'etc/fstab',
    'etc/mtab',
    'etc/machine-id',
    'var/lib/dbus/machine-id',
    'etc/passwd',
    'etc/group',
    'etc/shadow',
    'etc/gshadow',
    'etc/localtime',
    'etc/timezone',
    'boot',
    'dev',
    'home',
    'media',
    'mnt',
    'proc',
    'root',
    'run',
    'srv',
    'sys',
    'tmp',
    'var/tmp',
    'var/run',
    'var/lock',
)

FORBIDDEN_SECTION_PREFIXES = (
    'contrib/',
    'non-free/',
    'non-free-firmware/',
    'restricted/',
    'multiverse/',
)


def resolve_in_root(root: Path, rel: str) -> Path:
    """Resolve a guest-relative path inside root without following symlinks onto host /."""
    current = PurePosixPath('/') / rel.lstrip('/')
    seen = 0
    while True:
        parts = [p for p in current.parts if p != '/']
        resolved_parts = []
        restarted = False
        for idx, part in enumerate(parts):
            if part in ('', '.'):
                continue
            if part == '..':
                if not resolved_parts:
                    raise ValueError(f'{rel}: path escapes root')
                resolved_parts.pop()
                continue
            candidate = root.joinpath(*resolved_parts, part)
            if candidate.is_symlink():
                seen += 1
                if seen > 40:
                    raise ValueError(f'{rel}: symlink loop')
                target = PurePosixPath(os.readlink(candidate))
                rest = parts[idx + 1:]
                if target.is_absolute():
                    current = target.joinpath(*rest)
                else:
                    current = PurePosixPath('/').joinpath(*resolved_parts, target, *rest)
                restarted = True
                break
            resolved_parts.append(part)
        if not restarted:
            return root.joinpath(*resolved_parts)


def check_elf(path: Path, expected_class: int, expected_machine: int, *, require_static: bool = False) -> None:
    data = path.read_bytes()
    if len(data) < 64 or data[:4] != ELF_MAGIC:
        raise ValueError(f'{path}: not an ELF binary')
    ei_class, ei_data = data[4], data[5]
    if ei_data != ELFDATA2LSB:
        raise ValueError(f'{path}: not little-endian ELF')
    if ei_class != expected_class:
        raise ValueError(f'{path}: ELF class {ei_class}, expected {expected_class}')
    e_machine = struct.unpack_from('<H', data, 18)[0]
    if e_machine != expected_machine:
        raise ValueError(f'{path}: ELF machine {e_machine}, expected {expected_machine}')
    if require_static:
        if ei_class != ELFCLASS64:
            raise ValueError(f'{path}: static check only supports ELF64')
        e_phoff = struct.unpack_from('<Q', data, 32)[0]
        e_phentsize, e_phnum = struct.unpack_from('<HH', data, 54)
        for i in range(e_phnum):
            off = e_phoff + i * e_phentsize
            if off + 4 > len(data):
                raise ValueError(f'{path}: truncated program header table')
            p_type = struct.unpack_from('<I', data, off)[0]
            if p_type == PT_INTERP:
                raise ValueError(f'{path}: must be statically linked (found PT_INTERP)')


def validate_rootfs(root: Path) -> list[str]:
    errors: list[str] = []
    if not root.is_dir():
        return [f'{root}: rootfs directory does not exist']

    provider_path = root / 'graphics_provider.json'
    if not provider_path.is_file() or provider_path.is_symlink():
        errors.append('graphics_provider.json: missing or symlink')
    else:
        try:
            data = json.loads(provider_path.read_text(encoding='utf-8'))
            v0 = data.get('graphics_provider_v0') if isinstance(data, dict) else None
            if not isinstance(v0, dict) or v0.get('root') != './':
                errors.append('graphics_provider.json: graphics_provider_v0.root must be "./"')
            else:
                arches = v0.get('architectures')
                if arches != EXPECTED_PROVIDER:
                    errors.append(f'graphics_provider.json: unexpected architectures {arches!r}')
                else:
                    for arch, spec in arches.items():
                        for key in ('dri', 'gconv'):
                            target = resolve_in_root(root, spec[key])
                            if not target.is_dir():
                                errors.append(f'graphics_provider.json: {arch}.{key} directory missing: {spec[key]}')
                        for libdir in spec['fallback_library_paths']:
                            target = resolve_in_root(root, libdir)
                            if not target.is_dir():
                                errors.append(f'graphics_provider.json: {arch} library dir missing: {libdir}')
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            errors.append(f'graphics_provider.json: {exc}')

    try:
        ldconfig = resolve_in_root(root, 'usr/sbin/ldconfig')
        if not ldconfig.is_file():
            errors.append('usr/sbin/ldconfig: missing')
        else:
            mode = ldconfig.lstat().st_mode
            if not (mode & 0o111):
                errors.append('usr/sbin/ldconfig: not executable')
            check_elf(ldconfig, ELFCLASS64, EM_X86_64, require_static=True)
    except ValueError as exc:
        errors.append(str(exc))

    for rel, elf_class, machine in REQUIRED_ELF:
        try:
            target = resolve_in_root(root, rel)
            if not target.is_file():
                errors.append(f'{rel}: missing')
                continue
            check_elf(target, elf_class, machine)
        except ValueError as exc:
            errors.append(f'{rel}: {exc}')

    icd_dir = root / 'usr/share/vulkan/icd.d'
    if not icd_dir.is_dir() or not list(icd_dir.glob('*.json')):
        errors.append('usr/share/vulkan/icd.d: no Vulkan ICD manifests found')

    for rel in FORBIDDEN_PATHS:
        path = root / rel
        if path.exists() or path.is_symlink():
            errors.append(f'{rel}: host-specific path must be removed from RootFS')

    for dirpath, _, filenames in os.walk(root):
        for name in filenames:
            full = Path(dirpath) / name
            st = full.lstat()
            if stat.S_ISREG(st.st_mode) and (st.st_mode & 0o6000):
                errors.append(f'{full.relative_to(root)}: setuid/setgid bit set')

    status_file = root / 'var/lib/dpkg/status'
    if status_file.is_file():
        pkg = ''
        for line in status_file.read_text(encoding='utf-8', errors='replace').splitlines():
            if line.startswith('Package: '):
                pkg = line.split(': ', 1)[1].strip()
            elif line.startswith('Section: '):
                section = line.split(': ', 1)[1].strip()
                if section.startswith(FORBIDDEN_SECTION_PREFIXES):
                    errors.append(f'non-free package installed in RootFS: {pkg} ({section})')

    return errors


def main() -> int:
    if len(sys.argv) != 2:
        print(f'usage: {sys.argv[0]} <rootfs-dir>', file=sys.stderr)
        return 2
    root = Path(sys.argv[1])
    errors = validate_rootfs(root)
    if errors:
        for err in errors:
            print(f'validate-rootfs: {err}', file=sys.stderr)
        return 1
    print(f'FEX RootFS: OK ({root})')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
