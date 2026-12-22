#!/bin/sh
# SPDX-License-Identifier: MIT

type getarg > /dev/null 2>&1 || . /lib/dracut-lib.sh

if [ -e /vendorfw ]; then
    info ":: Aurora: Vendor firmware was loaded by the bootloader"
    return 0
fi

# LEGACY-ASAHI(2027-02-28): aura before the rename writes only asahi,efi-system-partition.
if [ ! -e /proc/device-tree/chosen/aurora,efi-system-partition ] &&
    [ ! -e /proc/device-tree/chosen/asahi,efi-system-partition ]; then
    info ":: Aurora: Missing aurora,efi-system-partition variable, firmware will not be loaded!"
    return 0
fi

info ":: Aurora: Triggering early load of NVMe modules..."
modprobe apple-mailbox
modprobe nvme-apple

for i in $(seq 0 50); do
    [ -e /sys/bus/platform/drivers/nvme-apple/*.nvme/nvme/nvme*/nvme*n1/ ] && break
    sleep 0.1
done

if [ ! -e /sys/bus/platform/drivers/nvme-apple/*.nvme/nvme/nvme*/nvme*n1/ ]; then
    warn ":: Aurora: Timed out waiting for NVMe device"
    return 1
fi

# If the above exists, hopefully the /dev device exists and this will work
info ":: Aurora: Unpacking vendor firmware into initramfs..."

VENDORFW="/run/.system-efi/vendorfw/"

(
    . /usr/share/aurora-vendor-firmware/functions.sh
    mount_sys_esp /run/.system-efi
)

if [ ! -e "$VENDORFW/firmware.cpio" ]; then
    warn ":: Aurora: Vendor firmware not found in ESP."
    umount /run/.system-efi
    return 1
fi

if ! ( cd / && cpio --quiet -i < "$VENDORFW/firmware.cpio" ); then
    # The manifest can precede a failed entry. Neither the next pre-udev
    # hook nor the cleanup hook should see an incomplete firmware tree.
    warn ":: Aurora: Vendor firmware extraction failed"
    rm -rf /vendorfw
    umount /run/.system-efi
    return 1
fi
info ":: Aurora: Vendor firmware unpacked successfully"
umount /run/.system-efi
