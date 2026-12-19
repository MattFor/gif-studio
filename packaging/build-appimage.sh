#!/usr/bin/env bash
# Build a self-contained Linux x86_64 AppImage (plus .zsync) for GIF Studio.
# Intended for Ubuntu 22.04+ (glibc >= 2.35) or any Linux build host with PyInstaller and zsyncmake.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

OUT_DIR="${OUT_DIR:-$ROOT/dist}"
WORK_DIR="${WORK_DIR:-$ROOT/build/appimage}"
APPDIR="$WORK_DIR/AppDir"
UPDATE_INFORMATION="${UPDATE_INFORMATION:-gh-releases-zsync|MattFor|gif-studio|latest|GIF-Studio-x86_64.AppImage.zsync}"

rm -rf "$WORK_DIR"
mkdir -p "$WORK_DIR" "$OUT_DIR" "$APPDIR/usr/bin" "$APPDIR/usr/lib" \
    "$APPDIR/usr/share/applications" "$APPDIR/usr/share/metainfo" \
    "$APPDIR/usr/share/icons/hicolor/scalable/apps" \
    "$APPDIR/usr/share/icons/hicolor/256x256/apps"

# 1. Bundle Python, Tcl/Tk, Pillow, and gif_studio with PyInstaller
pyinstaller \
    --noconfirm \
    --clean \
    --onedir \
    --name gif-studio \
    --paths "$ROOT/src" \
    --distpath "$WORK_DIR/pyi-dist" \
    --workpath "$WORK_DIR/pyi-work" \
    --specpath "$WORK_DIR" \
    --hidden-import PIL._tkinter_finder \
    --add-data "$ROOT/data/gif-studio.png:data" \
    "$ROOT/src/gif_studio/__main__.py"

cp -a "$WORK_DIR/pyi-dist/gif-studio" "$APPDIR/usr/lib/gif-studio"

# Drop AppImage-excludelist host libs so fontconfig and X11 match the user's distro (keep hashed Pillow wheels)
for lib in \
    libfontconfig.so.1 \
    libfreetype.so.6 \
    libX11.so.6 \
    libXext.so.6 \
    libXrender.so.1 \
    libXau.so.6 \
    libXdmcp.so.6 \
    libexpat.so.1 \
    libuuid.so.1 \
    libz.so.1 \
    libgcc_s.so.1 \
    libstdc++.so.6; do
    rm -f "$APPDIR/usr/lib/gif-studio/_internal/$lib"
done

cat >"$APPDIR/usr/bin/gif-studio" <<'EOF'
#!/usr/bin/env bash
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec "$HERE/lib/gif-studio/gif-studio" "$@"
EOF
chmod +x "$APPDIR/usr/bin/gif-studio"

# Optional: bundle yt-dlp standalone binary when present in $WORK_DIR/extra-bin
if [ -d "$WORK_DIR/extra-bin" ]; then
    cp -a "$WORK_DIR/extra-bin"/. "$APPDIR/usr/bin/"
fi

# 2. Desktop entry, AppStream metadata, and icons
cp "$ROOT/data/io.github.mattfor.gif-studio.desktop" "$APPDIR/usr/share/applications/"
cp "$ROOT/data/io.github.mattfor.gif-studio.desktop" "$APPDIR/io.github.mattfor.gif-studio.desktop"
cp "$ROOT/data/io.github.mattfor.gif-studio.metainfo.xml" "$APPDIR/usr/share/metainfo/"
cp "$ROOT/data/gif-studio.svg" "$APPDIR/usr/share/icons/hicolor/scalable/apps/gif-studio.svg"
cp "$ROOT/data/gif-studio.png" "$APPDIR/usr/share/icons/hicolor/256x256/apps/gif-studio.png"
cp "$ROOT/data/gif-studio.png" "$APPDIR/gif-studio.png"
ln -sf gif-studio.png "$APPDIR/.DirIcon"

cat >"$APPDIR/AppRun" <<'EOF'
#!/usr/bin/env bash
set -e
HERE="$(dirname "$(readlink -f "${0}")")"
export APPDIR="$HERE"
export PATH="$HERE/usr/bin${PATH:+:$PATH}"
exec "$HERE/usr/lib/gif-studio/gif-studio" "$@"
EOF
chmod +x "$APPDIR/AppRun"

# 3. Download and verify the pinned appimagetool and type2 runtime
TOOLS_DIR="$WORK_DIR/tools"
mkdir -p "$TOOLS_DIR"
(
    cd "$TOOLS_DIR"
    url="https://github.com"
    curl -fsSLO "$url/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage"
    curl -fsSLO "$url/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64"
    sha256sum -c - <<'EOF'
ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0  appimagetool-x86_64.AppImage
2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d  runtime-x86_64
EOF
    chmod +x appimagetool-x86_64.AppImage
)

# 4. Pack AppImage and .zsync inside OUT_DIR so zsync records the published filename
(
    cd "$OUT_DIR"
    ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 "$TOOLS_DIR/appimagetool-x86_64.AppImage" \
        --runtime-file "$TOOLS_DIR/runtime-x86_64" \
        -u "$UPDATE_INFORMATION" \
        "$APPDIR" \
        GIF-Studio-x86_64.AppImage
    test -s GIF-Studio-x86_64.AppImage
    test -s GIF-Studio-x86_64.AppImage.zsync
    [ "$(env -u APPIMAGE_EXTRACT_AND_RUN ./GIF-Studio-x86_64.AppImage --appimage-updateinformation)" = "$UPDATE_INFORMATION" ]
    APPIMAGE_EXTRACT_AND_RUN=1 ./GIF-Studio-x86_64.AppImage --version
    APPIMAGE_EXTRACT_AND_RUN=1 ./GIF-Studio-x86_64.AppImage --list-presets >/dev/null
    if command -v xvfb-run >/dev/null 2>&1; then
        xvfb-run -a env APPIMAGE_EXTRACT_AND_RUN=1 GIF_STUDIO_SMOKE_EXIT=1 ./GIF-Studio-x86_64.AppImage
        # The viewer paints a GIF and an animated WebP, so the bundle carries both decoders
        "${PYTHON:-python3}" "$ROOT/packaging/smoke-images.py" "$WORK_DIR/smoke" >/dev/null
        for img in "$WORK_DIR/smoke/smoke.gif" "$WORK_DIR/smoke/smoke.webp"; do
            xvfb-run -a env APPIMAGE_EXTRACT_AND_RUN=1 GIF_STUDIO_SMOKE_EXIT=1 ./GIF-Studio-x86_64.AppImage "$img"
        done
    fi
)

echo "Built $OUT_DIR/GIF-Studio-x86_64.AppImage"
