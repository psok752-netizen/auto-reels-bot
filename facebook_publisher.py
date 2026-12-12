import os
import re
import time
from pathlib import Path
from typing import Any

import requests


GRAPH_API_VERSION = os.getenv("GRAPH_API_VERSION", "v21.0")


class FacebookPublishError(RuntimeError):
    pass


def _error_message(payload: dict[str, Any]) -> str:
    error = payload.get("error")
    if isinstance(error, dict):
        code = error.get("code")
        message = error.get("message") or "Facebook API error"
        return f"{message} (code {code})" if code else str(message)
    return str(payload)


def publish_reel(video_path: str, caption: str) -> tuple[str, str]:
    page_id = os.getenv("PAGE_ID", "").strip()
    token = os.getenv("PAGE_ACCESS_TOKEN", "").strip()
    if not page_id or not re.fullmatch(r"[A-Za-z0-9]+", page_id):
        raise FacebookPublishError("PAGE_ID is missing or invalid")
    if not token:
        raise FacebookPublishError("PAGE_ACCESS_TOKEN is missing")

    path = Path(video_path)
    if not path.is_file() or path.stat().st_size < 1024:
        raise FacebookPublishError("Cannot publish an empty or missing video")

    base = f"https://graph.facebook.com/{GRAPH_API_VERSION}/{page_id}"
    init_response = requests.post(
        f"{base}/video_reels",
        data={"upload_phase": "start", "access_token": token},
        timeout=30,
    )
    try:
        init_payload = init_response.json()
    except ValueError as exc:
        raise FacebookPublishError("Facebook returned invalid JSON during upload start") from exc
    if init_response.status_code >= 400:
        raise FacebookPublishError(_error_message(init_payload))

    video_id = init_payload.get("video_id")
    upload_url = init_payload.get("upload_url")
    if not video_id or not upload_url:
        raise FacebookPublishError("Facebook did not return a video ID and upload URL")
    if not str(upload_url).startswith("https://"):
        raise FacebookPublishError("Facebook upload URL is not HTTPS")

    size = path.stat().st_size
    with path.open("rb") as media:
        upload_response = requests.post(
            upload_url,
            headers={
                "Authorization": f"OAuth {token}",
                "offset": "0",
                "file_size": str(size),
                "Content-Type": "application/octet-stream",
            },
            data=media,
            timeout=max(120, int(os.getenv("FACEBOOK_UPLOAD_TIMEOUT", "600"))),
        )
    try:
        upload_payload = upload_response.json()
    except ValueError as exc:
        raise FacebookPublishError("Facebook returned invalid JSON during binary upload") from exc
    if upload_response.status_code >= 400:
        raise FacebookPublishError(_error_message(upload_payload))
    if upload_payload.get("success") is not True:
        raise FacebookPublishError(f"Facebook binary upload failed: {_error_message(upload_payload)}")

    for attempt in range(3):
        publish_response = requests.post(
            f"{base}/video_reels",
            data={
                "access_token": token,
                "video_id": video_id,
                "upload_phase": "finish",
                "video_state": "PUBLISHED",
                "description": caption,
            },
            timeout=30,
        )
        try:
            publish_payload = publish_response.json()
        except ValueError as exc:
            raise FacebookPublishError("Facebook returned invalid JSON during publishing") from exc
        if publish_response.status_code == 429:
            time.sleep(2 ** attempt)
            continue
        if publish_response.status_code >= 400:
            message = _error_message(publish_payload)
            if "OAuth" in message or "expired" in message.lower():
                raise FacebookPublishError(f"Facebook token expired or invalid: {message}")
            raise FacebookPublishError(message)
        if publish_payload.get("success") is True:
            public_url = f"https://www.facebook.com/{page_id}/videos/{video_id}"
            return str(video_id), public_url
        break
    raise FacebookPublishError("Facebook did not confirm that the Reel was published")
