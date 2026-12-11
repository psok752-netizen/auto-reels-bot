import os
import unittest
from unittest.mock import patch

from app import translate_via_hf_space


class TranslateViaHfSpaceTests(unittest.TestCase):
    def test_passes_hugging_face_token_using_gradio_client_parameter(self):
        with (
            patch("app.Client") as client_class,
            patch("app.handle_file", return_value="input-file"),
            patch.dict(os.environ, {
                "HF_TOKEN": "test-token",
                "TRANSLATE_SPACE_ID": "owner/space",
            }),
        ):
            client_class.return_value.predict.return_value = (
                "edited script",
                "translated.mp4",
                "subtitles.srt",
                "completed",
            )

            result = translate_via_hf_space("source.mp4")

        client_class.assert_called_once_with("owner/space", token="test-token")
        self.assertEqual(result, "translated.mp4")

    def test_extracts_path_from_gradio_video_output(self):
        with (
            patch("app.Client") as client_class,
            patch("app.handle_file", return_value="input-file"),
            patch.dict(os.environ, {"HF_TOKEN": "test-token"}),
        ):
            client_class.return_value.predict.return_value = (
                "edited script",
                {"path": "translated.mp4", "url": "https://example.test/video"},
                "subtitles.srt",
                "completed",
            )

            result = translate_via_hf_space("source.mp4")

        self.assertEqual(result, "translated.mp4")


if __name__ == "__main__":
    unittest.main()
