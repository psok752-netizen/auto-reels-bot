import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from youtube_discovery import (
    _load_env_file,
    _duration_seconds,
    fetch_youtube_candidates,
    rank_candidates_with_ai,
    save_processed_video_ids,
)


def api_response(payload, status_code=200):
    response = Mock(status_code=status_code)
    response.json.return_value = payload
    return response


class EnvironmentFileTests(unittest.TestCase):
    def test_loads_key_values_without_overriding_process_environment(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            env_path = Path(temp_dir) / ".env"
            env_path.write_text(
                'YOUTUBE_API_KEY="file-key"\nGROQ_API_KEY=file-groq-key\n',
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"GROQ_API_KEY": "process-groq-key"}, clear=True):
                _load_env_file(env_path)

                self.assertEqual(os.environ["YOUTUBE_API_KEY"], "file-key")
                self.assertEqual(os.environ["GROQ_API_KEY"], "process-groq-key")


class YouTubeCandidateSearchTests(unittest.TestCase):
    def test_searches_short_videos_filters_duration_and_processed_ids(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            history_path = Path(temp_dir) / "processed_videos.json"
            history_path.write_text(json.dumps({
                "processed_video_ids": ["processed-video"],
            }), encoding="utf-8")
            search_response = api_response({
                "items": [
                    {"id": {"videoId": "processed-video"}},
                    {"id": {"videoId": "short-video"}},
                    {"id": {"videoId": "one-minute-video"}},
                ],
            })
            videos_response = api_response({
                "items": [
                    {
                        "id": "short-video",
                        "snippet": {
                            "title": "Chinese AI story #Shorts",
                            "description": "A mysterious animation.",
                            "channelTitle": "Story Channel",
                            "publishedAt": "2026-11-20T12:00:00Z",
                            "thumbnails": {
                                "high": {"url": "https://example.test/cover.jpg"}
                            },
                        },
                        "contentDetails": {"duration": "PT59S"},
                        "statistics": {
                            "viewCount": "120000",
                            "likeCount": "5000",
                            "commentCount": "150",
                        },
                    },
                    {
                        "id": "one-minute-video",
                        "snippet": {
                            "title": "Exactly one minute",
                            "description": "",
                            "publishedAt": "2026-11-20T12:00:00Z",
                        },
                        "contentDetails": {"duration": "PT1M"},
                        "statistics": {"viewCount": "500000"},
                    },
                ],
            })

            with patch(
                "youtube_discovery.requests.get",
                side_effect=[search_response, videos_response],
            ) as get:
                candidates = fetch_youtube_candidates(
                    ["Chinese AI animation story"],
                    api_key="test-youtube-key",
                    history_file=history_path,
                )

        self.assertEqual(len(candidates), 1)
        candidate = candidates[0]
        self.assertEqual(candidate["video_id"], "short-video")
        self.assertEqual(candidate["title"], "Chinese AI story #Shorts")
        self.assertEqual(
            candidate["video_url"],
            "https://www.youtube.com/watch?v=short-video",
        )
        self.assertEqual(candidate["duration_seconds"], 59)
        self.assertEqual(candidate["stats"]["views"], 120000)
        self.assertTrue(candidate["shorts_hint"])

        search_params = get.call_args_list[0].kwargs["params"]
        self.assertEqual(search_params["videoDuration"], "short")
        self.assertEqual(search_params["order"], "viewCount")
        self.assertEqual(search_params["publishedAfter"][-1], "Z")
        detail_params = get.call_args_list[1].kwargs["params"]
        self.assertEqual(detail_params["id"], "short-video,one-minute-video")
        self.assertNotIn("processed-video", detail_params["id"])

    def test_prioritizes_shorts_hints_and_recent_high_view_videos(self):
        now = datetime.now(timezone.utc)
        recent_date = (now - timedelta(days=1)).isoformat().replace("+00:00", "Z")
        older_date = (now - timedelta(days=300)).isoformat().replace("+00:00", "Z")
        search_response = api_response({
            "items": [
                {"id": {"videoId": "older-shorts"}},
                {"id": {"videoId": "recent-shorts"}},
                {"id": {"videoId": "recent-no-hint"}},
            ],
        })
        videos_response = api_response({
            "items": [
                {
                    "id": "older-shorts",
                    "snippet": {
                        "title": "Older #Shorts",
                        "description": "",
                        "publishedAt": older_date,
                    },
                    "contentDetails": {"duration": "PT50S"},
                    "statistics": {"viewCount": "200000"},
                },
                {
                    "id": "recent-shorts",
                    "snippet": {
                        "title": "Recent #Shorts",
                        "description": "",
                        "publishedAt": recent_date,
                    },
                    "contentDetails": {"duration": "PT50S"},
                    "statistics": {"viewCount": "10000"},
                },
                {
                    "id": "recent-no-hint",
                    "snippet": {
                        "title": "Recent video",
                        "description": "",
                        "publishedAt": recent_date,
                    },
                    "contentDetails": {"duration": "PT50S"},
                    "statistics": {"viewCount": "1000000"},
                },
            ],
        })
        with tempfile.TemporaryDirectory() as temp_dir:
            history_path = Path(temp_dir) / "processed_videos.json"
            history_path.write_text('{"processed_video_ids": []}', encoding="utf-8")
            with patch(
                "youtube_discovery.requests.get",
                side_effect=[search_response, videos_response],
            ):
                candidates = fetch_youtube_candidates(
                    ["AI animation"],
                    api_key="test-key",
                    history_file=history_path,
                )

        self.assertEqual(
            [candidate["video_id"] for candidate in candidates],
            ["recent-shorts", "older-shorts", "recent-no-hint"],
        )

    def test_requires_youtube_data_api_key(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, "YOUTUBE_API_KEY"):
                fetch_youtube_candidates(["test query"])

    def test_daily_quota_error_uses_specific_exception(self):
        from youtube_discovery import YouTubeQuotaExceeded

        response = api_response(
            {"error": {"message": "Quota exceeded for quota metric Search Queries"}},
            status_code=403,
        )
        with patch("youtube_discovery.requests.get", return_value=response):
            with self.assertRaisesRegex(YouTubeQuotaExceeded, "pause discovery"):
                fetch_youtube_candidates(["test query"], api_key="test-key")

    def test_reports_youtube_api_errors_without_exposing_request_url(self):
        response = api_response(
            {"error": {"message": "API key not valid"}},
            status_code=403,
        )
        with patch("youtube_discovery.requests.get", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "HTTP 403: API key not valid"):
                fetch_youtube_candidates(["test query"], api_key="secret-test-key")


class YouTubeMetadataTests(unittest.TestCase):
    def test_parses_iso8601_duration_for_strict_under_sixty_filter(self):
        self.assertEqual(_duration_seconds("PT59S"), 59)
        self.assertEqual(_duration_seconds("PT1M"), 60)
        self.assertEqual(_duration_seconds("PT1M2S"), 62)
        self.assertIsNone(_duration_seconds("invalid"))

    def test_saves_and_reloads_processed_video_ids(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            history_path = Path(temp_dir) / "processed_videos.json"
            save_processed_video_ids(
                ["video-a", "video-b"],
                history_file=history_path,
            )
            save_processed_video_ids(
                ["video-b", "video-c"],
                history_file=history_path,
            )

            saved = json.loads(history_path.read_text(encoding="utf-8"))

        self.assertEqual(
            saved["processed_video_ids"],
            ["video-a", "video-b", "video-c"],
        )
        self.assertIn("updated_at", saved)


class YouTubeAiRankingTests(unittest.TestCase):
    @patch("youtube_discovery.Groq")
    def test_scores_known_videos_and_generates_khmer_copy(self, groq_class):
        groq_class.return_value.chat.completions.create.return_value.choices = [
            Mock(message=Mock(content=json.dumps({
                "ranked": [{
                    "video_id": "video-1",
                    "viral_score": 92,
                    "reason": "Recent, high-view story with a strong hook.",
                    "khmer_title": "រឿងអាថ៌កំបាំង",
                    "khmer_caption": "តើមានអ្វីកើតឡើងនៅចុងក្រោយ?",
                }],
            }, ensure_ascii=False)))
        ]
        candidates = [{
            "video_id": "video-1",
            "item_id": "video-1",
            "title": "AI animation mystery",
            "description": "A mysterious story #Shorts",
            "link": "https://www.youtube.com/watch?v=video-1",
            "video_url": "https://www.youtube.com/watch?v=video-1",
            "stats": {"views": 120000, "likes": 5000, "comments": 150},
            "published_at": "2026-11-20T12:00:00Z",
            "duration_seconds": 45,
            "shorts_hint": True,
        }]

        ranked = rank_candidates_with_ai(candidates, "test-groq-key")
        prompt = groq_class.return_value.chat.completions.create.call_args.kwargs[
            "messages"
        ][0]["content"]
        response_format = groq_class.return_value.chat.completions.create.call_args.kwargs[
            "response_format"
        ]
        self.assertEqual(response_format, {"type": "json_object"})
        self.assertEqual(
            groq_class.return_value.chat.completions.create.call_args.kwargs[
                "max_completion_tokens"
            ],
            8192,
        )
        self.assertEqual(
            groq_class.return_value.chat.completions.create.call_args.kwargs[
                "reasoning_effort"
            ],
            "low",
        )
        self.assertEqual(
            groq_class.return_value.chat.completions.create.call_args.kwargs[
                "reasoning_format"
            ],
            "hidden",
        )

        self.assertIn("A mysterious story #Shorts", prompt)
        self.assertIn("Khmer-speaking", prompt)
        self.assertIn("Select at most", prompt)
        self.assertEqual(ranked[0]["viral_score"], 92)
        self.assertEqual(ranked[0]["ai_score"], 92)
        self.assertEqual(ranked[0]["suggested_khmer_title"], "រឿងអាថ៌កំបាំង")
        self.assertEqual(
            ranked[0]["suggested_khmer_caption"],
            "តើមានអ្វីកើតឡើងនៅចុងក្រោយ?",
        )

    @patch("youtube_discovery.Groq")
    def test_ignores_model_output_for_unknown_video_ids(self, groq_class):
        groq_class.return_value.chat.completions.create.return_value.choices = [
            Mock(message=Mock(content=json.dumps({
                "ranked": [{
                    "video_id": "unknown",
                    "viral_score": 80,
                    "reason": "unknown",
                    "khmer_title": "",
                    "khmer_caption": "",
                }],
            })))
        ]

        with self.assertRaisesRegex(RuntimeError, "valid YouTube video rankings"):
            rank_candidates_with_ai([{
                "video_id": "video-1",
                "title": "Story",
                "stats": {"views": 0, "likes": 0, "comments": 0},
            }], "test-groq-key")

    @patch("youtube_discovery.Groq")
    def test_reports_truncated_ranking_response(self, groq_class):
        choice = Mock(
            finish_reason="length",
            message=Mock(content='{"ranked": []}'),
        )
        groq_class.return_value.chat.completions.create.return_value.choices = [choice]

        with self.assertRaisesRegex(RuntimeError, "response was truncated"):
            rank_candidates_with_ai([{
                "video_id": "video-1",
                "title": "Story",
                "stats": {"views": 0, "likes": 0, "comments": 0},
            }], "test-groq-key")


if __name__ == "__main__":
    unittest.main()
