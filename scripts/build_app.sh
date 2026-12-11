#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

PACKAGE_ZIP=false
for arg in "$@"; do
    case "$arg" in
        --zip|--package)
            PACKAGE_ZIP=true
            ;;
        -h|--help)
            echo "Usage: $0 [--zip|--package]"
            echo "  (default)        Builds standalone 'Rekordbox Collection Manager.app' in dist/"
            echo "  --zip, --package Additionally creates a compressed .zip release archive"
            exit 0
            ;;
        *)
            echo "⚠️  Unknown argument: $arg (ignored)" >&2
            ;;
    esac
done

check_binary_leaks() {
    local target="$1"
    local self_id=""
    self_id="$(otool -D "$target" 2>/dev/null | tail -n +2 | tr -d '[:space:]' || true)"

    local deps
    deps="$(otool -L "$target" | tail -n +2 | sed -E 's/^[[:space:]]+//; s/ \(compatibility version.*$//')"

    local leaked=""
    while IFS= read -r dep; do
        [ -z "$dep" ] && continue
        if [ -n "$self_id" ] && [ "$dep" = "$self_id" ]; then
            continue
        fi
        case "$dep" in
            */.venv/*|/Users/*|/opt/homebrew/*|/usr/local/*)
                leaked+=$'\n'"   • $target -> $dep"
                ;;
        esac
    done <<< "$deps"

    if [ -n "$leaked" ]; then
        printf '%s' "$leaked"
        return 1
    fi
    return 0
}

echo "🔨 Building standalone macOS App Bundle for Rekordbox Collection Manager..."

# 1. Generate icon.icns if needed
if [ ! -f "$PROJECT_ROOT/assets/icon.icns" ] && [ -f "$PROJECT_ROOT/assets/icon.png" ]; then
    echo "🎨 Generating Apple Icon (icon.icns)..."
    ICONSET="$PROJECT_ROOT/assets/icon.iconset"
    mkdir -p "$ICONSET"
    sips -z 16 16     "$PROJECT_ROOT/assets/icon.png" --out "$ICONSET/icon_16x16.png" > /dev/null 2>&1
    sips -z 32 32     "$PROJECT_ROOT/assets/icon.png" --out "$ICONSET/icon_16x16@2x.png" > /dev/null 2>&1
    sips -z 32 32     "$PROJECT_ROOT/assets/icon.png" --out "$ICONSET/icon_32x32.png" > /dev/null 2>&1
    sips -z 64 64     "$PROJECT_ROOT/assets/icon.png" --out "$ICONSET/icon_32x32@2x.png" > /dev/null 2>&1
    sips -z 128 128   "$PROJECT_ROOT/assets/icon.png" --out "$ICONSET/icon_128x128.png" > /dev/null 2>&1
    sips -z 256 256   "$PROJECT_ROOT/assets/icon.png" --out "$ICONSET/icon_128x128@2x.png" > /dev/null 2>&1
    sips -z 256 256   "$PROJECT_ROOT/assets/icon.png" --out "$ICONSET/icon_256x256.png" > /dev/null 2>&1
    sips -z 512 512   "$PROJECT_ROOT/assets/icon.png" --out "$ICONSET/icon_256x256@2x.png" > /dev/null 2>&1
    sips -z 512 512   "$PROJECT_ROOT/assets/icon.png" --out "$ICONSET/icon_512x512.png" > /dev/null 2>&1
    sips -z 1024 1024 "$PROJECT_ROOT/assets/icon.png" --out "$ICONSET/icon_512x512@2x.png" > /dev/null 2>&1
    iconutil -c icns "$ICONSET" -o "$PROJECT_ROOT/assets/icon.icns"
    rm -rf "$ICONSET"
fi
rm -rf "$PROJECT_ROOT/assets/icon.iconset"

# 2. Extract Application Version
APP_VERSION="${APP_VERSION:-$(grep -m 1 '^version = ' "$PROJECT_ROOT/pyproject.toml" | cut -d '"' -f 2)}"
if [ -z "$APP_VERSION" ]; then
    APP_VERSION="0.20.0"
fi

# 3. Compile Standalone Bundle via PyInstaller
echo "📦 Compiling standalone Python & PySide6 bundle via PyInstaller..."
cd "$PROJECT_ROOT"
uv run pyinstaller --noconfirm "$SCRIPT_DIR/rekordbox_manager.spec"

# Clean up PyInstaller intermediate raw folder if present
rm -rf "$PROJECT_ROOT/dist/Rekordbox Collection Manager"

APP_DIR="$PROJECT_ROOT/dist/Rekordbox Collection Manager.app"

if [ ! -d "$APP_DIR" ]; then
    echo "❌ Error: App bundle was not created at $APP_DIR" >&2
    exit 1
fi

# 4. Ad-hoc Code Sign & Verify App Bundle
echo "🔏 Code signing app bundle..."
codesign --force --deep -s - "$APP_DIR"
echo "🔍 Verifying bundle code signature..."
codesign --verify --deep --strict "$APP_DIR"

# 5. Check for Local Dependency Leaks via otool -L
echo "🔬 Checking Mach-O binaries for local dependency leaks..."
MAIN_BIN="$APP_DIR/Contents/MacOS/Rekordbox Collection Manager"
if [ ! -f "$MAIN_BIN" ]; then
    echo "❌ Error: Main executable not found at $MAIN_BIN" >&2
    exit 1
fi

ALL_LEAKS=""
if ! leak_out="$(check_binary_leaks "$MAIN_BIN")"; then
    ALL_LEAKS+="$leak_out"
fi

FRAMEWORKS_DIR="$APP_DIR/Contents/Frameworks"
if [ -d "$FRAMEWORKS_DIR" ]; then
    while IFS= read -r -d '' lib; do
        if ! leak_out="$(check_binary_leaks "$lib")"; then
            ALL_LEAKS+="$leak_out"
        fi
    done < <(find "$FRAMEWORKS_DIR" -type f \( -name "*.dylib" -o -name "*.so" \) -print0)
fi

if [ -n "$ALL_LEAKS" ]; then
    echo "❌ Error: Detected local dependency leak(s) in standalone bundle:${ALL_LEAKS}" >&2
    exit 1
fi

APP_SIZE=$(du -sh "$APP_DIR" | cut -f1)

# 6. Package Distributable Zip Archive (Optional)
if [ "$PACKAGE_ZIP" = true ]; then
    ZIP_NAME="Rekordbox-Collection-Manager-v${APP_VERSION}-macOS-arm64.zip"
    ZIP_PATH="$PROJECT_ROOT/dist/$ZIP_NAME"
    echo "🗜️  Archiving bundle with ditto ($ZIP_NAME)..."
    rm -f "$ZIP_PATH"
    ditto -c -k --sequesterRsrc --keepParent "$APP_DIR" "$ZIP_PATH"
    ZIP_SIZE=$(du -sh "$ZIP_PATH" | cut -f1)
fi

echo ""
echo "✅ Standalone App bundle successfully built:"
echo "   • Bundle:  $APP_DIR ($APP_SIZE)"
if [ "$PACKAGE_ZIP" = true ]; then
    echo "   • Archive: $ZIP_PATH ($ZIP_SIZE)"
fi
echo ""
echo "🚀 Portable Distribution:"
echo "   • To install locally: cp -R \"$APP_DIR\" /Applications/"
if [ "$PACKAGE_ZIP" = true ]; then
    echo "   • To test on another Mac: unzip $ZIP_NAME and open"
else
    echo "   • To package a release zip: ./scripts/build_app.sh --package"
fi
