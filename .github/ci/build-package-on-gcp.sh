#!/usr/bin/env bash
set -euo pipefail

package=${1:?Debian source package required}
[[ $package == linux-aurora ]] || exit 2

disk=/var/lib/aurora-ci
mountpoint -q "$disk"
test "$(uname -m)" = aarch64
test "$(nproc)" = 32
test "$(podman info --format '{{.Host.Security.Rootless}}')" = true

# Source archives remain digest-verified. Keep compiler results in a separate
# kernel-only directory on the work disk and the sbuild root in the container.
cache="$disk/toolchains/debian-package/sources"
objects="$disk/toolchains/debian-kernel-ccache"
mkdir -p "$cache" "$objects" cache/sources
test -w "$cache"
# Only this job's partial downloads live here. Keep concurrent builds' partial
# files and the shared, verified archive cache intact on exit or cancellation.
part_dir=$(mktemp -d "$cache/.partial.XXXXXXXX")
trap 'rm -rf -- "$part_dir"' EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

# The runner owns the checkout and cache as UID/GID 65536 in the container.
# Leave IDs 1–65535 available for the build user's nested sbuild namespace.
# Privileged mode within the rootless namespace permits its mounts and uidmap.
podman run --rm --pull=always --platform linux/arm64 --http-proxy=false \
  --privileged --userns=keep-id:uid=65536,gid=65536 --user 0:0 \
  -e AURORA_SOURCE_DOWNLOAD_TMP="/src/cache/sources/${part_dir##*/}" \
  -v "$PWD:/src" -v "$cache:/src/cache/sources" -v "$objects:/var/cache/aurora-kernel" -w /src \
  docker.io/library/debian:testing bash -euo pipefail -c '
    apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
      ca-certificates ccache debian-archive-keyring dpkg-dev git mmdebstrap patch python3 sbuild uidmap xz-utils >/dev/null
    groupadd --gid 65536 builder
    useradd --no-log-init -K UID_MAX=65536 -K GID_MAX=65536 -K SUB_UID_COUNT=0 -K SUB_GID_COUNT=0 \
      --create-home --uid 65536 --gid 65536 builder
    usermod --add-subuids 1-65535 --add-subgids 1-65535 builder
    # Inner namespace root maps to outer UID/GID 1. It provisions private
    # writable directories for the actual sbuild user before compilation.
    install -d -m 0755 -o 1 -g 1 /var/cache/aurora-kernel /run/aurora-kernel-ccache
    install -D -m 0644 .github/ci/kernel.sbuildrc /home/builder/.config/sbuild/config.pl
    read -r toolchain _ < <(sha256sum images/base.json)
    export CCACHE_STATSLOG=/run/aurora-kernel-ccache/job/stats.log
    build_root=/home/builder/build-root.tar
    trap '\''rm -f -- "$build_root.part"'\'' EXIT
    status=0
    runuser -u builder -- env AURORA_BUILD_JOBS=32 AURORA_BUILD_CHROOT="$build_root" \
      AURORA_KERNEL_TOOLCHAIN="$toolchain" scripts/build-package "$1" || status=$?
    if [[ -s $CCACHE_STATSLOG ]]; then
      ccache --show-log-stats --verbose
    fi
    (( status == 0 )) || exit "$status"
    # A successful kernel compile must have submitted cacheable compiler calls.
    grep -Eq "^(cache_miss|direct_cache_hit|preprocessed_cache_hit)$" "$CCACHE_STATSLOG"
  ' build "$package"
