#!/usr/bin/env bash
set -euo pipefail

package=${1:?Debian source package required}
case "$package" in
  linux-aurora|mesa|aura) ;;
  *) exit 2 ;;
esac

disk=/var/lib/aurora-ci
mountpoint -q "$disk"
test "$(uname -m)" = aarch64
test "$(nproc)" = 32
test "$(podman info --format '{{.Host.Security.Rootless}}')" = true

# Sources in this cache are checked against sources.json. build-package locks
# the chroot cache and keys it by the Debian snapshot and build architecture.
cache="$disk/toolchains/debian-package"
mkdir -p "$cache" cache
test -w "$cache"

# The runner owns the checkout and cache as UID/GID 65536 in the container.
# Leave IDs 1–65535 available for the build user's nested sbuild namespace.
# Privileged mode within the rootless namespace permits its mounts and uidmap.
podman run --rm --pull=always --platform linux/arm64 --http-proxy=false \
  --privileged --userns=keep-id:uid=65536,gid=65536 --user 0:0 \
  -v "$PWD:/src" -v "$cache:/src/cache" -w /src \
  docker.io/library/debian:testing bash -euo pipefail -c '
    apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
      ca-certificates debian-archive-keyring dpkg-dev git mmdebstrap patch python3 sbuild uidmap xz-utils >/dev/null
    useradd --no-log-init -K UID_MAX=65536 -K SUB_UID_COUNT=0 -K SUB_GID_COUNT=0 \
      --create-home --uid 65536 builder
    usermod --add-subuids 1-65535 --add-subgids 1-65535 builder
    runuser -u builder -- env AURORA_BUILD_JOBS=32 scripts/build-package "$1"
  ' build "$package"
