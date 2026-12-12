# Changelog

## 2.0.0

- Added PostgreSQL/SQLite SQLAlchemy persistence.
- Added persistent job and event tables with state transitions.
- Added license verification and manual approval records.
- Added secure Facebook publishing module with upload confirmation.
- Added FFmpeg vertical processing and validation.
- Added separate Khmer translation/caption module.
- Added Flask dashboard and health/readiness endpoints.
- Added Docker and Render web/worker/Postgres configuration.
- Added environment, deployment, and troubleshooting documentation.

## 2.1.0

- Added database-backed license fields and expiry/revocation validation.
- Enforced human approval and disabled automatic publishing by default.
- Connected FFmpeg/FFprobe processing to the real pipeline.
- Added job lease fields, retry scheduling, and stale-job recovery.
- Added dashboard job/license approval and retry API actions.
- Added worker graceful shutdown heartbeat status.
- Removed web-only Docker health-check behavior from worker-safe image design.
- Expanded license and deployment documentation.

## 2.2.0

- Added dashboard submission, approval, rejection, resubmission, and revocation
  for persisted licenses, with review history.
- Required a database-backed approved license before external video downloads.
- Separated review-ready processing from Facebook publishing.
- Added an atomic worker claim for approved jobs and database persistence of
  successful Facebook post IDs and URLs.
- Prevented automatic retries after uncertain Facebook publish outcomes.
- Added end-to-end regression tests for license review through worker publishing.

## 2.2.1

- Fixed Worker polling so it only retries the processing pipeline when a
  database-approved source is available or a licensed download completed.
- Added bounded retry scheduling after failed automation cycles.
- Requested JSON-object output for Groq ranking and limited the response to the
  configured top-ranked candidate count.


## Queue processing during YouTube quota cooldown
- Worker continues to process one persisted, already-downloaded database job on each poll while YouTube discovery is paused.
- Queued/retry jobs are claimed with a database lease and pass through the existing license verification, translation, video processing, review, and publishing workflow.
- Missing source media is marked FAILED with a recoverable message instead of silently stalling the queue.
