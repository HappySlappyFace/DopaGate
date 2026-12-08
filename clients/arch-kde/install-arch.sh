#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET_DIR="$HOME/.local/share/dopagate"
SYSTEMD_DIR="$HOME/.config/systemd/user"

echo "Installing DopaGate KDE client..."
mkdir -p "$TARGET_DIR" "$SYSTEMD_DIR"
cp "$SCRIPT_DIR/dopagate_kde.py" "$TARGET_DIR/dopagate_kde.py"
chmod +x "$TARGET_DIR/dopagate_kde.py"
cp "$SCRIPT_DIR/dopagate.service" "$SYSTEMD_DIR/dopagate.service"

if command -v pacman >/dev/null 2>&1; then
  echo "Tip: ensure PySide6 is installed for native KDE overlays: sudo pacman -S --needed python-pyside6"
fi

systemctl --user daemon-reload
systemctl --user enable --now dopagate.service
echo "Done! Configure ~/.config/dopagate/config.json with your server IP/Tailscale URL."
