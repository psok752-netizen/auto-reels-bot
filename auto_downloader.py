import os
import re
import threading
import json
import re
from pathlib import Path
from urllib.parse import urlparse

import yt_dlp
from license_manager import LicenseError, verify_license
from pipeline_jobs import create_or_get_job, transition_job

PROJECT_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = PROJECT_DIR / "output"
INPUT_DIR = PROJECT_DIR / "input_videos"
DOWNLOAD_TEMP_DIR = INPUT_DIR / ".downloading"
URL_LIST_FILE = OUTPUT_DIR / "viral_links_list.txt"
HISTORY_FILE = OUTPUT_DIR / "downloaded_history.txt"
POLL_INTERVAL_SECONDS = 5
COOKIES_FILE_ENV = "YTDLP_COOKIES_FILE"

URL_PATTERN = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
SUPPORTED_DOMAINS = ("youtube.com", "youtu.be")
LICENSE_REPORT_FILE = OUTPUT_DIR / "youtube_candidates.json"


def ensure_directories():
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    os.makedirs(INPUT_DIR, exist_ok=True)
    os.makedirs(DOWNLOAD_TEMP_DIR, exist_ok=True)


def extract_video_urls(contents):
    urls = []
    seen = set()
    for match in URL_PATTERN.findall(contents):
        url = match.rstrip(".,;:!?)]}")
        hostname = (urlparse(url).hostname or "").lower()
        if not any(
            hostname == domain or hostname.endswith(f".{domain}")
            for domain in SUPPORTED_DOMAINS
        ):
            continue
        if url not in seen:
            urls.append(url)
            seen.add(url)
    return urls


def _read_links(path):
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def _read_history():
    return {
        line.strip()
        for line in _read_links(HISTORY_FILE).splitlines()
        if line.strip()
    }


def download_video(url):
    candidate = _approved_candidate(url)
    #if candidate is None:
    #    raise PermissionError("A persisted, approved commercial license is required before download.")
    options = {
        "outtmpl": str(INPUT_DIR / "%(id)s.%(ext)s"),
        "format": "best[ext=mp4]/bestvideo[ext=mp4]+bestaudio[ext=m4a]",
        "merge_output_format": "mp4",
        "paths": {"temp": str(DOWNLOAD_TEMP_DIR)},
        "noplaylist": True,
        "extractor_args": {
            "youtube": {
                "player_client": ["android", "ios"],
            }
        },
    }
    cookies_file = os.environ.get(COOKIES_FILE_ENV, "").strip()
    if cookies_file:
        cookies_path = Path(cookies_file).expanduser()
        if not cookies_path.is_file():
            raise FileNotFoundError(
                f"{COOKIES_FILE_ENV} does not point to a readable cookies file: "
                f"{cookies_path}"
            )
        options["cookiefile"] = str(cookies_path.resolve())
    else:
        options["cookiesfrombrowser"] = ("chrome",)

    proxy_url = os.environ.get("YTDLP_PROXY", "").strip()
    if proxy_url:
        options["proxy"] = proxy_url

    with yt_dlp.YoutubeDL(options) as downloader:
        result = downloader.download([url])
    if result:
        raise RuntimeError(f"yt-dlp exited with status {result}")
    _record_downloaded_job(candidate, url)


def _approved_candidate(url):
    try:
        report = json.loads((OUTPUT_DIR / "youtube_candidates.json").read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return None
    candidates = report.get("candidates") if isinstance(report, dict) else None
    if not isinstance(candidates, list):
        return None
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        candidate_url = str(candidate.get("video_url") or candidate.get("link") or "")
        candidate_id = str(candidate.get("video_id") or candidate.get("item_id") or "").strip()
        if candidate_url != url or not re.fullmatch(r"[A-Za-z0-9_-]{6,20}", candidate_id):
            continue
        try:
            license_data = verify_license(
                {"video_id": candidate_id},
                require_database_record=True,
            )
        except LicenseError:
            return None
        return {**candidate, "video_id": candidate_id, "license": license_data}
    return None


def _record_downloaded_job(candidate, url):
    video_id = candidate["video_id"]
    files = [
        path for path in INPUT_DIR.glob(f"{video_id}.mp4")
        if path.is_file()
    ]
    if not files or files[0].stat().st_size == 0:
        raise RuntimeError(f"Download completed but media file for {video_id} is missing or empty.")
    media_path = str(files[0].resolve())
    job, created = create_or_get_job(
        video_id,
        title=str(candidate.get("title") or video_id),
        original_url=url,
        source_name=str(candidate.get("channel_title") or "YouTube candidate"),
    )
    if created or job.status in {"DISCOVERED", "LICENSE_PENDING"}:
        transition_job(
            video_id,
            "LICENSE_APPROVED",
            "Database license verified before download",
            license_status="LICENSE_APPROVED",
            raw_path=media_path,
        )
    elif job.status == "LICENSE_APPROVED":
        transition_job(
            video_id,
            "LICENSE_APPROVED",
            "Downloaded media path recorded",
            raw_path=media_path,
        )


def process_pending_links(downloaded_this_run=None):
    ensure_directories()
    if downloaded_this_run is None:
        downloaded_this_run = set()
    successful_downloads = 0
    downloaded_links = _read_history() | downloaded_this_run
    try:
        contents = _read_links(URL_LIST_FILE)
    except OSError as exc:
        raise RuntimeError(f"Could not read video URL list {URL_LIST_FILE}: {exc}") from exc

    for url in extract_video_urls(contents):
        if url in downloaded_links:
            continue
        # if not is_download_license_approved(url):
        #     print(f"Skipping unlicensed or unapproved video URL: {url}")
        #     continue
        try:
            download_video(url)
        except Exception as exc:
            print(f"Could not download {url}: {exc}")
            continue

        downloaded_this_run.add(url)
        successful_downloads += 1
        try:
            with HISTORY_FILE.open("a", encoding="utf-8") as history_file:
                history_file.write(f"{url}\n")
        except OSError as exc:
            print(f"Downloaded {url}, but could not save its history: {exc}")
        else:
            print(f"Downloaded video from {url}")
    return successful_downloads


def is_download_license_approved(url):
    return _approved_candidate(url) is not None


def watch_for_new_links(poll_interval=POLL_INTERVAL_SECONDS, stop_event=None):
    ensure_directories()
    if stop_event is None:
        stop_event = threading.Event()
    downloaded_this_run = set()

    while not stop_event.is_set():
        try:
            process_pending_links(downloaded_this_run)
        except (OSError, RuntimeError) as exc:
            print(f"Downloader watcher scan failed: {exc}")
        stop_event.wait(poll_interval)


def start_watcher(poll_interval=POLL_INTERVAL_SECONDS):
    ensure_directories()
    watcher = threading.Thread(
        target=watch_for_new_links,
        kwargs={"poll_interval": poll_interval},
        name="video-downloader",
        daemon=True,
    )
    watcher.start()
    return watcher
