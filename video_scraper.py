import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

CONFIG_FILE = "keywords_config.json"
INPUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "input_videos")
TEMP_DIR = os.path.join(tempfile.gettempdir(), "reels_pipeline")
os.makedirs(INPUT_DIR, exist_ok=True)
os.makedirs(TEMP_DIR, exist_ok=True)


def load_config():
    if not os.path.exists(CONFIG_FILE):
        return {
            "keywords": [
                {"term": "AI故事", "weight": 1.0},
                {"term": "AI短剧", "weight": 1.0},
                {"term": "AI恐怖故事", "weight": 1.0},
                {"term": "AI动画故事", "weight": 1.0},
                {"term": "AI悬疑故事", "weight": 1.0},
                {"term": "末日生存 AI", "weight": 1.0},
            ],
            "downloaded_ids": [],
            "published_videos": [],
        }
    with open(CONFIG_FILE, "r", encoding="utf-8") as config_file:
        return json.load(config_file)


def save_config(data):
    with open(CONFIG_FILE, "w", encoding="utf-8") as config_file:
        json.dump(data, config_file, ensure_ascii=False, indent=2)


def _file_id(file_path):
    from database import VideoJob, get_session, init_database

    resolved_path = str(Path(file_path).resolve())
    init_database()
    with get_session() as session:
        job = session.query(VideoJob).filter_by(raw_path=resolved_path).order_by(
            VideoJob.id.desc(),
        ).first()
        if job is not None:
            return job.external_id

    digest = hashlib.sha256()
    with open(file_path, "rb") as media_file:
        for chunk in iter(lambda: media_file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()[:16]


def _get_video_duration(file_path, ffprobe_path):
    result = subprocess.run(
        [
            ffprobe_path,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            file_path,
        ],
        capture_output=True,
        check=True,
        text=True,
        timeout=30,
    )
    try:
        return float(result.stdout.strip())
    except ValueError as exc:
        raise ValueError(f"ffprobe returned an invalid duration for {os.path.basename(file_path)}") from exc


def fetch_authorized_video(min_dur=15, max_dur=65):
    os.makedirs(INPUT_DIR, exist_ok=True)
    os.makedirs(TEMP_DIR, exist_ok=True)

    video_files = sorted(
        (
            path for path in Path(INPUT_DIR).iterdir()
            if path.is_file() and path.suffix.lower() == ".mp4"
        ),
        key=lambda path: path.name.lower(),
    )
    if not video_files:
        return None, f"Add authorized MP4 files to {INPUT_DIR}"

    ffprobe_path = shutil.which("ffprobe")
    if not ffprobe_path:
        raise RuntimeError("ffprobe is required; install FFmpeg before running the pipeline.")

    downloaded_ids = set(load_config().get("downloaded_ids", []))
    for source_path in video_files:
        video_id = _file_id(source_path)
        if video_id in downloaded_ids:
            continue
        from database import VideoJob, get_session

        with get_session() as session:
            job = session.query(VideoJob).filter_by(external_id=video_id).one_or_none()
            job_status = job.status if job is not None else None
        if job_status not in {None, "DISCOVERED", "LICENSE_PENDING", "LICENSE_APPROVED"}:
            continue
        if job_status == "LICENSE_PENDING":
            from license_manager import LicenseError, verify_license

            try:
                verify_license(
                    {"video_id": video_id},
                    require_database_record=True,
                )
            except LicenseError:
                continue

        try:
            duration = _get_video_duration(str(source_path), ffprobe_path)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            print(f"[Skip {source_path.name}] Could not read video duration: {exc}")
            continue

        if not min_dur <= duration <= max_dur:
            print(
                f"[Skip {source_path.name}] duration {duration:.1f}s "
                f"outside {min_dur}-{max_dur}s"
            )
            continue

        output_path = os.path.join(TEMP_DIR, f"raw_{video_id}.mp4")
        shutil.copy2(source_path, output_path)
        if os.path.getsize(output_path) == 0:
            raise RuntimeError(f"Copied source video is empty: {source_path.name}")

        return {
            "video_id": video_id,
            "title": source_path.stem,
            "file_path": output_path,
            "keyword": "authorized input",
        }, "authorized input"

    return None, "No unprocessed MP4 in input_videos is within the allowed duration."


def has_authorized_video(min_dur=15, max_dur=65):
    from database import VideoJob, get_session
    from license_manager import LicenseError, verify_license

    os.makedirs(INPUT_DIR, exist_ok=True)
    video_files = sorted(
        (
            path for path in Path(INPUT_DIR).iterdir()
            if path.is_file() and path.suffix.lower() == ".mp4"
        ),
        key=lambda path: path.name.lower(),
    )
    downloaded_ids = set(load_config().get("downloaded_ids", []))
    ffprobe_path = shutil.which("ffprobe")
    if not ffprobe_path:
        raise RuntimeError("ffprobe is required; install FFmpeg before running the pipeline.")

    for source_path in video_files:
        video_id = _file_id(source_path)
        if video_id in downloaded_ids:
            continue
        with get_session() as session:
            job = session.query(VideoJob).filter_by(external_id=video_id).one_or_none()
            if job is not None and job.status not in {
                "DISCOVERED",
                "LICENSE_PENDING",
                "LICENSE_APPROVED",
            }:
                continue
        try:
            duration = _get_video_duration(str(source_path), ffprobe_path)
        except (OSError, ValueError, subprocess.SubprocessError):
            continue
        if not min_dur <= duration <= max_dur:
            continue
        try:
            verify_license(
                {"video_id": video_id},
                require_database_record=True,
            )
        except LicenseError:
            continue
        return True
    return False
