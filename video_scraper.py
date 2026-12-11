import os
import re
import json
import glob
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

def extract_video_id(video_url):
    parsed_url = urllib.parse.urlparse(video_url)
    hostname = (parsed_url.hostname or "").lower()

    if hostname in {"youtube.com", "www.youtube.com", "m.youtube.com"}:
        query_id = urllib.parse.parse_qs(parsed_url.query).get("v")
        if query_id:
            return query_id[0]
        path_parts = parsed_url.path.strip("/").split("/")
        if len(path_parts) == 2 and path_parts[0] in {"shorts", "embed"}:
            return path_parts[1]

    if hostname in {"youtu.be", "www.youtu.be"}:
        return parsed_url.path.strip("/").split("/")[0]

    return parsed_url.path.rstrip("/").split("/")[-1]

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

    return list(dict.fromkeys(found_links))

def fetch_viral_short(min_views=0, min_dur=15, max_dur=65):
    config = load_config()
    downloaded_ids = set(config.get("downloaded_ids", []))
    
    tried_keywords = []
    keywords_to_try = list(config["keywords"])
    for _ in range(min(3, len(keywords_to_try))):
        keyword = select_weighted_keyword(keywords_to_try)
        selected_index = next(
            index for index, item in enumerate(keywords_to_try)
            if item["term"] == keyword
        )
        keywords_to_try.pop(selected_index)
        tried_keywords.append(keyword)
        print(f"Searching YouTube and TikTok for: {keyword}")
        
        video_urls = search_video_urls(keyword)
        print(f"Found {len(video_urls)} candidate links.")
        
        for video_url in video_urls[:10]:
            vid_id = extract_video_id(video_url)
            if not vid_id:
                print(f"[Skip] Could not extract video ID from {video_url}")
                continue
            if vid_id in downloaded_ids:
                continue
                
            output_template = os.path.join(TEMP_DIR, f"raw_{vid_id}.%(ext)s")
            ydl_opts = {
                "format": "bestvideo[ext=mp4][height<=1080]+bestaudio[ext=m4a]/best[ext=mp4]/best",
                "outtmpl": output_template,
                "quiet": True,
                "no_warnings": True,
                "merge_output_format": "mp4",
                "retries": 3,
                "fragment_retries": 3,
                "extractor_retries": 2,
                "socket_timeout": 30,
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

                    output_paths = [
                        path for path in glob.glob(
                            os.path.join(TEMP_DIR, f"raw_{vid_id}.*")
                        )
                        if os.path.isfile(path)
                        and not path.endswith(".part")
                        and os.path.splitext(os.path.basename(path))[0] == f"raw_{vid_id}"
                    ]
                    output_path = next(
                        (path for path in output_paths if path.lower().endswith(".mp4")),
                        output_paths[0] if output_paths else None,
                    )
                    if output_path and os.path.getsize(output_path) > 0:
                        config["downloaded_ids"].append(vid_id)
                        save_config(config)
                        return {
                            "video_id": vid_id,
                            "title": info.get("title") or info.get("description") or keyword,
                            "file_path": output_path,
                            "keyword": keyword
                        }, keyword
                    print(f"[Skip {vid_id}] Download finished but no output file was found.")
            except Exception as e:
                print(f"[Skip {vid_id}] {e}")
                continue

    return None, ", ".join(tried_keywords)
