#!/bin/bash
# aurora-boot's upgrade from an image that had printing, Avahi, AppArmor and two timers
# off, against Debian's real packages and a running systemd.
#
#   tests/unit-upgrade-container.sh [postinst [preset directory]]
#
# AURORA_TEST_IMAGE names a prepared image that already has the packages, so
# runs don't download them again.
# Not part of scripts/test: it needs Docker. The container is not privileged,
# and the units that would reach the host's console or binfmt_misc are masked
# before its systemd starts.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
postinst=$(realpath "${1:-$root/packages/aurora-boot/debian/aurora-boot.postinst}")
presets=$(realpath "${2:-$root/packages/aurora-boot/preset}")
name=aurora-unit-upgrade-$$
trap 'docker rm -f "$name" >/dev/null 2>&1 || true' EXIT
docker run -d --name "$name" --cgroupns=private --security-opt writable-cgroups=true --tmpfs /run --tmpfs /tmp ${DOCKER_ARGS:-} \
  -v "$postinst:/aurora-boot.postinst:ro" -v "$presets:/preset:ro" "${AURORA_TEST_IMAGE:-debian:testing}" sh -c '
  [ -x /lib/systemd/systemd ] || { apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends systemd systemd-sysv dbus; } >/dev/null 2>&1
  for unit in systemd-binfmt.service proc-sys-fs-binfmt_misc.automount proc-sys-fs-binfmt_misc.mount \
    systemd-vconsole-setup.service keyboard-setup.service console-setup.service \
    systemd-udevd.service systemd-udev-trigger.service systemd-modules-load.service systemd-sysctl.service; do
    ln -sf /dev/null "/etc/systemd/system/$unit"; done
  rm -f /usr/sbin/policy-rc.d; mkdir -p /var/log/journal; exec /lib/systemd/systemd' >/dev/null
for _ in $(seq 100); do
  state=$(docker exec "$name" systemctl is-system-running 2>/dev/null || true)
  [[ $state == running || $state == degraded ]] && break; sleep 3
done
docker exec -i "$name" bash -s <<'IN'
set -u
export DEBIAN_FRONTEND=noninteractive
units="cups.socket cups.path cups.service cups-browsed.service avahi-daemon.socket avahi-daemon.service man-db.timer apparmor.service"
apt-get install -y -qq --no-install-recommends cups cups-browsed avahi-daemon man-db apparmor >/dev/null 2>&1 || { echo 'setup failed'; exit 2; }
# Docker keeps AppArmor's kernel interface away from the container, so nothing
# confines cupsd here.
mkdir -p /etc/systemd/system/ssh.service.d
touch /etc/systemd/system/ssh.service.d/10-aurora-host-keys.conf
failed=0
off() { systemctl stop cups-browsed.service cups.path cups.socket cups.service avahi-daemon.socket avahi-daemon.service man-db.timer 2>/dev/null; }
image() {                       # the state an image before .14 left
  rm -f /usr/sbin/policy-rc.d /etc/systemd/system-preset/*
  touch /etc/systemd/system/ssh.service.d/10-aurora-host-keys.conf
  systemctl unmask --quiet $units; systemctl disable --quiet $units 2>/dev/null; off
  systemctl reset-failed
  journalctl --quiet --rotate; journalctl --quiet --vacuum-time=1s >/dev/null 2>&1; sleep 2
  journalctl --quiet --rotate; journalctl --quiet --vacuum-time=1s >/dev/null 2>&1
  rm -f /usr/lib/systemd/system-preset/8?-aurora* /usr/lib/systemd/system-preset/99-aurora*
  cp /preset/*.preset /usr/lib/systemd/system-preset/
}
upgrade() { sh /aurora-boot.postinst configure "${1:-20261018.13}" >/tmp/log 2>&1 || { echo "postinst failed"; cat /tmp/log; failed=1; }; }
expect() {                      # what unit is-enabled is-active
  local e a; e=$(systemctl is-enabled "$2" 2>/dev/null); a=$(systemctl is-active "$2")
  if [[ $e == "$3" && ( $4 == any || $a == "$4" ) ]]; then echo "ok    $1: $2 $e, $a"
  else echo "FAIL  $1: $2 is $e, $a; expected $3, $4"; failed=1; fi
}

image; upgrade
for u in cups.socket cups.path cups-browsed.service avahi-daemon.socket avahi-daemon.service man-db.timer; do
  expect 'image had it off' $u enabled active; done
expect 'image had it off' cups.service enabled active

expect 'image had it off, on from the next start' apparmor.service enabled inactive

image; upgrade 20261018.16
expect 'from .16, AppArmor only' apparmor.service enabled any
expect 'from .16, AppArmor only' cups.service disabled inactive

image; systemctl mask --quiet apparmor.service; upgrade
expect 'masked' apparmor.service masked inactive

image; systemctl mask --quiet cups.service avahi-daemon.service; upgrade
expect 'masked' cups.service masked inactive
expect 'masked, same service' cups.socket disabled inactive
expect 'masked' avahi-daemon.service masked inactive
expect 'masked, needs both' cups-browsed.service disabled inactive
expect 'other service still restored' man-db.timer enabled active

image; systemctl enable --quiet --now cups.service avahi-daemon.service
systemctl disable --quiet cups.service cups.socket cups.path avahi-daemon.service avahi-daemon.socket 2>/dev/null; off; journalctl --sync; upgrade
expect 'needs CUPS and Avahi' cups-browsed.service disabled inactive
expect 'turned on, then off again' cups.service disabled inactive
expect 'turned on, then off again' cups.socket disabled inactive
expect 'turned on, then off again' avahi-daemon.service disabled inactive

image; systemctl enable --quiet cups.service; systemctl disable --quiet cups.path; upgrade
expect 'one unit on, one off' cups.path disabled inactive

image; mkdir -p /etc/systemd/system-preset
printf 'disable avahi-daemon.*\n' > /etc/systemd/system-preset/10-local.preset; upgrade
expect "administrator's preset" avahi-daemon.service disabled inactive
expect "administrator's preset, other service" cups.socket enabled active

image; rm /etc/systemd/system/ssh.service.d/10-aurora-host-keys.conf; upgrade
expect 'not installed from an image' cups.service disabled inactive
expect 'not installed from an image' apparmor.service disabled inactive

image; printf '#!/bin/sh\nexit 101\n' > /usr/sbin/policy-rc.d; chmod 755 /usr/sbin/policy-rc.d; upgrade
expect 'policy-rc.d denies starts' cups.service enabled inactive
expect 'policy-rc.d denies starts' avahi-daemon.service enabled inactive

image; upgrade; systemctl disable --quiet $units 2>/dev/null; off; upgrade 20261018.17
expect 'only once' cups.service disabled inactive
expect 'only once' apparmor.service disabled inactive
exit $failed
IN
