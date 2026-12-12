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

Never commit secrets. Use `.env.example` as the template for local development.
