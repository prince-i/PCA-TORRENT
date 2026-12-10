from pathlib import Path

from pca_torrent.config import ConfigManager
from pca_torrent.paths import PortablePaths


def test_config_creates_defaults_and_clamps_values(tmp_path: Path):
    paths = PortablePaths.create(tmp_path)
    cfg = ConfigManager(paths)
    assert cfg.settings.encryption_policy == "enabled"
    assert cfg.settings.anonymous_mode is False
    assert 49160 <= cfg.settings.listen_port <= 65534
    assert cfg.settings.theme == "dark"

    updated = cfg.update({"listen_port": 999999, "encryption_policy": "invalid", "theme": "tactical-green"})
    assert updated.listen_port == 65535
    assert updated.encryption_policy == "enabled"
    assert updated.theme == "tactical-green"


def test_config_recovers_from_corrupt_json(tmp_path: Path):
    paths = PortablePaths.create(tmp_path)
    paths.settings_file.write_text("{corrupt json", encoding="utf-8")

    cfg = ConfigManager(paths)
    assert cfg.recovered_from_corruption is True
    assert 49160 <= cfg.settings.listen_port <= 65534
    backups = list(paths.config_dir.glob("settings.corrupt.*.json"))
    assert len(backups) == 1
