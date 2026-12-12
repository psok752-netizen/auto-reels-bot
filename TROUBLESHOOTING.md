# Troubleshooting

## License rejected

The platform refuses publishing until commercial use and modification rights
are documented and manually approved. Public YouTube availability is not permission.

## Database unavailable

Verify `DATABASE_URL`, PostgreSQL SSL settings, and network access. Run
`python migrate.py --check`.

## Facebook token expired

Renew the Page access token, set `PAGE_ACCESS_TOKEN`, and restart the worker.
Never retry a finish request unless Facebook confirmation is uncertain.

## FFmpeg failure

Run `ffmpeg -version` and `ffprobe -version`. Review the stderr in the job error.

## AI provider unavailable

Discovery and worker cycles continue to fail safely if Groq or Hugging Face is
down. No Reel is published automatically.

## Worker not reporting

Confirm the worker service is running and `DATABASE_URL` points to the same
database. Check SIGTERM/restart logs and paid-plan availability.


## YouTube Data API HTTP 403/429 quota exceeded

`search.list` consumes 100 quota units per request. If the daily Search Queries quota is exhausted, redeploying the Render service will not reset the quota. The worker now recognizes daily quota exhaustion and pauses discovery for `YOUTUBE_QUOTA_COOLDOWN_SECONDS` (default 86400 seconds) instead of retrying every few minutes. Pending downloads and approved publishing checks can continue during this pause. Check the YouTube project quota in Google Cloud Console and reduce the number of configured search keywords/cycles if needed. The daily quota reset is based on Pacific Time.


### YouTube quota exhausted but existing jobs should continue
The worker pauses only YouTube discovery when the daily Search API quota is exhausted. It continues checking approved publishing jobs, downloading already-listed approved links, and claiming one persisted QUEUED / LICENSE_APPROVED / RETRY_PENDING job per worker poll. Jobs still require a valid database license record and an available source media file.
