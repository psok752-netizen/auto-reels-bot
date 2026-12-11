import os
import re
import json
import random
import urllib.request
import urllib.parse
import yt_dlp

CONFIG_FILE = "keywords_config.json"
TEMP_DIR = "/tmp/reels_pipeline"
os.makedirs(TEMP_DIR, exist_ok=True)

def load_config():
    if not os.path.exists(CONFIG_FILE):
        return {
            "keywords": [
                {"term": "AI story animation", "weight": 1.0},
                {"term": "AI 奇幻故事", "weight": 1.0},
                {"term": "creepy rules animation story", "weight": 1.0},
                {"term": "AI 悬疑故事", "weight": 1.0}
            ],
            "downloaded_ids": [],
            "published_videos": []
        }
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        return json.load(f)

def save_config(data):
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def select_weighted_keyword(keywords_list):
    terms = [k["term"] for k in keywords_list]
    weights = [max(0.1, k["weight"]) for k in keywords_list]
    return random.choices(terms, weights=weights, k=1)[0]

def search_video_urls(keyword):
    found_links = []
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"}

    # YouTube is a reliable public fallback for discovery on GitHub runners.
    try:
        short_query = f"ytsearch30:{keyword} #shorts"
        with yt_dlp.YoutubeDL({
            "quiet": True,
            "no_warnings": True,
            "extract_flat": True,
        }) as ydl:
            search = ydl.extract_info(short_query, download=False)
            for entry in (search or {}).get("entries") or []:
                duration = entry.get("duration") or 0
                video_id = entry.get("id")
                if video_id and 15 <= duration <= 65:
                    found_links.append(f"https://www.youtube.com/watch?v={video_id}")
    except Exception as e:
        print(f"[YouTube Search Warning] {e}")

    # Use Bilibili's public HTML search page rather than the blocked JSON API.
    try:
        bili_url = f"https://search.bilibili.com/all?{urllib.parse.urlencode({'keyword': keyword})}"
        req = urllib.request.Request(
            bili_url,
            headers={
                **headers,
                "Referer": "https://www.bilibili.com/",
            },
        )
        html = urllib.request.urlopen(req, timeout=15).read().decode("utf-8", errors="ignore")
        bv_ids = re.findall(r'\b(BV[a-zA-Z0-9]{10})\b', html)
        found_links.extend(
            f"https://www.bilibili.com/video/{bvid}" for bvid in set(bv_ids)
        )
    except Exception as e:
        print(f"[Bilibili Search Warning] {e}")

    # Search TikTok's public search page directly.
    try:
        query = urllib.parse.quote(keyword)
        tiktok_url = f"https://www.tiktok.com/search?q={query}"
        req = urllib.request.Request(
            tiktok_url,
            headers={
                **headers,
                "Accept-Language": "en-US,en;q=0.9",
                "Referer": "https://www.tiktok.com/",
            },
        )
        html = urllib.request.urlopen(req, timeout=15).read().decode("utf-8", errors="ignore")
        html_decoded = urllib.parse.unquote(html)
        tiktok_links = re.findall(
            r'https?:?/?/?(?:www\.)?tiktok\.com/@[^/"&\s<>\\]+/video/\d+',
            html_decoded,
        )
        found_links.extend(
            "https://www.tiktok.com" + link[1:] if link.startswith("/@") else
            ("https://" + link if link.startswith("www.") else link)
            for link in tiktok_links
        )
    except Exception as e:
        print(f"[TikTok Search Warning] {e}")

    # Search public video pages through DuckDuckGo HTML.
    try:
        query = urllib.parse.urlencode({
            "q": f"site:tiktok.com/@*/video/ {keyword}"
        })
        ddg_url = f"https://html.duckduckgo.com/html/?{query}"
        req = urllib.request.Request(ddg_url, headers=headers)
        html = urllib.request.urlopen(req, timeout=15).read().decode("utf-8", errors="ignore")
        html_decoded = urllib.parse.unquote(html)
        tiktok_links = re.findall(
            r'https://(?:www\.)?tiktok\.com/@[^/"&\s<>]+/video/\d+',
            html_decoded,
        )
        found_links.extend(tiktok_links)
    except Exception as e:
        print(f"[DDG Search Warning] {e}")

    # Bing is a fallback when DuckDuckGo returns no TikTok links.
    try:
        query = urllib.parse.urlencode({
            "q": f"site:www.tiktok.com/@*/video/ {keyword}"
        })
        bing_url = f"https://www.bing.com/search?{query}"
        req = urllib.request.Request(bing_url, headers=headers)
        html = urllib.request.urlopen(req, timeout=15).read().decode("utf-8", errors="ignore")
        html_decoded = urllib.parse.unquote(html)
        tiktok_links = re.findall(
            r'https://(?:www\.)?tiktok\.com/@[^/"&\s<>]+/video/\d+',
            html_decoded,
        )
        found_links.extend(tiktok_links)
    except Exception as e:
        print(f"[Bing Search Warning] {e}")

    return list(set(found_links))

def fetch_viral_short(min_views=0, min_dur=15, max_dur=65):
    config = load_config()
    downloaded_ids = set(config.get("downloaded_ids", []))
    
    tried_keywords = []
    for _ in range(3):
        keyword = select_weighted_keyword(config["keywords"])
        tried_keywords.append(keyword)
        print(f"Searching TikTok & Bilibili for: {keyword}")
        
        video_urls = search_video_urls(keyword)
        print(f"Found {len(video_urls)} candidate links.")
        random.shuffle(video_urls)
        
        for video_url in video_urls[:10]:
            vid_id = video_url.rstrip("/").split("/")[-1]
            if vid_id in downloaded_ids:
                continue
                
            output_path = os.path.join(TEMP_DIR, f"raw_{vid_id}.mp4")
            ydl_opts = {
                "format": "bestvideo[ext=mp4][height<=1080]+bestaudio[ext=m4a]/best[ext=mp4]/best",
                "outtmpl": output_path,
                "quiet": True,
                "no_warnings": True,
                "merge_output_format": "mp4",
            }
            
            try:
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(video_url, download=False)
                    if not info:
                        continue
                    duration = info.get("duration") or 0
                    views = info.get("view_count") or 0

                    if not (min_dur <= duration <= max_dur):
                        print(f"[Skip {vid_id}] duration {duration}s outside {min_dur}-{max_dur}s")
                        continue
                    
                    if views != 0 and views < min_views:
                        print(f"[Skip {vid_id}] only {views} views")
                        continue

                    print(f"Downloading ({duration}s, {views} views): {video_url}")
                    ydl.download([video_url])

                    if os.path.exists(output_path):
                        config["downloaded_ids"].append(vid_id)
                        save_config(config)
                        return {
                            "video_id": vid_id,
                            "title": info.get("title") or info.get("description") or keyword,
                            "file_path": output_path,
                            "keyword": keyword
                        }, keyword
            except Exception as e:
                print(f"[Skip {vid_id}] {e}")
                continue

    return None, ", ".join(tried_keywords)
