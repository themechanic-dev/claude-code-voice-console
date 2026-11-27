#!/bin/sh
# Builds Voice Console's package for Ubuntu and Debian (amd64): the app in /opt/voice-console laid out as this repository
# is (console/, voice/, probe/spokenly-bridge: the bridge finds the voice two folders up), with a Python environment of
# its own made here for this system's Python, so the package is for systems with the same Python (Ubuntu 26.04: 3.14);
# the command voice-console; the entry among the desktop's applications, with its icon. The parts outside the package
# (the voice bridge in the Claude app, GStreamer, the windows extension…) are put in place by the console's own setup
# window, the first time it opens.
#
#   installer/linux/build-deb.sh [output folder]      (default: installer/out)
set -eu
umask 022  # the package's files: written by root only

here=$(cd "$(dirname "$0")/../.." && pwd)
out=${1:-$here/installer/out}
version=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$here/console/voice_console/__init__.py")
python=$(command -v python3)
pyver=$("$python" -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
root=$stage/root
app=$root/opt/voice-console

echo "Voice Console $version for Python $pyver"
mkdir -p "$app/console" "$app/probe" "$app/voice" "$root/usr/bin" "$root/usr/share/applications" \
         "$root/usr/share/icons/hicolor/scalable/apps" "$root/usr/share/icons/hicolor/256x256/apps" "$root/DEBIAN"

# The app, without what a running console or the tests leave behind.
cp -r "$here/console/voice_console" "$app/console/"
cp "$here/console/requirements.txt" "$app/console/"
find "$app/console" -name __pycache__ -prune -exec rm -rf {} +
# By name, not by pattern: a test file left in the folder would go in (one did, into the Windows Setup, up to 0.46.0).
for file in mouth.cjs speech-text.cjs sample.cjs edge-tts.js; do cp "$here/voice/$file" "$app/voice/"; done
cp -r "$here/voice/node_modules" "$app/voice/"
mkdir "$app/probe/spokenly-bridge"
cp -r "$here/probe/spokenly-bridge/.claude-plugin" "$here/probe/spokenly-bridge/hooks" "$app/probe/spokenly-bridge/"
rm -f "$app/probe/spokenly-bridge/hooks/"*.test.ts

# Its own Python environment. Made here and moved into /opt by the package: run as venv/bin/python, it finds its
# packages beside itself wherever it is.
"$python" -m venv "$app/venv"
ln -sf "/usr/bin/python$pyver" "$app/venv/bin/python3"  # the very Python its packages were made for, not python3's choice
"$app/venv/bin/python" -m pip install --quiet --disable-pip-version-check --no-cache-dir \
    -r "$app/console/requirements.txt"
find "$app/venv" -name __pycache__ -prune -exec rm -rf {} +
rm -f "$app/venv/bin/activate"* "$app/venv/bin/Activate.ps1"

cat > "$root/usr/bin/voice-console" <<'LAUNCHER_EOF_7731'
#!/bin/sh
# Voice Console, from its package.
cd /opt/voice-console/console && exec /opt/voice-console/venv/bin/python -m voice_console "$@"
LAUNCHER_EOF_7731
chmod 755 "$root/usr/bin/voice-console"

cp "$here/console/voice_console/icons/voice-console.svg" "$root/usr/share/icons/hicolor/scalable/apps/"
cp "$here/console/voice_console/icons/voice-console.png" "$root/usr/share/icons/hicolor/256x256/apps/"
cat > "$root/usr/share/applications/store.themechanic.VoiceConsole.desktop" <<'ENTRY_EOF_7731'
[Desktop Entry]
Type=Application
Name=Voice Console
Comment=Talk to Claude by voice, here and from your phone
Exec=/opt/voice-console/venv/bin/python -m voice_console
Path=/opt/voice-console/console
Icon=voice-console
StartupWMClass=Voice Console
Terminal=false
Categories=Utility;Accessibility;
StartupNotify=false
ENTRY_EOF_7731

size=$(du -sk "$root" | cut -f1)
cat > "$root/DEBIAN/control" <<CONTROL_EOF_7731
Package: voice-console
Version: $version
Section: sound
Priority: optional
Architecture: amd64
Maintainer: The Mechanic <themechanic.store>
Installed-Size: $size
Depends: python$pyver, nodejs, libxcb-cursor0, libxcb-icccm4, libxcb-keysyms1, libxkbcommon-x11-0, libglib2.0-bin
Recommends: pipewire-bin, wireplumber, pkexec, gstreamer1.0-tools, gstreamer1.0-plugins-good, gstreamer1.0-plugins-bad, gstreamer1.0-libav
Homepage: https://themechanic.store
Description: Talk to Claude by voice, here and from your phone
 Voice Console shows which Claude chat is on air, reads Claude's answers aloud,
 lets you talk to it with a key, with "Hey Jarvis" or from your phone, and
 plays a full screen stage with the voices, subtitles and instruments.
 Its setup window, the first time it opens, puts the rest in place: the voice
 bridge in the Claude app, GStreamer, the windows extension and the phone link.
CONTROL_EOF_7731

cat > "$root/DEBIAN/postinst" <<'POSTINST_EOF_7731'
#!/bin/sh
set -e
command -v update-desktop-database >/dev/null && update-desktop-database -q /usr/share/applications || true
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -t /usr/share/icons/hicolor || true
exit 0
POSTINST_EOF_7731
chmod 755 "$root/DEBIAN/postinst"

mkdir -p "$out"
deb="$out/voice-console_${version}_amd64.deb"
dpkg-deb --root-owner-group -Zxz --build "$root" "$deb" >/dev/null
echo "$deb"
ls -l "$deb"
