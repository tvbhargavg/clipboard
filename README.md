# Ubuntu Clipboard Manager

A lightweight, modern, Windows 11-inspired (`Win + V`) clipboard history manager for Ubuntu 24.04 LTS and compatible Linux desktops.

## Features

- **Instant `Super + V` Popup**: Compact GTK4 / Libadwaita popup with rounded cards, light/dark theme support, and keyboard navigation.
- **Rich Clipboard Types**: Automatically captures plain text, URLs, code snippets, and copied images (`PNG`, `JPEG`, `WebP`, `BMP`).
- **Search, Pin & Manage**: Live search bar, type filters (`All`, `Pinned`, `Images`, `Links`), pin/unpin items, delete individual entries, or clear history (with option to keep pinned items).
- **Persistent Local SQLite Storage**: Stored locally in `~/.local/share/ubuntu-clipboard-manager/history.db` using SQLite WAL mode with `0700`/`0600` private permissions. Zero cloud services or accounts.
- **Wayland & GNOME 46 Native**: Includes a lightweight GNOME Shell companion extension (`ubuntu-clipboard-manager@local`) using `Meta.Selection` / `St.Clipboard` for background Wayland monitoring, plus X11 fallback support.
- **Privacy Controls**: Automatically ignores items marked with `x-kde-passwordManagerHint` and configurable password managers (KeePassXC, Bitwarden, 1Password, GNOME Secrets, etc.).
- **Top-Bar Indicator**: StatusNotifierItem menu for quick open, pause/resume monitoring, preferences, and quit.

---

## Installation (for You & Your Friends)

Share `Ubuntu-Clipboard-Manager.deb` with any Ubuntu 24.04+ user. No Git, Python dev tools, or manual setup is required.

### Option 1: Terminal (Recommended)

```bash
sudo apt update
sudo apt install ./Ubuntu-Clipboard-Manager.deb
```

### Option 2: Double-click / App Center

Double-click `Ubuntu-Clipboard-Manager.deb` and install via Ubuntu App Center / Software Install.

### Important First-Time Step on Wayland

On GNOME Wayland, newly installed GNOME Shell extensions are loaded by GNOME Shell on session start:
1. After installing, **log out and log back in once** (or reboot) so GNOME Shell activates the background Wayland clipboard extension.
2. Pressing `Super + V` works immediately and automatically reassigns Ubuntu's default `<Super>v` notification tray conflict (notifications remain available via `Super + M`).

---

## Usage & Keyboard Shortcuts

- **`Super + V`**: Open / toggle the clipboard popup (customizable in Preferences).
- **Type immediately**: Filter clipboard history by text, URL, or source app.
- **`Up` / `Down`**: Navigate cards.
- **`Enter`** or **Click card**: Copy item back to clipboard and close popup.
- **`Alt + 1` .. `Alt + 9`**: Quick-copy one of the top 9 items.
- **`Ctrl + P`**: Pin / unpin selected item (pinned items stay at the top and survive cleanup).
- **`Delete`**: Remove selected item.
- **`Ctrl + F`**: Focus search bar.
- **`Esc`**: Clear search (or close popup).

### Command-Line Options

```bash
ubuntu-clipboard-manager --toggle            # Toggle popup
ubuntu-clipboard-manager --daemon            # Run background daemon
ubuntu-clipboard-manager --setup-user        # Re-apply Super+V shortcut and enable extension
ubuntu-clipboard-manager --restore-shortcut  # Restore GNOME default Super+V notification shortcut
ubuntu-clipboard-manager --quit              # Stop background daemon
```

---

## Uninstallation

To remove the application and automatically restore the default GNOME `Super + V` shortcut:

```bash
sudo apt remove ubuntu-clipboard-manager
```

To also remove local clipboard history and settings (optional):

```bash
rm -rf ~/.local/share/ubuntu-clipboard-manager ~/.config/ubuntu-clipboard-manager
```

---

## Troubleshooting

1. **Background copying isn't captured right after installing on Wayland**:
   - Log out and log back in once so GNOME Shell loads `ubuntu-clipboard-manager@local`.
   - Verify the extension is enabled:
     ```bash
     gnome-extensions info ubuntu-clipboard-manager@local
     ```
   - If disabled, run:
     ```bash
     ubuntu-clipboard-manager --setup-user
     ```
2. **`Super + V` opens the Ubuntu notification calendar instead of Clipboard**:
   - Run `ubuntu-clipboard-manager --setup-user` to reassign `<Super>v` cleanly (notifications remain on `Super + M`).
3. **Top-bar tray icon is not visible**:
   - Ensure Ubuntu's built-in AppIndicators extension is enabled:
     ```bash
     gnome-extensions enable ubuntu-appindicators@ubuntu.com
     ```
4. **Password manager entries**:
   - KeePassXC, Bitwarden, 1Password, and GNOME Secrets are excluded by default. You can customize exclusions in **Preferences -> History & Privacy**.
