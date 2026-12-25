#!/usr/bin/env bash
# Install the pinned desktop agents for deskbench into /opt/data/deskbench (no root, no system changes).
# Idempotent: skips what is already there, always re-verifies pins and checksums. See docs/AGENTS.md.
set -euo pipefail
HERE=$(dirname "$(readlink -f "$0")")
D=/opt/data/deskbench
SRC=$D/agents_src
BIN=$D/agents_bin
R=$D/sysroot
APT=$D/apt
mkdir -p "$SRC" "$BIN" "$D/tmp"

clone_pin() {  # url dir sha
  [ -d "$SRC/$2/.git" ] || git clone -q "$1" "$SRC/$2"
  git -C "$SRC/$2" cat-file -e "$3^{commit}" 2>/dev/null || git -C "$SRC/$2" fetch -q origin
  echo "$2: pinned $3 (checkout HEAD $(git -C "$SRC/$2" rev-parse HEAD))"
  [ "$(git -C "$SRC/$2" rev-parse HEAD)" = "$3" ] || git -C "$SRC/$2" checkout -q "$3"
}

fetch_verify() {  # url file sha256
  [ -f "$2" ] || curl -fsSL -o "$2" "$1"
  echo "$3  $2" | sha256sum -c --quiet - && echo "ok $2"
}

# ---------------------------------------------------------------- NanoSkydive (source, Python venv)
clone_pin https://github.com/TianyuCodings/NanoSkydive NanoSkydive 2b945f06a3acd4b567d4beb5f7590cbd526807ac
if [ ! -x "$BIN/nanoskydive-venv/bin/python" ]; then
  /usr/bin/python3 -m venv "$BIN/nanoskydive-venv"
  # versions from NanoSkydive's uv.lock; pytest only for its offline tests
  "$BIN/nanoskydive-venv/bin/pip" install -q mss==10.2.0 pillow==13.0.0 pytest==9.2.0
fi

# ---------------------------------------------------------------- Freefall (v0.3.0 Linux AppImage, extracted)
clone_pin https://github.com/walidboulanouar/freefall freefall b0e717715a1a4edb1899feff874deb7fb26cf719  # read only
mkdir -p "$BIN/freefall" && cd "$BIN/freefall"
[ -f SHA256SUMS ] || curl -fsSL -o SHA256SUMS https://github.com/walidboulanouar/freefall/releases/download/v0.3.0/SHA256SUMS
fetch_verify https://github.com/walidboulanouar/freefall/releases/download/v0.3.0/Freefall-linux-x86_64.AppImage \
  Freefall-linux-x86_64.AppImage 40750bd353c954faa61611cdf4afc6e819dec972d1028a6199eb9b20e6834327
grep -q 40750bd353c954faa61611cdf4afc6e819dec972d1028a6199eb9b20e6834327 SHA256SUMS
# No FUSE on this host: extract instead of mounting.
[ -x squashfs-root/AppRun ] || { chmod +x Freefall-linux-x86_64.AppImage; ./Freefall-linux-x86_64.AppImage --appimage-extract >/dev/null; }

# ---------------------------------------------------------------- DeskDive (v0.4.2 Linux x86_64 release)
clone_pin https://github.com/lymvista/DeskDive DeskDive c1702349ab7a44d4620791fa909a64d99befdc9c  # read only
mkdir -p "$BIN/deskdive" && cd "$BIN/deskdive"
fetch_verify https://github.com/lymvista/DeskDive/releases/download/v0.4.2/deskdive-x86_64-unknown-linux-gnu.tar.gz \
  deskdive-x86_64-unknown-linux-gnu.tar.gz 6c64b9d9e853a53164dc81fe7acb91f263c5de068c850fa8fd3ecc34d60ca0ec
[ -x deskdive ] || tar xzf deskdive-x86_64-unknown-linux-gnu.tar.gz

# ---------------------------------------------------------------- Debian packages for Freefall's Linux client
# at-spi2-core (bus launcher, registry), libpipewire (the client binary links it; Wayland capture is never used),
# gsettings-desktop-schemas (the launcher reads org.gnome.desktop.interface / a11y). Unpacked into the sysroot.
A=(apt-get -o Dir::State="$APT/state" -o Dir::State::Lists="$APT/lists" -o Dir::Cache="$APT/cache" -o Debug::NoLocking=1)
cd "$APT/debs"
for spec in at-spi2-core=2.56.2-1+deb13u2 libpipewire-0.3-0t64=1.4.2-1 gsettings-desktop-schemas=48.0-1 \
            libglib2.0-0t64=2.84.4-3~deb13u5; do
  name=${spec%%=*}; ver=${spec#*=}
  ls "${name}_"*"_"*.deb >/dev/null 2>&1 || "${A[@]}" download "$spec"
done
dpkg -x at-spi2-core_*.deb "$R"
dpkg -x libpipewire-0.3-0t64_*.deb "$R"
dpkg -x gsettings-desktop-schemas_*.deb "$R"
SCHEMAS=$BIN/freefall/schemas
if [ ! -f "$SCHEMAS/gschemas.compiled" ]; then
  X=$(mktemp -d); dpkg -x libglib2.0-0t64_*.deb "$X"
  mkdir -p "$SCHEMAS"; cp "$R"/usr/share/glib-2.0/schemas/*.xml "$SCHEMAS/"
  LD_LIBRARY_PATH="$X/usr/lib/x86_64-linux-gnu:$R/usr/lib/x86_64-linux-gnu" \
    "$X/usr/lib/x86_64-linux-gnu/glib-2.0/glib-compile-schemas" "$SCHEMAS"
  rm -rf "$X"
fi
gcc -shared -fPIC -O2 -o "$BIN/freefall/pathshim.so" "$HERE/atspi/pathshim.c" -ldl

# ---------------------------------------------------------------- Firefox ESR (only for the browser experiment)
if [ "${WITH_FIREFOX:-0}" = 1 ]; then
  mkdir -p "$BIN/firefox" && cd "$BIN/firefox"
  [ -f firefox-153.9.0esr.tar.xz ] || curl -fsSLO https://download-installer.cdn.mozilla.net/pub/firefox/releases/153.9.0esr/linux-x86_64/en-US/firefox-153.9.0esr.tar.xz
  echo "2d135691dd43cad2fb8a901bd1f2ecfdc4bf549aa18c5993a25df91bbe9d601daf0cf5de540a83ca4e6c5459c68d179cc2fe39b4183dde4994f2c244f6031207  firefox-153.9.0esr.tar.xz" | sha512sum -c --quiet -
  [ -x firefox/firefox ] || tar xJf firefox-153.9.0esr.tar.xz
  mkdir -p firefox/distribution  # skip the first-run Terms of Use dialog and telemetry
  echo '{"policies": {"SkipTermsOfUse": true, "DisableTelemetry": true, "DisableAppUpdate": true, "DisableFirefoxStudies": true, "DontCheckDefaultBrowser": true, "OverrideFirstRunPage": "", "OverridePostUpdatePage": "", "NoDefaultBookmarks": true, "DisablePocket": true, "DisableProfileImport": true, "PasswordManagerEnabled": false, "OfferToSaveLogins": false, "UserMessaging": {"ExtensionRecommendations": false, "FeatureRecommendations": false, "UrlbarInterventions": false, "SkipOnboarding": true, "MoreFromMozilla": false, "FirefoxLabs": false, "Locked": true}}}' > firefox/distribution/policies.json
fi
echo "agents installed"
