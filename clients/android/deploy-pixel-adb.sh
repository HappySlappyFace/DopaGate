#!/usr/bin/env bash
set -euo pipefail

# Deploy and grant overlay/usage permissions to Google Pixel 8 Pro via ADB (USB or wireless ADB).
APK_PATH="${1:-app/build/outputs/apk/debug/app-debug.apk}"

if ! adb get-state >/dev/null 2>&1; then
  echo "No ADB device connected. For wireless ADB on Pixel 8 Pro:"
  echo "  adb pair <PIXEL_IP>:<PAIR_PORT>"
  echo "  adb connect <PIXEL_IP>:<CONNECT_PORT>"
  exit 1
fi

adb install -r "$APK_PATH"
adb shell appops set com.dopagate.app PACKAGE_USAGE_STATS allow
adb shell appops set com.dopagate.app SYSTEM_ALERT_WINDOW allow
echo "Installed DopaGate on Pixel 8 Pro! Enable Accessibility Service in Settings -> Accessibility -> DopaGate."
