import threading
from unittest.mock import Mock, patch
import pytest

from lidarr_client import LidarrClient


class FakeResponse:
    def __init__(self, status_code, payload, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        return self._payload

    def close(self):
        pass


@pytest.fixture
def config():
    cfg = Mock()
    cfg.lidarr_address = "http://lidarr.test"
    cfg.lidarr_api_key = "test-api-key"
    cfg.lidarr_api_timeout = 30
    cfg.lidarr_download_path = ""
    return cfg


@pytest.fixture
def client(config):
    return LidarrClient(config, Mock())


# --- get_wanted_albums ---


def test_get_wanted_albums_hits_correct_endpoint(client):
    with patch.object(client.session, "get", return_value=FakeResponse(200, {"records": []})) as mock_get:
        client.get_wanted_albums(page=1)
    url = mock_get.call_args[0][0]
    assert "http://lidarr.test" in url
    assert "wanted/missing" in url


def test_get_wanted_albums_sends_page_param(client):
    with patch.object(client.session, "get", return_value=FakeResponse(200, {"records": []})) as mock_get:
        client.get_wanted_albums(page=3, page_size=500)
    params = mock_get.call_args[1]["params"]
    assert params["page"] == 3
    assert params["pageSize"] == 500


def test_get_wanted_albums_includes_api_key(client):
    with patch.object(client.session, "get", return_value=FakeResponse(200, {"records": []})) as mock_get:
        client.get_wanted_albums(page=1)
    params = mock_get.call_args[1]["params"]
    assert params["apikey"] == "test-api-key"


def test_get_wanted_albums_returns_response(client):
    fake = FakeResponse(200, {"records": [{"id": 1}]})
    with patch.object(client.session, "get", return_value=fake):
        response = client.get_wanted_albums(page=1)
    assert response.status_code == 200
    assert response.json()["records"][0]["id"] == 1


# --- get_tracks_for_album ---


def test_get_tracks_for_album_hits_correct_endpoint(client):
    with patch.object(client.session, "get", return_value=FakeResponse(200, [])) as mock_get:
        client.get_tracks_for_album(album_id=42)
    url = mock_get.call_args[0][0]
    assert "/api/v1/track" in url


def test_get_tracks_for_album_sends_album_id(client):
    with patch.object(client.session, "get", return_value=FakeResponse(200, [])) as mock_get:
        client.get_tracks_for_album(album_id=42)
    params = mock_get.call_args[1]["params"]
    assert params["albumId"] == 42


def test_get_tracks_for_album_returns_response(client):
    tracks = [{"id": 1, "title": "Track A"}]
    with patch.object(client.session, "get", return_value=FakeResponse(200, tracks)):
        response = client.get_tracks_for_album(album_id=1)
    assert response.json() == tracks


# --- get_root_folders ---


def test_get_root_folders_returns_paths(client):
    payload = [{"path": "/music"}, {"path": "/music2"}]
    with patch.object(client.session, "get", return_value=FakeResponse(200, payload)):
        folders = client.get_root_folders()
    assert folders == ["/music", "/music2"]


def test_get_root_folders_returns_empty_list_on_error(client):
    with patch.object(client.session, "get", return_value=FakeResponse(500, None, "Server Error")):
        folders = client.get_root_folders()
    assert folders == []


# --- trigger_library_scan ---


def test_trigger_library_scan_posts_rescan_command(client):
    with patch.object(client.session, "post", return_value=FakeResponse(201, {})) as mock_post:
        client.trigger_library_scan(["/music"])
    posted = mock_post.call_args[1]["json"]
    assert posted["name"] == "RescanFolders"
    assert posted["folders"] == ["/music"]


def test_trigger_library_scan_returns_response(client):
    with patch.object(client.session, "post", return_value=FakeResponse(201, {})):
        response = client.trigger_library_scan(["/music"])
    assert response.status_code == 201


def test_trigger_library_scan_uses_api_key_header(client):
    with patch.object(client.session, "post", return_value=FakeResponse(201, {})) as mock_post:
        client.trigger_library_scan(["/music"])
    headers = mock_post.call_args[1]["headers"]
    assert headers["X-Api-Key"] == "test-api-key"


def _candidate(**over):
    c = {
        "path": "/media/downloads/lidatube/Artist/Album (2020)/track.mp3",
        "artist": {"id": 5}, "album": {"id": 10}, "albumReleaseId": 100,
        "quality": {"quality": {"id": 8, "name": "MP3-320"}},
        "tracks": [{"id": 42, "title": "My Song"}],
    }
    c.update(over)
    return c


def test_scan_import_candidates_hits_manualimport_with_folder(client):
    with patch.object(client.session, "get", return_value=FakeResponse(200, [])) as mock_get:
        client.scan_import_candidates("/media/downloads/lidatube/Artist/Album (2020)")
    assert "manualimport" in mock_get.call_args[0][0]
    assert mock_get.call_args[1]["params"]["folder"] == "/media/downloads/lidatube/Artist/Album (2020)"


def test_import_candidates_posts_manualimport_command_with_move(client):
    with patch.object(client.session, "post", return_value=FakeResponse(201, {})) as mock_post:
        response, count = client.import_candidates([_candidate()], import_mode="move")
    assert count == 1 and response.status_code == 201
    assert "command" in mock_post.call_args[0][0]
    body = mock_post.call_args[1]["json"]
    assert body["name"] == "ManualImport" and body["importMode"] == "move"
    f = body["files"][0]
    assert f["trackIds"] == [42]
    assert f["quality"] == {"quality": {"id": 8, "name": "MP3-320"}}
    assert f["artistId"] == 5 and f["albumId"] == 10 and f["albumReleaseId"] == 100


def test_import_candidates_skips_unmatched_candidates(client):
    # A candidate Lidarr couldn't match (no tracks) must not be imported.
    with patch.object(client.session, "post", return_value=FakeResponse(201, {})) as mock_post:
        response, count = client.import_candidates([_candidate(tracks=[])])
    assert count == 0 and response is None
    mock_post.assert_not_called()


# --- thread-local sessions ---


# --- import_album / rescan_library ---


_ALBUM = {
    "artist": "Artist",
    "album_name": "Album",
    "artist_path": "/music/Artist/",
    "album_folder": "Album (2024)",
    "album_full_path": "/music/Artist/Album (2024)",
    "album_id": 10,
}


_FOLDER = "/music/Artist/Album (2024)"


def _scanned(name="track.mp3", track_id=42, **over):
    return _candidate(**dict({"path": f"{_FOLDER}/{name}", "tracks": [{"id": track_id}], "rejections": []}, **over))


def _lidarr_track(track_id=42, **over):
    return dict({"id": track_id, "hasFile": False, "trackFileId": 0}, **over)


def _import(client, candidates, tracks, downloaded):
    """Run import_album against a fake Lidarr; returns the file entries posted to ManualImport."""
    def get(url, **kwargs):
        return FakeResponse(200, candidates if url.endswith("manualimport") else tracks)

    with patch.object(client.session, "get", side_effect=get), \
            patch.object(client.session, "post", return_value=FakeResponse(201, {})) as post:
        client.import_album(dict(_ALBUM), downloaded)
    return post.call_args[1]["json"]["files"] if post.called else []


def _warnings(client):
    return " | ".join(str(call.args[0]) for call in client.logger.warning.call_args_list)


@pytest.mark.parametrize("download_path, scanned_folder", [
    ("/staging", "/staging/Artist/Album (2024)"),
    ("", "/music/Artist/Album (2024)"),
])
def test_import_album_scans_the_staging_or_in_place_folder(client, download_path, scanned_folder):
    client.config.lidarr_download_path = download_path
    scan = FakeResponse(200, [])
    scan.close = Mock()
    with patch.object(client, "scan_import_candidates", return_value=scan) as scan_mock:
        client.import_album(dict(_ALBUM), {"track.mp3": 42})
    scan_mock.assert_called_once_with(scanned_folder)
    scan.close.assert_called_once_with()


def test_import_album_imports_a_file_for_a_track_without_a_file(client):
    files = _import(client, [_scanned()], [_lidarr_track()], {"track.mp3": 42})
    assert [f["trackIds"] for f in files] == [[42]]


@pytest.mark.parametrize("state", [{"hasFile": True}, {"trackFileId": 7}])
def test_import_album_never_imports_over_a_track_that_has_a_file(client, state):
    assert _import(client, [_scanned()], [_lidarr_track(**state)], {"track.mp3": 42}) == []
    assert "track.mp3" in _warnings(client) and "already has a file" in _warnings(client)


def _rejected(*reasons):
    return _scanned(rejections=[{"reason": reason, "type": "permanent"} for reason in reasons])


@pytest.mark.parametrize("reason", [
    "Album match is not close enough: 62.1 % vs 80 % [year, country, tracks, missing tracks]",
    "Has missing tracks",
    "Has fewer tracks than existing release",
    "Not an upgrade for existing album file(s)",
])
def test_import_album_ignores_rejections_about_the_album_as_a_whole(client, reason):
    # LidaTube only fetches missing tracks, so Lidarr says this of nearly everything it downloads.
    files = _import(client, [_rejected(reason)], [_lidarr_track()], {"track.mp3": 42})
    assert [f["trackIds"] for f in files] == [[42]]
    assert reason in str(client.logger.debug.call_args_list)


@pytest.mark.parametrize("reason", ["Not an upgrade for existing track file(s)", "Track already has a file"])
def test_import_album_heeds_a_rejection_about_the_tracks_own_file(client, reason):
    candidate = _rejected("Has missing tracks", reason)
    assert _import(client, [candidate], [_lidarr_track()], {"track.mp3": 42}) == []
    assert reason in _warnings(client)


@pytest.mark.parametrize("candidate_track, state", [(42, {"hasFile": True}), (43, {})])
def test_ignoring_rejections_does_not_loosen_the_track_checks(client, candidate_track, state):
    candidate = _rejected("Has missing tracks")
    candidate["tracks"] = [{"id": candidate_track}]
    tracks = [_lidarr_track(42, **state), _lidarr_track(43)]
    assert _import(client, [candidate], tracks, {"track.mp3": 42}) == []


def test_import_album_skips_a_file_lidarr_maps_to_a_different_track(client):
    tracks = [_lidarr_track(42), _lidarr_track(43)]
    assert _import(client, [_scanned(track_id=43)], tracks, {"track.mp3": 42}) == []
    assert "downloaded for track 42" in _warnings(client)


def test_import_album_skips_a_file_spanning_more_than_its_own_track(client):
    candidate = _scanned(tracks=[{"id": 42}, {"id": 43}])
    assert _import(client, [candidate], [_lidarr_track(42), _lidarr_track(43)], {"track.mp3": 42}) == []


@pytest.mark.parametrize("downloaded, said", [
    ({"other.mp3": 42}, "not among the files downloaded for this import"),
    ({"track.mp3": None}, "more than one track"),
])
def test_import_album_skips_files_whose_downloaded_track_is_unknown(client, downloaded, said):
    assert _import(client, [_scanned()], [_lidarr_track()], downloaded) == []
    assert "track.mp3" in _warnings(client) and said in _warnings(client)


def test_import_album_skips_a_track_or_album_that_is_not_this_one(client):
    assert _import(client, [_scanned()], [_lidarr_track(99)], {"track.mp3": 42}) == []
    assert _import(client, [_scanned(album={"id": 11})], [_lidarr_track()], {"track.mp3": 42}) == []


def test_import_album_imports_the_good_files_and_leaves_the_rest(client):
    candidates = [_scanned("a.mp3", 42), _scanned("b.mp3", 43)]
    tracks = [_lidarr_track(42, hasFile=True), _lidarr_track(43)]
    files = _import(client, candidates, tracks, {"a.mp3": 42, "b.mp3": 43})
    assert [f["trackIds"] for f in files] == [[43]]


@pytest.mark.parametrize("failure", [FakeResponse(500, None), ConnectionError("down")])
def test_import_album_imports_nothing_when_the_tracks_cannot_be_read(client, failure):
    def get(url, **kwargs):
        if url.endswith("manualimport"):
            return FakeResponse(200, [_scanned()])
        if isinstance(failure, Exception):
            raise failure
        return failure

    with patch.object(client.session, "get", side_effect=get), patch.object(client.session, "post") as post:
        client.import_album(dict(_ALBUM), {"track.mp3": 42})
    post.assert_not_called()


def test_import_album_does_not_import_when_the_folder_scan_fails(client):
    scan = FakeResponse(500, None, text="boom")
    scan.close = Mock()
    with patch.object(client, "scan_import_candidates", return_value=scan), \
            patch.object(client, "import_candidates") as import_mock:
        client.import_album(dict(_ALBUM), {"track.mp3": 42})

    import_mock.assert_not_called()
    scan.close.assert_called_once_with()


def test_import_album_logs_instead_of_raising_on_lidarr_errors(client):
    with patch.object(client, "scan_import_candidates", side_effect=ConnectionError("down")):
        client.import_album(dict(_ALBUM), {"track.mp3": 42})
    client.logger.error.assert_called_once()


def test_rescan_library_rescans_every_root_folder(client):
    response = FakeResponse(201, {})
    response.close = Mock()
    with patch.object(client, "get_root_folders", return_value=["/music", "/audiobooks"]), \
            patch.object(client, "trigger_library_scan", return_value=response) as scan_mock:
        client.rescan_library()

    scan_mock.assert_called_once_with(["/music", "/audiobooks"])
    response.close.assert_called_once_with()


def test_rescan_library_skips_the_rescan_without_root_folders(client):
    with patch.object(client, "get_root_folders", return_value=[]), \
            patch.object(client, "trigger_library_scan") as scan_mock:
        client.rescan_library()
    scan_mock.assert_not_called()


def test_different_threads_get_different_sessions(client):
    """Each thread must have its own session so connections don't share a pool."""
    sessions = {}
    barrier = threading.Barrier(2)

    def capture():
        sessions["thread"] = client.session
        barrier.wait()  # hold the session alive until main has captured its own

    t = threading.Thread(target=capture)
    t.start()
    sessions["main"] = client.session
    barrier.wait()
    t.join()

    assert sessions["main"] is not sessions["thread"]


def test_same_thread_reuses_session(client):
    first = client.session
    second = client.session

    assert first is second


def test_get_root_folders_uses_api_key_header(client):
    with patch.object(client.session, "get", return_value=FakeResponse(200, [])) as mock_get:
        client.get_root_folders()

    headers = mock_get.call_args[1]["headers"]
    assert headers["X-Api-Key"] == "test-api-key"


def test_get_recording_id_reads_the_tracks_musicbrainz_recording(client):
    track = {"id": 7, "foreignRecordingId": "0bd8fe74-0000-0000-0000-000000000001"}
    with patch.object(client.session, "get", return_value=FakeResponse(200, track)) as mock_get:
        assert client.get_recording_id(7) == "0bd8fe74-0000-0000-0000-000000000001"
    assert mock_get.call_args[0][0].endswith("/api/v1/track/7")


@pytest.mark.parametrize("response", [FakeResponse(404, {}), FakeResponse(200, {"id": 7})])
def test_get_recording_id_is_none_when_lidarr_cannot_say(client, response):
    with patch.object(client.session, "get", return_value=response):
        assert client.get_recording_id(7) is None
    with patch.object(client.session, "get", side_effect=ConnectionError("down")):
        assert client.get_recording_id(7) is None
