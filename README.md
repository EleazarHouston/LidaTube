![Build Status](https://github.com/EleazarHouston/LidaTube/actions/workflows/main.yml/badge.svg)



<img src=src/static/lidatube.png>

LidaTube is a tool for finding and fetching missing Lidarr albums via yt-dlp.

It reads Lidarr's wanted/missing list, finds each missing track on YouTube Music (falling back to YouTube), downloads the audio with yt-dlp and tags it with Lidarr's metadata. Its matcher deliberately prefers returning no match over automatically downloading an uncertain candidate, and it records why every track did or did not match, so misses can be reviewed and corrected from the web UI.

This repository is a fork of [TheWicklowWolf/LidaTube](https://github.com/TheWicklowWolf/LidaTube) focused on cleanup, bug fixes and match accuracy. Upstream project credit remains with TheWicklowWolf. Compared with upstream, this fork adds:

* a stricter matcher (live, version and duration gates) with a per-track decision record,
* a persisted download queue that survives restarts and can be stopped, resumed or reset,
* History and Override panels for reviewing results and forcing a YouTube URL for a track,
* optional staging downloads that Lidarr imports into the library,
* back-off and retry when the network drops or YouTube soft-blocks searches,
* offline tools for finding bad matches already in a library.


## Run using docker-compose

```yaml
services:
  lidatube:
    image: ghcr.io/eleazarhouston/lidatube:latest
    container_name: lidatube
    volumes:
      - /path/to/config:/lidatube/config
      - /data/media/lidatube:/lidatube/downloads
      - /etc/localtime:/etc/localtime:ro
    ports:
      - 5000:5000
    restart: unless-stopped
```

Open `http://<host>:5000`, enter the Lidarr address and API key in the settings (gear icon), then refresh the Lidarr list and select albums to download.

> **Before you point `/lidatube/downloads` at your music library, read [Where downloads go](#where-downloads-go).** By default LidaTube writes straight into whatever folder is mounted there.

Images are published to GHCR for `linux/amd64` and `linux/arm64`: `latest` tracks the main branch and each release is also tagged with its version number (for example `0.0.29`).


## Where downloads go

LidaTube always writes to `/lidatube/downloads/<artist folder>/<Album Title> (<Year>)/`, where `<artist folder>` is the last part of the artist's path in Lidarr. Each file is named `<artist folder> - <album> - <NN> - <YouTube title>.<codec>` and is tagged (title, artist, album artist, album, track number, year, genre) from Lidarr's metadata. A file that already exists is skipped, never overwritten.

There are two ways to use that folder.

**In place (the default).** Mount your Lidarr music root folder at `/lidatube/downloads`. Files land directly in the artist and album folders, which assumes Lidarr's default album folder format `{Album Title} ({Release Year})`. With `library_scan_on_completion` (on by default), Lidarr rescans its root folders when a download session completes. This is simple, but any wrong match goes straight into your library.

**Staging (recommended).** Mount a separate downloads folder at `/lidatube/downloads`, make the same folder visible to Lidarr, and set:

* `lidarr_download_path` to the path at which **Lidarr** sees that folder,
* `attempt_lidarr_import` to `True`.

After each album, LidaTube asks Lidarr to scan `<lidarr_download_path>/<artist folder>/<album folder>` and import what it recognises (a ManualImport "move", the same flow Lidarr's own UI uses). Because a ManualImport replaces whatever file a track already has, LidaTube imports a file only if Lidarr maps it to the track it was downloaded for and that track still has no file (Lidarr's rejections about the album as a whole, such as missing tracks or match distance, are ignored); other files are logged and left in staging. A queued album's track list is also checked against Lidarr again before it is searched, so tracks that have gained files since are not downloaded. Lidarr then moves the files into the library and applies your naming scheme. For example, if Lidarr mounts `/data/downloads` as `/downloads`:

```yaml
services:
  lidatube:
    image: ghcr.io/eleazarhouston/lidatube:latest
    container_name: lidatube
    environment:
      - lidarr_download_path=/downloads/lidatube
      - attempt_lidarr_import=True
    volumes:
      - /path/to/config:/lidatube/config
      - /data/downloads/lidatube:/lidatube/downloads
      - /etc/localtime:/etc/localtime:ro
    ports:
      - 5000:5000
    restart: unless-stopped
```

Without `attempt_lidarr_import`, staged files stay in the downloads folder until you import them yourself.


## Configuration via environment variables

Certain values can be set via environment variables:

* __PUID__: The user ID to run the app with. Defaults to `1000`.
* __PGID__: The group ID to run the app with. Defaults to `1000`.
* __lidarr_address__: The URL for Lidarr. Defaults to `http://192.168.1.2:8686`.
* __lidarr_api_key__: The API key for Lidarr. Defaults to ``.
* __lidarr_api_timeout__: Timeout in seconds for Lidarr API calls. Defaults to `120`.
* __lidarr_download_path__: Where Lidarr sees LidaTube's downloads folder; setting it turns on staging (see [Where downloads go](#where-downloads-go)). Defaults to `` (download in place).
* __attempt_lidarr_import__: After each album, ask Lidarr to import its downloaded files. Defaults to `False`.
* __library_scan_on_completion__: Ask Lidarr to rescan its root folders when a download session completes. Defaults to `True`.
* __thread_limit__: Number of albums downloaded in parallel. YouTube Music searches are capped at 2 at a time either way. Defaults to `1`.
* __lidarr_scan_thread_limit__: Max worker threads used during the Lidarr refresh (fetching missing tracks per album). Defaults to `16`.
* __batch_size__: How many recent albums the download queue view shows. Albums are taken from the persisted queue one at a time as download slots free up, so one long album never holds the others back. Defaults to `200`.
* __auto_resume__: Resume an interrupted persisted queue when LidaTube starts. Defaults to `True`.
* __download_attempts_per_album__: Tries an album gets before its failed tracks mark it as an error (see [Failed downloads](#failed-downloads)). Defaults to `3`.
* __download_failure_threshold__: Downloads failing in a row before the queue pauses; `0` never pauses. Defaults to `10`.
* __sleep_interval__: Seconds to wait after each downloaded track. Defaults to `0`.
* __sync_schedule__: Hours at which to start a sync (comma-separated, 24-hour). Defaults to ``.
* __minimum_match_ratio__: Minimum match score (0–100) a candidate needs to be accepted. Defaults to `90`.
* __duration_tolerance_seconds__: How far a candidate's length may differ from Lidarr's track length. Defaults to `8`.
* __extended_duration_tolerance_seconds__: Wider second-pass window, used only in narrow cases (see [How matching works](#how-matching-works)). Defaults to `30`.
* __fallback_to_top_result__: Use the top search result when nothing passes the matcher. This bypasses every accuracy check below. Defaults to `False`.
* __secondary_search__: How the last-resort YouTube search runs, `YTS` (youtube-search-python, falling back to a yt-dlp search if it fails) or `YTDLP`. Defaults to `YTS`.
* __preferred_codec__: Audio codec to extract. Tags are written for `mp3` and `flac`. Defaults to `mp3`.
* __acoustid_api_key__: An [AcoustID](https://acoustid.org/new-application) application key. Setting it turns on audio verification (see [Audio verification](#audio-verification)). It can also be entered in the settings, which never show it again. Defaults to ``.
* __audio_verification__: Check each download with AcoustID before Lidarr imports it, when a key is set. Defaults to `True`.
* __verification_attempts_per_track__: Downloads tried per track when AcoustID rejects them. Defaults to `3`.
* __verification_retry_minutes__: How often a file held while AcoustID or MusicBrainz was unreachable is checked again. Defaults to `30`.
* __gluetun_control_url__: Gluetun's control server as LidaTube sees it, normally `http://127.0.0.1:8000` when LidaTube shares Gluetun's network. Setting it turns on [VPN rotation](#vpn-rotation-on-youtube-blocks). Defaults to `` (off).
* __gluetun_api_key__: The API key of the Gluetun control-server role LidaTube uses. Defaults to ``.
* __vpn_rotation_after_backoffs__: Back-off pauses tried before rotating. A block that outlasts this many consecutive pauses moves to a new exit; `0` rotates at the first block. Defaults to `2` (the 60 s and 5 minute pauses).
* __vpn_rotation_min_minutes__: Minimum minutes between rotations; blocks in between pause searching as before. Defaults to `15`.
* __ULIMIT_NOFILE__: Startup target for open file descriptors (set in `init.sh` via `ulimit -n`). Thread limits are lowered automatically if the limit is too small for them. Defaults to `8192`.

Settings are saved to `config/settings_config.json`. On startup, environment variables take priority over that file, which takes priority over the defaults. The Lidarr address and API key, sleep interval, sync schedule and minimum match ratio can also be changed in the web UI. A UI change to a setting that is also set by an environment variable lasts only until the next restart.


## Sync Schedule

Use a comma-separated list of hours to start sync (e.g. `2, 20` will initiate a sync at 2 AM and 8 PM).
> Note: There is a deadband of up to 10 minutes from the scheduled start time.

A scheduled sync refreshes the wanted list from Lidarr and queues every wanted album for download. Each album starts downloading as soon as its tracks have been scanned, without waiting for the whole refresh.


## Cookies (optional)
To utilize a cookies file with yt-dlp, follow these steps:

* Generate Cookies File: Open your web browser and use a suitable extension (e.g. cookies.txt for Firefox) to extract cookies for a user on YT.

* Save Cookies File: Upload it from the settings dialog, or save it as `cookies.txt` in the config folder.


## How matching works

For each album, LidaTube searches in stages and stops once every missing track has a link:

1. **Manual override.** A YouTube URL you forced for a track (see [Reviewing results](#reviewing-results)) is used as-is.
2. **Whole album on YouTube Music**, only when every track of the album is missing. The album must score at least `minimum_match_ratio`; its tracks are then paired with the missing tracks by title and length.
3. **Each remaining track on YouTube Music** (top 5 song results).
4. **A wider YouTube Music search** (top 20), then a plain **YouTube search** (see `secondary_search`).

Every candidate has to pass these checks:

* **Not rejected for this track.** A video on the track's rejected list (see [Reviewing results](#reviewing-results)) is never picked, at any stage or as a top-result fallback.
* **Length** within `duration_tolerance_seconds` of Lidarr's track length. A missing length on either side is not a rejection.
* **Live gate.** A live recording is never accepted for a studio track. When the request is live (the title or album name says so, or Lidarr marks the album as Live), live recordings are preferred.
* **Version gate.** Karaoke, instrumentals, covers, tributes, a cappella, sped-up, slowed, nightcore and 8D uploads are rejected, as are remixes and named versions (e.g. "Solo Version") that the requested title doesn't have. A track that *is* an instrumental or a remix still matches its own version.
* **Score.** Artist credit and title similarity must reach `minimum_match_ratio`. Other non-original recordings (acoustic, demo, orchestral, re-recorded and so on) are ranked below the original but can still be accepted.

If nothing passes, a second pass allows a length difference of up to `extended_duration_tolerance_seconds` (and at most 15% of the track), but only for the same title by the named artist with no edit, version or demo qualifiers. The second pass is skipped for live requests and classical works (a Classical album or artist genre, or titles with opus/BWV/K. numbers or key signatures), where a different length usually means a different performance.

Temporary failures are retried rather than recorded as misses. Network errors are retried after 5, 10, 20 and 40 seconds. When YouTube soft-blocks searches, LidaTube backs off for 1, 5, 15 and then 30 minutes, pausing searches meanwhile. If the failure outlasts the schedule, the tracks are recorded as `error` rather than `no_match`. Downloads back off on rate limits (1, 3 and 10 minutes) and pause for a minute after five unavailable videos in a row.


## Audio verification

A YouTube upload can carry the right title and the wrong song, so with an AcoustID key set, every download is checked before Lidarr sees it, and so is a file already waiting at the track's path from an earlier run. Only files checked in that run are handed to Lidarr's import; anything else left in the album folder stays out. LidaTube fingerprints the file with Chromaprint's `fpcalc` (installed in the Docker image) and asks [AcoustID](https://acoustid.org) which recordings it matches:

* **Kept as verified** when one of those recordings is the one Lidarr expects (by MusicBrainz id, including merged ids), has the same title once formatting is set aside (`Theme From "Jaws"` and `Jaws Theme` are the same title) with the requested artist credited, or shares a MusicBrainz work with it. Matching the artist is never enough on its own.
* **Kept as unconfirmed** when the only evidence is a matching title (`title_only`, common for soundtracks, which AcoustID credits to the performers and Lidarr to the composer) or a merely similar one (`weak`, such as "Love Me" for "Love Me Tender", which also rises on the Override list).
* **Rejected** when none matches and AcoustID's evidence is strong, or when every title it heard shares no word with the request. The file is deleted, the video is added to the track's [rejected videos](#reviewing-results), and the track is searched again, up to `verification_attempts_per_track` downloads.
* **Checked for the right take.** When every recording AcoustID matched is a live take and the request is a studio track (judged from the title, the album name and Lidarr's Live type), the file is rejected like a wrong song. When every one is a variant the request did not name, such as an instrumental, remix, karaoke, clean, acoustic or demo version, the file is kept but marked as a variant for review. One plain-titled match is enough to clear it, since AcoustID often lists a remix alongside its original.
* **Kept but marked suspicious** when AcoustID cannot identify the file, or names a related title on thin evidence. These tracks rise to the top of the Override list.
* **Discarded as truncated** when the file is far shorter than Lidarr's track length (under three quarters of it, and over 20 seconds short). The download is retried within `verification_attempts_per_track`, and the video is not rejected.
* **Held** when AcoustID or MusicBrainz cannot be reached. The file moves to `config/pending_verification/`, out of Lidarr's reach, and is checked again every `verification_retry_minutes` until it can be kept (and imported) or rejected. Unverified files are never imported.

The rules were tuned on real AcoustID lookups of 17 known-wrong library files and 415 correct or formatting-only cases. They reject 16 of the 17 wrong songs and none of the 389 correct control files. Two classical pieces known by other names in MusicBrainz (Pachelbel's "Kanon" and Khachaturian's "Gayne Ballet") are wrongly rejected, so a forced override is the way to keep such a file.

AcoustID is asked at most 3 times a second and MusicBrainz at most once a second, as each service requests. A MusicBrainz lookup is only needed when ids and titles disagree.

## VPN rotation on YouTube blocks

YouTube Music throttles a VPN exit that searches heavily, answering with a block page instead of results. By default every searcher then pauses on one shared cooldown (60 s, growing to 30 minutes). When LidaTube runs inside [Gluetun](https://github.com/qdm12/gluetun)'s network and `gluetun_control_url` is set, a block that outlasts `vpn_rotation_after_backoffs` consecutive pauses makes Gluetun reconnect to another server instead, and searching resumes on the new exit as soon as its public IP changes. A clean search or a rotation starts the count again. Rotations are at least `vpn_rotation_min_minutes` apart, so a block that follows LidaTube everywhere falls back to the pause rather than cycling through servers. Downloads in flight retry through the brief reconnect.

Gluetun's control server must give LidaTube a role for the three routes it uses, in Gluetun's auth config file (`HTTP_CONTROL_SERVER_AUTH_CONFIG_FILEPATH`, by default `/gluetun/auth/config.toml`):

```toml
[[roles]]
name = "lidatube"
routes = ["GET /v1/vpn/status", "PUT /v1/vpn/status", "GET /v1/publicip/ip"]
auth = "apikey"
apikey = "a long random key, also set as gluetun_api_key"
```

## Reviewing results

Every search outcome is stored in `config/lidatube.db`: the link chosen, which stage found it, and a heuristic suspicion score. For misses, every candidate is stored with the reason it was rejected. In the web UI:

* **History** lists download sessions. Open one to see each track's outcome and suspicion score, and click a `no_match` track to see the candidates YouTube returned and why each was rejected.
* **Override** lists tracks worth a second look, sorted by suspicion score, and lets you force a YouTube URL for a track. The override is used the next time the album is searched.
* **Rejected videos** lists videos that must never be picked for a track again, typically an upload whose title is right but whose audio is another song. Reject one by Lidarr track id and video URL, or un-reject it to let searches consider it again. A forced override still wins over a rejection.

To reject many videos at once, pass a JSONL file of `{"track_id": <Lidarr track id>, "video_id": <id or URL>, "reason": "..."}` lines to the running app:

```
python3 src/reject_videos.py rejects.jsonl --source audit
```

It posts to `/api/rejected_videos/import`. Re-running a file is safe: videos already rejected keep their first reason, and bad lines are reported by line number.

Suspicion scores are for triage. A high score does not prove that a file is wrong.


## Failed downloads

A track counts as matched only while its download has not failed. When a download or search fails, the track's result becomes `error`, and the album goes to the back of the queue holding just the tracks still wanted. After `download_attempts_per_album` tries the album is marked as an error instead of done. A video that can never be downloaded (private, removed, or blocked from playing outside YouTube) is added to the track's rejected videos, so the retry looks for another.

When `download_failure_threshold` downloads fail in a row with no success between them, something other than one video is wrong, such as an outdated yt-dlp, the network or the disk. The queue then pauses for 1 minute, probes with a single album, and waits longer after each failed probe, up to an hour. Albums use up no attempts while this lasts. Failures that belong to one video (age limits, regional blocks, unavailable videos) do not count. `/api/queue/status` reports `downloads_failing` and `pause_seconds`, and **Stop** followed by **Resume** retries at once.

## Queueing albums again

`requeue_albums.py` puts albums back on the download queue, for example after downloads were lost. Give it a file of Lidarr album ids, or JSONL lines of `{"album": <album id>, "tid": <track id>, "cat": <category>}`, from which it takes only the `no trace` category unless told otherwise (`--cat`, `--any-cat`):

```
python3 src/requeue_albums.py lost.jsonl --dry-run
python3 src/requeue_albums.py lost.jsonl --album 41749
python3 src/requeue_albums.py lost.jsonl
```

Listed tracks are downloaded only while Lidarr still lacks a file for them (`--all-missing` wants every missing track of each album). Albums join the running session, or else the stopped one, behind what is already pending unless `--front` is given. Nothing is started: press **Resume** or `POST /api/session/resume`. Running it again does not queue an album twice. It posts to `/api/queue/requeue`, which takes up to 500 albums per request.

## Download queue recovery

Download selections are stored in `config/lidatube.db` and processed in bounded batches. If the worker restarts mid-session, the unfinished session resumes automatically unless `auto_resume` is disabled. **Stop** halts the run and keeps pending albums for **Resume**. A stopped session stays stopped across restarts until you resume it. **Reset** deletes the persisted queue for that session and clears its progress.

LidaTube currently supports a single application process. The shipped Gunicorn configuration intentionally uses one worker; running multiple workers against the SQLite queue database is unsupported.


## Security

LidaTube has no login. Anyone who can reach port 5000 can change its settings, start or stop downloads and upload a cookies file. The settings dialog never shows the saved Lidarr API key (leave the field blank to keep it), but anyone who can change the Lidarr address can point LidaTube, and its key, at another server. Run it only on a trusted network, or put it behind a reverse proxy that requires authentication.


## Library audit tools

Two command-line tools look for bad matches that are already in a library. Both read Lidarr's expected track lengths through its API and cache them in `--cache-file`, so a rerun is cheap:

* `audit_library.py` compares each file's actual length with Lidarr's and lists files outside `--tolerance` seconds, largest difference first. With `--output`, it writes every checked file to a CSV and resumes from it if interrupted. With `--delete-confirmed`, it offers (interactively) to delete files at least `--delete-threshold` seconds off.
* `library_suspicion.py` gives every file a 0–100 suspicion score from the length difference, the YouTube upload details yt-dlp embedded in the file (an official "Provided to YouTube by …" upload lowers the score) and version words such as karaoke or instrumental, and writes a CSV sorted worst-first.

Run them inside the container, writing results to the config volume:

```bash
docker exec -it lidatube python /lidatube/src/library_suspicion.py \
    --lidarr-url http://192.168.1.2:8686 --api-key YOUR_KEY \
    --download-folder /lidatube/downloads \
    --cache-file /lidatube/config/audit_cache.json \
    --output /lidatube/config/suspicion.csv
```

Run either tool with `--help` for all options. Neither changes files unless you use `--delete-confirmed` and confirm each deletion.


## Development

### Running tests

```bash
python -m pip install -r requirements-dev.txt
python -m pytest
```

The tests need no network access, Lidarr or YouTube.

### Running locally

```bash
cd src
RELEASE_VERSION=dev python LidaTube.py
```

This serves the UI on port 5000 and creates `config/` and `downloads/` in the working directory. In the container, Gunicorn serves `src.LidaTube:app` with the single gevent-websocket worker from `gunicorn_config.py`.

### Staying current

A scheduled workflow (`autoupdate-yt-dlp.yml`) pins the newest yt-dlp and builds an image when it changes. It also merges TheWicklowWolf/LidaTube's own yt-dlp bumps without changing any file, so the fork does not fall behind. Any other upstream change fails the run, to be reviewed and merged by hand.

### Project layout

| Module | Responsibility |
|---|---|
| `LidaTube.py` | Entry point: creates the Flask/Socket.IO app, the `DataHandler` and the routes. |
| `web.py` | HTTP API routes and Socket.IO event handlers. |
| `data_handler.py` | Composition root: builds and wires the components, and serves settings and connection events. |
| `lidarr_scan.py` | `LidarrScanner`: fetches wanted albums and their missing tracks, tracks scan state, keeps the scan cache. |
| `download_queue.py` | `DownloadQueue`: persisted download sessions, batches, stop/resume/reset, and each album's download, tagging and import. |
| `link_search.py` | `LinkSearcher`: the search stages, retries and recorded outcomes. |
| `_matcher.py` | Candidate scoring and the live, version and duration gates. |
| `scheduler.py` | `SyncScheduler`: starts scheduled syncs. |
| `downloader.py` | yt-dlp download with rate-limit back-off. |
| `lidarr_client.py` | Lidarr API calls, including album import and library rescan. |
| `store.py` | SQLite persistence: sessions, the queue, track results and their verification, candidate evaluations, overrides, rejected videos and held downloads. |
| `config.py` | Settings from environment variables, the settings file and defaults. |
| `fd_governor.py` | Keeps worker pools within the open-file limit and backs off when it is nearly used up. |
| `_backoff.py`, `_general.py` | Shared retry policy; naming, tagging and error-classification helpers. |
| `audit_library.py`, `library_suspicion.py` | The offline library audit tools. |
| `reject_videos.py` | Bulk-rejects videos per track through the running app's API. |
| `requeue_albums.py` | Puts chosen albums back on the download queue through the running app's API. |
| `download_health.py` | Notices when downloads fail across the board, so the queue pauses. |
| `vpn_rotator.py` | Moves to a new VPN exit through Gluetun's control server when YouTube blocks searches. |
| `audio_verify.py`, `verification_gate.py` | Audio verification: fingerprinting, AcoustID and MusicBrainz lookups, the verdict, and holding or rejecting downloads. |

---

<img src=src/static/light.png>


<img src=src/static/dark.png>


https://github.com/EleazarHouston/LidaTube/pkgs/container/lidatube
