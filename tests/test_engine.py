import base64
from pathlib import Path

import libtorrent as lt

from pca_torrent.bridge import ApiBridge
from pca_torrent.config import ConfigManager
from pca_torrent.engine import TorrentEngine
from pca_torrent.paths import PortablePaths


def _create_sample_torrent(tmp_path: Path, private: bool = False) -> Path:
    payload_file = tmp_path / ("private.bin" if private else "sample.bin")
    payload_file.write_bytes(b"pca-torrent-test-data" * 128)
    fs = lt.file_storage()
    lt.add_files(fs, str(payload_file))
    ct = lt.create_torrent(fs)
    ct.set_creator("PCA-TORRENT-Test")
    if private:
        ct.set_priv(True)
    lt.set_piece_hashes(ct, str(tmp_path))
    torrent_path = tmp_path / ("private.torrent" if private else "sample.torrent")
    torrent_path.write_bytes(lt.bencode(ct.generate()))
    return torrent_path


def test_engine_add_pause_resume_remove_and_bridge(tmp_path: Path):
    paths = PortablePaths.create(tmp_path / "portable")
    cfg = ConfigManager(paths)
    engine = TorrentEngine(paths, cfg)
    bridge = ApiBridge(engine)

    try:
        torrent_file = _create_sample_torrent(tmp_path)
        res = bridge.add_torrent_path(str(torrent_file), paused=True, sequential=True)
        assert res["ok"] is True
        ih = res["data"]["info_hash"]

        snap_res = bridge.get_state()
        assert snap_res["ok"] is True
        assert snap_res["data"]["counts"]["all"] == 1
        assert snap_res["data"]["torrents"][0]["paused"] is True
        assert snap_res["data"]["torrents"][0]["sequential"] is True

        details_res = bridge.get_torrent_details(ih)
        assert details_res["ok"] is True
        assert len(details_res["data"]["files"]) == 1
        assert len(details_res["data"]["trackers"]) >= 1

        priv_torrent = _create_sample_torrent(tmp_path, private=True)
        priv_res = bridge.add_torrent_path(str(priv_torrent), paused=True)
        assert priv_res["ok"] is True
        priv_ih = priv_res["data"]["info_hash"]
        assert bridge.get_torrent_details(priv_ih)["data"]["trackers"] == []
        assert bridge.remove_torrent(priv_ih, delete_files=False)["ok"] is True

        assert bridge.resume_torrent(ih)["ok"] is True
        assert bridge.pause_torrent(ih)["ok"] is True
        assert bridge.remove_torrent(ih, delete_files=False)["ok"] is True

        final_snap = bridge.get_state()
        assert final_snap["data"]["counts"]["all"] == 0
        assert final_snap["data"]["global"]["encryption_policy"] == "enabled"
        assert final_snap["data"]["global"]["anonymous_mode"] is False

        b64_payload = base64.b64encode(torrent_file.read_bytes()).decode("ascii")
        drop_res = bridge.add_torrent_bytes("sample.torrent", b64_payload, paused=True)
        assert drop_res["ok"] is True
        assert bridge.remove_torrent(drop_res["data"]["info_hash"], delete_files=False)["ok"] is True

        bad_ext = bridge.add_torrent_bytes("notes.txt", b64_payload)
        assert bad_ext["ok"] is False

        bad_bytes = bridge.add_torrent_bytes("bad.torrent", base64.b64encode(b"not-a-torrent").decode("ascii"))
        assert bad_bytes["ok"] is False

        # VERIFY WORKER ALERT LOOP PROCESSES DHT STATS WITHOUT ATTRIBUTE ERROR.
        engine._session.post_dht_stats()
        import time
        time.sleep(0.6)
        snap_after = bridge.get_state()
        assert snap_after["ok"] is True
        error_events = [e for e in snap_after["data"]["events"] if e["level"] == "ERROR"]
        assert error_events == []
    finally:
        engine.shutdown()
