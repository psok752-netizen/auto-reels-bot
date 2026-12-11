import os
import sys
import time
import shutil
import requests
from gradio_client import Client, handle_file
from groq import Groq

from video_scraper import fetch_viral_short, load_config, save_config
from analytics_loop import run_daily_analytics

GRAPH_API_VERSION = "v21.0"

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
    You are a viral Cambodian Facebook Reels content creator.
    Write a high-retention, mysterious, and engaging caption in Khmer based on this story title: "{original_title}".
    Rules:
    - Keep it short (2-3 punchy lines in natural Khmer).
    - Add a strong hook at the start so viewers watch till the end.
    - Include 4-5 relevant hashtags in Khmer and English (e.g., #រឿងនិទាន #រឿងអាថ៌កំបាំង #ReelsKH #AIStory).
    - Output ONLY the caption text.
    """
    chat = client.chat.completions.create(
        model="llama-3.3-70b-versatile",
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

def execute_pipeline():
    raw_path, dubbed_path = None, None
    try:
        missing = [
            name for name in (
                "GROQ_API_KEY",
                "PAGE_ID",
                "PAGE_ACCESS_TOKEN",
                "YOUTUBE_COOKIES",
            )
            if not os.getenv(name)
        ]
        if missing:
            raise RuntimeError(f"Missing required GitHub secrets: {', '.join(missing)}")

        print("Starting automated Reels pipeline...")
        video_data, used_kw = fetch_viral_short()
        if not video_data:
            raise RuntimeError(f"No new eligible videos found for keywords: {used_kw}")

        raw_path = video_data["file_path"]
        if not os.path.isfile(raw_path) or os.path.getsize(raw_path) == 0:
            raise RuntimeError(f"Downloaded video is missing or empty: {raw_path}")
        print(f"Downloaded: {video_data['title']} ({video_data['video_id']})")

        dubbed_path = translate_via_hf_space(raw_path)
        if not isinstance(dubbed_path, (str, os.PathLike)) or not os.path.isfile(dubbed_path):
            raise RuntimeError(f"Translation did not produce a local video file: {dubbed_path}")
        if os.path.getsize(dubbed_path) == 0:
            raise RuntimeError(f"Translated video is empty: {dubbed_path}")
        print(f"Translation completed: {dubbed_path}")

        caption = generate_khmer_caption(video_data["title"])
        fb_vid_id = publish_to_facebook_reels(dubbed_path, caption)
        print(f"SUCCESS! Published Reel ID: {fb_vid_id}")

        config = load_config()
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

if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "publish"
    if mode == "analytics":
        print(run_daily_analytics())
    else:
        execute_pipeline()
