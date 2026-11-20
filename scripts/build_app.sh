#!/bin/zsh
# Build ATLAS.app: SwiftUI front end + atlas-vision helper + Python engine with its own venv.
set -euo pipefail
ROOT=${0:A:h:h}
SWIFT=${0:A:h}/swift.sh      # CLT workarounds (see swift.sh)
PY=${ATLAS_PYTHON:-/Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13}
OUT=${1:-$ROOT/build}
APP=$OUT/ATLAS.app

echo "→ Building Swift targets (release)"
cd $ROOT/app
$SWIFT build -c release --product ATLAS
$SWIFT build -c release --product atlas-vision
BIN=$($SWIFT build -c release --show-bin-path 2>/dev/null | tail -1)

echo "→ Assembling $APP"
rm -rf $APP
mkdir -p $APP/Contents/{MacOS,Resources}
cp $BIN/ATLAS $APP/Contents/MacOS/ATLAS
cp $BIN/atlas-vision $APP/Contents/MacOS/atlas-vision
cp -R $BIN/ATLAS_ATLAS.bundle $APP/Contents/Resources/
cp $ROOT/app/Resources/AppIcon.icns $APP/Contents/Resources/ 2>/dev/null || true
mkdir -p $APP/Contents/Resources/de.lproj        # German app: system menus and standard dialogs in German too
printf '"CFBundleName" = "ATLAS";\n' > $APP/Contents/Resources/de.lproj/InfoPlist.strings
cat > $APP/Contents/Info.plist <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>ATLAS</string>
  <key>CFBundleDevelopmentRegion</key><string>de</string>
  <key>CFBundleLocalizations</key><array><string>de</string></array>
  <key>CFBundleDisplayName</key><string>ATLAS</string>
  <key>CFBundleIdentifier</key><string>local.atlas.university</string>
  <key>CFBundleExecutable</key><string>ATLAS</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>0.1.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.education</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSPrincipalClass</key><string>NSApplication</string>
  <key>NSSupportsAutomaticTermination</key><false/>
</dict></plist>
PLIST

echo "→ Installing engine + Python environment"
mkdir -p $APP/Contents/Resources/engine
rsync -a --exclude '__pycache__' --exclude '.venv' --exclude 'tests' --exclude '.pytest_cache' $ROOT/engine/ $APP/Contents/Resources/engine/
$PY -m venv $APP/Contents/Resources/engine/.venv
$APP/Contents/Resources/engine/.venv/bin/pip install -q --upgrade pip
$APP/Contents/Resources/engine/.venv/bin/pip install -q fastapi uvicorn httpx pymupdf numpy pillow beautifulsoup4 lxml python-multipart onnxruntime tokenizers

codesign --force --deep --sign - $APP 2>/dev/null || true
echo "✓ Built $APP"
