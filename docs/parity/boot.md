# Boot chain, kernel and platform

| alarm-aurora | Debian source → binaries | Kind | Version |
| --- | --- | --- | --- |
| linux-aurora, linux-aurora-headers, aurora-userpages | linux-aurora → linux-image-7.3.0-10-aurora, linux-headers-7.3.0-10-aurora, linux-image-aurora, linux-headers-aurora, aurora-userpages | upstream (kernel-aurora pin) | 7.3.0-17 |
| aura | aura | upstream (aura pin) | 1.0.0~b21.3-1 |
| uboot-aurora | uboot-aurora | upstream (uboot-aurora pin) | 2026.07.aurora16-1 |
| update-aura | update-aura, asahi-scripts (transitional) | upstream (asahi-alarm tag 20261023) | 20261023-18 |
| aurora-boot | aurora-boot | native | 20261018.1 |
| aurora-firmware | aurora-firmware | native | 20261018.1 |
| aurora-firstboot, aurora-power-budget, aurora-gamemode, aurora-secboot | aurora-platform → the same four | upstream (aurora-firstboot pin) | 0.1.13-16 |
| aurora-keyring | aurora-archive-keyring | native | 2026.12.1 |
| aurora-upgrade, aurora-stub, apfuse | aurora-stub-tools | upstream (apfs 16766a1f plus aurora-installer 6b6126d4 as a component) | 0.1.0-4 |

## Deviations from alarm-aurora, and why

- **Kernel packaging.** Debian's conventions instead of Arch's single in-place package: versioned `linux-image-<release>`/`linux-headers-<release>` with `linux-image-aurora`/`linux-headers-aurora` meta packages, so an upgrade installs the new kernel beside the running one (the Stage 2 updater's DT ABI guard is built for several kernels, as on Fedora). The release is `7.3.0-10-aurora` (`ABINUM` in debian/rules and the package names in debian/control must agree) instead of Arch's `-ARCH` suffix, which only Arch's DTB discovery needed. Image in `/boot/vmlinuz-<release>` (where update-grub looks), device trees in `/usr/lib/modules/<release>/dtb/apple` with `dtb-abi` (the layout the shared updater reads by default). The base configuration comes from the matching ALARM kernel. Debian resolves it with clang-23, Rust 1.99.0 and the kernel's private bindgen, then checks CTXR, Rust and the required desktop options. Maintainer scripts run `/etc/kernel/{preinst,postinst,prerm,postrm}.d`, which drive dracut, update-grub, update-aura and aurora-secboot. Headers carry host tools, so they build only natively (`<!cross>`).
- **Stage 2 updater.** Debian uses the shared updater from fedora-aurora `8159c8d9` with the retry check and tests from `106ff6b3` and the U-Boot version check from Debian `c268747`. The Debian adapter keeps the kernel package layout, omits the `/boot/dtb` link and names `apt remove`. Triggered by `/etc/kernel/postinst.d` and `postrm.d` (`zz-aurora-update-aura`, like Fedora's kernel-install plugin) and by a dpkg trigger on `/usr/lib/aurora-boot` (with legacy `/usr/lib/asahi-boot`, for aura and U-Boot updates). A refusal keeps Stage 2 and does not fail the apt transaction, as alarm-aurora's pacman hook does not. Like Fedora's wrapper, update-aura leaves Stage 2 to the image builder when there is no device tree.
- **Initrd.** dracut, so the initrd follows fedora-aurora's modules (update-aura's `91kernel-modules-aurora` and `99aurora-firmware`, `98aurora-peripherals`, `91aurora-usb4`, `91aurora-early-kms`, aurora-platform's `97aurora-root`), with alarm-aurora's module lists where they are newer (the T6040 USB2, T6050 DP and DPTX PHYs and the SPMI SN201202x PD controllers in early KMS, with fedora-aurora's coldplug patterns, and a `91aurora-display` module for alarm-aurora's display-chain hook). Packages that change initrd contents activate Debian dracut's `update-initramfs` trigger. dracut skips a module it cannot find without a word, so `build-image` fails an image whose initrd lacks one of early KMS's display-chain modules.
- **GRUB.** `grub-efi-arm64-bin` and `grub2-common` only: the full `grub-efi-arm64` package reinstalls GRUB on every update, which would replace aurora-platform's hardened core image. The console drop-in recognises Debian's default 5 s menu (no `GRUB_TIMEOUT_STYLE`).
- **Presets.** `80-aurora-image.preset` with Debian's ssh unit names, plus `99-aurora-default.preset` (`disable *`): Debian ships no catch-all, and the first boot's enable-only preset pass would otherwise enable every installed unit.
- **No per-machine keyring.** alarm-aurora's `aurora-alarm-keyring.service` initialises pacman's local master key; apt has no equivalent. `aurora-archive-keyring` ships Aurora's public key and the apt pin (priority 995 for origin "Aurora Silicon").
- **First boot.** The pinned aurora-platform (`661f308941e2`) includes Debian image finalization, the initrd keymap check, per-install filesystem IDs, and `aurora-gpu-ready.service` to load the Apple GPU driver and wait for its DRM render node before the display manager starts. Revision 14 retires the old KDE image override so Plymouth can quit before Plasma Login. Revision 15 assigns the Root UUID with `btrfstune -M` on first boot and can resume an interrupted UUID change from an earlier initrd. Revision 16 rebuilds the initrd for the install IDs after the greeter starts, as a queued `aurora-initrd-ids.service`, instead of before it. The packaged upgrade script retired the stock override in an isolated root. A physical Debian boot remains unverified.
- **aurora-secboot.** Debian's kernel packages run `/etc/kernel` hooks rather than kernel-install plugins, so the package adds a postinst.d/postrm.d hook calling the same `aurora-secboot hook`. A later initrd rebuild through `update-initramfs` alone does not rebuild the UKI; that needs a dracut hook and is open.
- **aura / kernel version constraints.** alarm-aurora's `Conflicts: aurora-fido<0.2.0-2` is dropped: no older Debian aurora-fido exists. `aurora-audio` and `avd-fw` are unversioned until their Debian versions settle.

## aurora-cec 0.1.13-5

The CEC recipe uses aurora-platform `3ef4cd0df170`. The first-boot
recipe stays at `661f308941e2`. On Debian testing amd64,
`dpkg-buildpackage -A` built the architecture-independent package and
all 23 simulated CEC tests passed. The command, two service units,
udev rule and documentation match the previous pin byte for byte.
The preset still enables only `aurora-cec-sleep.service`.

## aurora-platform 0.1.13-15 and aurora-cec 0.1.13-3

Both recipes use the same archive at `8f0cabe3247b`. On Debian testing amd64, `dpkg-buildpackage -A` built all five architecture-independent packages. The container prevented `scripts/build-package --cross` from creating its mount namespace. All seven Root UUID tests passed against the scripts extracted from `aurora-firstboot`, including recovery from interrupted `-M` and `-U` changes on Btrfs images. The HDMI-CEC files were unchanged and all 23 CEC tests passed.

## update-aura 20261023-18

The updater keeps the U-Boot version check from 20261023-16 and the kernel selection from 20261023-15. It puts the Aurora kernel first even when a newer Asahi kernel is installed for recovery. Before writing Stage 2 directly or arming a trial, including a retry, the updater checks the SEP identity mirror. A running kernel with an explicit identity override and no SEP identity diagnostics cannot confirm the mirror. The updater then leaves the boot files alone. The package excludes installed versions of aurora-sep older than 1.29. This does not install a missing helper.

On Debian testing amd64, the container could not create the mount namespace for the cross-build. `dpkg-buildpackage -A` built update-aura and the transitional asahi-scripts package. All 314 bootchain tests passed against the extracted modules, including the real U-Boot fixtures. A packaged reboot on hardware remains pending.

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
