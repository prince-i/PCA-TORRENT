from __future__ import annotations

import json
import os
import random
import shutil
import tempfile
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from pca_torrent.paths import PortablePaths

VALID_ENCRYPTION_POLICIES = ("forced", "enabled", "disabled")
VALID_THEMES = ("dark", "light", "tactical-green")


def _clamp_int(value: Any, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, parsed))


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "1", "yes", "on"):
            return True
        if lowered in ("false", "0", "no", "off"):
            return False
    return default


def _default_high_port() -> int:
    return random.randint(49160, 65534)


@dataclass
class AppSettings:
    download_dir: str
    download_limit_kbps: int = 0
    upload_limit_kbps: int = 0
    max_active_downloads: int = 5
    max_active_seeds: int = 5
    listen_port: int = field(default_factory=_default_high_port)
    enable_upnp: bool = True
    enable_natpmp: bool = True
    enable_dht: bool = True
    enable_lsd: bool = True
    enable_pex: bool = True
    encryption_policy: str = "enabled"
    anonymous_mode: bool = False
    listen_interface: str = ""
    ip_blocklist_path: str = ""
    low_disk_threshold_mb: int = 1024
    kill_switch_enabled: bool = True
    sequential_default: bool = False
    start_paused: bool = False
    theme: str = "dark"

    @classmethod
    def defaults(cls, paths: PortablePaths) -> "AppSettings":
        return cls(download_dir=str(paths.downloads_dir))

    @classmethod
    def from_dict(cls, raw: dict[str, Any], paths: PortablePaths) -> "AppSettings":
        base = cls.defaults(paths)
        download_dir = str(raw.get("download_dir") or base.download_dir).strip() or base.download_dir
        encryption = str(raw.get("encryption_policy") or base.encryption_policy).strip().lower()
        if encryption not in VALID_ENCRYPTION_POLICIES:
            encryption = base.encryption_policy
        theme = str(raw.get("theme") or base.theme).strip().lower()
        if theme not in VALID_THEMES:
            theme = base.theme

        return cls(
            download_dir=download_dir,
            download_limit_kbps=_clamp_int(raw.get("download_limit_kbps"), base.download_limit_kbps, 0, 10_000_000),
            upload_limit_kbps=_clamp_int(raw.get("upload_limit_kbps"), base.upload_limit_kbps, 0, 10_000_000),
            max_active_downloads=_clamp_int(raw.get("max_active_downloads"), base.max_active_downloads, 1, 100),
            max_active_seeds=_clamp_int(raw.get("max_active_seeds"), base.max_active_seeds, 0, 200),
            listen_port=_clamp_int(raw.get("listen_port"), base.listen_port, 1024, 65535),
            enable_upnp=_as_bool(raw.get("enable_upnp"), base.enable_upnp),
            enable_natpmp=_as_bool(raw.get("enable_natpmp"), base.enable_natpmp),
            enable_dht=_as_bool(raw.get("enable_dht"), base.enable_dht),
            enable_lsd=_as_bool(raw.get("enable_lsd"), base.enable_lsd),
            enable_pex=_as_bool(raw.get("enable_pex"), base.enable_pex),
            encryption_policy=encryption,
            anonymous_mode=_as_bool(raw.get("anonymous_mode"), base.anonymous_mode),
            listen_interface=str(raw.get("listen_interface") or "").strip(),
            ip_blocklist_path=str(raw.get("ip_blocklist_path") or "").strip(),
            low_disk_threshold_mb=_clamp_int(raw.get("low_disk_threshold_mb"), base.low_disk_threshold_mb, 100, 1_000_000),
            kill_switch_enabled=_as_bool(raw.get("kill_switch_enabled"), base.kill_switch_enabled),
            sequential_default=_as_bool(raw.get("sequential_default"), base.sequential_default),
            start_paused=_as_bool(raw.get("start_paused"), base.start_paused),
            theme=theme,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ConfigManager:
    def __init__(self, paths: PortablePaths) -> None:
        self.paths = paths
        self._lock = threading.RLock()
        self.recovered_from_corruption = False
        self.settings = self._load_or_create()

    def _load_or_create(self) -> AppSettings:
        with self._lock:
            settings_path = self.paths.settings_file
            if not settings_path.exists():
                default_settings = AppSettings.defaults(self.paths)
                self._atomic_write(settings_path, default_settings.to_dict())
                return default_settings

            try:
                raw_text = settings_path.read_text(encoding="utf-8")
                parsed = json.loads(raw_text)
                if not isinstance(parsed, dict):
                    raise ValueError("Settings root must be a JSON object.")
                validated = AppSettings.from_dict(parsed, self.paths)
                return validated
            except (OSError, ValueError, json.JSONDecodeError):
                # BACKUP CORRUPTED SETTINGS BEFORE RESETTING TO SAFE DEFAULTS.
                backup_name = f"settings.corrupt.{int(time.time())}.json"
                backup_path = settings_path.with_name(backup_name)
                try:
                    shutil.copy2(settings_path, backup_path)
                except OSError:
                    pass
                self.recovered_from_corruption = True
                default_settings = AppSettings.defaults(self.paths)
                self._atomic_write(settings_path, default_settings.to_dict())
                return default_settings

    def get(self) -> AppSettings:
        with self._lock:
            return AppSettings.from_dict(self.settings.to_dict(), self.paths)

    def update(self, patch: dict[str, Any]) -> AppSettings:
        with self._lock:
            merged = self.settings.to_dict()
            merged.update(patch)
            validated = AppSettings.from_dict(merged, self.paths)
            self._atomic_write(self.paths.settings_file, validated.to_dict())
            self.settings = validated
            return self.get()

    @staticmethod
    def _atomic_write(target: Path, payload: dict[str, Any]) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(
            prefix=".settings_",
            suffix=".tmp",
            dir=str(target.parent),
        )
        temp_path = Path(temp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, target)
        finally:
            if temp_path.exists():
                try:
                    temp_path.unlink()
                except OSError:
                    pass
