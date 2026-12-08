import logging
import os
import re
import threading
import requests
from requests.adapters import HTTPAdapter


# The only Lidarr rejections obeyed: those about the track's own file. The rest judge the album as a
# whole (match distance, missing tracks), which a download of just the missing tracks always fails.
TRACK_FILE_REJECTION = re.compile(r"not an upgrade for existing track|already has a file", re.IGNORECASE)


def _rejection_reasons(candidate):
    return [str(r.get("reason", r)) for r in candidate.get("rejections") or []]


class LidarrClient:
    def __init__(self, config, logger=None):
        self.config = config
        self.logger = logger or logging.getLogger(__name__)
        self._local = threading.local()

    @property
    def session(self):
        """Return a thread-local session so each worker thread has its own connection pool."""
        if not hasattr(self._local, "session"):
            session = requests.Session()
            adapter = HTTPAdapter(pool_connections=4, pool_maxsize=8, pool_block=True)
            session.mount("http://", adapter)
            session.mount("https://", adapter)
            self._local.session = session
        return self._local.session

    def get_artists_page(self, page, page_size=1000):
        endpoint = f"{self.config.lidarr_address}/api/v1/artist"
        params = {
            "apikey": self.config.lidarr_api_key,
            "page": page,
            "pageSize": page_size,
        }
        # This endpoint returns all artists in one shot regardless of pageSize;
        # large libraries need more time than the standard per-request timeout.
        timeout = max(self.config.lidarr_api_timeout, 600)
        return self.session.get(endpoint, params=params, timeout=timeout)

    def get_wanted_albums(self, page, page_size=1000):
        endpoint = f"{self.config.lidarr_address}/api/v1/wanted/missing"
        params = {
            "apikey": self.config.lidarr_api_key,
            "page": page,
            "pageSize": page_size,
        }
        return self.session.get(endpoint, params=params, timeout=self.config.lidarr_api_timeout)

    def get_tracks_for_album(self, album_id):
        endpoint = f"{self.config.lidarr_address}/api/v1/track"
        params = {"apikey": self.config.lidarr_api_key, "albumId": album_id}
        return self.session.get(endpoint, params=params, timeout=self.config.lidarr_api_timeout)

    def _get(self, path):
        return self.session.get(f"{self.config.lidarr_address}/api/v1/{path}",
                                params={"apikey": self.config.lidarr_api_key}, timeout=self.config.lidarr_api_timeout)

    def get_album(self, album_id):
        return self._get(f"album/{int(album_id)}")

    def get_artist(self, artist_id):
        return self._get(f"artist/{int(artist_id)}")

    def get_recording_id(self, track_id):
        """The MusicBrainz recording id Lidarr holds for a track, or None when Lidarr cannot say."""
        endpoint = f"{self.config.lidarr_address}/api/v1/track/{track_id}"
        response = None
        try:
            response = self.session.get(endpoint, params={"apikey": self.config.lidarr_api_key},
                                        timeout=self.config.lidarr_api_timeout)
            if response.status_code != 200:
                return None
            return response.json().get("foreignRecordingId")
        except Exception as e:
            self.logger.warning(f"Could not read the recording id of track {track_id} from Lidarr: {type(e).__name__}")
            return None
        finally:
            if response is not None:
                response.close()

    def get_root_folders(self):
        endpoint = f"{self.config.lidarr_address}/api/v1/rootfolder"
        headers = {"X-Api-Key": self.config.lidarr_api_key}
        response = self.session.get(endpoint, headers=headers, timeout=self.config.lidarr_api_timeout)
        try:
            if response.status_code == 200:
                folders = [folder["path"] for folder in response.json()]
                self.logger.warning(f"Lidarr root folders: {folders}")
                return folders
            self.logger.error(f"Failed to get root folders: HTTP {response.status_code}")
            return []
        finally:
            response.close()

    def trigger_library_scan(self, folders):
        self.logger.warning(f"Triggering Lidarr library scan for folders: {folders}")
        endpoint = f"{self.config.lidarr_address}/api/v1/command"
        headers = {"X-Api-Key": self.config.lidarr_api_key, "Content-Type": "application/json"}
        data = {"name": "RescanFolders", "folders": folders}
        return self.session.post(endpoint, json=data, headers=headers, timeout=self.config.lidarr_api_timeout)

    def scan_import_candidates(self, folder):
        """GET Lidarr's parsed import candidates for a folder (it detects quality + tracks)."""
        endpoint = f"{self.config.lidarr_address}/api/v1/manualimport"
        headers = {"X-Api-Key": self.config.lidarr_api_key}
        params = {"folder": folder, "filterExistingFiles": "false"}
        return self.session.get(endpoint, params=params, headers=headers, timeout=self.config.lidarr_api_timeout)

    @staticmethod
    def _candidate_to_file(candidate):
        """Map a manualimport candidate to a ManualImport command file entry, or None."""
        tracks = candidate.get("tracks") or []
        artist = candidate.get("artist") or {}
        album = candidate.get("album") or {}
        if not tracks or not artist.get("id") or not album.get("id"):
            return None
        return {
            "path": candidate.get("path"),
            "artistId": artist["id"],
            "albumId": album["id"],
            "albumReleaseId": candidate.get("albumReleaseId"),
            "quality": candidate.get("quality"),
            "trackIds": [t["id"] for t in tracks],
            "disableReleaseSwitching": False,
            "indexerFlags": 0,
            "additionalFile": False,
            "replaceExistingFiles": False,
        }

    def import_candidates(self, candidates, import_mode="move"):
        """POST a ManualImport command for scanned candidates. Returns (response, file_count).

        This is the flow Lidarr's own UI uses: the candidate carries the detected
        quality and matched track ids, which a hand-built payload lacks (and which
        caused imports to be accepted but silently import nothing).
        """
        files = [f for f in (self._candidate_to_file(c) for c in candidates) if f]
        if not files:
            return None, 0
        endpoint = f"{self.config.lidarr_address}/api/v1/command"
        headers = {"X-Api-Key": self.config.lidarr_api_key, "Content-Type": "application/json"}
        data = {"name": "ManualImport", "importMode": import_mode, "files": files}
        return self.session.post(endpoint, json=data, headers=headers, timeout=self.config.lidarr_api_timeout), len(files)

    def track_file_states(self, album_id):
        """{track id: has a file} for an album as Lidarr holds it now, or None when Lidarr cannot say."""
        response = None
        try:
            response = self.get_tracks_for_album(album_id)
            if response.status_code != 200:
                self.logger.error(f"Could not read the tracks of album {album_id}: HTTP {response.status_code}")
                return None
            return {t["id"]: bool(t.get("hasFile") or t.get("trackFileId")) for t in response.json()}
        except Exception as e:
            # The type only: a requests error message carries the URL, which holds the API key.
            self.logger.error(f"Could not read the tracks of album {album_id}: {type(e).__name__}")
            return None
        finally:
            if response is not None:
                response.close()

    @classmethod
    def _skip_reason(cls, candidate, album_id, downloaded, states):
        """Why a candidate must not be imported, or None when it is safe to.

        A ManualImport replaces whatever file a track already has, whatever its quality, so
        only a file mapped to exactly the track it was downloaded for, with that track still
        empty, may be posted.
        """
        name = os.path.basename(candidate.get("path") or "")
        if name not in downloaded:
            return "it is not among the files downloaded for this import"
        expected = downloaded[name]
        if expected is None:
            return "its name belongs to more than one track, or to a track without an id"
        objections = [r for r in _rejection_reasons(candidate) if TRACK_FILE_REJECTION.search(r)]
        if objections:
            return "Lidarr rejects it: " + "; ".join(objections)
        if cls._candidate_to_file(candidate) is None:
            return "Lidarr could not match it to a track"
        if candidate["album"]["id"] != album_id:
            return f'Lidarr maps it to album {candidate["album"]["id"]}, not {album_id}'
        mapped = [t["id"] for t in candidate["tracks"]]
        if mapped != [expected]:
            return f"Lidarr maps it to track(s) {mapped} but it was downloaded for track {expected}"
        if expected not in states:
            return f"track {expected} is no longer in the album's current release"
        if states[expected]:
            return f"track {expected} already has a file"
        return None

    def import_album(self, req_album, downloaded):
        """Import downloaded files into the library via Lidarr's manual import.

        Scans the album's folder (staging when lidarr_download_path is set, else the
        in-place library folder), then posts a ManualImport 'move' command using
        Lidarr's own parsed candidates. downloaded maps each file name to the id of the
        track it was downloaded for. Only those files are considered, and each is imported
        only if it passes _skip_reason against the track list read just before the post;
        the others are logged and left where they are.
        """
        if self.config.lidarr_download_path:
            artist_str = os.path.basename(req_album["artist_path"].rstrip("/"))
            folder = os.path.join(self.config.lidarr_download_path, artist_str, req_album["album_folder"])
        else:
            folder = req_album["album_full_path"]
        scan = None
        response = None
        try:
            scan = self.scan_import_candidates(folder)
            if scan.status_code != 200:
                self.logger.error(f"Import scan failed ({scan.status_code}) for {folder}")
                return
            candidates = scan.json()
            if not candidates:
                self.logger.warning(f"No importable files found in {folder}")
                return
            album_id = req_album.get("album_id")
            states = None if album_id is None else self.track_file_states(album_id)
            if states is None:
                self.logger.warning(f"Not importing from {folder}: cannot check which tracks already have files")
                return
            safe = []
            for candidate in candidates:
                reason = self._skip_reason(candidate, album_id, downloaded, states)
                if reason is None:
                    safe.append(candidate)
                    ignored = _rejection_reasons(candidate)
                    if ignored:
                        self.logger.debug(f'Importing {candidate.get("path")} despite: {"; ".join(ignored)}')
                else:
                    self.logger.warning(f'Not importing {candidate.get("path")}: {reason}')
            response, count = self.import_candidates(safe, import_mode="move")
            if count == 0:
                self.logger.warning(f"No importable files found in {folder}")
            elif response.status_code in (200, 201):
                self.logger.warning(
                    f'Import queued for {count} file(s): {req_album["artist"]} - {req_album["album_name"]}'
                )
            else:
                self.logger.error(f"Import command failed ({response.status_code}): {response.text}")
        except Exception as e:
            self.logger.error(f"Error importing album via Lidarr: {e}")
        finally:
            if response is not None:
                response.close()
            if scan is not None:
                scan.close()

    def rescan_library(self):
        """Ask Lidarr to rescan every root folder so it picks up newly written files."""
        response = None
        try:
            root_folders = self.get_root_folders()
            if not root_folders:
                self.logger.warning("No Lidarr root folders found")
                return
            response = self.trigger_library_scan(root_folders)
            if response.status_code != 201:
                self.logger.warning("Failed to start lidarr library scan")
            else:
                self.logger.warning("Lidarr library scan started")
        except Exception as e:
            self.logger.error(f"Lidarr library scan failed: {e}")
        finally:
            if response is not None:
                response.close()
