import os
from pathlib import Path
from typing import Iterable

from groq import Groq
from gradio_client import Client, handle_file


class TranslationUnavailable(RuntimeError):
    pass


def translate_video(local_video_path: str) -> str:
    hf_token = os.getenv("HF_TOKEN")
    space_id = os.getenv("TRANSLATE_SPACE_ID", "phalkh/Translate-Pro")
    try:
        client = Client(space_id, token=hf_token)
        result = client.predict(
            video_path=handle_file(local_video_path),
            voice_choice=os.getenv("KHMER_VOICE", "សម្លេងប្រុស (Piseth)"),
            base_speed=int(os.getenv("TRANSLATION_SPEED", "0")),
            emotion=os.getenv("TRANSLATION_EMOTION", "អូតូ (ចាប់អារម្មណ៍ពីអត្ថបទ)"),
            orig_vol=int(os.getenv("ORIGINAL_AUDIO_VOLUME", "10")),
            burn_subtitles=os.getenv("BURN_SUBTITLES", "true").lower() == "true",
            api_name="/one_click_full_process",
        )
    except Exception as exc:
        raise TranslationUnavailable(f"Hugging Face translation provider failed: {exc}") from exc

    if not isinstance(result, (list, tuple)) or len(result) < 2:
        raise TranslationUnavailable("Translation provider returned an unexpected response")
    value = result[1]
    if isinstance(value, dict):
        value = value.get("path") or value.get("value") or value.get("video")
    if not isinstance(value, (str, os.PathLike)):
        raise TranslationUnavailable("Translation provider did not return a video path")
    path = Path(value)
    if not path.is_file() or path.stat().st_size == 0:
        raise TranslationUnavailable("Translation provider did not produce a usable video")
    return str(path)


def generate_khmer_caption(title: str, api_key: str | None = None) -> str:
    key = api_key or os.getenv("GROQ_API_KEY")
    if not key:
        raise TranslationUnavailable("Missing GROQ_API_KEY")
    prompt = (
        "Create 2-3 short, natural Khmer lines for a licensed Chinese AI story Reel. "
        "Do not invent plot details. Include #រឿងនិទានAI #រឿងអាថ៌កំបាំង "
        "#ReelsKH #AIStory. Output only the caption.\n\n"
        f'Title: "{title}"'
    )
    try:
        client = Groq(api_key=key)
        response = client.chat.completions.create(
            model=os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"),
            messages=[{"role": "user", "content": prompt}],
            temperature=0.75,
            max_tokens=250,
        )
        caption = (response.choices[0].message.content or "").strip()
        if not caption:
            raise TranslationUnavailable("Groq returned an empty Khmer caption")
        return caption
    except Exception as exc:
        raise TranslationUnavailable(f"Groq Khmer caption provider failed: {exc}") from exc
