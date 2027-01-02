# Graphics, video and x86 compatibility

Debian counterparts of alarm-aurora's Mesa, video decode, FEX and Steam
packages. Debian versions are testing's at snapshot 20261120T000000Z.

| alarm-aurora | Debian source → binaries | Kind | Version | Status |
| --- | --- | --- | --- | --- |
| mesa-aurora, vulkan-aurora, opencl-rusticl-aurora, vulkan-lavapipe-aurora | mesa → libgl1-mesa-dri, libegl-mesa0, libglx-mesa0, libgbm1, libgbm-dev, mesa-libgallium, mesa-vulkan-drivers, mesa-opencl-icd, mesa-common-dev, libegl1-mesa-dev, libgl1-mesa-dev, libgles2-mesa-dev, mesa-va-drivers, mesa-vdpau-drivers | upstream (mesa-aurora pin, Debian's 26.1.6-1 packaging) | 26.3.0~devel.202612070125.73256d5c5e0-3 | package build pending |
| mesa-aurora-fex-guest | mesa-aurora-fex-guest → same (Architecture: all, x86_64 payload) | upstream (mesa-aurora-fex-guest pin) | 26.3.0~devel.202612070125.73256d5c5e0-3 | package build pending, x86_64 guest only |
| aurora-flatpak-gl | aurora-flatpak-gl → same | upstream (mesa-aurora pin, network) | 26.3.0~devel.202612070125.73256d5c5e0-3 | native Flatpak extension build pending |
| libva-v4l2-request-avd | libva-v4l2-request → same | upstream (libva-v4l2-request-avd pin) | 1.3+r11.gbdb86cb-1 | built (cross) |
| avd-fw | avd-fw → same (Architecture: all) | upstream (avd-fw pin) | 0.1.aurora4-1 | built (cross); all eight images match the clang 22 hash manifest |
| fex-emu, fex-emu-steam | fex-emu → fex-emu, fex-emu-config, fex-emu-steam | upstream (`{"git": "fex-emu", "submodules": true}`) | 2610+git202612240314.aa9bc3c5009-1 | All four FEX patches apply with zero fuzz, native arm64 build pending |
| aurora-steam-native, steam | aurora-steam-native → aurora-steam-native (arm64), steam (all) | upstream (aurora-steam-native pin) | 1:0+git202612202008.048670c2edc-1 | cross-built both packages on Debian forky, host launcher, Remote Play and shader cache checks passed, live streaming and Vulkan replay pending |
| aurora-proton | aurora-proton → aurora-proton (arm64) | native (network, native-only) | 11.9+aurora7 | FEX pins match fex-emu, Wine yield backoff tested on the patched GE tree, native arm64 build pending |

## mesa

Aurora's Mesa (aurora-silicon/mesa d1c183b2c39, VERSION 26.3.0-devel) with
Debian testing's mesa 26.1.6-1 `debian/` directory adapted to it. Every
Debian binary package name that applies is kept, at a version above
26.1.6-1, so Debian's reverse dependencies stay satisfied and apt upgrades
Debian's packages to these.

alarm-aurora's packages map onto Debian's:

- mesa-aurora (GL, EGL, GBM, Asahi Gallium, Zink, softpipe) →
  libgl1-mesa-dri, libegl-mesa0, libglx-mesa0, libgbm1, mesa-libgallium.
- vulkan-aurora (the Borealis Vulkan driver) → mesa-vulkan-drivers.
- vulkan-lavapipe-aurora → mesa-vulkan-drivers, where Debian ships lavapipe.
  alarm-aurora splits it out so that an Arch libLLVM soname move cannot
  strand the native drivers; in Debian a libllvm21 dependency is an ordinary
  versioned package that apt keeps, and keeping lavapipe where Debian has it
  keeps Debian's contract for packages that expect it there. The binaries
  keep alarm-aurora's property: only Rusticl and lavapipe link LLVM.
- opencl-rusticl-aurora → mesa-opencl-icd.

Build, as alarm-aurora's PKGBUILD: two trees. `build-tools` has LLVM and
makes the CL compilers (mesa_clc, vtn_bindgen2, asahi_clc), Rusticl and
lavapipe; `build` has the native GL and Vulkan drivers with `-Dllvm=disabled
-Dspirv-tools=disabled -Dmesa-clc=system -Dprecomp-compiler=system`, using
those compilers. Driver selection and options are alarm-aurora's
(`-Dgallium-drivers=asahi,zink,softpipe -Dvulkan-drivers=asahi`, plus
`swrast` and `-Dgallium-rusticl=true` in the LLVM tree, `-Dglx=dri
-Dgles1=enabled -Dgles2=enabled -Dglvnd=enabled -Dvideo-codecs=all
-Dexpat=enabled -Dzstd=enabled -Dlmsensors=enabled -Dlibunwind=disabled
-Dvalgrind=disabled`). MESA_GIT_SHA1_OVERRIDE is the pinned commit (read from
`debian/aurora-pin`). alarm-aurora's checks run in every build: the Borealis
driverInfo names the commit (`(git-9a21c0c622), Borealis`), Rusticl and
lavapipe are AArch64, lavapipe's manifest names its library, and no other
library has a NEEDED libLLVM or libSPIRV-Tools. Mesa's meson tests (the
native tree's) gate the build (`dh_auto_test` without Debian's `-`), as they
gate alarm-aurora's; cross builds skip them (nocheck).

Deviations from Debian's packaging, and why:

- Drivers: alarm-aurora's set only. Debian's arm64 build has 20 Gallium and 11
  Vulkan drivers for other hardware; this one has Asahi (with the kmsro
  display aliases such as apple_dri.so and aurora_dri.so), Zink and softpipe.
  No llvmpipe in libgl1-mesa-dri: softpipe is the software GL, as in
  alarm-aurora.
- Dropped binaries: mesa-teflon-delegate (no Teflon/Rocket; alarm-aurora
  builds neither) and mesa-drm-shim (no `-Dtools=drm-shim`). Debian's
  26.1.6-1 copies stay installable; nothing depends on them.
- No Gallium VA-API front end (alarm-aurora builds none; video decode is
  libva-v4l2-request). mesa-libgallium no longer provides `va-driver` or
  enhances libva2; it keeps the mesa-va-drivers/mesa-vdpau-drivers provides
  and transitional packages for upgrades.
- Vulkan layers: device-select, overlay and screenshot are built
  into mesa-vulkan-drivers, where Debian ships them (alarm-aurora builds none
  and depends on Arch's vulkan-mesa-implicit-layers instead; Mesa 27.0 removed
  anti-lag). intel-nullhw is dropped: it needs an Intel driver.
- `libudev-dev` added: alarm-aurora's Vulkan driver links libudev (systemd-
  libs is always present on Arch) for VK_KHR_display hotplug; Debian's build
  has none.
- New install entries for Aurora's drirc files: 00-asahi-defaults.conf and
  00-zink-defaults.conf (libgl1-mesa-dri), 00-hk-defaults.conf
  (mesa-vulkan-drivers, instead of radv's).
- `-Dvulkan-manifest-per-architecture=false` and the multiarch dri path stay
  Debian's (asahi_icd.json, lvp_icd.json with a bare library name).
- VERSION is the Debian version, as Debian does, so libgallium's file name
  changes with every upload; the clean target restores upstream's VERSION.
- reportbug control/script dropped: bug reports belong to Aurora, not
  Debian's BTS. control.in/regen_control, the cargo wrap rewriting (NVK) and
  watch/gbp files are gone; Debian's two small patches still apply and stay.
- `dh_missing --list-missing` instead of compat 13's failure, so one new
  file in Aurora's tree does not fail the build; the cross build listed
  none.
- LLVM 21 (Debian's default and Debian's mesa choice); alarm-aurora uses
  Arch's current LLVM.

### Cross builds

Debian's LLVM development packages cannot be cross-installed: llvm-21-dev
is not Multi-Arch, and llvm-21-tools of the host architecture needs
python3-yaml of the host architecture, which conflicts with the build
machine's Python that Mesa's build (python3-mako) needs. So a cross build
has no host LLVM. With the `cross` build profile:

- `build-tools` is a build-machine (amd64) tree that makes only the CL
  compilers (`-Dtools=asahi -Dmesa-clc=enabled -Dprecomp-compiler=enabled`,
  no drivers), as Mesa documents for cross builds; LLVM, clang,
  LLVMSPIRVLib and SPIRV-Tools are build dependencies with `:native`.
- Rusticl and lavapipe are not built: mesa-opencl-icd has
  `Build-Profiles: <!cross>` and mesa-vulkan-drivers has no lavapipe.

The first cross attempt (host LLVM, bindgen and the CL compilers run through
binfmt_misc) stopped at dependency resolution, before any compiling: first on
python3-mako, which needed `:native`, and, checked afterwards, host LLVM
cannot be installed beside the build machine's Python at all. That led to
the profile above; the second attempt built (10.5 minutes with 6 jobs).
Native arm64 builds are complete and are the reference; none has run here.

## mesa-aurora-fex-guest

The guest can append `+guestN` to the host version for packaging changes.
The two driver dependencies use the exact host version without this suffix.
The first such revision adds x86-64 `ldconfig` to the guest layer for Steam.

The x86 Mesa that FEX's guests load, from the same Mesa commit as the host
`mesa`. Design for Debian:

- Architecture: all, built on an amd64 build machine (with
  `build-package --cross`, where arch-all packages build natively on amd64).
  debian/rules stops with a message on any other build machine, as
  alarm-aurora's PKGBUILD and fedora-aurora's spec do. It is the one package
  here with non-arm64 code.
- A build-machine compiler tree (LLVM) makes mesa_clc, vtn_bindgen2 and
  asahi_clc; the x86_64 drivers are built with alarm-aurora's options
  (Asahi, Zink, softpipe, Borealis, no LLVM, SPIRV-Tools, lm-sensors,
  libunwind, video codecs or Vulkan layers; release build without the host's
  flags) and the upstream VERSION.
- The layer is laid out for Debian and Ubuntu root filesystems: x86_64 in
  `usr/lib/x86_64-linux-gnu` (DRI drivers in its `dri/`), Vulkan manifest
  `asahi_icd.x86_64.json` with an absolute library path, installed under
  `/usr/share/guestos/aurora-fex-mesa-layer` with `.aurora-mesa-commit`;
  headers and pkg-config files removed. alarm-aurora's layer uses
  `usr/lib64` and `usr/lib`; fex-emu's aurora-fex-rootfs was taught the
  Debian directory (below).
- The layer includes the amd64 builder's static `/usr/sbin/ldconfig` as
  `usr/bin/ldconfig`. Steam needs the guest tool to cache x86 libraries
  when the base image omits it. The guest still needs a base image.
- When the guest uses one Vulkan manifest for both ABIs, the service
  shadows it with a 32-bit copy under `/run/aurora-fex-icd` for the life of
  the overlay. This leaves Borealis as the x86-64 driver and preserves the
  guest's i386 driver and API version. The base image stays unchanged.
- alarm-aurora's checks: the drivers are ELF64 x86-64, nothing NEEDs libLLVM,
  libSPIRV-Tools, libsensors or libunwind, and Borealis names the commit.
  dh_strip, dh_makeshlibs and dh_shlibdeps do not run for an Architecture:
  all package, so the guest libraries are neither stripped nor scanned
  (guest code: nothing on the host links it).
- aurora-fex-mesa.service (alarm-aurora's unit) is enabled, as Aurora images
  enable it. alarm-aurora's pacman hook and .install become
  `dh_installsystemd --no-restart-after-upgrade` (stopped in preinst before
  the layer below the overlay is replaced, started in postinst) and a preinst
  check that refuses the upgrade if the overlay is still mounted after the
  stop. The fex-emu trigger then remounts the provider.
- Depends on `libgl1-mesa-dri` and `mesa-vulkan-drivers` of exactly its own
  version (the host mesa, kept in lockstep like alarm-aurora's mesa-aurora
  and vulkan-aurora), mount and util-linux.

Cross attempts: the first stopped at dependency checking (`linux-libc-dev`
is Multi-Arch: foreign, so `:native` cannot be satisfied); the second built
but left the unit out (dh_installsystemd needs `--name` for a
`package.name.service` file); the third built the complete package (12 MB,
about 3.5 minutes).

Missing: the i686 half. Debian build dependencies can only name the host or
build architecture (`:native`), the build root has no i386 foreign
architecture, and the i686 build needs i386 libdrm, expat, zlib, zstd, X11,
xcb, wayland, glvnd, vulkan-loader and libudev development packages. 32-bit
x86 programs under FEX keep their RootFS's own Mesa. Possible ways: a recipe
option for an extra foreign architecture in the build root, or a build that
downloads the signed i386 packages from the snapshot into a private sysroot
(network).

## aurora-flatpak-gl

alarm-aurora's recipe (helper, environment.d and profile.d settings,
build-extension.sh, the manifest and the validators, unchanged except below)
in `debian/gl`. The build installs the aarch64 Freedesktop 25.08 and 26.08
Platform, SDK and LLVM 22 SDK extension from Flathub into a private user
installation, builds org.freedesktop.Platform.GL.aurora with flatpak-builder
for both branches into a local OSTree repository, checks the repository with
alarm-aurora's validator, and ships it in `/usr/share/aurora-flatpak-gl/repo`.
postinst runs `aurora-flatpak-gl enable` (a failure only prints the retry
command), prerm runs `disable`.

Deviations:

- Kind upstream on the mesa-aurora pin instead of native: the manifest's
  Mesa module builds from this source package's orig tarball (the same
  archive and sha256 as sources.json) instead of downloading it again, and
  the version is the host mesa's, so the package depends on
  libgl1-mesa-dri and mesa-vulkan-drivers of exactly that version, as
  alarm-aurora's depends on mesa-aurora and vulkan-aurora. The other
  manifest sources (SPIRV-Headers, SPIRV-Tools, the translator,
  llvm-project's libclc, PyYAML and wayland-protocols) are fetched by
  flatpak-builder at their pinned commits and hashes. Mesa 27 needs
  wayland-protocols 1.50. The 25.08 SDK has 1.48, so both branches build
  the protocol files before Mesa and exclude them from the extension.
  The protocol archive passed its SHA-256 check and a host Meson install
  exposed version 1.50 through pkg-config. An arm64 build is pending.
- flatpak-builder runs with `--jobs` from DEB_BUILD_OPTIONS.

The Aurora Flatpak extension for Freedesktop 25.08 and 26.08 puts only
Mesa's EGL, GLX, GBM and Gallium libraries ahead of bundled copies in
`/app/lib`. Applications keep their other libraries and existing device
permissions. A launcher that sets its own search path or loads a library
by absolute path can still bypass these defaults.

Flatpak ignores system overrides for user-installed apps. At login,
`aurora-flatpak-gl-user.service` copies the four graphics defaults into
the user's global Flatpak overrides. These apply to both install scopes.
Explicit user settings and unsets take precedence. The service removes
only unchanged values it added when the user manager stops. After an
upgrade, start a fresh login session and restart apps. To opt out of the
user defaults, run `systemctl --user mask --now aurora-flatpak-gl-user.service`.

The earlier cross build failed when bubblewrap tried to create a user
namespace inside sbuild's chroot. `scripts/build-package` now builds the
repository outside the chroot and supplies it as a second orig tarball.
Images and Edge records require the matching extension. The revised
package set still needs a native build and image test.

## libva-v4l2-request

Aurora's fork of libva-v4l2_request (aurora-silicon/libva-v4l2_request) at
4781759, which is omacom 4f60c51 plus the AV1 10-bit sequence probe for
backing size (aurora-silicon/libva-v4l2_request#5), with alarm-aurora's three
patches (all apply unchanged: offline test portability, Chrome's AV1 path,
multi-tile AV1), codecs H.264, HEVC, VP9 and AV1 forced on, installed in
Debian's VA driver directory with the `aurora_drv_video.so` alias. The
binary package provides `va-driver`
(libva2 recommends one). Revision 2 publishes the cleanup test PID file
atomically. The arm64 package cross-built on Debian Forky, and all 247
Meson tests selected on the native x86_64 test host passed.

## avd-fw

Open Cortex-M3 firmware for the Apple Video Decoder, built from source with
Debian's clang-22, lld-22 and llvm-22 through the source's `llvm.ini` cross
file and without the host's build flags (alarm-aurora's `!buildflags`).
Every build checks the eight images against alarm-aurora's clang 22 hash
manifest (debian/check-firmware.py, the same list); Debian's clang 22.1.8
reproduces all eight hashes. Images in `/usr/lib/firmware/apple` (mode 644),
the linked ELF files in `/usr/lib/debug/firmware/apple` as in alarm-aurora.
Architecture: all instead of aarch64: the package holds firmware for a
coprocessor, not host code (linux-aurora depends on it by this name).

## fex-emu

Aurora's FEX fork at aa9bc3c5009 with its submodules, alarm-aurora's three
patches (all apply unchanged), built with clang and lld, LTO,
`-DTUNE_CPU=none`, OVERRIDE_VERSION `FEX-2610-aurora-g3ad7fcd`,
plus the separate Steam compatibility tool build ("FEX (Aurora)",
fex-emu-steam, in `/usr/share/steam/compatibilitytools.d/fex-aurora`).
Native arm64 builds also compile standalone `thunkgen` and the 64-bit Vulkan
host (`libvulkan-host.so`, AArch64) and guest (`libvulkan-guest.so`, x86-64)
thunk libraries and ship them inside `fex-emu-steam` at the
`ConfigTemplate.json` paths (`HostThunks` and `GuestThunks`, with `GuestThunks`
excluded from `dh_strip`/`dh_shlibdeps` and both excluded from `dh_makeshlibs`)
so `aurora-fex-vk --check` and SteamLinuxRuntime_4 Vulkan thunking work.

Deviations:

- **fex-emu-config.** FEXConfig is a separate binary package, so fex-emu does
  not pull in Qt 6 through its shared library dependencies (alarm-aurora
  ships it in fex-emu with Qt as an optional dependency, which pacman
  allows; Fedora splits it into fex-emu-utils). It has `Build-Profiles:
  <!cross>`: Qt 6 is not cross-built here.
- **fmt.** Both builds use the bundled fmt 12 (the pinned submodule):
  Debian's libfmt-dev 11.1 fails on FEX's compiled format strings.
  alarm-aurora links Arch's fmt. xxHash is Debian's in native builds (FEX
  bundles it when cross-compiling).
- **RootFS.** alarm-aurora depends on fex-emu-rootfs-arch (the Asahi ALARM
  image) and names it in FEX's missing-RootFS error. Debian has no RootFS
  package, so ROOTFS_PACKAGE is not set (FEX points to FEXRootFSFetcher) and
  there is no dependency. The global config still names
  `/usr/share/fex-emu/RootFS/default.erofs`, and the lower-layer mount unit
  waits for an image there.
- **Global config** in `/etc/fex-emu/Config.json` (a conffile, as
  alarm-aurora's `backup=` makes it) with `/usr/share/fex-emu/Config.json`
  a symlink to it.
- **Helper paths** `/usr/libexec/fex-emu` (fedora-aurora's) instead of
  `/usr/lib/fex-emu`; the drop-in and aurora-fex-provider-up name them.
- **pacman hooks → dpkg triggers.** fex-emu's triggers on
  `/usr/share/fex-emu/RootFS` and `/usr/share/guestos/aurora-fex-mesa-layer`
  run aurora-fex-provider-up (alarm-aurora's 70 and 71 hooks: on install,
  upgrade and removal of an image or of mesa-aurora-fex-guest). postinst and
  postrm are alarm-aurora's .install. dh_installsystemd leaves fex-emu's
  units alone: nothing enables or restarts the lower-layer mount; the
  provider service pulls it in and aurora-fex-provider-up restarts both.
- **aurora-fex-rootfs** also looks for the x86-64 loader and Vulkan driver in
  `usr/lib/x86_64-linux-gnu`, where a Debian or Ubuntu RootFS and Debian's
  mesa-aurora-fex-guest layer keep them.
- README.aurora is rewritten for Debian (apt, the missing RootFS package,
  qemu-user-binfmt).
- Recommends aurora-userpages, mesa-aurora-fex-guest, erofs-utils and
  squashfs-tools (alarm-aurora: optional dependencies; Fedora: Recommends);
  depends on erofsfuse, squashfuse, fuse3 and util-linux.
- FEXCore headers and libFEXCore.so stay in fex-emu, as in alarm-aurora.
- dh_dwz is skipped (clang's DWARF 5).

Cross attempts: the first stopped at configure (debhelper's `-GUnix
Makefiles` against the recipe's `-GNinja`; now `--buildsystem=cmake+ninja`),
the second at its first compile (Debian's fmt 11.1, now the bundled fmt);
the third built (2.5 minutes with 6 jobs). fex-emu has no -dbgsym package:
FEX links its tools with `--gc-sections --strip-all` (its LinkerGC macro).

The submodule checkout is 1.4 GB (vixl alone is 412 MB, the three x86
test-binary repositories about 800 MB), giving a 218 MB orig tarball; the
Debian packages ship none of the test binaries.

## aurora-steam-native and steam

alarm-aurora's split: aurora-steam-native (the launcher, the per-user
installer of Valve's client, Aurora Play, `aurora-fex-vk`, `aurora-core-pin`,
`aurora-core-pinner`, and the `aurora-proton` preparation helpers in
`/usr/lib/aurora-steam-native`) and `steam` (`/usr/bin/steam` from
alarm-aurora/fedora-aurora's template, steam.desktop). Both `/usr/bin/steam`
and `/usr/bin/aurora-play` source `/usr/lib/aurora-steam-native/proton-env`
to take a shared use-lease and prepare `aurora-proton` when installed.
The template's hint for a kernel without 4 KiB pages names Debian's
update-grub. Dependencies mapped to Debian: aurora-proton, aurora-userpages,
fex-emu, fex-emu-rootfs-debian | fex-emu-rootfs, fex-emu-steam, gir1.2-adw-1,
gir1.2-gtk-4.0, libgtk2.0-0t64, libibus-1.0-5, libopenal1, lsof,
mesa-aurora-fex-guest, mesa-vulkan-drivers, python3, python3-gi and util-linux.
The runtime gaming stack, FEX RootFS (`/usr/share/fex-emu/RootFS/default.erofs`),
and Aurora Play's GTK4/Adwaita bindings are required so fresh installs and
upgrades install them even when recommendations are not installed.
Recommends libnotify-bin, mangohud. steam
depends on aurora-gamemode, python3, steam-devices (in Debian testing main,
MIT-licensed `60-steam-input.rules` and `60-steam-vr.rules`) and systemd, and
conflicts with Debian's steam-installer and steam-launcher (same
`/usr/share/applications/steam.desktop`; they are x86 only). Epoch 1, as
alarm-aurora's: steam-devices declares relations on `steam (<< 1.0.0.51-1~)`,
which an unversioned 0+git would match. `debian/steam.postinst` reloads udev,
loads `uinput`, and triggers `uinput` on configure so Steam Input virtual
gamepads work without a reboot.
Build checks validate the generated launchers (`bash -n`, no placeholders left),
the `.desktop` files, all five upstream tests (`test-steam-native4k-launch-env.py`,
`test-offline-installer.py`, `test-aurora-play-settings.py`,
`test-aurora-core-pinner.py`, `test-aurora-fex-vk.py`), and `debian/test-play.py`
and `debian/test-installer.py`.

The arm64 launcher ships `remote-play.so` and `remote-play-va.so` beside the
launch loop. The backend uses the host FFmpeg and VA-API libraries. The build
checks probe isolation, preference for stateful H.264 and driver failure with
`make -C remote-play check`. Live decoding requires a Mac with AVD.

The launcher also ships `steam-shader-cache.so` in the same directory so
Steam can find Borealis single-file caches for Vulkan shader replay. The
launch loop registers `aurora-steamfossilize_arm64.json` per user when the
capture library is available and Steam lacks its own manifest. It also restores
execute permissions for the replay worker and both driver queries on existing installs.
`make -C shader-cache check` tests cache detection and preload isolation.

## aurora-proton

Port of alarm-aurora's and fedora-aurora's `aurora-proton` 11.9 package
(native arm64 build only, `"network": true`, `"cross": false`). During the
native arm64 build, `debian/fetch-inputs.py` fetches and SHA-256-verifies
every pinned upstream archive recorded in `debian/inputs.json` and
`sources.json["aurora-proton"]`: GE-Proton11-9 (source and binary release for
ABI checks), Valve Wine `981e2f0b`, Wine-Staging `6cc805ea`, Vulkan-Docs
`v1.4.357` `vk.xml`/`video.xml`, `llvm-mingw-20261117-ucrt-ubuntu-22.04-aarch64`,
`aurora-silicon/fex` (matched to `fex-emu`'s commit and 10 submodules),
`vkd3d-proton` `bfdb811c` (plus 6 submodules), DXVK `71ec7b5b` and `aurora-steam-native`
(for the nine ntdll patches, both DXVK fixes and all 18 Borealis `vkd3d-*.patch` patches plus GE's swapchain-drain patch).

The build produces and ABI-verifies against GE-Proton11-9's originals:
- Unix `ntdll.so` and ARM64X `ntdll.dll` from the same prepared Wine tree
- `winepulse.so` (8ch cap)
- `win32u.so` (Vulkan VR extension guard)
- `libarm64ecfex.{dll,so}` and `libwow64fex.{dll,so}`
- ARM64X DXVK (D3D8, D3D9, D3D10Core, D3D11 and DXGI) with GE’s ten patches followed by event-query routing and storage allocation fixes
- ARM64X `d3d12.dll` and `d3d12core.dll` (Borealis vkd3d-proton with ROV sample interlock)

Debhelper stripping, dwz, hardening, LTO, makeshlibs and shlibdeps are
disabled so the verified ELF/PE bytes are packaged verbatim; runtime library
dependencies (`libasound2t64`, `libpulse0`, `libudev1`, `libstdc++6`,
`libgcc-s1`, `libc6`) and the Borealis ROV Mesa floor
(`mesa-vulkan-drivers (>= 27.0.0~devel.202612170351.26d1e3a6869)`) are
declared explicitly in `debian/control`. At first launch, `prepare-proton.py`
downloads GE-Proton11-9 per user, verifies its SHA-256, installs all fifteen
verified replacements, applies the build-verified ARM64X import thunk
hotpatches (`arm64x.py`), and prunes uninstalled revisions under the launcher
use lease.

## Build notes

- **Submodules.** `git submodule update --init --recursive` fetches every
  submodule, including FEX's x86 test-binary repositories (about 800 MB)
  that alarm-aurora does not use; sources.json's `extra_sources` lists the
  ten it needs.
- **x86 build host.** mesa-aurora-fex-guest sets `"build_on": "amd64"`: it
  builds on an amd64 machine with `--cross`. Its i686 layer needs an extra
  foreign architecture (i386) in the build root.
- **No user namespaces in builds.** sbuild's unshare backend chroots, so
  bubblewrap cannot run in a build; aurora-flatpak-gl's repository cannot
  be built there (above).
- **Cross builds with LLVM.** Debian's LLVM packages are not cross-
  installable (above); any package that needs host LLVM headers cannot
  cross-build.

## Open questions

- No Debian package provides an x86-64 FEX RootFS image
  (`/usr/share/fex-emu/RootFS/default.erofs`); alarm-aurora uses ALARM's
  fex-emu-rootfs-arch, fedora-aurora Fedora's fex-emu-rootfs-fedora. A
  Debian or Ubuntu x86-64 image package (built with mmdebstrap, with
  graphics_provider.json for Steam) would complete the provider chain.
- qemu-user-binfmt registers qemu for the same x86 binaries; with both
  installed, systemd-binfmt's order decides. Should fex-emu override it, as
  fedora-aurora overrides binfmt-dispatcher?
- The i686 half of mesa-aurora-fex-guest (above).
- Native arm64 builds have not run here: mesa's LLVM tree, Rusticl, lavapipe
  and Mesa's tests, fex-emu-config, libva-v4l2-request's tests.
