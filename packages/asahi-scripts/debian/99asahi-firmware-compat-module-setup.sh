#!/bin/sh
# SPDX-License-Identifier: MIT
# LEGACY-ASAHI(2027-02-28): compatibility alias for owner dracut.conf files
# that still name asahi-firmware.
check() { return 255; }
depends() { echo aurora-firmware; }
