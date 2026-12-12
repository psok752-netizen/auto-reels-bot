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
