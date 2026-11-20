#!/bin/zsh
# Swift for this Mac's Command Line Tools (no Xcode installed). Two defects of CLT 27 show up once the compiler's module
# caches are gone (found 2026-11-20 after a disk clean-up):
#   * ManifestAPI ships a stale PackageDescription .private.swiftinterface (2024) → every Package.swift fails to link.
#     Fix: SWIFTPM_PD_LIBS → a copy of pm/ without the private interfaces (build/swiftpm-pd/pm, made here if missing).
#   * the macOS 27 SDK's SwiftUI uses macros whose plugin (SwiftUIMacros) only ships with Xcode → build against the
#     macOS 26.5 SDK that the CLT also contain (deployment target stays macOS 14).
# System files are never modified. Usage: scripts/swift.sh build | test | build -c release ...
set -euo pipefail
ROOT=${0:A:h:h}
CLT=/Library/Developer/CommandLineTools
PD=$ROOT/build/swiftpm-pd/pm
if [[ -d $CLT/usr/lib/swift/pm/ManifestAPI && ! -d $PD/ManifestAPI ]]; then
  mkdir -p $PD
  cp -R $CLT/usr/lib/swift/pm/ManifestAPI $CLT/usr/lib/swift/pm/PluginAPI $PD/ 2>/dev/null || true
  find $PD -name '*.private.swiftinterface' -delete
fi
[[ -d $PD/ManifestAPI ]] && export SWIFTPM_PD_LIBS=$PD
if [[ -z ${SDKROOT:-} && ! -e $CLT/usr/lib/swift/host/plugins/libSwiftUIMacros.dylib ]]; then
  for v in 26.5 26 15; do
    if [[ -d $CLT/SDKs/MacOSX$v.sdk ]]; then export SDKROOT=$CLT/SDKs/MacOSX$v.sdk; break; fi
  done
fi
cd $ROOT/app
exec env -u TOOLCHAINS xcrun swift "$@"
