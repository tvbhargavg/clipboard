"""Configuration management for Ubuntu Clipboard Manager."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

DEFAULT_EXCLUDED_APPS = [
    "keepassxc",
    "1password",
    "bitwarden",
    "org.gnome.passwordsafe",
    "secrets",
    "enpass",
    "lastpass",
    "dashlane",
]


def get_config_dir() -> Path:
    """Return XDG config directory for this application."""
    base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return base / "ubuntu-clipboard-manager"


def get_data_dir() -> Path:
    """Return XDG data directory for this application."""
    base = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
    return base / "ubuntu-clipboard-manager"


def ensure_private_dir(path: Path) -> Path:
    """Create directory if missing and enforce owner-only permissions (0700)."""
    path.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


@dataclass
class AppConfig:
    """User preferences and state persisted locally as JSON."""

    max_history_items: int = 200
    retention_days: int = 30
    max_text_bytes: int = 1_048_576
    max_image_bytes: int = 10_485_760
    shortcut_binding: str = "<Super>v"
    theme_mode: str = "system"  # "system", "light", "dark"
    close_on_focus_loss: bool = True
    monitoring_paused: bool = False
    show_tray_icon: bool = True
    excluded_apps: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDED_APPS))
    previous_toggle_message_tray: list[str] | None = None
    desktop_initialized: bool = False

    @classmethod
    def config_path(cls) -> Path:
        return get_config_dir() / "config.json"

    @classmethod
    def load(cls, path: Path | None = None) -> AppConfig:
        """Load configuration from disk, falling back to defaults on error."""
        target = path or cls.config_path()
        if not target.exists():
            return cls()
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return cls()
            defaults = asdict(cls())
            filtered = {}
            for key, default_val in defaults.items():
                if key in raw:
                    filtered[key] = raw[key]
                else:
                    filtered[key] = default_val
            cfg = cls(**filtered)
            cfg.validate()
            return cfg
        except (OSError, ValueError, TypeError):
            return cls()

    def validate(self) -> None:
        """Clamp numeric and enum settings to safe ranges."""
        self.max_history_items = max(10, min(int(self.max_history_items), 5000))
        self.retention_days = max(0, min(int(self.retention_days), 3650))
        self.max_text_bytes = max(4096, min(int(self.max_text_bytes), 20 * 1024 * 1024))
        self.max_image_bytes = max(65536, min(int(self.max_image_bytes), 50 * 1024 * 1024))
        if self.theme_mode not in ("system", "light", "dark"):
            self.theme_mode = "system"
        if not isinstance(self.shortcut_binding, str) or not self.shortcut_binding.strip():
            self.shortcut_binding = "<Super>v"
        if not isinstance(self.excluded_apps, list):
            self.excluded_apps = list(DEFAULT_EXCLUDED_APPS)
        else:
            self.excluded_apps = [str(a).strip().lower() for a in self.excluded_apps if str(a).strip()]

    def save(self, path: Path | None = None) -> None:
        """Atomically persist configuration with 0600 permissions."""
        self.validate()
        target = path or self.config_path()
        ensure_private_dir(target.parent)
        payload = json.dumps(asdict(self), indent=2, sort_keys=True)
        fd, tmp_name = tempfile.mkstemp(prefix="cfg_", suffix=".tmp", dir=str(target.parent))
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp_name, target)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
