#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUILD_DIR="$(mktemp -d)"
STAGE_DIR="$BUILD_DIR/pkg"
OUTPUT_DEB="$ROOT_DIR/Ubuntu-Clipboard-Manager.deb"

cleanup() {
    rm -rf "$BUILD_DIR"
}
trap cleanup EXIT

echo "Staging Ubuntu-Clipboard-Manager package in $STAGE_DIR..."

mkdir -p \
    "$STAGE_DIR/DEBIAN" \
    "$STAGE_DIR/usr/bin" \
    "$STAGE_DIR/usr/lib/ubuntu-clipboard-manager" \
    "$STAGE_DIR/usr/share/applications" \
    "$STAGE_DIR/etc/xdg/autostart" \
    "$STAGE_DIR/usr/share/dbus-1/services" \
    "$STAGE_DIR/usr/share/icons/hicolor/scalable/apps" \
    "$STAGE_DIR/usr/share/gnome-shell/extensions/ubuntu-clipboard-manager@local" \
    "$STAGE_DIR/usr/share/doc/ubuntu-clipboard-manager"

# Copy Python package without __pycache__
cp -r "$ROOT_DIR/ubuntu_clipboard_manager" "$STAGE_DIR/usr/lib/ubuntu-clipboard-manager/"
find "$STAGE_DIR/usr/lib/ubuntu-clipboard-manager" -type d -name "__pycache__" -exec rm -rf {} +
find "$STAGE_DIR/usr/lib/ubuntu-clipboard-manager" -type f -name "*.pyc" -delete

# Executable launcher with fast D-Bus path for Super+V toggle
cat << 'EOF' > "$STAGE_DIR/usr/bin/ubuntu-clipboard-manager"
#!/bin/sh
export PYTHONPATH="/usr/lib/ubuntu-clipboard-manager${PYTHONPATH:+:$PYTHONPATH}"

if [ "$#" -eq 1 ]; then
    case "$1" in
        --toggle)
            if command -v gdbus >/dev/null 2>&1; then
                if [ -n "${XDG_ACTIVATION_TOKEN:-}" ]; then
                    gdbus call --session \
                        --dest org.local.UbuntuClipboardManager \
                        --object-path /org/local/UbuntuClipboardManager \
                        --method org.local.UbuntuClipboardManager.ToggleWithToken \
                        "$XDG_ACTIVATION_TOKEN" >/dev/null 2>&1 && exit 0
                fi
                gdbus call --session \
                    --dest org.local.UbuntuClipboardManager \
                    --object-path /org/local/UbuntuClipboardManager \
                    --method org.local.UbuntuClipboardManager.Toggle >/dev/null 2>&1 && exit 0
            fi
            ;;
        --show)
            if command -v gdbus >/dev/null 2>&1; then
                if [ -n "${XDG_ACTIVATION_TOKEN:-}" ]; then
                    gdbus call --session \
                        --dest org.local.UbuntuClipboardManager \
                        --object-path /org/local/UbuntuClipboardManager \
                        --method org.local.UbuntuClipboardManager.ShowWithToken \
                        "$XDG_ACTIVATION_TOKEN" >/dev/null 2>&1 && exit 0
                fi
                gdbus call --session \
                    --dest org.local.UbuntuClipboardManager \
                    --object-path /org/local/UbuntuClipboardManager \
                    --method org.local.UbuntuClipboardManager.Show >/dev/null 2>&1 && exit 0
            fi
            ;;
        --hide)
            if command -v gdbus >/dev/null 2>&1; then
                gdbus call --session \
                    --dest org.local.UbuntuClipboardManager \
                    --object-path /org/local/UbuntuClipboardManager \
                    --method org.local.UbuntuClipboardManager.Hide >/dev/null 2>&1 && exit 0
            fi
            ;;
    esac
fi

exec python3 -m ubuntu_clipboard_manager.main "$@"
EOF
chmod 0755 "$STAGE_DIR/usr/bin/ubuntu-clipboard-manager"

# Desktop launcher, XDG autostart, D-Bus service, icon
install -m 0644 "$ROOT_DIR/data/ubuntu-clipboard-manager.desktop" \
    "$STAGE_DIR/usr/share/applications/ubuntu-clipboard-manager.desktop"
install -m 0644 "$ROOT_DIR/data/ubuntu-clipboard-manager-autostart.desktop" \
    "$STAGE_DIR/etc/xdg/autostart/ubuntu-clipboard-manager.desktop"
install -m 0644 "$ROOT_DIR/data/org.local.UbuntuClipboardManager.service" \
    "$STAGE_DIR/usr/share/dbus-1/services/org.local.UbuntuClipboardManager.service"
install -m 0644 "$ROOT_DIR/data/icons/ubuntu-clipboard-manager.svg" \
    "$STAGE_DIR/usr/share/icons/hicolor/scalable/apps/ubuntu-clipboard-manager.svg"

# GNOME Shell 45/46 companion extension
install -m 0644 "$ROOT_DIR/gnome-extension/ubuntu-clipboard-manager@local/metadata.json" \
    "$STAGE_DIR/usr/share/gnome-shell/extensions/ubuntu-clipboard-manager@local/metadata.json"
install -m 0644 "$ROOT_DIR/gnome-extension/ubuntu-clipboard-manager@local/extension.js" \
    "$STAGE_DIR/usr/share/gnome-shell/extensions/ubuntu-clipboard-manager@local/extension.js"

# Docs
install -m 0644 "$ROOT_DIR/README.md" \
    "$STAGE_DIR/usr/share/doc/ubuntu-clipboard-manager/README.md"
install -m 0644 "$ROOT_DIR/LICENSE" \
    "$STAGE_DIR/usr/share/doc/ubuntu-clipboard-manager/copyright"

# Debian metadata and maintainer scripts
install -m 0644 "$ROOT_DIR/packaging/debian/control" "$STAGE_DIR/DEBIAN/control"
install -m 0755 "$ROOT_DIR/packaging/debian/postinst" "$STAGE_DIR/DEBIAN/postinst"
install -m 0755 "$ROOT_DIR/packaging/debian/prerm" "$STAGE_DIR/DEBIAN/prerm"
install -m 0755 "$ROOT_DIR/packaging/debian/postrm" "$STAGE_DIR/DEBIAN/postrm"

# Normalize directory permissions for dpkg-deb (umask in /tmp may be permissive)
find "$STAGE_DIR" -type d -exec chmod 0755 {} +
chmod 0755 "$STAGE_DIR/usr/bin/ubuntu-clipboard-manager" \
    "$STAGE_DIR/DEBIAN/postinst" \
    "$STAGE_DIR/DEBIAN/prerm" \
    "$STAGE_DIR/DEBIAN/postrm"

# Compute Installed-Size in KiB
INSTALLED_SIZE=$(du -sk "$STAGE_DIR/usr" "$STAGE_DIR/etc" | awk '{s+=$1} END {print s}')
echo "Installed-Size: $INSTALLED_SIZE" >> "$STAGE_DIR/DEBIAN/control"

# Build .deb
dpkg-deb --build --root-owner-group "$STAGE_DIR" "$OUTPUT_DEB"
echo "Built package: $OUTPUT_DEB"
dpkg-deb --info "$OUTPUT_DEB"
