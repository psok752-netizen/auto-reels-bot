import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from groq import Groq

PROJECT_DIR = Path(__file__).resolve().parent
YOUTUBE_API_BASE_URL = "https://www.googleapis.com/youtube/v3"
PROCESSED_HISTORY_FILE = PROJECT_DIR / "processed_videos.json"
GROQ_MODEL = "openai/gpt-oss-120b"
MAX_RESULTS_PER_KEYWORD = 25
MAX_CANDIDATES_FOR_AI = 30
MAX_RANKED_CANDIDATES = 10
RECENCY_DAYS = 365

YOUTUBE_SEARCH_QUERIES = [
    "Chinese AI animation story",
    "AI 故事 动画",
    "Chinese creepy rules animation",
    "AI 恐怖 规则怪谈",
    "Chinese fantasy AI short",
]

_DURATION_PATTERN = re.compile(
    r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?$"
)
_SHORTS_HINT_PATTERN = re.compile(r"#\s*shorts?\b", re.IGNORECASE)


def _load_env_file(env_file=None):
    env_path = Path(env_file or PROJECT_DIR / ".env")
    try:
        lines = env_path.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return

    for line in lines:
        entry = line.strip()
        if not entry or entry.startswith("#"):
            continue
        if entry.startswith("export "):
            entry = entry[len("export "):].lstrip()
        name, separator, value = entry.partition("=")
        name = name.strip()
        if not separator or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            continue
        if name in os.environ:
            continue

        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        else:
            value = re.split(r"\s+#", value, maxsplit=1)[0].rstrip()
        os.environ[name] = value


_load_env_file()


def load_processed_video_ids(history_file=None):
    history_path = Path(history_file or PROCESSED_HISTORY_FILE)
    try:
        history = json.loads(history_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return set()
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(
            f"Could not read processed video history {history_path}: {exc}"
        ) from exc

    if not isinstance(history, dict):
        raise RuntimeError(f"Invalid processed video history format: {history_path}")
    video_ids = history.get("processed_video_ids", [])
    if not isinstance(video_ids, list) or not all(
        isinstance(video_id, str) for video_id in video_ids
    ):
        raise RuntimeError(f"Invalid processed video IDs in {history_path}")
    return set(video_ids)


def save_processed_video_ids(video_ids, history_file=None):
    history_path = Path(history_file or PROCESSED_HISTORY_FILE)
    history_path.parent.mkdir(parents=True, exist_ok=True)
    processed_ids = load_processed_video_ids(history_path)
    processed_ids.update(str(video_id) for video_id in video_ids if video_id)
    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "processed_video_ids": sorted(processed_ids),
    }
    temporary_path = history_path.with_name(f"{history_path.name}.tmp")
    temporary_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary_path.replace(history_path)


def _request_json(endpoint, params):
    try:
        response = requests.get(
            f"{YOUTUBE_API_BASE_URL}/{endpoint}",
            params=params,
            timeout=30,
        )
    except requests.RequestException as exc:
        raise RuntimeError(
            f"YouTube Data API {endpoint} request failed ({type(exc).__name__})."
        ) from None

    try:
        payload = response.json()
    except ValueError as exc:
        raise RuntimeError("YouTube Data API returned invalid JSON.") from exc

    if not 200 <= response.status_code < 300:
        error = payload.get("error", {}) if isinstance(payload, dict) else {}
        message = error.get("message") if isinstance(error, dict) else None
        detail = f": {message}" if message else "."
        raise RuntimeError(f"YouTube Data API returned HTTP {response.status_code}{detail}")
    if not isinstance(payload, dict):
        raise RuntimeError("YouTube Data API returned an invalid response.")
    return payload


def _duration_seconds(duration):
    match = _DURATION_PATTERN.fullmatch(duration or "")
    if not match:
        return None
    hours, minutes, seconds = match.groups()
    return (
        int(hours or 0) * 3600
        + int(minutes or 0) * 60
        + int(float(seconds or 0))
    )


def _parse_published_at(value):
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return datetime.min.replace(tzinfo=timezone.utc)


def _integer(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _video_details(api_key, video_ids):
    details = []
    for start in range(0, len(video_ids), 50):
        batch = video_ids[start:start + 50]
        payload = _request_json(
            "videos",
            {
                "part": "snippet,contentDetails,statistics",
                "id": ",".join(batch),
                "key": api_key,
            },
        )
        items = payload.get("items", [])
        if not isinstance(items, list):
            raise RuntimeError("YouTube Data API returned an invalid video list.")
        details.extend(items)
    return details


def fetch_youtube_candidates(keywords=None, api_key=None, history_file=None):
    api_key = api_key or os.getenv("YOUTUBE_API_KEY")
    if not api_key:
        raise ValueError("Missing YOUTUBE_API_KEY; set it in .env or the environment.")

    keywords = keywords or YOUTUBE_SEARCH_QUERIES
    processed_ids = load_processed_video_ids(history_file)
    recent_after = (
        datetime.now(timezone.utc) - timedelta(days=RECENCY_DAYS)
    ).isoformat().replace("+00:00", "Z")
    search_results_by_id = {}

    for keyword in keywords:
        payload = _request_json(
            "search",
            {
                "part": "snippet",
                "q": keyword,
                "type": "video",
                "videoDuration": "short",
                "order": "viewCount",
                "publishedAfter": recent_after,
                "maxResults": min(MAX_RESULTS_PER_KEYWORD, 50),
                "key": api_key,
            },
        )
        items = payload.get("items", [])
        if not isinstance(items, list):
            raise RuntimeError("YouTube Data API returned an invalid search result list.")
        for item in items:
            video_id = (item.get("id") or {}).get("videoId")
            if video_id and video_id not in processed_ids:
                search_results_by_id.setdefault(video_id, keyword)

    if not search_results_by_id:
        return []

    candidate_by_id = {}
    now = datetime.now(timezone.utc)
    for video in _video_details(api_key, list(search_results_by_id)):
        if not isinstance(video, dict):
            continue
        video_id = video.get("id")
        if not video_id or video_id in processed_ids:
            continue

        snippet = video.get("snippet") or {}
        content_details = video.get("contentDetails") or {}
        duration_seconds = _duration_seconds(content_details.get("duration"))
        if duration_seconds is None or not 0 < duration_seconds < 60:
            continue

        title = str(snippet.get("title") or "").strip()
        description = str(snippet.get("description") or "").strip()
        shorts_hint = bool(
            _SHORTS_HINT_PATTERN.search(f"{title}\n{description}")
        )
        statistics = video.get("statistics") or {}
        thumbnails = snippet.get("thumbnails") or {}
        thumbnail = (
            thumbnails.get("high")
            or thumbnails.get("medium")
            or thumbnails.get("default")
            or {}
        )
        published_at = str(snippet.get("publishedAt") or "")
        published_datetime = _parse_published_at(published_at)
        age_days = max((now - published_datetime).total_seconds() / 86400, 1)
        view_count = _integer(statistics.get("viewCount"))
        link = f"https://www.youtube.com/watch?v={video_id}"

        candidate_by_id[video_id] = {
            "item_id": video_id,
            "video_id": video_id,
            "title": title,
            "description": description,
            "creator": snippet.get("channelTitle"),
            "link": link,
            "video_url": link,
            "cover": thumbnail.get("url"),
            "keyword": search_results_by_id[video_id],
            "stats": {
                "views": view_count,
                "likes": _integer(statistics.get("likeCount")),
                "comments": _integer(statistics.get("commentCount")),
                "shares": 0,
            },
            "view_count": view_count,
            "published_at": published_at,
            "duration_seconds": duration_seconds,
            "shorts_hint": shorts_hint,
            "_views_per_day": view_count / age_days,
        }

    candidates = sorted(
        candidate_by_id.values(),
        key=lambda candidate: (
            candidate["shorts_hint"],
            candidate["_views_per_day"],
            candidate["view_count"],
            candidate["published_at"],
        ),
        reverse=True,
    )[:MAX_CANDIDATES_FOR_AI]
    for candidate in candidates:
        candidate.pop("_views_per_day")
    return candidates


def rank_candidates_with_ai(candidates, api_key, limit=MAX_RANKED_CANDIDATES):
    if not candidates:
        return []
    if not api_key:
        raise ValueError("Missing GROQ_API_KEY")

    compact_candidates = [
        {
            "video_id": candidate["video_id"],
            "title": candidate["title"],
            "description": candidate.get("description", "")[:500],
            "views": candidate["stats"]["views"],
            "likes": candidate["stats"]["likes"],
            "comments": candidate["stats"]["comments"],
            "published_at": candidate.get("published_at"),
            "duration_seconds": candidate.get("duration_seconds"),
            "shorts_hint": candidate.get("shorts_hint", False),
        }
        for candidate in candidates
    ]
    prompt = f"""
Evaluate these YouTube videos for their potential to engage a Khmer-speaking
audience interested in Chinese AI stories, creepy rule-based animation, and
fantasy shorts. Use only the supplied titles, descriptions, upload dates, and
public view/like/comment counts. Do not claim that you watched the videos or
that a hashtag proves vertical aspect ratio. A #Shorts mention is only a hint.

For each supplied video, return a viral_score from 0 to 100, a concise reason,
a catchy Khmer title, and a short Khmer caption that does not invent plot details.
Include these hashtags in the Khmer caption: #រឿងនិទានAI #រឿងអាថ៌កំបាំង
#ReelsKH #AIStory.
Return JSON only:
{{"ranked":[{{"video_id":"...","viral_score":0,"reason":"...","khmer_title":"...","khmer_caption":"..."}}]}}
Include only supplied video_id values and rank best first.

Candidates:
{json.dumps(compact_candidates, ensure_ascii=False)}
"""
    client = Groq(api_key=api_key)
    completion = client.chat.completions.create(
        model=GROQ_MODEL,
        messages=[{"role": "user", "content": prompt}],
        response_format={
            "type": "json_schema",
            "json_schema": {
                "name": "youtube_video_ranking",
                "strict": True,
                "schema": {
                    "type": "object",
                    "properties": {
                        "ranked": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "video_id": {"type": "string"},
                                    "viral_score": {"type": "integer"},
                                    "reason": {"type": "string"},
                                    "khmer_title": {"type": "string"},
                                    "khmer_caption": {"type": "string"},
                                },
                                "required": [
                                    "video_id",
                                    "viral_score",
                                    "reason",
                                    "khmer_title",
                                    "khmer_caption",
                                ],
                                "additionalProperties": False,
                            },
                        },
                    },
                    "required": ["ranked"],
                    "additionalProperties": False,
                },
            },
        },
        temperature=0.2,
        max_tokens=3000,
    )
    content = completion.choices[0].message.content or ""
    try:
        result = json.loads(content)
    except json.JSONDecodeError:
        start, end = content.find("{"), content.rfind("}") + 1
        if start < 0 or end <= start:
            raise RuntimeError("Groq returned invalid JSON while ranking YouTube videos.") from None
        try:
            result = json.loads(content[start:end])
        except json.JSONDecodeError:
            raise RuntimeError("Groq returned invalid JSON while ranking YouTube videos.") from None

    ranked = result.get("ranked") if isinstance(result, dict) else result
    if not isinstance(ranked, list):
        raise RuntimeError("Groq returned an invalid YouTube video ranking.")

    candidates_by_id = {candidate["video_id"]: candidate for candidate in candidates}
    output = []
    seen = set()
    for entry in ranked:
        if not isinstance(entry, dict):
            continue
        video_id = str(entry.get("video_id", ""))
        if video_id not in candidates_by_id or video_id in seen:
            continue
        try:
            score = max(0, min(100, int(entry.get("viral_score", 0))))
        except (TypeError, ValueError):
            continue

        candidate = dict(candidates_by_id[video_id])
        candidate["viral_score"] = score
        candidate["ai_score"] = score
        candidate["ai_reason"] = str(entry.get("reason", "")).strip()
        candidate["suggested_khmer_title"] = str(
            entry.get("khmer_title", "")
        ).strip()
        candidate["suggested_khmer_caption"] = str(
            entry.get("khmer_caption", "")
        ).strip()
        output.append(candidate)
        seen.add(video_id)
        if len(output) >= limit:
            break

    if not output:
        raise RuntimeError("Groq did not return any valid YouTube video rankings.")
    return output
