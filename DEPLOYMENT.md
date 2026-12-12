# Deployment

## Render

1. Push this repository to GitHub.
2. In Render, choose **New > Blueprint** and select the repository.
3. Create the PostgreSQL database named `auto-reels-postgres`.
4. Set secret environment variables:
   - `GROQ_API_KEY`
   - `YOUTUBE_API_KEY`
   - `HF_TOKEN`
   - `PAGE_ID`
   - `PAGE_ACCESS_TOKEN`
   - `DASHBOARD_PASSWORD`
5. Deploy the web service and worker.
6. Open `/health` for status and `/ready` for readiness.

The free plan may sleep web services and may not support a reliable always-on
worker. Use paid Starter or higher plans for 24-hour scheduling and worker uptime.
UptimeRobot monitors uptime but must not replace a real background worker.

## Docker

```bash
docker build -t auto-reels-bot .
docker run --rm -p 10000:10000 --env-file .env auto-reels-bot
```

Run migrations:

```bash
docker run --rm --env-file .env auto-reels-bot python migrate.py
```

## PostgreSQL

Set `DATABASE_URL` to Render's PostgreSQL connection string. The application
normalizes `postgres://` URLs to SQLAlchemy's supported `postgresql://` format.

## UptimeRobot

Create an HTTPS monitor for `https://YOUR-SERVICE.onrender.com/health`.
Use 5-minute checks, HTTP(S) monitor type, and expected status 200.
Configure email/SMS alerts. Do not create a fake `/health` pulse.

## Manual production steps

1. Provision PostgreSQL and set `DATABASE_URL` on web and worker services.
2. Set strong dashboard credentials and session secret.
3. Configure Facebook Page ID/access token, Groq, YouTube API, and optional
   Hugging Face credentials.
4. Run `python migrate.py`.
5. Add and manually approve license records for every source.
6. Submit licenses from the dashboard; inspect source, terms, permission proof,
   rights holder, and commercial/modification rights before approval.
7. Leave `AUTO_PUBLISH_REELS=false` until human review is active.
8. Approve a test job in the dashboard; approved jobs are picked up by the
   worker on its short polling loop. The worker also rechecks pending license
   reviews and downloads during that loop. Set `AUTO_PUBLISH_REELS=true` only
   when you intend that approved jobs be sent to Facebook automatically.
9. Configure UptimeRobot for the public HTTPS `/health` endpoint.

If a Facebook request times out or returns an uncertain result, the job remains
`PUBLISHING`. Confirm whether the post exists in Facebook before any manual
reconciliation; do not blindly retry because that could create a duplicate.
