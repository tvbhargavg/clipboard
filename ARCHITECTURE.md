# Architecture & Implementation Plan — Ubuntu Clipboard Manager

## 1. Verified Local Environment
- **OS**: Ubuntu 24.04.3 LTS (`noble`, `x86_64`)
- **Desktop / Compositor**: GNOME Shell 46.0 (`ubuntu:GNOME`)
- **Display Server**: Wayland (`WAYLAND_DISPLAY=wayland-0`, `XDG_SESSION_TYPE=wayland`)
- **Python**: Python 3.12.3
- **GUI Toolkit**: PyGObject 3.48.2, GTK 4.14.5, Libadwaita 1.5.0
- **Available System Packages / Tools**:
  - `python3-gi`, `gir1.2-gtk-4.0`, `gir1.2-adw-1`
  - `python3-pil` (Pillow 10.2.0)
  - `libsqlite3-0` (SQLite 3.45.1)
  - `wl-clipboard` (`wl-paste`, `wl-copy`), `xclip`, `xsel`
  - `gnome-shell-extension-appindicator` (`ubuntu-appindicators@ubuntu.com` pre-installed)
  - `gsettings`, `dpkg-deb`

## 2. Wayland & GNOME 46 Compatibility Analysis
1. **Background Clipboard Monitoring**:
   - Wayland blocks unfocused background clients from reading the clipboard, and GNOME Mutter 46 does not expose `zwlr_data_control_manager_v1` (so `wl-paste --watch` cannot monitor in the background on GNOME Wayland).
   - **Solution**: A minimal, single-purpose **GNOME Shell 46 ESM Extension** (`ubuntu-clipboard-manager@local`) listens to `global.display.get_selection()` (`Meta.Selection` `owner-changed` signal on `Meta.SelectionType.SELECTION_CLIPBOARD`) and uses `Meta.Selection.transfer_async` / `St.Clipboard` to capture text and images (`image/png`, `image/jpeg`, `image/webp`, `image/bmp`), sending them over Session D-Bus (`org.local.UbuntuClipboardManager`) to the Python background daemon.
   - **Fallbacks**:
     - On **X11**, the Python daemon monitors `Gdk.Clipboard` (`changed` signal) / `xclip` directly without requiring the GNOME extension.
     - On **wlroots Wayland** compositors (e.g., Sway/Hyprland), `wl-paste --watch` can be used as a fallback.
     - On **Popup Open** (`Super + V`), the focused GTK4 popup also inspects `Gdk.Clipboard` as an immediate catch-all (useful e.g. immediately after `.deb` installation before the user re-logs into GNOME Shell).
2. **`Super + V` Shortcut & GNOME Conflict**:
   - On Ubuntu 24.04 GNOME, `org.gnome.shell.keybindings toggle-message-tray` defaults to `['<Super>v', '<Super>m']`.
   - **Solution**: Remove `'<Super>v'` from `toggle-message-tray` (backing up the original list in user config and keeping `'<Super>m'`), and register a GNOME custom keybinding under `org.gnome.settings-daemon.plugins.media-keys custom-keybindings` bound to `<Super>v` invoking `ubuntu-clipboard-manager --toggle`. Restored cleanly on uninstall or user reset.
3. **Tray / Status Menu**:
   - PyGObject cannot mix `Gtk 3.0` (`AyatanaAppIndicator3`) and `Gtk 4.0` in the same process.
   - **Solution**: Implement `org.kde.StatusNotifierItem` + `com.canonical.dbusmenu` directly over `Gio.DBus` inside the Python daemon. This works natively with Ubuntu's pre-installed `ubuntu-appindicators@ubuntu.com` extension with zero extra dependencies.

## 3. Technology Stack & Storage
- **Language**: Python 3.12
- **UI**: GTK 4 + Libadwaita (`Adw.Application`, `Adw.ApplicationWindow`, `Adw.PreferencesWindow`)
- **Storage**: SQLite 3 (`WAL` mode) in `~/.local/share/ubuntu-clipboard-manager/history.db` (`0700` dir, `0600` file), with image payloads and thumbnails stored in `~/.local/share/ubuntu-clipboard-manager/images/`.
- **IPC**: Session D-Bus (`org.local.UbuntuClipboardManager`) for instant popup toggling (`<50ms`), GNOME Shell extension bridge, and pause/resume controls.

## 4. Security & Privacy Controls
- 100% local storage, zero network calls.
- Respects `x-kde-passwordManagerHint` (`secret`) MIME hint to skip password manager copies.
- Configurable excluded `wm_class` / `gtk_application_id` list (pre-populated with KeePassXC, Bitwarden, 1Password, GNOME Secrets, etc.).
- Restrictive file permissions (`0700` / `0600`).
- Safe text rendering (`use_markup=False`) and payload size limits (default 1 MB text, 10 MB image).
- Pinned items are protected from automatic history limit pruning.

## 5. Phased Implementation Plan
1. **Phase 2 (Core)**: `models.py`, `config.py`, `detector.py`, `storage.py`, `dbus_service.py`, `clipboard_backend.py`.
2. **Phase 3 (UI)**: `style.css`, `card.py`, `popup.py`, `preferences.py`.
3. **Phase 4 (Desktop Integration)**: `gnome-extension/ubuntu-clipboard-manager@local/`, `desktop_integration.py`, `tray.py`, `.desktop` & D-Bus service files.
4. **Phase 5 (Testing & Optimization)**: Comprehensive unit & integration tests (storage, deduplication, detector, config, desktop integration, headless/GTK4 widget tests, memory/startup checks).
5. **Phase 6 (Packaging)**: Debian package build script producing `Ubuntu-Clipboard-Manager.deb` with `control`, `postinst`, `prerm`, `postrm`, desktop launcher, autostart, and `README.md`.
