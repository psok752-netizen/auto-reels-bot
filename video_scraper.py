import os
import json
import random
import yt_dlp

CONFIG_FILE = "keywords_config.json"
TEMP_DIR = "/tmp/reels_pipeline"
os.makedirs(TEMP_DIR, exist_ok=True)

def load_config():
    if not os.path.exists(CONFIG_FILE):
        return {"keywords": [{"term": "AI story animation shorts", "weight": 1.0}], "downloaded_ids": [], "published_videos": []}
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        return json.load(f)

def save_config(data):
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def select_weighted_keyword(keywords_list):
    terms = [k["term"] for k in keywords_list]
    weights = [max(0.1, k["weight"]) for k in keywords_list]
    return random.choices(terms, weights=weights, k=1)[0]

def fetch_viral_short(min_views=50000, min_dur=15, max_dur=65):
    config = load_config()
    downloaded_ids = set(config.get("downloaded_ids", []))
    keyword = select_weighted_keyword(config["keywords"])
    
    ydl_opts_search = {
        "quiet": True,
        "extract_flat": True,
        "skip_download": True,
    }
    
    search_query = f"ytsearch15:{keyword}"
    candidates = []
    
    with yt_dlp.YoutubeDL(ydl_opts_search) as ydl:
        info = ydl.extract_info(search_query, download=False)
        entries = info.get("entries", []) if info else []
        
        for entry in entries:
            vid_id = entry.get("id")
            duration = entry.get("duration") or 0
            views = entry.get("view_count") or 0
            
            if vid_id and vid_id not in downloaded_ids:
                if min_dur <= duration <= max_dur and views >= min_views:
                    candidates.append(entry)

    if not candidates:
        return None, keyword

    chosen = random.choice(candidates)
    vid_id = chosen["id"]
    video_url = f"https://www.youtube.com/watch?v={vid_id}"
    output_path = os.path.join(TEMP_DIR, f"raw_{vid_id}.mp4")

    ydl_opts_dl = {
        "format": "bestvideo[ext=mp4][height<=1080]+bestaudio[ext=m4a]/best[ext=mp4]/best",
        "outtmpl": output_path,
        "quiet": True,
        "merge_output_format": "mp4",
    }

    with yt_dlp.YoutubeDL(ydl_opts_dl) as ydl:
        ydl.download([video_url])

    config["downloaded_ids"].append(vid_id)
    save_config(config)
    
    return {
        "video_id": vid_id,
        "title": chosen.get("title", "AI Story"),
        "file_path": output_path,
        "keyword": keyword
    }, keyword
