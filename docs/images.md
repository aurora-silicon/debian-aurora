# Images

```sh
scripts/build-image PROFILE REPOSITORY [CHANNEL [EDGE_SNAPSHOT]]
```

`PROFILE` is `debian-kde`, `debian-gnome` or `debian-minimal`. `REPOSITORY` is the signed Aurora package repository the image installs from. Testing and Stable accept a URL or a local repository directory. Edge takes the extracted signed repository directory and its `edge-YYYYMMDD.N` tag. The build serves local repositories on loopback for apt. `CHANNEL` selects the installed system's Aurora feed. In CI, `images.yml` runs the build in a privileged native arm64 container after verifying the selected package release.

## Edge releases

Dispatch **Debian Aurora packages** on `main` with `channel=edge`, the full Linux and Mesa revisions used by the package recipes, and the successful Linux Edge publication's run ID and attempt. The workflow checks the Linux publication, verifies the Mesa pin against `aurora-wip`, builds and verifies the Debian package attestations, and signs the `aurora-edge` suite. The signed APT Release authenticates `edge-sources.json`, which records the source trees and package digests. The `edge-YYYYMMDD.N` release holds the attested `debian-aurora-edge-repository.tar` archive.

Dispatch **Debian Aurora images** on `main` for each profile with `channel=edge` and the same package tag. The builder installs the exact kernel and Mesa packages, checks the installed kernel and Borealis DSO against the signed package contents, and writes `out/<profile>-installer/edge-image-proof.json`. The candidate includes that proof beside the archive and at its root. The workflow attests both subjects.

After staging and qualification in aurora-distributions, dispatch **Publish signed installer payload** on `main` with the profile, image run ID, and merged `edge-train-revision`. The Pages workflow serves the Debian snapshot named by the adopted train at `https://aurorasilicon.org/debian-aurora/edge` (suite `aurora-edge`, component `main`). Its optional Edge tag asserts the adopted tag.

## The build

The build follows alarm-aurora's `scripts/build-image` step for step:

1. The disk is the same as alarm-aurora's: a GPT image with 4096-byte sectors, 6 GiB for minimal and 16 GiB for desktops. It has a 512 MiB EFI partition, a 1 GiB ext4 `/boot` (an XBOOTLDR partition) and a btrfs root with `root` and `home` subvolumes, compressed with `zstd:1`.
2. Install the base, Aurora's packages and the desktop. Configure the locale, the accounts, the units and the display manager.
3. Configure GRUB, the initrd and Stage 2 (`update-aura`).
4. Point apt at the live feeds, and check that the first boot finds nothing left to change.
5. Run `scripts/check-basics.py` on the root.
6. Seal the image with aurora-platform's `images/finalize-image`. Without `AURORA_PLATFORM_SOURCE`, this is the `aurora-firstboot` pin in `sources.json`. With `AURORA_PLATFORM_SOURCE`, it is a local checkout.
7. Prepare the CTXR Stage 2 files when aura has no monitor, then run `check-basics.py` on the EFI and `/boot` files the installer writes.
8. Pack `out/<profile>-filesystems.tar.zst` and its `.sha256`.

## Where Debian differs from alarm-aurora

### Base system

- alarm-aurora unpacks the signed Arch Linux ARM root filesystem and initializes a pacman keyring. Here, `mmdebstrap --variant=important` builds the base from the snapshot pinned in `images/base.json`, checked with Debian's archive keyring.
- The built system follows live Debian by the code name of the release it was built from (`codename` in `images/base.json`: `forky`, `forky-updates`, `forky-security`), so it stays on that release when Debian makes it stable, and `https://aurorasilicon.org/debian-aurora/<channel>` with the channel's distribution (`aurora` for Testing, `aurora-<channel>` otherwise), signed with `aurora-archive-keyring`'s key. The build-time source and key are removed, and so is `/etc/apt/apt.conf.d/99mmdebstrap`: mmdebstrap keeps its `--aptopt` options there, and the build's `Acquire::Check-Valid-Until "false"` is for the pinned snapshots only. The build fails if the image's apt configuration still turns that check off.

### The apt pin

During the build, apt checks the Aurora repository against `AURORA_ARCHIVE_KEY` (by default `packages/aurora-archive-keyring/keys/aurora-debian-archive.asc`). Aurora's builds replace Debian's packages of the same name, even when Debian has a newer version. The pin that does this is `aurora-archive-keyring`'s `/etc/apt/preferences.d/aurora.pref`: Aurora's packages based on Debian (`o=Aurora Silicon` and the signed Label) at priority 995 (above `APT::Default-Release`'s 990, without forcing downgrades). The build writes the pin before installing anything; the package installs the same file, and `check-basics.py` checks that it is in place. alarm-aurora gets the same effect by listing `[aurora]` before `[core]` and `[extra]`. After installation, the build fails if any of these hold:

- Debian's `alsa-ucm-conf-asahi`, `asahi-audio` or `sddm` is installed;
- `alsa-ucm-conf-aurora`, `aurora-audio` or `linux-image-aurora` is missing;
- `libgl1-mesa-dri`, `libegl-mesa0` and `mesa-vulkan-drivers` are not one Aurora Mesa build.

### Packages and the desktop

- Debian's package names:
  - `linux-image-aurora`, `network-manager`, `openssh-server` and `fprintd`/`libpam-fprintd`;
  - `kde-plasma-desktop` for `plasma-meta`, and `gnome-core` and `gdm3` for GNOME;
  - `grub-efi-arm64-bin` and `grub2-common`. Debian's `grub-efi-arm64` would reinstall GRUB on every update and undo the hardened core.
- Desktops install with recommendations, which bring Debian's desktop applications. Minimal images install without them.
- Debian splits what Arch's `linux-firmware` carries. The images add `firmware-realtek`, `firmware-mediatek` and `firmware-atheros` to `firmware-linux`, for the USB network adapters alarm-aurora supports (r8152, mt76, ath9k_htc).
- NetworkManager's Wi-Fi backend, `wpasupplicant`, is listed explicitly: minimal images install without recommendations, and Debian's `network-manager` only recommends it.
- SDDM is excluded. `kde-plasma-desktop` recommends it, and the install refuses it (`sddm-`). Plasma Login is the KDE display manager: its greeter runs on KWin Wayland at the display's scale. Plymouth quits after first boot and GPU setup. Plasma Login waits for Plymouth to release the display.

### Locale and accounts

- The default locale is written twice: to `/etc/default/locale`, which Debian's PAM sessions read through `pam_env`, and to `/etc/locale.conf`, which systemd reads. alarm-aurora writes only `/etc/locale.conf`. `en_US.UTF-8` is enabled in `/etc/locale.gen` and generated.
- Debian has no `wheel` group. The image creates it as a system group, and `aurora-firstboot` puts the owner in it, as on Arch. `root` is locked.
- Debian's `useradd` defaults to `/bin/sh`. The image sets `/etc/default/useradd` to `/bin/bash`, so the owner the desktop setups create (Plasma's, and GNOME's through accountsservice) gets bash, as `aurora-firstboot`'s owner does and as on Arch and Fedora.
- Debian's accountsservice creates users with `adduser`, inside `accounts-daemon`'s sandbox: the owner in GNOME's first setup, and more users in GNOME's and Plasma's settings. The sandbox keeps adduser's own files read-only, `/var/lib/adduser` (since adduser 3.160) and, with systemd 263, `/run/adduser`. `aurora-system-fixes` carries a drop-in that opens both, and a tmpfiles.d file that makes them before the service starts (`check-basics.py`'s accounts check).
- GDM leaves the settings chosen in GNOME's first setup in its run folder, and at the first login a worker copies them into the new account. Debian builds GDM with `/run/gdm3` but the worker with `/run/gdm`, so `aurora-system-fixes` carries a drop-in that points the worker at `/run/gdm3/gnome-initial-setup` (`check-basics.py`'s setup check).

### Units

- The images contain no account, no machine ID, no hostname, no ssh host keys and no other private key (check-basics `keys`). `aurora-install-keys` makes the keys of brltty and ssl-cert on each Mac. mmdebstrap copies the build host's `/etc/hostname`, so the build removes it. `aurora-firstboot` asks for a name on the console, and Plasma's setup offers one. GNOME's setup doesn't, so a GNOME install uses the name NetworkManager gets from the network until the owner sets one, as on alarm-aurora. Debian's `ssh.service` expects host keys, so a drop-in (`ssh.service.d/10-aurora-host-keys.conf`) runs `ssh-keygen -A` before sshd starts. Remote login stays off until the owner enables it.
- Debian's unit names: `ssh.service` and `ssh.socket` (`sshd.service` is an alias), `gdm.service`, `plasmalogin.service`. `systemd-resolved` is its own package. NetworkManager uses it for DNS, and systemd-networkd is disabled.

### Presets

An install's first boot applies every preset in enable-only mode. Debian ships no `99-default.preset`. Without a rule for the rest, that first boot would enable every installed unit nobody chose.

`aurora-boot` carries these presets:

- `80-aurora-image.preset`: alarm-aurora's units, with Debian's names.
- `81-aurora-image-enable.preset`: the units the image keeps on, which Debian's packages enable:
  - NetworkManager, systemd-resolved and Bluetooth;
  - the display managers and Plasma's first-run setup;
  - `polkit-agent-helper.socket`: Debian's polkitd (127 and later) installs `polkit-agent-helper-1` without the set-user-ID bit on systemd systems and reaches it only through this socket, so with it off no graphical authentication prompt works (`check-basics.py`'s privileges check);
  - CUPS (`cups.socket`, `cups.path`, `cups.service`), `cups-browsed` and Avahi: printing and printer/`.local` discovery, as Debian's packages enable them (`check-basics.py`'s printing check);
  - `switcheroo-control` and ModemManager, which nothing can start on demand (the first has no D-Bus activation file, the second's names an alias that exists only while it is enabled), and `keyboard-setup` and `console-setup`, the text console's keyboard layout and font (`check-basics.py`'s services check);
  - `systemd-timesyncd`: the network time service. Debian's systemd only recommends it and the image installs without recommends, so `aurora-boot` depends on it (`check-basics.py`'s time check);
  - Debian's maintenance jobs: apt's daily timers, `cron`, `dpkg-db-backup`, `e2scrub`, `fstrim`, `logrotate`, `man-db` and `fwupd-refresh`.

  Debian's ifupdown (`networking.service`) stays off, because NetworkManager runs the network.

The build adds `disable *` only while it runs (`scripts/image-presets start`) and applies the presets in full before enabling the image's own units, so nothing a maintainer script enabled stays on unless a preset names it. At the end it replaces that rule with `/etc/systemd/system-preset/99-aurora-image.preset`, a list of the units the finished image leaves off (`scripts/image-presets finish`). Debian's maintainer scripts ask the presets when a package is first installed, so a wildcard on the installed system would keep every service installed later off. A full pass also drops `/etc/systemd/system/default.target`, which the build sets afterwards.

At the end, the build runs two checks, and the finalizer runs the same two:
- applying the presets in enable-only mode, as the first boot does, must change nothing;
- no unit may be enabled or disabled against its preset in `systemctl list-unit-files`.

### Initrd and GRUB

- The initrd is built by dracut, with `aurora-boot`'s dracut modules (alarm-aurora uses mkinitcpio). `aurora-boot` omits dracut's busybox module, which the desktops' recommendations would otherwise pull in. Its applet links replace util-linux's `lsblk` and the full `awk` that `aurora-initrd-root` needs. It is written to Debian's `/boot/initrd.img-<kernel>`, and the finalizer regenerates it with its `aurora-root` module.
- `/etc/default/grub` starts from `grub2-common`'s template, and `update-grub` writes `/boot/grub/grub.cfg`. Debian's GRUB has Arch's layout, so the finalizer hardens it with `harden-grub.py`'s `arch` flavour, and `check-basics.py --esp` checks the same files as on alarm-aurora.
- Debian runs `update-grub` on every kernel installation and removal, and a regenerated `grub.cfg` loses that hardening. alarm-aurora's GRUB configuration doesn't change with the kernel. `aurora-boot` diverts Debian's `update-grub` to `update-grub.debian` and installs one that runs it and then `aurora-harden-grub --flavor arch`. That covers the kernel hooks, the packages that call `update-grub`, and the owner's own runs. `grub-efi-arm64-bin` never runs `grub-install`, so GRUB updates leave the hardened core image alone.

### Image checks

`scripts/check-basics.py` is alarm-aurora's, read with Debian's file names:

- the locale in both locale files;
- PAM services that `@include common-auth`, with vendor files in `/usr/lib/pam.d` and a service without a file run as `other`;
- `sudo-i` for `sudo -i`;
- logind's main file and drop-ins as Debian's systemd reads them;
- `ssh.service` and `ssh.socket`.

It checks the Touch ID policy, not how a package implements it. `fprintd`'s pam-auth-update profile puts `pam_fprintd` in `common-auth` behind a service test, and a `sufficient` line in each service file would pass as well. Its NixOS (`--system`) and Fedora (`--grub-flavor fedora`) paths are gone.

After finalizing, the build fails if the finalizer's initrd inventory lists any busybox applet link.

### Not carried over yet

These alarm-aurora image steps have no Debian counterpart yet:

- the Edge overlay snapshot (an `edge` image installs from the given repository and follows the Edge feed);
- the Flatpak GL runtime check;
- the checks that the camera filter, keyboard backlight and Wi-Fi firmware units are enabled.

## Installing a local image with the installer

`scripts/installer-test-inputs` turns built images into the inputs of a local installer test build, without Aurora's catalog key:

```sh
scripts/installer-test-inputs --installer ../aurora-installer --output out/installer-test debian-kde debian-minimal
```

It assembles each image's payload with the installer's own scripts and its signed Recovery template (as aurora-distributions' `build-payload.yml` does), writes a catalog for every supported Mac, and signs it with a local test key (`cache/installer-test-key`). On a Mac, in the installer's `macOS` directory, `AURORA_ENABLE_DEBIAN=1 AURORA_DEVELOPER_BUILD=1 AURORA_LOCAL_PAYLOAD_TEST_BUILD=1 Packaging/build-app.sh out/installer-test/release-inputs APP_OUTPUT` builds the app and `Packaging/build-developer-pkg.sh` packages it. The target Mac needs `out/installer-test/AuroraInstallerTestPayloads` copied to `/Users/Shared/AuroraInstallerTestPayloads` (aurora-installer's `docs/private-local-payload-install.md`). Only a build made from these inputs accepts their catalogs. A developer build can't register its administrator helper itself: the package installs it, and the helper removes itself once an installation has been removed, so install the package again before the next installation (otherwise the installer says it couldn't start its administrator process).
