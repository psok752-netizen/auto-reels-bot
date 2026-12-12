import os
import sys
import time
import threading
import traceback
import shutil
import json
from datetime import datetime, timezone
from pathlib import Path
import requests
from gradio_client import Client, handle_file
from groq import Groq

from auto_downloader import process_pending_links, start_watcher
from youtube_discovery import (
    YOUTUBE_SEARCH_QUERIES,
    fetch_youtube_candidates,
    rank_candidates_with_ai,
    save_processed_video_ids,
)
from video_scraper import fetch_authorized_video, load_config, save_config
from analytics_loop import run_daily_analytics
from license_manager import LicenseError, persist_license, verify_license
from translation import TranslationUnavailable, generate_khmer_caption as generate_khmer_caption_service
from translation import translate_video
from facebook_publisher import FacebookPublishError, publish_reel
from video_processor import process_vertical_video
from database import PublishedVideo, init_database, get_session
from pipeline_jobs import create_or_get_job, transition_job

GRAPH_API_VERSION = "v21.0"
AUTO_INTERVAL_SECONDS = 24 * 60 * 60

def translate_via_hf_space(local_video_path):
    hf_token = os.getenv("HF_TOKEN")
    space_id = os.getenv("TRANSLATE_SPACE_ID", "phalkh/Translate-Pro")
    print(f"Connecting to {space_id} via /one_click_full_process...")
    client = Client(space_id, token=hf_token)
    result = client.predict(
        video_path=handle_file(local_video_path),
        voice_choice="សម្លេងប្រុស (Piseth)",
        base_speed=0,
        emotion="អូតូ (ចាប់អារម្មណ៍ពីអត្ថបទ)",
        orig_vol=10,
        burn_subtitles=True,
        api_name="/one_click_full_process",
    )
    if not isinstance(result, (list, tuple)) or len(result) < 2:
        raise RuntimeError("Translation Space returned an unexpected response")
    video_output = result[1]
    if isinstance(video_output, dict):
        return (
            video_output.get("path")
            or video_output.get("value")
            or video_output.get("video")
        )
    return video_output

def generate_khmer_caption(original_title):
    return generate_khmer_caption_service(original_title)

def publish_to_facebook_reels(video_path, caption):
    video_id, facebook_url = publish_reel(video_path, caption)
    return video_id


def _find_youtube_candidate(video_id):
    report_path = Path(__file__).resolve().parent / "output" / "youtube_candidates.json"
    if not report_path.exists():
        return None
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Could not read YouTube candidate report {report_path}: {exc}") from exc
    candidates = report.get("candidates") if isinstance(report, dict) else None
    if not isinstance(candidates, list):
        raise RuntimeError(f"YouTube candidate report has an invalid format: {report_path}")
    return next(
        (
            candidate
            for candidate in candidates
            if isinstance(candidate, dict)
            and candidate.get("video_id") == video_id
        ),
        None,
    )


def execute_pipeline():
    raw_path, dubbed_path = None, None
    active_job_id = None
    try:
        init_database()
        missing = [
            name for name in (
                "GROQ_API_KEY",
                "PAGE_ID",
                "PAGE_ACCESS_TOKEN",
            )
            if not os.getenv(name)
        ]
        if missing:
            raise RuntimeError(f"Missing required GitHub secrets: {', '.join(missing)}")

        print("Starting automated Reels pipeline...")
        video_data, used_kw = fetch_authorized_video()
        if not video_data:
            raise RuntimeError(f"No eligible source video: {used_kw}")

        candidate = _find_youtube_candidate(video_data["title"])
        source_title = (
            candidate.get("title")
            if candidate and candidate.get("title")
            else video_data["title"]
        )
        raw_path = video_data["file_path"]
        if not os.path.isfile(raw_path) or os.path.getsize(raw_path) == 0:
            raise RuntimeError(f"Downloaded video is missing or empty: {raw_path}")
        print(f"Downloaded: {source_title} ({video_data['video_id']})")
        active_job_id = str(video_data["video_id"])
        existing_job, created = create_or_get_job(
            active_job_id,
            title=source_title,
            original_url=video_data.get("video_url") or video_data.get("link"),
            source_name="authorized local source",
        )
        if not created and existing_job.status == "PUBLISHED":
            print(f"Job already published: {active_job_id}")
            return
        transition_job(active_job_id, "QUEUED", "Job accepted by pipeline")

        license_source = dict(video_data)
        if candidate and isinstance(candidate.get("license"), dict):
            license_source["license"] = candidate["license"]
        verified_license = verify_license(license_source)
        persist_license(str(video_data["video_id"]), verified_license)
        transition_job(
            active_job_id,
            "LICENSE_APPROVED",
            "Commercial reuse license verified",
            license_status="LICENSE_APPROVED",
        )
        print(
            f"License approved: {verified_license['license_type']} "
            f"from {verified_license['source_name']}"
        )

        dubbed_path = translate_via_hf_space(raw_path)
        if not isinstance(dubbed_path, (str, os.PathLike)) or not os.path.isfile(dubbed_path):
            raise RuntimeError(f"Translation did not produce a local video file: {dubbed_path}")
        if os.path.getsize(dubbed_path) == 0:
            raise RuntimeError(f"Translated video is empty: {dubbed_path}")
        print(f"Translation completed: {dubbed_path}")
        transition_job(active_job_id, "PROCESSING", "FFmpeg vertical processing started")
        processed_path = str(Path(dubbed_path).with_name(f"{Path(dubbed_path).stem}_vertical.mp4"))
        process_vertical_video(
            str(dubbed_path),
            processed_path,
            width=int(os.getenv("OUTPUT_WIDTH", "1080")),
            height=int(os.getenv("OUTPUT_HEIGHT", "1920")),
        )
        transition_job(active_job_id, "READY_FOR_REVIEW", "FFmpeg processing and FFprobe validation completed", final_path=processed_path)

        suggested_caption = (
            candidate.get("suggested_khmer_caption")
            if candidate
            else None
        )
        caption = (
            suggested_caption.strip()
            if isinstance(suggested_caption, str) and suggested_caption.strip()
            else generate_khmer_caption(source_title)
        )
        with get_session() as session:
            job = session.query(__import__("database").VideoJob).filter_by(external_id=active_job_id).one()
            if job.approval_status != "APPROVED":
                print("Human approval required. Job remains READY_FOR_REVIEW.")
                return
            approved_by = job.approved_by
        if os.getenv("AUTO_PUBLISH_REELS", "false").strip().lower() not in {"1", "true", "yes", "on"}:
            print("Automatic publishing is disabled. Job remains READY_FOR_REVIEW.")
            return
        verify_license({
            "video_id": str(video_data["video_id"]),
            "license": verified_license,
        })
        transition_job(active_job_id, "APPROVED", f"Human approval confirmed by {approved_by}", approval_status="APPROVED")
        transition_job(active_job_id, "PUBLISHING", "Publishing to Facebook")
        with get_session() as session:
            existing_publish = session.query(PublishedVideo).filter_by(video_id=str(video_data["video_id"])).one_or_none()
            if existing_publish is not None and existing_publish.facebook_video_id:
                print(f"Duplicate publish prevented: Facebook ID {existing_publish.facebook_video_id}")
                transition_job(active_job_id, "PUBLISHED", f"Already published as {existing_publish.facebook_video_id}")
                return
        fb_vid_id = publish_to_facebook_reels(processed_path, caption)
        print(f"SUCCESS! Published Reel ID: {fb_vid_id}")

        with get_session() as session:
            existing = session.query(PublishedVideo).filter_by(
                video_id=str(video_data["video_id"])
            ).one_or_none()
            if existing is None:
                session.add(PublishedVideo(
                    video_id=str(video_data["video_id"]),
                    facebook_video_id=str(fb_vid_id),
                ))
                session.commit()

        config = load_config()
        downloaded_ids = config.setdefault("downloaded_ids", [])
        if video_data["video_id"] not in downloaded_ids:
            downloaded_ids.append(video_data["video_id"])
        config["published_videos"].append({
            "fb_video_id": fb_vid_id,
            "source_id": video_data["video_id"],
            "keyword": used_kw,
            "timestamp": time.time(),
            "checked": False,
            "views_24h": 0
        })
        save_config(config)
        transition_job(active_job_id, "PUBLISHED", f"Facebook Reel ID: {fb_vid_id}")
    except Exception as exc:
        if active_job_id:
            try:
                transition_job(active_job_id, "FAILED", str(exc))
            except Exception:
                pass
        raise
    finally:
        # Retain source and processed media; managed storage/retention owns cleanup.
        pass


def execute_discovery():
    groq_api_key = os.getenv("GROQ_API_KEY")
    if not groq_api_key:
        raise RuntimeError("Missing required environment variable: GROQ_API_KEY")

    config = load_config()
    configured_keywords = [
        item["term"]
        for item in config.get("keywords", [])
        if isinstance(item, dict) and item.get("term")
    ]
    keywords = list(dict.fromkeys([
        *YOUTUBE_SEARCH_QUERIES,
        *configured_keywords,
    ]))

    print(f"Searching YouTube for Shorts with {len(keywords)} targeted queries...")
    candidates = fetch_youtube_candidates(keywords)
    ranked_candidates = rank_candidates_with_ai(candidates, groq_api_key)

    report_path = Path(__file__).resolve().parent / "output" / "youtube_candidates.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "YouTube Data API v3",
        "notice": (
            "The YouTube Data API does not expose public video aspect ratio. "
            "#Shorts is only a metadata hint; duration is filtered to under "
            "60 seconds. AI analyzes metadata only and cannot guarantee virality. "
            "Confirm reuse rights before translation or publishing."
        ),
        "candidates": ranked_candidates,
    }
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    links_path = report_path.with_name("viral_links_list.txt")
    lines = [
        "YouTube Shorts Candidates",
        f"Generated: {report['generated_at']}",
        "",
    ]
    if ranked_candidates:
        for index, candidate in enumerate(ranked_candidates, start=1):
            title = " ".join(str(candidate.get("title") or "Untitled").split())
            link = " ".join(
                str(candidate.get("video_url") or candidate.get("link") or "").split()
            )
            reason = " ".join(str(candidate.get("ai_reason") or "").split())
            khmer_title = " ".join(
                str(candidate.get("suggested_khmer_title") or "").split()
            )
            khmer_caption = " ".join(
                str(candidate.get("suggested_khmer_caption") or "").split()
            )
            lines.extend([
                f"{index}. {title}",
                f"   YouTube URL: {link}",
                f"   Views: {candidate.get('view_count', 0)}",
                f"   Duration: {candidate.get('duration_seconds', 0)} seconds",
                f"   Shorts hint: {'yes' if candidate.get('shorts_hint') else 'no'}",
                f"   Viral score: {candidate.get('viral_score', candidate.get('ai_score', 0))}/100",
                f"   Suggested Khmer title: {khmer_title}",
                f"   Suggested Khmer caption: {khmer_caption}",
                f"   Reason: {reason}",
                "",
            ])
    else:
        lines.append("No candidates were returned.")
    links_path.write_text("\n".join(lines), encoding="utf-8")
    save_processed_video_ids([
        candidate["video_id"]
        for candidate in ranked_candidates
    ])
    print(
        f"Discovery complete: {len(ranked_candidates)} candidates saved to "
        f"{report_path} and {links_path}"
    )


def run_automation_cycle():
    print("Starting automated discovery, download, translation, and publishing cycle...")
    execute_discovery()
    process_pending_links()
    execute_pipeline()


def run_continuous_automation(interval_seconds=AUTO_INTERVAL_SECONDS, stop_event=None):
    if stop_event is None:
        stop_event = threading.Event()

    while not stop_event.is_set():
        try:
            run_automation_cycle()
        except Exception as exc:
            print(f"Automation cycle failed; it will retry after the next interval: {exc}")
            traceback.print_exc()

        print(f"Next automation cycle in {interval_seconds // 3600} hour(s).")
        if stop_event.wait(interval_seconds):
            break


def main(arguments=None):
    if arguments is None:
        arguments = sys.argv[1:]
    else:
        arguments = list(arguments)
    mode = arguments[0] if arguments else "discover"
    if len(arguments) > 1:
        raise ValueError(f"Unexpected arguments: {' '.join(arguments[1:])}")
    if mode not in {"analytics", "auto", "discover", "publish", "watch"}:
        raise ValueError(f"Unknown mode: {mode}")

    if mode == "auto":
        print(
            "Continuous automation starts now and repeats every 24 hours. "
            "Keep this terminal open; press Ctrl+C to stop."
        )
        try:
            run_continuous_automation()
        except KeyboardInterrupt:
            print("Stopping continuous automation.")
        return

    downloader_watcher = start_watcher()
    if mode == "analytics":
        print(run_daily_analytics())
    elif mode == "discover":
        execute_discovery()
    elif mode == "publish":
        execute_pipeline()
    elif mode == "watch":
        print("Monitoring output/viral_links_list.txt; press Ctrl+C to stop.")
        try:
            downloader_watcher.join()
        except KeyboardInterrupt:
            print("Stopping video downloader watcher.")


if __name__ == "__main__":
    main()
