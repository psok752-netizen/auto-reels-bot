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
