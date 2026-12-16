#!/usr/bin/sh
# dracut pre-trigger hook: runs after systemd-udevd starts and before
# systemd-udev-trigger coldplugs every device.
#
# Queue the Apple display subsystem, its DCPs, their device-link suppliers,
# the Type-C PHYs and the I2C controllers behind them ahead
# of the rest of the coldplug, so udev loads appledrm and the supplier
# drivers first, through the normal modalias rules (modprobe.d and
# rd.driver.blacklist= still apply), then the DRM cards that exist already
# (the boot framebuffer's simpledrm card), so Plymouth can start on it.
# Do not wait for any of them: the display processors take a second or
# more to start, the external ones included, and the root file system does
# not need them. Plymouth adds appledrm's card from its udev add event when
# the driver registers it.

aurora_early_kms() {
    local dev alias link

    set --
    for dev in /sys/bus/platform/devices/*; do
        [ -r "$dev/modalias" ] || continue
        read -r alias < "$dev/modalias" || continue
        case "$alias" in
            *Capple,*display-subsystem|*Capple,*display-subsystemC*|*Capple,*dcp|*Capple,*dcpC*|*Capple,*dcpext|*Capple,*dcpextC*) ;;
            # The external DCPs' Type-C/DP PHYs, display crossbars, I2C/SPMI
            # PD controllers, and USB4/Thunderbolt dock controllers (see
            # module-setup.sh). fedora-aurora's and alarm-aurora's patterns.
            *Capple,*atcphy*|*Capple,*-dp-phy|*Capple,*-dp-phyC*|*Capple,*-combo-phy|*Capple,*-combo-phyC*|*Capple,*-dptx-phy|*Capple,*-dptx-phyC*|*Capple,*-display-crossbar|*Capple,*-display-crossbarC*|*Capple,*-i2cC*|*Capple,i2c|*Capple,*spmi|*Capple,*spmiC*|*Capple,*-usb4-acio|*Capple,*-usb4-acioC*|*Capple,*-usb4-nhi|*Capple,*-usb4-nhiC*) ;;
            *) continue ;;
        esac
        set -- "$@" "$(readlink -f "$dev")"
        for link in "$dev"/supplier:*; do
            [ -e "$link/supplier" ] && set -- "$@" "$(readlink -f "$link/supplier")"
        done
    done
    [ $# -gt 0 ] || return 0

    udevadm trigger --action=add "$@"
    udevadm trigger --action=add --subsystem-match=spmi --subsystem-match=i2c --subsystem-match=typec --subsystem-match=thunderbolt
    udevadm trigger --action=add --subsystem-match=drm
}

aurora_early_kms
