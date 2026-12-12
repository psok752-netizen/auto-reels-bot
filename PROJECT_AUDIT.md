# Project Audit

## Baseline

The original project was a Python CLI/GitHub Actions bot with YouTube discovery,
authorized local MP4 selection, yt-dlp download support, Hugging Face translation,
Groq copy generation, Facebook Reels publishing, and JSON-based analytics history.

## Features that were working in the baseline

- YouTube Shorts metadata discovery and duration filtering.
- Groq ranking/copy generation.
- Hugging Face Gradio translation integration.
- yt-dlp downloads with browser/cookies support.
- Local MP4 selection and duration checks.
- Facebook Reels two-step upload flow.
- CLI modes for discovery, publish, analytics, watch, and auto.
- Unit tests for discovery, downloader, pipeline metadata, and CLI behavior.

## Findings

### Fixed in this upgrade

- Added PostgreSQL/SQLite SQLAlchemy persistence and database migration initialization.
- Added explicit job statuses, job events, duplicate job prevention, and worker heartbeat.
- Added a license verification gate before translation or publishing.
- Added FFprobe/FFmpeg video validation and vertical 9:16 processing support.
- Added separate translation and Facebook publishing modules.
- Added authenticated Flask dashboard and `/health`/`/ready` endpoints.
- Added Docker, Render web/worker/PostgreSQL definitions, and environment examples.
- Added publishing persistence for Facebook IDs and URLs.

### Remaining baseline limitations

- License evidence may require manual owner approval; public YouTube metadata does not grant reuse rights.
- Hugging Face translation quality depends on the external Space.
- No automatic subtitle file/SRT fallback is implemented unless the provider supplies it.
- Facebook metrics available through Graph API depend on account/page permissions.
- The database queue is intentionally lightweight; high-volume jobs should use a dedicated queue such as Redis/RQ.
- External storage or object storage is still needed for durable processed video files.
- GitHub Actions remains a legacy trigger and is not a replacement for the Render worker.

## Security review

- Secrets are read from environment variables.
- Dashboard password authentication uses a server-side session.
- CSRF protection and rate limiting are enabled for the dashboard.
- `/health` and `/ready` expose operational status only.
- License and external URLs must use approved metadata and HTTP(S) values.
- Local video cleanup prevents temporary files from accumulating.
- Set a strong `DASHBOARD_PASSWORD` and `DASHBOARD_SECRET_KEY`.

## Latest implementation audit

- License records are persisted by video ID and re-read from the database before
  download and publishing. Attached metadata alone is no longer sufficient.
- The pipeline requires commercial use and modification permissions plus a
  manually approved, unexpired, unrevoked license record.
- Publishing remains disabled by default with `AUTO_PUBLISH_REELS=false`.
- A job must be `READY_FOR_REVIEW`, then `APPROVED`, before it can enter
  `PUBLISHING`. PUBLISHING is recorded before the Facebook API call.
- FFmpeg/FFprobe are now called in the real pipeline before the review state.
- SQLite and PostgreSQL additive schema initialization is implemented. PostgreSQL
  should be used for production persistence.
- Job claim leases, retry scheduling, stale lease recovery, and database heartbeat
  fields are implemented in the database/job modules.
- The Docker image contains FFmpeg/FFprobe and the web container no longer uses a
  web-only process health check. Render workers use a separate process command.
- The dashboard supports license submission, approval, rejection, resubmission,
  and revocation; license decisions are written to `license_events`.
- External downloads and the publish worker now require approved database
  license records; metadata embedded in discovery reports is not sufficient.
- Review-ready jobs no longer publish in the pipeline call. The worker atomically
  claims manually approved jobs and persists Facebook post IDs/URLs on success.
- Downloaded YouTube source IDs are linked to persistent jobs so their license
  record remains associated as media enters the local processing pipeline. The
  worker polls pending approved sources and publishing jobs between discovery runs.
- Uncertain Facebook publish outcomes stay in `PUBLISHING` and are not retried
  automatically; they require manual reconciliation.
- Worker polling no longer repeatedly starts empty video processing cycles.
  Failed discovery cycles retry after a bounded delay, and Groq ranking requests
  use JSON-object response mode with output capped to the configured top results.

## Deployment risks

- Free Render plans can sleep and do not guarantee an always-on worker.
- Render's filesystem is ephemeral; PostgreSQL is used for essential state.
- Large processed videos require durable object storage in a future release.

\n## Deployment hardening in this rebuild\n\n- Fixed PostgreSQL URL normalization to explicitly use SQLAlchemy's psycopg v3\n  dialect. The prior `postgresql://` normalization could make SQLAlchemy look\n  for psycopg2 even though only psycopg v3 was installed.\n- Fixed candidate metadata lookup to use the YouTube video ID rather than the\n  title, preventing valid candidate metadata from being missed.\n- Removed unused Node.js from the Docker image and added a Python 3.11 pin plus\n  a separate development requirements file for tests.\n