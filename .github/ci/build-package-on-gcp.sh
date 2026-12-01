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

# Mount only the upstream downloads that recipe.py verifies against pinned
# digests. The executable sbuild root lives in the disposable container.
cache="$disk/toolchains/debian-package/sources"
mkdir -p "$cache" cache/sources
test -w "$cache"

# The runner owns the checkout and cache as UID/GID 65536 in the container.
# Leave IDs 1–65535 available for the build user's nested sbuild namespace.
# Privileged mode within the rootless namespace permits its mounts and uidmap.
podman run --rm --pull=always --platform linux/arm64 --http-proxy=false \
  --privileged --userns=keep-id:uid=65536,gid=65536 --user 0:0 \
  -v "$PWD:/src" -v "$cache:/src/cache/sources" -w /src \
  docker.io/library/debian:testing bash -euo pipefail -c '
    apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
      ca-certificates debian-archive-keyring dpkg-dev git mmdebstrap patch python3 sbuild uidmap xz-utils >/dev/null
    groupadd --gid 65536 builder
    useradd --no-log-init -K UID_MAX=65536 -K GID_MAX=65536 -K SUB_UID_COUNT=0 -K SUB_GID_COUNT=0 \
      --create-home --uid 65536 --gid 65536 builder
    usermod --add-subuids 1-65535 --add-subgids 1-65535 builder
    runuser -u builder -- env AURORA_BUILD_JOBS=32 AURORA_BUILD_CHROOT=/home/builder/build-root.tar \
      scripts/build-package "$1"
  ' build "$package"
