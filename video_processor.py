import os
import shutil
import subprocess
from pathlib import Path


class VideoProcessingError(RuntimeError):
    pass


def validate_video(path: str, min_bytes: int = 1024) -> tuple[float, int, int]:
    file_path = Path(path)
    if not file_path.is_file():
        raise VideoProcessingError(f"Video file is missing: {path}")
    size = file_path.stat().st_size
    if size < min_bytes:
        raise VideoProcessingError(f"Video file is too small or empty: {size} bytes")
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise VideoProcessingError("FFprobe is required")
    try:
        result = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height",
                "-show_entries",
                "format=duration",
                "-of",
                "json",
                str(file_path),
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
    except subprocess.SubprocessError as exc:
        raise VideoProcessingError(f"FFprobe validation failed: {exc}") from exc
    try:
        import json
        payload = json.loads(result.stdout)
        duration = float(payload["format"]["duration"])
        stream = payload["streams"][0]
        return duration, int(stream["width"]), int(stream["height"])
    except (json.JSONDecodeError, KeyError, ValueError, IndexError, TypeError) as exc:
        raise VideoProcessingError("FFprobe returned an invalid video report") from exc


def process_vertical_video(
    input_path: str,
    output_path: str,
    *,
    width: int = 1080,
    height: int = 1920,
    max_duration: float = 60.0,
    subtitles_path: str | None = None,
) -> str:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise VideoProcessingError("FFmpeg is required")
    duration, source_width, source_height = validate_video(input_path)
    duration = min(duration, max_duration)
    scale = f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2"
    filters = [scale, "format=yuv420p"]
    if subtitles_path:
        safe_subtitles = str(Path(subtitles_path).resolve()).replace("\\", "/").replace(":", "\\:")
        filters.append(f"subtitles='{safe_subtitles}'")
    command = [
        ffmpeg,
        "-y",
        "-i",
        str(input_path),
        "-vf",
        ",".join(filters),
        "-af",
        "loudnorm=I=-16:LRA=11:TP=-1.5",
        "-t",
        str(duration),
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "20",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        str(output_path),
    ]
    try:
        subprocess.run(command, capture_output=True, text=True, check=True, timeout=600)
    except subprocess.TimeoutExpired as exc:
        raise VideoProcessingError("FFmpeg timed out") from exc
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or "").strip()
        raise VideoProcessingError(f"FFmpeg failed: {detail[-1000:]}") from exc
    validate_video(output_path)
    return str(output_path)
