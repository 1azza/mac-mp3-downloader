#!/bin/bash
# MP3 Downloader installer for macOS (Intel and Apple Silicon).
#
# Run in Terminal:
#   curl -fsSL https://raw.githubusercontent.com/1azza/mac-mp3-downloader/main/install.sh | bash
#
# Needs no developer tools, no Homebrew and no admin password. Everything
# (Python, yt-dlp, ffmpeg, deno) goes inside one app: "MP3 Downloader.app".
# Run it again at any time to repair or update.

set -euo pipefail

APP_NAME="MP3 Downloader"
REPO_RAW="${REPO_RAW:-https://raw.githubusercontent.com/1azza/mac-mp3-downloader/main}"

# Pinned, tested versions. yt-dlp itself is always the newest (YouTube changes often).
PY_TAG="20261201"
PY_VER="3.12.16"
FFMPEG_TAG="b6.1.1"
DENO_TAG="v2.9.8"

bold() { printf '\033[1m%s\033[0m\n' "$*"; }
ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
die()  { printf '\n\033[31mInstall failed:\033[0m %s\n' "$*" >&2; exit 1; }

fetch() { # fetch URL OUTFILE
  local url="$1" out="$2" attempt
  for attempt in 1 2 3 4; do
    if curl -fL --connect-timeout 20 --retry 3 --retry-delay 2 -sS -o "$out" "$url"; then
      [ -s "$out" ] && return 0
    fi
    warn "download attempt $attempt failed, retrying: $url"
    sleep $((attempt * 2))
  done
  return 1
}

# ---------------------------------------------------------------- checks
[ "$(uname -s)" = "Darwin" ] || die "this installer is for macOS only."

MACOS_VER="$(sw_vers -productVersion)"
MACOS_MAJOR="${MACOS_VER%%.*}"
MACOS_MINOR="$(echo "$MACOS_VER" | cut -d. -f2)"
if [ "$MACOS_MAJOR" -lt 11 ] && { [ "$MACOS_MAJOR" -lt 10 ] || [ "$MACOS_MINOR" -lt 15 ]; }; then
  die "macOS $MACOS_VER is too old. Please update to macOS 10.15 Catalina or newer."
fi

# Real hardware, even if Terminal is running under Rosetta.
if [ "$(sysctl -n hw.optional.arm64 2>/dev/null || echo 0)" = "1" ]; then
  ARCH="arm64"; PY_ARCH="aarch64"; FF_ARCH="arm64"; DENO_ARCH="aarch64"
else
  ARCH="x86_64"; PY_ARCH="x86_64"; FF_ARCH="x64"; DENO_ARCH="x86_64"
fi

if [ -n "${INSTALL_DIR:-}" ]; then
  :
elif [ -w /Applications ]; then
  INSTALL_DIR="/Applications"
else
  INSTALL_DIR="$HOME/Applications"
fi
mkdir -p "$INSTALL_DIR"
APP="$INSTALL_DIR/$APP_NAME.app"

bold "Installing $APP_NAME"
echo "  macOS $MACOS_VER, $ARCH, into $INSTALL_DIR"

# Close a running copy so files are not replaced under it.
pkill -f "$APP_NAME.app/Contents/Resources/app.py" 2>/dev/null || true

WORK="$(mktemp -d "${TMPDIR:-/tmp}/mp3dl-install.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
STAGE="$WORK/$APP_NAME.app"
RES="$STAGE/Contents/Resources"
mkdir -p "$STAGE/Contents/MacOS" "$RES/bin"

# ---------------------------------------------------------------- python
bold "1/5  Python $PY_VER (with the window toolkit)"
PY_URL="https://github.com/astral-sh/python-build-standalone/releases/download/${PY_TAG}/cpython-${PY_VER}+${PY_TAG}-${PY_ARCH}-apple-darwin-install_only.tar.gz"
fetch "$PY_URL" "$WORK/python.tar.gz" || die "could not download Python. Check the internet connection and try again."
tar -xzf "$WORK/python.tar.gz" -C "$RES" || die "could not unpack Python."
PY="$RES/python/bin/python3"
"$PY" -c 'import ssl, tkinter, _tkinter; tkinter.Tcl()' >/dev/null 2>&1 || die "the bundled Python does not work on this Mac."
ok "Python $("$PY" -c 'import sys; print(sys.version.split()[0])')"

# ---------------------------------------------------------------- yt-dlp
bold "2/5  yt-dlp (newest)"
"$PY" -m pip install --quiet --disable-pip-version-check --no-warn-script-location --upgrade "yt-dlp[default]" \
  || "$PY" -m pip install --quiet --disable-pip-version-check --no-warn-script-location --upgrade yt-dlp \
  || die "could not install yt-dlp."
ok "yt-dlp $("$PY" -m yt_dlp --version)"

# ---------------------------------------------------------------- ffmpeg
bold "3/5  ffmpeg (audio converter)"
FF_BASE="https://github.com/eugeneware/ffmpeg-static/releases/download/${FFMPEG_TAG}"
ffmpeg_ok() { "$RES/bin/ffmpeg" -hide_banner -version >/dev/null 2>&1 && "$RES/bin/ffprobe" -hide_banner -version >/dev/null 2>&1; }
for tool in ffmpeg ffprobe; do
  if fetch "$FF_BASE/${tool}-darwin-${FF_ARCH}.gz" "$WORK/$tool.gz"; then
    gunzip -c "$WORK/$tool.gz" > "$RES/bin/$tool" && chmod +x "$RES/bin/$tool"
  fi
done
if ! ffmpeg_ok; then
  warn "first ffmpeg source failed, trying a second one"
  MR_ARCH="$([ "$ARCH" = arm64 ] && echo arm64 || echo amd64)"
  for tool in ffmpeg ffprobe; do
    fetch "https://ffmpeg.martin-riedl.de/redirect/latest/macos/${MR_ARCH}/release/${tool}.zip" "$WORK/$tool.zip" \
      && unzip -o -q "$WORK/$tool.zip" -d "$RES/bin" && chmod +x "$RES/bin/$tool"
  done
fi
ffmpeg_ok || die "ffmpeg does not run on this Mac."
ok "$("$RES/bin/ffmpeg" -hide_banner -version | head -1 | cut -d' ' -f1-3)"

# ---------------------------------------------------------------- deno
bold "4/5  deno (needed by yt-dlp for YouTube)"
if fetch "https://github.com/denoland/deno/releases/download/${DENO_TAG}/deno-${DENO_ARCH}-apple-darwin.zip" "$WORK/deno.zip" \
   && unzip -o -q "$WORK/deno.zip" -d "$RES/bin" && chmod +x "$RES/bin/deno" \
   && "$RES/bin/deno" --version >/dev/null 2>&1; then
  ok "$("$RES/bin/deno" --version | head -1)"
else
  rm -f "$RES/bin/deno"
  warn "deno could not be installed; most YouTube downloads still work without it."
fi

# ---------------------------------------------------------------- app
bold "5/5  Building the app"
SCRIPT_DIR=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
  SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi
if [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/app.py" ]; then
  cp "$SCRIPT_DIR/app.py" "$RES/app.py"
else
  fetch "$REPO_RAW/app.py" "$RES/app.py" || die "could not download the app."
fi
"$PY" -m py_compile "$RES/app.py" || die "the app file is damaged; please run the installer again."

cat > "$STAGE/Contents/MacOS/$APP_NAME" <<'LAUNCHER'
#!/bin/bash
HERE="$(cd "$(dirname "$0")/.." && pwd)"
LOG_DIR="$HOME/Library/Logs"
mkdir -p "$LOG_DIR"
export PATH="$HERE/Resources/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export PYTHONIOENCODING=utf-8 LANG="${LANG:-en_US.UTF-8}" LC_ALL="${LC_ALL:-en_US.UTF-8}"
exec "$HERE/Resources/python/bin/python3" "$HERE/Resources/app.py" "$@" >>"$LOG_DIR/MP3 Downloader.log" 2>&1
LAUNCHER
chmod +x "$STAGE/Contents/MacOS/$APP_NAME"

cat > "$STAGE/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>$APP_NAME</string>
  <key>CFBundleDisplayName</key><string>$APP_NAME</string>
  <key>CFBundleExecutable</key><string>$APP_NAME</string>
  <key>CFBundleIdentifier</key><string>io.github.1azza.mp3downloader</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>LSMinimumSystemVersion</key><string>10.15</string>
  <key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
PLIST

# Icon: a system music icon, if this macOS has one (purely cosmetic).
for icon in \
  "/System/Library/CoreServices/CoreTypes.bundle/Contents/Resources/ToolbarMusicFolderIcon.icns" \
  "/System/Library/CoreServices/CoreTypes.bundle/Contents/Resources/MusicFolderIcon.icns"; do
  if [ -f "$icon" ]; then cp "$icon" "$RES/AppIcon.icns"; break; fi
done

# Apple Silicon refuses to run unsigned programs; give any that lack a signature a local one.
if command -v codesign >/dev/null 2>&1; then
  while IFS= read -r -d '' f; do
    if file "$f" 2>/dev/null | grep -q 'Mach-O' && ! codesign -v "$f" >/dev/null 2>&1; then
      codesign --force --sign - "$f" >/dev/null 2>&1 || warn "could not sign $(basename "$f")"
    fi
  done < <(find "$RES/bin" "$RES/python/bin" -type f -print0)
fi

# Swap the new app into place.
rm -rf "$APP"
mv "$STAGE" "$APP"
xattr -dr com.apple.quarantine "$APP" 2>/dev/null || true
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$APP" >/dev/null 2>&1 || true
ok "installed $APP"

echo
bold "Done! Open \"$APP_NAME\" from Launchpad, Spotlight (Cmd+Space) or $INSTALL_DIR."
if [ -z "${NO_OPEN:-}" ]; then
  open "$APP" || true
fi
