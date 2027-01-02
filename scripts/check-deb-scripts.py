#!/usr/bin/env python3
"""Refuse .deb packages whose maintainer scripts stop or restart a display
manager, login service, D-Bus, or user session manager during package upgrades.

Stopping a display manager (such as plasmalogin.service, gdm.service, sddm.service)
in preinst/postinst terminates the active desktop session and causes
user@.service to SIGKILL dpkg mid-transaction (aurora-silicon/linux#8092).

Usage:
    scripts/check-deb-scripts.py path/to/pkg.deb [more.deb ...]
    scripts/check-deb-scripts.py out/built/
"""

from __future__ import annotations

import io
import lzma
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile

PROTECTED_UNITS = (
    "plasmalogin.service",
    "sddm.service",
    "gdm.service",
    "gdm3.service",
    "lightdm.service",
    "display-manager.service",
    "greetd.service",
    "ly.service",
    "systemd-logind.service",
    "dbus.service",
    "dbus-broker.service",
    "dbus",
    "user@.service",
)

STOP_OR_RESTART = re.compile(
    r"""
    (?:deb-systemd-invoke|systemctl)\b
    [^#\n;|&]*?
    ((?:\b(?:stop|restart|try-restart|reload-or-restart)|\$_dh_action)\b)
    ([^#\n;|&]*)
    """,
    re.VERBOSE,
)

# SysV helpers take the service name before the action.
SERVICE_THEN_ACTION = re.compile(
    r"""(?:^|[\s;&|])(?:(?:/usr)?/sbin/)?(?:invoke-rc\.d|service)\s+"""
    r"""(?:--[\w-]+\s+)*['"]?([A-Za-z0-9@._-]+)['"]?\s+"""
    r"""['"]?(stop|restart|try-restart|reload-or-restart|\$_dh_action)['"]?(?=$|[\s;&|<>])"""
)

# Match unit token (quoted or unquoted, with or without .service suffix).
UNIT_TOKEN = re.compile(r"['\"]?([A-Za-z0-9@._-]+)['\"]?")


def _extract_control_scripts(deb: Path) -> dict[str, str]:
    """Return {script_name: text} for preinst/postinst/prerm/postrm inside deb."""
    if shutil.which("dpkg-deb"):
        tar_bytes = subprocess.check_output(["dpkg-deb", "--ctrl-tarfile", str(deb)])
        tf = tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:")
    else:
        listing = subprocess.check_output(["ar", "t", str(deb)], text=True).splitlines()
        ctar_name = next((n for n in listing if n.startswith("control.tar")), None)
        if not ctar_name:
            return {}
        raw = subprocess.check_output(["ar", "p", str(deb), ctar_name])
        if ctar_name.endswith(".zst"):
            tar_bytes = subprocess.check_output(["zstd", "-dcq"], input=raw)
            tf = tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:")
        elif ctar_name.endswith(".xz"):
            tar_bytes = lzma.decompress(raw)
            tf = tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:")
        else:
            tf = tarfile.open(fileobj=io.BytesIO(raw), mode="r:*")

    scripts: dict[str, str] = {}
    with tf:
        for member in tf.getmembers():
            base = member.name.lstrip("./")
            if base in ("preinst", "postinst", "prerm", "postrm") and member.isfile():
                fh = tf.extractfile(member)
                if fh is not None:
                    scripts[base] = fh.read().decode("utf-8", errors="replace")
    return scripts


def _is_remove_only_block(lines: list[str], idx: int) -> bool:
    """True if line idx in prerm/postrm sits directly inside a remove/purge-only guard."""
    for back in range(idx - 1, max(-1, idx - 6), -1):
        line = lines[back].strip()
        if not line or line.startswith("#"):
            continue
        if re.search(r'\[\s*"\$1"\s*=\s*"?(remove|purge)"?\s*\]', line) and "upgrade" not in line:
            return True
        if re.match(r"^(remove|purge)\)\s*$", line):
            return True
        if line in ("fi", "esac", ";;"):
            return False
    return False


def check_script_text(script_name: str, text: str) -> list[str]:
    """Check one maintainer script and return any violations."""
    violations: list[str] = []
    if script_name not in ("preinst", "postinst", "prerm"):
        return violations
    protected = set(PROTECTED_UNITS)
    protected_no_suffix = {u.removesuffix(".service") for u in protected}
    lines = text.splitlines()
    for idx, raw_line in enumerate(lines):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if script_name == "prerm" and _is_remove_only_block(lines, idx):
            continue
        actions = [(unit_match[2], unit_match[1]) for unit_match in SERVICE_THEN_ACTION.finditer(stripped)]
        actions.extend(match.groups() for match in STOP_OR_RESTART.finditer(stripped))
        for action, rest in actions:
            for tok in UNIT_TOKEN.findall(rest):
                if tok.startswith("-"):
                    continue
                if tok in protected or f"{tok}.service" in protected or (
                    tok in protected_no_suffix and tok != "dbus"
                ):
                    violations.append(
                        f"{script_name}:{idx + 1}: {action} on protected session/DM unit {tok!r}: {stripped}"
                    )
    return violations


def check_deb(deb: Path) -> list[str]:
    scripts = _extract_control_scripts(deb)
    out: list[str] = []
    for name, text in sorted(scripts.items()):
        for msg in check_script_text(name, text):
            out.append(f"{deb.name}: {msg}")
    return out


def collect_debs(paths: list[Path]) -> list[Path]:
    debs: list[Path] = []
    for p in paths:
        if p.is_dir():
            debs.extend(sorted(p.rglob("*.deb")))
        elif p.suffix == ".deb":
            debs.append(p)
    return [d for d in debs if "-dbgsym_" not in d.name and not d.name.endswith("-dbgsym.deb")]


def main(argv: list[str] | None = None) -> int:
    args = [Path(a) for a in (argv if argv is not None else sys.argv[1:])]
    if not args:
        print("usage: check-deb-scripts.py <deb-or-dir> [...]", file=sys.stderr)
        return 2
    debs = collect_debs(args)
    all_violations: list[str] = []
    for deb in debs:
        all_violations.extend(check_deb(deb))
    if all_violations:
        print(
            "check-deb-scripts: refusing package(s) that stop/restart a login manager or session service on upgrade:",
            file=sys.stderr,
        )
        for v in all_violations:
            print(f"  {v}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
