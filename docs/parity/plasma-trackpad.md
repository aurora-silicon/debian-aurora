# Force Touch in Plasma

The Touchpad page matches the selected KWin event to a host-controlled
pressure pad. Plasma 6.7 shares its input interface with X11. The X11
backend returns an empty event name and keeps these controls hidden.
KWin translates XF86Info to Qt’s Info key so Overview can receive
Force Click. The shortcut stays in the user’s KDE settings.

Click Level and optional Silent Click use polkit. The helper restores
the saved preferences after local mounts and on HID bind. It uses the
same directory lock and level file as aurora-platform 4814bff71842.

The plasma-desktop 4:6.7.4-2+aurora1 and kwin 4:6.7.4-3+aurora3 source
packages built and unpacked with dpkg-source. A Qt probe against the
patched Wayland backend read the correct event for two devices. The
helper, private D-Bus, Qt controller and offscreen Kirigami tests passed.
Native arm64 builds and physical feedback tests are pending.
