# Environment Variables

| Variable | Required | Purpose |
|---|---:|---|
| `DATABASE_URL` | Production | PostgreSQL URL or SQLite URL |
| `GROQ_API_KEY` | Yes | AI ranking and Khmer captions |
| `YOUTUBE_API_KEY` | Discovery | YouTube Data API |
| `HF_TOKEN` | Translation | Hugging Face private/protected Space |
| `TRANSLATE_SPACE_ID` | Optional | Hugging Face Gradio Space |
| `PAGE_ID` | Publishing | Facebook Page ID |
| `PAGE_ACCESS_TOKEN` | Publishing | Page access token |
| `DASHBOARD_USERNAME` | Recommended | Dashboard login |
| `DASHBOARD_PASSWORD` | Recommended | Dashboard login password |
| `DASHBOARD_SECRET_KEY` | Production | Flask session signing key |
| `FORCE_HTTPS` | Optional | Secure session cookies (`true`) |
| `WORKER_INTERVAL_SECONDS` | Optional | Worker cycle interval |
| `YTDLP_COOKIES_FILE` | Optional | Approved cookie file for yt-dlp |
| `AUTO_PUBLISH_REELS` | Optional | Enable automatic publishing only after human approval (`false` by default) |
| `OUTPUT_WIDTH` | Optional | FFmpeg output width (default `1080`) |
| `OUTPUT_HEIGHT` | Optional | FFmpeg output height (default `1920`) |

Never commit secrets. Use `.env.example` as the template for local development.
