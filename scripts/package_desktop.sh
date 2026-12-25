#!/usr/bin/env bash
# Build Neo's installers for this computer's platform.
#
# Steps: freeze the backend, smoke-test it, draw the icons, build the Electron
# app with electron-builder, and copy the installers into ./release with stable
# names. Run from a virtualenv with the project installed (make install-dev).
set -euo pipefail
cd "$(dirname "$0")/.."

PY="${PY:-python}"
command -v node >/dev/null || { echo "Node.js 20+ is required: https://nodejs.org"; exit 1; }

case "$(uname -s)-$(uname -m)" in
  Darwin-arm64)  label="macos-arm64"; targets="--mac dmg --arm64" ;;
  Darwin-*)      label="macos-x64";   targets="--mac dmg --x64" ;;
  MINGW*|MSYS*|CYGWIN*) label="windows-x64"; targets="--win nsis msi --x64" ;;
  *) echo "Neo's installers are built for macOS and Windows only."; exit 1 ;;
esac
suffix=""; [[ "$label" == windows* ]] && suffix=".exe"

echo "==> Backend"
"$PY" -m pip install --quiet "pyinstaller>=6.10" pillow
"$PY" packaging/backend/build_sidecar.py
"$PY" packaging/backend/smoke_test.py "apps/desktop/resources/backend/privia-backend/privia-backend${suffix}"

echo "==> Desktop UI and shell"
(cd apps/desktop && (npm ci --no-audit --no-fund || npm install --no-audit --no-fund))
"$PY" scripts/make_icons.py
(cd apps/desktop && npm run build && npm run build:electron)

echo "==> Installers ($targets)"
# shellcheck disable=SC2086
(cd apps/desktop && npx electron-builder --config electron-builder.config.cjs --publish never $targets)
"$PY" packaging/collect_artifacts.py --label "$label"

echo ""
echo "Installers are in ./release"
