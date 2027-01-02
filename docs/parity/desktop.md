# Desktop

Debian testing at the `images/base.json` snapshot (20261120T000000Z) ships
older desktop releases than alarm-aurora: Plasma 6.7.4 (alarm-aurora 6.8.2),
Mutter 51.0 and gnome-settings-daemon 51.0 (alarm-aurora 51.1). Aurora's
patches are carried on Debian's versions. Every build except the emulated
ones was a cross build (`build-package --cross`) on amd64.

| alarm-aurora | Debian source | Binary packages | Kind | Version | Status |
| --- | --- | --- | --- | --- | --- |
| kwin-aurora | kwin | kwin-common, kwin-data, kwin-dev, kwin-wayland, libkwin6 | rebuild | 4:6.7.4-3+aurora10 | patches applied with zero fuzz, native arm64 build pending |
| kinfocenter | kinfocenter | kinfocenter | rebuild | 4:6.7.4-2+aurora1 | recipe (synced to Forky 4:6.7.4-2) |
| plasma-login-manager | plasma-login-manager | plasma-login-manager | rebuild | 6.7.4-3+aurora3 | recipe (native arm64 CI build pending) |
| plasma-setup | plasma-setup | plasma-setup | upstream | 6.7.4-2 | built (emulated) |
| mutter-aurora | mutter | mutter, mutter-common, mutter-common-bin, mutter-dev-bin, libmutter-51-0, libmutter-51-dev, libmutter-test-51, mutter-51-tests, gir1.2-mutter-51 | rebuild | 51.0-3+aurora8 | built (cross); mutter's own tests pass in an amd64 build |
| gnome-shell-aurora | gnome-shell | gnome-shell, gnome-shell-common | stock | Debian testing | not rebuilt for Beta 1: the 51.0-4+aurora rebuild failed its multiMonitor test (fatal Gjs-CRITICAL at shell teardown); the six alarm-aurora patches return once it builds and passes |
| gnome-settings-daemon-aurora | gnome-settings-daemon | gnome-settings-daemon, gnome-settings-daemon-common, gnome-settings-daemon-dev | rebuild | 51.0-2+aurora2 | recipe (source prepared + unit tests passed; arm64 CI build pending) |
| aurora-gnome-topbar | aurora-gnome-topbar | aurora-gnome-topbar (all) | native | 3 | recipe (Debian GDM `/usr/share/gdm/dconf` + `/var/lib/gdm3` paths, installed by `debian-gnome`) |
| plymouth | plymouth | plymouth, plymouth-themes, plymouth-label, plymouth-x11, libplymouth5, libplymouth-dev | rebuild | 26.134.222-3+aurora1 | recipe (synced to Forky 26.134.222-3) |
| plymouth-theme-aurora | plymouth-theme-aurora | plymouth-theme-aurora (all) | native | 1 | built (emulated) |
| aurora-logos | aurora-logos | aurora-logos (all) | native | 1 | built |
| power-profiles-daemon | power-profiles-daemon | power-profiles-daemon | rebuild | 0.30-2+b1+aurora1 | recipe (emulated build pending) |
| upower-aurora | upower | upower, libupower-glib3, libupower-glib-dev, gir1.2-upowerglib-1.0, upower-doc, upower-tests | rebuild | 1.91.6-1+aurora3 | rebuilt against 20261221T143900Z (idevice/libplist-2.0-12 enabled) |
| wlroots0.20 | wlroots | libwlroots-0.20, libwlroots-0.20-dev, libwlroots-0.20-examples | rebuild | 0.20.2-1+aurora1 | built (cross) |
| - | seatd | seatd, libseat1, libseat-dev | rebuild | 0.9.3-2+aurora1 | built (cross), verified on J313 |

## kwin

The default curve for automatic brightness is a backport of the 6.8 patch in
alarm-aurora and fedora-aurora. 6.7.4 keeps a light level for each 10% of
brightness instead of free points, so it has its own table for the same
curve, and an untaught curve there is all zeros.

The DRM presentation repair patch coalesces failed layer and modeset
retries on each GPU. The 6.7.4 backport retains the existing exemption
for a pending frame. Its mock DRM test covers coalescing, independent
render loop inhibitions and hotplug cancellation. The Debian and Aurora
patches apply with zero fuzz. A native arm64 build and HDMI recovery
test are still pending.

The two fractional-scale patches from [fedora-aurora#900](https://github.com/aurora-silicon/fedora-aurora/pull/900)
preserve the viewport size and keep windows confined to an adjacent display
from covering its edge. KWin 6.7.4 uses the same rounding code. Only the
include context and the context before `maybePushCorners` differ in the
backport. Both patches include the original regression tests.

alarm-aurora's Night Light ambient white point patch
(`0001-nightlight-ambient-white-point.patch`, identical to fedora-aurora's,
with `AmbientWhitePoint` default `true` and `in_colortemp_input` colour-sensor
guard) applies to 6.7.4 unchanged. 6.7.4
already has the `LightSensor` that the patch extends (`Workspace::m_lightSensor`,
`intoFuture` D-Bus calls). Debian configures with `BUILD_TESTING=OFF`, so the
patch's autotests are not built.

alarm-aurora also carries upstream c9d72079 (6.8 branch): no crash when a
scanout device has no render device (DisplayLink). It is **not needed on
6.7.4** and not carried: the bug came with 6783f9610c, which moved the
cross-GPU direct scanout check from `backends/drm` into the compositor in 6.8.
6.7.4 still checks in `EglGbmLayer::importScanoutBuffer()`
(`src/backends/drm/drm_egl_layer.cpp`), with the null check on
`gpu()->renderDevice()`. Likewise, `EglGbmLayerSurface::createSurface()`
(`src/backends/drm/drm_egl_layer_surface.cpp`, lines 425-439) in Forky
`4:6.7.4-3` already guards `doTestFormats(sortedFormats, MultiGpuImportMode::None)`
with `if (auto surface = ...)` and falls through to `MultiGpuImportMode::GpuCopy`
and `MultiGpuImportMode::DumbBuffer`, so the Plasma 6.8 `DumbBuffer` fallback
patch is not needed on 6.7.4.

Build: the one cross attempt failed at 11 % in Debian's packaging, before the
patched files were compiled. `debian/rules` passes
`-DQTWAYLANDSCANNER_KDE_EXECUTABLE=/usr/lib/qt6/libexec/qtwaylandscanner`,
which KWin uses only when cross-compiling, in place of its own
`qtwaylandscanner_kde`. That path is Qt's own scanner (shipped by
`qt6-base-dev-tools` 6.11.2), which does not accept KWin's `--basename=` option:
`qwayland-server-alpha-modifier-v1.h` fails with Qt's usage message. A native
build builds `qtwaylandscanner_kde` itself and is unaffected. Open: build KWin
natively on arm64 (CI), or cross-build it with a `packaging.patch` that drops
that flag and passes `-DKF6_HOST_TOOLING` with `qt6-base-dev:native`, so KWin
builds the scanner for the build machine. The ambient white point patch has
therefore not been compiled against 6.7.4 yet.

## kinfocenter

alarm-aurora's `0001-handle-unknown-installed-memory.patch` (fedora-aurora's,
with a different diff prefix) applies to 6.7.4 unchanged. Built.

## plasma-login-manager

Debian's 6.7.4 greeter shares the selected user across displays as in 6.8.4.
It lacks the session button, so the last hunk applies four lines earlier.
The Arch patch applies without fuzz. The offscreen Qt test runs two views
of the patched Login.qml and checks selection recovery, password focus,
manual entry and empty submissions without starting a display manager.

## plasma-setup

Plasma Setup 6.7.4 from `download.kde.org/stable/plasma/6.7.4/`, pinned by
sha256 `d8d761c78c4ea51eb7e2b9342f10fbe0b46d4cedfeeeb5150c9d387b2eb79d03`. Its
`.sig` verifies with `gpgv` against Debian's KDE Plasma keys
(`debian/upstream/signing-key.asc` of Debian's kwin): Bhushan Shah's signing
subkey B3CB366552540BE06EE9AD9711968C44928CAEFC, the key alarm-aurora names for
6.8.1. The `debian/` directory is new (Debian has no plasma-setup), following
Debian's KDE packaging (`dh-sequence-kf6`, so programs are in
`/usr/lib/aarch64-linux-gnu/libexec`, the KAuth helper in
`/usr/lib/kf6/kauth/libexec`).

- alarm-aurora's tmpfiles patch (`Z /run/plasma-setup ~0750`) applies
  unchanged.
- Deviation: `debian/patches/0002-debian-admin-group.patch` sets
  `UserGroups=sudo` in `/etc/xdg/plasmasetuprc`. Upstream's default `wheel`
  does not exist on Debian, and the KAuth helper rejects an unknown group
  ("Unknown group: wheel"), so the owner account would not get its groups.
  Debian's sudoers and polkit (`40-debian-sudo.rules`) treat `sudo` as the
  administrator group.
- `plasma-setup.service` is installed disabled and never started by the
  package (`dh_installsystemd --no-enable --no-start`): alarm-aurora enables
  it in its KDE image build (`systemctl enable plasmalogin.service
  plasma-setup.service`), not in a preset. The Debian image build must do the
  same; aurora-platform's first-boot code waits for it.
- `dh_installsysusers` creates the `plasma-setup` user from upstream's
  sysusers file and `dh_installtmpfiles` its `/run/plasma-setup` home.
- 6.7.4 configures both SDDM and Plasma Login Manager autologin
  (`/etc/sddm.conf.d`, `/etc/plasmalogin.conf.d`), so it works with Debian's
  plasma-login-manager 6.7.4.
- Runtime QML dependencies are explicit: plasma-desktop (kcm_keyboard),
  plasma-nm, qml6-module-org-kde-plasma-workspace (time zone selector, kicker,
  which pulls the Qt Location map), Kirigami, Kirigami Addons and the Qt Quick
  modules. Upstream's cellular page (org.kde.plasma.mm) is not built in 6.7.4.
- `"cross": false`: `ecm_find_qmlmodule(org.kde.plasma.private.kcm_keyboard
  REQUIRED)` looks for the arm64 qmldir, and plasma-desktop:arm64 cannot be
  installed in a cross build root (kde-cli-tools-data is not Multi-Arch:
  foreign). Built emulated (7.5 minutes).
- Upstream also installs a static `libcomponentspluginplugin.a`; left as
  upstream installs it.

## mutter

alarm-aurora's patches 0001 to 0012 apply to 51.0 in order, with line offsets
only (fuzz 0), and are carried byte for byte: VRR preferred mode, PQ reference
white from `PQ_REFERENCE_LUMINANCE`, VRR on the whole desktop of built-in
panels, power save page flip onscreens dropped on dispose, the frame clock
minimum-estimate fix, touchpad scroll speed, the perceptual scale for linear
backlights, the DRM lease check for outputs without a monitor, the GL viewport
kept within each view, an eGPU not taken for the integrated GPU, unplugged
secondary GPUs removed, and deferred cursor updates rescheduled. They add no
exported symbols, so Debian's `DPKG_GENSYMBOLS_CHECK_LEVEL = 4` passes.

The perceptual scale is 0012 here and 0007 in alarm-aurora. It applies where
the kernel reports `scale` = `linear`, as for the Macs' built-in panels
(`apple-panel-bl`). gnome-settings-daemon's ambient curve (below) is made for
it, so the two belong together.

Deviations:
- `packaging.patch` annotates `python3:native` and `python3-argcomplete:native`
  in Build-Depends, needed only for the cross build (Debian names both without
  an architecture, and python3-argcomplete is not Multi-Arch: foreign).
- alarm-aurora's `-O3`, `-Bsymbolic-functions` and its removal of the
  development kit are Arch packaging choices; Debian's packaging is kept.

Note: fedora-aurora's 50.6 also carries upstream 13ed6cae ("wayland/touch: Do
not crash on empty focus surface"), which alarm-aurora gets from 51.1. Debian's
51.0 lacks it (the patch applies), but alarm-aurora does not carry it and it
only concerns touchscreens, so it is not carried here.

## gnome-settings-daemon

Carries alarm-aurora's (and fedora-aurora's) three ambient patches on Debian's
51.0:

1. `0001-color-ambient-white-point.patch` (without its trailing empty
   `subprojects/.wraplock` hunk): enables `ambient-white-point-enabled` by
   default, guards `ClaimLight` on sysfs `in_colortemp_input` so lux-only
   sensors (such as J700 CT817) do not report ambient white point available,
   and shares one `GTestDBus` across `ambient-service-test`.
2. `0002-power-Normalize-ambient-brightness-to-neutral-50-percent.patch`:
   normalizes the ambient brightness baseline to 50% (factor 2.0) and resets
   the accumulator on re-normalization so constant room light holds the user's
   chosen brightness steady.
3. `0003-power-Use-logarithmic-lux-curve-for-ambient-brightness.patch`: maps
   lux readings (`LightLevelUnit="lux"`) through the piecewise-logarithmic
   curve (0/10/100/500/2000 lx -> 27/41/65/84/100%) while preserving the
   linear fallback for non-lux sensors.

Debian's 51.0 already names the compile-schemas target `compiled_schemas`,
which fedora-aurora's 50.1 copy has to add. alarm-aurora's dependency on
aurora-keep-config is not carried: dpkg keeps edited conffiles itself.

## plymouth

Patches (in `packages/plymouth/patches`, numbered in alarm-aurora's order):

1. Upstream cea90be3 (default XKB keymap no longer overrides a console
   KEYMAP), as fedora-aurora's copy; alarm-aurora cherry-picks it. Not in
   26.134.222, so it is needed. It is consistent with Debian's
   `fallback-etc-default-keyboard.patch` (keymap from `/etc/default/keyboard`).
2. fb_device_has_drm_device race (frame-buffer plugin for a DRM fbdev).
3. Nonblocking terminal input.
4. plymouth-start.service without waiting for coldplug: **rebased** onto
   Debian's unit, which `drop-systemd-vconsole-setup-service.patch` already
   changes: `After=systemd-udevd.service keyboard-setup.service
   dracut-pre-trigger.service` (Debian keeps keyboard-setup.service).
5. Splash keyboard lifetime. `packaging.patch` adds `Provides:
   plymouth-script-keyboard-lifetime (= 1)` to the plymouth package, the
   capability alarm-aurora's theme requires.
6. Reset inherited HDR connector state before SDR.
7. Flush only the damaged areas.

The keyboard lifetime patch adds `ply_terminal_get_input_fd` to
libply-splash-core; dpkg-gensymbols only warns about the new symbol.

Not carried (Arch only): the mkinitcpio hooks, the `plymouth-font-file`
helper and the shutdown tmpfiles snippet (Debian builds its initramfs with
dracut, whose `45plymouth` module copies the theme and its fonts), the Arch
logo and spinner watermark, `Theme=bgrt` and the Adwaita font switch.

Open: alarm-aurora's and fedora-aurora's regression programs
(`test-terminal-input.c`, `test-drm-sdr.c`, `test-drm-damage.c`,
`check-keyboard-lifetime.sh`) are not wired into Debian's `dh_auto_test`. They
would run only in native builds; cross builds are `nocheck`.

## plymouth-theme-aurora

Native package with alarm-aurora's theme, logos (byte-identical to aura's),
`aurora-plymouth` helper, `plymouth-start.service.d/aurora-plymouth.conf`
drop-in and `test_geometry.py` (run in `dh_auto_test`; its 9 tests pass in
the emulated build), all byte for byte.

Deviations:
- Initramfs: Debian's kernel packages prefer dracut, so the mkinitcpio hook and
  `mkinitcpio.conf.d` snippet are replaced by fedora-aurora's dracut module
  (`/usr/lib/dracut/modules.d/96aurora-plymouth`), which runs the helper at
  pre-trigger and copies the drop-in. There is no initramfs-tools hook: with
  initramfs-tools the generated `/run/plymouth/aurora.script` would be
  missing in the initramfs.
- Dependencies: `plymouth-themes` (Debian ships the spinner theme, the
  `ImageDir`, there), `fonts-cantarell` and
  `plymouth-script-keyboard-lifetime (>= 1)`.
- Maintainer scripts make alarm-aurora's choices: Aurora becomes the theme
  unless `/etc/plymouth/plymouthd.conf` names one (Debian's default,
  ceratopsian from desktop-base, comes from `plymouthd.defaults` and is
  replaced), and `DeviceScale=1` is added under `[Daemon]` unless set; removal
  undoes both. The initramfs is rebuilt through the `update-initramfs` trigger
  (Debian's dracut handles it) instead of alarm-aurora's message.
- Not here (other groups): `plymouth.ignore-serial-consoles` and `splash` on
  the kernel command line. alarm-aurora sets the former in aurora-boot's GRUB
  snippet, fedora-aurora in this package's `%posttrans`.

## aurora-logos

Native package with alarm-aurora's images (byte for byte; `provenance.json`
installed as documentation): `aurora-logo-icon` and `places/start-here` in
hicolor at ten sizes, and `/usr/share/pixmaps/system-logo-white.png`.

Deviations:
- `kcm-about-distrorc` says `Name=Aurora, based on Debian testing` (alarm-aurora: `Aurora
  Alarm`); `LogoPath` and `Website` are alarm-aurora's.
- Debian's desktop-base owns `/etc/xdg/kcm-about-distrorc` (`LogoPath=
  emblem-debian`, `Version=forky/sid`) as a conffile, and Debian's desktops
  install desktop-base. aurora-logos declares `Replaces: desktop-base` to take
  that one file over: dpkg moves it with desktop-base's recorded hash (an
  unmodified file is replaced without a prompt) and keeps aurora-logos' copy
  when desktop-base is upgraded. Open question: whether the image should
  rather not install desktop-base, or brand through `/etc/os-release`
  (`LOGO=`, `NAME=`), which kinfocenter uses when no distrorc overrides it.

## power-profiles-daemon

Version `0.30-2+aurora2` adds the two-profile patch after the class interface
patch. A platform with only `low-power` and `balanced` keeps both choices.
When a CPU driver independently offers Performance, selecting it returns
the platform to Balanced. The patches match the ALARM, Fedora and NixOS
candidates for [Linux #5930](https://github.com/aurora-silicon/linux/pull/5930).

The emulated build and a two-profile Mac test are pending. The previous
`+aurora1` build passed 129 tests, including `test_platform_profile_class_device`.
Keep `"cross": false` because Debian's build dependencies include `python3`
and `python3-gi` without `:native`. A cross build root cannot install those
alongside dh-python.

## upower

`packages/upower/patches` is aurora-silicon/upower 1a9d4033 (the sources.json
pin) against upstream v1.91.5 (233615a1, the merge base), one patch per
non-merge commit, without the GitHub workflow and the merge of the 1.91.4
fork (whose content is already in 687cae29): macsmc kernel time estimates and
their tests (687cae29, a2723024), and upstream cherry-picks a6d72c77,
bb7af5f1 (composite KbdBacklight object only while a keyboard backlight
exists) and c2e6e110 (keyboard backlight I/O watch lifetime). On Debian's
1.91.5 source the patched tree is identical to the pinned commit (except
`.github`). Debian's binary package names are kept.

`packaging.patch` adds alarm-aurora's (and fedora-aurora's)
`upower-charge-limit-migrate` (`/usr/libexec/aurora/`) and its unit, pulled in
by a static `upower.service.wants` link as on alarm-aurora. It matters on
Debian: Debian's asahi-scripts ships the macsmc-battery charge-control units
that save `/etc/udev/macsmc-battery.conf`. Difference: Debian's
`dh_installsystemd` (no `--no-start` in Debian's rules) also starts the
migration unit with upowerd on package configure; its
`ConditionPathExists` keeps that a no-op without the old file, and its
`Before=upower.service` still orders it first.

Not carried: alarm-aurora's `check()` that greps the registered macsmc tests;
Debian does not run upower's tests at build time (they need the system bus).
alarm-aurora's aurora-keep-config dependency is not needed on Debian.

`1.91.5-1+aurora2` disables `idevice` (`-Didevice=disabled`, dropping
`libimobiledevice-dev` from `Build-Depends`) so `upower` no longer links
`libplist-2.0-4` (removed from live Debian testing by the `libplist` 2.8
transition to `libplist-2.0-12`, which is absent from the pinned
`20261120T000000Z` image snapshot). The same arm64 binary installs cleanly on
both the pinned image snapshot and live testing; iPhone/iPad battery reporting
can be restored when `images/base.json` moves past the `libplist` transition.

## Build notes

- Many Debian packages name `python3` (and Python modules) without `:native`,
  which a cross build root cannot install next to dh-python
  (power-profiles-daemon, mutter). Small packages can use `"cross": false`;
  large ones need a `packaging.patch`.
- KWin cannot be cross-built from Debian's packaging (above); it needs a native
  arm64 build.

## Device Security

The first fwupd 2.1.10-1+aurora1 and gnome-control-center 1:51.1-2+aurora5
recipes use Debian testing sources. The source packages were prepared
and extracted with dpkg-source. All 24 changed fwupd files and six
Settings files matched the patched upstream sources.

The image base stays on the November 20 snapshot. Only the fwupd
source uses the December 13 snapshot. Debian testing already offers
2.1.10-1. APT kept that version over 2.1.9-1+aurora3 on a simulated
upgrade with Aurora's priority of 995. With the new recipe APT selected
2.1.10-1+aurora1 for both fwupd and libfwupd3 on fresh systems and
over installed Debian versions 2.1.9-1 and 2.1.10-1. These checks used
local package metadata to test version selection.

When cross-compiling, fwupd uses the build machine's Python modules
and Pango typelibs to generate update images. Meson runs the arm64
gcab helper under QEMU to create the test fixtures. The native Vala
generator reads the target GIR for libfwupd-dev. Settings uses the
build machine's Blueprint compiler and locales with the target GTK
typelibs. APT resolved the same native build dependencies on amd64
and arm64 before and after the cross-build changes.

The local container lacked mmdebstrap for `scripts/build-package`.
Using dpkg-buildpackage directly, both packages built on amd64.
All 145 fwupd tests and both Settings tests passed. An isolated
Debian desktop with those packages passed 17 installed plugin tests.
Replaying the saved J616s and K114s results displayed the same
19 checks without an overall rating. Failed service activation
displayed the unavailable message. These desktop tests used a
private bus and simulated fwupd responses.

Cross-building with the cross and nocheck profiles produced nine
fwupd packages and four Settings packages. The two Vala files
matched the amd64 build byte for byte. Under QEMU, 17 arm64 plugin
tests passed and the two replay screenshots matched the amd64 runs.
The arm64 tests used extracted packages and a Debian runtime root.

The Device Security checks below used fwupd 2.1.10-1+aurora2 and
gnome-control-center 1:51.1-2+aurora6. Both source packages were
extracted with dpkg-source and cross-built with
`dpkg-buildpackage -b -aarm64 -Pcross,nocheck -uc -us -j5`.

The extracted arm64 packages passed 18 plugin tests and four security
attribute tests under QEMU. The UEFI boot service variable test also
passed under QEMU from the build tree.

In seven simulated swap configurations, three results changed.
A long path to an unencrypted swap device was previously missed,
even when the system also used zram. All three cases now report
unencrypted swap. The other four results stayed the same.

In four Settings replays with conflicting platform key results, the
panel kept both results and omitted the claim that Secure Boot was
active. Three control screenshots were unchanged.

Native arm64 builds, signed publication and installed desktop
checks on both Macs are still pending.

## Built-in trackpad clicks

GNOME Settings 1:51.1-2+aurora7 depends on aurora-trackpad-click.
The helper from aurora-platform 24709251 checks for a pressure pad with
host feedback and a sibling actuator. The active local user can set
Click Level (Light, Medium, Firm) and Force Click Key (No Key, Info, F13)
for all users. Each row stays hidden if its probe fails.

The helper restores /var/lib/aurora-trackpad/level at boot and on HID
add or bind. The key in /etc/modprobe.d/90-aurora-trackpad.conf takes
effect on the next driver load. Drivers loaded in the initramfs may
require a refreshed image. Remove both files and regenerate any affected
initramfs before rebooting to restore defaults.

Both source packages unpacked on amd64. The architecture-independent
helper package built and passed 13 tests. The patched Mouse & Touchpad
Blueprint compiled and both rows passed an Xvfb exercise with simulated
authorization and synthetic input devices. The arm64 Settings build,
installed authorization, boot and rebind still need verification.

## wlroots

Rebuilds Debian testing's `wlroots` `0.20.2-1` with upstream commit
`3a4773d89a465841e5fdecbe420f1ab6c0041277` (`wlroots!4123` / MR 5488),
which skips `drm_legacy_crtc_set_gamma()` when a CRTC has neither a
`GAMMA_LUT` property nor a legacy gamma size (`legacy_gamma_size == 0`,
as on `apple-dcp`). Without this fix, the first commit after turning a
display off and back on in Sway/wlroots compositors fails and leaves the
screen dark. Drop this rebuild once Debian testing ships `wlroots`
`0.20.3` or later.

## seatd

Rebuilds Debian testing's `seatd` `0.9.3-2` with a `libseat` logind
backend fix that disables the seat on `PauseDevice("force")` and
subscribes to `ResumeDevice` to re-enable it. Without this fix, a rapid
VT bounce back to the active graphical session (such as Debian's
default `~/.bash_logout` running `clear_console -q` when an idle
background TTY login shell times out) causes `systemd-logind` to revoke
all evdev fds via `PauseDevice("force")` and then resume the session
via `ResumeDevice` without ever toggling the `Active` property, leaving
Sway/wlroots compositors without keyboard or trackpad input while DRM
output keeps running. Drop once upstream `seatd` ships this fix.
