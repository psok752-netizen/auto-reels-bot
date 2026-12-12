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
        api_name="/one_click_full_process"
    )
    
    if not isinstance(result, (list, tuple)) or len(result) < 2:
        raise RuntimeError(
            "Translation Space returned an unexpected response; "
            "expected the translated video as its second output."
        )

    video_output = result[1]
    if isinstance(video_output, dict):
        return (
            video_output.get("path")
            or video_output.get("value")
            or video_output.get("video")
        )
    return video_output

def generate_khmer_caption(original_title):
    client = Groq(api_key=os.getenv("GROQ_API_KEY"))
    prompt = f"""
    You create engaging Khmer Facebook Reels captions for Chinese AI-generated
    stories, short dramas, animations, and mysteries.
    Write a high-retention caption in natural Khmer based on this story title:
    "{original_title}".
    Rules:
    - Write only 2-3 short, punchy lines in natural Khmer.
    - Open with a mysterious or dramatic hook that makes viewers want to watch
      until the end; do not invent plot details beyond the title.
    - Include these relevant hashtags: #រឿងនិទានAI #រឿងអាថ៌កំបាំង #ReelsKH #AIStory.
    - Output ONLY the caption text.
    """
    chat = client.chat.completions.create(
        model="openai/gpt-oss-120b",
        messages=[{"role": "user", "content": prompt}],
        temperature=0.75,
        max_tokens=250
    )
    return chat.choices[0].message.content.strip()

def publish_to_facebook_reels(video_path, caption):
    page_id = os.getenv("PAGE_ID")
    page_token = os.getenv("PAGE_ACCESS_TOKEN")
    if not page_id or not page_token:
        raise ValueError("Missing PAGE_ID or PAGE_ACCESS_TOKEN")

    init_url = f"https://graph.facebook.com/{GRAPH_API_VERSION}/{page_id}/video_reels"
    init_res = requests.post(init_url, data={"upload_phase": "start", "access_token": page_token}, timeout=30).json()
    video_id, upload_url = init_res.get("video_id"), init_res.get("upload_url")
    if not video_id or not upload_url:
        raise RuntimeError(f"Meta Init Failed: {init_res}")

    file_size = os.path.getsize(video_path)
    with open(video_path, "rb") as f:
        headers = {"Authorization": f"OAuth {page_token}", "offset": "0", "file_size": str(file_size)}
        up_res = requests.post(upload_url, headers=headers, data=f, timeout=120).json()
        if not up_res.get("success"):
            raise RuntimeError(f"Meta Binary Upload Failed: {up_res}")

    pub_url = f"https://graph.facebook.com/{GRAPH_API_VERSION}/{page_id}/video_reels"
    pub_res = requests.post(pub_url, data={
        "access_token": page_token,
        "video_id": video_id,
        "upload_phase": "finish",
        "video_state": "PUBLISHED",
        "description": caption
    }, timeout=30).json()
    if not pub_res.get("success"):
        raise RuntimeError(f"Meta Publish Failed: {pub_res}")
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
    try:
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

        dubbed_path = translate_via_hf_space(raw_path)
        if not isinstance(dubbed_path, (str, os.PathLike)) or not os.path.isfile(dubbed_path):
            raise RuntimeError(f"Translation did not produce a local video file: {dubbed_path}")
        if os.path.getsize(dubbed_path) == 0:
            raise RuntimeError(f"Translated video is empty: {dubbed_path}")
        print(f"Translation completed: {dubbed_path}")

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
        fb_vid_id = publish_to_facebook_reels(dubbed_path, caption)
        print(f"SUCCESS! Published Reel ID: {fb_vid_id}")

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
    finally:
        for p in [raw_path, dubbed_path]:
            if p and os.path.exists(p):
                shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)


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
