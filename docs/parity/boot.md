# Boot chain, kernel and platform

| alarm-aurora | Debian source → binaries | Kind | Version |
| --- | --- | --- | --- |
| linux-aurora, linux-aurora-headers, aurora-userpages | linux-aurora → `linux-image-<release>`, `linux-headers-<release>`, linux-image-aurora, linux-headers-aurora, aurora-userpages | upstream (kernel-aurora pin) | 7.3.0-17 |
| aura | aura | upstream (aura pin) | 1.0.0~b21.3-1 |
| uboot-aurora | uboot-aurora | upstream (uboot-aurora pin) | 2026.07.aurora16-2 |
| update-aura | update-aura, asahi-scripts (transitional) | upstream (asahi-alarm tag 20261023) | 20261023-14 |
| aurora-boot | aurora-boot | native | 20261018.1 |
| aurora-firmware | aurora-firmware | native | 20261018.1 |
| aurora-firstboot, aurora-power-budget, aurora-gamemode, aurora-secboot, aurora-attestation-client, aurora-attestation-verifier | aurora-platform → the same six | upstream (`aurora-firstboot` pin) | 0.1.13-28 |
| aurora-keyring | aurora-archive-keyring | native | 2026.12.1 |
| aurora-upgrade, aurora-stub, apfuse | aurora-stub-tools | upstream (apfs 16766a1f plus aurora-installer 6b6126d4 as a component) | 0.1.0-4 |

## aurora-platform 0.1.13-28

The fourth patch carries [aurora-platform#197](https://github.com/aurora-silicon/aurora-platform/pull/197).
If the keyboard layout changes during an initrd rebuild, first boot checks
the layout again and rebuilds up to three times. That keeps the disk
password prompt in sync with the last layout chosen during setup.
The first-boot pin stays at `a4a7b2d39fff`.

On Debian testing, `dpkg-buildpackage -A` built all six packages on
emulated arm64. All 20 keyboard tests passed on the extracted first-boot
script. Revision 27 had seven failures in the same suite. A physical
first boot remains untested.

## aurora-platform 0.1.13-27

The first-boot pin at `a4a7b2d39fff` adds aurora-platform#227, the
backport of #226. When disk encryption resumes after a power cut, the
converter uses the C locale for the one cryptsetup command whose error
text it checks. This lets it recognize a repair request even on systems
with translated messages. Other errors still stop setup.

On Debian testing, `dpkg-buildpackage -A` built all six packages on
amd64 and emulated arm64. Eight mocked recovery and SEP tests passed on the
extracted scripts. Three of them failed on revision 26 with simulated
translated diagnostics. A physical first boot remains untested.

## Deviations from alarm-aurora, and why

- **Kernel packaging.** Debian's conventions instead of Arch's single in-place package: versioned `linux-image-<release>`/`linux-headers-<release>` with `linux-image-aurora`/`linux-headers-aurora` meta packages, so an upgrade installs the new kernel beside the running one (the Stage 2 updater's DT ABI guard is built for several kernels, as on Fedora). The release is that of the shared build, for example `7.3.0-aurora1`, and the same on every distribution; the package names in debian/control carry it. Image in `/boot/vmlinuz-<release>` (where update-grub looks), device trees in `/usr/lib/modules/<release>/dtb/apple` with `dtb-abi` (the layout the shared updater reads by default). aurora-silicon/linux compiles the kernel once (`kernel-dist.yml`); `debian/required-config` lists the options this distribution relies on. `linux-image-aurora` adds `security=apparmor`, because the shared kernel starts SELinux when nothing selects a module. Maintainer scripts run `/etc/kernel/{preinst,postinst,prerm,postrm}.d`, which drive dracut, update-grub, update-aura and aurora-secboot. Headers carry host tools, so they build only natively (`<!cross>`).
- **Stage 2 updater.** alarm-aurora's `bootchain.py` and shared tests, unchanged; `bootchain_debian.py` replaces `bootchain_arch.py` and only drops the `/boot/dtb` link and names `apt remove`. fedora-aurora's bootchain.py has moved on (Stage 2 signing in `apply()`, a T6050 device-tree node fix); the Arch-style `apply()` override is written against alarm-aurora's copy, so Debian follows alarm-aurora's and moves with it. Triggered by `/etc/kernel/postinst.d` and `postrm.d` (`zz-aurora-update-aura`, like Fedora's kernel-install plugin) and by a dpkg trigger on `/usr/lib/aurora-boot` (with legacy `/usr/lib/asahi-boot`, for aura and U-Boot updates). A refusal keeps Stage 2 and does not fail the apt transaction, as alarm-aurora's pacman hook does not. Like Fedora's wrapper, update-aura leaves Stage 2 to the image builder when there is no device tree.
- **Initrd.** dracut, so the initrd follows fedora-aurora's modules (update-aura's `91kernel-modules-aurora` and `99aurora-firmware`, `98aurora-peripherals`, `91aurora-usb4`, `91aurora-early-kms`, aurora-platform's `97aurora-root`), with alarm-aurora's module lists where they are newer (the T6040 USB2, T6050 DP and DPTX PHYs and the SPMI SN201202x PD controllers in early KMS, with fedora-aurora's coldplug patterns, and a `91aurora-display` module for alarm-aurora's display-chain hook). Packages that change initrd contents activate Debian dracut's `update-initramfs` trigger. dracut skips a module it cannot find without a word, so `build-image` fails an image whose initrd lacks one of early KMS's display-chain modules.
- **GRUB.** `grub-efi-arm64-bin` and `grub2-common` only: the full `grub-efi-arm64` package reinstalls GRUB on every update, which would replace aurora-platform's hardened core image. The console drop-in recognises Debian's default 5 s menu (no `GRUB_TIMEOUT_STYLE`).
- **Presets.** `80-aurora-image.preset` with Debian's ssh unit names, plus `99-aurora-default.preset` (`disable *`): Debian ships no catch-all, and the first boot's enable-only preset pass would otherwise enable every installed unit.
- **No per-machine keyring.** alarm-aurora's `aurora-alarm-keyring.service` initialises pacman's local master key; apt has no equivalent. `aurora-archive-keyring` ships Aurora's public key and the apt pin (priority 995 for origin "Aurora Silicon").
- **First boot.** The pinned aurora-platform (`a4a7b2d39fff`, which adds aurora-platform#161, #160 and #227 to `94ff350e9f63`) includes Debian image finalization, the initrd keymap check, per-install filesystem IDs, and `aurora-gpu-ready.service` to load the Apple GPU driver and wait for its DRM render node before the display manager starts. Revision 14 retires the old KDE image override so Plymouth can quit before Plasma Login. Revision 15 assigns the Root UUID with `btrfstune -M` on first boot and can resume an interrupted UUID change from an earlier initrd. Revision 16 rebuilds the initrd for the install IDs after the greeter starts, as a queued `aurora-initrd-ids.service`, instead of before it. Revision 17 adds `mktemp` and `rmdir` to the initrd, so an encryption interrupted by a power cut can resume. The packaged upgrade script retired the stock override in an isolated root. A physical Debian boot remains unverified.
- **aurora-secboot.** Debian's kernel packages run `/etc/kernel` hooks rather than kernel-install plugins, so the package adds a postinst.d/postrm.d hook calling the same `aurora-secboot hook`. A later initrd rebuild through `update-initramfs` alone does not rebuild the UKI; that needs a dracut hook and is open.
- **aura / kernel version constraints.** alarm-aurora's `Conflicts: aurora-fido<0.2.0-2` is dropped: no older Debian aurora-fido exists. `aurora-audio` and `avd-fw` are unversioned until their Debian versions settle.

## aurora-cec 0.1.13-5

The CEC recipe uses aurora-platform `3ef4cd0df170`, as the first-boot
recipe did at revision 17. On Debian testing amd64,
`dpkg-buildpackage -A` built the architecture-independent package and
all 23 simulated CEC tests passed. The command, two service units,
udev rule and documentation match the previous pin byte for byte.
The preset still enables only `aurora-cec-sleep.service`.

## aurora-platform 0.1.13-15 and aurora-cec 0.1.13-3

Both recipes use the same archive at `8f0cabe3247b`. On Debian testing amd64, `dpkg-buildpackage -A` built all five architecture-independent packages. The container prevented `scripts/build-package --cross` from creating its mount namespace. All seven Root UUID tests passed against the scripts extracted from `aurora-firstboot`, including recovery from interrupted `-M` and `-U` changes on Btrfs images. The HDMI-CEC files were unchanged and all 23 CEC tests passed.

## update-aura 20261023-14

Built both architecture-independent packages on Debian testing amd64. The dracut hooks discard a partial firmware extraction and skip the copy when the vendor tmpfs mount fails. Temporary-root tests cover both failures and a successful handoff. Boot validation is pending.

## Linux 7.3.0-17

On Debian testing amd64, the source package for `e5ad5200035c` built and unpacked with `dpkg-source`. The arm64 cross-build stopped before compilation because the container could not create the build root’s mount namespace. On an x86-64 host, arm64 `olddefconfig` and `debian/validate-config.py` passed with LLVM 23, Rust 1.99.0 and host bindgen. The kernel release remains `7.3.0-10-aurora`.

## Aura Stage 2 v1.0.0b21.2

On Debian testing amd64, the source package built and unpacked with Stage 2 at `f05476d78a58`. All three packaged Stage 1 files matched the published v1.0.0b21 hashes. The arm64 cross-build stopped before compilation because the container could not create the build root’s mount namespace.

## Aura Stage 2 v1.0.0b21.3

The Debian arm64 cross-build from the [v1.0.0b21.3 tag](https://github.com/aurora-silicon/aura/releases/tag/v1.0.0b21.3)
produced `aura_1.0.0~b21.3-1_arm64.deb`. Its ESP Stage 2 reports
`1.0.0b21.3-ga50b4a4c`. The point release comes from the Debian upstream
version so the updater can order it after b21.2 without Git history.
All three ordinary Stage 1 files match the published v1.0.0b21 checksums.
The cross-build does not qualify the package for hardware deployment.

If `update-aura` reports an already armed b21.2 trial, reboot once and check
`journalctl -b -u aurora-stage2-commit` for a successful commit. With b21.3
installed, run `sudo update-aura` again and reboot to try it. If the trial
fell back, keep the working boot image and check the journal before proceeding.

## Open

- The archive key is the production Aurora Debian Archive Signing Key (`EC1D8379B48ADD58D5C8A74E52BF31CC0019FCFE`, see `packages/aurora-archive-keyring/keys/README.md`).
- Hardware: nothing here has booted a Mac. The kernel and boot chain were built from source only.
