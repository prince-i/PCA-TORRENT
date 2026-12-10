from pathlib import Path

import pytest

from pca_torrent.security import (
    SecurityValidationError,
    parse_ip_blocklist,
    sanitize_relative_path,
    validate_magnet_uri,
    validate_save_path,
)


def test_validate_magnet_uri_accepts_hex_and_base32():
    hex_uri = "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&dn=Ubuntu"
    b32_uri = "magnet:?xt=urn:btih:ABCDEFGHIJKLMNOPQRSTUVWXYZ234567&dn=Test"
    assert validate_magnet_uri(hex_uri) == hex_uri
    assert validate_magnet_uri(b32_uri) == b32_uri


@pytest.mark.parametrize(
    "bad_uri",
    [
        "",
        "http://example.com/file.torrent",
        "magnet:?dn=NoHash",
        "magnet:?xt=urn:btih:short",
        "magnet:?xt=urn:btih:zzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz",
    ],
)
def test_validate_magnet_uri_rejects_invalid(bad_uri):
    with pytest.raises(SecurityValidationError):
        validate_magnet_uri(bad_uri)


def test_sanitize_relative_path_blocks_traversal_and_reserved_names():
    with pytest.raises(SecurityValidationError):
        sanitize_relative_path("../../Windows/System32/cmd.exe")
    with pytest.raises(SecurityValidationError):
        sanitize_relative_path("C:\\evil\\file.txt")
    assert sanitize_relative_path("folder/CON.txt") == "folder/_CON.txt"
    assert sanitize_relative_path("valid/sub/movie.mkv") == "valid/sub/movie.mkv"


def test_validate_save_path_creates_directory(tmp_path: Path):
    target = tmp_path / "downloads" / "sub"
    resolved = validate_save_path(str(target))
    assert resolved.exists() and resolved.is_dir()


def test_parse_ip_blocklist_handles_p2p_and_cidr(tmp_path: Path):
    blocklist = tmp_path / "list.p2p"
    blocklist.write_text(
        "# comment\n"
        "BadActor:192.168.1.1-192.168.1.50\n"
        "10.0.0.0/24\n"
        "malformed-entry\n",
        encoding="utf-8",
    )
    ranges, skipped = parse_ip_blocklist(blocklist)
    assert len(ranges) == 2
    assert skipped == 1
    assert ranges[0] == ("192.168.1.1", "192.168.1.50")
    assert ranges[1] == ("10.0.0.0", "10.0.0.255")
