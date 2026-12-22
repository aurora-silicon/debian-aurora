#!/bin/sh
# SPDX-License-Identifier: MIT

# called by dracut
check() {
    # LEGACY-ASAHI(2027-02-28): aura before the rename writes only asahi,efi-system-partition.
    if [ -n "$hostonly" ] &&
        [ ! -e /proc/device-tree/chosen/aurora,efi-system-partition ] &&
        [ ! -e /proc/device-tree/chosen/asahi,efi-system-partition ]; then
        return 255
    fi
    return 0
}

# called by dracut
depends() {
    echo fs-lib
    return 0
}

# called by dracut
installkernel() {
    instmods apple-mailbox nvme-apple vfat
}

# called by dracut
install() {
    inst_dir "/lib/firmware"
    ln_r "/vendorfw" "/lib/firmware/vendor"
    aurorafwdir="/usr/share/aurora-vendor-firmware"
    inst_dir "$aurorafwdir"
    $DRACUT_CP -R -L -t "${initdir}/${aurorafwdir}" "${dracutsysrootdir}${aurorafwdir}"/*
    inst_multiple cp cpio cut dirname grep head mkdir modprobe mount rm sed seq sleep tr umount
    inst_hook pre-udev 10 "${moddir}/load-aurora-firmware.sh"
    inst_hook cleanup 99 "${moddir}/install-aurora-firmware.sh"
}
