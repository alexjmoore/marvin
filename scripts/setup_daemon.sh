#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
DAEMON_DIR="$REPO_DIR/daemon"
VENV_DIR="$DAEMON_DIR/.venv"
VOICE_DIR="${MARVIN_VOICE_DIR:-$HOME/.local/share/marvin/voices}"

VOICE_NAME="en_US-lessac-medium"
VOICE_BASE_URL="https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_US/lessac/medium"
SKIP_VOICE="false"

usage() {
  cat <<'EOF'
Usage: scripts/setup_daemon.sh [--skip-voice]

Creates daemon/.venv, installs marvin-daemon and its dependencies, downloads a
default local Piper English voice model into ~/.local/share/marvin/voices/,
and prints startup + systemd --user service instructions.

Options:
  --skip-voice  Skip downloading the default Piper voice model
  -h, --help    Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --skip-voice) SKIP_VOICE="true"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage; exit 1 ;;
  esac
done

if [[ ! -f "$DAEMON_DIR/pyproject.toml" ]]; then
  echo "Error: daemon/pyproject.toml not found at $DAEMON_DIR" >&2
  exit 1
fi

echo "==> Checking Python version (requires >= 3.10)..."
python3 - <<'PY'
import sys
if sys.version_info < (3, 10):
    raise SystemExit(f"Python 3.10+ required, found {sys.version.split()[0]}")
print(f"    Using Python {sys.version.split()[0]}")
PY

if [[ ! -d "$VENV_DIR" ]]; then
  echo "==> Creating virtual environment at $VENV_DIR..."
  python3 -m venv "$VENV_DIR"
else
  echo "==> Reusing existing virtual environment at $VENV_DIR"
fi

echo "==> Upgrading pip and installing marvin-daemon..."
"$VENV_DIR/bin/pip" install --upgrade pip wheel
"$VENV_DIR/bin/pip" install -e "$DAEMON_DIR"

if [[ "$SKIP_VOICE" == "false" ]]; then
  mkdir -p "$VOICE_DIR"
  ONNX_FILE="$VOICE_DIR/${VOICE_NAME}.onnx"
  JSON_FILE="$VOICE_DIR/${VOICE_NAME}.onnx.json"

  download_file() {
    local url="$1"
    local dest="$2"
    if [[ -s "$dest" ]]; then
      echo "    Already present: $dest"
      return 0
    fi
    echo "    Downloading $(basename "$dest")..."
    if command -v curl >/dev/null 2>&1; then
      curl -fL --progress-bar -o "${dest}.part" "$url"
    elif command -v wget >/dev/null 2>&1; then
      wget -O "${dest}.part" "$url"
    else
      echo "Error: neither curl nor wget is installed; cannot download Piper voice." >&2
      return 1
    fi
    mv "${dest}.part" "$dest"
  }

  echo "==> Ensuring default Piper TTS voice (${VOICE_NAME}) in $VOICE_DIR..."
  download_file "${VOICE_BASE_URL}/${VOICE_NAME}.onnx" "$ONNX_FILE"
  download_file "${VOICE_BASE_URL}/${VOICE_NAME}.onnx.json" "$JSON_FILE"
else
  echo "==> Skipping Piper voice download (--skip-voice)."
fi

if command -v bluetoothctl >/dev/null 2>&1; then
  echo "==> BlueZ detected ($(bluetoothctl --version 2>/dev/null || echo 'available'))."
else
  echo "Note: bluetoothctl not found. On Linux, ensure BlueZ is installed and bluetooth.service is running."
fi

cat <<EOF

Marvin host daemon setup complete!

Start interactively (BLE hardware mode):
  "$VENV_DIR/bin/marvin-daemon"

Start without CoreS3 hardware (mock BLE smoke test):
  "$VENV_DIR/bin/marvin-daemon" --mock-ble

Optional systemd --user service (~/.config/systemd/user/marvin-daemon.service):
--------------------------------------------------------------------------------
[Unit]
Description=Marvin CoreS3 Antigravity Companion Daemon
After=bluetooth.target network.target

[Service]
Type=simple
ExecStart=${VENV_DIR}/bin/marvin-daemon
Restart=on-failure
RestartSec=3
Environment=MARVIN_VOICE_DIR=${VOICE_DIR}

[Install]
WantedBy=default.target
--------------------------------------------------------------------------------

Enable & start as a user service:
  mkdir -p ~/.config/systemd/user
  # Save the unit block above to ~/.config/systemd/user/marvin-daemon.service
  systemctl --user daemon-reload
  systemctl --user enable --now marvin-daemon.service
  journalctl --user -u marvin-daemon.service -f
EOF
