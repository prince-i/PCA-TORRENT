from __future__ import annotations

import base64
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

from pca_torrent import APP_NAME, APP_TAGLINE, APP_VERSION
from pca_torrent.dialogs import pick_blocklist_file, pick_directory, pick_torrent_file
from pca_torrent.engine import TorrentEngine
from pca_torrent.security import SecurityValidationError, format_safe_error


def _safe_call(fn: Callable[[], Any]) -> dict[str, Any]:
    try:
        return {"ok": True, "data": fn()}
    except Exception as exc:
        return {"ok": False, "error": format_safe_error(exc)}


class ApiBridge:
    def __init__(self, engine: TorrentEngine) -> None:
        self.engine = engine

    def get_app_info(self) -> dict[str, Any]:
        return _safe_call(
            lambda: {
                "name": APP_NAME,
                "version": APP_VERSION,
                "tagline": APP_TAGLINE,
                "data_dir": str(self.engine.paths.data_dir),
            }
        )

    def get_state(self) -> dict[str, Any]:
        return _safe_call(self.engine.get_snapshot)

    def get_torrent_details(self, info_hash: str) -> dict[str, Any]:
        return _safe_call(lambda: self.engine.get_torrent_details(info_hash))

    def add_torrent_dialog(self) -> dict[str, Any]:
        def _action() -> dict[str, Any]:
            selected = pick_torrent_file()
            if not selected:
                return {"cancelled": True}
            ih = self.engine.add_torrent_file(selected)
            return {"cancelled": False, "info_hash": ih}

        return _safe_call(_action)

    def add_torrent_path(
        self,
        torrent_path: str,
        save_path: str | None = None,
        paused: bool | None = None,
        sequential: bool | None = None,
    ) -> dict[str, Any]:
        return _safe_call(
            lambda: {
                "info_hash": self.engine.add_torrent_file(
                    torrent_path, save_path=save_path, paused=paused, sequential=sequential
                )
            }
        )

    def add_torrent_bytes(
        self,
        filename: str,
        data_base64: str,
        save_path: str | None = None,
        paused: bool | None = None,
        sequential: bool | None = None,
    ) -> dict[str, Any]:
        def _action() -> dict[str, Any]:
            if not isinstance(filename, str) or not filename.strip().lower().endswith(".torrent"):
                raise SecurityValidationError("Only .torrent files can be dropped here.")
            if not isinstance(data_base64, str) or len(data_base64) > 35_000_000:
                raise SecurityValidationError("Dropped .torrent payload is invalid or too large.")
            try:
                raw_bytes = base64.b64decode(data_base64, validate=True)
            except Exception as exc:
                raise SecurityValidationError("Dropped .torrent data could not be decoded.") from exc
            ih = self.engine.add_torrent_bytes(
                raw_bytes,
                source_name=filename,
                save_path=save_path,
                paused=paused,
                sequential=sequential,
            )
            return {"info_hash": ih}

        return _safe_call(_action)

    def add_magnet(
        self,
        uri: str,
        save_path: str | None = None,
        paused: bool | None = None,
        sequential: bool | None = None,
    ) -> dict[str, Any]:
        return _safe_call(
            lambda: {
                "info_hash": self.engine.add_magnet(
                    uri, save_path=save_path, paused=paused, sequential=sequential
                )
            }
        )

    def browse_directory(self, initial_dir: str | None = None) -> dict[str, Any]:
        return _safe_call(
            lambda: {
                "path": pick_directory(initial_dir or self.engine.config.get().download_dir)
            }
        )

    def browse_blocklist(self) -> dict[str, Any]:
        return _safe_call(lambda: {"path": pick_blocklist_file(str(self.engine.paths.data_dir))})

    def pause_torrent(self, info_hash: str) -> dict[str, Any]:
        return _safe_call(lambda: self.engine.pause(info_hash))

    def resume_torrent(self, info_hash: str) -> dict[str, Any]:
        return _safe_call(lambda: self.engine.resume(info_hash))

    def pause_all(self) -> dict[str, Any]:
        return _safe_call(lambda: {"count": self.engine.pause_all()})

    def resume_all(self) -> dict[str, Any]:
        return _safe_call(lambda: {"count": self.engine.resume_all()})

    def remove_torrent(self, info_hash: str, delete_files: bool = False) -> dict[str, Any]:
        return _safe_call(lambda: self.engine.remove(info_hash, delete_files=bool(delete_files)))

    def recheck_torrent(self, info_hash: str) -> dict[str, Any]:
        return _safe_call(lambda: self.engine.force_recheck(info_hash))

    def reannounce_torrent(self, info_hash: str) -> dict[str, Any]:
        return _safe_call(lambda: self.engine.force_reannounce(info_hash))

    def toggle_sequential(self, info_hash: str, enabled: bool) -> dict[str, Any]:
        return _safe_call(lambda: self.engine.set_sequential(info_hash, bool(enabled)))

    def set_file_priority(self, info_hash: str, file_index: int, priority: int) -> dict[str, Any]:
        return _safe_call(lambda: self.engine.set_file_priority(info_hash, int(file_index), int(priority)))

    def open_folder(self, folder_path: str) -> dict[str, Any]:
        def _action() -> bool:
            target = Path(folder_path).resolve(strict=True)
            if not target.is_dir():
                raise SecurityValidationError("Target is not a valid directory.")
            if sys.platform.startswith("win"):
                os.startfile(str(target))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(target)])
            else:
                subprocess.Popen(["xdg-open", str(target)])
            return True

        return _safe_call(_action)

    def get_settings(self) -> dict[str, Any]:
        return _safe_call(lambda: self.engine.config.get().to_dict())

    def save_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        return _safe_call(lambda: self.engine.update_settings(patch).to_dict())
