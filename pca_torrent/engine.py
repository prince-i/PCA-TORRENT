from __future__ import annotations
from __future__ import annotations

import logging
import os
import shutil
import socket
import tempfile
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import libtorrent as lt

from pca_torrent import APP_NAME, APP_VERSION
from pca_torrent.config import AppSettings, ConfigManager
from pca_torrent.paths import PortablePaths
from pca_torrent.security import (
    SecurityValidationError,
    format_safe_error,
    parse_ip_blocklist,
    sanitize_relative_path,
    validate_magnet_uri,
    validate_save_path,
)

LOGGER = logging.getLogger("pca_torrent.engine")

DEFAULT_FALLBACK_TRACKERS = (
    "https://tracker.opentrackr.org:443/announce",
    "http://tracker.opentrackr.org:1337/announce",
    "http://tracker.openbittorrent.com:80/announce",
    "http://tracker.bt4g.com:2095/announce",
    "https://tracker.lilithraws.org:443/announce",
    "http://tracker.files.fm:6969/announce",
    "http://tracker.renfei.net:8080/announce",
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.stealth.si:80/announce",
)

STATE_LABELS = {
    lt.torrent_status.states.queued_for_checking: "Queued",
    lt.torrent_status.states.checking_files: "Checking",
    lt.torrent_status.states.downloading_metadata: "Metadata",
    lt.torrent_status.states.downloading: "Downloading",
    lt.torrent_status.states.finished: "Completed",
    lt.torrent_status.states.seeding: "Seeding",
    lt.torrent_status.states.allocating: "Allocating",
    lt.torrent_status.states.checking_resume_data: "Checking",
}


@dataclass
class EngineEvent:
    timestamp: str
    level: str
    category: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {
            "timestamp": self.timestamp,
            "level": self.level,
            "category": self.category,
            "message": self.message,
        }


def _atomic_write_bytes(target: Path, payload: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".resume_", suffix=".tmp", dir=str(target.parent))
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, target)
    finally:
        if temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass


def _info_hash_hex(handle: lt.torrent_handle) -> str:
    ih = handle.info_hash()
    return str(ih).lower()


def _sanitize_torrent_info_paths(ti: lt.torrent_info) -> int:
    renamed_count = 0
    files = ti.files()
    num_files = files.num_files()
    for idx in range(num_files):
        raw_path = files.file_path(idx)
        try:
            safe_rel = sanitize_relative_path(raw_path)
        except SecurityValidationError:
            # STRIP TRAVERSAL SEGMENTS TO PREVENT WRITES OUTSIDE SAVE DIRECTORY.
            parts = [p for p in raw_path.replace("\\", "/").split("/") if p not in ("", ".", "..")]
            fallback = "/".join(parts) if parts else f"file_{idx}"
            safe_rel = sanitize_relative_path(fallback)
        if safe_rel != raw_path.replace("\\", "/"):
            ti.rename_file(idx, safe_rel)
            renamed_count += 1
    return renamed_count


class TorrentEngine:
    def __init__(self, paths: PortablePaths, config: ConfigManager) -> None:
        self.paths = paths
        self.config = config
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._events: deque[EngineEvent] = deque(maxlen=200)
        self._speed_history: deque[dict[str, float]] = deque(maxlen=60)
        self._dht_nodes = 0
        self._low_disk_triggered = False
        self._kill_switch_triggered = False
        self._blocklist_rules_count = 0
        self._last_disk_check = 0.0
        self._last_resume_save = time.monotonic()
        self._last_history_tick = 0.0
        self._pending_resume_saves = 0

        self._session = lt.session()
        self._apply_session_settings(self.config.get())
        self._load_ip_blocklist(self.config.get().ip_blocklist_path)
        self._load_persisted_torrents()

        if self.config.recovered_from_corruption:
            self._record_event(
                "WARNING",
                "CONFIG",
                "Corrupted settings.json was backed up and restored to safe defaults.",
            )

        self._record_event("INFO", "ENGINE", f"{APP_NAME} {APP_VERSION} engine initialized in portable mode.")
        self._worker = threading.Thread(target=self._worker_loop, name="PCATorrentWorker", daemon=True)
        self._worker.start()

    def _record_event(self, level: str, category: str, message: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        event = EngineEvent(timestamp=stamp, level=level, category=category, message=message)
        with self._lock:
            self._events.appendleft(event)
        log_fn = getattr(LOGGER, level.lower(), LOGGER.info)
        log_fn("[%s] %s", category, message)

    def _apply_session_settings(self, settings: AppSettings) -> None:
        with self._lock:
            pack: dict[str, Any] = {
                "user_agent": f"{APP_NAME}/{APP_VERSION}",
                "enable_dht": settings.enable_dht,
                "dht_bootstrap_nodes": "router.bittorrent.com:6881,router.utorrent.com:6881,dht.transmissionbt.com:6881,dht.libtorrent.org:25401",
                "enable_lsd": settings.enable_lsd,
                "enable_upnp": settings.enable_upnp,
                "enable_natpmp": settings.enable_natpmp,
                "anonymous_mode": settings.anonymous_mode,
                "download_rate_limit": settings.download_limit_kbps * 1024 if settings.download_limit_kbps > 0 else 0,
                "upload_rate_limit": settings.upload_limit_kbps * 1024 if settings.upload_limit_kbps > 0 else 0,
                "active_downloads": settings.max_active_downloads,
                "active_seeds": settings.max_active_seeds,
                "alert_mask": (
                    lt.alert.category_t.status_notification
                    | lt.alert.category_t.error_notification
                    | lt.alert.category_t.storage_notification
                    | lt.alert.category_t.dht_notification
                ),
            }

            if settings.encryption_policy == "forced":
                pack["in_enc_policy"] = int(lt.enc_policy.forced)
                pack["out_enc_policy"] = int(lt.enc_policy.forced)
                pack["allowed_enc_level"] = int(lt.enc_level.both)
                pack["prefer_rc4"] = True
            elif settings.encryption_policy == "enabled":
                pack["in_enc_policy"] = int(lt.enc_policy.enabled)
                pack["out_enc_policy"] = int(lt.enc_policy.enabled)
                pack["allowed_enc_level"] = int(lt.enc_level.both)
                pack["prefer_rc4"] = True
            else:
                pack["in_enc_policy"] = int(lt.enc_policy.disabled)
                pack["out_enc_policy"] = int(lt.enc_policy.disabled)
                pack["allowed_enc_level"] = int(lt.enc_level.both)
                pack["prefer_rc4"] = False

            if settings.listen_interface:
                pack["listen_interfaces"] = f"{settings.listen_interface}:{settings.listen_port}"
            else:
                pack["listen_interfaces"] = f"0.0.0.0:{settings.listen_port},[::]:{settings.listen_port}"

            self._session.apply_settings(pack)

    def _load_ip_blocklist(self, blocklist_path: str) -> None:
        with self._lock:
            ip_filter = lt.ip_filter()
            if not blocklist_path:
                self._session.set_ip_filter(ip_filter)
                self._blocklist_rules_count = 0
                return
            try:
                ranges, skipped = parse_ip_blocklist(blocklist_path)
                for start_ip, end_ip in ranges:
                    ip_filter.add_rule(start_ip, end_ip, 1)
                self._session.set_ip_filter(ip_filter)
                self._blocklist_rules_count = len(ranges)
                self._record_event(
                    "INFO",
                    "SECURITY",
                    f"Loaded {len(ranges)} IP blocklist rules ({skipped} malformed lines skipped).",
                )
            except Exception as exc:
                self._blocklist_rules_count = 0
                self._record_event("WARNING", "SECURITY", f"IP blocklist failed to load: {format_safe_error(exc)}")

    def _load_persisted_torrents(self) -> None:
        with self._lock:
            resume_files = sorted(self.paths.resume_dir.glob("*.fastresume"))
            loaded = 0
            for resume_path in resume_files:
                info_hash = resume_path.stem
                torrent_path = self.paths.resume_dir / f"{info_hash}.torrent"
                try:
                    raw_resume = resume_path.read_bytes()
                    params = lt.read_resume_data(raw_resume)
                    if torrent_path.exists():
                        ti = lt.torrent_info(str(torrent_path))
                        _sanitize_torrent_info_paths(ti)
                        params.ti = ti
                    if not params.save_path:
                        params.save_path = self.config.get().download_dir
                    self._session.async_add_torrent(params)
                    loaded += 1
                except Exception as exc:
                    self._record_event(
                        "WARNING",
                        "RESUME",
                        f"Skipped corrupted resume entry {info_hash[:8]}: {format_safe_error(exc)}",
                    )
            if loaded:
                self._record_event("INFO", "RESUME", f"Restored {loaded} torrent(s) from portable resume cache.")

    def _worker_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self._process_alerts()
                now = time.monotonic()
                if now - self._last_history_tick >= 1.0:
                    self._sample_throughput()
                    self._last_history_tick = now
                if now - self._last_disk_check >= 5.0:
                    self._check_failsafes()
                    self._last_disk_check = now
                if now - self._last_resume_save >= 45.0:
                    self._request_all_resume_saves()
                    self._last_resume_save = now
            except Exception as exc:
                LOGGER.exception("Worker cycle error")
                self._record_event("ERROR", "ENGINE", f"Worker cycle error: {format_safe_error(exc)}")
            self._stop_event.wait(0.35)

    def _process_alerts(self) -> None:
        with self._lock:
            alerts = self._session.pop_alerts()
        dht_batch_nodes = 0
        saw_dht_alert = False
        for alert in alerts:
            if isinstance(alert, lt.dht_stats_alert):
                saw_dht_alert = True
                dht_batch_nodes += sum(
                    bucket.get("num_nodes", 0) if isinstance(bucket, dict) else getattr(bucket, "num_nodes", 0)
                    for bucket in alert.routing_table
                )
            elif isinstance(alert, lt.metadata_received_alert):
                self._on_metadata_received(alert.handle)
            elif isinstance(alert, lt.save_resume_data_alert):
                self._on_resume_data(alert.handle, alert.params)
                self._pending_resume_saves = max(0, self._pending_resume_saves - 1)
            elif isinstance(alert, lt.save_resume_data_failed_alert):
                self._pending_resume_saves = max(0, self._pending_resume_saves - 1)
            elif isinstance(alert, lt.torrent_finished_alert):
                name = alert.handle.status().name or _info_hash_hex(alert.handle)[:8]
                self._record_event("INFO", "TRANSFER", f"Completed download: {name}")
                if alert.handle.is_valid():
                    alert.handle.save_resume_data()
            elif isinstance(alert, lt.torrent_error_alert):
                name = alert.handle.status().name if alert.handle.is_valid() else "Torrent"
                self._record_event("ERROR", "TRANSFER", f"{name}: {alert.error.message()}")
        if saw_dht_alert:
            self._dht_nodes = dht_batch_nodes

    def _on_metadata_received(self, handle: lt.torrent_handle) -> None:
        if not handle.is_valid():
            return
        try:
            ti = handle.torrent_file()
            if ti is None:
                return
            renamed = _sanitize_torrent_info_paths(ti)
            if renamed:
                self._record_event(
                    "WARNING",
                    "SECURITY",
                    f"Sanitized {renamed} unsafe file path(s) in magnet metadata.",
                )
            ih = _info_hash_hex(handle)
            torrent_bytes = lt.bencode(lt.create_torrent(ti).generate())
            _atomic_write_bytes(self.paths.resume_dir / f"{ih}.torrent", torrent_bytes)
            handle.save_resume_data()
        except Exception as exc:
            self._record_event("WARNING", "METADATA", f"Failed to persist metadata: {format_safe_error(exc)}")

    def _on_resume_data(self, handle: lt.torrent_handle, params: lt.add_torrent_params) -> None:
        if not handle.is_valid():
            return
        try:
            ih = _info_hash_hex(handle)
            buf = lt.write_resume_data_buf(params)
            _atomic_write_bytes(self.paths.resume_dir / f"{ih}.fastresume", buf)
        except Exception as exc:
            self._record_event("WARNING", "RESUME", f"Failed to save fast-resume: {format_safe_error(exc)}")

    def _sample_throughput(self) -> None:
        with self._lock:
            handles = self._session.get_torrents()
            down_bps = 0
            up_bps = 0
            for handle in handles:
                if handle.is_valid():
                    st = handle.status()
                    down_bps += st.download_payload_rate
                    up_bps += st.upload_payload_rate
            self._speed_history.append(
                {
                    "down_kbps": round(down_bps / 1024.0, 2),
                    "up_kbps": round(up_bps / 1024.0, 2),
                }
            )
            if self.config.get().enable_dht:
                self._session.post_dht_stats()

    def _check_failsafes(self) -> None:
        settings = self.config.get()
        try:
            usage = shutil.disk_usage(settings.download_dir)
            free_mb = usage.free / (1024 * 1024)
            if free_mb < settings.low_disk_threshold_mb:
                if not self._low_disk_triggered:
                    self._low_disk_triggered = True
                    paused_count = self._pause_downloading_torrents()
                    self._record_event(
                        "WARNING",
                        "FAILSAFE",
                        f"Low disk space ({int(free_mb)} MB free < {settings.low_disk_threshold_mb} MB). Auto-paused {paused_count} active download(s).",
                    )
            else:
                self._low_disk_triggered = False
        except OSError:
            pass

        if settings.kill_switch_enabled and settings.listen_interface:
            bound_ip = settings.listen_interface.strip()
            active_ips = self._get_local_ips()
            if bound_ip not in active_ips:
                if not self._kill_switch_triggered:
                    self._kill_switch_triggered = True
                    paused_count = self._pause_downloading_torrents()
                    self._record_event(
                        "WARNING",
                        "KILLSWITCH",
                        f"Bound interface {bound_ip} unavailable. Auto-paused {paused_count} download(s).",
                    )
            else:
                self._kill_switch_triggered = False
        else:
            self._kill_switch_triggered = False

    @staticmethod
    def _get_local_ips() -> set[str]:
        ips: set[str] = {"127.0.0.1", "::1"}
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None):
                ips.add(info[4][0])
        except OSError:
            pass
        return ips

    def _pause_downloading_torrents(self) -> int:
        paused = 0
        with self._lock:
            for handle in self._session.get_torrents():
                if not handle.is_valid():
                    continue
                st = handle.status()
                is_paused = bool(st.flags & lt.torrent_flags.paused)
                if not is_paused and not st.is_seeding:
                    handle.unset_flags(lt.torrent_flags.auto_managed)
                    handle.pause()
                    paused += 1
        return paused

    def _request_all_resume_saves(self) -> None:
        with self._lock:
            for handle in self._session.get_torrents():
                if handle.is_valid() and handle.need_save_resume_data():
                    handle.save_resume_data()
                    self._pending_resume_saves += 1

    def _add_torrent_info(
        self,
        ti: lt.torrent_info,
        source_label: str,
        save_path: str | None = None,
        paused: bool | None = None,
        sequential: bool | None = None,
    ) -> str:
        settings = self.config.get()
        dest = validate_save_path(save_path or settings.download_dir)
        renamed = _sanitize_torrent_info_paths(ti)
        if renamed:
            self._record_event(
                "WARNING",
                "SECURITY",
                f"Sanitized {renamed} unsafe path(s) inside '{source_label}'.",
            )

        if not ti.priv():
            existing_urls = {tr.url for tr in ti.trackers()}
            for url in DEFAULT_FALLBACK_TRACKERS:
                if url not in existing_urls:
                    ti.add_tracker(url, 1)

        params = lt.add_torrent_params()
        params.ti = ti
        params.save_path = str(dest)

        start_paused = settings.start_paused if paused is None else paused
        seq = settings.sequential_default if sequential is None else sequential

        if start_paused:
            params.flags |= lt.torrent_flags.paused
            params.flags &= ~lt.torrent_flags.auto_managed
        else:
            params.flags &= ~lt.torrent_flags.paused
            params.flags |= lt.torrent_flags.auto_managed

        if seq:
            params.flags |= lt.torrent_flags.sequential_download

        with self._lock:
            handle = self._session.add_torrent(params)
            ih = _info_hash_hex(handle)
            torrent_bytes = lt.bencode(lt.create_torrent(ti).generate())
            _atomic_write_bytes(self.paths.resume_dir / f"{ih}.torrent", torrent_bytes)
            handle.save_resume_data()

        self._record_event("INFO", "TRANSFER", f"Added torrent: {ti.name()}")
        return ih

    def add_torrent_file(
        self,
        torrent_path: str,
        save_path: str | None = None,
        paused: bool | None = None,
        sequential: bool | None = None,
    ) -> str:
        src = Path(torrent_path)
        if not src.exists() or not src.is_file():
            raise SecurityValidationError("Selected .torrent file does not exist.")
        if src.stat().st_size > 25 * 1024 * 1024:
            raise SecurityValidationError(".torrent file exceeds 25 MB safety limit.")

        ti = lt.torrent_info(str(src))
        return self._add_torrent_info(
            ti,
            source_label=src.name,
            save_path=save_path,
            paused=paused,
            sequential=sequential,
        )

    def add_torrent_bytes(
        self,
        raw_bytes: bytes,
        source_name: str = "dropped.torrent",
        save_path: str | None = None,
        paused: bool | None = None,
        sequential: bool | None = None,
    ) -> str:
        if not isinstance(raw_bytes, (bytes, bytearray)) or not raw_bytes:
            raise SecurityValidationError("Dropped .torrent file is empty.")
        if len(raw_bytes) > 25 * 1024 * 1024:
            raise SecurityValidationError(".torrent file exceeds 25 MB safety limit.")

        try:
            decoded = lt.bdecode(bytes(raw_bytes))
            if not isinstance(decoded, dict):
                raise SecurityValidationError("Invalid or corrupted .torrent file.")
            ti = lt.torrent_info(decoded)
        except SecurityValidationError:
            raise
        except Exception as exc:
            raise SecurityValidationError("Invalid or corrupted .torrent file.") from exc

        return self._add_torrent_info(
            ti,
            source_label=Path(source_name).name or "dropped.torrent",
            save_path=save_path,
            paused=paused,
            sequential=sequential,
        )

    def add_magnet(
        self,
        uri: str,
        save_path: str | None = None,
        paused: bool | None = None,
        sequential: bool | None = None,
    ) -> str:
        settings = self.config.get()
        cleaned_uri = validate_magnet_uri(uri)
        dest = validate_save_path(save_path or settings.download_dir)

        params = lt.parse_magnet_uri(cleaned_uri)
        existing_trackers = set(params.trackers)
        params.trackers = list(params.trackers) + [
            url for url in DEFAULT_FALLBACK_TRACKERS if url not in existing_trackers
        ]
        params.save_path = str(dest)

        start_paused = settings.start_paused if paused is None else paused
        seq = settings.sequential_default if sequential is None else sequential

        if start_paused:
            params.flags |= lt.torrent_flags.paused
            params.flags &= ~lt.torrent_flags.auto_managed
        else:
            params.flags &= ~lt.torrent_flags.paused
            params.flags |= lt.torrent_flags.auto_managed

        if seq:
            params.flags |= lt.torrent_flags.sequential_download

        with self._lock:
            handle = self._session.add_torrent(params)
            ih = _info_hash_hex(handle)

        self._record_event("INFO", "TRANSFER", f"Added magnet link ({ih[:8]}).")
        return ih

    def _find_handle(self, info_hash: str) -> lt.torrent_handle:
        target = info_hash.strip().lower()
        for handle in self._session.get_torrents():
            if handle.is_valid() and _info_hash_hex(handle) == target:
                return handle
        raise ValueError("Torrent not found in active session.")

    def pause(self, info_hash: str) -> None:
        with self._lock:
            handle = self._find_handle(info_hash)
            handle.unset_flags(lt.torrent_flags.auto_managed)
            handle.pause()
            handle.save_resume_data()
        self._record_event("INFO", "CONTROL", f"Paused torrent {info_hash[:8]}.")

    def resume(self, info_hash: str) -> None:
        with self._lock:
            if self._low_disk_triggered:
                raise SecurityValidationError("Cannot resume while low-disk fail-safe is active.")
            if self._kill_switch_triggered:
                raise SecurityValidationError("Cannot resume while interface kill-switch is active.")
            handle = self._find_handle(info_hash)
            handle.set_flags(lt.torrent_flags.auto_managed)
            handle.resume()
            handle.save_resume_data()
        self._record_event("INFO", "CONTROL", f"Resumed torrent {info_hash[:8]}.")

    def pause_all(self) -> int:
        count = 0
        with self._lock:
            for handle in self._session.get_torrents():
                if handle.is_valid():
                    handle.unset_flags(lt.torrent_flags.auto_managed)
                    handle.pause()
                    count += 1
        self._record_event("INFO", "CONTROL", f"Paused all torrents ({count}).")
        return count

    def resume_all(self) -> int:
        if self._low_disk_triggered:
            raise SecurityValidationError("Cannot resume while low-disk fail-safe is active.")
        if self._kill_switch_triggered:
            raise SecurityValidationError("Cannot resume while interface kill-switch is active.")
        count = 0
        with self._lock:
            for handle in self._session.get_torrents():
                if handle.is_valid():
                    handle.set_flags(lt.torrent_flags.auto_managed)
                    handle.resume()
                    count += 1
        self._record_event("INFO", "CONTROL", f"Resumed all torrents ({count}).")
        return count

    def remove(self, info_hash: str, delete_files: bool = False) -> None:
        target = info_hash.strip().lower()
        with self._lock:
            handle = self._find_handle(target)
            name = handle.status().name or target[:8]
            options = lt.session.delete_files if delete_files else 0
            self._session.remove_torrent(handle, options)
            for ext in (".fastresume", ".torrent"):
                artifact = self.paths.resume_dir / f"{target}{ext}"
                if artifact.exists():
                    try:
                        artifact.unlink()
                    except OSError:
                        pass
        suffix = " and deleted local files" if delete_files else ""
        self._record_event("INFO", "CONTROL", f"Removed '{name}'{suffix}.")

    def force_recheck(self, info_hash: str) -> None:
        with self._lock:
            handle = self._find_handle(info_hash)
            handle.force_recheck()
        self._record_event("INFO", "CONTROL", f"Started hash recheck for {info_hash[:8]}.")

    def force_reannounce(self, info_hash: str) -> None:
        with self._lock:
            handle = self._find_handle(info_hash)
            handle.force_reannounce()
        self._record_event("INFO", "CONTROL", f"Forced tracker reannounce for {info_hash[:8]}.")

    def set_sequential(self, info_hash: str, enabled: bool) -> None:
        with self._lock:
            handle = self._find_handle(info_hash)
            if enabled:
                handle.set_flags(lt.torrent_flags.sequential_download)
            else:
                handle.unset_flags(lt.torrent_flags.sequential_download)
            handle.save_resume_data()

    def set_file_priority(self, info_hash: str, file_index: int, priority: int) -> None:
        clamped = max(0, min(7, int(priority)))
        with self._lock:
            handle = self._find_handle(info_hash)
            handle.file_priority(int(file_index), clamped)
            handle.save_resume_data()

    def update_settings(self, patch: dict[str, Any]) -> AppSettings:
        if "download_dir" in patch and patch["download_dir"]:
            validate_save_path(str(patch["download_dir"]))
        updated = self.config.update(patch)
        self._apply_session_settings(updated)
        if "ip_blocklist_path" in patch:
            self._load_ip_blocklist(updated.ip_blocklist_path)
        self._check_failsafes()
        self._record_event("INFO", "CONFIG", "Updated session and security settings.")
        return updated

    def get_snapshot(self) -> dict[str, Any]:
        settings = self.config.get()
        try:
            disk_free_bytes = shutil.disk_usage(settings.download_dir).free
        except OSError:
            disk_free_bytes = 0

        torrents: list[dict[str, Any]] = []
        total_down_bps = 0
        total_up_bps = 0
        total_downloaded = 0
        total_uploaded = 0
        counts = {
            "all": 0,
            "downloading": 0,
            "seeding": 0,
            "completed": 0,
            "paused": 0,
            "active": 0,
            "errored": 0,
        }

        with self._lock:
            for handle in self._session.get_torrents():
                if not handle.is_valid():
                    continue
                st = handle.status()
                ih = _info_hash_hex(handle)
                is_paused = bool(st.flags & lt.torrent_flags.paused)
                is_sequential = bool(st.flags & lt.torrent_flags.sequential_download)
                has_error = bool(st.errc and st.errc.value() != 0)
                error_msg = st.errc.message() if has_error else ""

                if has_error:
                    state_label = "Error"
                elif is_paused:
                    state_label = "Paused"
                else:
                    state_label = STATE_LABELS.get(st.state, "Unknown")

                ppm = getattr(st, "progress_ppm", None)
                progress = round(ppm / 10000.0, 2) if ppm is not None else round(st.progress * 100.0, 2)
                down_rate = int(st.download_payload_rate)
                up_rate = int(st.upload_payload_rate)
                total_down_bps += down_rate
                total_up_bps += up_rate
                total_downloaded += int(st.total_done)
                total_uploaded += int(st.all_time_upload)

                remaining = max(0, int(st.total_wanted - st.total_wanted_done))
                eta_seconds = int(remaining / down_rate) if down_rate > 0 and remaining > 0 else -1
                ratio = round(st.all_time_upload / st.total_done, 2) if st.total_done > 0 else 0.0

                counts["all"] += 1
                if has_error:
                    counts["errored"] += 1
                if is_paused:
                    counts["paused"] += 1
                elif st.state in (lt.torrent_status.states.downloading, lt.torrent_status.states.downloading_metadata):
                    counts["downloading"] += 1
                elif st.state == lt.torrent_status.states.seeding:
                    counts["seeding"] += 1
                if progress >= 100.0 or st.is_finished:
                    counts["completed"] += 1
                if down_rate > 0 or up_rate > 0:
                    counts["active"] += 1

                torrents.append(
                    {
                        "info_hash": ih,
                        "name": st.name or f"Magnet ({ih[:8]})",
                        "size": int(st.total_wanted),
                        "progress": progress,
                        "state": state_label,
                        "paused": is_paused,
                        "sequential": is_sequential,
                        "has_error": has_error,
                        "error_message": error_msg,
                        "down_rate": down_rate,
                        "up_rate": up_rate,
                        "num_seeds": int(st.num_seeds),
                        "num_peers": int(st.num_peers),
                        "eta": eta_seconds,
                        "ratio": ratio,
                        "save_path": st.save_path or settings.download_dir,
                        "added_time": int(st.added_time),
                    }
                )

            events = [event.to_dict() for event in self._events]
            history = list(self._speed_history)

        return {
            "torrents": torrents,
            "counts": counts,
            "global": {
                "down_rate": total_down_bps,
                "up_rate": total_up_bps,
                "total_downloaded": total_downloaded,
                "total_uploaded": total_uploaded,
                "dht_nodes": self._dht_nodes,
                "disk_free_bytes": disk_free_bytes,
                "low_disk_triggered": self._low_disk_triggered,
                "kill_switch_triggered": self._kill_switch_triggered,
                "encryption_policy": settings.encryption_policy,
                "anonymous_mode": settings.anonymous_mode,
                "blocklist_rules": self._blocklist_rules_count,
                "theme": settings.theme,
            },
            "speed_history": history,
            "events": events,
        }

    def get_torrent_details(self, info_hash: str) -> dict[str, Any]:
        with self._lock:
            handle = self._find_handle(info_hash)
            st = handle.status()
            ti = handle.torrent_file()

            files_list: list[dict[str, Any]] = []
            if ti is not None:
                fs = ti.files()
                priorities = handle.get_file_priorities()
                progress_bytes = handle.file_progress()
                for idx in range(fs.num_files()):
                    size = int(fs.file_size(idx))
                    done = int(progress_bytes[idx]) if idx < len(progress_bytes) else 0
                    pct = round((done / size) * 100.0, 2) if size > 0 else 100.0
                    prio = int(priorities[idx]) if idx < len(priorities) else 4
                    files_list.append(
                        {
                            "index": idx,
                            "path": fs.file_path(idx),
                            "size": size,
                            "progress": pct,
                            "priority": prio,
                        }
                    )

            trackers_list = [
                {
                    "url": tr["url"],
                    "tier": tr.get("tier", 0),
                    "fails": tr.get("fails", 0),
                    "message": tr.get("message", ""),
                }
                for tr in handle.trackers()
            ]

            peers_list = []
            for peer in handle.get_peer_info():
                peers_list.append(
                    {
                        "ip": str(peer.ip[0]) if peer.ip else "",
                        "port": int(peer.ip[1]) if peer.ip else 0,
                        "client": peer.client.decode("utf-8", errors="replace") if isinstance(peer.client, bytes) else str(peer.client),
                        "down_rate": int(peer.down_speed),
                        "up_rate": int(peer.up_speed),
                        "progress": round(float(peer.progress) * 100.0, 1),
                    }
                )

            return {
                "general": {
                    "info_hash": _info_hash_hex(handle),
                    "name": st.name or _info_hash_hex(handle),
                    "save_path": st.save_path,
                    "total_size": int(st.total_wanted),
                    "downloaded": int(st.total_done),
                    "uploaded": int(st.all_time_upload),
                    "pieces": f"{st.num_pieces} / {ti.num_pieces() if ti else 0}",
                    "piece_size": int(ti.piece_length()) if ti else 0,
                    "sequential": bool(st.flags & lt.torrent_flags.sequential_download),
                    "private": bool(ti.priv()) if ti else False,
                },
                "files": files_list,
                "trackers": trackers_list,
                "peers": peers_list,
            }

    def shutdown(self) -> None:
        self._stop_event.set()
        with self._lock:
            self._session.pause()
            self._pending_resume_saves = 0
            for handle in self._session.get_torrents():
                if handle.is_valid():
                    handle.save_resume_data()
                    self._pending_resume_saves += 1

        deadline = time.monotonic() + 3.0
        while self._pending_resume_saves > 0 and time.monotonic() < deadline:
            self._process_alerts()
            time.sleep(0.05)

        if self._worker.is_alive():
            self._worker.join(timeout=1.5)
        self._record_event("INFO", "ENGINE", "Engine shutdown complete.")
