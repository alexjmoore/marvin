#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
FIRMWARE_DIR="$REPO_DIR/firmware"

IDF_DIR="${IDF_PATH:-$HOME/esp/esp-idf}"
IDF_VERSION="${IDF_VERSION:-v5.3.2}"
SERIAL_PORT="${MARVIN_SERIAL_PORT:-/dev/ttyACM0}"
INSTALL_ONLY="false"

usage() {
  cat <<'EOF'
Usage: scripts/setup_esp_idf.sh [--install-only] [--idf-dir DIR] [--idf-version TAG] [--port DEV]

Installs ESP-IDF v5.3+ into ~/esp/esp-idf (if not already present), sets target
esp32s3, builds firmware/ for M5Stack CoreS3, and prints flash/monitor commands.

Options:
  --install-only       Install ESP-IDF only without building firmware/
  --idf-dir DIR        ESP-IDF checkout directory (default: ~/esp/esp-idf or $IDF_PATH)
  --idf-version TAG    ESP-IDF git tag/branch to clone if missing (default: v5.3.2)
  --port DEV           Serial port for flash/monitor instructions (default: /dev/ttyACM0)
  -h, --help           Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --install-only) INSTALL_ONLY="true"; shift ;;
    --idf-dir)      IDF_DIR="$2"; shift 2 ;;
    --idf-version)  IDF_VERSION="$2"; shift 2 ;;
    --port)         SERIAL_PORT="$2"; shift 2 ;;
    -h|--help)      usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage; exit 1 ;;
  esac
done

for tool in git python3; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "Error: required tool '$tool' not found in PATH." >&2
    exit 1
  fi
done

if [[ ! -f "$IDF_DIR/export.sh" ]]; then
  echo "==> Installing ESP-IDF (${IDF_VERSION}) into $IDF_DIR..."
  mkdir -p "$(dirname "$IDF_DIR")"
  git clone -b "$IDF_VERSION" --depth 1 --recursive \
    https://github.com/espressif/esp-idf.git "$IDF_DIR"
  "$IDF_DIR/install.sh" esp32s3
else
  echo "==> Found existing ESP-IDF at $IDF_DIR"
fi

echo "==> Sourcing ESP-IDF environment..."
# shellcheck source=/dev/null
source "$IDF_DIR/export.sh"

if [[ "$INSTALL_ONLY" == "true" ]]; then
  echo "==> ESP-IDF installation complete (--install-only)."
  exit 0
fi

if [[ ! -f "$FIRMWARE_DIR/CMakeLists.txt" ]]; then
  echo "Error: firmware/CMakeLists.txt not found at $FIRMWARE_DIR" >&2
  exit 1
fi

echo "==> Building Marvin firmware for esp32s3 in $FIRMWARE_DIR..."
pushd "$FIRMWARE_DIR" >/dev/null
idf.py set-target esp32s3
idf.py build
popd >/dev/null

cat <<EOF

Firmware build succeeded!

Next steps to flash M5Stack CoreS3 over USB-C (${SERIAL_PORT}):
  1. Connect M5Stack CoreS3 via USB-C. (On Linux, ensure your user is in the
     'dialout' or 'uucp' group if permission is denied on ${SERIAL_PORT}.)
  2. Source ESP-IDF and flash + open serial monitor:
       source "$IDF_DIR/export.sh"
       cd "$FIRMWARE_DIR"
       idf.py -p "$SERIAL_PORT" flash monitor
  3. Exit monitor anytime with Ctrl+].
  4. Unplug USB-C (or leave plugged in for charging) — Marvin communicates
     exclusively over BLE as "Marvin-CoreS3".
EOF
