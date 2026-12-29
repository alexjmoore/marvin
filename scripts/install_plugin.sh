#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
PLUGIN_SRC="$REPO_DIR/plugin"
PLUGINS_ROOT="${HOME}/.gemini/config/plugins"
TARGET_DIR="${PLUGINS_ROOT}/marvin"

MODE="symlink"
FORCE="false"

usage() {
  cat <<'EOF'
Usage: scripts/install_plugin.sh [--copy] [--force]

Installs the Marvin global Antigravity plugin into ~/.gemini/config/plugins/marvin.

Options:
  --copy    Copy plugin files instead of creating a symlink (default: symlink)
  --force   Replace an existing non-symlink directory without prompting
  -h,--help Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --copy)  MODE="copy"; shift ;;
    --force) FORCE="true"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage; exit 1 ;;
  esac
done

if [[ ! -f "$PLUGIN_SRC/plugin.json" ]]; then
  echo "Error: plugin source not found at $PLUGIN_SRC/plugin.json" >&2
  exit 1
fi

echo "==> Validating plugin JSON manifests..."
python3 - "$PLUGIN_SRC" <<'PY'
import json, pathlib, sys
root = pathlib.Path(sys.argv[1])
for name in ("plugin.json", "hooks.json", "mcp_config.json"):
    path = root / name
    with path.open("r", encoding="utf-8") as fh:
        json.load(fh)
    print(f"    OK: {path}")
PY

chmod +x "$PLUGIN_SRC/hooks/marvin_hook.py" "$PLUGIN_SRC/mcp/mcp_server.py"
mkdir -p "$PLUGINS_ROOT"

if [[ -L "$TARGET_DIR" ]]; then
  rm "$TARGET_DIR"
elif [[ -e "$TARGET_DIR" ]]; then
  if [[ "$FORCE" == "true" ]]; then
    rm -rf "$TARGET_DIR"
  else
    BACKUP="${TARGET_DIR}.bak.$(date +%Y%m%d%H%M%S)"
    echo "==> Backing up existing directory to $BACKUP"
    mv "$TARGET_DIR" "$BACKUP"
  fi
fi

if [[ "$MODE" == "symlink" ]]; then
  ln -s "$PLUGIN_SRC" "$TARGET_DIR"
  echo "==> Symlinked $TARGET_DIR -> $PLUGIN_SRC"
else
  cp -a "$PLUGIN_SRC" "$TARGET_DIR"
  rm -rf "$TARGET_DIR/tests" "$TARGET_DIR/__pycache__"
  echo "==> Copied plugin bundle to $TARGET_DIR"
fi

cat <<EOF

Marvin Antigravity plugin installed successfully!

Verification steps:
  1. Confirm layout:
       ls -la "$TARGET_DIR"
  2. Run plugin unit tests:
       python3 -m unittest discover -s "$REPO_DIR/plugin/tests" -v
  3. Start the host companion daemon (in another terminal):
       "$REPO_DIR/daemon/.venv/bin/marvin-daemon"
       (or add --mock-ble to test without hardware)
  4. In Antigravity, open Customizations -> Plugins (or Additional Options (...) -> MCP Servers)
     and confirm the "marvin" plugin and its 5 MCP tools are active.
     (Antigravity discovers new plugin directories automatically; refresh/restart the UI if
     the plugin card does not appear immediately.)
EOF
