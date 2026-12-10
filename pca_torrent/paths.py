from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path


def resolve_app_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def resolve_bundle_root() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS).resolve()
    return resolve_app_root()


@dataclass(frozen=True)
class PortablePaths:
    app_root: Path
    data_dir: Path
    config_dir: Path
    resume_dir: Path
    logs_dir: Path
    downloads_dir: Path
    ui_dir: Path
    icon_file: Path
    settings_file: Path
    log_file: Path

    @classmethod
    def create(cls, base_dir: Path | None = None) -> "PortablePaths":
        root = (base_dir or resolve_app_root()).resolve()
        bundle_root = root if base_dir is not None else resolve_bundle_root()
        data_dir = root / "Data"
        config_dir = data_dir / "config"
        resume_dir = data_dir / "resume"
        logs_dir = data_dir / "logs"
        downloads_dir = data_dir / "downloads"
        ui_dir = (root / "ui") if (root / "ui" / "index.html").exists() else (bundle_root / "ui")
        icon_file = (
            (root / "assets" / "pca-torrent.ico")
            if (root / "assets" / "pca-torrent.ico").exists()
            else (bundle_root / "assets" / "pca-torrent.ico")
        )

        for directory in (data_dir, config_dir, resume_dir, logs_dir, downloads_dir):
            directory.mkdir(parents=True, exist_ok=True)

        return cls(
            app_root=root,
            data_dir=data_dir,
            config_dir=config_dir,
            resume_dir=resume_dir,
            logs_dir=logs_dir,
            downloads_dir=downloads_dir,
            ui_dir=ui_dir,
            icon_file=icon_file,
            settings_file=config_dir / "settings.json",
            log_file=logs_dir / "pca-torrent.log",
        )
