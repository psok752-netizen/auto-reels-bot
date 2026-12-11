import os
import json
import time
import requests
from groq import Groq
from video_scraper import load_config, save_config

GRAPH_API_VERSION = "v21.0"

def fetch_reel_views(video_id, page_token):
    url = f"https://graph.facebook.com/{GRAPH_API_VERSION}/{video_id}/video_insights"
    params = {
        "metric": "blue_reels_play_count",
        "access_token": page_token
    }
    try:
        res = requests.get(url, params=params, timeout=15).json()
        data = res.get("data", [])
        if data and "values" in data[0]:
            return data[0]["values"][0].get("value", 0)
    except Exception as e:
        print(f"[Analytics Error] Failed to fetch insights for {video_id}: {e}")
    return None

def evolve_keywords_with_groq(top_keywords):
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key or not top_keywords:
        return []
    
    client = Groq(api_key=api_key)
    prompt = f"""
    These search keywords produced high-performing viral short story videos on Facebook Reels:
    {', '.join(top_keywords)}
    
    Generate 2 new related YouTube/Douyin search queries (1 in English, 1 in Chinese) for creepy, sci-fi, or mystery AI short animated stories (15-60s).
    Return ONLY a JSON array of strings. Example: ["new query 1", "新关键词 2"]
    """
    try:
        chat = client.chat.completions.create(
            model="llama-3.3-70b-versatile",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.7,
            max_tokens=150
        )
        raw = chat.choices[0].message.content.strip()
        start = raw.find("[")
        end = raw.rfind("]") + 1
        if start != -1 and end != -1:
            return json.loads(raw[start:end])
    except Exception as e:
        print(f"[Groq Keyword Error] {e}")
    return []

def run_daily_analytics():
    page_token = os.getenv("PAGE_ACCESS_TOKEN")
    if not page_token:
        raise RuntimeError("Missing required GitHub secret: PAGE_ACCESS_TOKEN")

    config = load_config()
    now = time.time()
    updated = False
    top_performing_terms = []

    for record in config.get("published_videos", []):
        if not record.get("checked") and (now - record.get("timestamp", 0)) >= 86400:
            views = fetch_reel_views(record["fb_video_id"], page_token)
            if views is not None:
                record["views_24h"] = views
                record["checked"] = True
                updated = True
                
                kw = record["keyword"]
                for k_obj in config["keywords"]:
                    if k_obj["term"] == kw:
                        if views >= 5000:
                            k_obj["weight"] = round(min(5.0, k_obj["weight"] + 0.5), 2)
                            top_performing_terms.append(kw)
                        elif views < 500:
                            k_obj["weight"] = round(max(0.2, k_obj["weight"] - 0.2), 2)

    if top_performing_terms:
        new_terms = evolve_keywords_with_groq(list(set(top_performing_terms)))
        existing_terms = {k["term"] for k in config["keywords"]}
        for term in new_terms:
            if term not in existing_terms:
                config["keywords"].append({"term": term, "weight": 1.2})
                updated = True

    if updated:
        save_config(config)
    return f"Analytics checked. Top keywords: {top_performing_terms}"
