from __future__ import annotations

import ipaddress
import os
import re
from pathlib import Path
from typing import Iterable
from urllib.parse import parse_qs, urlparse

MAGNET_HEX_RE = re.compile(r"^[0-9a-fA-F]{40}$")
MAGNET_B32_RE = re.compile(r"^[A-Z2-7]{32}$")
WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
ILLEGAL_WIN_CHARS_RE = re.compile(r'[<>:"|?*\x00-\x1f]')


class SecurityValidationError(ValueError):
    pass


def validate_magnet_uri(uri: str) -> str:
    if not isinstance(uri, str):
        raise SecurityValidationError("Magnet URI must be a text string.")
    cleaned = uri.strip()
    if len(cleaned) > 8192:
        raise SecurityValidationError("Magnet URI exceeds maximum allowed length.")
    if not cleaned.lower().startswith("magnet:?"):
        raise SecurityValidationError("Invalid magnet link: must start with 'magnet:?'.")

    parsed = urlparse(cleaned)
    query = parse_qs(parsed.query, keep_blank_values=False)
    xt_values = query.get("xt", [])
    if not xt_values:
        raise SecurityValidationError("Invalid magnet link: missing 'xt' info-hash parameter.")

    has_valid_btih = False
    for xt in xt_values:
        lower_xt = xt.lower()
        if lower_xt.startswith("urn:btih:"):
            digest = xt[9:].strip()
            if MAGNET_HEX_RE.match(digest) or MAGNET_B32_RE.match(digest.upper()):
                has_valid_btih = True
                break
        elif lower_xt.startswith("urn:btmh:"):
            digest = xt[9:].strip()
            if len(digest) >= 64 and re.fullmatch(r"[0-9a-fA-F]+", digest):
                has_valid_btih = True
                break

    if not has_valid_btih:
        raise SecurityValidationError("Invalid magnet link: malformed BitTorrent info-hash.")

    return cleaned


def sanitize_relative_path(rel_path: str) -> str:
    if not isinstance(rel_path, str) or not rel_path.strip():
        raise SecurityValidationError("Torrent file path cannot be empty.")

    normalized = rel_path.replace("\\", "/").strip()
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        raise SecurityValidationError(f"Absolute paths are forbidden in torrent metadata: {rel_path}")

    parts = [part for part in normalized.split("/") if part]
    if not parts:
        raise SecurityValidationError("Torrent file path resolved to empty.")

    safe_parts: list[str] = []
    for part in parts:
        if part in (".", ".."):
            raise SecurityValidationError(f"Path traversal segment '{part}' is forbidden.")
        cleaned_part = ILLEGAL_WIN_CHARS_RE.sub("_", part).strip(" .")
        if not cleaned_part:
            cleaned_part = "_"
        stem = cleaned_part.split(".")[0].upper()
        if stem in WINDOWS_RESERVED_NAMES:
            cleaned_part = f"_{cleaned_part}"
        safe_parts.append(cleaned_part)

    return "/".join(safe_parts)


def validate_torrent_paths(file_paths: Iterable[str]) -> list[str]:
    return [sanitize_relative_path(path) for path in file_paths]


def validate_save_path(path_str: str) -> Path:
    if not isinstance(path_str, str) or not path_str.strip():
        raise SecurityValidationError("Download directory cannot be empty.")

    raw_path = Path(path_str.strip()).expanduser()
    try:
        resolved = raw_path.resolve(strict=False)
    except OSError as exc:
        raise SecurityValidationError("Download directory path could not be resolved.") from exc

    if resolved.exists() and not resolved.is_dir():
        raise SecurityValidationError("Selected download path is a file, not a directory.")

    try:
        resolved.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise SecurityValidationError("Cannot create or access the selected download directory.") from exc

    if not os.access(resolved, os.W_OK):
        raise SecurityValidationError("Selected download directory is not writable.")

    return resolved


def parse_ip_blocklist(file_path: str | Path) -> tuple[list[tuple[str, str]], int]:
    path = Path(file_path)
    if not path.exists() or not path.is_file():
        raise SecurityValidationError("IP blocklist file does not exist.")

    ranges: list[tuple[str, str]] = []
    skipped = 0

    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line or line.startswith("#") or line.startswith("//"):
                continue

            # SUPPORT BOTH P2P FORMAT (DESC:START-END) AND CIDR/SINGLE IP FORMAT.
            if ":" in line and "-" in line.rsplit(":", 1)[-1]:
                range_part = line.rsplit(":", 1)[-1].strip()
            else:
                range_part = line

            if "-" in range_part:
                start_str, end_str = [item.strip() for item in range_part.split("-", 1)]
                try:
                    start_ip = ipaddress.ip_address(start_str)
                    end_ip = ipaddress.ip_address(end_str)
                    if start_ip.version != end_ip.version or int(start_ip) > int(end_ip):
                        skipped += 1
                        continue
                    ranges.append((str(start_ip), str(end_ip)))
                except ValueError:
                    skipped += 1
            else:
                try:
                    network = ipaddress.ip_network(range_part, strict=False)
                    ranges.append((str(network.network_address), str(network.broadcast_address)))
                except ValueError:
                    skipped += 1

    return ranges, skipped


def format_safe_error(exc: Exception) -> str:
    if isinstance(exc, SecurityValidationError):
        return str(exc)
    if isinstance(exc, FileNotFoundError):
        return "The requested file or directory could not be found."
    if isinstance(exc, PermissionError):
        return "Permission denied while accessing the requested path."
    if isinstance(exc, ValueError):
        return str(exc) or "Invalid input provided."
    return f"Operation failed ({type(exc).__name__}). Check logs for details."
