#!/bin/bash
# SPDX-License-Identifier: MIT
# Aurora's Stage 2 updater for Debian. The logic is the shared bootchain.py;
# bootchain_debian.py gives it Debian's paths. The kernel hooks in
# /etc/kernel/postinst.d and postrm.d, and the update-aura dpkg trigger for
# aura and U-Boot updates, run it once the installed kernels are final.
set -euo pipefail
# Debian non-login sudo/su can omit sbin from PATH; append so blockdev is found
# without shadowing earlier PATH entries.
case ":${PATH:-}:" in
    *:/usr/sbin:*) ;;
    *) PATH="${PATH:+${PATH}:}/usr/sbin" ;;
esac
case ":${PATH:-}:" in
    *:/sbin:*) ;;
    *) PATH="${PATH:+${PATH}:}/sbin" ;;
esac
export PATH
# Keep legacy path overrides, including while a package upgrade is in progress.
legacy=/etc/default/update-m1n1
[[ -f $legacy ]] || legacy=/etc/default/update-aura.legacy
if [[ -f $legacy ]]; then
    # shellcheck disable=SC1090
    source "$legacy"
    if [[ -n ${M1N1_UPDATE_DISABLED:-} ]]; then
        echo "update-aura: ignoring obsolete M1N1_UPDATE_DISABLED in $legacy; use AURA_UPDATE_DISABLED in /etc/default/update-aura" >&2
    fi
fi
# shellcheck disable=SC1091
[[ ! -f /etc/default/update-aura ]] || source /etc/default/update-aura
if [[ -n ${AURA_UPDATE_DISABLED+x} ]]; then
    [[ -z $AURA_UPDATE_DISABLED ]] || exit 0
fi

if [[ -n ${AURA:-} ]]; then
    M1N1=$AURA
elif [[ -z ${M1N1:-} ]]; then
    if [[ -n ${SOURCE:-} ]]; then
        if [[ -f $SOURCE/aura.bin && -s $SOURCE/aura.bin ]]; then
            M1N1=$SOURCE/aura.bin
        else
            M1N1=$SOURCE/m1n1.bin
        fi
    elif [[ -f /usr/lib/aurora-boot/aura.bin && -s /usr/lib/aurora-boot/aura.bin ]]; then
        M1N1=/usr/lib/aurora-boot/aura.bin
    else
        # LEGACY-ASAHI(2027-02-28): aura packages before /usr/lib/aurora-boot install here.
        M1N1=/usr/lib/asahi-boot/m1n1.bin
    fi
fi
if [[ -z ${U_BOOT:-} ]]; then
    if [[ -n ${SOURCE:-} ]]; then
        U_BOOT=$SOURCE/u-boot-nodtb.bin
    elif [[ -f /usr/lib/aurora-boot/u-boot-nodtb.bin && -s /usr/lib/aurora-boot/u-boot-nodtb.bin ]]; then
        U_BOOT=/usr/lib/aurora-boot/u-boot-nodtb.bin
    else
        # LEGACY-ASAHI(2027-02-28): uboot-aurora before /usr/lib/aurora-boot installs here.
        U_BOOT=/usr/lib/asahi-boot/u-boot-nodtb.bin
    fi
fi
export M1N1 U_BOOT
if [[ -z ${CONFIG:-} ]]; then
    if [[ -f /etc/aura.conf ]]; then
        CONFIG=/etc/aura.conf
    else
        # LEGACY-ASAHI(2027-02-28): owner Stage 2 config before /etc/aura.conf.
        CONFIG=/etc/m1n1.conf
    fi
fi
export CONFIG
# Unset means the newest installed kernel's own dtb directory.
[[ -z ${DTBS+x} ]] || export DTBS
export AURORA_DEVICE_TREE_COMPATIBLE=${AURORA_DEVICE_TREE_COMPATIBLE:-/proc/device-tree/compatible}
export AURORA_MONITOR_FREE_MARKER=${AURORA_MONITOR_FREE_MARKER:-/usr/share/aura/monitor-free}
: "${AURORA_BOOTCHAIN:=/usr/libexec/aurora/bootchain_debian.py}"
allow_downgrade=false
if [[ ${1:-} == --allow-downgrade ]]; then
    allow_downgrade=true
    shift
fi
mode=${1:-}
export AURORA_KERNEL_ACTION=refresh AURORA_KERNEL_VERSION=
case $mode in
    --wait-probe)
        ! $allow_downgrade && [[ $# -le 1 ]] || { echo "unknown update-aura option" >&2; exit 2; }
        # Wait outside the updater locks and ESP mount so aurora-stage2-guard can intervene.
        exec python3 "$AURORA_BOOTCHAIN" --wait-probe
        ;;
    --commit|--guard|--retry)
        ! $allow_downgrade || [[ $mode == --retry ]] || { echo "unknown update-aura option" >&2; exit 2; }
        [[ $# -le 1 ]] || { echo "unknown update-aura option" >&2; exit 2; }
        export TARGET=${TARGET:-}
        ;;
    *)
        [[ $# -le 1 && ( -z $mode || $mode != --* ) ]] || { echo "unknown update-aura option" >&2; exit 2; }
        export TARGET=${TARGET:-$mode}
        ;;
esac

# One lock covers discovery, mounting, staging and the rename, for the kernel
# hooks, the dpkg trigger, the boot-time commit and the guard alike.
mkdir -p /run/lock
exec 9>/run/lock/update-aura.lock
flock -x 9
# LEGACY-ASAHI(2027-02-28): also hold the old lock in fixed order so an
# in-flight pre-upgrade updater holding update-m1n1.lock cannot overlap.
exec 8>/run/lock/update-m1n1.lock
flock -x 8
mounted=false
cleanup() {
    if $mounted; then umount /run/.system-efi; fi
}
trap cleanup EXIT

# Preflight before mounting the ESP. The apply pass checks again under the lock.
if [[ $mode != --commit && $mode != --guard && $mode != --retry ]]; then
    python3 "$AURORA_BOOTCHAIN" --check || exit 1
fi
# An image build has no device tree and no ESP: the check above validated
# every board, and the image builder writes Stage 2 itself.
if [[ -z $TARGET && $mode != --commit && $mode != --guard && $mode != --retry && ! -e $AURORA_DEVICE_TREE_COMPATIBLE ]]; then
    echo "update-aura: no device tree; Stage 2 is left to the image builder" >&2
    exit 0
fi
if [[ -z $TARGET ]]; then
    if [[ -f /usr/share/aurora-vendor-firmware/functions.sh ]]; then
        # shellcheck disable=SC1091
        source /usr/share/aurora-vendor-firmware/functions.sh
    else
        # LEGACY-ASAHI(2027-02-28): vendor firmware helper path before rename.
        # shellcheck disable=SC1091
        source /usr/share/asahi-scripts/functions.sh
    fi
    # functions.sh is POSIX sh; its ESP lookup pipes a file that may be absent.
    set +o pipefail
    mount_sys_esp /run/.system-efi
    set -o pipefail
    mounted=true
    export TARGET=/run/.system-efi/m1n1/boot.bin
fi
# The trial needs the real ESP mount; a plain write (an image build) does not.
ESP_ROOT=$(findmnt -nro TARGET --target "$(dirname "$TARGET")" 2>/dev/null || true)
ESP_DEVICE='' ESP_FSTYPE=''
if [[ -n $ESP_ROOT ]]; then
    ESP_DEVICE=$(findmnt -nro SOURCE --target "$ESP_ROOT" 2>/dev/null || true)
    ESP_FSTYPE=$(findmnt -nro FSTYPE --target "$ESP_ROOT" 2>/dev/null || true)
fi
export ESP_ROOT ESP_DEVICE ESP_FSTYPE
args=()
if $allow_downgrade; then args+=(--allow-downgrade); fi
[[ $mode != --commit && $mode != --guard && $mode != --retry ]] || args+=("$mode")
python3 "$AURORA_BOOTCHAIN" "${args[@]}"
