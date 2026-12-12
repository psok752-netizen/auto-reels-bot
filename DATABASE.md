# Database and migrations

The application uses SQLAlchemy. Set `DATABASE_URL` to a Render PostgreSQL
connection string in production and use SQLite only for local development/tests.

Run:

```bash
python migrate.py
python migrate.py --check
```

`init_database()` creates tables and applies additive legacy column migrations.
important state is stored in `video_jobs`, `job_events`, `license_records`,
`license_events`,
`published_videos`, `analytics_records`, and `worker_heartbeats`.

The worker polls approved jobs regularly. It atomically changes a job to
`PUBLISHING` before contacting Facebook, revalidates the database license, then
persists the returned Facebook ID and URL. An uncertain Facebook response stays
in `PUBLISHING` for manual reconciliation; it is not automatically retried.

Video files are not guaranteed to be durable on Render. PostgreSQL persists
critical metadata; configure external object storage before large-scale production.
