#!/bin/bash
# Build the Debian x86-64 + i386 EROFS FEX RootFS image outside sbuild.
#
#   build-rootfs.sh <images/base.json> <output-dir>
#
# Produces <output-dir>/default.erofs, <output-dir>/packages.manifest, and
# <output-dir>/rootfs.sha256 from Debian's pinned snapshot (main component only).
set -euo pipefail

fail() { echo "build-rootfs: $*" >&2; exit 1; }

(( $# == 2 )) || fail "usage: $0 <images/base.json> <output-dir>"
base_json=$1
out_dir=$2
debian_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)

[[ -f $base_json ]] || fail "base.json not found: $base_json"
[[ $(dpkg --print-architecture) == amd64 ]] || fail "must run on an amd64 build host"
for tool in mmdebstrap mkfs.erofs fsck.erofs dpkg-query python3 tar sha256sum; do
  command -v "$tool" >/dev/null 2>&1 || fail "missing required tool: $tool"
done

read -r suite mirror keyring < <(python3 -c '
import json, sys
base = json.load(open(sys.argv[1]))
print(base["suite"], base["mirror"], base["keyring"])' "$base_json")

mapfile -t pkgs < <(grep -Ev '^[[:space:]]*(#|$)' "$debian_dir/packages.txt")
(( ${#pkgs[@]} > 0 )) || fail "packages.txt is empty"
include=$(IFS=,; echo "${pkgs[*]}")

work=$(mktemp -d "${TMPDIR:-/tmp}/fex-rootfs-build.XXXXXX")
cleanup() {
  if [[ -d $work ]]; then
    chmod -R u+w "$work" 2>/dev/null || true
    rm -rf "$work"
  fi
}
trap cleanup EXIT

rootfs_tar=$work/rootfs.tar
manifest=$work/packages.manifest
tree=$work/tree
mkdir -p "$tree" "$out_dir"

# Strictly Debian main only (no contrib, non-free, or non-free-firmware).
source_line="deb [arch=amd64,i386 signed-by=$keyring] $mirror $suite main"

mmdebstrap --mode=unshare --variant=essential --format=tar \
  --architectures=amd64,i386 \
  --aptopt='Acquire::Check-Valid-Until "false"' \
  --aptopt='Acquire::Retries "5"' \
  --aptopt='APT::Install-Recommends "false"' \
  --dpkgopt='path-exclude=/usr/share/man/*' \
  --dpkgopt='path-exclude=/usr/share/info/*' \
  --dpkgopt='path-exclude=/usr/share/lintian/*' \
  --dpkgopt='path-exclude=/usr/share/locale/*' \
  --dpkgopt='path-exclude=/usr/share/doc/*' \
  --dpkgopt='path-include=/usr/share/doc/*/copyright' \
  --include="$include" \
  --customize-hook="copy-in $debian_dir/graphics_provider.json /" \
  --customize-hook='chmod 0644 "$1/graphics_provider.json" && chroot "$1" /usr/sbin/ldconfig' \
  "$suite" "$rootfs_tar" "$source_line"

tar --no-same-owner --exclude='./dev/*' --exclude='./proc/*' --exclude='./sys/*' \
  -xf "$rootfs_tar" -C "$tree"
rm -f "$rootfs_tar"

dpkg-query --admindir="$tree/var/lib/dpkg" -W \
  -f='${Package}:${Architecture}\t${Version}\t${Section}\n' | LC_ALL=C sort > "$manifest"

# Scrub host-specific files and mountpoints on the unmounted extracted tree so
# FEX overlays the host's copy cleanly (matching FEX-Emu/RootFS break semantics).
for path in \
  etc/hosts etc/resolv.conf etc/hostname etc/fstab etc/mtab \
  etc/machine-id var/lib/dbus/machine-id \
  etc/passwd etc/passwd- etc/group etc/group- \
  etc/shadow etc/shadow- etc/gshadow etc/gshadow- \
  etc/subuid etc/subgid etc/localtime etc/timezone \
  boot dev home media mnt proc root run srv sys tmp \
  var/tmp var/run var/lock var/cache/apt var/lib/apt/lists; do
  rm -rf "${tree:?}/${path:?}"
done
rmdir "$tree/opt" 2>/dev/null || true

# Strip setuid/setgid bits inside the guest filesystem.
find "$tree" -type f -perm /6000 -exec chmod u-s,g-s {} +

python3 "$debian_dir/validate-rootfs.py" "$tree"

erofs_args=(-x-1 -zlz4hc,12 --all-root)
if [[ -n ${SOURCE_DATE_EPOCH:-} ]]; then
  erofs_args+=(-T "$SOURCE_DATE_EPOCH")
fi
mkfs.erofs "${erofs_args[@]}" "$out_dir/default.erofs" "$tree"
fsck.erofs "$out_dir/default.erofs"

install -m 0644 "$manifest" "$out_dir/packages.manifest"
(cd "$out_dir" && sha256sum default.erofs packages.manifest > rootfs.sha256)
